import ast
import copy
import hashlib
import json
import math
import pathlib
import unittest

from lidar_alignment_capture import ScanCapture, SCHEMA


BOOT = '01234567-89ab-cdef-0123-456789abcdef'
FAULT = 'a' * 64


def runtime(**changes):
    value = {
        'host': 'toto-orin', 'boot': BOOT, 'fault_sha256': FAULT,
        'motion_enabled': False, 'firmware_block': True,
        'drive_gate_absent': True, 'fault_active': True,
        'sampled_at_monotonic': 1.0,
    }
    value.update(changes)
    return value


def scan(stamp, ranges=None, **changes):
    value = {
        'frame_id': 'ld19', 'angle_min': -math.pi,
        'angle_increment': 2 * math.pi / 360, 'range_min': .05,
        'range_max': 20.0, 'source_stamp_s': stamp, 'scan_time': .02,
        'ranges': [1.0] * 360 if ranges is None else ranges,
    }
    value.update(changes)
    return value


class ScanCaptureTests(unittest.TestCase):
    def setUp(self):
        self.capture = ScanCapture(boot=BOOT, fault_sha=FAULT, samples=12)

    def add(self, i, **kwargs):
        return self.capture.receive(scan(1000.0 + i / 10, **kwargs),
                                    runtime(sampled_at_monotonic=10 + i / 10),
                                    source_now_s=1000.0 + i / 10,
                                    receipt_monotonic_s=10 + i / 10)

    def capture_twelve(self):
        for i in range(12):
            self.assertTrue(self.add(i))

    def test_valid_12_frames_and_unqualified_result(self):
        self.capture_twelve()
        result = self.capture.finish(runtime(sampled_at_monotonic=99))
        self.assertEqual(result['schema'], SCHEMA)
        self.assertEqual(result['status'], 'CAPTURED_UNQUALIFIED')
        self.assertEqual(result['captured_count'], 12)
        for key in ('source_binding_verified', 'physical_stationarity_verified',
                    'geometry_qualified', 'navigation_qualified',
                    'motion_authorized', 'tf_published'):
            self.assertFalse(result[key])
        self.assertIsNone(result['error'])

    def test_authority_flags_are_false_and_pins_are_exact(self):
        self.capture_twelve()
        result = self.capture.finish(runtime(sampled_at_monotonic=2))
        self.assertEqual(result['expected_boot'], BOOT)
        self.assertEqual(result['native_fault_sha256'], FAULT)
        self.assertEqual(result['evidence_kind'], 'offline_archive')
        self.assertEqual(result['freshness_scope'], 'at_receipt_only')

    def test_runtime_sample_time_changes_but_identity_change_rejects(self):
        self.assertTrue(self.add(0))
        self.assertTrue(self.add(1))
        self.assertFalse(self.capture.receive(scan(1000.2), runtime(boot='f' * 36),
                                              source_now_s=1000.2, receipt_monotonic_s=10.2))
        self.assertIn('Runtime changed', self.capture.error)

    def test_malformed_metadata_types_nan_and_huge_are_rejected(self):
        cases = [
            {'angle_min': 'bad'}, {'angle_increment': math.nan},
            {'range_min': True}, {'scan_time': 10**13},
            {'ranges': [1.0] * 49}, {'ranges': [1.0] * 360 + [object()]},
            {'ranges': [True] * 360}, {'ranges': [10**13] * 360},
        ]
        for bad in cases:
            capture = ScanCapture(boot=BOOT, fault_sha=FAULT)
            self.assertFalse(capture.receive(scan(1000.0, **bad), runtime(),
                                             source_now_s=1000.0, receipt_monotonic_s=10.0), bad)
            self.assertIsNotNone(capture.error)

    def test_stale_future_replay_and_clock_drift_are_rejected(self):
        for bad in ({'source_stamp_s': 999.0}, {'source_stamp_s': 1000.6}):
            capture = ScanCapture(boot=BOOT, fault_sha=FAULT)
            self.assertFalse(capture.receive(scan(1000.0, **bad), runtime(),
                                             source_now_s=1000.0, receipt_monotonic_s=10.0))
        self.assertTrue(self.add(0))
        self.assertFalse(self.capture.receive(scan(1000.0), runtime(),
                                              source_now_s=1000.0, receipt_monotonic_s=10.0))
        self.assertIn('replay', self.capture.error)
        capture = ScanCapture(boot=BOOT, fault_sha=FAULT)
        self.assertTrue(capture.receive(scan(1000.0), runtime(), source_now_s=1000.0,
                                       receipt_monotonic_s=10.0))
        self.assertFalse(capture.receive(scan(1000.2), runtime(), source_now_s=1000.2,
                                         receipt_monotonic_s=10.3))
        self.assertIn('discontinuity', capture.error)

    def test_native_inf_becomes_null(self):
        self.assertTrue(self.add(0, ranges=[float('inf'), float('-inf'), float('nan')] + [1.0] * 357))
        self.assertEqual(self.capture.records[0]['scan']['ranges'][:3], [None, None, None])

    def test_finish_rejects_incomplete_too_short_and_changed_fault(self):
        self.add(0)
        self.assertEqual(self.capture.finish(runtime())['status'], 'REJECTED')
        capture = ScanCapture(boot=BOOT, fault_sha=FAULT)
        for i in range(8):
            self.assertTrue(capture.receive(scan(1000 + i / 10), runtime(),
                                           source_now_s=1000 + i / 10,
                                           receipt_monotonic_s=10 + i / 10))
        self.assertEqual(capture.finish(runtime())['status'], 'REJECTED')
        capture = ScanCapture(boot=BOOT, fault_sha=FAULT)
        for i in range(12):
            self.assertTrue(capture.receive(scan(1000 + i / 10), runtime(),
                                            source_now_s=1000 + i / 10,
                                            receipt_monotonic_s=10 + i / 10))
        self.assertEqual(capture.finish(runtime(fault_sha256='b' * 64))['status'], 'REJECTED')

    def test_evidence_is_deepcopied_latched_and_hash_is_exact(self):
        self.capture_twelve()
        records = self.capture.records
        records[0]['scan']['ranges'][0] = 999
        self.assertEqual(self.capture.records[0]['scan']['ranges'][0], 1.0)
        self.assertFalse(self.capture.receive(scan(1001.3), runtime(), source_now_s=1001.3,
                                              receipt_monotonic_s=11.3))
        result = self.capture.finish(runtime())
        expected = hashlib.sha256(json.dumps(result['records'], sort_keys=True,
                                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        self.assertEqual(result['records_sha256'], expected)
        result['records'][0]['scan']['ranges'][0] = 123
        self.assertEqual(self.capture.records[0]['scan']['ranges'][0], 1.0)


class MainBoundaryTests(unittest.TestCase):
    def test_main_has_no_publisher_serial_or_subprocess_imports(self):
        path = pathlib.Path(__file__).with_name('lidar_alignment_capture.py')
        tree = ast.parse(path.read_text())
        imported = {alias.name.split('.')[0] for node in ast.walk(tree)
                    if isinstance(node, ast.Import)
                    for alias in node.names}
        imported |= {node.module.split('.')[0] for node in ast.walk(tree)
                     if isinstance(node, ast.ImportFrom) and node.module}
        self.assertNotIn('serial', imported)
        self.assertNotIn('subprocess', imported)
        calls = [node.func.attr for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)]
        self.assertNotIn('create_publisher', calls)
        subscriptions = [node for node in ast.walk(tree)
                         if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                         and node.func.attr == 'create_subscription']
        self.assertEqual(len(subscriptions), 1)
        self.assertEqual(subscriptions[0].args[1].value, '/scan')


if __name__ == '__main__':
    unittest.main()
