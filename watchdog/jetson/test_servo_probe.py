import unittest
from unittest.mock import patch

from watchdog.jetson.heartbeat import WatchdogStatus, frame, parse_frame
from watchdog.jetson.servo_probe import ServoProbe


class FakeSerial:
    def __init__(self):
        self.buffer = bytearray()
        self.writes = []
        self.response = frame("TSP1 RESULT 3 00 -")

    @property
    def in_waiting(self):
        return len(self.buffer)

    def read(self, size):
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data

    def write(self, data):
        self.writes.append(data)
        self.buffer.extend(self.response)
        return len(data)


class ServoProbeTests(unittest.TestCase):
    def setUp(self):
        self.clock = patch("watchdog.jetson.servo_probe.time.monotonic", return_value=10.0)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.serial = FakeSerial()
        self.probe = ServoProbe(self.serial)
        self.serial.buffer.extend(frame("TWS1 1234567890ABCDEF OFF BOOT 0"))
        self.probe.wait_off()

    def test_challenges_do_not_cause_heartbeat_replies(self):
        self.serial.buffer.extend(frame("TWQ1 1234567890ABCDEF 00000001 0123456789ABCDEF"))
        self.assertEqual(self.probe._receive(), [])
        self.assertEqual(self.serial.writes, [])
        self.assertEqual(self.probe.request(3), {"status": 0, "data": ""})
        self.assertEqual([parse_frame(item) for item in self.serial.writes], ["TSP1 PING 3"])

    def test_armed_or_arm_eligible_status_prevents_any_write(self):
        for mode, eligible in (("ARMED", False), ("OFF", True)):
            with self.subTest(mode=mode, eligible=eligible):
                self.probe.status = WatchdogStatus("1234567890ABCDEF", mode, "NONE", eligible)
                with self.assertRaisesRegex(RuntimeError, "ineligible"):
                    self.probe.request(3)
        self.assertEqual(self.serial.writes, [])

    def test_stale_status_prevents_any_write(self):
        self.probe.status_at = 7.0
        with self.assertRaisesRegex(RuntimeError, "fresh"):
            self.probe.request(3)
        self.assertEqual(self.serial.writes, [])

    def test_restart_during_request_is_rejected(self):
        self.serial.response = frame("TWS1 FEDCBA0987654321 OFF BOOT 0")
        with self.assertRaisesRegex(RuntimeError, "restarted"):
            self.probe.request(3)

    def test_wrong_servo_or_wrong_length_is_rejected(self):
        for payload in ("TSP1 RESULT 2 00 -", "TSP1 RESULT 3 00 0102"):
            with self.subTest(payload=payload):
                self.serial.response = frame(payload)
                with self.assertRaisesRegex(RuntimeError, "inconsistent"):
                    self.probe.request(3)

    def test_unknown_registers_and_broadcast_id_are_rejected(self):
        for servo_id, address, length in ((254, None, 0), (3, 0x2A, 2), (3, 0x28, 1)):
            with self.subTest(servo_id=servo_id, address=address):
                with self.assertRaises(ValueError):
                    self.probe.request(servo_id, address, length)
        self.assertEqual(self.serial.writes, [])

    def test_known_read_is_framed_without_raw_passthrough(self):
        self.serial.response = frame("TSP1 RESULT 3 00 03")
        self.assertEqual(self.probe.request(3, 5, 1), {"status": 0, "data": "03"})
        self.assertEqual(parse_frame(self.serial.writes[0]), "TSP1 READ 3 5 1")


if __name__ == "__main__":
    unittest.main()
