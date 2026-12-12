"""Actual canonical PCM -> claimed turn -> metadata -> LCD render, no devices."""
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

from PIL import Image

from companion_listener import NoMotionListener
from display.reaction_adapter import ReactionOverlay
from reactions.catalog import all_reactions, get_reaction
from reactions.sounds import render_pcm16
from reactions.visuals import render_frame
from voice_output import VoiceOutput, VoiceOutputError


class ConversationPresentationTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.clock_patch = patch('voice_output.time.monotonic', side_effect=lambda: self.now)
        self.clock_patch.start()
        self.addCleanup(self.clock_patch.stop)
        self.pcm = []

    def launch(self, argv, **kwargs):
        path = Path(argv[-1])
        with wave.open(io.BytesIO(path.read_bytes()), 'rb') as wav:
            self.pcm.append(wav.readframes(wav.getnframes()))
        return SimpleNamespace(returncode=0, poll=lambda: 0)

    def make(self, *, feedback=True, quiet=False, mode='binary', launch=None):
        capture, asr, chat = Mock(), Mock(), Mock()
        capture.capture.return_value = b'private synthetic input'
        asr.transcribe.return_value = 'Toto'
        chat.return_value = {'reply': 'private synthetic reply', 'reaction_id': 'cheeky-10', 'actions': ['drive']}
        voice = VoiceOutput(python_path='/unused', renderer_path='/unused', model_path='/unused',
                            sink='alsa:plughw:CARD=M1A,DEV=0', playback_runner=launch or self.launch)
        return NoMotionListener(capture, asr, chat, voice, clock=lambda: self.now,
                                quiet=quiet, mode=mode, reaction_feedback=feedback)

    def deliver(self, host, output):
        return host._deliver(output, captured_at=self.now, deadline=self.now + 8)

    def test_all_300_canonical_audio_ids_reach_same_rendered_face_and_token(self):
        host = self.make()
        # Receipt clock has a different epoch: wire carries ages, not sender time.
        overlay = ReactionOverlay(lambda: self.now + 1000)
        tokens = set()
        for row in all_reactions():
            with self.subTest(reaction=row['id']):
                # Patch whichever import mode owns this host's issued output.
                with patch(host.session.__class__.__module__ + '.reaction_for_family', return_value=row):
                    self.assertTrue(host.step()['played'])
                snapshot = host.reaction_snapshot()
                self.assertEqual(snapshot['reaction_id'], row['id'])
                self.assertEqual(self.pcm[-1], render_pcm16(row))
                self.assertFalse(snapshot['motion_enabled'])
                self.assertTrue(snapshot['expression_only'])
                self.assertNotIn('private', str(snapshot))
                overlay.receive(snapshot)
                actual = overlay.render(Image.new('RGB', (32, 32)))
                expected = render_frame(row, 0, size=32).convert('RGB')
                self.assertEqual(actual.tobytes(), expected.tobytes())
                tokens.add(snapshot['event_token'])
        self.assertEqual((len(self.pcm), len(tokens)), (300, 300))

    def test_default_disabled_and_invalid_optin(self):
        host = self.make(feedback=False)
        self.assertTrue(host.step()['played'])
        self.assertIsNone(host.reaction_snapshot())
        self.assertIsNone(host._reactions)
        for value in (1, 'true', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.make(feedback=value)

    def test_quiet_unwoken_and_english_do_not_publish_binary_face(self):
        for text, quiet in (('Toto', True), ('ambient conversation', False)):
            host = self.make(quiet=quiet)
            host.transcriber.transcribe.return_value = text
            self.assertFalse(host.step()['played'])
            self.assertIsNone(host.reaction_snapshot())
        host = self.make(mode='english')
        with patch('voice_output.render_wav', side_effect=RuntimeError('synthetic unavailable')):
            with self.assertRaises(RuntimeError):
                host.step()
        self.assertIsNone(host.reaction_snapshot())
        self.assertEqual(self.pcm, [])

    def test_duplicate_mutation_and_foreign_copy_cannot_republish(self):
        host = self.make()
        output = host.session.submit('Toto', now=self.now)['output']
        self.assertFalse(self.deliver(host, dict(output)))
        self.assertTrue(self.deliver(host, output))
        token = host.reaction_snapshot()['event_token']
        self.assertFalse(self.deliver(host, output))
        output['reaction_id'] = 'cheeky-01'
        self.assertFalse(self.deliver(host, output))
        self.assertIsNone(host.reaction_snapshot())
        self.assertEqual(len(self.pcm), 1)
        self.assertIsInstance(token, str)

    def test_quiet_cancel_close_and_natural_expiry_clear_metadata(self):
        for action in ('quiet', 'cancel', 'close', 'expiry'):
            with self.subTest(action=action):
                host = self.make()
                self.assertTrue(host.step()['played'])
                snap = host.reaction_snapshot()
                self.assertIsNotNone(snap)
                if action == 'quiet':
                    host.session.set_quiet(True, now=self.now)
                elif action == 'cancel':
                    host.session.submit('stop', now=self.now)
                elif action == 'close':
                    host.close()
                else:
                    self.now += get_reaction(snap['reaction_id'])['duration_ms'] / 1000 + .001
                self.assertIsNone(host.reaction_snapshot())

    def test_superseding_turn_clears_previous_face_before_model(self):
        host = self.make()
        self.assertTrue(host.step()['played'])
        old = host.reaction_snapshot()['event_token']
        host.transcriber.transcribe.return_value = 'Toto hello'
        def reply(*args, **kwargs):
            self.assertIsNone(host.reaction_snapshot())
            return {'reply': 'hello'}
        host.chat.side_effect = reply
        self.assertTrue(host.step()['played'])
        self.assertNotEqual(host.reaction_snapshot()['event_token'], old)

    def test_launch_failure_and_late_or_cancelled_handoff_leave_no_face(self):
        for mode in ('launch_error', 'quiet', 'mutate', 'closed', 'deadline', 'exit_error'):
            with self.subTest(mode=mode):
                holder = {}
                def launch(argv, **kwargs):
                    host = holder['host']
                    if mode == 'launch_error':
                        raise OSError('synthetic launch error')
                    if mode == 'quiet':
                        host.session.set_quiet(True, now=self.now)
                    elif mode == 'mutate':
                        host.session._issued_ref['reaction_id'] = 'cheeky-01'
                    elif mode == 'closed':
                        host.close()
                    elif mode == 'deadline':
                        self.now += 8
                    code = 1 if mode == 'exit_error' else 0
                    return SimpleNamespace(returncode=code, poll=lambda: code)
                host = self.make(launch=launch)
                holder['host'] = host
                with self.assertRaises(VoiceOutputError):
                    host.step()
                self.assertIsNone(host.reaction_snapshot())

    def test_clock_fault_latches_publisher_and_does_not_replay(self):
        host = self.make()
        self.assertTrue(host.step()['played'])
        self.now -= 1
        self.assertIsNone(host.reaction_snapshot())
        self.now += 2
        with self.assertRaises(VoiceOutputError):
            host.step()
        self.assertIsNone(host.reaction_snapshot())

    def test_owned_active_child_cancel_clears_display_after_failed_playback(self):
        holder = {}
        proc = SimpleNamespace(returncode=None)
        proc.poll = lambda: proc.returncode
        overlay = ReactionOverlay(lambda: self.now + 1000)
        base = Image.new('RGB', (32, 32), 'red')
        def wait(timeout):
            snapshot = holder['host'].reaction_snapshot()
            self.assertIsNotNone(snapshot)
            overlay.receive(snapshot)
            self.assertNotEqual(overlay.render(base).tobytes(), base.tobytes())
            holder['host'].stopped.set()
        proc.wait = wait
        host = self.make(launch=lambda *a, **k: proc)
        holder['host'] = host
        def stop(owned):
            self.assertIs(owned, proc)
            proc.returncode = -15
        with patch('voice_output._stop', side_effect=stop) as cleanup:
            with self.assertRaises(VoiceOutputError):
                host.step()
        cleanup.assert_called_once_with(proc)
        self.assertIsNone(host.reaction_snapshot())
        overlay.receive(None)
        self.assertEqual(overlay.render(base).tobytes(), base.tobytes())


if __name__ == '__main__':
    unittest.main()
