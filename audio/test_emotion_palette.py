import math
import struct
import unittest

import emotion_palette as palette


class EmotionPaletteTests(unittest.TestCase):
    def test_all_descriptors_are_unique_and_bounded(self):
        values = set()
        for emotion in palette.EMOTIONS:
            for variant in range(palette.VARIANT_COUNT):
                d = palette.descriptor(emotion, variant)
                values.add(tuple((n['frequency_hz'], n['duration_s']) for n in d['notes']))
                self.assertLessEqual(len(d["notes"]), 4)
                self.assertLessEqual(d["max_duration_s"], 1.0)
                for note in d["notes"]:
                    self.assertTrue(160 <= note["frequency_hz"] <= 2400)
                    self.assertTrue(0.06 <= note["duration_s"] <= 0.2)
        self.assertEqual(len(values), len(palette.EMOTIONS) * palette.VARIANT_COUNT)

    def test_pcm_is_deterministic_mono_and_bounded(self):
        for emotion, variant in (("warm", 0), ("curious", 127), ("mischievous", 255)):
            first = palette.render_pcm16(emotion, variant)
            self.assertLessEqual(len(first), palette.RATE * 2)
            self.assertEqual(first, palette.render_pcm16(emotion, variant))
            samples = struct.unpack("<%dh" % (len(first) // 2), first)
            self.assertLessEqual(max(abs(x) for x in samples) / 32767, palette.AMPLITUDE_CEILING)

    def test_validation_rejects_bad_inputs(self):
        for args in (("nope", 0), ("warm", True), ("warm", -1), ("warm", 256), ("warm", 0.5)):
            with self.assertRaises(ValueError):
                palette.descriptor(*args)
        for rate in (0, True, 48000.0, 44100, 10 ** 1000, '48000'):
            with self.assertRaises(ValueError):
                palette.render_pcm16("warm", 0, rate=rate)


if __name__ == "__main__":
    unittest.main()
