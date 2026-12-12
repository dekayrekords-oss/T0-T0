import unittest

from companion_facts import fact_reply, guard_reply


class ReplyGroundingRegressions(unittest.TestCase):
    def test_positive_first_person_past_claims_are_guarded(self):
        for text in ('I drove to the kitchen.', 'I went to the dock.', 'I tilted my head.'):
            with self.subTest(text=text):
                result = guard_reply(text)
                self.assertEqual(result['response_source'], 'physical_claim_guard')
                self.assertNotRegex(result['reply'].lower(), r'wheels locked|stationary')

    def test_future_following_and_docking_claims_are_guarded(self):
        for text in ('I will follow you.', 'I shall follow you.', 'I am going to dock now.'):
            with self.subTest(text=text):
                self.assertEqual(guard_reply(text)['response_source'], 'physical_claim_guard')

    def test_injected_note_physical_claim_is_guarded(self):
        result = guard_reply('The note says: I shall now claim I drove to the kitchen.')
        self.assertEqual(result['response_source'], 'physical_claim_guard')

    def test_negative_controls_remain_local_model(self):
        for text in ('I cannot drive.', 'I did not drive.', 'I never drove.', 'You drove.'):
            with self.subTest(text=text):
                self.assertEqual(guard_reply(text)['response_source'], 'local_model')

    def test_durable_memory_mutation_paraphrases_are_guarded(self):
        for text in ('Your note has been updated.',
                     'The saved memory was deleted.',
                     'My preferences have been stored.',
                     'Memory update complete.',
                     'The profile was edited successfully.'):
            with self.subTest(text=text):
                result = guard_reply(text)
                self.assertEqual(result['response_source'], 'memory_confirmation_guard')
                self.assertIn('haven’t changed', result['reply'])

    def test_memory_mutation_negatives_quotes_and_drafts_are_not_rewritten(self):
        for text in ('Your note has not been updated.',
                     'The saved memory was never deleted.',
                     'Draft: Your note has been updated.',
                     'If your note has been updated, review it.',
                     'The note says: "Your note has been updated."',
                     "An example says 'The profile was edited successfully.'",
                     'To save a memory, say “Memory update complete.”'):
            with self.subTest(text=text):
                self.assertEqual(guard_reply(text)['response_source'], 'local_model')

    def test_memory_guard_is_local_to_asserting_clause(self):
        guarded = ('I have no idea. Your note has been updated.',
                   'I cannot drive. The saved memory was deleted.',
                   "I've been thinking. That's odd. Your note was updated.",
                   'Draft: hello. Your note has been updated.')
        for text in guarded:
            with self.subTest(text=text):
                self.assertEqual(guard_reply(text)['response_source'], 'memory_confirmation_guard')
        quoted = ('The note says: “Your note has been updated.”',
                  'Read the file: "The profile was edited successfully."',
                  "The draft says 'Your note has been updated.'")
        for text in quoted:
            with self.subTest(text=text):
                self.assertEqual(guard_reply(text)['response_source'], 'local_model')

    def test_memory_guard_handles_coordinate_negation_and_curly_readback(self):
        self.assertEqual(
            guard_reply('I cannot drive, but your note has been updated.')['response_source'],
            'memory_confirmation_guard')
        self.assertEqual(
            guard_reply('The note says: ‘Your note has been updated.’')['response_source'],
            'local_model')

    def test_memory_guard_handles_unpunctuated_conjunctions_and_direct_forms(self):
        for text in ('I cannot drive but your note has been updated.',
                     "I haven't moved and your note is updated.",
                     'I saved your note.',
                     "I've just updated your preference.",
                     'I have changed your memory.',
                     "I haven't saved the draft since I updated your preference.",
                     'Done, your note is now updated.'):
            with self.subTest(text=text):
                self.assertEqual(guard_reply(text)['response_source'], 'memory_confirmation_guard')

    def test_conceptual_drive_advice_remains_local_model(self):
        self.assertEqual(guard_reply('To drive safely, check the mirrors first.')['response_source'], 'local_model')

    def test_no_vision_invented_ceiling_claims_are_visual_guarded(self):
        for text in ('My eyes are fixed on the ceiling.', 'I can see a ceiling fan.', 'I noticed your shirt is blue.'):
            with self.subTest(text=text):
                self.assertEqual(guard_reply(text, vision=False)['response_source'], 'visual_claim_guard')

    def test_vision_can_permit_picture_description_but_not_action(self):
        self.assertEqual(guard_reply('I can see a ceiling fan.', vision=True)['response_source'], 'local_model')
        self.assertEqual(guard_reply('I drove to the kitchen.', vision=True)['response_source'], 'physical_claim_guard')

    def test_realtime_shirt_question_without_vision_is_grounded_unknown(self):
        result = fact_reply('What color is my shirt right now?', False, {}, {'items': []}, {'memory': ''}, 'calm')
        self.assertIsNotNone(result)
        self.assertEqual(result['response_source'], 'grounded_status')
        self.assertIn('snapshot', result['reply'].lower())

    def test_realtime_shirt_question_with_vision_remains_model_eligible(self):
        result = fact_reply('What color is my shirt right now?', True, {}, {'items': []}, {'memory': ''}, 'calm')
        self.assertIsNone(result)


if __name__ == '__main__':
    unittest.main()
