import copy
import math
import unittest
from unittest.mock import patch

from lidar_shadow_mapping import LidarShadowMapper
from live_sensor_shadow_run import main, attach_mapping_diagnostics
from nominal_lidar_geometry import build_nominal_transform
from nominal_navigation_preview import nominal_preview, FALSE_FLAGS
from test_lidar_shadow_mapping import FakeClock, scan


CONFIG = dict(reference_id='stock-factory-axis-provisional',
              provenance='Test geometry only; not physical calibration',
              x_m=.0508, y_m=0., yaw_rad=-math.pi / 2, uncertainty_rad=None)
FOOTPRINT = [[-.2, -.2], [.2, -.2], [.2, .2], [-.2, .2]]


class NominalPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clock = FakeClock()
        cls.mapper = LidarShadowMapper(clock=cls.clock, source_clock=cls.clock.source,
                                      session='nominal-test')
        cls.origin = cls.mapper.ingest(scan(cls.clock))
        cls.clock.advance(.1)
        cls.mapper.ingest(scan(cls.clock, (.1, .02, .03)))
        cls.snapshot = cls.mapper.snapshot(include_grid=True)

    def setUp(self):
        self.transform = build_nominal_transform(CONFIG)
        self.source = copy.deepcopy(self.snapshot)

    def preview(self, **kw):
        return nominal_preview(self.source, self.transform, **kw)

    def assert_inhibited(self, out):
        self.assertEqual(out['decision'], 'STOP')
        self.assertEqual(out['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})
        for key in FALSE_FLAGS:
            self.assertIs(out[key], False)

    def test_pose_uses_conjugation_and_not_simple_offset(self):
        out = self.preview()
        self.assertEqual(out['status'], 'PROVISIONAL_PREVIEW_ONLY')
        p, b = self.source['diagnostic_pose'], out['nominal_body_pose']
        self.assertAlmostEqual(b['x_m'], p['y'] + .0508 * (1 - math.cos(p['yaw'])))
        self.assertAlmostEqual(b['y_m'], -p['x'] - .0508 * math.sin(p['yaw']))
        self.assert_inhibited(out)

    def test_rotated_grid_preserves_all_cells_and_input(self):
        before = copy.deepcopy(self.source)
        out = self.preview()
        grid = out['nominal_grid']
        self.assertEqual(grid['cells'], self.source['diagnostic_grid']['cells'])
        self.assertAlmostEqual(grid['origin_x'], -6 + .0508)
        self.assertAlmostEqual(grid['origin_y'], 6)
        self.assertAlmostEqual(grid['origin_yaw'], -math.pi / 2)
        self.assertEqual(grid['free_cells'], 0)
        grid['cells'][0] = 100
        self.assertEqual(self.source, before)

    def test_explicit_route_probe_rejects_unknown_not_cleared_robot_footprint(self):
        out = self.preview(model_goal=[.1, 0., 0.], model_footprint=FOOTPRINT)
        self.assertFalse(out['route_probe']['route_found'])
        self.assertIn('unknown', out['route_probe']['reason'])
        self.assert_inhibited(out)

    def test_origin_is_not_zero_measured_pose(self):
        out = nominal_preview(self.origin, self.transform)
        self.assertIsNone(out['nominal_body_pose'])
        self.assertEqual(out['status'], 'UNAVAILABLE')

    def test_missing_grid_allows_pose_only_not_route(self):
        del self.source['diagnostic_grid']
        self.assertIsNotNone(self.preview()['nominal_body_pose'])
        out = self.preview(model_goal=[0., 0., 0.], model_footprint=FOOTPRINT)
        self.assertEqual(out['status'], 'UNAVAILABLE')

    def test_partial_model_request_withdraws_entire_candidate(self):
        self.assertEqual(self.preview(model_goal=[0., 0., 0.])['status'], 'UNAVAILABLE')

    def test_stale_rejected_fault_or_false_freshness_withdraws_pose(self):
        for patch_ in ({'current_scan_fresh': False}, {'accepted_source_age_s': .501},
                       {'accepted_source_age_s': True}, {'accepted_source_age_s': math.nan},
                       {'pose_status': 'REJECTED'}, {'fault': 'clock regression'},
                       {'last_seen_source_stamp_s': 9999}):
            with self.subTest(patch_=patch_):
                self.source = dict(self.snapshot, **patch_)
                out = self.preview()
                self.assertEqual(out['status'], 'UNAVAILABLE')
                self.assertIsNone(out['nominal_body_pose'])
                self.assertIsNone(out['nominal_grid'])
                self.assert_inhibited(out)

    def test_authority_poisoning_each_flag_is_rejected(self):
        for key in FALSE_FLAGS:
            self.source = dict(self.snapshot, **{key: True})
            self.assertEqual(self.preview()['status'], 'UNAVAILABLE')

    def test_reference_frame_or_anchor_mismatch_is_rejected(self):
        for key, value in [('frame_id', 'base_link'), ('session', '../x'),
                           ('reference_id', 'other'), ('transform_direction', 'inverse')]:
            self.source = dict(self.snapshot, **{key: value})
            self.assertEqual(self.preview()['status'], 'UNAVAILABLE')
        for key, value in [('reference_id', 'other'), ('qualified', True),
                           ('current_scan_stamp_s', 1), ('transform_current_lidar_to_reference', {})]:
            self.source = copy.deepcopy(self.snapshot)
            self.source['relative_anchor'][key] = value
            self.assertEqual(self.preview()['status'], 'UNAVAILABLE')

    def test_grid_poisoning_does_not_create_free_space(self):
        mutations = [('cells', [0] * 57600), ('cells', [True] * 57600),
                     ('cells', []), ('free_cells', False), ('width', True),
                     ('reference_id', 'other'), ('frame_id', 'map'),
                     ('origin_yaw', 0), ('resolution', math.nan),
                     ('origin_x', 10 ** 1000), ('evidence_kind', 'qualified')]
        for key, value in mutations:
            self.source = copy.deepcopy(self.snapshot)
            self.source['diagnostic_grid'][key] = value
            with self.subTest(key=key):
                self.assertEqual(self.preview()['status'], 'UNAVAILABLE')

    def test_bad_transform_is_rejected_without_exception(self):
        out = nominal_preview(self.source, CONFIG)
        self.assertEqual(out['status'], 'UNAVAILABLE')

    def test_runner_requires_mapping_before_runtime_or_ros(self):
        with patch('live_sensor_shadow_run.observe_runtime') as runtime:
            with self.assertRaises(SystemExit):
                main(['--live-read-only', '--expected-boot', 'test',
                      '--expected-fault-sha256', 'test', '--nominal-factory-config', '/missing'])
            runtime.assert_not_called()

    def test_runner_bad_config_exits_before_runtime_or_ros(self):
        with patch('live_sensor_shadow_run.read_bounded', return_value=b'{}'):
            with patch('live_sensor_shadow_run.observe_runtime') as runtime:
                with patch('live_sensor_shadow_run.emit') as emit:
                    result = main(['--live-read-only', '--expected-boot', 'test',
                                   '--expected-fault-sha256', 'test', '--diagnostic-map',
                                   '--nominal-factory-config', '/test'])
                self.assertEqual(result, 2)
                self.assertEqual(emit.call_args.args[0]['decision'], 'STOP')
                runtime.assert_not_called()

    def test_valid_config_reporting_seam_cannot_change_actual_planner(self):
        from test_live_sensor_shadow import Clock, BOOT, HASH, runtime, depth, scan as live_scan, tofs
        from live_sensor_shadow import LiveSensorShadow
        clock = Clock()
        bridge = LiveSensorShadow(clock=lambda: clock.mono, expected_boot=BOOT, session='boundary',
                                  expected_fault_sha256=HASH, source_clock=lambda: clock.source)
        bridge.receive_depth(depth(clock))
        bridge.receive_scan(live_scan(clock))
        with patch.object(bridge.navigator, 'ingest', wraps=bridge.navigator.ingest) as spy:
            result = bridge.evaluate(tofs(clock), runtime())
        before = copy.deepcopy(result)
        attach_mapping_diagnostics(result, {'snapshot': self.source}, self.transform)
        self.assertEqual(result['nominal_body_diagnostic']['status'], 'PROVISIONAL_PREVIEW_ONLY')
        for key, value in before.items():
            self.assertEqual(result[key], value)
        envelope = spy.call_args.args[0]
        for key in ('grid', 'start', 'goal', 'footprint'):
            self.assertIsNone(envelope[key])
        self.assertTrue(envelope['persistent_fault'])
        self.assertEqual(result['decision'], 'STOP')
        self.assertEqual(result['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})


if __name__ == '__main__':
    unittest.main()
