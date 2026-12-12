import json
import os
import pty
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from watchdog.jetson import heartbeat


SESSION_A = "0123456789ABCDEF"
SESSION_B = "FEDCBA9876543210"


def challenge(session, nonce, sequence):
    return heartbeat.frame(f"TWQ1 {session} {sequence:08X} {nonce}")


def status(session, mode="OFF", reason="BOOT", can_arm="0"):
    return heartbeat.frame(f"TWS1 {session} {mode} {reason} {can_arm}")


class FakeSerial:
    def __init__(self, incoming=b""):
        self.incoming = bytearray(incoming)
        self.writes = []
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.incoming)

    def read(self, amount):
        result = bytes(self.incoming[:amount])
        del self.incoming[:amount]
        return result

    def write(self, value):
        self.writes.append(value)
        return len(value)

    def close(self):
        self.closed = True


class ShortWrite(FakeSerial):
    def write(self, value):
        self.writes.append(value)
        return len(value) - 1


class PortInfo:
    def __init__(self, device, vid):
        self.device, self.vid = device, vid


class ConstructedSerial:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.events = []
        self.opened = False

    def __setattr__(self, name, value):
        if name in ("dtr", "rts", "port") and "events" in self.__dict__:
            self.events.append((name, value))
        super().__setattr__(name, value)

    def open(self):
        self.events.append(("open", None))
        self.opened = True

    def close(self):
        self.events.append(("close", None))


class SerialModule:
    def __init__(self):
        self.instances = []

    def Serial(self, **kwargs):
        instance = ConstructedSerial(**kwargs)
        self.instances.append(instance)
        return instance


class MemoryLogger:
    def __init__(self):
        self.messages = []

    def info(self, message, *args):
        self.messages.append(message % args)


