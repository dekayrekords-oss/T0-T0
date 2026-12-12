import importlib.util
import math
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("jetson-install") / "sample-kinect-tilt.py"
SPEC = importlib.util.spec_from_file_location("sample_kinect_tilt", MODULE_PATH)
tilt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tilt)


NOW = 1_700_000_000.0


def sample(**changes):
    value = {
        "schema": "toto-kinect-tilt-v1",
        "boot_id": tilt.BOOT,
        "camera_serial": tilt.SERIAL,
        "valid": True,
        "read_only": True,
        "geometry_usable": False,
        "navigation_valid": False,
        "motion_authorized": False,
        "angle_reference_unqualified": True,
        "observed_at_unix": NOW - 0.1,
        "angle_deg": 12.0,
        "sample_id": 1,
        "status": 0,
        "at_limit": False,
        "raw10": [0, 1, 2, 3, 4, 5, 6, 7, 24, 0],
    }
    value.update(changes)
    return value


class KinectTiltSampleTests(unittest.TestCase):
    def assert_rejected(self, expected, **changes):
        with self.assertRaisesRegex(ValueError, expected):
            tilt.checked(sample(**changes), NOW, previous_id=0)

    def test_valid_pinned_boot_serial_sample_is_accepted(self):
        result = tilt.checked(sample(), NOW)
        self.assertEqual(result["receive_age_s"], 0.1)
        self.assertEqual(result["sample_id"], 1)

    def test_stale_and_future_timestamps_are_rejected(self):
        self.assert_rejected("stale_or_future", observed_at_unix=NOW - 2.51)
        self.assert_rejected("stale_or_future", observed_at_unix=NOW + 0.26)

    def test_bool_and_nonfinite_angle_or_timestamp_are_rejected(self):
        for field, value in (("angle_deg", True), ("angle_deg", math.nan),
                             ("angle_deg", math.inf), ("observed_at_unix", True),
                             ("observed_at_unix", math.nan), ("observed_at_unix", math.inf)):
            with self.subTest(field=field, value=value):
                self.assert_rejected("angle" if field == "angle_deg" else "stale_or_future",
                                     **{field: value})

    def test_nonadvancing_and_bool_sample_ids_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "sequence"):
            tilt.checked(sample(sample_id=1), NOW, previous_id=1)
        self.assert_rejected("sequence", sample_id=0)
        self.assert_rejected("sequence", sample_id=True)
        with self.assertRaisesRegex(ValueError, "sequence"):
            tilt.checked(sample(sample_id=2), NOW, previous_id=2)

    def test_schema_identity_authority_and_reference_flags_are_rejected(self):
        cases = (("schema", {"schema": "wrong"}),
                 ("identity", {"boot_id": "wrong"}),
                 ("identity", {"camera_serial": "wrong"}),
                 ("invalid_read", {"valid": False}),
                 ("invalid_read", {"read_only": False}),
                 ("authority", {"geometry_usable": True}),
                 ("authority", {"navigation_valid": True}),
                 ("authority", {"motion_authorized": True}),
                 ("unqualified_reference_flag", {"angle_reference_unqualified": False}))
        for reason, changes in cases:
            with self.subTest(reason=reason, changes=changes):
                self.assert_rejected(reason, **changes)

    def test_bad_raw_length_values_angle_and_status_are_rejected(self):
        cases = (("raw10", []), ("raw10", [0] * 9), ("raw10", [0] * 11),
                 ("raw10", [0] * 8 + [256, 0]), ("raw10", [0] * 8 + [True, 0]),
                 ("raw_angle_or_status", [0] * 8 + [25, 0]),
                 ("raw_angle_or_status", [0] * 8 + [24, 1]),
                 ("head_not_stopped_or_limit", {"status": 1}),
                 ("head_not_stopped_or_limit", {"at_limit": True}))
        for reason, value in cases:
            with self.subTest(reason=reason, value=value):
                changes = value if isinstance(value, dict) else {"raw10": value}
                if reason.startswith("head_"):
                    changes = value
                self.assert_rejected(reason, **changes)

    def test_native_limit_and_moving_statuses_are_rejected(self):
        for status, at_limit in ((1, False), (0, True), (1, True), (4, False)):
            with self.subTest(status=status, at_limit=at_limit):
                self.assert_rejected("head_not_stopped_or_limit", status=status,
                                     at_limit=at_limit)


if __name__ == "__main__":
    unittest.main()
