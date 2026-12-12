"""Historical native-layer regressions, NOT raw-source replay or calibration."""
import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
import unittest

from combined_obstacle_map import merge_obstacle_layers
from live_sensor_shadow import IDS
from native_obstacle_view import native_sensor_layers, finish_native_layers


ROOT = Path(__file__).parent / 'jetson-install/evidence/panel-target-20261016T0717Z'
PINS = {
    'present': ('c4b15370d7b0f55b374e268b875f3e033deca89ee2281769dd21cc42b88634d3', 17),
    'removed': ('9d0d777aee1563f61dc7c4436b91814aa1d489d1b64ffb5b52ddd10e8850efcf', 18),
}
NAMES = ('tof_right', 'tof_left')
FLAGS = ('geometry_usable', 'coverage_qualified', 'localization_qualified',
         'navigation_qualified', 'motion_authorized', 'source_binding_verified')


class PanelArchiveBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.streams = {}
        for phase, (digest, count) in PINS.items():
            data = (ROOT / ('panel-' + phase + '.jsonl')).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise AssertionError('Archive bytes changed: ' + phase)
            records = [json.loads(line) for line in data.splitlines()]
            samples = records[:-2]
            if len(samples) != count or records[-2]['records'] != count:
                raise AssertionError('Incomplete archive: ' + phase)
            cls.streams[phase] = samples

    def snapshots(self):
        for phase, samples in self.streams.items():
            for sample in samples:
                yield phase, sample['sequence'], sample['native_obstacle_view']

    def normalized_tofs(self, view):
        # Reconstruct ONLY the normalized native diagnostic input shape for
        # offline testing. This does not reconstruct acquisition timestamps,
        # raw source telemetry, boot binding or camera bytes. Historical ages
        # below are never submitted to a runtime/device or used as a new lease.
        records = []
        for name in NAMES:
            layer = view['layers'][name]
            records.append(dict(usb_serial=layer.get('usb_serial'),
                observed_mount_label=layer.get('observed_mount_label'),
                fresh=layer['payload_valid'], connected=layer['payload_valid'],
                location_identified=layer['payload_valid'],
                age_s=layer['age_s_at_snapshot'], grid_mm=copy.deepcopy(layer['grid_mm'])))
        return records

    def assert_unqualified(self, result):
        self.assertEqual(result['decision'], 'STOP')
        for key in FLAGS:
            self.assertIs(result[key], False)

    def test_recorded_unknowns_and_all_unknown_depth_are_not_clearance(self):
        for phase, sequence, view in self.snapshots():
            with self.subTest(phase=phase, sequence=sequence):
                self.assert_unqualified(view)
                self.assertIsNone(view['common_metric_grid'])
                self.assertFalse(view['sources_share_coordinates'])
                depth = view['layers']['kinect']
                self.assertTrue(depth['payload_valid'])
                self.assertEqual(depth['valid_pixels'] + depth['unknown_pixels'], 307200)
                self.assertEqual(sum(t['unknown_pixels'] for t in depth['tiles']), depth['unknown_pixels'])
                if phase == 'present':
                    self.assertEqual(depth['valid_pixels'], 0)
                    self.assertEqual(depth['unknown_pixels'], 307200)
                for name in NAMES:
                    layer = view['layers'][name]
                    if not layer['payload_valid']:
                        self.assertIsNone(layer['grid_mm'])
                        self.assertEqual(layer['valid_cells'], 0)
                        self.assertEqual(layer['unknown_cells'], 64)
                        continue
                    self.assertEqual(layer['usb_serial'], IDS[layer['observed_mount_label']])
                    cells = [v for row in layer['grid_mm'] for v in row]
                    self.assertEqual(len(cells), 64)
                    self.assertEqual(sum(v is None for v in cells), layer['unknown_cells'])
                    self.assertTrue(all(v is None or type(v) is int and 20 <= v <= 3500 for v in cells))

    def test_historical_native_tof_replay_retains_every_unknown(self):
        for phase, sequence, view in self.snapshots():
            with self.subTest(phase=phase, sequence=sequence):
                tofs = self.normalized_tofs(view)
                before = copy.deepcopy(tofs)
                result = native_sensor_layers(None, tofs, expected_tof_identities=IDS)
                self.assertEqual(tofs, before)
                self.assert_unqualified(result)
                self.assertIsNone(result['common_metric_grid'])
                # Raw Kinect bytes were not archived by this observer; never
                # fabricate them from summary statistics or from ToF grids.
                self.assertFalse(result['layers']['kinect']['payload_valid'])
                for name in NAMES:
                    actual, saved = result['layers'][name], view['layers'][name]
                    self.assertEqual(actual['grid_mm'], saved['grid_mm'])
                    self.assertEqual(actual['unknown_cells'], saved['unknown_cells'])
                    self.assertEqual(actual['valid_cells'], saved['valid_cells'])
                    self.assertEqual(actual['payload_valid'], saved['payload_valid'])
                    if actual['grid_mm'] is not None:
                        actual['grid_mm'][0][0] = None
                self.assertEqual(tofs, before)

    def test_expiry_and_wrong_identity_withdraw_archived_zones(self):
        for phase, sequence, view in self.snapshots():
            for fault in ('age', 'identity', 'elapsed', 'policy'):
                with self.subTest(phase=phase, sequence=sequence, fault=fault):
                    tofs = self.normalized_tofs(view)
                    if fault == 'age':
                        for record in tofs: record['age_s'] = 1.
                    if fault == 'identity':
                        for record in tofs: record['usb_serial'] = 'unverified'
                    result = native_sensor_layers(None, tofs, expected_tof_identities=IDS)
                    finish_native_layers(result, 1. if fault == 'elapsed' else 0.,
                                         policy_ok=fault != 'policy')
                    self.assert_unqualified(result)
                    for name in NAMES:
                        self.assertFalse(result['layers'][name]['payload_valid'])
                        self.assertIsNone(result['layers'][name]['grid_mm'])
                        self.assertEqual(result['layers'][name]['unknown_cells'], 64)

    def test_actual_native_layers_cannot_become_aligned_model_map(self):
        for phase, sequence, view in self.snapshots():
            with self.subTest(phase=phase, sequence=sequence):
                layers = copy.deepcopy(list(view['layers'].values()))
                before = copy.deepcopy(layers)
                result = merge_obstacle_layers(layers, expected_session='archive',
                    expected_frame='unverified', expected_reference='unverified')
                self.assertEqual(layers, before)
                self.assertEqual(result['status'], 'INVALID')
                self.assertIsNone(result['merged_grid'])
                self.assertFalse(result['complete'])
                self.assert_unqualified(result)
                self.assertEqual(result['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})

    def comparison_module(self):
        spec = importlib.util.spec_from_file_location('panel_comparison_offline', ROOT / 'compare_panel.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_comparison_rejects_identity_age_count_frame_and_authority_changes(self):
        module = self.comparison_module()
        rows, summary, final = module.load('panel-present.jsonl')
        module.validate_stream(rows, summary, final)
        for field, value in (('usb_serial', IDS['robot_left']),
                             ('observed_mount_label', 'robot_left'),
                             ('age_s_at_snapshot', 1.), ('unknown_cells', -1),
                             ('native_frame', 'body'), ('motion_authorized', True)):
            with self.subTest(field=field):
                changed = copy.deepcopy(rows)
                changed[0]['native_obstacle_view']['layers']['tof_right'][field] = value
                with self.assertRaises(ValueError):
                    module.validate_stream(changed, summary, final)

    def test_comparison_distinguishes_withheld_from_measured_unknown(self):
        module = self.comparison_module()
        withheld = self.streams['removed'][8]
        layer = withheld['native_obstacle_view']['layers']['tof_right']
        self.assertFalse(layer['payload_valid'])
        self.assertIsNone(layer['grid_mm'])
        result = module.zone([withheld], 'tof_right')
        self.assertEqual(result['withheld_sequences'], [9])
        self.assertEqual(result['valid_payload_samples'], 0)
        self.assertIsNone(result['valid_payload_known_range'])
        self.assertIsNone(result['valid_payload_unknown_range'])
        self.assertIsNone(result['age_range_s'])
        self.assertEqual(result['known_range'], [0, 0])
        self.assertEqual(result['unknown_range'], [64, 64])

    def test_comparison_validation_survives_optimized_python(self):
        code = '''
import importlib.util
from pathlib import Path
path = Path(__import__('sys').argv[1])
spec = importlib.util.spec_from_file_location('panel_analysis', path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
rows, summary, final = m.load('panel-present.jsonl')
rows[0]['native_obstacle_view']['layers']['tof_right']['usb_serial'] = 'wrong'
try:
    m.validate_stream(rows, summary, final)
except ValueError:
    raise SystemExit(0)
raise SystemExit(3)
'''
        run = subprocess.run([sys.executable, '-B', '-O', '-c', code, str(ROOT / 'compare_panel.py')],
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == '__main__':
    unittest.main()
