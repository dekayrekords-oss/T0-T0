import struct
import unittest

from kinect_depth_evidence import assess_depth, WIDTH, HEIGHT, FRAME


def frame(value=1000, *, big=False, padding=0):
    row = struct.pack('>H' if big else '<H', value) * WIDTH + b'\xff' * padding
    return row * HEIGHT


def assess(data=None, **changes):
    args = dict(width=WIDTH, height=HEIGHT, encoding='16UC1', step=WIDTH * 2,
                is_bigendian=False, frame_id=FRAME, receipt_age_s=.1, source_age_s=.2)
    args.update(changes)
    return assess_depth(frame() if data is None else data, **args)


class DepthEvidenceTests(unittest.TestCase):
    def test_all_pixels_observed_but_never_navigation(self):
        out = assess()
        self.assertTrue(out['payload_valid'])
        self.assertEqual((out['valid_pixels'], out['unknown_pixels']), (WIDTH * HEIGHT, 0))
        self.assertEqual(out['minimum_depth_mm'], 1000)
        self.assertEqual(len(out['regions']), 9)
        self.assertEqual(sum(r['total_pixels'] for r in out['regions']), WIDTH * HEIGHT)
        for key in ('motion_authorized', 'navigation_valid', 'geometry_usable'):
            self.assertIs(out[key], False)

    def test_all_zero_is_unknown_not_free(self):
        out = assess(frame(0))
        self.assertTrue(out['payload_valid'])
        self.assertEqual(out['valid_pixels'], 0)
        self.assertEqual(out['unknown_pixels'], WIDTH * HEIGHT)
        self.assertIsNone(out['minimum_depth_mm'])
        self.assertTrue(all(r['minimum_depth_mm'] is None for r in out['regions']))

    def test_big_endian_and_padding_are_respected(self):
        out = assess(frame(1234, big=True, padding=16), step=WIDTH * 2 + 16, is_bigendian=True)
        self.assertTrue(out['payload_valid'])
        self.assertEqual(out['minimum_depth_mm'], 1234)

    def test_mixed_pixels_and_image_region_are_exact(self):
        data = bytearray(frame(0))
        struct.pack_into('<H', data, 0, 400)
        struct.pack_into('<H', data, ((HEIGHT // 2) * WIDTH + WIDTH // 2) * 2, 1500)
        struct.pack_into('<H', data, (WIDTH * HEIGHT - 1) * 2, 10000)
        out = assess(data)
        self.assertEqual((out['valid_pixels'], out['unknown_pixels']), (2, WIDTH * HEIGHT - 2))
        self.assertEqual([out['regions'][i]['minimum_depth_mm'] for i in (0, 4, 8)], [400, 1500, None])

    def test_saturated_depth_is_unknown_in_both_endian_padded_layouts(self):
        for big in (False, True):
            out = assess(frame(10000, big=big, padding=16),
                         step=WIDTH * 2 + 16, is_bigendian=big)
            self.assertTrue(out['payload_valid'])
            self.assertEqual(out['valid_pixels'], 0)
            self.assertEqual(out['unknown_pixels'], WIDTH * HEIGHT)
            self.assertIsNone(out['minimum_depth_mm'])

    def test_9999_known_but_saturation_unknown(self):
        data = bytearray(frame(10000))
        struct.pack_into('<H', data, 0, 9999)
        out = assess(data)
        self.assertEqual(out['valid_pixels'], 1)
        self.assertEqual(out['unknown_pixels'], WIDTH * HEIGHT - 1)
        self.assertEqual(out['minimum_depth_mm'], 9999)

    def test_out_of_range_pixel_discards_entire_partial_result(self):
        data = bytearray(frame())
        struct.pack_into('<H', data, len(data) - 2, 10001)
        out = assess(data)
        self.assertFalse(out['payload_valid'])
        self.assertEqual(out['valid_pixels'], 0)
        self.assertIsNone(out['minimum_depth_mm'])
        self.assertEqual(out['regions'], [])

    def test_old_source_with_new_receipt_and_clock_anomalies_rejected(self):
        for field in ('receipt_age_s', 'source_age_s'):
            for value in (-.1, .50001, True, None, float('nan'), float('inf'), 10 ** 1000):
                with self.subTest(field=field, value=str(value)[:20]):
                    self.assertFalse(assess(**{field: value})['payload_valid'])

    def test_bad_geometry_encoding_buffer_and_flag_rejected(self):
        for changes in ({'width': True}, {'width': 320}, {'height': 1},
                        {'encoding': '32FC1'}, {'frame_id': 'base_link'},
                        {'is_bigendian': 0}, {'step': True}, {'step': 1281},
                        {'step': 2000}):
            self.assertFalse(assess(**changes)['payload_valid'])
        for data in (b'', frame()[:-1], frame() + b'\x00\x00', [0] * 20, memoryview(frame())):
            self.assertFalse(assess(data)['payload_valid'])


if __name__ == '__main__':
    unittest.main()
