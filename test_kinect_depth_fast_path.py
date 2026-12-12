import random
import struct
import unittest
from unittest.mock import patch

from kinect_depth_evidence import assess_depth, WIDTH, HEIGHT, FRAME


def args(step, big):
    return dict(width=WIDTH, height=HEIGHT, encoding='16UC1', step=step,
                is_bigendian=big, frame_id=FRAME, receipt_age_s=.1,
                source_age_s=.2)


class NumpyFastPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import numpy  # noqa: F401
        except ImportError:
            raise unittest.SkipTest('numpy unavailable; explicit optional backend test skipped')

    def check_parity(self, data, **kwargs):
        py = assess_depth(data, backend='python', **kwargs)
        np = assess_depth(data, backend='numpy', **kwargs)
        self.assertEqual(np, py)

    def test_seeded_full_frames_padding_and_endian(self):
        rng = random.Random(8675309)
        for big in (False, True):
            padding = 16 + (8 if big else 0)
            step = WIDTH * 2 + padding
            endian = '>' if big else '<'
            data = bytearray()
            for _ in range(HEIGHT):
                row = [rng.choice((0, rng.randrange(1, 10001))) for _ in range(WIDTH)]
                data.extend(struct.pack(endian + ('H' * WIDTH), *row))
                data.extend(b'PAD!' * (padding // 4))
            self.check_parity(data, **args(step, big))

    def test_malformed_and_out_of_range_match(self):
        data = bytearray(HEIGHT * (WIDTH * 2 + 16))
        kwargs = args(WIDTH * 2 + 16, False)
        self.check_parity(data[:-1], **kwargs)
        # The invalid pixel is in the final row's payload, not its padding.
        struct.pack_into('<H', data, (HEIGHT - 1) * kwargs['step'] + (WIDTH - 1) * 2, 10001)
        self.check_parity(data, **kwargs)

    def test_thirds_boundaries_zeros_and_maximum(self):
        for big in (False, True):
            data = bytearray(WIDTH * HEIGHT * 2)
            for row in (0, 159, 160, 319, 320, 479):
                for col in (0, 213, 214, 426, 427, 639):
                    struct.pack_into('>H' if big else '<H', data,
                                     (row * WIDTH + col) * 2, 10000 - col - row)
            self.check_parity(data, **args(WIDTH * 2, big))
            self.check_parity(bytes(WIDTH * HEIGHT * 2), **args(WIDTH * 2, big))

    def test_saturation_unknown_and_9999_known_with_padding_endian(self):
        for big in (False, True):
            endian = '>' if big else '<'
            padding = 16
            step = WIDTH * 2 + padding
            data = bytearray()
            for _ in range(HEIGHT):
                data.extend(struct.pack(endian + ('H' * WIDTH), *([10000] * WIDTH)))
                data.extend(b'PAD!' * (padding // 4))
            struct.pack_into(endian + 'H', data, 0, 9999)
            self.check_parity(data, **args(step, big))
            out = assess_depth(data, backend='python', **args(step, big))
            self.assertEqual(out['valid_pixels'], 1)
            self.assertEqual(out['unknown_pixels'], WIDTH * HEIGHT - 1)
            self.assertEqual(out['minimum_depth_mm'], 9999)

    def test_invalid_metadata_and_ages_match(self):
        data = bytes(WIDTH * HEIGHT * 2)
        for key, values in {'width': (True, 641), 'step': (1281, 1538),
                            'is_bigendian': (1, None),
                            'receipt_age_s': (True, -.1, float('nan'), 10**1000),
                            'source_age_s': (.501, float('inf'))}.items():
            for value in values:
                kwargs = args(WIDTH * 2, False); kwargs[key] = value
                self.check_parity(data, **kwargs)

    def test_mutable_input_frozen_before_numpy_view(self):
        import numpy as np
        raw = bytearray(struct.pack('<H', 1000) * WIDTH * HEIGHT)
        original = np.ndarray
        def mutate_then_view(*a, **kw):
            self.assertIs(type(kw['buffer']), bytes)
            raw[:] = bytes(len(raw))
            return original(*a, **kw)
        with patch('numpy.ndarray', side_effect=mutate_then_view):
            result = assess_depth(raw, backend='numpy', **args(WIDTH * 2, False))
        self.assertEqual(result['valid_pixels'], WIDTH * HEIGHT)


class BackendSelectionTests(unittest.TestCase):
    def test_mutable_input_frozen_before_python_view(self):
        raw = bytearray(struct.pack('<H', 1000) * WIDTH * HEIGHT)
        original = struct.iter_unpack
        def mutate_then_unpack(*a, **kw):
            raw[:] = bytes(len(raw))
            return original(*a, **kw)
        with patch('kinect_depth_evidence.struct.iter_unpack', side_effect=mutate_then_unpack):
            result = assess_depth(raw, backend='python', **args(WIDTH * 2, False))
        self.assertEqual(result['valid_pixels'], WIDTH * HEIGHT)

    def test_no_silent_fallback_and_invalid_input_before_import(self):
        import builtins
        original = builtins.__import__
        def unavailable(name, *a, **kw):
            if name == 'numpy': raise ImportError('test absence')
            return original(name, *a, **kw)
        data = bytes(WIDTH * HEIGHT * 2)
        with patch('builtins.__import__', side_effect=unavailable):
            with self.assertRaises(RuntimeError):
                assess_depth(data, backend='numpy', **args(WIDTH * 2, False))
            self.assertFalse(assess_depth(b'', backend='numpy', **args(WIDTH * 2, False))['payload_valid'])
        with self.assertRaises(ValueError):
            assess_depth(data, backend='auto', **args(WIDTH * 2, False))


if __name__ == '__main__':
    unittest.main()
