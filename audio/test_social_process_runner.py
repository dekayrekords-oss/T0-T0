import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from social_process_runner import run_social_process


class SocialProcessRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cancel = self.root / "cancel.request"
        self.calls = []

    def run_child(self, code, **extra):
        callback = extra.pop("request_stop", lambda: self.calls.append("stop"))
        return run_social_process(
            [sys.executable, "-u", "-c", code], env=os.environ.copy(),
            run_root=self.root, cancel_file=self.cancel, timeout_s=extra.pop("timeout_s", .35),
            request_stop=callback, grace_s=extra.pop("grace_s", .08),
            kill_grace_s=.08, poll_s=.01, **extra,
        )

    def test_normal_ready_and_mission_result(self):
        fifo = self.root / "ready.fifo"
        os.mkfifo(fifo)
        reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, reader)
        mission = "/tmp/auto-mission-normal.json"
        code = (
            "import sys; "
            f"print('READY_FIFO {fifo} handshake `READY deadbeef`', flush=True); "
            f"print('MISSION_RESULT: {mission}', flush=True)"
        )
        result = self.run_child(code)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["ready_written"])
        self.assertEqual(result["mission_file"], mission)
        self.assertFalse(result["physical_stop_confirmed"])
        self.assertEqual(os.read(reader, 128), b"READY deadbeef\n")

    def test_timeout_hung_child_requests_stop_and_never_claims_motion_stopped(self):
        seen = []
        def stop():
            seen.append((self.cancel.exists(), stat.S_IMODE(os.stat(self.cancel).st_mode)))
        result = self.run_child("import time; time.sleep(10)", timeout_s=.05, request_stop=stop)
        self.assertEqual(seen, [(True, 0o600)])
        self.assertEqual(result["stop_trigger"], "timed_out")
        self.assertTrue(result["cancel_file_created"])
        self.assertIn(result["status"], {"terminated_unconfirmed", "killed_unconfirmed"})
        self.assertFalse(result["physical_stop_confirmed"])

    def test_existing_cancel_file_requests_stop_once(self):
        self.cancel.write_text("cancel\n")
        result = self.run_child("import time; time.sleep(10)")
        self.assertEqual(self.calls, [])
        self.assertEqual(result["stop_trigger"], "cancelled_before_spawn")

    def test_cancel_before_ready_never_acks_fifo(self):
        fifo = self.root / "cancelled-ready.fifo"
        os.mkfifo(fifo)
        reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, reader)
        self.cancel.write_text("cancel\n")
        result = self.run_child(
            f"import time; print('READY_FIFO {fifo} handshake `READY deadbeef`', flush=True); time.sleep(10)"
        )
        self.assertEqual(result["stop_trigger"], "cancelled_before_spawn")
        self.assertFalse(result["ready_written"])
        self.assertEqual(os.read(reader, 128), b"")

    def test_force_kills_child_ignoring_term(self):
        timer = threading.Timer(.07, lambda: self.cancel.write_text("cancel\n"))
        timer.start()
        try:
            result = self.run_child(
                "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(10)",
                grace_s=.03,
            )
        finally:
            timer.cancel()
        self.assertEqual(result["status"], "killed_unconfirmed")
        self.assertFalse(result["physical_stop_confirmed"])

    def test_output_is_bounded(self):
        seen = []
        def stop():
            seen.append((self.cancel.exists(), stat.S_IMODE(os.stat(self.cancel).st_mode)))
        result = self.run_child(
            "import sys,time; sys.stdout.write('x'*20000); sys.stdout.flush(); time.sleep(10)",
            max_output_bytes=1024, request_stop=stop,
        )
        self.assertEqual(result["stop_trigger"], "output_limit")
        self.assertEqual(seen, [(True, 0o600)])
        self.assertTrue(result["cancel_file_created"])
        self.assertLessEqual(len(result["nav_tail"]), 24)

    def test_preexisting_cancel_does_not_spawn_child(self):
        self.cancel.write_text("cancel\n")
        os.chmod(self.cancel, 0o600)
        marker = self.root / "should-not-exist"
        result = self.run_child(f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')")
        self.assertEqual(result["status"], "cancelled_before_spawn_unconfirmed")
        self.assertEqual(result["nav_rc"], 4)
        self.assertFalse(marker.exists())
        self.assertEqual(self.calls, [])

    def test_direct_child_exit_does_not_wait_for_descendant_holding_stdout(self):
        code = (
            "import subprocess,sys; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(.5)']); "
            "print('parent done', flush=True)"
        )
        started = time.monotonic()
        result = self.run_child(code, timeout_s=.2)
        self.assertEqual(result["status"], "completed")
        self.assertLess(time.monotonic() - started, .3)

    def test_rejects_nonfinite_deadline(self):
        with self.assertRaises(ValueError):
            self.run_child("pass", timeout_s=float("nan"))

    def test_ready_fifo_outside_run_root_is_not_written(self):
        with tempfile.TemporaryDirectory() as outside:
            fifo = Path(outside) / "outside.fifo"
            os.mkfifo(fifo)
            reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
            try:
                result = self.run_child(
                    f"print('READY_FIFO {fifo} handshake `READY deadbeef`', flush=True)"
                )
                self.assertFalse(result["ready_written"])
                self.assertEqual(os.read(reader, 128), b"")
            finally:
                os.close(reader)


if __name__ == "__main__":
    unittest.main()
