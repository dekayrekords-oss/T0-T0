import unittest
from conversation_bridge import ConversationSession


class ConversationBridgeTests(unittest.TestCase):
    def test_defaults_binary_and_quiet(self):
        s = ConversationSession()
        self.assertIsNone(s.submit('Toto', now=1)['output'])
        self.assertEqual(s.mode, 'binary')

    def test_unwoken_request_ignored(self):
        self.assertEqual(ConversationSession().submit('come here', now=1)['status'], 'ignored')

    def test_no_navigation_dispatch(self):
        s = ConversationSession(quiet=False)
        r = s.submit('Toto come here', now=1)
        self.assertNotIn('chat', r)
        self.assertFalse(r['navigation_request']['execute'])
        self.assertFalse(r['execute'])
        self.assertIn("haven't started moving", r['reply'])
        self.assertEqual(r['output']['kind'], 'binary')
        self.assertEqual(r['output']['text'], '')

    def test_chat_payload_and_ephemeral_history(self):
        s = ConversationSession()
        r = s.submit('Toto hello', now=1)
        self.assertEqual(r['chat'], dict(text='hello', vision=False, history=[]))
        self.assertEqual(s.complete(r['generation'], r['request_id'], {'reply': 'Hello'}, now=2)['status'], 'replied')
        self.assertEqual(len(s.submit('and then?', now=3)['chat']['history']), 2)

    def test_extra_model_action_fields_inert(self):
        s = ConversationSession()
        r = s.submit('Toto hello', now=1)
        out = s.complete(r['generation'], r['request_id'], {'reply': 'drive now', 'actions': ['drive'], 'motion_enabled': True}, now=2)
        self.assertFalse(out['execute'])
        self.assertNotIn('actions', out)

    def test_completions_single_use(self):
        s = ConversationSession()
        r = s.submit('Toto hello', now=1)
        s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=2)
        self.assertEqual(s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=3)['status'], 'discarded')

    def test_cancel_drops_reply_and_history(self):
        s = ConversationSession()
        r = s.submit('Toto hello', now=1)
        self.assertFalse(s.submit('stop', now=2)['physical_stop_confirmed'])
        self.assertEqual(s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=3)['status'], 'discarded')
        self.assertEqual(s.submit('Toto hi', now=4)['chat']['history'], [])

    def test_quiet_drops_pending_completion(self):
        s = ConversationSession(quiet=False)
        r = s.submit('Toto hello', now=1)
        self.assertTrue(s.set_quiet(True, now=2)['cancel_output'])
        self.assertEqual(s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=3)['status'], 'discarded')

    def test_superseded_turn(self):
        s = ConversationSession()
        old = s.submit('Toto hello', now=1)
        s.submit('new question', now=2)
        self.assertEqual(s.complete(old['generation'], old['request_id'], {'reply': 'Hi'}, now=3)['status'], 'discarded')

    def test_idle_tick_expires_history(self):
        s = ConversationSession()
        r = s.submit('Toto hello', now=1)
        s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=2)
        s.submit('', now=11)
        self.assertEqual(s.submit('Toto again', now=12)['chat']['history'], [])

    def test_history_bounded_six_messages(self):
        s = ConversationSession()
        for i in range(20):
            r = s.submit('Toto question', now=i)
            s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=i)
        self.assertEqual(len(s.submit('Toto hi', now=21)['chat']['history']), 6)

    def test_bad_reply_consumes_request(self):
        for bad in ({}, {'reply': 'x\x00'}, {'reply': 'x' * 1501}, {'reply': ''}, None):
            s = ConversationSession()
            r = s.submit('Toto hello', now=1)
            with self.assertRaises((ValueError, TypeError)):
                s.complete(r['generation'], r['request_id'], bad, now=2)
            self.assertEqual(s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=3)['status'], 'discarded')

    def test_long_english_not_silently_truncated(self):
        s = ConversationSession(mode='english', quiet=False)
        r = s.submit('Toto hello', now=1)
        out = s.complete(r['generation'], r['request_id'], {'reply': 'x' * 601}, now=2)
        self.assertEqual(out['status'], 'text_only')
        self.assertIsNone(out['output'])

    def test_binary_output_has_canonical_reaction(self):
        s = ConversationSession(quiet=False)
        r = s.submit('Toto hello', now=1)
        out = s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=2)
        from reactions.catalog import get_reaction
        reaction = get_reaction(out['output']['reaction_id'])
        self.assertEqual(reaction['family'], 'agreement')
        self.assertEqual(reaction['sound']['emotion'], 'warm')
        self.assertNotIn('emotion', out['output'])
        self.assertNotIn('variant', out['output'])

    def test_output_reaction_cannot_be_substituted_or_augmented(self):
        s = ConversationSession(quiet=False)
        out = s.submit('Toto', now=1)['output']
        self.assertFalse(s.claim_output(dict(out), now=2))
        self.assertFalse(s.claim_output(dict(out, reaction_id='cheeky-01'), now=2))
        self.assertFalse(s.claim_output(dict(out, actions=['drive']), now=2))
        self.assertTrue(s.claim_output(out, now=2))

    def test_model_cannot_choose_reaction(self):
        s = ConversationSession(quiet=False)
        r = s.submit('Toto hello', now=1)
        out = s.complete(r['generation'], r['request_id'],
                         {'reply': 'Hello', 'reaction_id': 'celebration-10',
                          'physical': {'execute': True}}, now=2)
        self.assertTrue(out['output']['reaction_id'].startswith('agreement-'))
        self.assertFalse(out['execute'])

    def test_close_clears_private_state(self):
        s = ConversationSession()
        r = s.submit('Toto hello', now=1)
        s.close()
        self.assertEqual(s.complete(r['generation'], r['request_id'], {'reply': 'Hi'}, now=2)['status'], 'discarded')

    def test_output_claim_is_single_use(self):
        s = ConversationSession(quiet=False)
        out = s.submit('Toto', now=1)['output']
        self.assertTrue(s.claim_output(out, now=2))
        self.assertFalse(s.claim_output(out, now=3))

    def test_output_claim_rejects_expired_quiet_and_bad_tokens(self):
        s = ConversationSession(quiet=False)
        out = s.submit('Toto', now=1)['output']
        self.assertFalse(s.claim_output(dict(generation=True, request_id=True), now=2))
        s.set_quiet(True, now=3)
        self.assertFalse(s.claim_output(out, now=4))
        s.set_quiet(False, now=5)
        out = s.submit('Toto', now=6)['output']
        self.assertFalse(s.claim_output(out, now=16))


if __name__ == '__main__':
    unittest.main()
