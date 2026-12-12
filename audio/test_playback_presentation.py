from pathlib import Path
import sys
import threading
import time
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import voice_output as output
from test_voice_render_client import wav_bytes


class PlaybackPresentationTests(unittest.TestCase):
    def make(self, runner, **kwargs):
        return output.VoiceOutput(
            python_path='/usr/bin/python3', renderer_path='/tmp/r',
            model_path='/tmp/m',
            sink='alsa_output.usb-EMEET_OfficeCore_M1A.mono-fallback',
            playback_runner=runner, **kwargs)

    def immediate(self, returncode=0):
        return SimpleNamespace(returncode=returncode, poll=lambda: returncode)

    def test_quiet_and_precancelled_do_not_invoke_callbacks(self):
        runner = Mock()
        start, end = Mock(), Mock()
        event = threading.Event(); event.set()
        voice = self.make(runner)
        self.assertIsNone(voice.respond(quiet=True, on_playback_start=start,
                                        on_playback_end=end))
        self.assertIsNone(voice.respond(quiet=False, cancel_event=event,
                                        on_playback_start=start,
                                        on_playback_end=end))
        start.assert_not_called(); end.assert_not_called(); runner.assert_not_called()

    def test_callback_pair_is_required_even_for_quiet_requests(self):
        for kwargs in ({'on_playback_start': Mock()},
                       {'on_playback_end': Mock()},
                       {'on_playback_start': object(), 'on_playback_end': Mock()},
                       {'on_playback_start': Mock(), 'on_playback_end': object()}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.make(Mock()).respond(quiet=True, **kwargs)

    def test_launch_failure_does_not_invoke_callbacks(self):
        start, end = Mock(), Mock()
        with self.assertRaises(output.VoiceOutputError):
            self.make(Mock(side_effect=OSError('missing player'))).respond(
                quiet=False, on_playback_start=start, on_playback_end=end)
        start.assert_not_called(); end.assert_not_called()

    def test_render_failure_and_rejected_claim_invoke_neither_callback_or_player(self):
        start, end, runner = Mock(), Mock(), Mock()
        with patch.object(output, 'render_wav', side_effect=RuntimeError('renderer')):
            with self.assertRaises(RuntimeError):
                self.make(runner).respond('hello', mode='english', quiet=False,
                                          on_playback_start=start, on_playback_end=end)
        start.assert_not_called(); end.assert_not_called(); runner.assert_not_called()
        claim = Mock(return_value=False)
        with patch.object(output, 'render_wav', return_value=wav_bytes()):
            self.assertIsNone(self.make(runner).respond(
                'hello', mode='english', quiet=False, before_play=claim,
                on_playback_start=start, on_playback_end=end))
        claim.assert_called_once_with(); start.assert_not_called(); end.assert_not_called()
        runner.assert_not_called()

    def test_start_is_after_handoff_and_success_ends_true(self):
        order = []
        def launch(*args, **kwargs):
            order.append('handoff')
            return self.immediate()
        def start():
            order.append('start'); return True
        def end(success):
            order.append(('end', success))
        self.assertTrue(self.make(launch).respond(
            quiet=False, on_playback_start=start, on_playback_end=end))
        self.assertEqual(order, ['handoff', 'start', ('end', True)])

    def test_start_rejection_calls_end_false_and_releases_output(self):
        start, end = Mock(return_value=False), Mock()
        with self.assertRaises(output.VoiceOutputError):
            self.make(lambda *a, **k: self.immediate()).respond(
                quiet=False, on_playback_start=start, on_playback_end=end)
        start.assert_called_once_with(); end.assert_called_once_with(False)
        self.assertTrue(output._LOCK.acquire(False)); output._LOCK.release()

    def test_start_exception_calls_end_false(self):
        start, end = Mock(side_effect=RuntimeError('presentation rejected')), Mock()
        with self.assertRaises(RuntimeError):
            self.make(lambda *a, **k: self.immediate()).respond(
                quiet=False, on_playback_start=start, on_playback_end=end)
        end.assert_called_once_with(False)

    def test_throwing_start_stops_active_child_and_end_exception_isolated(self):
        proc = SimpleNamespace(returncode=None)
        proc.poll = lambda: proc.returncode
        stopped = Mock(side_effect=lambda child: setattr(child, 'returncode', -15))
        end = Mock(side_effect=RuntimeError('observer failed'))
        def launch(*args, **kwargs):
            proc.wait = Mock()
            return proc
        with patch.object(output, '_stop', stopped):
            with self.assertRaises(RuntimeError):
                self.make(launch).respond(
                    quiet=False, on_playback_start=Mock(side_effect=RuntimeError('reject')),
                    on_playback_end=end)
        stopped.assert_called_once_with(proc)
        end.assert_called_once_with(False)
        self.assertTrue(output._LOCK.acquire(False)); output._LOCK.release()

    def test_callback_exception_does_not_mask_playback_or_strand_lock(self):
        start = Mock(return_value=True)
        end = Mock(side_effect=RuntimeError('observer failed'))
        self.assertTrue(self.make(lambda *a, **k: self.immediate()).respond(
            quiet=False, on_playback_start=start, on_playback_end=end))
        self.assertTrue(output._LOCK.acquire(False)); output._LOCK.release()

    def test_cancel_after_start_calls_end_false(self):
        event = threading.Event()
        proc = SimpleNamespace(returncode=None)
        proc.poll = lambda: proc.returncode
        def stop(child): child.returncode = -15
        def start():
            event.set(); return True
        end = Mock()
        with patch.object(output, '_stop', side_effect=stop):
            with self.assertRaises(output.VoiceOutputError):
                self.make(lambda *a, **k: proc, timeout_s=1).respond(
                    quiet=False, cancel_event=event, on_playback_start=start,
                    on_playback_end=end)
        end.assert_called_once_with(False)

    def test_playback_timeout_after_start_calls_end_false(self):
        proc = SimpleNamespace(returncode=None)
        proc.poll = lambda: proc.returncode
        proc.wait = lambda timeout: (_ for _ in ()).throw(__import__('subprocess').TimeoutExpired('paplay', timeout))
        def stop(child): child.returncode = -15
        end = Mock()
        with patch.object(output, '_stop', side_effect=stop):
            with self.assertRaises(output.VoiceOutputError):
                self.make(lambda *a, **k: proc, timeout_s=.001).respond(
                    quiet=False, on_playback_start=Mock(return_value=True),
                    on_playback_end=end)
        end.assert_called_once_with(False)

    def test_nonzero_player_is_not_presented(self):
        start, end = Mock(), Mock()
        with self.assertRaises(output.VoiceOutputError):
            self.make(lambda *a, **k: self.immediate(1)).respond(
                quiet=False, on_playback_start=start, on_playback_end=end)
        start.assert_not_called(); end.assert_not_called()

    def test_late_child_crossing_playback_deadline_fails_without_retry(self):
        # Deterministic handoff/finish clock: slow rendering on Toto must not
        # expire admission before this test even reaches its owned child.
        now = [100.0]
        proc = SimpleNamespace(returncode=None)
        proc.poll = lambda: proc.returncode
        def wait(timeout):
            now[0] = 100.2
            proc.returncode = 0
        proc.wait = wait
        stop = Mock()
        end = Mock()
        with patch.object(output, '_stop', side_effect=stop), \
                patch.object(output.time, 'monotonic', side_effect=lambda: now[0]), \
                patch.object(output, 'render_droid_motif', return_value=b'\0\0'):
            with self.assertRaises(output.VoiceOutputError):
                self.make(lambda *a, **k: proc, timeout_s=1).respond(
                    quiet=False, playback_deadline=100.1,
                    on_playback_start=Mock(return_value=True),
                    on_playback_end=end)
        end.assert_called_once_with(False)
        stop.assert_not_called()  # child completed; no retry or second launch


if __name__ == '__main__':
    unittest.main()
