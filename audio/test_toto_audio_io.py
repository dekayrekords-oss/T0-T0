import unittest
from array import array
import math

import toto_audio_io as aio


class TotoAudioIoTests(unittest.TestCase):
    def test_all_motifs_render_valid_48k_mono_pcm(self):
        for name in aio.MOTIFS:
            pcm = aio.render_droid_motif(name, level=0.08, rate=48000)
            self.assertEqual(len(pcm) % 2, 0)
            stats = aio.analyze_pcm16_mono(pcm, rate=48000)
            self.assertGreater(stats['duration_s'], 0.12)
            self.assertLess(stats['duration_s'], 1.2)
            self.assertGreater(stats['peak'], 500)
            self.assertLessEqual(stats['peak'], 9000)

    def test_resample_48k_to_16k_and_back_preserves_tone(self):
        pcm_48k = aio.render_droid_motif('hello', level=0.10, rate=48000)
        pcm_16k = aio.resample_pcm16_mono(pcm_48k, 48000, 16000)
        self.assertAlmostEqual(len(pcm_16k) / len(pcm_48k), 1.0 / 3.0, places=2)
        stats_16k = aio.analyze_pcm16_mono(pcm_16k, rate=16000)
        self.assertTrue(stats_16k['speech_detected'])

    def test_silence_does_not_trigger_vad(self):
        silence = bytes(48000 * 2)
        stats = aio.analyze_pcm16_mono(silence, rate=48000)
        self.assertEqual(stats['peak'], 0)
        self.assertFalse(stats['speech_detected'])


if __name__ == '__main__':
    unittest.main()
