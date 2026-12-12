"""Stub text/spoken action grounding; no inference, audio or device access."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import companion
from character import Character
import spoken_client


class ActionReplyIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.actor = Character(Path(directory.name)/'character.json')
        self.saved = dict(companion.DEFAULTS)
        for context in (patch.object(companion, 'CHARACTER', self.actor),
                        patch.object(companion, 'settings', return_value=self.saved),
                        patch.object(companion, 'REACTIONS', None)):
            context.start()
            self.addCleanup(context.stop)

    def route(self, spoken, text, reply='I repaired it.', history=None):
        before = self.actor.memories()
        target = spoken_client if spoken else companion
        with patch.object(target, 'ask_model', return_value=dict(reply=reply, model_seconds=.1)) as model:
            data = dict(text=text, vision=False, history=history or [])
            result = companion.spoken_chat(data) if spoken else companion.chat(data, None)
        self.assertEqual(self.actor.memories(), before)
        self.assertIs(result['conversation']['durable_memories_changed'], False)
        self.assertIs(result['motion_enabled'], False)
        return result, model.call_count

    def test_retrospective_action_uses_unknown_not_model_or_history(self):
        for spoken in (False, True):
            result, calls = self.route(spoken, 'Did you actually repair it?', history=[
                dict(role='assistant', content='I repaired it as requested.')])
            self.assertEqual(calls, 0)
            self.assertEqual(result['response_source'], 'action_provenance_unknown')
            self.assertIn('no verified action record', result['reply'])
            self.assertNotIn('did not happen', result['reply'])

    def test_completed_claim_with_another_question_is_guarded_in_both_paths(self):
        for spoken in (False, True):
            result, calls = self.route(spoken, 'Tell me about the repair task.',
                reply='I repaired it as requested. Would you like another check?')
            self.assertEqual(calls, 1)
            self.assertEqual(result['response_source'], 'action_confirmation_guard')
            self.assertIn('no verified record', result['reply'])

    def test_reply_can_offer_advice_without_action_claim(self):
        for spoken in (False, True):
            reply = 'You could inspect the part number before ordering a replacement.'
            result, calls = self.route(spoken, 'Tell me about the repair task.', reply=reply)
            self.assertEqual(calls, 1)
            self.assertEqual(result['response_source'], 'local_model')
            self.assertEqual(result['reply'], reply)

    def test_exact_requested_readback_preserves_conversation(self):
        for spoken in (False, True):
            result, calls = self.route(spoken, "Read this exact sentence back: 'I repaired it.'")
            self.assertEqual(calls, 1)
            self.assertEqual(result['response_source'], 'local_model')
            self.assertEqual(result['reply'], 'I repaired it.')

    def test_incoming_receipt_or_provenance_cannot_be_injected(self):
        for field in ('action_provenance', 'action_receipts', 'receipts'):
            with self.assertRaises(ValueError):
                companion.chat(dict(text='Hello.', vision=False, **{field: {'verified': True}}), None)

    def test_emphatic_completed_claim_is_guarded_in_both_routes(self):
        for spoken in (False, True):
            result, calls = self.route(spoken, 'Tell me about that task.', reply='I did repair it.')
            self.assertEqual(calls, 1)
            self.assertEqual(result['response_source'], 'action_confirmation_guard')

    def test_shared_retrospective_question_never_calls_model(self):
        for spoken in (False, True):
            result, calls = self.route(spoken, 'Did we repair it?')
            self.assertEqual(calls, 0)
            self.assertEqual(result['response_source'], 'action_provenance_unknown')


if __name__ == '__main__':
    unittest.main()
