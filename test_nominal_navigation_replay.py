from pathlib import Path
import math
import tempfile
import unittest

from nominal_navigation_replay import replay, ARCHIVE_SHA, MAX_BYTES

ARCHIVE = 'jetson-install/evidence/live-lidar-mapping-20261015/live-map.jsonl'
CONFIG = dict(reference_id='factory', provenance='model-only', x_m=.0508,
              y_m=0., yaw_rad=-1.5707963267948966, uncertainty_rad=None)


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = replay(ARCHIVE, CONFIG)

    def test_geometry_parity_and_source_pin(self):
        self.assertEqual(self.result['archive_sha256'], ARCHIVE_SHA)
        self.assertEqual(self.result['pose_status_counts'],
                         {'ORIGIN_ONLY': 1, 'MATCHED_UNQUALIFIED': 42, 'STALE': 1})
        self.assertTrue(self.result['final_grid_identical'])
        self.assertLess(self.result['max_pose_component_delta'], 1e-7)

    def test_report_matches_normalized_applied_transform_and_is_detached(self):
        config = dict(CONFIG, yaw_rad=3 * math.pi)
        result = replay(ARCHIVE, config)
        self.assertAlmostEqual(result['nominal_reference']['yaw_rad'], -math.pi)
        config['provenance'] = 'mutated'
        self.assertEqual(result['nominal_reference']['provenance'], 'model-only')

    def test_unknown_cells_never_become_free(self):
        self.assertEqual(self.result['hit_cells'], 738)
        self.assertEqual(self.result['unknown_cells'], 56862)
        self.assertEqual(self.result['free_cells'], 0)
        self.assertEqual(self.result['expected_unknown_route_rejections'], 42)

    def test_all_five_fault_cases_withdraw_pose(self):
        self.assertEqual(len(self.result['fault_cases']), 5)
        for case in self.result['fault_cases'].values():
            self.assertTrue(case['passed'])
            self.assertEqual(case['preview_status'], 'UNAVAILABLE')

    def test_archive_not_live_no_authority_or_actuator(self):
        self.assertIn('offline_archived_not_live', self.result['archive_kind'])
        for key in ('motion_authorized', 'tf_published', 'qualified',
                    'hardware_actuator_connected', 'physical_reference_verified'):
            self.assertIs(self.result[key], False)
        self.assertEqual(self.result['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})

    def test_missing_archive(self):
        with self.assertRaises(FileNotFoundError):
            replay('no-such.jsonl', CONFIG)

    def test_corrupt_archive_rejected_before_json_parsing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'archive'
            path.write_bytes(b'not-json')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                replay(path, CONFIG)

    def test_oversize_archive_rejected_before_reading(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'archive'
            with path.open('wb') as stream:
                stream.truncate(MAX_BYTES + 1)
            with self.assertRaisesRegex(ValueError, 'bounded regular file'):
                replay(path, CONFIG)


if __name__ == '__main__':
    unittest.main()
