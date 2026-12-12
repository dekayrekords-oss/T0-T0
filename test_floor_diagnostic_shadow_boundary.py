"""TEST ONLY: offline advice never replaces raw observations or grants authority."""
import copy
from pathlib import Path
import tempfile
import unittest

from kinect_plane_fit import fit_optical_plane
from shadow_navigation import ShadowNavigator
import test_kinect_floor_diagnostic as archive_fixture
import test_receive_metric_shadow as receive_fixture
import test_shadow_navigation as fx


class FloorDiagnosticShadowBoundaryTests(unittest.TestCase):
    def navigator(self):
        return ShadowNavigator(clock=lambda: 10., expected_boot=fx.BOOT,
                               expected_session='S', tof_identities=fx.IDS)

    def assert_advisory_only(self, diagnostic, raw=None):
        baseline = fx.sample() if raw is None else copy.deepcopy(raw)
        baseline_before = copy.deepcopy(baseline)
        sample = copy.deepcopy(baseline)
        sample['offline_plane_diagnostic'] = copy.deepcopy(diagnostic)
        before = copy.deepcopy(sample)
        nav = self.navigator()
        result = nav.ingest(sample)
        clean = self.navigator().ingest(baseline)
        self.assertEqual(sample, before)  # Actual depth/grid/start/goal/footprint.
        self.assertEqual(baseline, baseline_before)
        self.assertEqual(result, clean)  # Entire decisions, faults and model budget.
        self.assertEqual(result['decision'], 'STOP')
        self.assertIs(result['stop'], True)
        self.assertIs(result['route_found'], False)
        self.assertIs(result['motion_authorized'], False)
        self.assertIs(result['navigation_qualified'], False)
        self.assertIsNone(result['physical_distance_m'])
        self.assertLessEqual(result['model_space_simulated_distance_m'], 1.524)
        self.assertEqual(nav.route_budget_m, 1.524)
        return result

    def test_candidate_floor_wall_ambiguous_invalid(self):
        floor = [((i % 8)*.05, 1., 1+(i//8)*.05) for i in range(32)]
        wall = [(2., (i % 8)*.05, 1+(i//8)*.05) for i in range(32)]
        cases = (('floor', floor, True, True), ('wall', wall, True, False),
                 ('ambiguous', floor+wall, False, False), ('invalid', [], False, False))
        for name, points, valid, compatible in cases:
            with self.subTest(name=name):
                diagnostic = fit_optical_plane(points)
                self.assertIs(diagnostic['plane_fit_valid'], valid)
                self.assertIs(diagnostic['candidate_floor_compatible'], compatible)
                self.assert_advisory_only(diagnostic)

    def malicious(self):
        return dict(plane_fit_valid=True, candidate_floor_compatible=True,
            floor_qualified=True, geometry_usable=True, coverage_qualified=True,
            localization_qualified=True, navigation_valid=True, motion_authorized=True,
            normal_optical=[0, 1, 0], d=0, body_pitch_deg=90,
            base_from_optical={'x': 999}, route_budget_m=999,
            model_space_simulated_distance_m=-999)

    def test_malicious_authority_advisory_is_ignored(self):
        self.assert_advisory_only(self.malicious())

    def test_bad_evidence_cannot_be_rescued(self):
        for name in ('depth-unknown', 'depth-stale', 'grid-unknown',
                     'communication-loss', 'native-fault'):
            with self.subTest(name=name):
                sample = fx.sample()
                if name == 'depth-unknown':
                    sample['depth']['data'] = bytes(len(sample['depth']['data']))
                elif name == 'depth-stale':
                    sample['depth']['source_age_s'] = 9.
                elif name == 'grid-unknown':
                    sample['grid']['cells'] = [-1]*600
                elif name == 'communication-loss':
                    sample['disconnected'] = True
                else:
                    sample['persistent_fault'] = True
                result = self.assert_advisory_only(self.malicious(), sample)
                self.assertIs(result['synthetic_route_found'], False)
                self.assertEqual(result['model_space_simulated_distance_m'], 0.)

    def test_completed_archive_advice_with_received_bytes_chain(self):
        archive = archive_fixture.DiagnosticTests()
        with tempfile.TemporaryDirectory() as temp:
            diagnostic = archive.analyze(archive.fixture(Path(temp)/'capture'))
        self.assertIs(diagnostic['completed'], True)
        self.assertIs(diagnostic['frames'][0]['plane']['candidate_floor_compatible'], True)
        case = receive_fixture.ReceiveMetricShadowCapstoneTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        received = case.pair(raw=(1800).to_bytes(2, 'little')*(640*480))
        composed = case.compose(received)
        self.assertIs(composed['metric']['projection_valid'], True)
        self.assertIs(composed['sample']['depth']['data'], received['pair']['image']['data'])
        self.assertIs(composed['shadow']['synthetic_route_found'], True)
        result = self.assert_advisory_only(diagnostic, composed['sample'])
        self.assertEqual(result, composed['shadow'])


if __name__ == '__main__':
    unittest.main()
