"""Test-only synthetic integration harness; never a runtime or deployment bridge."""
import copy
import json
import unittest

import test_kinect_factory_evidence as factory_fixture
import test_kinect_metric_projection as metric_fixture
import test_shadow_navigation as shadow_fixture
from kinect_factory_evidence import assess_factory_evidence
from kinect_metric_projection import project_depth_points
from shadow_navigation import ShadowNavigator


class FactoryMetricShadowIntegrationTests(unittest.TestCase):
    """No hardware, ROS, serial, camera, network, or physical operation."""

    def factory(self, obj=None, **changes):
        kwargs = dict(expected=factory_fixture.PINS,
                      depth_stamp=factory_fixture.STAMP, receipt_age_s=.01,
                      source_age_s=.02, clock=lambda: 10.)
        kwargs.update(changes)
        return assess_factory_evidence(
            json.dumps(factory_fixture.fixture() if obj is None else obj), **kwargs)

    def metric(self, raw=metric_fixture.RAW, **changes):
        calibration, expected, metadata = metric_fixture.fixture()
        kwargs = dict(calibration=calibration, expected=expected, metadata=metadata,
                      pixels=((320, 240), (420, 290)), clock=lambda: 10.)
        kwargs.update(changes)
        return project_depth_points(raw, **kwargs)

    def navigator(self, **kwargs):
        return ShadowNavigator(clock=lambda: 10., expected_boot=shadow_fixture.BOOT,
                               expected_session='S', tof_identities=shadow_fixture.IDS,
                               **kwargs)

    def compose(self, raw=metric_fixture.RAW, factory_obj=None,
                calibration=None, metadata=None, factory_options=None,
                navigator=None, sample=None):
        """TEST-ONLY gate: factory claims -> conditional metric -> raw planner."""
        factory = self.factory(factory_obj, **(factory_options or {}))
        cal, expected, meta = metric_fixture.fixture()
        if calibration is not None:
            cal = calibration
        if metadata is not None:
            meta = metadata
        claims_match = (factory['factory_contract_valid'] and
                        factory['source_claims'] ==
                        {k: expected[k] for k in ('serial', 'boot', 'session', 'driver_sha256')} and
                        factory['model'] == cal.get('model'))
        metric = (self.metric(raw, calibration=cal, expected=expected, metadata=meta)
                  if claims_match else dict(projection_valid=False, points=[]))
        sample = copy.deepcopy(shadow_fixture.sample() if sample is None else sample)
        sample['depth']['data'] = raw
        if not (claims_match and metric['projection_valid']):
            sample['depth'] = None
        return factory, metric, (self.navigator() if navigator is None else navigator).ingest(sample)

    def assert_stopped(self, out):
        self.assertIs(out['motion_authorized'], False)
        self.assertIs(out['stop'], True)
        self.assertEqual(out['decision'], 'STOP')
        self.assertIsNone(out['physical_distance_m'])

    def test_consistent_factory_and_metric_claims_remain_non_authoritative(self):
        factory, metric, shadow = self.compose()
        self.assertTrue(factory['factory_contract_valid'])
        self.assertTrue(metric['projection_valid'])
        self.assert_stopped(shadow)
        self.assertTrue(shadow['synthetic_route_found'])
        for out in (factory, metric):
            for key in ('source_binding_verified', 'geometry_usable',
                        'coverage_qualified', 'navigation_valid', 'motion_authorized'):
                self.assertIs(out[key], False)

    def test_missing_model_or_mount_never_gets_fabricated(self):
        missing_model = factory_fixture.fixture()
        missing_model.pop('model')
        self.assertFalse(self.factory(missing_model)['factory_contract_valid'])
        calibration, expected, metadata = metric_fixture.fixture()
        calibration['transform'] = None
        _, out, shadow = self.compose(factory_obj=missing_model,
                                      calibration=calibration, metadata=metadata)
        self.assertFalse(out['projection_valid']); self.assertEqual(out['points'], [])
        self.assert_stopped(shadow); self.assertFalse(shadow['synthetic_route_found'])

    def test_valid_factory_model_mismatch_blocks_metric_and_shadow(self):
        for field, value in (('reference_distance_mm', 101.),
                             ('reference_pixel_size_mm', .11)):
            with self.subTest(field=field):
                obj = factory_fixture.fixture()
                obj['model'][field] = value
                self.assertTrue(self.factory(obj)['factory_contract_valid'])
                factory, metric, shadow = self.compose(factory_obj=obj)
                self.assertTrue(factory['factory_contract_valid'])
                self.assertFalse(metric['projection_valid'])
                self.assertEqual(metric['points'], [])
                self.assert_stopped(shadow)
                self.assertFalse(shadow['synthetic_route_found'])

    def test_source_session_and_stamp_mismatch_are_rejected_across_pipeline(self):
        obj = factory_fixture.fixture(); obj['session'] = 'different'
        self.assertFalse(self.factory(obj)['factory_contract_valid'])
        for malformed in (obj, dict(factory_fixture.fixture(), stamp=dict(sec=123,nanosec=457))):
            _, metric, shadow = self.compose(factory_obj=malformed)
            self.assertFalse(metric['projection_valid'])
            self.assert_stopped(shadow); self.assertFalse(shadow['synthetic_route_found'])
        obj = factory_fixture.fixture(); obj['stamp']['nanosec'] += 1
        self.assertFalse(self.factory(obj)['factory_contract_valid'])
        calibration, expected, metadata = metric_fixture.fixture()
        metadata['session'] = 'different'
        _, metric, shadow = self.compose(calibration=calibration, metadata=metadata)
        self.assertFalse(metric['projection_valid'])
        self.assert_stopped(shadow); self.assertFalse(shadow['synthetic_route_found'])

    def test_stale_duplicate_evidence_is_stop_and_not_replayed(self):
        obj = factory_fixture.fixture()
        self.assertTrue(self.factory(obj)['factory_contract_valid'])
        self.assertFalse(self.factory(obj, after_sequence=1)['factory_contract_valid'])
        self.assertFalse(self.factory(obj, source_age_s=.50001)['factory_contract_valid'])
        for options in (dict(after_sequence=1), dict(source_age_s=.50001)):
            _, metric, shadow = self.compose(factory_options=options)
            self.assertFalse(metric['projection_valid'])
            self.assert_stopped(shadow); self.assertFalse(shadow['synthetic_route_found'])
        navigator = self.navigator()
        first = navigator.ingest(shadow_fixture.sample())
        duplicate = navigator.ingest(shadow_fixture.sample())
        self.assert_stopped(first); self.assert_stopped(duplicate)
        self.assertIsNotNone(duplicate['fault'])

    def test_unknown_or_saturated_depth_blocks_synthetic_planner(self):
        for value in (0, 10000):
            raw = value.to_bytes(2, 'little') * (640 * 480)
            _, metric_out, out = self.compose(raw)
            self.assertTrue(metric_out['projection_valid'])
            self.assertEqual(metric_out['points'][0]['status'], 'unknown')
            self.assert_stopped(out)
            self.assertFalse(out['synthetic_route_found'])

    def test_disconnect_and_persistent_fault_remain_latched(self):
        for flag in ('disconnected', 'persistent_fault'):
            navigator = self.navigator()
            first = navigator.ingest(shadow_fixture.sample(**{flag: True}))
            second = navigator.ingest(shadow_fixture.sample(2))
            self.assert_stopped(first); self.assert_stopped(second)
            self.assertEqual(second['fault'], first['fault'])

    def test_conditional_metrics_can_feed_raw_sensor_planner_only(self):
        _, metric, out = self.compose(navigator=self.navigator(route_budget_m=1.524))
        self.assertTrue(metric['projection_valid'])
        self.assert_stopped(out)
        self.assertTrue(out['synthetic_route_found'])
        self.assertIsNone(out['physical_distance_m'])
        self.assertAlmostEqual(out['model_space_simulated_distance_m'], .3)
        self.assertIs(metric['motion_authorized'], False)

    def test_full_frame_planner_budget_is_cumulative_and_bounded(self):
        navigator = self.navigator(route_budget_m=1.524)
        start = (.35, .35, 0.)
        for seq in range(1, 5):
            goal = (start[0] + .3, .35, 0.)
            _, _, out = self.compose(navigator=navigator,
                                    sample=shadow_fixture.sample(seq, start=start, goal=goal))
            self.assert_stopped(out)
            self.assertTrue(out['synthetic_route_found'])
            start = goal
        self.assertAlmostEqual(navigator.model_space_simulated_distance_m, 1.2)
        _, _, out = self.compose(navigator=navigator,
            sample=shadow_fixture.sample(5, start=start, goal=(start[0] + .4, .35, 0.)))
        self.assert_stopped(out)
        self.assertFalse(out['synthetic_route_found'])
        self.assertLessEqual(navigator.model_space_simulated_distance_m, 1.524)


if __name__ == '__main__':
    unittest.main()
