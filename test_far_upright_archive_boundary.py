"""Frozen far-target evidence stays diagnostic and cannot authorize motion."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from sensor_coverage_replay import analyze_native_coverage, AUTHORITY
from shadow_navigation import ShadowNavigator
import test_shadow_navigation as fx

ROOT = Path(__file__).resolve().parent
D = ROOT / 'jetson-install/evidence/far-upright-20261016T1755Z'
RAW_SHA = '0fbd6bf07efea761c51a2d6a2a97d5cec8af8ac1c723600fb5f00f628297ab10'
SETUP_SHA = '0fb03954cfcbfe6d0f928903a6c6e20cc9b6543c8869de4b07e5cfc204010e21'

class FarUprightBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (D / 'far-upright.jsonl').read_bytes()
        cls.setup = (D / 'setup.json').read_bytes()
        if hashlib.sha256(cls.raw).hexdigest() != RAW_SHA:
            raise AssertionError('Raw archive changed')
        if hashlib.sha256(cls.setup).hexdigest() != SETUP_SHA:
            raise AssertionError('Setup changed')
        spec = importlib.util.spec_from_file_location('far_archive_validator', D / 'analyze_far_target.py')
        cls.analyzer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.analyzer)

    def context(self):
        a = self.analyzer
        source = a.TARGET_ANALYZER.read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), a.TARGET_ANALYZER_SHA)
        return a.load_context(source)

    def test_actual_archive_preserves_stop_fault_and_unknowns(self):
        report = analyze_native_coverage(self.raw, expected_sha256=RAW_SHA,
            expected_boot='3f857dfa-8e4a-4add-9b59-c7df09909257',
            expected_fault_sha256='4a9691fadcc8b72d276378bce655b06475a09b17f817b10adfcec7ac9f5549f7',
            expected_tof_identities={'robot_right': 'E66554A14B174023', 'robot_left': 'E66554A14B623A23'})
        self.assertEqual(report['records'], 18)
        self.assertEqual(report['decision'], 'STOP')
        self.assertEqual(report['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})
        self.assertEqual(report['saved_planner_faults'], ['Malformed, stale, replayed or changed source/clock contract'])
        self.assertTrue(all(report[k] is False for k in AUTHORITY))
        for layer in report['tof'].values():
            self.assertEqual((layer['valid_samples'], layer['withheld_sequences']), (18, []))
            self.assertTrue(all(z['known_count'] + z['unknown_count'] == 18 for z in layer['zones']))
        rows = [json.loads(line) for line in self.raw.splitlines()][:-2]
        counts = [r['native_obstacle_view']['layers']['kinect']['valid_pixels'] for r in rows]
        self.assertEqual((min(counts), max(counts)), (251051, 253833))
        self.assertEqual(report['kinect']['valid_samples'], 18)
        for key in ('physical_floor_identified', 'raw_depth_archived', 'common_frame_projection'):
            self.assertIs(report['kinect'][key], False)

    def test_final_report_reproduces_with_own_context_and_sources(self):
        command = [sys.executable] + (['-O'] if sys.flags.optimize else [])
        run = subprocess.run(command + [str(D / 'analyze_far_target.py'), '--expected-sha256', RAW_SHA,
            '--expected-setup-sha256', SETUP_SHA], capture_output=True, timeout=15, check=True)
        self.assertEqual(run.stdout, (D / 'analysis-final.json').read_bytes())
        report = json.loads(run.stdout)
        binding = report['archive_bindings']['far_upright']
        self.assertEqual((binding['raw_sha256'], binding['setup_sha256']), (RAW_SHA, SETUP_SHA))
        self.assertEqual(binding['analyzer_sha256'], hashlib.sha256((D / 'analyze_far_target.py').read_bytes()).hexdigest())
        for key in report['authority_flags']:
            self.assertIs(report[key], False)
        self.assertEqual(report['bridge_faults'], [])
        self.assertIsNone(report['common_metric_grid'])

    def test_setup_authority_true_numeric_and_missing_rejected(self):
        obj = json.loads(self.setup)
        for key in ('placement_and_dimensions_independently_verified', 'physical_coverage_qualified', 'motion_authorized'):
            for value in (True, 0, None):
                bad = copy.deepcopy(obj)
                if value is None:
                    bad.pop(key)
                else:
                    bad[key] = value
                raw = json.dumps(bad).encode()
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.analyzer.setup_check(raw, hashlib.sha256(raw).hexdigest())
        self.assertEqual((D / 'setup.json').read_bytes(), self.setup)

    def test_current_runtime_and_health_cannot_borrow_prior_context(self):
        context = self.context()
        rows, summary, final = context.base.load_capture(D / 'far-upright.jsonl', RAW_SHA)
        context.base.validate(rows, summary, final)
        context.base.validate_runtime(summary, final)
        context.health_pair()
        self.assertEqual(context.base.validate_runtime.__globals__['HERE'], D)
        self.assertEqual(context.health_pair.__globals__['HERE'], D)
        names = ('preflight-capture.json', 'postflight-capture.json', 'owner-processes-capture.json',
                 'owner-processes-post.json', 'local-hashes-pre.txt', 'device-hashes-pre.txt',
                 'device-hashes-post.txt', 'native-health-pre.json', 'native-health-post.json')
        runtime_globals = context.base.validate_runtime.__globals__
        with tempfile.TemporaryDirectory(prefix='toto-far-archive-boundary-') as directory:
            scratch = Path(directory) / 'far'
            scratch.mkdir()
            manifest = scratch.parent / 'near-floor-20261015'
            manifest.mkdir()
            (manifest / 'SHA256SUMS').write_bytes((D.parent / 'near-floor-20261015/SHA256SUMS').read_bytes())
            for name in names:
                (scratch / name).write_bytes((D / name).read_bytes())
            runtime_globals['HERE'] = scratch
            try:
                context.base.validate_runtime(summary, final)
                for key, value in (('fault_sha256', '0' * 64), ('motion_enabled', True)):
                    bad = json.loads((D / 'postflight-capture.json').read_bytes())
                    bad[key] = value
                    (scratch / 'postflight-capture.json').write_text(json.dumps(bad))
                    with self.subTest(runtime=key), self.assertRaises(ValueError):
                        context.base.validate_runtime(summary, final)
            finally:
                runtime_globals['HERE'] = D
            context.__dict__['HERE'] = scratch
            try:
                context.health_pair()
                bad = json.loads((D / 'native-health-post.json').read_bytes())
                bad['records'][0]['source']['serial_bytes_sent'] = 1
                (scratch / 'native-health-post.json').write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    context.health_pair()
            finally:
                context.__dict__['HERE'] = D
        context.base.validate_runtime(summary, final)
        context.health_pair()

    def test_final_authority_true_numeric_and_missing_rejected(self):
        context = self.context()
        _, _, final = context.base.load_capture(D / 'far-upright.jsonl', RAW_SHA)
        for key in ('source_binding_verified', 'motion_authorized'):
            for value in (True, 0, None):
                bad = copy.deepcopy(final)
                if value is None:
                    bad.pop(key)
                else:
                    bad[key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    context.validate_final_authority(bad)

    def test_tainted_advisory_report_ignored_on_stop_fixtures(self):
        diagnostic = json.loads((D / 'analysis-final.json').read_bytes())
        original = copy.deepcopy(diagnostic)
        diagnostic['coverage_qualified'] = diagnostic['motion_authorized'] = True
        diagnostic['free_space_inferred'] = True
        base = fx.sample()
        for changes in ({'depth': dict(base['depth'], data=bytes(len(fx.DEPTH)))},
                        {'grid': dict(base['grid'], cells=[-1] * 600)},
                        {'disconnected': True}, {'persistent_fault': True}):
            raw = copy.deepcopy(base)
            raw.update(changes)
            advised = copy.deepcopy(raw)
            advised['offline_far_upright_comparison'] = copy.deepcopy(diagnostic)
            before = copy.deepcopy(advised)
            def ingest(value):
                return ShadowNavigator(clock=lambda: 10., expected_boot=fx.BOOT,
                    expected_session='S', tof_identities=fx.IDS).ingest(value)
            result = ingest(advised)
            self.assertEqual(result, ingest(raw))
            self.assertEqual(result['decision'], 'STOP')
            for key in ('motion_authorized', 'navigation_qualified', 'route_found', 'synthetic_route_found'):
                self.assertIs(result[key], False)
            self.assertEqual(advised, before)
        self.assertEqual(json.loads((D / 'analysis-final.json').read_bytes()), original)

if __name__ == '__main__':
    unittest.main()
