import os, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch
import companion, spoken_client
from character import Character
from conversation_ledger import ConversationLedger


class DualVoice(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.detail = spoken_client.SpokenDetail()
        self.ledger = ConversationLedger()
        self.spoken = []
        for fixture in (patch.object(companion, 'CHARACTER', Character(Path(temp.name)/'character.json')),
                        patch.object(companion, 'settings', return_value=dict(companion.DEFAULTS)),
                        patch.dict(os.environ, TOTO_SPOKEN_CONFIG='fixture', TOTO_FAST_SPOKEN_CONFIG='fast'),
                        patch.object(spoken_client, 'dashboard_detail', self.detail),
                        patch.object(spoken_client, 'fast_available', return_value=True)):
            fixture.start()
            self.addCleanup(fixture.stop)

    def turn(self, text, session=None):
        return companion.spoken_chat(dict(text=text, vision=False, session_id=session),
            ledger=self.ledger, on_delta=self.spoken.append)

    def test_only_guarded_foreground_can_speak_then_follow_up(self):
        entered, release = threading.Event(), threading.Event()
        def slow(payload):
            entered.set()
            release.wait(3)
            return dict(reply='Droplets merge as they fall through a cloud.')
        def fast(payload, on_delta):
            self.assertTrue(entered.wait(1))
            self.assertIn('context', payload)
            on_delta('Droplets fall. Water returns to earth.')
            return dict(reply='Droplets fall. Water returns to earth.')
        with patch.object(spoken_client, 'qwen_detail', side_effect=slow), \
                patch.object(spoken_client, 'ask_fast_model', side_effect=fast) as quick:
            result = self.turn('Why does it rain?')
            self.assertEqual(self.spoken, ['Droplets fall.'])
            self.assertTrue(self.detail._busy)
            release.set()
            for _ in range(100):
                if not self.detail._busy: break
                time.sleep(.005)
            follow = self.turn('Tell me more.', result['conversation']['session_id'])
            self.assertEqual(follow['reply'], 'Droplets merge as they fall through a cloud.')
            self.assertEqual(quick.call_count, 1)
            self.assertEqual(self.spoken, ['Droplets fall.'])
            self.assertFalse(follow['motion_enabled'])

    def test_no_unvalidated_or_reflex_dispatch(self):
        with patch.object(spoken_client, 'ask_fast_model') as fast, patch.object(spoken_client,'qwen_detail') as deep:
            with self.assertRaises(ValueError): self.turn('')
            self.turn('Who are you?')
            fast.assert_not_called()
            deep.assert_not_called()

    def test_private_detail_rejects_wrong_backend_and_never_forwards_tokens(self):
        with patch.object(spoken_client, 'request', return_value=dict(
                motion_enabled=False, ready=True, model='qwen3:8b')) as call:
            self.assertIsNone(spoken_client.qwen_detail({}))
            self.assertEqual(call.call_count, 1)

    def test_foreign_session_cannot_consume_matching_history(self):
        d = self.detail
        generation, _ = d.begin()
        d.commit(generation, 'sessionA', 'question', 'short')
        d._answer = dict(reply='detail')
        history = [dict(role='user',content='question'),dict(role='assistant',content='short')]
        self.assertIsNone(d.begin('Go deeper', 'sessionB', history)[1])
        self.assertIsNone(d.begin('Go deeper', 'sessionA', history)[1])
