"""End-to-end software tests: real PCM/WAV, mocked player, never devices."""
import hashlib
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
import wave
from unittest.mock import Mock

from companion_listener import NoMotionListener
from reactions.catalog import all_reactions, get_reaction
from reactions.sounds import render_pcm16
from voice_output import VoiceOutput


class ReactionConversationTests(unittest.TestCase):
    def voice(self, player):
        return VoiceOutput(python_path='/unused/python', renderer_path='/unused/renderer',
                           model_path='/unused/model', sink='alsa:plughw:CARD=M1A,DEV=0',
                           playback_runner=player)

    def test_all_300_ids_reach_exact_private_wav_without_device(self):
        current = [None]
        paths, hashes = [], set()

        def launch(argv, **kwargs):
            self.assertEqual(argv[:4], ['aplay', '-q', '-D', 'plughw:CARD=M1A,DEV=0'])
            path = Path(argv[-1])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with wave.open(io.BytesIO(path.read_bytes()), 'rb') as wav:
                self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 48000))
                pcm = wav.readframes(wav.getnframes())
            self.assertEqual(pcm, render_pcm16(current[0]))
            hashes.add(hashlib.sha256(pcm).hexdigest())
            paths.append(path)
            return SimpleNamespace(returncode=0, poll=lambda: 0)

        voice = self.voice(launch)
        for reaction in all_reactions():
            with self.subTest(reaction=reaction['id']):
                current[0] = reaction
                self.assertTrue(voice.respond(reaction_id=reaction['id'], quiet=False))
        self.assertEqual((len(paths), len(hashes)), (300, 300))
        self.assertTrue(all(not path.exists() for path in paths))

    def host(self, transcript, *, quiet=False):
        capture = Mock()
        capture.capture.return_value = b'synthetic private PCM'
        transcriber = Mock()
        transcriber.transcribe.return_value = transcript
        player = Mock(return_value=SimpleNamespace(returncode=0, poll=lambda: 0))
        chat = Mock(return_value={'reply': 'hello', 'reaction_id': 'celebration-10', 'actions': ['drive']})
        # One real clock domain: production uses monotonic for the listener and
        # the player; do not compare a fake host epoch with real monotonic time.
        host = NoMotionListener(capture, transcriber, chat, self.voice(player), quiet=quiet)
        return host, player, chat

    def test_real_session_to_binary_player_for_three_local_events(self):
        for text, family in (('Toto', 'curiosity'), ('Toto hello', 'agreement'),
                             ('Toto come here', 'uncertainty')):
            with self.subTest(text=text):
                host, player, _ = self.host(text)
                self.assertTrue(host.step()['played'])
                self.assertTrue(host.session._issued_output['reaction_id'].startswith(family + '-'))
                self.assertEqual(player.call_count, 1)

    def test_quiet_and_unwoken_sessions_never_launch_player(self):
        for text, quiet in (('Toto hello', True), ('hello', False)):
            host, player, _ = self.host(text, quiet=quiet)
            self.assertFalse(host.step()['played'])
            player.assert_not_called()

    def test_duplicate_or_mutated_output_never_replays(self):
        host, player, _ = self.host('Toto')
        output = host.session.submit('Toto', now=host.clock())['output']
        now = host.clock()
        self.assertFalse(host._deliver(dict(output, reaction_id='cheeky-01'), deadline=now+8, captured_at=now))
        self.assertTrue(host._deliver(output, deadline=now+8, captured_at=now))
        self.assertFalse(host._deliver(output, deadline=now+8, captured_at=now))
        self.assertEqual(player.call_count, 1)

    def test_cancelled_output_stays_silent(self):
        host, player, _ = self.host('Toto')
        output = host.session.submit('Toto', now=host.clock())['output']
        host.session.set_quiet(True, now=host.clock())
        now = host.clock()
        self.assertFalse(host._deliver(output, deadline=now+8, captured_at=now))
        player.assert_not_called()


if __name__ == '__main__':
    unittest.main()
