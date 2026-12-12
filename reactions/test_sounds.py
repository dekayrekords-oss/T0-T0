import unittest

from reactions import sounds


def reaction(**sound):
    return {"id": "r1", "family": "test", "duration_ms": 1200, "sound": sound}


class SoundAdapterTests(unittest.TestCase):
    def test_bounds_determinism_and_fresh_spec(self):
        r = reaction(emotion="warm", variant=0, start_ms=200)
        a, b = sounds.sound_spec(r), sounds.sound_spec(r)
        self.assertEqual(a, b)
        self.assertIsNot(a, b)
        self.assertEqual(sounds.MAX_AMPLITUDE, 0.08)
        self.assertLessEqual(len(sounds.render_pcm16(r)), sounds.RATE * 2)

    def test_prefix_silence(self):
        r = reaction(emotion="curious", variant=3, start_ms=100)
        pcm = sounds.render_pcm16(r)
        self.assertEqual(pcm[: sounds.RATE * 2 // 10], b"\0" * (sounds.RATE * 2 // 10))

    def test_invalid_descriptors(self):
        cases = [
            reaction(emotion="nope", variant=0, start_ms=0),
            reaction(emotion="warm", variant=True, start_ms=0),
            reaction(emotion="warm", variant=256, start_ms=0),
            reaction(emotion="warm", variant=0, start_ms=-1),
            reaction(emotion="warm", variant=0, start_ms=201),
        ]
        for item in cases:
            with self.assertRaises(ValueError):
                sounds.sound_spec(item)
        with self.assertRaises(ValueError):
            sounds.sound_spec({"id": "x", "family": "x", "duration_ms": 1199,
                               "sound": {"emotion": "warm", "variant": 0, "start_ms": 0}})


if __name__ == "__main__":
    unittest.main()
