"""Frozen upright/background replay boundaries; diagnostics never authorize motion."""
import copy, hashlib, json, unittest
from pathlib import Path
from sensor_coverage_replay import analyze_native_coverage, AUTHORITY
from shadow_navigation import ShadowNavigator
import test_shadow_navigation as fx

ROOT = Path(__file__).parent / 'jetson-install/evidence'
BOOT = '3f857dfa-8e4a-4add-9b59-c7df09909257'
FAULT = '4a9691fadcc8b72d276378bce655b06475a09b17f817b10adfcec7ac9f5549f7'
TARGET = ROOT / 'near-centre-upright-20261016T1736Z/near-centre-upright.jsonl'
BACKGROUND = ROOT / 'upright-background-20261016T1747Z/upright-background.jsonl'
PINS = {'target': '24a6e16649a8911ecd2bc0b2631fc42802a53c6afcc31286bbb59052157b989d', 'background': 'd13adc9554eef8b1d454d98664a64818d8c2cfae68aa69d19d1a38586d5bd3d2'}
IDS = {'robot_right': 'E66554A14B174023', 'robot_left': 'E66554A14B623A23'}

class UprightPairArchiveBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = {}
        for name, path in (('target', TARGET), ('background', BACKGROUND)):
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != PINS[name]: raise AssertionError('Archive changed: '+name)
            cls.raw[name] = raw

    def replay(self, name, digest=None):
        return analyze_native_coverage(self.raw[name], expected_sha256=digest or PINS[name], expected_boot=BOOT, expected_fault_sha256=FAULT, expected_tof_identities=IDS)

    def test_real_pair_preserves_withheld_faults_and_false_authority(self):
        target, background = self.replay('target'), self.replay('background')
        self.assertEqual((target['records'], target['tof']['tof_right']['valid_samples'], target['tof']['tof_right']['withheld_sequences']), (18, 17, [11]))
        self.assertEqual((background['records'], background['tof']['tof_right']['valid_samples'], background['tof']['tof_right']['withheld_samples']), (18, 18, 0))
        self.assertEqual(target['saved_planner_faults'], background['saved_planner_faults'])
        self.assertEqual(target['saved_planner_faults'], ['Malformed, stale, replayed or changed source/clock contract'])
        for report in (target, background):
            self.assertEqual(report['decision'], 'STOP'); self.assertEqual(report['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})
            self.assertTrue(all(report[k] is False for k in AUTHORITY)); self.assertIsNone(report['common_metric_grid'])
            self.assertFalse(report['free_space_inferred']); self.assertFalse(report['physical_blindspot_claim'])
            self.assertEqual(report['kinect']['valid_samples'], 18)

    def test_withheld_is_not_an_optical_unknown_sample(self):
        for name in ('target', 'background'):
            for layer in self.replay(name)['tof'].values():
                for zone in layer['zones']:
                    self.assertEqual(zone['known_count'] + zone['unknown_count'], layer['valid_samples'])
                self.assertEqual(layer['valid_samples'] + layer['withheld_samples'], 18)
        self.assertEqual(self.replay('target')['tof']['tof_right']['valid_samples'], 17)

    def test_payload_valid_does_not_mean_floor_or_target_identified(self):
        for name, valid_range in (('target', (2983, 3295)), ('background', (233816, 238292))):
            # Exact hash-checked saved rows; these counts are not target segmentation.
            rows = [json.loads(line) for line in self.raw[name].splitlines()][:-2]
            counts = [row['native_obstacle_view']['layers']['kinect']['valid_pixels'] for row in rows]
            self.assertEqual((min(counts), max(counts)), valid_range)
            layer = self.replay(name)['kinect']
            self.assertEqual(layer['valid_samples'], 18)
            self.assertIs(layer['physical_floor_identified'], False)
            self.assertIs(layer['raw_depth_archived'], False)
            self.assertIs(layer['common_frame_projection'], False)

    def test_wrong_digest_rejected(self):
        for name in ('target', 'background'):
            with self.subTest(name=name), self.assertRaises(ValueError): self.replay(name, '0' * 64)

    def test_advisory_comparison_ignored_by_shadow_navigator(self):
        base = fx.sample()
        path = BACKGROUND.parent / 'paired-analysis-final.json'
        diagnostic = json.loads(path.read_bytes())
        self.assertEqual(diagnostic['target_sha256'], PINS['target'])
        self.assertEqual(diagnostic['background_sha256'], PINS['background'])
        self.assertIs(diagnostic['coverage_qualified'], False)
        # Deliberately taint ONLY a detached advisory copy, not the stored report.
        diagnostic['coverage_qualified'] = True
        diagnostic['motion_authorized'] = True
        for changes in ({'depth': dict(base['depth'], data=bytes(len(fx.DEPTH)))}, {'grid': dict(base['grid'], cells=[-1]*600)}, {'disconnected': True}, {'persistent_fault': True}):
            raw = copy.deepcopy(base); raw.update(changes); advised = copy.deepcopy(raw); advised['offline_upright_background_comparison'] = copy.deepcopy(diagnostic)
            before = copy.deepcopy(advised)
            clean = ShadowNavigator(clock=lambda: 10., expected_boot=fx.BOOT, expected_session='S', tof_identities=fx.IDS).ingest(raw)
            result = ShadowNavigator(clock=lambda: 10., expected_boot=fx.BOOT, expected_session='S', tof_identities=fx.IDS).ingest(advised)
            self.assertEqual(result, clean); self.assertEqual(result['decision'], 'STOP'); self.assertFalse(result['motion_authorized'])
            self.assertEqual(advised, before)
            self.assertFalse(result['navigation_qualified'])
            self.assertFalse(result['route_found'])
            self.assertFalse(result['synthetic_route_found'])

if __name__ == '__main__': unittest.main()
