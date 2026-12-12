"""Sentence playback must retain one utterance owner and bounded render work."""
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import voice_output as output
from playback_lease import PlaybackLease
from test_voice_render_client import wav_bytes


class SentencePlaybackTests(unittest.TestCase):
    def make(self, runner, **kwargs):
        return output.VoiceOutput(python_path='/unused/python', renderer_path='/unused/renderer',
            model_path='/unused/model', sink='alsa:plughw:CARD=M1A,DEV=0',
            english_provider='lion', lion_config_path='/private/lion.json',
            playback_runner=runner, **kwargs)

    def immediate(self):
        return SimpleNamespace(returncode=0, poll=lambda: 0)

    def assert_unlocked(self):
        self.assertTrue(output._LOCK.acquire(False))
        output._LOCK.release()

    def test_first_sentence_plays_before_second_render_finishes_with_one_owner(self):
        second_started, release_second = threading.Event(), threading.Event()
        order = []
        start, end = Mock(return_value=True), Mock()
        claim = Mock(side_effect=[True, False])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve()/'speaker.lock'
            other = PlaybackLease(path)
            def render(text, **kwargs):
                order.append('render ' + text)
                self.assertTrue(output._LOCK.locked())
                self.assertFalse(other.acquire())
                if text == 'Second.':
                    second_started.set()
                    self.assertTrue(release_second.wait(2))
                return wav_bytes()
            first = SimpleNamespace(returncode=None)
            first.poll = lambda: first.returncode
            def wait(timeout):
                self.assertTrue(second_started.wait(2))
                self.assertFalse(other.acquire())
                start.assert_called_once_with(); end.assert_not_called()
                order.append('first player finishing')
                release_second.set()
                first.returncode = 0
            first.wait = wait
            def play(*args, **kwargs):
                self.assertTrue(output._LOCK.locked()); self.assertFalse(other.acquire())
                if order.count('play') == 0:
                    order.append('play'); return first
                order.append('play'); return self.immediate()
            try:
                with patch.object(output, 'render_lion_wav', side_effect=render):
                    self.assertTrue(self.make(play, playback_lease_path=path).respond(
                        'First. Second.', mode='english', quiet=False, before_play=claim,
                        on_playback_start=start, on_playback_end=end))
            finally:
                release_second.set()
            self.assertLess(order.index('play'), order.index('render Second.'))
            self.assertEqual(order.count('play'), 2)
            claim.assert_called_once_with(); start.assert_called_once_with(); end.assert_called_once_with(True)
            self.assertTrue(other.acquire()); other.release(); self.assert_unlocked()

    def test_real_listener_claim_is_not_reused_for_second_sentence(self):
        from companion_listener import NoMotionListener
        runner = Mock(side_effect=lambda *args, **kwargs: self.immediate())
        voice = self.make(runner)
        host = NoMotionListener(Mock(), Mock(), Mock(), voice, quiet=False, mode='english')
        now = time.monotonic()
        event = host.session.submit('Toto hello', now=now)
        issued = event['output']
        self.assertGreater(len(output.split_sentences(issued['text'])), 1)
        with patch.object(host.session, 'claim_output', wraps=host.session.claim_output) as claim, \
                patch.object(output, 'render_lion_wav', return_value=wav_bytes()) as render:
            self.assertTrue(host._deliver(issued, deadline=now+10, captured_at=now))
        self.assertEqual(runner.call_count, len(output.split_sentences(issued['text'])))
        self.assertEqual(render.call_count, runner.call_count)
        self.assertEqual(claim.call_count, 1)
        self.assert_unlocked()

    def test_second_render_failure_finishes_presentation_once_and_releases(self):
        runner = Mock(side_effect=lambda *args, **kwargs: self.immediate())
        start, end = Mock(return_value=True), Mock()
        def render(text, **kwargs):
            if text == 'Second.':
                raise RuntimeError('failed second render')
            return wav_bytes()
        with patch.object(output, 'render_lion_wav', side_effect=render):
            with self.assertRaisesRegex(RuntimeError, 'failed second render'):
                self.make(runner).respond('First. Second.', mode='english', quiet=False,
                    on_playback_start=start, on_playback_end=end)
        runner.assert_called_once(); start.assert_called_once(); end.assert_called_once_with(False)
        self.assert_unlocked()

    def test_cancellation_reaps_prefetch_before_releasing_speaker(self):
        external, second_started, worker_stopped = (threading.Event() for _ in range(3))
        proc = SimpleNamespace(returncode=None)
        proc.poll = lambda: proc.returncode
        def render(text, **kwargs):
            if text == 'Second.':
                second_started.set()
                try:
                    limit = time.monotonic()+2
                    while not kwargs['cancel_event'].is_set() and time.monotonic() < limit:
                        time.sleep(.005)
                    self.assertTrue(kwargs['cancel_event'].is_set())
                    self.assertTrue(output._LOCK.locked())
                    raise RuntimeError('render cancelled')
                finally:
                    worker_stopped.set()
            return wav_bytes()
        def wait(timeout):
            self.assertTrue(second_started.wait(2))
            external.set()
            raise subprocess.TimeoutExpired('owned player', timeout)
        proc.wait = wait
        def stop(child):
            child.returncode = -15
        with patch.object(output, 'render_lion_wav', side_effect=render), \
                patch.object(output, '_stop', side_effect=stop):
            with self.assertRaises(output.VoiceOutputError):
                self.make(lambda *a, **k: proc).respond('First. Second.', mode='english',
                    quiet=False, cancel_event=external)
        self.assertTrue(worker_stopped.is_set()); self.assert_unlocked()

    def test_revoked_claim_never_plays_second_chunk(self):
        eligible = [True]
        runner = Mock(side_effect=lambda *args, **kwargs: self.immediate())
        def render(text, **kwargs):
            if text == 'Second.':
                eligible[0] = False
            return wav_bytes()
        with patch.object(output, 'render_lion_wav', side_effect=render):
            try:
                result = self.make(runner).respond('First. Second.', mode='english', quiet=False,
                    playback_eligible=lambda: eligible[0])
                self.assertIsNone(result)
            except output.VoiceOutputError:
                pass
        runner.assert_called_once(); self.assert_unlocked()

    def test_splitter_handles_embedded_titles_closing_quotes_and_decimals(self):
        self.assertEqual(output.split_sentences('Hello, Dr. Smith. "I am Laszlo." It is 3.5 volts!'),
            ['Hello, Dr. Smith.', '"I am Laszlo."', 'It is 3.5 volts!'])
        self.assertEqual(output.split_sentences('I live in the U.S. Next sentence.'),
                         ['I live in the U.S.', 'Next sentence.'])
        self.assertEqual(output.split_sentences('The U.S. Navy is here. Hello!'),
                         ['The U.S. Navy is here.', 'Hello!'])

    def test_full_text_limit_cannot_be_bypassed_by_splitting(self):
        with patch.object(output, 'render_lion_wav') as render:
            with self.assertRaises(ValueError):
                self.make(Mock()).respond(('A long sentence. '*40), mode='english', quiet=False)
        render.assert_not_called(); self.assert_unlocked()

    def test_callback_validation_happens_before_any_render(self):
        with patch.object(output, 'render_lion_wav') as render:
            with self.assertRaises(ValueError):
                self.make(Mock()).respond_sentences('First. Second.', quiet=False,
                    on_playback_start=object(), on_playback_end=object())
        render.assert_not_called(); self.assert_unlocked()


if __name__ == '__main__':
    unittest.main()
