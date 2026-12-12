import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import f3_telemetry as f3
from dashboard import f3_status


class Tests(unittest.TestCase):
    def test_decode(self):
        result = f3.decode(struct.pack('<9h', *range(-4, 5)),
            struct.pack('<HHHI', 550, 1, 39, 0),
            struct.pack('<3h', -123, 45, 271), struct.pack('<ih', -155, 3))
        self.assertEqual(result['gyro_raw'], [-1, 0, 1])
        self.assertEqual(result['attitude_deg'], dict(roll=-12.3, pitch=4.5, yaw=271))
        self.assertEqual(result['barometric_altitude_m'], -1.55)
        self.assertTrue(result['sensors']['magnetometer'])
        self.assertFalse(result['navigation_enabled'])
        self.assertIsNone(result['temperature_c'])

    def test_identity_gate(self):
        board = b'SRF3\0\0\0\0\nSPRACINGF3'
        replies = {1: b'\x00\x01\x28', 2: b'BTFL', 3: b'\x03\x05\x05', 4: board}
        with patch.object(f3, 'msp_query', side_effect=lambda s, c: replies[c]):
            self.assertEqual(f3.identify(None)['board'], 'SPRACINGF3')
            replies[4] = b'AFNA' + board[4:]
            with self.assertRaises(ValueError): f3.identify(None)
            replies[4] = board; replies[3] = b'\x04\x02\x03'
            with self.assertRaises(ValueError): f3.identify(None)

    def test_inav_identity_and_gps(self):
        replies = {1: b'\x00\x02\x04', 2: b'INAV', 3: b'\x02\x05\x02', 4: b'SRF3\0\0\0\0\nSPRACINGF3'}
        with patch.object(f3, 'msp_query', side_effect=lambda s, c: replies[c]):
            self.assertEqual(f3.identify(None)['profile'], 'inav')
        gps = struct.pack('<BBiiHHHH', 2, 10, 334455660, -1121234567, 123, 250, 900, 75)
        decoded = f3.decode_gps(gps, True)
        self.assertFalse(decoded['position_valid'])
        self.assertEqual(decoded['reported_latitude_deg'], 33.445566)
        self.assertEqual(decoded['reported_altitude_m'], 123.)
        nofix = f3.decode_gps(struct.pack('<BBiiHHHH', 0, 0, 1, 2, 3, 4, 5, 6), True)
        self.assertFalse(nofix['position_valid'])
        self.assertIsNone(nofix['latitude_deg'])
        self.assertIsNone(f3.decode_gps(gps, False)['latitude_deg'])
        with self.assertRaises(ValueError): f3.decode_gps(b'\0' * 17)
        with self.assertRaises(ValueError): f3.decode_gps(b'\0' * 19)

    def test_inav_altitude_and_sensor_semantics(self):
        raw = struct.pack('<ihi', 12345, -67, 8901)
        decoded = f3.decode_inav_altitude(raw)
        self.assertEqual(decoded['estimated_z_m'], 123.45)
        self.assertEqual(decoded['estimated_z_velocity_mps'], -0.67)
        self.assertEqual(decoded['barometric_altitude_m'], 89.01)
        with self.assertRaises(ValueError): f3.decode_inav_altitude(raw[:-1])
        with self.assertRaises(ValueError): f3.decode_inav_altitude(raw + b'\0')
        status = struct.pack('<HHHI', 1, 0, (1 << 5) | (1 << 15), 0)
        result = f3.decode(bytes(18), status, bytes(6), raw, 'inav')
        self.assertTrue(result['sensors']['optical_flow'])
        self.assertFalse(result['sensors'].get('gyroscope', False))
        self.assertTrue(result['sensors']['hardware_failure'])
        self.assertIsNone(result['barometric_altitude_m'])

    def test_gps_fix_and_cached_freshness(self):
        for fix in (0, 1, 3):
            gps = struct.pack('<BBiiHHHH', fix, 8, 100000000, 200000000, 10, 2, 3, 4)
            result = f3.decode_gps(gps, True)
            self.assertFalse(result['gps_fresh'])
            self.assertFalse(result['position_valid'])
        two_d = struct.pack('<BBiiHHHH', 1, 8, 100000000, 200000000, 10, 2, 3, 4)
        self.assertFalse(f3.decode_gps(two_d, True)['reported_fix_3d'])
        bad = struct.pack('<BBiiHHHH', 2, 8, 910000000, 200000000, 10, 2, 3, 4)
        self.assertFalse(f3.decode_gps(bad, True)['position_valid'])

    def test_allowlist_and_short_frames(self):
        with patch.object(f3, 'msp_query') as query:
            with self.assertRaises(ValueError): f3.read(None, 214, 0)
            query.assert_not_called()
            query.return_value = b'\0'
            with self.assertRaises(ValueError): f3.read(None, 102, 18)
            query.return_value = None
            with self.assertRaises(ValueError): f3.read(None, 108, 6)

    def test_freshness_and_atomic_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'telemetry.json'
            self.assertFalse(f3_status.load(path, 100)['fresh'])
            data = dict(updated_at=100, connected=True, sample=dict(sampled_at=100))
            f3.atomic_write(path, data)
            self.assertTrue(f3_status.load(path, 101)['fresh'])
            self.assertFalse(f3_status.load(path, 103)['fresh'])
            self.assertFalse(f3_status.load(path, 99)['fresh'])
            data['connected'] = False; f3.atomic_write(path, data)
            self.assertFalse(f3_status.load(path, 101)['fresh'])
            data['connected'] = True; data['sample']['sampled_at'] = 90
            f3.atomic_write(path, data)
            self.assertFalse(f3_status.load(path, 101)['fresh'])
            self.assertEqual(len(list(Path(directory).iterdir())), 1)

    def test_bad_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'telemetry.json'
            for content in ('{', '[]', '{"updated_at": "NaN"}', 'x'*16385):
                path.write_text(content)
                self.assertFalse(f3_status.load(path)['fresh'])

    def test_reader_failure_retries_then_stops(self):
        import threading
        stop = threading.Event()
        emitted = []
        def wait(seconds): stop.set()
        with patch.object(f3, 'STOP', stop), patch.object(stop, 'wait', side_effect=wait), \
                patch.object(f3.serial, 'Serial', side_effect=OSError('Disconnected')), \
                patch.object(f3, 'atomic_write', side_effect=lambda p, d: emitted.append(d)):
            f3.run(f3.PORT, 'unused')
        self.assertFalse(emitted[0]['connected'])
        self.assertEqual(emitted[0]['communication_errors'], 1)
        self.assertIsNone(emitted[0]['sample'])
        self.assertEqual(emitted[-1]['reason'], 'Telemetry reader stopped')

    def test_partial_sample_not_published(self):
        import threading
        from unittest.mock import MagicMock
        stop = threading.Event(); emitted = []
        stream = MagicMock(); stream.__enter__.return_value = stream
        def wait(seconds): stop.set()
        with patch.object(f3, 'STOP', stop), patch.object(stop, 'wait', side_effect=wait), \
                patch.object(f3.serial, 'Serial', return_value=stream), \
                patch.object(f3, 'identify', return_value={'board': 'SPRACINGF3'}), \
                patch.object(f3, 'read', side_effect=[bytes(18), TimeoutError('Timed out')]), \
                patch.object(f3, 'atomic_write', side_effect=lambda p, d: emitted.append(d)):
            f3.run(f3.PORT, 'unused')
        self.assertTrue(all(d['sample'] is None for d in emitted))
        self.assertEqual(emitted[-1]['samples'], 0)
        self.assertEqual(emitted[-1]['communication_errors'], 1)

    def test_wrong_usb_identity_sends_no_msp(self):
        import threading
        from unittest.mock import MagicMock
        stop = threading.Event()
        stream = MagicMock(); stream.__enter__.return_value = stream
        with patch.object(f3, 'STOP', stop), patch.object(stop, 'wait', side_effect=lambda _: stop.set()), \
                patch.object(f3.serial, 'Serial', return_value=stream), \
                patch.object(f3, 'msp_query') as query, patch.object(f3, 'atomic_write'):
            f3.run(f3.PORT, 'unused', lambda _: (_ for _ in ()).throw(ValueError('Wrong USB identity')))
        query.assert_not_called()


if __name__ == '__main__': unittest.main()
