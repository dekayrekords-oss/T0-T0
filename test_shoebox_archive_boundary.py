"""TEST ONLY: archived shoebox depth remains bounded, offline evidence."""
import copy
import hashlib
import json
from pathlib import Path
import unittest

from kinect_depth_evidence import assess_depth
from shadow_navigation import ShadowNavigator
import test_shadow_navigation as fx


ROOT = Path(__file__).parent / 'jetson-install/evidence/shoebox-20261016T0231Z'
EXPECTED = {
    'box-present': (
        ('99483c82a264d626a83c7a47af9cb871d126669e7482a3571d558d61753298a4', 243364, 63836),
        ('0c56e5f76c56a7b0b4b611c7d924d2b3a5ce4273b34443f22e3ee11e7300c67f', 244617, 62583),
        ('2a4581fcd1c51d396345c7c8492c51dd0974242768119d9692de8dca7cd60333', 244008, 63192)),
    'box-removed': (
        ('3ebd750346e9921bf2ffe4261c894212e90bb6ad2d9bc7a2a4c3e2f9d6b589ce', 242421, 64779),
        ('07fd0b612200aa9e83c3ae14a7b8acf3a6106d1aa45afb662fde92ea5a6eab43', 243697, 63503),
        ('8b678fea897576a198a50d105daecbdf12a5e2ac3e116a48ffd60068fc487795', 250465, 56735)),
}


class ShoeboxArchiveBoundaryTests(unittest.TestCase):
    def frames(self):
        self.assertTrue(ROOT.is_dir())
        for label, expected in EXPECTED.items():
            manifest = ROOT / label / 'manifest.json'
            self.assertTrue(manifest.is_file())
            meta = json.loads(manifest.read_text())['frames']
            self.assertEqual(len(meta), 3)
            for item, (digest, valid, unknown) in zip(meta, expected):
                path = ROOT / label / item['filename']
                self.assertTrue(path.is_file())
                data = path.read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                m = item['metadata']
                self.assertEqual(m['sha256'], digest)
                self.assertEqual(len(data), m['byte_count'])
                self.assertEqual((item['statistics']['valid_pixels'],
                                  item['statistics']['unknown_pixels']), (valid, unknown))
                yield label, item, data, (valid, unknown), m

    def test_archived_bytes_match_historical_assessment_without_authority(self):
        # Replay recorded AT-CAPTURE ages only. This does not freshen archived
        # bytes, authenticate a live source, or create a current sensor sample.
        for label, item, data, counts, metadata in self.frames():
            with self.subTest(label=label, frame=item['filename']):
                result = assess_depth(data, backend='numpy', width=metadata['width'],
                    height=metadata['height'], encoding=metadata['encoding'], step=metadata['step'],
                    is_bigendian=metadata['is_bigendian'], frame_id=metadata['frame_id'],
                    source_age_s=metadata['source_age_at_capture_s'],
                    receipt_age_s=metadata['receipt_processing_s'])
                self.assertTrue(result['payload_valid'])
                self.assertEqual((result['valid_pixels'], result['unknown_pixels']), counts)
                for key in ('motion_authorized', 'navigation_valid', 'geometry_usable'):
                    self.assertFalse(result[key])

    def test_stale_archived_ages_are_unknown_and_non_authoritative(self):
        for label, item, data, _, metadata in self.frames():
            for source_age, receipt_age in ((.501, .1), (.1, .501), (.501, .501)):
                with self.subTest(label=label, frame=item['filename'],
                                  ages=(source_age, receipt_age)):
                    result = assess_depth(data, backend='numpy', width=metadata['width'],
                        height=metadata['height'], encoding=metadata['encoding'], step=metadata['step'],
                        is_bigendian=metadata['is_bigendian'], frame_id=metadata['frame_id'],
                        source_age_s=source_age, receipt_age_s=receipt_age)
                    self.assertFalse(result['payload_valid'])
                    self.assertEqual(result['valid_pixels'], 0)
                    self.assertEqual(result['unknown_pixels'], 640 * 480)
                    self.assertFalse(result['motion_authorized'])
                    self.assertFalse(result['navigation_valid'])
                    self.assertFalse(result['geometry_usable'])

    def test_box_comparison_is_untrusted_advisory_for_shadow_fixtures(self):
        diagnostic_path = ROOT / 'box-comparison.json'
        self.assertTrue(diagnostic_path.is_file())
        diagnostic = json.loads(diagnostic_path.read_text())
        baseline = fx.sample()
        for name, changes in (
            ('unknown-depth', {'depth': dict(baseline['depth'], data=bytes(len(fx.DEPTH)))}),
            ('unknown-grid', {'grid': dict(baseline['grid'], cells=[-1] * 600)}),
            ('communication-loss', {'disconnected': True}),
            ('native-fault', {'persistent_fault': True}),
        ):
            with self.subTest(name=name):
                raw = copy.deepcopy(baseline)
                raw.update(changes)
                before = copy.deepcopy(raw)
                clean = ShadowNavigator(clock=lambda: 10., expected_boot=fx.BOOT,
                    expected_session='S', tof_identities=fx.IDS).ingest(raw)
                advised = copy.deepcopy(raw)
                advised['offline_box_comparison'] = copy.deepcopy(diagnostic)
                advised_before = copy.deepcopy(advised)
                result = ShadowNavigator(clock=lambda: 10., expected_boot=fx.BOOT,
                    expected_session='S', tof_identities=fx.IDS).ingest(advised)
                self.assertEqual(raw, before)
                self.assertEqual(advised, advised_before)
                self.assertEqual(result, clean)
                self.assertEqual(result['decision'], 'STOP')
                self.assertFalse(result['motion_authorized'])
                self.assertFalse(result['navigation_qualified'])
                self.assertFalse(result['route_found'])
                self.assertFalse(result['synthetic_route_found'])


if __name__ == '__main__':
    unittest.main()
