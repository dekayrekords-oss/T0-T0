import unittest
from unittest.mock import patch
from watchdog.jetson.arm_imu import Monitor, parse_imu
from watchdog.jetson.heartbeat import frame
from watchdog.jetson.test_servo_probe import FakeSerial

class ArmImuTests(unittest.TestCase):
    def test_conversion_and_fresh_ready(self):
        x=parse_imu("TSI1 READY 6A 6C 4 100 2 0 NONE 010002000300040005000600",102)
        self.assertTrue(x["healthy"]); self.assertAlmostEqual(x["gyro_rad_s"][0], .00875*3.141592653589793/180)
    def test_rejects_malformed_and_stale(self):
        self.assertIsNone(parse_imu("TSI1 READY 6A 6C 1 1 1 0 NONE BAD",2))
        self.assertFalse(parse_imu("TSI1 READY 6A 6C 1 1 301 0 NONE 000000000000000000000000",2)["healthy"])
    def test_error_is_not_healthy(self):
        self.assertFalse(parse_imu("TSI1 STALE 6A 6C 1 1 1 2 STALE 000000000000000000000000",2)["healthy"])

    def test_numeric_identity_and_raw_bounds(self):
        valid = 'TSI1 READY 6A 6C 1 100 2 0 NONE 000000000000000000000000'
        for bad in (valid.replace('6C', '00'), valid.replace('6A', '69'),
                    valid.replace(' 100 ', ' 4294967296 '), valid.replace(' 100 ', ' -1 '),
                    valid[:-1] + 'G'):
            self.assertIsNone(parse_imu(bad))

    @patch('watchdog.jetson.arm_imu.time.monotonic', return_value=10.0)
    def test_passive_monitor_does_not_answer_challenges(self, _clock):
        connection = FakeSerial()
        connection.buffer.extend(frame('TWS1 1234567890ABCDEF OFF BOOT 0'))
        connection.buffer.extend(frame('TWQ1 1234567890ABCDEF 00000001 0123456789ABCDEF'))
        connection.buffer.extend(frame('TSI1 READY 6A 6C 1 100 2 0 NONE 000000000000000000000000'))
        monitor = Monitor(connection)
        while connection.buffer: monitor.receive()
        self.assertTrue(monitor.result(1)['healthy'])
        self.assertEqual(connection.writes, [])

    @patch('watchdog.jetson.arm_imu.time.monotonic', return_value=10.0)
    def test_duplicate_sample_fault_replaces_healthy_report(self, _clock):
        connection = FakeSerial()
        monitor = Monitor(connection)
        for state, reason in [('READY', 'NONE'), ('STALE', 'IO')]:
            connection.buffer.extend(frame('TWS1 1234567890ABCDEF OFF BOOT 0'))
            connection.buffer.extend(frame(f'TSI1 {state} 6A 6C 1 100 2 0 {reason} 000000000000000000000000'))
            while connection.buffer: monitor.receive()
        self.assertFalse(monitor.result(1)['healthy'])
        self.assertEqual(monitor.new_samples, 1)

    @patch('watchdog.jetson.arm_imu.time.monotonic', return_value=10.0)
    def test_lost_telemetry_or_watchdog_status_is_unhealthy(self, clock):
        connection = FakeSerial()
        monitor = Monitor(connection)
        connection.buffer.extend(frame('TWS1 1234567890ABCDEF OFF BOOT 0'))
        connection.buffer.extend(frame('TSI1 READY 6A 6C 1 100 2 0 NONE 000000000000000000000000'))
        while connection.buffer: monitor.receive()
        clock.return_value = 10.6
        self.assertFalse(monitor.result(1)['healthy'])

    def test_unsafe_or_changed_watchdog_epoch_aborts(self):
        for status in ('TWS1 1234567890ABCDEF ARMED NONE 0', 'TWS1 1234567890ABCDEF OFF NONE 1'):
            connection = FakeSerial()
            connection.buffer.extend(frame(status))
            with self.assertRaises(RuntimeError): Monitor(connection).receive()
        connection = FakeSerial()
        monitor = Monitor(connection)
        connection.buffer.extend(frame('TWS1 1234567890ABCDEF OFF BOOT 0'))
        monitor.receive()
        connection.buffer.extend(frame('TWS1 FEDCBA0987654321 OFF BOOT 0'))
        with self.assertRaisesRegex(RuntimeError, 'restarted'): monitor.receive()

if __name__ == "__main__": unittest.main()
