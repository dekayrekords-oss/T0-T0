import math
import hashlib
import unittest

from PIL import Image, ImageChops

from reactions.catalog import all_reactions
from reactions.eye_accents import composite


class EyeAccentTests(unittest.TestCase):
    def test_catalog_and_central_preservation(self):
        base = Image.new("RGB", (240, 240), (17, 31, 79))
        # Independent geometric masks: protected face and everything outside
        # the permitted accent annulus. Constructed once for all 300 frames.
        protected = Image.new("L", (240, 240), 0)
        allowed = Image.new("L", (240, 240), 0)
        pp, ap = protected.load(), allowed.load()
        for y in range(240):
            for x in range(240):
                r = math.hypot(x + .5 - 120, y + .5 - 120)
                if r <= 96:
                    pp[x, y] = 255
                if 101 <= r <= 113:
                    ap[x, y] = 255
        outside = ImageChops.invert(allowed)
        rows = all_reactions()
        self.assertEqual(len(rows), 300)
        sigs = []
        for row in rows:
            im = composite(base, row, row["duration_ms"] // 2)
            sigs.append(hashlib.sha256(im.tobytes()).digest())
            diff = ImageChops.difference(base, im).convert("L")
            self.assertIsNone(ImageChops.multiply(diff, protected).getbbox())
            self.assertIsNone(ImageChops.multiply(diff, outside).getbbox())
        self.assertEqual(len(set(sigs)), 300)

    def test_endpoints_and_validation(self):
        row = all_reactions()[0]
        base = Image.new("RGB", (64, 64), (1, 2, 3))
        self.assertEqual(list(composite(base, row, 0).getdata()), list(base.getdata()))
        self.assertEqual(list(composite(base, row, 99999).getdata()), list(base.getdata()))
        for bad in (True, math.nan, math.inf, "1"):
            with self.assertRaises(ValueError): composite(base, row, bad)
        with self.assertRaises(ValueError): composite(Image.new("RGB", (8, 8)), row, 1)

    def test_modes_shape_input_and_determinism(self):
        row = all_reactions()[37]
        for mode in ("RGB", "RGBA", "L"):
            base = Image.new(mode, (64, 64), 19 if mode == "L" else (19, 23, 31, 255) if mode == "RGBA" else (19, 23, 31))
            original = list(base.getdata())
            a = composite(base, row, 511.25)
            b = composite(base, row, 511.25)
            self.assertEqual(a.mode, "RGB")
            self.assertEqual(a.size, (64, 64))
            self.assertEqual(list(a.getdata()), list(b.getdata()))
            self.assertEqual(list(base.getdata()), original)
        with self.assertRaises(ValueError): composite(Image.new("RGB", (64, 32)), row, 1)
        with self.assertRaises(ValueError): composite("not an image", row, 1)


if __name__ == "__main__":
    unittest.main()
