import struct
import unittest
import hashlib
import json
from pathlib import Path

from near_floor_diagnostics import depth_tiles
from kinect_depth_evidence import WIDTH, HEIGHT, FRAME


def meta(step=WIDTH * 2, big=False, receipt=.1, source=.2):
    return dict(width=WIDTH, height=HEIGHT, encoding='16UC1', step=step,
                is_bigendian=big, frame_id=FRAME, receipt_age_s=receipt,
                source_age_s=source)


def image(value=1000, *, step=WIDTH * 2, big=False):
    endian = '>H' if big else '<H'
    row = struct.pack(endian, value) * WIDTH + b'P' * (step - WIDTH * 2)
    return row * HEIGHT


class NearFloorTileTests(unittest.TestCase):
    def test_fixed_tiles_and_counts(self):
        out = depth_tiles(image(), metadata=meta())
        self.assertTrue(out['payload_valid'])
        self.assertEqual((out['rows'], out['cols'], len(out['tiles'])), (15, 20, 300))
        self.assertEqual((out['valid_pixels'], out['unknown_pixels']), (WIDTH * HEIGHT, 0))
        self.assertTrue(all(t['total_pixels'] == 1024 and t['min_depth_mm'] == 1000
                            and t['max_depth_mm'] == 1000 for t in out['tiles']))
        for key in ('geometry_usable', 'coverage_qualified', 'localization_qualified',
                    'navigation_valid', 'navigation_qualified', 'motion_authorized',
                    'source_binding_verified', 'common_frame_projection'):
            self.assertIs(out[key], False)

    def test_unknown_and_near_band(self):
        data = bytearray(image(0))
        struct.pack_into('<H', data, 0, 800)
        struct.pack_into('<H', data, 2, 1500)
        out = depth_tiles(data, metadata=meta())
        self.assertEqual((out['valid_pixels'], out['unknown_pixels']), (2, WIDTH * HEIGHT - 2))
        self.assertEqual(out['tiles'][0]['near_800_1500_count'], 2)

    def test_padded_big_endian(self):
        out = depth_tiles(image(1234, step=WIDTH * 2 + 16, big=True),
                          metadata=meta(WIDTH * 2 + 16, True))
        self.assertTrue(out['payload_valid'])
        self.assertTrue(all(t['min_depth_mm'] == 1234 for t in out['tiles']))

    def test_invalid_frame_has_no_tiles_and_all_unknown(self):
        data = bytearray(image())
        struct.pack_into('<H', data, len(data) - 2, 10001)
        out = depth_tiles(data, metadata=meta())
        self.assertFalse(out['payload_valid'])
        self.assertEqual(out['tiles'], [])
        self.assertEqual(out['unknown_pixels'], WIDTH * HEIGHT)

    def test_stale_and_corrupt_rejected(self):
        for changes in ({'source_age_s': .50001}, {'receipt_age_s': -1}, {'step': 1281}):
            with self.subTest(changes=changes):
                m = meta(); m.update(changes)
                self.assertFalse(depth_tiles(image(), metadata=m)['payload_valid'])

    def test_saturation_is_unknown(self):
        out = depth_tiles(image(10000), metadata=meta())
        self.assertEqual((out['valid_pixels'], out['unknown_pixels']), (0, WIDTH * HEIGHT))

    def test_six_recorded_shoebox_frames_hash_and_counts(self):
        root = Path(__file__).parent / 'jetson-install/evidence/shoebox-20261016T0231Z'
        for folder in ('box-present', 'box-removed'):
            manifest = json.loads((root / folder / 'manifest.json').read_text())
            for rec in manifest['frames']:
                raw = (root / folder / rec['filename']).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), rec['metadata']['sha256'])
                fields = rec['metadata']
                metadata = {k: fields[k] for k in meta()
                            if k not in ('receipt_age_s', 'source_age_s')}
                metadata.update(receipt_age_s=fields['receipt_processing_s'],
                                source_age_s=fields['source_age_at_capture_s'])
                out = depth_tiles(raw, metadata=metadata)
                self.assertTrue(out['payload_valid'])
                self.assertEqual(sum(t['total_pixels'] for t in out['tiles']), WIDTH * HEIGHT)
                self.assertEqual(sum(t['valid_pixels'] for t in out['tiles']), rec['statistics']['valid_pixels'])

    def test_extra_metadata_and_oversize_rejected(self):
        m = meta(); m['extra'] = False
        self.assertFalse(depth_tiles(image(), metadata=m)['payload_valid'])
        self.assertFalse(depth_tiles(image() + b'x', metadata=meta())['payload_valid'])

    def test_mutable_input_detached(self):
        data = bytearray(image(900))
        out = depth_tiles(data, metadata=meta())
        data[:] = image(2000)
        self.assertEqual(out['tiles'][0]['min_depth_mm'], 900)


if __name__ == '__main__':
    unittest.main()
