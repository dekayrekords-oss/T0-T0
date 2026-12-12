import unittest
import threading
from unittest.mock import Mock, patch
from speech_capture import UtteranceEndpoint, capture_utterance


class EndpointTests(unittest.TestCase):
    def test_speaker_filter_ignores_background_then_keeps_first_human_word(self):
        from speaker_focus import VoiceFrames
        radio, human, silence = (bytes([v, 0]) * 960 for v in (2, 1, 0))
        frames = [radio] * 45 + [human] * 45 + [silence] * 60
        gate = VoiceFrames(lambda pcm, rate: (1., 0.) if pcm[-1920] == 1 else (0., 1.), (1., 0.))
        process = Mock(); process.poll.return_value = None
        heard = Mock()
        with patch('speech_capture._vad'), patch('speech_capture.subprocess.Popen', return_value=process), \
             patch('speech_capture.select.select', return_value=([process.stdout], [], [])), \
             patch('speech_capture.os.read', side_effect=lambda *args: frames.pop(0)), \
             patch('speech_capture.voiced_frame', side_effect=lambda frame, *args: frame[0] != 0):
            pcm, stats = capture_utterance('test', start_timeout=5, frame_gate=gate, on_speech=heard)
        heard.assert_called_once()
        self.assertTrue(stats['speaker_verified'])
        self.assertTrue(stats['speech_detected'])
        self.assertGreater(stats['speaker_rejected_windows'], 0)
        self.assertIn(human * 45, pcm)

    def test_speech_starting_just_before_playback_ends_is_retained(self):
        finished = threading.Event()
        frames = [b'\x01\x00' * 960] * 14 + [b'\x00\x00' * 960] * 25
        read_count = [0]
        def read(*args):
            read_count[0] += 1
            if read_count[0] == 8:
                finished.set()  # Playback ends part way into the human onset.
            return frames.pop(0)
        process = Mock()
        process.poll.return_value = None
        heard = Mock()
        with patch('speech_capture._vad'), patch('speech_capture.subprocess.Popen', return_value=process), \
             patch('speech_capture.select.select', return_value=([process.stdout], [], [])), \
             patch('speech_capture.os.read', side_effect=read), \
             patch('speech_capture.voiced_frame', side_effect=lambda frame, *args: frame[0] == 1):
            pcm, stats = capture_utterance('test', start_votes=12, vote_window=15,
                stop_event=finished, on_speech=heard)
        heard.assert_called_once()
        self.assertTrue(stats['speech_detected'])
        self.assertEqual(stats['endpoint_reason'], 'silence')
        self.assertTrue(pcm.startswith(b'\x01\x00' * 960 * 12))
        process.terminate.assert_called_once()

    def run_frames(self, endpoint, count, voiced):
        for _ in range(count):
            if endpoint.feed(b'01', voiced):
                break

    def test_question_longer_than_old_two_second_window(self):
        e = UtteranceEndpoint()
        self.run_frames(e, 15, False)
        self.run_frames(e, 240, True)
        self.assertIsNone(e.reason)
        self.run_frames(e, 40, False)
        pcm, info = e.result()
        self.assertEqual(info['endpoint_reason'], 'silence')
        self.assertGreater(info['voiced_seconds'], 4.5)
        self.assertTrue(info['speech_detected'])

    def test_short_pause_does_not_split_question(self):
        e = UtteranceEndpoint()
        self.run_frames(e, 40, True)
        self.run_frames(e, 20, False)
        self.assertIsNone(e.reason)
        self.run_frames(e, 60, True)
        self.run_frames(e, 40, False)
        self.assertEqual(e.reason, 'silence')

    def test_wake_word_starts_at_idle_deadline(self):
        e = UtteranceEndpoint(start_timeout=2)
        self.run_frames(e, 98, False)
        self.run_frames(e, 8, True)
        self.assertTrue(e.started)
        self.assertIsNone(e.reason)

    def test_half_second_endpoint_keeps_short_pause(self):
        e = UtteranceEndpoint()
        self.run_frames(e, 30, True)
        self.run_frames(e, 24, False)
        self.assertIsNone(e.reason)
        self.run_frames(e, 1, False)
        self.assertEqual(e.reason, 'silence')

    def test_noise_click_does_not_start_conversation(self):
        e = UtteranceEndpoint()
        self.run_frames(e, 1, True)
        self.run_frames(e, 120, False)
        self.assertEqual(e.reason, 'no_speech')
        self.assertFalse(e.result()[1]['speech_detected'])

    def test_continuous_noise_or_speech_has_a_hard_limit(self):
        e = UtteranceEndpoint(max_speech_seconds=15)
        self.run_frames(e, 1000, True)
        self.assertEqual(e.reason, 'maximum_duration')
        self.assertLessEqual(e.total, 755)


if __name__ == '__main__':
    unittest.main()
