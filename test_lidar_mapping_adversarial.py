"""Independent adversarial contracts for the unqualified diagnostic mapper."""
import copy
import math
import unittest
from unittest.mock import patch
import numpy as np
from lidar_shadow_mapping import LidarShadowMapper, MAX_SCANS
from test_lidar_shadow_mapping import FakeClock, scan


class MappingAdversarialTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.mapper = LidarShadowMapper(clock=self.clock, source_clock=self.clock.source)

    def test_symmetric_anchor_has_no_observable_yaw(self):
        raw = scan(self.clock, ranges=[2.]*360)
        first = self.mapper.ingest(raw)
        self.assertEqual(first['pose_status'], 'ORIGIN_ONLY')
        self.clock.advance(.1)
        out = self.mapper.ingest(scan(self.clock, ranges=[2.]*360))
        self.assertIsNone(out['diagnostic_pose'])
        self.assertEqual(out['accepted'], 1)

    def test_corridor_anchor_does_not_invent_along_wall_motion(self):
        ranges = [1/abs(math.sin(-math.pi+i*math.pi/180))
                  if abs(math.sin(-math.pi+i*math.pi/180)) > .15 else None for i in range(360)]
        self.mapper.ingest(scan(self.clock, ranges=ranges))
        self.clock.advance(.1)
        out = self.mapper.ingest(scan(self.clock, ranges=ranges))
        self.assertIsNone(out['diagnostic_pose'])
        self.assertLessEqual(out['accepted'], 1)

    def test_source_regression_latches_without_auto_recovery(self):
        self.mapper.ingest(scan(self.clock))
        self.clock.wall -= .01
        out = self.mapper.snapshot()
        self.assertTrue(out['fault'])
        self.clock.wall += .2; self.clock.mono += .2
        self.assertIsNone(self.mapper.ingest(scan(self.clock))['diagnostic_pose'])

    def test_source_monotonic_drift_is_not_fresh(self):
        self.mapper.ingest(scan(self.clock))
        self.clock.mono += .06
        self.assertTrue(self.mapper.snapshot()['fault'])

    def test_session_time_bound_rejects_even_fresh_scan(self):
        self.mapper.ingest(scan(self.clock)); self.clock.advance(60.1)
        out = self.mapper.ingest(scan(self.clock))
        self.assertIn('time bound', out['fault'])
        self.assertEqual(out['accepted'], 1)

    def test_scan_count_bound_stops_before_new_match(self):
        self.mapper.ingest(scan(self.clock))
        self.mapper.attempts = MAX_SCANS
        self.clock.advance(.1)
        with patch.object(self.mapper, '_match', side_effect=AssertionError('must not match')):
            out = self.mapper.ingest(scan(self.clock))
        self.assertIn('scan bound', out['fault'])
        self.assertEqual(out['accepted'], 1)

    def test_processing_expiry_cannot_commit_map_or_pose(self):
        self.mapper.ingest(scan(self.clock)); self.clock.advance(.1)
        before = self.mapper.hits.copy(); original = self.mapper._match
        def delay(points):
            result = original(points); self.clock.advance(.51); return result
        with patch.object(self.mapper, '_match', side_effect=delay):
            out = self.mapper.ingest(scan(self.clock, (.05,0,.01)))
        np.testing.assert_array_equal(before, self.mapper.hits)
        self.assertIsNone(out['diagnostic_pose'])
        self.assertEqual(out['accepted'], 1)

    def test_materially_distinct_equal_score_hypotheses_rejected(self):
        self.mapper.ingest(scan(self.clock)); self.clock.advance(.1)
        def solve(points, seed):
            pose = np.array([.04 if seed[0] > 0 else 0., 0., 0.])
            return pose, {'score': 0.001}, points
        with patch.object(self.mapper, '_solve', side_effect=solve):
            out = self.mapper.ingest(scan(self.clock))
        self.assertIn('Ambiguous', out['match_quality']['reason'])
        self.assertIsNone(out['diagnostic_pose'])

    def test_larger_unrecoverable_delta_is_unknown_not_wrong_pose(self):
        self.mapper.ingest(scan(self.clock)); self.clock.advance(.1)
        out = self.mapper.ingest(scan(self.clock, (.35,-.22,.08)))
        self.assertIsNone(out['diagnostic_pose'])
        self.assertEqual(out['accepted'], 1)

    def test_grid_reference_and_origin_do_not_claim_measured_pose(self):
        out = self.mapper.ingest(scan(self.clock))
        self.assertIsNone(out['diagnostic_pose'])
        self.assertTrue(out['frame_id'].startswith('unqualified_lidar_reference/'))
        grid = self.mapper.snapshot(include_grid=True)['diagnostic_grid']
        self.assertEqual(grid['reference_id'], out['reference_id'])
        self.assertEqual(grid['free_cells'], 0)
        self.assertEqual(set(grid['cells']), {-1, 100})
        for flag in ('localization_qualified', 'navigation_qualified', 'source_binding_verified', 'motion_authorized'):
            self.assertFalse(out[flag])

    def test_bad_angles_types_and_duration_never_initialize(self):
        for field,value in [('angle_increment',math.nan),('angle_increment',.5),
                            ('scan_time',.6),('range_min',True),('ranges',[True]*360)]:
            c=FakeClock(); m=LidarShadowMapper(clock=c,source_clock=c.source)
            raw=scan(c);raw[field]=value
            self.assertEqual(m.ingest(raw)['accepted'],0)

    def test_input_and_return_grid_are_detached(self):
        raw=scan(self.clock); before=copy.deepcopy(raw)
        self.mapper.ingest(raw);self.assertEqual(raw,before)
        grid=self.mapper.snapshot(include_grid=True)['diagnostic_grid'];grid['cells'][:]=[0]*len(grid['cells'])
        self.assertNotIn(0,self.mapper.snapshot(include_grid=True)['diagnostic_grid']['cells'])

    def test_new_near_occluder_does_not_become_translation(self):
        self.mapper.ingest(scan(self.clock)); self.clock.advance(.1)
        raw=scan(self.clock)
        raw['ranges'][90:180]=[.6]*90
        before=self.mapper.hits.copy()
        out=self.mapper.ingest(raw)
        self.assertIsNone(out['relative_anchor'])
        np.testing.assert_array_equal(before,self.mapper.hits)

    def test_rejected_scan_age_and_identity_remain_separate(self):
        raw=scan(self.clock); first=self.mapper.ingest(raw)
        self.clock.advance(.1); bad=scan(self.clock,ranges=[None]*360)
        out=self.mapper.ingest(bad)
        self.assertEqual(out['accepted_source_stamp_s'],first['accepted_source_stamp_s'])
        self.assertEqual(out['last_seen_source_stamp_s'],bad['source_stamp_s'])
        self.assertFalse(out['current_scan_fresh'])
        self.assertIsNone(out['relative_anchor'])


if __name__ == '__main__':
    unittest.main()
