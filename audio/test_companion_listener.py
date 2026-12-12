import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from companion_listener import NoMotionListener, existing_input_owners, main


class HostTests(unittest.TestCase):
    def test_ambiguous_backend_refuses_before_asr_or_microphone(self):
        with patch('companion_listener.existing_input_owners', return_value=[]), \
             patch('companion_listener.os.open', return_value=44), \
             patch('companion_listener.os.close'), patch('companion_listener.fcntl.flock'), \
             patch('companion_listener.signal.signal'), \
             patch('companion_listener.DashboardChat') as chat, \
             patch('companion_listener.M1ACapture') as capture, \
             patch('companion_listener.WhistlePrivateWorker') as asr, \
             patch('companion_listener.VoiceOutput') as output, \
             contextlib.redirect_stdout(io.StringIO()):
            chat.return_value.ensure_ready.return_value = False
            self.assertEqual(main(['--listen', '--spoken-backend']), 2)
        chat.return_value.ensure_ready.assert_called_once_with()
        capture.assert_not_called(); asr.assert_not_called(); output.assert_not_called()

    def test_audible_candidate_requires_shared_lease_before_device_io(self):
        with patch('companion_listener.M1ACapture') as capture, \
             patch('companion_listener.WhistlePrivateWorker') as asr, \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit): main(['--listen','--audible'])
        capture.assert_not_called();asr.assert_not_called()
        unit=(Path(__file__).parent/'toto-companion-listener.service').read_text()
        self.assertIn('RuntimeDirectoryMode=0700',unit)
        self.assertIn('RuntimeDirectoryPreserve=yes',unit)
        self.assertIn('--playback-lease /run/toto-audio/playback.lock',unit)

    def test_unsafe_or_busy_lease_refuses_before_device_io(self):
        from playback_lease import PlaybackLease
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve()
            lease=PlaybackLease(root/'speaker.lock')
            self.assertTrue(lease.acquire())
            try:
                for path in (root/'speaker.lock', Path('relative.lock')):
                    with patch('companion_listener.existing_input_owners',return_value=[]), \
                         patch('companion_listener.M1ACapture') as capture, \
                         patch('companion_listener.WhistlePrivateWorker') as asr, \
                         patch('companion_listener.DashboardChat') as chat, \
                         contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(main(['--listen','--audible','--playback-lease',str(path)]),2)
                    capture.assert_not_called();asr.assert_not_called();chat.assert_not_called()
            finally:
                lease.release()

    def test_default_script_launch_is_inert_without_reaction_import_path(self):
        directory = Path(__file__).resolve().parent
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        result = subprocess.run([sys.executable, '-B', str(directory/'companion_listener.py')],
                                cwd=directory, env=env, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(json.loads(result.stdout)['state'], 'not_started')

    def test_candidate_service_import_root_matches_sibling_package_layout(self):
        directory = Path(__file__).resolve().parent
        unit = (directory/'toto-companion-listener.service').read_text()
        self.assertIn('WorkingDirectory=/home/robot/robot-setup/audio', unit)
        self.assertIn('Environment=PYTHONPATH=/home/robot/robot-setup\n', unit)
        env = dict(os.environ, PYTHONPATH=str(directory.parent))
        result = subprocess.run([sys.executable, '-B', '-c',
                                 'from conversation_bridge import ConversationSession; '
                                 's=ConversationSession(quiet=False); '
                                 'print(s.submit("Toto", now=1)["output"]["reaction_id"])'],
                                cwd=directory, env=env, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertTrue(result.stdout.decode().strip().startswith('curiosity-'))

    def make(self, text='Toto hello', *, quiet=False, chat_response=None):
        self.clock = [1.0]
        self.capture = Mock()
        self.capture.capture.return_value = b'private synthetic PCM'
        self.transcriber = Mock()
        self.transcriber.transcribe.return_value = text
        self.chat = Mock(return_value=chat_response or {'reply': 'hello'})
        self.voice = Mock()
        self.voice.respond.side_effect = lambda *args, **kwargs: kwargs['before_play']()
        return NoMotionListener(self.capture, self.transcriber, self.chat, self.voice,
                                 quiet=quiet, clock=lambda: self.clock[0], places=('kitchen',))

    def test_default_cli_has_no_device_io(self):
        output = io.StringIO()
        with patch('companion_listener.M1ACapture') as capture, \
                patch('companion_listener.WhistlePrivateWorker') as asr, \
                contextlib.redirect_stdout(output):
            self.assertEqual(main([]), 0)
        capture.assert_not_called()
        asr.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())['state'], 'not_started')

    def test_existing_owner_refuses_without_device_io(self):
        with patch('companion_listener.existing_input_owners', return_value=[123]), \
                patch('companion_listener.M1ACapture') as capture, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--listen']), 2)
        capture.assert_not_called()

    def test_explicit_listener_warms_asr_before_capture_and_closes(self):
        order = []
        host = Mock()
        host.transcriber.start.side_effect = lambda: order.append('model_warmup')
        host.step.side_effect = lambda: order.append('capture_step') or {'state': 'ignored', 'played': False}
        event = Mock()
        event.is_set.return_value = False
        with patch('companion_listener.existing_input_owners', return_value=[]), \
                patch('companion_listener.os.open', return_value=44), \
                patch('companion_listener.os.close') as close_fd, \
                patch('companion_listener.fcntl.flock'), \
                patch('companion_listener.signal.signal'), \
                patch('companion_listener.threading.Event', return_value=event), \
                patch('companion_listener.M1ACapture'), \
                patch('companion_listener.WhistlePrivateWorker'), \
                patch('companion_listener.VoiceOutput'), \
                patch('companion_listener.NoMotionListener', return_value=host), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--listen']), 0)
        self.assertEqual(order, ['model_warmup', 'capture_step'])
        host.close.assert_called_once()
        close_fd.assert_called_once_with(44)

    def test_owner_inventory_does_not_expose_args(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for pid, argv in ((10, b'python3\0/x/toto_attention_listener.py\0private\0'),
                              (11, b'arecord\0-D\0plughw:CARD=M1A,DEV=0\0'),
                              (12, b'python3\0unrelated.py\0'), (13, b'python3\0/x/companion_listener.py\0')):
                (root / str(pid)).mkdir()
                (root / str(pid) / 'cmdline').write_bytes(argv)
            self.assertEqual(sorted(existing_input_owners(root, own_pid=13)), [10, 11])

    def test_unwoken_commands_never_reach_model_or_output(self):
        for phrase in ('come here', 'find me', 'go to kitchen', 'find Bonez'):
            host = self.make(phrase)
            self.assertEqual(host.step()['state'], 'ignored')
            self.chat.assert_not_called()
            self.voice.respond.assert_not_called()

    def test_each_navigation_proposal_cannot_reach_action_or_model(self):
        for phrase in ('Toto come here', 'Toto find me', 'Toto go to kitchen', 'Toto find Bonez', 'Toto find a cat'):
            host = self.make(phrase)
            result = host.step()
            self.assertEqual(result['state'], 'proposal')
            self.chat.assert_not_called()
            self.assertNotIn('navigation_request', result)
            kwargs = self.voice.respond.call_args.kwargs
            self.assertEqual(kwargs['mode'], 'binary')
            self.assertTrue(kwargs['reaction_id'].startswith('uncertainty-'))
            self.assertNotIn('emotion', kwargs)

    def test_model_action_fields_stay_text_no_action(self):
        host = self.make(chat_response={'reply': 'drive forward', 'actions': ['drive']})
        self.assertEqual(host.step(), {'state': 'replied', 'played': True})
        self.assertEqual(self.voice.respond.call_args.args, ('',))

    def test_quiet_mutes_not_privacy_off(self):
        host = self.make(quiet=True)
        self.assertEqual(host.step(), {'state': 'replied', 'played': False})
        self.chat.assert_called_once()
        self.voice.respond.assert_not_called()

    def test_metadata_has_no_private_text_or_pcm(self):
        host = self.make('Toto secret synthetic message')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = host.step()
        self.assertEqual(output.getvalue(), '')
        self.assertEqual(set(result), {'state', 'played'})
        self.assertNotIn('secret', str(result))

    def test_capture_failure_does_not_start_asr(self):
        host = self.make()
        self.capture.capture.side_effect = RuntimeError('capture failed')
        with self.assertRaises(RuntimeError):
            host.step()
        self.transcriber.transcribe.assert_not_called()

    def test_stale_recognition_dropped_before_model(self):
        host = self.make()
        def delayed(_):
            self.clock[0] += 9
            return 'Toto hello'
        self.transcriber.transcribe.side_effect = delayed
        self.assertEqual(host.step()['state'], 'stale_transcript')
        self.chat.assert_not_called()
        self.voice.respond.assert_not_called()

    def test_late_model_reply_dropped(self):
        host = self.make()
        def delayed(_,**kwargs):
            self.clock[0] += 11
            return {'reply': 'late'}
        self.chat.side_effect = delayed
        self.assertEqual(host.step()['state'], 'discarded')
        self.voice.respond.assert_not_called()

    def test_asr_and_chat_share_remaining_eligibility_budget(self):
        host=self.make()
        def asr(_):
            self.clock[0]+=6
            return 'Toto hello'
        self.transcriber.transcribe.side_effect=asr
        def reply(_,*,timeout):
            self.assertEqual(timeout,2)
            self.clock[0]+=2
            return {'reply':'too late'}
        self.chat.side_effect=reply
        self.assertEqual(host.step(),{'state':'discarded','played':False})
        self.voice.respond.assert_not_called()

    def test_render_claim_expires_at_shared_deadline(self):
        host=self.make('Toto')
        def render(*args,**kwargs):
            self.assertEqual(kwargs['render_deadline'],9)
            self.assertEqual(kwargs['playback_deadline'],9)
            self.clock[0]=9
            return kwargs['before_play']()
        self.voice.respond.side_effect=render
        self.assertFalse(host.step()['played'])

    def test_binary_uses_only_local_canonical_reaction(self):
        host = self.make(chat_response={'reply': 'hello', 'reaction_id': 'celebration-10',
                                        'sound': 'arbitrary command', 'actions': ['drive']})
        self.assertTrue(host.step()['played'])
        kwargs = self.voice.respond.call_args.kwargs
        self.assertTrue(kwargs['reaction_id'].startswith('agreement-'))
        self.assertNotIn('variant', kwargs)
        self.assertNotIn('sound', kwargs)
        self.assertNotIn('actions', kwargs)

    def test_english_delivery_has_no_reaction_request(self):
        host = self.make()
        host.session.mode = 'english'
        self.assertTrue(host.step()['played'])
        self.assertEqual(self.voice.respond.call_args.args, ('hello',))
        self.assertNotIn('reaction_id', self.voice.respond.call_args.kwargs)

    def test_signal_during_model_drops_reply(self):
        host = self.make()
        def stopped(_,**kwargs):
            host.stopped.set()
            return {'reply': 'late'}
        self.chat.side_effect = stopped
        self.assertEqual(host.step()['state'], 'stopped')
        self.voice.respond.assert_not_called()

    def test_final_delivery_claim_rechecked_after_render(self):
        host = self.make('Toto')
        def slow_render(*args, **kwargs):
            self.clock[0] += 11
            return kwargs['before_play']()
        self.voice.respond.side_effect = slow_render
        self.assertFalse(host.step()['played'])

    def test_close_stops_future_work_and_asr(self):
        host = self.make()
        host.close()
        self.assertEqual(host.step()['state'], 'stopped')
        self.transcriber.close.assert_called_once()
        self.capture.capture.assert_not_called()


if __name__ == '__main__':
    unittest.main()
