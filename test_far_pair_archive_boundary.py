"""Frozen far pair: descriptive snapshots never become navigation authority."""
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
D = ROOT / 'jetson-install/evidence/far-background-20261016T1917Z'
T = D.parent / 'far-upright-20261016T1755Z'
RAW = {'target': '0fbd6bf07efea761c51a2d6a2a97d5cec8af8ac1c723600fb5f00f628297ab10',
       'background': '2606afba69d66d0bd9e1f09b939267dbcbd30f24ce1f0784cbb09568c0645c0a'}
SETUP = {'target': '0fb03954cfcbfe6d0f928903a6c6e20cc9b6543c8869de4b07e5cfc204010e21',
         'background': '4e04eed2cbfc82bfedcfde08d430219b44184f25a2b9a2288bde22e439ed106d'}

class FarPairBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = {'target': (T / 'far-upright.jsonl').read_bytes(),
                   'background': (D / 'far-background.jsonl').read_bytes()}
        for name, directory in (('target', T), ('background', D)):
            if hashlib.sha256(cls.raw[name]).hexdigest() != RAW[name]:
                raise AssertionError('Raw changed: ' + name)
            if hashlib.sha256((directory / 'setup.json').read_bytes()).hexdigest() != SETUP[name]:
                raise AssertionError('Setup changed: ' + name)
        spec = importlib.util.spec_from_file_location('far_pair_checks', D / 'analyze_pair.py')
        cls.analyzer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.analyzer)

    def replay(self, name):
        return analyze_native_coverage(self.raw[name], expected_sha256=RAW[name],
            expected_boot='3f857dfa-8e4a-4add-9b59-c7df09909257',
            expected_fault_sha256='4a9691fadcc8b72d276378bce655b06475a09b17f817b10adfcec7ac9f5549f7',
            expected_tof_identities={'robot_right': 'E66554A14B174023', 'robot_left': 'E66554A14B623A23'})

    def test_both_archives_stop_and_preserve_faults_unknowns(self):
        for name in self.raw:
            report = self.replay(name)
            self.assertEqual(report['records'], 18)
            self.assertEqual(report['decision'], 'STOP')
            self.assertEqual(report['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})
            self.assertEqual(report['saved_planner_faults'], ['Malformed, stale, replayed or changed source/clock contract'])
            self.assertTrue(all(report[k] is False for k in AUTHORITY))
            self.assertIsNone(report['common_metric_grid'])
            for layer in report['tof'].values():
                self.assertEqual((layer['valid_samples'], layer['withheld_samples']), (18, 0))
                self.assertTrue(all(z['known_count'] + z['unknown_count'] == 18 for z in layer['zones']))

    def test_withheld_depth_is_not_target_or_floor_observation(self):
        for name, count, withheld, bounds in (('target', 18, [], (251051, 253833)),
                                             ('background', 17, [1], (234527, 238741))):
            report = self.replay(name)['kinect']
            self.assertEqual((report['valid_samples'], report['withheld_sequences']), (count, withheld))
            rows = [json.loads(line) for line in self.raw[name].splitlines()][:-2]
            pixels = [r['depth']['valid_pixels'] for r in rows if r.get('depth') and r['depth']['payload_valid']]
            self.assertEqual((min(pixels), max(pixels)), bounds)
            for key in ('physical_floor_identified', 'raw_depth_archived', 'common_frame_projection'):
                self.assertIs(report[key], False)

    def test_real_report_reproduces_and_generator_binding_is_exact(self):
        command = [sys.executable] + (['-O'] if sys.flags.optimize else [])
        run = subprocess.run(command + [str(D / 'analyze_pair.py'), '--expected-sha256', RAW['background'],
            '--expected-setup-sha256', SETUP['background']], check=True, capture_output=True, timeout=15)
        self.assertEqual(run.stdout, (D / 'paired-analysis-final.json').read_bytes())
        report = json.loads(run.stdout)
        generator = hashlib.sha256((D / 'analyze_pair.py').read_bytes()).hexdigest()
        for name, binding in report['archive_bindings'].items():
            self.assertEqual((binding['raw_sha256'], binding['setup_sha256']), (RAW[name], SETUP[name]))
            self.assertEqual(binding['analyzer_sha256'], generator)
        for key in report['authority_flags']:
            self.assertIs(report[key], False)
        self.assertEqual(report['saved_bridge_faults'], {'target': [], 'background': []})

    def test_setup_false_flags_and_target_binding_required(self):
        for name, directory in (('target', T), ('background', D)):
            original = (directory / 'setup.json').read_bytes()
            scene = json.loads(original)
            keys = ['motion_authorized', 'physical_coverage_qualified',
                    'placement_and_dimensions_independently_verified' if name == 'target'
                    else 'placement_removal_independently_verified']
            for key in keys:
                for value in (True, 0, None):
                    bad = copy.deepcopy(scene)
                    if value is None:
                        bad.pop(key)
                    else:
                        bad[key] = value
                    raw = json.dumps(bad).encode()
                    with self.subTest(name=name, key=key, value=value), self.assertRaises(ValueError):
                        self.analyzer.check_setup(raw, hashlib.sha256(raw).hexdigest(), target=name == 'target')
            self.assertEqual((directory / 'setup.json').read_bytes(), original)
        for key in ('target_evidence_directory', 'target_raw_sha256', 'target_setup_sha256'):
            bad = json.loads((D / 'setup.json').read_bytes())
            bad[key] = 'other'
            raw = json.dumps(bad).encode()
            with self.subTest(binding=key), self.assertRaises(ValueError):
                self.analyzer.check_setup(raw, hashlib.sha256(raw).hexdigest())

    def test_health_and_runtime_contexts_are_scene_local(self):
        source = self.analyzer.SOURCE.read_bytes()
        contexts = {name: self.analyzer.load_context(source, 'pair_test_' + name, directory)
                    for name, directory in (('target', T), ('background', D))}
        for name, directory in (('target', T), ('background', D)):
            context = contexts[name]
            self.assertEqual(context.base.validate_runtime.__globals__['HERE'], directory)
            self.assertEqual(context.health_pair.__globals__['HERE'], directory)
            context.health_pair()
            with tempfile.TemporaryDirectory(prefix='toto-far-pair-health-') as temp:
                scratch = Path(temp)
                for file in ('native-health-pre.json', 'native-health-post.json'):
                    (scratch / file).write_bytes((directory / file).read_bytes())
                context.__dict__['HERE'] = scratch
                try:
                    context.health_pair()
                    bad = json.loads((scratch / 'native-health-post.json').read_bytes())
                    bad['records'][0]['source']['serial_bytes_sent'] = 1
                    (scratch / 'native-health-post.json').write_text(json.dumps(bad))
                    with self.assertRaises(ValueError):
                        context.health_pair()
                    contexts['background' if name == 'target' else 'target'].health_pair()
                finally:
                    context.__dict__['HERE'] = directory
            context.health_pair()

    def test_tainted_pair_diagnostic_cannot_authorize_under_four_faults(self):
        original = json.loads((D / 'paired-analysis-final.json').read_bytes())
        tainted = copy.deepcopy(original)
        tainted.update(coverage_qualified=True, motion_authorized=True, free_space_inferred=True)
        base = fx.sample()
        for changes in ({'depth': dict(base['depth'], data=bytes(len(fx.DEPTH)))},
                        {'grid': dict(base['grid'], cells=[-1] * 600)},
                        {'disconnected': True}, {'persistent_fault': True}):
            raw = copy.deepcopy(base)
            raw.update(changes)
            advised = copy.deepcopy(raw)
            advised['offline_far_pair_comparison'] = copy.deepcopy(tainted)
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
        self.assertEqual(json.loads((D / 'paired-analysis-final.json').read_bytes()), original)

if __name__ == '__main__':
    unittest.main()
