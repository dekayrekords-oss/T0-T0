"""TEST ONLY: received bytes add obstacle hits to an independent synthetic map.

No runtime bridge, calibration, free-space fusion, localization or motion.
The existing capstone fixture supplies pairing/fault/model gates, not truth.
"""
import copy
import unittest
from unittest.mock import patch

import test_receive_metric_shadow as receive_fixture
import test_kinect_metric_projection as metric_fixture
import test_shadow_navigation as shadow_fixture
import kinect_obstacle_overlay as overlay_module
from kinect_obstacle_overlay import overlay_depth_hits
from shadow_navigation import ShadowNavigator


class ReceiveObstacleOverlayTests(unittest.TestCase):
    def setUp(self):
        # Instantiate fixture helpers, not inherited/discovered capstone tests.
        self.receive = receive_fixture.ReceiveMetricShadowCapstoneTests()
        self.receive.setUp()
        self.addCleanup(self.receive.doCleanups)

    def compose(self, received, grid=None):
        """Test-only occupied overlay plus a post-operation native fault gate."""
        h = self.receive
        previous = h.compose(received)
        sample = copy.deepcopy(previous['sample'])
        sample.update(start=(1.55, .25, 0.), goal=(1.95, .25, 0.))
        if grid is not None:
            sample['grid'] = copy.deepcopy(grid)
        initial_grid = copy.deepcopy(sample['grid'])
        overlay = None
        pre = h.adapter.poll()
        sample['persistent_fault'] = sample['persistent_fault'] or pre['fault_latched']
        allowed = (previous['metadata'] is not None and
                   previous['metric']['projection_valid'] and
                   not sample['persistent_fault'])
        if allowed:
            now = h.clock['monotonic_s']
            elapsed = now - sample['captured_at']
            metadata = dict(previous['metadata'])
            for key in ('receipt_age_s', 'source_age_s'):
                metadata[key] += elapsed
            candidate_grid = dict(sample['grid'], age_s=sample['grid']['age_s']+elapsed)
            calibration, expected, _ = metric_fixture.fixture()
            pose = dict(session='S', frame_id='toto_map', boot=expected['boot'],
                        x=0., y=0., yaw=0., age_s=.02+elapsed)
            overlay = overlay_depth_hits(received['pair']['image']['data'],
                ((320, 240),), grid=candidate_grid, pose=pose, metadata=metadata,
                calibration=calibration, expected=expected, expected_map_session='S',
                clock=lambda:h.clock['monotonic_s'])
            returned_at = h.clock['monotonic_s']
        post = h.adapter.poll()
        sample['persistent_fault'] = sample['persistent_fault'] or post['fault_latched']
        if (overlay is None or not overlay['overlay_valid'] or
                sample['persistent_fault']):
            sample['depth'] = None
        else:
            # Re-anchor every independent age once at the final handoff. Overlay
            # grid age already includes its own processing up to returned_at.
            anchor = h.clock['monotonic_s']
            elapsed = anchor - sample['captured_at']
            sample['sensors']['scan']['age_s'] += elapsed
            for board in sample['sensors']['tof']:
                board['age_s'] += elapsed
            for key in ('receipt_age_s', 'source_age_s'):
                sample['depth'][key] += elapsed
            sample['grid'] = dict(overlay['grid'],
                age_s=overlay['grid']['age_s']+anchor-returned_at)
            sample['captured_at'] = anchor
        shadow = ShadowNavigator(clock=lambda:h.clock['monotonic_s'],
            expected_boot=shadow_fixture.BOOT, expected_session='S',
            tof_identities=shadow_fixture.IDS).ingest(sample)
        return dict(previous=previous, initial_grid=initial_grid,
                    overlay=overlay, sample=sample, shadow=shadow)

    def assertStopped(self, out):
        self.assertFalse(out['shadow']['motion_authorized'])
        self.assertFalse(out['shadow']['navigation_qualified'])
        self.assertEqual(out['shadow']['decision'], 'STOP')
        self.assertFalse(out['shadow']['route_found'])
        self.assertIsNone(out['shadow']['physical_distance_m'])

    def test_actual_received_endpoint_blocks_otherwise_free_candidate(self):
        raw = (1800).to_bytes(2, 'little') * (640*480)
        received = self.receive.pair(raw=raw)
        with patch(__name__+'.overlay_depth_hits', wraps=overlay_depth_hits) as overlay, \
                patch('kinect_obstacle_overlay.project_depth_points',
                      wraps=overlay_module.project_depth_points) as project:
            out = self.compose(received)
        self.assertIs(overlay.call_args.args[0], received['pair']['image']['data'])
        self.assertIs(overlay.call_args.args[0], raw)
        self.assertIs(project.call_args.args[0], raw)
        self.assertEqual(project.call_args.kwargs['expected'], metric_fixture.fixture()[1])
        for key,value in received['pair']['factory']['source_claims'].items():
            self.assertEqual(project.call_args.kwargs['metadata'][key], value)
        self.assertTrue(out['overlay']['overlay_valid'], out['overlay'])
        # Baseline with this exact synthetic route and no endpoint overlay.
        baseline = copy.deepcopy(out['sample'])
        baseline['grid'] = out['initial_grid']
        candidate = ShadowNavigator(clock=lambda:self.receive.clock['monotonic_s'],
            expected_boot=shadow_fixture.BOOT, expected_session='S',
            tof_identities=shadow_fixture.IDS).ingest(baseline)
        self.assertTrue(candidate['synthetic_route_found'], candidate)
        self.assertTrue(any(v == 100 for v in out['sample']['grid']['cells']))
        self.assertFalse(out['shadow']['synthetic_route_found'])
        self.assertStopped(out)

    def test_unknown_received_depth_cannot_create_free_cells(self):
        for sequence, value in enumerate((0, 10000), 1):
            received = self.receive.pair(raw=value.to_bytes(2,'little')*(640*480),
                                         sequence=sequence)
            grid = shadow_fixture.sample()['grid']
            grid['cells'] = [-1] * len(grid['cells'])
            out = self.compose(received, grid=grid)
            self.assertTrue(out['overlay']['overlay_valid'], out['overlay'])
            self.assertEqual(out['sample']['grid']['cells'], grid['cells'])
            self.assertFalse(out['shadow']['synthetic_route_found'])
            self.assertStopped(out)

    def test_factory_valid_model_mismatch_never_reaches_overlay(self):
        calibration, _, _ = metric_fixture.fixture()
        model = dict(calibration['model'], reference_distance_mm=101.)
        received = self.receive.pair(model=model)
        self.assertTrue(received['pair_valid'])
        with patch(__name__+'.overlay_depth_hits', side_effect=AssertionError('no gate')):
            out = self.compose(received)
        self.assertIsNone(out['overlay'])
        self.assertIsNone(out['sample']['depth'])
        self.assertStopped(out)

    def test_fault_during_overlay_suppresses_map_handoff_and_keeps_consumption(self):
        received = self.receive.pair()
        original_overlay = overlay_depth_hits
        def fault_after_overlay(*args, **kwargs):
            result = original_overlay(*args, **kwargs)
            self.receive.fault.write_bytes(b'new fault during overlay')
            return result
        with patch(__name__+'.overlay_depth_hits', side_effect=fault_after_overlay):
            out = self.compose(received)
        self.assertTrue(out['overlay']['overlay_valid'])
        self.assertEqual(out['sample']['grid'], out['initial_grid'])
        self.assertIsNone(out['sample']['depth'])
        self.assertTrue(out['sample']['persistent_fault'])
        self.assertFalse(out['shadow']['synthetic_route_found'])
        self.assertEqual(self.receive.ledger.read()['sequence'], 1)
        self.assertStopped(out)

    def test_new_fault_after_previous_compose_blocks_overlay_entry(self):
        received = self.receive.pair()
        original_compose = self.receive.compose
        def compose_then_fault(value):
            result = original_compose(value)
            self.receive.fault.write_bytes(b'between compose and overlay')
            return result
        with patch.object(self.receive, 'compose', side_effect=compose_then_fault), \
                patch(__name__+'.overlay_depth_hits', side_effect=AssertionError('fault')) as overlay:
            out = self.compose(received)
        overlay.assert_not_called()
        self.assertIsNone(out['overlay'])
        self.assertTrue(out['sample']['persistent_fault'])
        self.assertIsNone(out['sample']['depth'])
        self.assertStopped(out)

    def test_stale_detached_pair_never_reaches_overlay(self):
        received = self.receive.pair()
        self.receive.advance(.6)
        with patch(__name__+'.overlay_depth_hits', side_effect=AssertionError('stale')):
            out = self.compose(received)
        self.assertIsNone(out['overlay'])
        self.assertIsNone(out['sample']['depth'])
        self.assertFalse(out['shadow']['synthetic_route_found'])
        self.assertStopped(out)


if __name__ == '__main__':
    unittest.main()
