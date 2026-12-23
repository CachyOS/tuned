import contextlib
import tempfile
import unittest
from unittest import mock

from tuned import storage
from tuned.plugins.instance.factory import Factory
from tuned.plugins.plugin_video import VideoPlugin
from tuned.profiles.variables import Variables


class FakeSysfs:
	def __init__(self, files):
		self.files = dict(files)
		self.writes = []

	def exists(self, path):
		return path in self.files

	def read(self, path, *args, **kwargs):
		return self.files[path]

	def write(self, path, data, *args, **kwargs):
		self.files[path] = data
		self.writes.append((path, data))
		return True


class VideoPluginDpmPerfLevelTestCase(unittest.TestCase):
	CARD0 = "/sys/class/drm/card0/device/power_dpm_force_performance_level"
	CARD1 = "/sys/class/drm/card1/device/power_dpm_force_performance_level"

	def setUp(self):
		temp_storage = tempfile.TemporaryFile(mode='r')
		self.addCleanup(temp_storage.close)
		provider = storage.PickleProvider(temp_storage.name)
		self.plugin = VideoPlugin(mock.Mock(), storage.Factory(provider),
			mock.Mock(), None, None, Factory(), None, Variables())

	def _create_instance(self, devices, value='profile_peak'):
		instance = self.plugin.create_instance('test_instance', 0, '*', None,
			None, None, rotational=None, options={'dpm_perf_level': value})
		self.plugin.initialize_instance(instance)
		instance.assigned_devices.update(devices)
		return instance

	@contextlib.contextmanager
	def _sysfs(self, files):
		fake = FakeSysfs(files)
		with mock.patch('tuned.plugins.plugin_video.os.path.exists',
				side_effect=fake.exists):
			with mock.patch.object(self.plugin._cmd, 'read_file',
					side_effect=fake.read):
				with mock.patch.object(self.plugin._cmd, 'write_to_file',
						side_effect=fake.write):
					yield fake

	def test_apply_verify_unapply_per_card(self):
		files = {
			self.CARD0: 'auto\n',
			self.CARD1: 'low\n',
		}
		instance = self._create_instance(
			['card0-eDP-1', 'card0-HDMI-A-1', 'card1-DP-1'])

		with self._sysfs(files) as fake:
			self.plugin.instance_apply_tuning(instance)

			self.assertEqual(fake.writes, [
				(self.CARD0, 'profile_peak'),
				(self.CARD1, 'profile_peak'),
			])
			command = self.plugin._commands['dpm_perf_level']
			self.assertEqual(self.plugin._storage_get(instance, command, 'card0'),
				'auto')
			self.assertEqual(self.plugin._storage_get(instance, command, 'card1'),
				'low')
			self.assertTrue(instance.verify_tuning(False))

			self.plugin.instance_unapply_tuning(instance)

			self.assertEqual(fake.files[self.CARD0], 'auto')
			self.assertEqual(fake.files[self.CARD1], 'low')
			self.assertIsNone(self.plugin._storage_get(instance, command, 'card0'))
			self.assertIsNone(self.plugin._storage_get(instance, command, 'card1'))
			self.assertIsNone(self.plugin._storage_get(instance, command, '__cards__'))

	def test_multi_gpu_devices_filter_limits_cards(self):
		files = {
			self.CARD0: 'auto',
			self.CARD1: 'low',
		}
		instance = self._create_instance(['card1-eDP-1'])

		with self._sysfs(files) as fake:
			self.plugin.instance_apply_tuning(instance)
			self.assertEqual(fake.writes, [(self.CARD1, 'profile_peak')])
			self.assertEqual(fake.files[self.CARD0], 'auto')

			self.plugin.instance_unapply_tuning(instance)
			self.assertEqual(fake.files[self.CARD1], 'low')
			self.assertEqual(fake.files[self.CARD0], 'auto')

	def test_missing_dpm_file_is_skipped(self):
		files = {}
		instance = self._create_instance(['card0-eDP-1'])

		with self._sysfs(files) as fake:
			self.plugin.instance_apply_tuning(instance)
			self.assertEqual(fake.writes, [])
			self.assertTrue(instance.verify_tuning(True))
			self.assertTrue(instance.verify_tuning(False))
			self.plugin.instance_unapply_tuning(instance)
			self.assertEqual(fake.writes, [])

	def test_empty_read_value_does_not_save_storage(self):
		files = {self.CARD0: ''}
		instance = self._create_instance(['card0-eDP-1'])

		with self._sysfs(files) as fake:
			self.plugin.instance_apply_tuning(instance)
			self.assertEqual(fake.writes, [(self.CARD0, 'profile_peak')])
			command = self.plugin._commands['dpm_perf_level']
			self.assertIsNone(self.plugin._storage_get(instance, command, 'card0'))
			self.assertIsNone(self.plugin._storage_get(instance, command, '__cards__'))
			self.plugin.instance_unapply_tuning(instance)
			self.assertEqual(fake.files[self.CARD0], 'profile_peak')

	def test_invalid_value_does_not_write(self):
		files = {self.CARD0: 'auto'}
		instance = self._create_instance(['card0-eDP-1'], value='bogus')

		with self._sysfs(files) as fake:
			self.plugin.instance_apply_tuning(instance)
			self.assertEqual(fake.writes, [])
			self.assertEqual(fake.files[self.CARD0], 'auto')
