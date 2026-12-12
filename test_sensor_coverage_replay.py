"""Pinned historical coverage replay and adversarial no-motion boundaries."""
import copy
import hashlib
import json
from pathlib import Path
import unittest

from sensor_coverage_replay import analyze_native_coverage, IDENTITIES, MAX_BYTES, AUTHORITY

ROOT = Path(__file__).parent / 'jetson-install/evidence'
BOOT = '3f857dfa-8e4a-4add-9b59-c7df09909257'
FAULT = '4a9691fadcc8b72d276378bce655b06475a09b17f817b10adfcec7ac9f5549f7'
PINS = {
    'target': ('right-usb-reseat-20261016T0805Z/recovered-right-box.jsonl',
               '663a250b41cd7261467ae381425aad2ee87f59f06505ca65359dea4b130f32b9'),
    'removed': ('right-box-removed-20261016T0812Z/right-box-removed.jsonl',
                '7fd0199ea7918f8f42e39a70715da0fca320fcf8d00c3b41ea2fc11956d17595'),
    'withheld': ('right-shoebox-20261016T0748Z/right-box.jsonl',
                 '5e3abfc2067536115d3b30fae5811041d9e387ec4019231abf68eae11c7c9564'),
}


class CoverageReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = {}
        for name, (path, pin) in PINS.items():
            raw = (ROOT / path).read_bytes()
            if hashlib.sha256(raw).hexdigest() != pin:
                raise AssertionError('Historical archive changed: ' + name)
            cls.raw[name] = raw

    def run_replay(self, raw, **kwargs):
        # Deliberately repin mutated fixtures to reach structural validators.
        # Real archive calls below and the evidence runner use immutable PINS.
        args = dict(expected_sha256=hashlib.sha256(raw).hexdigest(), expected_boot=BOOT,
                    expected_fault_sha256=FAULT, expected_tof_identities=IDENTITIES)
        args.update(kwargs)
        return analyze_native_coverage(raw, **args)

    def change(self, mutate):
        records = [json.loads(line) for line in self.raw['removed'].splitlines()]
        mutate(records)
        return b'\n'.join(json.dumps(row, allow_nan=False).encode() for row in records) + b'\n'

    def assert_boundary(self, result):
        self.assertEqual(result['decision'], 'STOP')
        self.assertEqual(result['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})
        for key in AUTHORITY:
            self.assertIs(result[key], False)
        for key in ('current_freshness_claim', 'physical_blindspot_claim',
                    'free_space_inferred', 'hardware_actuator_connected'):
            self.assertIs(result[key], False)
        self.assertIsNone(result['common_metric_grid'])
        self.assertEqual(result['alignment_status'], 'BLOCKED_MISSING_GEOMETRY')

    def test_target_and_removed_are_historical_non_authoritative(self):
        for name, raw in self.raw.items():
            result = self.run_replay(raw, expected_sha256=PINS[name][1])
            self.assertEqual(result['records'], 18)
            self.assert_boundary(result)

    def test_failed_right_sensor_is_withheld_not_measured_unknown(self):
        result = self.run_replay(self.raw['withheld'])['tof']['tof_right']
        self.assertEqual(result['valid_samples'], 0)
        self.assertEqual(result['withheld_samples'], 18)
        self.assertIsNone(result['persistent_unknown_mask'])
        self.assertIsNone(result['persistent_known_mask'])
        self.assertTrue(all(z['unknown_count'] == 0 for z in result['zones']))

    def test_startup_depth_withheld_excluded_from_optical_denominator(self):
        depth = self.run_replay(self.raw['removed'])['kinect']
        self.assertEqual(depth['valid_samples'], 17)
        self.assertEqual(depth['withheld_sequences'], [1])
        self.assertEqual(depth['threshold_samples'], 14)
        self.assertTrue(all(0 <= n <= 17 for n in depth['fully_unknown_tile_counts']))

    def test_changed_archive_pin_rejected(self):
        with self.assertRaises(ValueError):
            self.run_replay(self.raw['removed'] + b' ', expected_sha256=PINS['removed'][1])

    def test_static_capture_id_pin_cannot_be_used_for_another_archive(self):
        with self.assertRaises(ValueError):
            self.run_replay(self.raw['removed'], expected_sha256=PINS['target'][1])

    def test_embedded_claims_in_summary_final_or_unused_layer_rejected(self):
        claims = ('geometry_usable', 'coverage_qualified', 'localization_qualified',
                  'navigation_qualified', 'free_space_inferred', 'physical_blindspot_claim',
                  'current_freshness_claim')
        for position in (-2, -1, 0):
            for claim in claims:
                raw = self.change(lambda a: a[position].update({claim: True}))
                with self.subTest(position=position, claim=claim), self.assertRaises(ValueError):
                    self.run_replay(raw)
        raw = self.change(lambda a: a[1]['native_obstacle_view']['layers']['lidar'].update(free_cells=1))
        with self.assertRaises(ValueError):
            self.run_replay(raw)

    def test_lidar_link_unknown_fields_or_common_frame_rejected(self):
        for patch in ({'geometry_usable': True}, {'common_metric_grid': {}},
                      {'not_a_link': 'unsupported'}, {'native_frame': 'base_link'}):
            raw = self.change(lambda a: a[1]['native_obstacle_view']['layers']['lidar'].update(patch))
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.run_replay(raw)

    def test_uninitialized_lidar_link_cannot_have_hits_or_freshness(self):
        for patch in ({'historical_occupied_cells': 1}, {'current_scan_fresh': True}):
            raw = self.change(lambda a: a[0]['native_obstacle_view']['layers']['lidar'].update(patch))
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.run_replay(raw)

    def test_saved_boot_and_fault_mismatch_rejected(self):
        for kwargs in ({'expected_boot': '00000000-0000-0000-0000-000000000000'},
                       {'expected_fault_sha256': '0' * 64}, {'expected_boot': True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.run_replay(self.raw['removed'], **kwargs)

    def test_missing_and_swapped_expected_identities_rejected(self):
        for pins in ({}, dict(IDENTITIES, robot_right=IDENTITIES['robot_left'])):
            with self.subTest(pins=pins), self.assertRaises(ValueError):
                self.run_replay(self.raw['removed'], expected_tof_identities=pins)

    def test_sequence_gap_duplicate_and_boolean_rejected(self):
        for seq in (1, 3, True):
            raw = self.change(lambda a: a[1].update(sequence=seq))
            with self.subTest(seq=seq), self.assertRaises(ValueError):
                self.run_replay(raw)

    def test_reversed_capture_clock_rejected(self):
        raw = self.change(lambda a: a[1].update(captured_at_monotonic=a[0]['captured_at_monotonic']))
        with self.assertRaises(ValueError):
            self.run_replay(raw)

    def test_any_row_authority_or_nonzero_command_rejected(self):
        for key in AUTHORITY:
            raw = self.change(lambda a: a[0].update({key: True}))
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.run_replay(raw)
        raw = self.change(lambda a: a[0]['actuator_command'].update(left_m_s=.001))
        with self.assertRaises(ValueError):
            self.run_replay(raw)

    def test_runtime_summary_count_or_mode_rejected(self):
        for patch in ({'records': 19}, {'records': True}, {'motion_enabled': True},
                      {'application_publishers_created': True}, {'runtime_unchanged': False}):
            raw = self.change(lambda a: a[-2].update(patch))
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.run_replay(raw)

    def test_missing_final_or_native_common_grid_rejected(self):
        with self.assertRaises(ValueError):
            self.run_replay(b'\n'.join(self.raw['removed'].splitlines()[:-1]))
        raw = self.change(lambda a: a[1]['native_obstacle_view'].update(common_metric_grid={}))
        with self.assertRaises(ValueError):
            self.run_replay(raw)

    def test_serial_frame_age_and_count_mutations_rejected(self):
        for patch in ({'usb_serial': 'wrong'}, {'native_frame': 'base_footprint'},
                      {'age_s_at_snapshot': 1.}, {'valid_cells': True}, {'unknown_cells': 64}):
            raw = self.change(lambda a: a[1]['native_obstacle_view']['layers']['tof_right'].update(patch))
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.run_replay(raw)

    def test_depth_tiles_duplicate_count_malformed_range_and_stale_rejected(self):
        changes = [lambda d: d['tiles'][1].update(image_col=0),
                   lambda d: d['tiles'][0].update(valid_pixels=True),
                   lambda d: d['tiles'][0].update(min_depth_mm=10000),
                   lambda d: d['ages_at_snapshot'].update(source_age_s=.501),
                   lambda d: d.update(unknown_pixels=0)]
        for change in changes:
            raw = self.change(lambda a: change(a[1]['native_obstacle_view']['layers']['kinect']))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.run_replay(raw)

    def test_withheld_depth_cannot_keep_tiles(self):
        raw = self.change(lambda a: a[1]['native_obstacle_view']['layers']['kinect'].update(payload_valid=False))
        with self.assertRaises(ValueError):
            self.run_replay(raw)

    def test_withheld_tof_cannot_keep_optical_grid(self):
        raw = self.change(lambda a: a[1]['native_obstacle_view']['layers']['tof_right'].update(payload_valid=False))
        with self.assertRaises(ValueError):
            self.run_replay(raw)

    def test_json_duplicate_nonfinite_and_deeply_nested_rejected(self):
        for raw in (b'{"duplicate":1,"duplicate":1,' + self.raw['removed'][1:],
                    b'{"nonfinite":NaN,' + self.raw['removed'][1:],
                    b'[' * 2000 + b']' * 2000):
            self.assertNotEqual(raw, self.raw['removed'])
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                self.run_replay(raw)

    def test_existing_planner_fault_is_preserved_not_cleared(self):
        result = self.run_replay(self.raw['removed'])
        self.assertEqual(result['saved_planner_faults'],
                         ['Malformed, stale, replayed or changed source/clock contract'])
        self.assert_boundary(result)

    def test_byte_and_line_bounds_rejected(self):
        for raw in (b'', b'x' * (MAX_BYTES + 1), b'x' * (256 * 1024 + 1) + b'\n{}\n{}'):
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                self.run_replay(raw)

    def test_input_and_previous_output_are_not_mutated(self):
        raw = self.raw['removed']
        saved = bytes(raw)
        result = self.run_replay(raw)
        reference = copy.deepcopy(result)
        result['tof']['tof_right']['zones'][0]['unknown_count'] = -1
        self.assertEqual(self.run_replay(raw), reference)
        self.assertEqual(raw, saved)


if __name__ == '__main__':
    unittest.main()
