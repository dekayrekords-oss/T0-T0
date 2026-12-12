"""End-to-end offline alignment, real angular wrap and independent-repeat faults."""
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import tempfile
import unittest

from lidar_alignment import estimate_alignment
from lidar_alignment_capture import ScanCapture
from lidar_alignment_cli import capture_records, inspect_capture, compare_repeats, main, read_json
from test_lidar_alignment import SEL, REF, scans

BOOT = '973170ac-fdd6-45b9-aec0-d9f3111f596f'
FAULT = '4'*64


def runtime():
    return dict(host='toto-orin', boot=BOOT, fault_sha256=FAULT, motion_enabled=False,
        firmware_block=True, drive_gate_absent=True, fault_active=True, sampled_at_monotonic=1.)


def capture(records=None):
    records = scans() if records is None else records
    collector = ScanCapture(boot=BOOT, fault_sha=FAULT, samples=len(records))
    for record in records:
        collector.receive(record['scan'], runtime(), source_now_s=record['source_now_s'],
                          receipt_monotonic_s=record['receipt_monotonic_s'])
    return collector.finish(runtime())


def shifted_records(offset=20.):
    records = scans()
    for record in records:
        record['scan']['source_stamp_s'] += offset
        record['source_now_s'] += offset
        record['receipt_monotonic_s'] += offset
    return records


class WorkflowTests(unittest.TestCase):
    def test_capture_fit_inspection_and_independent_repeat(self):
        first = capture()
        self.assertEqual(inspect_capture(first)['status'], 'RAW_LIDAR_INSPECTION_ONLY')
        comparison = compare_repeats(first, capture(shifted_records()), SEL, REF)
        self.assertEqual(comparison['status'], 'REPEAT_CONSISTENT_DIAGNOSTIC_ONLY')
        self.assertFalse(comparison['qualified'])
        self.assertFalse(comparison['physical_reposition_verified'])

    def test_real_wrap_crossing_positive_and_negative_pi(self):
        for center in (math.pi-.02, -math.pi+.02):
            records = scans()
            for record in records:
                scan = record['scan']
                scan['angle_min'] = -math.pi
                scan['angle_increment'] = 2*math.pi/720
                scan['ranges'] = []
                for i in range(720):
                    angle = -math.pi+i*2*math.pi/720
                    diff = (angle-center+math.pi) % (2*math.pi)-math.pi
                    scan['ranges'].append(1.2/math.cos(diff) if abs(diff) <= .31 else None)
            out = estimate_alignment(records, dict(SEL, center_rad=center), dict(REF, body_normal_rad=0.))
            self.assertEqual(out['status'], 'DIAGNOSTIC_ONLY', out['reason'])
            difference = (out['yaw_candidate_rad']+center+math.pi) % (2*math.pi)-math.pi
            self.assertAlmostEqual(difference, 0., places=10)

    def test_whole_plane_translates_without_changing_orientation(self):
        records = scans()
        records[-1]['scan']['ranges'] = [v*1.1 if v is not None else None
                                       for v in records[-1]['scan']['ranges']]
        out = estimate_alignment(records, SEL, REF)
        self.assertEqual(out['status'], 'REJECTED')
        self.assertIn('distance unstable', out['reason'])

    def test_missing_requested_sector_edge_rejected(self):
        for missing in ('left', 'right'):
            records = scans()
            for record in records:
                scan = record['scan']
                if missing == 'left':
                    scan['ranges'] = scan['ranges'][60:]
                    scan['angle_min'] = 0.
                else:
                    scan['ranges'] = scan['ranges'][:60]
            out = estimate_alignment(records, SEL, REF)
            self.assertEqual(out['status'], 'REJECTED')
            self.assertIn('edge coverage', out['reason'])

    def test_whole_plane_rotates_without_bad_individual_fit(self):
        records = scans()
        scan = records[-1]['scan']
        scan['ranges'] = [1.2/math.cos(scan['angle_min']+i*scan['angle_increment']-.06)
                          if v is not None else None for i, v in enumerate(scan['ranges'])]
        out = estimate_alignment(records, SEL, REF)
        self.assertEqual(out['status'], 'REJECTED')
        self.assertIn('orientation unstable', out['reason'])

    def test_distance_gate_does_not_clip_outlier(self):
        records = scans()
        records[3]['scan']['ranges'][60] = .9
        out = estimate_alignment(records, dict(SEL, range_min_m=1.1, range_max_m=1.5), REF)
        self.assertEqual(out['status'], 'REJECTED')
        self.assertIn('outside target range', out['reason'])

    def test_small_scattered_unknown_rays_can_remain_unknown(self):
        records = scans()
        for record in records:
            record['scan']['ranges'][45] = None
            record['scan']['ranges'][65] = None
        out = estimate_alignment(records, SEL, REF)
        self.assertEqual(out['status'], 'DIAGNOSTIC_ONLY')
        self.assertEqual(out['frames'][0]['unknown_count'], 2)

    def test_capture_digest_tamper_rejected(self):
        c = capture()
        c['records'][0]['scan']['ranges'][60] += .001
        with self.assertRaises(ValueError):
            capture_records(c)

    def test_failed_capture_cannot_be_fitted(self):
        c = capture()
        c['status'] = 'REJECTED'
        with self.assertRaises(ValueError):
            capture_records(c)

    def test_same_source_is_not_repeat(self):
        a = capture()
        with self.assertRaises(ValueError):
            compare_repeats(a, copy.deepcopy(a), SEL, REF)

    def test_overlapping_or_report_input_repeat_rejected(self):
        a = capture()
        b = capture(shifted_records(.2))
        with self.assertRaises(ValueError):
            compare_repeats(a, b, SEL, REF)
        b = estimate_alignment(shifted_records(), SEL, dict(REF, body_normal_rad=.2))
        with self.assertRaises(ValueError):
            compare_repeats(a, b, SEL, REF)

    def test_repeat_disagreement_is_not_accepted(self):
        records = shifted_records()
        for record in records:
            scan = record['scan']
            scan['ranges'] = [1.2/math.cos(scan['angle_min']+i*scan['angle_increment']-.04)
                if v is not None else None for i, v in enumerate(scan['ranges'])]
        self.assertEqual(compare_repeats(capture(), capture(records), SEL, REF)['status'],
                         'REPEAT_INCONSISTENT')

    def test_surface_outward_normal_convention_rejected(self):
        for convention in ('surface_outward', 'unspecified', None):
            out = estimate_alignment(scans(), SEL, dict(REF, normal_convention=convention))
            self.assertEqual(out['status'], 'REJECTED')

    def test_cli_workflow_and_read_only_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory)/name for name in ('capture.json', 'selection.json', 'reference.json')]
            for path, value in zip(paths, (capture(), SEL, REF)):
                path.write_text(json.dumps(value))
            before = [p.read_bytes() for p in paths]
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(['fit', *map(str, paths)]), 0)
            self.assertEqual(json.loads(output.getvalue())['status'], 'DIAGNOSTIC_ONLY')
            self.assertEqual([p.read_bytes() for p in paths], before)

    def test_json_duplicate_nonfinite_symlink_and_oversize_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'input.json'
            for content in ('{"x":1,"x":2}', '{"x":NaN}', ' '*5000):
                p.write_text(content)
                with self.assertRaises(ValueError):
                    read_json(p, 4096)
            p.write_text('{}')
            link = Path(directory)/'link'
            link.symlink_to(p)
            with self.assertRaises(OSError):
                read_json(link, 4096)


if __name__ == '__main__':
    unittest.main()
