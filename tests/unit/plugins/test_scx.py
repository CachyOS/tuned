import contextlib
import tempfile
import unittest
from unittest import mock

from tuned import storage
from tuned.plugins.instance.factory import Factory
from tuned.plugins.plugin_scx import ScxPlugin
from tuned.profiles.variables import Variables


class FakeScxLoader:
	def __init__(self, scheduler="unknown", mode=0, supported=("scx_lavd", "scx_bpfland")):
		self.scheduler = scheduler
		self.mode = mode
		self.supported = list(supported)
		self.switch_calls = []
		self.stop_calls = 0

	def get_property(self, proxy, name):
		if name == "CurrentScheduler":
			return self.scheduler
		if name == "SchedulerMode":
			return self.mode
		if name == "SupportedSchedulers":
			return self.supported
		return None

	def make_iface(self):
		iface = mock.Mock()

		def switch(name, mode):
			self.switch_calls.append((str(name), int(mode)))
			self.scheduler = str(name)
			self.mode = int(mode)

		def stop():
			self.stop_calls += 1
			self.scheduler = "unknown"
			self.mode = 0

		iface.SwitchScheduler.side_effect = switch
		iface.StopScheduler.side_effect = stop
		return iface


class ScxPluginTestCase(unittest.TestCase):
	def setUp(self):
		temp_storage = tempfile.TemporaryFile(mode='r')
		self.addCleanup(temp_storage.close)
		provider = storage.PickleProvider(temp_storage.name)
		self.plugin = ScxPlugin(mock.Mock(), storage.Factory(provider),
			mock.Mock(), None, None, Factory(), None, Variables())

	def _create_instance(self, **options):
		instance = self.plugin.create_instance('test_instance', 0, '', None,
			None, None, rotational=None, options=options)
		self.plugin.initialize_instance(instance)
		return instance

	@contextlib.contextmanager
	def _loader(self, loader):
		iface = loader.make_iface()
		with mock.patch('tuned.plugins.plugin_scx._get_dbus_proxy',
				return_value=(mock.Mock(), iface)):
			with mock.patch('tuned.plugins.plugin_scx._get_property',
					side_effect=loader.get_property):
				yield iface

	def test_apply_verify_unapply_with_scheduler_mode(self):
		loader = FakeScxLoader(scheduler="unknown", mode=0)
		instance = self._create_instance(scheduler='scx_lavd', mode='gaming')
		command_mode = self.plugin._commands['mode']

		with self._loader(loader) as iface:
			self.assertEqual(self.plugin._get_scheduler(instance), "none")
			self.plugin.instance_apply_tuning(instance)

			self.assertEqual(loader.switch_calls, [('scx_lavd', 1)])
			self.assertIsNone(self.plugin._storage_get(instance, command_mode))
			self.assertIsNone(self.plugin._get_mode(instance))
			self.assertTrue(instance.verify_tuning(False))
			self.assertEqual(loader.switch_calls, [('scx_lavd', 1)])

			self.plugin.instance_unapply_tuning(instance)
			self.assertEqual(loader.stop_calls, 1)
			self.assertEqual(loader.scheduler, "unknown")

	def test_unknown_empty_and_encoded_sentinels(self):
		loader = FakeScxLoader(scheduler="unknown", mode=0)
		instance = self._create_instance(scheduler='scx_lavd')

		with self._loader(loader) as iface:
			self.assertEqual(self.plugin._get_scheduler(instance), "none")
			loader.scheduler = ""
			self.assertEqual(self.plugin._get_scheduler(instance), "none")
			loader.scheduler = "scx_lavd"
			loader.mode = 2
			self.assertEqual(self.plugin._get_scheduler(instance), "scx_lavd:2")

			for value in ("unknown", "unknown:0", "", "none"):
				self.assertEqual(
					self.plugin._set_scheduler(value, instance, False, False),
					"none")
			self.assertEqual(loader.stop_calls, 4)

	def test_scheduler_none_verify(self):
		loader = FakeScxLoader(scheduler="unknown", mode=0)
		instance = self._create_instance(scheduler='none')

		with self._loader(loader) as iface:
			self.plugin.instance_apply_tuning(instance)
			self.assertEqual(loader.stop_calls, 1)
			self.assertTrue(instance.verify_tuning(False))
			self.assertEqual(loader.stop_calls, 1)

	def test_scheduler_none_with_mode_verify(self):
		loader = FakeScxLoader(scheduler="unknown", mode=0)
		instance = self._create_instance(scheduler='none', mode='powersave')

		with self._loader(loader) as iface:
			self.plugin.instance_apply_tuning(instance)
			self.assertEqual(loader.stop_calls, 1)
			self.assertEqual(loader.switch_calls, [])
			self.assertTrue(instance.verify_tuning(False))
			self.assertEqual(loader.stop_calls, 1)
			self.assertEqual(loader.switch_calls, [])

	def test_mode_only_apply_verify_unapply(self):
		loader = FakeScxLoader(scheduler="scx_bpfland", mode=0)
		instance = self._create_instance(mode='powersave')

		with self._loader(loader) as iface:
			self.plugin.instance_apply_tuning(instance)
			self.assertEqual(loader.switch_calls, [('scx_bpfland', 2)])
			self.assertTrue(instance.verify_tuning(False))
			self.assertEqual(loader.switch_calls, [('scx_bpfland', 2)])

			self.plugin.instance_unapply_tuning(instance)
			self.assertEqual(loader.switch_calls, [
				('scx_bpfland', 2),
				('scx_bpfland', 0),
			])
			self.assertEqual(loader.mode, 0)

	def test_mode_only_without_running_scheduler(self):
		loader = FakeScxLoader(scheduler="unknown", mode=0)
		instance = self._create_instance(mode='powersave')

		with self._loader(loader) as iface:
			self.plugin.instance_apply_tuning(instance)
			self.assertEqual(loader.switch_calls, [])
			self.assertTrue(instance.verify_tuning(False))
			self.plugin.instance_unapply_tuning(instance)
			self.assertEqual(loader.switch_calls, [])

	def test_mode_only_no_scheduler_does_not_store_or_touch_manual_scheduler(self):
		loader = FakeScxLoader(scheduler="unknown", mode=0)
		instance = self._create_instance(mode='gaming')
		command_mode = self.plugin._commands['mode']

		with self._loader(loader) as iface:
			self.plugin.instance_apply_tuning(instance)
			self.assertIsNone(self.plugin._storage_get(instance, command_mode))
			self.assertEqual(loader.switch_calls, [])
			self.assertTrue(instance.verify_tuning(False))

			# User manually starts a scheduler after apply.
			loader.scheduler = "scx_lavd"
			loader.mode = 3

			self.plugin.instance_unapply_tuning(instance)
			self.assertEqual(loader.switch_calls, [])
			self.assertEqual(loader.scheduler, "scx_lavd")
			self.assertEqual(loader.mode, 3)

	def test_no_scx_loader(self):
		instance = self._create_instance(scheduler='scx_lavd', mode='gaming')
		with mock.patch('tuned.plugins.plugin_scx._get_dbus_proxy',
				return_value=(None, None)):
			with mock.patch('tuned.plugins.plugin_scx._get_property') as get_prop:
				self.assertIsNone(self.plugin._get_scheduler(instance))
				self.assertIsNone(self.plugin._set_scheduler(
					'scx_lavd', instance, False, False))
				self.plugin.instance_apply_tuning(instance)
				self.assertTrue(instance.verify_tuning(False))
				self.plugin.instance_unapply_tuning(instance)
				get_prop.assert_not_called()

	def test_scheduler_read_error_returns_none_and_does_not_store(self):
		instance = self._create_instance(scheduler='scx_lavd', mode='gaming')
		iface = mock.Mock()

		def get_prop(proxy, name):
			if name == "SupportedSchedulers":
				return ["scx_lavd", "scx_bpfland"]
			return None

		with mock.patch('tuned.plugins.plugin_scx._get_dbus_proxy',
				return_value=(mock.Mock(), iface)):
			with mock.patch('tuned.plugins.plugin_scx._get_property',
					side_effect=get_prop):
				command = self.plugin._commands['scheduler']
				self.assertIsNone(self.plugin._get_scheduler(instance))
				self.plugin.instance_apply_tuning(instance)
				self.assertIsNone(self.plugin._storage_get(instance, command))
				self.plugin.instance_unapply_tuning(instance)
				iface.StopScheduler.assert_not_called()

	def test_scheduler_none_verify_fails_on_read_error(self):
		instance = self._create_instance(scheduler='none')
		iface = mock.Mock()

		def get_prop(proxy, name):
			if name == "SupportedSchedulers":
				return ["scx_lavd", "scx_bpfland"]
			return None

		with mock.patch('tuned.plugins.plugin_scx._get_dbus_proxy',
				return_value=(mock.Mock(), iface)):
			with mock.patch('tuned.plugins.plugin_scx._get_property',
					side_effect=get_prop):
				self.plugin.instance_apply_tuning(instance)
				self.assertFalse(instance.verify_tuning(False))
