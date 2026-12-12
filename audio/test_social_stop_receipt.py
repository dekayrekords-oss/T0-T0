import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from social_stop_receipt import read_stop_receipt, write_stop_receipt


class StopReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        os.chmod(self.root, 0o700)
        self.cancel = self.root / "cancel.request"
        self.track = "random-track-42"

    @property
    def receipt(self):
        return Path(str(self.cancel) + ".stop.json")

    def test_atomic_private_positive_receipt(self):
        out = write_stop_receipt(self.cancel, track_id=self.track, motion_stopped=True, now=10.0)
        self.assertEqual(out, self.receipt)
        self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o600)
        self.assertTrue(read_stop_receipt(self.cancel, track_id=self.track, now=12.0))
        data = json.loads(out.read_text())
        self.assertEqual(set(data), {"schema", "track_id", "motion_stopped", "observed_at"})
        self.assertNotIn("secret", json.dumps(data).lower())

    def test_false_stale_and_wrong_track_never_confirm(self):
        write_stop_receipt(self.cancel, track_id=self.track, motion_stopped=False, now=10.0)
        self.assertFalse(read_stop_receipt(self.cancel, track_id=self.track, now=10.1))
        write_stop_receipt(self.cancel, track_id=self.track, motion_stopped=True, now=10.0)
        self.assertFalse(read_stop_receipt(self.cancel, track_id="other", now=10.1))
        self.assertFalse(read_stop_receipt(self.cancel, track_id=self.track, now=15.1, max_age=5.0))
        self.assertFalse(read_stop_receipt(self.cancel, track_id=self.track, now=9.9))

    def test_malformed_symlink_or_oversize_is_rejected(self):
        self.receipt.write_text("not json")
        os.chmod(self.receipt, 0o600)
        self.assertFalse(read_stop_receipt(self.cancel, track_id=self.track, now=10.0))
        self.receipt.unlink()
        target = self.root / "target.json"
        target.write_text("{}")
        os.symlink(target, self.receipt)
        self.assertFalse(read_stop_receipt(self.cancel, track_id=self.track, now=10.0))
        self.receipt.unlink()
        self.receipt.write_bytes(b"x" * 4097)
        os.chmod(self.receipt, 0o600)
        self.assertFalse(read_stop_receipt(self.cancel, track_id=self.track, now=10.0))

    def test_requires_private_parent_and_cancel_if_present(self):
        os.chmod(self.root, 0o755)
        with self.assertRaises(ValueError):
            write_stop_receipt(self.cancel, track_id=self.track, motion_stopped=True, now=1.0)
        os.chmod(self.root, 0o700)
        self.cancel.write_text("cancel")
        os.chmod(self.cancel, 0o644)
        with self.assertRaises(ValueError):
            write_stop_receipt(self.cancel, track_id=self.track, motion_stopped=True, now=1.0)


if __name__ == "__main__":
    unittest.main()
