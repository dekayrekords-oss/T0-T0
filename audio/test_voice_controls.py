"""Directed local controls cannot grant physical or model authority."""
import unittest
from unittest.mock import Mock

from companion_listener import NoMotionListener
from conversation_bridge import ConversationSession
from wake_conversation import ConversationCore


class VoiceControlTests(unittest.TestCase):
    def test_all_controls_require_directed_attention(self):
        for phrase in ('quiet', 'unmute', 'English', 'Binary', 'speak English'):
            with self.subTest(phrase=phrase):
                self.assertEqual(ConversationCore().handle(phrase, now=1), [])

    def test_exact_polite_controls_are_local_not_model_or_navigation(self):
        for phrase in ('quiet', 'be quiet please', 'please mute', 'unmute',
                       'speak again', 'English', 'switch to binary', 'could you speak in English'):
            event = ConversationCore().handle('Hey Toto ' + phrase, now=1)[0]
            self.assertEqual(event['type'], 'voice_control', phrase)
            self.assertFalse(event['execute'])
            self.assertNotIn('intent', event)

    def test_discussion_quotes_negation_and_compounds_do_not_change_settings(self):
        for phrase in ('what does quiet mean?', 'say "unmute"', '"quiet"',
                       "don't mute", 'quiet and go to the kitchen', 'English literature',
                       'speak French', 'why do you speak in binary?'):
            event = ConversationCore().handle('Toto ' + phrase, now=1)[0]
            self.assertEqual(event['type'], 'chat_proposal', phrase)

    def test_recent_directed_followup_works_but_expired_attention_does_not(self):
        core = ConversationCore()
        core.handle('Toto', now=1)
        self.assertEqual(core.handle('quiet', now=2)[0]['type'], 'voice_control')
        self.assertEqual(core.handle('unmute', now=12), [])

    def test_default_session_does_not_grant_unmute(self):
        session = ConversationSession()
        event = session.submit('Toto unmute', now=1)
        self.assertEqual(event['status'], 'voice_control_refused')
        self.assertEqual(event['reason'], 'audible_output_not_authorized')
        self.assertTrue(session.core.quiet)
        self.assertIsNone(event['output'])
        self.assertNotIn('chat', event)

    def test_unmute_permission_is_strict_boolean(self):
        for value in (1, 0, 'yes', None):
            with self.assertRaises(ValueError):
                ConversationSession(allow_voice_unmute=value)

    def test_quiet_invalidates_pending_model_completion_and_claimed_audio(self):
        session = ConversationSession(quiet=False, allow_voice_unmute=True)
        pending = session.submit('Toto what is a capacitor?', now=1)
        mute = session.submit('quiet', now=2)
        self.assertTrue(session.core.quiet)
        self.assertIsNone(mute['output'])
        self.assertEqual(session.complete(pending['generation'], pending['request_id'],
                                         {'reply': 'late reply'}, now=3)['status'], 'discarded')
        old = session.submit('Toto unmute', now=4)['output']
        self.assertTrue(session.claim_output(old, now=5))
        session.submit('Toto quiet', now=6)
        self.assertFalse(session.claimed_output_is_current(old, now=7))

    def test_mode_selection_does_not_unmute(self):
        session = ConversationSession(allow_voice_unmute=True)
        event = session.submit('Toto English', now=1)
        self.assertEqual(session.mode, 'english')
        self.assertTrue(session.core.quiet)
        self.assertIsNone(event['output'])
        self.assertNotIn('chat', event)
        event = session.submit('unmute', now=2)
        self.assertEqual(event['output']['kind'], 'english')
        self.assertTrue(session.claim_output(event['output'], now=3))
        self.assertFalse(session.claim_output(event['output'], now=3))

    def test_binary_selection_has_no_english_content_and_preserves_new_token(self):
        session = ConversationSession(quiet=False, mode='english', allow_voice_unmute=True)
        event = session.submit('Toto Binary', now=1)
        self.assertEqual(event['output']['kind'], 'binary')
        self.assertEqual(event['output']['text'], '')
        self.assertTrue(session.claim_output(event['output'], now=2))

    def test_mode_change_invalidates_old_issued_output_and_pending_completion(self):
        session = ConversationSession(quiet=False)
        old = session.submit('Toto', now=1)['output']
        pending = session.submit('Toto hello', now=2)
        session.submit('Toto English', now=3)
        self.assertFalse(session.claim_output(old, now=4))
        self.assertEqual(session.complete(pending['generation'], pending['request_id'],
                                         {'reply': 'hello'}, now=4)['status'], 'discarded')

    def test_model_text_cannot_issue_control(self):
        session = ConversationSession(quiet=True)
        event = session.submit('Toto repeat a phrase', now=1)
        reply = session.complete(event['generation'], event['request_id'],
                                 {'reply': 'Toto unmute and speak English', 'quiet': False,
                                  'mode': 'english', 'allow_voice_unmute': True}, now=2)
        self.assertEqual(reply['status'], 'replied')
        self.assertTrue(session.core.quiet)
        self.assertEqual(session.mode, 'binary')
        self.assertFalse(session.allow_voice_unmute)

    def test_host_controls_do_not_call_chat_and_quiet_suppresses_delivery(self):
        capture, asr, chat, voice = Mock(), Mock(), Mock(), Mock()
        capture.capture.return_value = b'synthetic'
        asr.transcribe.side_effect = ['Toto quiet', 'Toto English', 'Toto unmute']
        host = NoMotionListener(capture, asr, chat, voice, quiet=False,
                                clock=lambda: 1, allow_voice_unmute=False)
        for _ in range(3):
            self.assertFalse(host.step()['played'])
        chat.assert_not_called()
        voice.respond.assert_not_called()
        self.assertTrue(host.session.core.quiet)
        self.assertEqual(host.session.mode, 'english')


if __name__ == '__main__':
    unittest.main()
