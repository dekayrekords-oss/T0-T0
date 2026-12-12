import unittest
import threading
import struct
from unittest.mock import patch
from unittest.mock import MagicMock

import f3_telemetry as f3


class SensorHealthTests(unittest.TestCase):
    def test_valid_status_identifies_fault(self):
        decoded = f3.decode_sensor_health(bytes((0, 1, 3, 1, 2, 0, 1, 1, 1)))
        self.assertEqual(decoded['raw'], [0, 1, 3, 1, 2, 0, 1, 1, 1])
        self.assertFalse(decoded['hardware_healthy'])
        self.assertEqual(decoded['accelerometer'], {'raw': 3, 'status': 'UNHEALTHY'})
        self.assertEqual(decoded['barometer']['status'], 'UNAVAILABLE')
        self.assertEqual(decoded['gps']['status'], 'NONE')
        self.assertTrue(f3.decode_sensor_health(bytes((1, 0, 0, 0, 0, 0, 0, 0, 0)))['hardware_healthy'])

    def test_invalid_length_and_enums_are_blocked(self):
        for raw in (b'\0' * 8, b'\0' * 10, bytes((2,)) + b'\0' * 8,
                    bytes((1, 1, 4)) + b'\0' * 6):
            with self.assertRaises(ValueError):
                f3.decode_sensor_health(raw)

    def test_allowlist_only_adds_sensor_status_request(self):
        with patch.object(f3, 'msp_query', return_value=b'\0' * 9) as query:
            self.assertEqual(f3.read(None, 151, 9), b'\0' * 9)
            query.assert_called_once_with(None, 151)
            query.reset_mock()
            with self.assertRaises(ValueError):
                f3.read(None, 152, 9)
            query.assert_not_called()

    def test_inav_run_polls_health_and_publishes_it(self):
        stop = threading.Event(); emitted = []
        stream = MagicMock(); stream.__enter__.return_value = stream
        replies = [bytes(18), struct.pack('<HHHI', 1, 0, 0, 0), bytes(6),
                   struct.pack('<ihi', 0, 0, 0), bytes(18), bytes((0, 1, 3, 1, 1, 0, 1, 1, 1))]
        def wait(_): stop.set()
        with patch.object(f3, 'STOP', stop), patch.object(stop, 'wait', side_effect=wait), \
                patch.object(f3.serial, 'Serial', return_value=stream), \
                patch.object(f3, 'identify', return_value={'profile': 'inav'}), \
                patch.object(f3, 'read', side_effect=replies) as read, \
                patch.object(f3, 'atomic_write', side_effect=lambda p, d: emitted.append(d)):
            f3.run(f3.PORT, 'unused')
        self.assertEqual(read.call_args_list[-1][0][1], 151)
        self.assertFalse(emitted[-2]['sample']['sensor_health']['hardware_healthy'])

    def test_betaflight_run_never_polls_health(self):
        stop = threading.Event(); emitted = []
        stream = MagicMock(); stream.__enter__.return_value = stream
        replies = [bytes(18), struct.pack('<HHHI', 1, 0, 0, 0), bytes(6), struct.pack('<ih', 0, 0)]
        def wait(_): stop.set()
        with patch.object(f3, 'STOP', stop), patch.object(stop, 'wait', side_effect=wait), \
                patch.object(f3.serial, 'Serial', return_value=stream), \
                patch.object(f3, 'identify', return_value={'profile': 'betaflight'}), \
                patch.object(f3, 'read', side_effect=replies) as read, \
                patch.object(f3, 'atomic_write', side_effect=lambda p, d: emitted.append(d)):
            f3.run(f3.PORT, 'unused')
        self.assertNotIn(151, [call[0][1] for call in read.call_args_list])
        self.assertIsNone(emitted[-2]['sample'].get('sensor_health'))

    def test_inav_gyro_requires_ok_health_and_preserves_optical_flow_bit(self):
        for gyro in range(4):
            with self.subTest(gyro=gyro):
                stop = threading.Event(); emitted = []
                stream = MagicMock(); stream.__enter__.return_value = stream
                replies = [bytes(18), struct.pack('<HHHI', 1, 0, 1 << 5, 0), bytes(6),
                           struct.pack('<ihi', 0, 0, 0), bytes(18),
                           bytes((int(gyro in (0, 1)), gyro, 1, 1, 1, 0, 0, 0, 0))]
                with patch.object(f3, 'STOP', stop), \
                        patch.object(stop, 'wait', side_effect=lambda _: stop.set()), \
                        patch.object(f3.serial, 'Serial', return_value=stream), \
                        patch.object(f3, 'identify', return_value={'profile': 'inav'}), \
                        patch.object(f3, 'read', side_effect=replies), \
                        patch.object(f3, 'atomic_write', side_effect=lambda p, d: emitted.append(d)):
                    f3.run(f3.PORT, 'unused')
                sample = emitted[-2]['sample']
                self.assertEqual(sample['sensors']['gyroscope'], gyro == 1)
                self.assertTrue(sample['sensors']['optical_flow'])
                self.assertFalse(sample['calibrated_for_robot'])
                self.assertFalse(sample['navigation_enabled'])

    def test_malformed_health_does_not_publish_sample(self):
        stop = threading.Event(); emitted = []
        stream = MagicMock(); stream.__enter__.return_value = stream
        replies = [bytes(18), struct.pack('<HHHI', 1, 0, 0, 0), bytes(6),
                   struct.pack('<ihi', 0, 0, 0), bytes(18), b'\0' * 8]
        def wait(_): stop.set()
        with patch.object(f3, 'STOP', stop), patch.object(stop, 'wait', side_effect=wait), \
                patch.object(f3.serial, 'Serial', return_value=stream), \
                patch.object(f3, 'identify', return_value={'profile': 'inav'}), \
                patch.object(f3, 'read', side_effect=replies), \
                patch.object(f3, 'atomic_write', side_effect=lambda p, d: emitted.append(d)):
            f3.run(f3.PORT, 'unused')
        self.assertEqual(emitted[-2]['samples'], 0)
        self.assertNotIn('sampled_at', emitted[-2]['sample'])


if __name__ == '__main__':
    unittest.main()
