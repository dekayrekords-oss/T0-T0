"""Focused contracts for Toto's original adult British expression policy."""
import unittest

import personality


class BritishPersonalityTests(unittest.TestCase):
    def test_profile_is_original_and_adult_without_imitation(self):
        prompt = personality.policy()
        self.assertEqual(personality.PROFILE_ID, 'original-british-snark-v1')
        self.assertIn('original snarky, theatrical British adult voice', prompt)
        self.assertIn('not an imitation of any performer', prompt)
        self.assertIn('Adult profanity is permitted by default', prompt)
        self.assertIn('never slurs, hateful language', prompt)
        self.assertNotIn('Matt Berry', prompt)
        self.assertNotIn('Laszlo', prompt)

    def test_boundaries_and_user_controls_are_explicit(self):
        prompt = personality.policy()
        for phrase in ('Never swear at an unconsenting guest',
                       'Honor requests for clean language',
                       'soften for newcomers',
                       'serious safety messages'):
            self.assertIn(phrase, prompt)

    def test_turn_policy_contract_and_correction_safety_remain_intact(self):
        result = personality.turn_policy(
            dict(quiet=False, brief=True, detail=False, correction=True))
        self.assertIn('do not joke or save anything', result)
        with self.assertRaises(ValueError):
            personality.turn_policy(dict(quiet=False, brief=True, detail=False,
                                         correction='yes'))

    def test_policy_describes_tone_without_catchphrase_examples(self):
        prompt = personality.policy()
        self.assertNotIn('Tone examples only', prompt)
        self.assertNotIn('stubborn little bastard', prompt)
        self.assertNotIn('commentary track in a drawer', prompt)
        self.assertIn('optional, sparse and relevant', prompt)
        self.assertIn('Write fresh wording', prompt)


if __name__ == '__main__':
    unittest.main()
