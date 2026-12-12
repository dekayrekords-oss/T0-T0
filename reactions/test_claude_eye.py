import math
import unittest

from display.eye import STATE_IDS, render_eye
from reactions.catalog import all_reactions
from reactions.claude_eye import FAMILY_STATES, render_reaction, state_for_reaction


class ClaudeEyeTests(unittest.TestCase):
    def test_all_300_use_exact_existing_artwork(self):
        self.assertEqual(len(FAMILY_STATES), 30)
        for reaction in all_reactions():
            state = state_for_reaction(reaction["id"])
            self.assertIn(state, STATE_IDS)
            at = reaction["duration_ms"] / 2
            self.assertEqual(render_reaction(reaction["id"], at).tobytes(),
                             render_eye(state, at / 1000).tobytes())
            self.assertFalse(reaction["body_gesture"]["execute"])

    def test_time_clamps_without_changing_original_state_art(self):
        self.assertEqual(render_reaction("greeting-01", -1).tobytes(), render_eye("hello", 0).tobytes())
        self.assertEqual(render_reaction("greeting-01", 999999).tobytes(), render_eye("hello", 1.4).tobytes())

    def test_invalid_time_and_noncanonical_id_rejected(self):
        for value in (True, None, "1", math.inf, -math.inf, math.nan):
            with self.assertRaises(ValueError): render_reaction("greeting-01", value)
        for value in ("../idle", "idle", "greeting-00", None):
            with self.assertRaises(ValueError): render_reaction(value, 0)


if __name__ == "__main__":
    unittest.main()
