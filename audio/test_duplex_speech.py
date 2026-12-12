from array import array
from pathlib import Path
import tempfile
import threading
import time
import unittest
import wave
from duplex_speech import DuplexSpeech, interruption_followup
from speech_capture import UtteranceEndpoint


class Controller:
    alsa_device = 'hw:CARD=M1A,DEV=0'
    voice_mode = 'english'
    def __init__(self): self.calls = 0
    def speak_text(self, text, **kwargs):
        self.calls += 1
        event = kwargs.get('cancel_event')
        for _ in range(100):
            if event and event.is_set():
                return {'played': False}
            time.sleep(.001)
        return {'played': True}
    def record_microphone(self, *args, **kwargs): return {'regular': True}


class DuplexTests(unittest.TestCase):
    def test_wait_preserves_correction_but_plain_stop_still_stops(self):
        self.assertEqual(interruption_followup('Wait, you talked about your body again.'),
                         'you talked about your body again.')
        self.assertEqual(interruption_followup('Wait actually what does your lidar do'),
                         'actually what does your lidar do')
        for text in ('wait', 'wait there', 'wait ten seconds', 'stop talking', 'be quiet'):
            self.assertEqual(interruption_followup(text), '')

    def test_residual_echo_bursts_do_not_interrupt_but_sustained_speech_does(self):
        endpoint = UtteranceEndpoint(start_votes=12, vote_window=15, start_timeout=10)
        for i in range(100):
            endpoint.feed(bytes([i]), i % 20 < 5)
        self.assertFalse(endpoint.started)
        for i in range(12): endpoint.feed(b'human', True)
        self.assertTrue(endpoint.started)
        pcm, _ = endpoint.result()
        self.assertIn(bytes([99]), pcm)  # Pre-roll retains the beginning.

    def test_interruption_cancels_playback_and_preserves_audio_for_next_capture(self):
        raw = array('h', [100, -100] * 24000).tobytes()
        def capture(device, **kw):
            kw['on_ready']()
            time.sleep(.01)
            kw['on_speech']()
            self.assertTrue(kw['stop_event'].wait(.5))
            return raw, {'speech_detected': True}
        ctl = Controller(); duplex = DuplexSpeech(ctl, capture=capture); duplex.attach()
        result = ctl.speak_text('This will be interrupted.')
        self.assertTrue(result['interrupted'])
        self.assertFalse(result['played'])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'capture.wav'
            stats = ctl.record_microphone(wav_16k_out=path)
            self.assertTrue(stats['barge_in'])
            with wave.open(str(path)) as wav:
                self.assertEqual(wav.getframerate(), 16000)
                self.assertGreater(wav.getnframes(), 1000)
        self.assertEqual(ctl.record_microphone(), {'regular': True})

    def test_no_interruption_releases_capture_on_playback_end(self):
        released = threading.Event()
        def capture(device, **kw):
            kw['on_ready']()
            self.assertTrue(kw['stop_event'].wait(.5))
            released.set()
            return b'', {'speech_detected': False}
        ctl = Controller(); duplex = DuplexSpeech(ctl, capture=capture); duplex.attach()
        self.assertTrue(ctl.speak_text('Hello')['played'])
        self.assertTrue(released.is_set())
        self.assertFalse(duplex.pending)

    def test_capture_failure_does_not_break_voice(self):
        def capture(*a, **kw): raise OSError('device busy')
        ctl = Controller(); duplex = DuplexSpeech(ctl, capture=capture); duplex.attach()
        result = ctl.speak_text('Hello')
        self.assertTrue(result['played'])
        self.assertFalse(result['duplex_capture'])
        self.assertEqual(result['duplex_error'], 'OSError')

    def test_playback_exception_stops_capture(self):
        released = threading.Event()
        def capture(device, **kw):
            kw['on_ready']()
            self.assertTrue(kw['abort_event'].wait(.5))
            released.set()
            return b'', {}
        ctl = Controller()
        def fail(*a, **kw): raise RuntimeError('playback failed')
        ctl.speak_text = fail
        duplex = DuplexSpeech(ctl, capture=capture); duplex.attach()
        with self.assertRaises(RuntimeError): ctl.speak_text('Hello')
        self.assertTrue(released.is_set())

    def test_non_echo_cancelling_device_and_background_do_not_open_second_capture(self):
        def capture(*a, **kw): self.fail('must not open another microphone')
        ctl = Controller(); duplex = DuplexSpeech(ctl, capture=capture); duplex.attach()
        thread = threading.Thread(target=lambda: ctl.speak_text('Background'))
        thread.start(); thread.join()
        ctl.alsa_device = 'plughw:CARD=Audio,DEV=0'
        self.assertTrue(ctl.speak_text('Fallback')['played'])

    def test_pending_interruption_prevents_another_reply_over_the_person(self):
        ctl = Controller(); duplex = DuplexSpeech(ctl); duplex.attach()
        duplex.pending.append((b'audio', {}))
        self.assertTrue(ctl.speak_text('Should wait')['interrupted'])
        self.assertEqual(ctl.calls, 0)


if __name__ == '__main__': unittest.main()