class HeartbeatTests(unittest.TestCase):
    def test_frame_schema_crc_and_line_bound(self):
        good = challenge(SESSION_A, "A" * 16, 1)
        self.assertEqual(heartbeat.parse_frame(good), f"TWQ1 {SESSION_A} 00000001 {'A' * 16}")
        self.assertIsNone(heartbeat.parse_frame(good[:-3] + b"000\n"))
        self.assertIsNone(heartbeat.parse_frame(b"TWS1 x 00000000\n"))
        with self.assertRaises(ValueError):
            heartbeat.frame("X" * 120)
        self.assertIsNone(heartbeat.parse_challenge("TWQ1  " + SESSION_A + " 00000001 " + "A" * 16))
        self.assertIsNone(heartbeat.parse_challenge("TWQ1 " + SESSION_A.lower() + " 00000001 " + "A" * 16))
        self.assertIsNone(heartbeat.parse_status(f"TWS1 {SESSION_A} ON BOOT 1"))
        self.assertIsNone(heartbeat.parse_status(f"TWS1 {SESSION_A} OFF BAD_REASON 0"))

    def test_partial_overflow_resynchronizes_and_replies_once(self):
        serial = FakeSerial()
        client = heartbeat.Client(serial, heartbeat.Health(None))
        valid = challenge(SESSION_A, "A" * 16, 9)
        client.handle(b"x" * 129 + b"\n" + valid[:10])
        self.assertEqual(serial.writes, [])
        client.handle(valid[10:])
        self.assertEqual(len(serial.writes), 1)
        self.assertIn(b"00000009", serial.writes[0])
        client.handle(valid)
        self.assertEqual(len(serial.writes), 1)

    def test_backlog_drains_to_latest_challenge_bounded(self):
        entries = b"".join(challenge(SESSION_A, f"{number:016X}", number) for number in range(1, 50))
        serial = FakeSerial(entries)
        client = heartbeat.Client(serial, heartbeat.Health(None))
        client.handle(client.read_batch())
        self.assertEqual(len(serial.writes), 1)
        self.assertIn(b"00000031", serial.writes[0])
        self.assertEqual(len(serial.incoming), 0)

    def test_cap_overflow_discards_stale_batch_and_resynchronizes(self):
        entries = b"".join(challenge(SESSION_A, f"{number:016X}", number) for number in range(1, 90))
        serial = FakeSerial(entries)
        client = heartbeat.Client(serial, heartbeat.Health(None))
        client.parser.feed(b"partial")
        self.assertIsNone(client.read_batch())
        self.assertEqual(serial.writes, [])
        self.assertEqual(client.parser.feed(challenge(SESSION_B, "B" * 16, 1)), [f"TWQ1 {SESSION_B} 00000001 {'B' * 16}"])

    def test_latest_session_is_selected_and_old_boot_cannot_replay(self):
        serial = FakeSerial()
        client = heartbeat.Client(serial, heartbeat.Health(None))
        client.handle(challenge(SESSION_A, "A" * 16, 1) + challenge(SESSION_B, "B" * 16, 1))
        self.assertEqual(len(serial.writes), 1)
        self.assertIn(SESSION_B.encode(), serial.writes[0])
        client.handle(challenge(SESSION_A, "C" * 16, 2))
        self.assertEqual(len(serial.writes), 1)
        client.handle(challenge(SESSION_B, "D" * 16, 2))
        self.assertEqual(len(serial.writes), 2)

    def test_sequence_wrap_and_duplicate_nonce(self):
        serial = FakeSerial()
        client = heartbeat.Client(serial, heartbeat.Health(None))
        client.handle(challenge(SESSION_A, "A" * 16, 0xFFFFFFFF))
        client.handle(challenge(SESSION_A, "B" * 16, 0))
        client.handle(challenge(SESSION_A, "C" * 16, 0xFFFFFFFF))
        self.assertEqual(len(serial.writes), 2)
        self.assertIn(b"00000000", serial.writes[-1])

    def test_status_is_validated_and_only_changed_states_log(self):
        serial = FakeSerial()
        logger = MemoryLogger()
        client = heartbeat.Client(serial, heartbeat.Health(None), logger)
        client.handle(status(SESSION_A) + status(SESSION_A) + status(SESSION_A, "OFF", "TIMEOUT", "0"))
        self.assertEqual(len(logger.messages), 2)
        client.handle(heartbeat.frame(f"TWS1 {SESSION_A} ARMED BOOT 1"))
        self.assertEqual(len(logger.messages), 3)
        self.assertEqual(serial.writes, [])

    def test_new_status_in_same_batch_invalidates_old_challenge(self):
        serial = FakeSerial()
        client = heartbeat.Client(serial, heartbeat.Health(None))
        client.handle(challenge(SESSION_A, "A" * 16, 1) + status(SESSION_B))
        self.assertEqual(serial.writes, [])
        client.handle(challenge(SESSION_B, "B" * 16, 1))
        self.assertEqual(len(serial.writes), 1)
        self.assertIn(SESSION_B.encode(), serial.writes[0])

    def test_health_rejects_all_malformed_values_and_fifo(self):
        bad = [
            b"not json",
            b'{"healthy": false, "timestamp": 1}',
            b'{"healthy": 1, "timestamp": 1}',
            b'{"healthy": true, "timestamp": true}',
            b'{"healthy": true, "timestamp": "1"}',
            b'{"healthy": true, "timestamp": NaN}',
            b'{"healthy": true, "timestamp": Infinity}',
            b"\xff",
            b'{"healthy": true, "timestamp": ' + b"1" * 4100 + b"}",
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "health.json"
            health = heartbeat.Health(str(path), 1.0)
            for document in bad:
                path.write_bytes(document)
                self.assertFalse(health.ok(), document)
            path.write_text(json.dumps({"healthy": True, "timestamp": time.time() + 0.01}))
            self.assertFalse(health.ok())
            path.write_text(json.dumps({"healthy": True, "timestamp": time.time()}))
            self.assertTrue(health.ok())
            fifo = Path(directory) / "health.fifo"
            os.mkfifo(fifo)
            self.assertFalse(heartbeat.Health(str(fifo)).ok())

    def test_short_write_is_serial_failure(self):
        client = heartbeat.Client(ShortWrite(), heartbeat.Health(None))
        with self.assertRaisesRegex(OSError, "short serial write"):
            client.handle(challenge(SESSION_A, "A" * 16, 1))

    def test_health_freshness_boundary_missing_and_nonregular(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "health.json"
            health = heartbeat.Health(str(path), 1.0)
            self.assertFalse(health.ok())
            self.assertFalse(heartbeat.Health(directory).ok())
            with mock.patch.object(heartbeat.time, "time", return_value=1000.0):
                for timestamp, expected in ((999.0, True), (998.999, False),
                                            (1000.0, True), (1000.001, False)):
                    path.write_text(json.dumps({"healthy": True, "timestamp": timestamp}))
                    self.assertEqual(health.ok(), expected, timestamp)

    def test_native_port_must_match_vid_but_by_id_realpath_is_accepted(self):
        module = SerialModule()
        with mock.patch("watchdog.jetson.heartbeat.os.path.realpath", side_effect=lambda path: "/dev/ttyACM0" if "by-id" in path else path):
            connection = heartbeat.open_serial("/dev/serial/by-id/toto", serial_module=module,
                                               ports=[PortInfo("/dev/ttyACM0", 0x303A)])
        self.assertIs(connection, module.instances[0])
        self.assertEqual(connection.events[:4], [("dtr", True), ("rts", False),
                                                  ("port", "/dev/serial/by-id/toto"), ("open", None)])
        self.assertFalse(connection.kwargs["rtscts"])
        self.assertFalse(connection.kwargs["xonxoff"])
        self.assertTrue(connection.kwargs["exclusive"])
        wrong = SerialModule()
        with self.assertRaises(OSError):
            heartbeat.open_serial("/dev/ttyACM9", serial_module=wrong, ports=[PortInfo("/dev/ttyACM9", 0x1234)])
        self.assertEqual(wrong.instances, [])

    def test_bench_pty_is_real_and_cli_rejects_bad_max_age(self):
        master, slave = pty.openpty()
        try:
            path = os.ttyname(slave)
            self.assertTrue(heartbeat._strict_pty_path(path))
            self.assertFalse(heartbeat._strict_pty_path(path + "-not-a-pty"))
        finally:
            os.close(master)
            os.close(slave)
        for value in ("0", "-1", "nan", "inf"):
            with self.assertRaises(SystemExit):
                heartbeat._parse_args(["--port", "/dev/null", "--health-max-age", value])

    def test_close_is_prompt(self):
        serial = FakeSerial()
        client = heartbeat.Client(serial, heartbeat.Health(None))
        client.close()
        self.assertTrue(client.stop)
        self.assertTrue(serial.closed)

    def test_signal_during_open_skips_client_run(self):
        serial = FakeSerial()
        handlers = {}

        def register(which, handler):
            handlers[which] = handler

        def opening(*_args):
            handlers[heartbeat.signal.SIGTERM]()
            return serial

        with mock.patch("watchdog.jetson.heartbeat.signal.signal", side_effect=register), \
             mock.patch("watchdog.jetson.heartbeat.open_serial", side_effect=opening), \
             mock.patch.object(heartbeat.Client, "run") as run:
            self.assertEqual(heartbeat.main(["--port", "/dev/ttyACM99"]), 0)
        run.assert_not_called()
        self.assertTrue(serial.closed)


if __name__ == "__main__":
    unittest.main()
