import unittest

from reactions.events import EVENT_FAMILIES, reaction_for_event, reaction_for_family


class EventAdapterTests(unittest.TestCase):
    def test_every_event_selects_correct_family_and_no_motion(self):
        for event, family in EVENT_FAMILIES.items():
            r = reaction_for_event(event, "event-1")
            self.assertEqual(r["family"], family)
            self.assertFalse(r["body_gesture"]["motion_enabled"])
            self.assertFalse(r["body_gesture"]["execute"])

    def test_deterministic_and_all_ten_variants_reachable(self):
        for family in ("greeting", "cheeky", "quiet_company"):
            r = reaction_for_family(family, "event-1")
            self.assertEqual(r, reaction_for_family(family, "event-1"))
            ids = {reaction_for_family(family, str(n))["id"] for n in range(100)}
            self.assertEqual(len(ids), 10)

    def test_untrusted_text_cannot_select_body_commands(self):
        for event in (None, [], "drive", "move 1m", "clear_fault", "laser_on"):
            with self.assertRaises(ValueError):
                reaction_for_event(event, "event-1")
        for value in ("", "x" * 129, None, True):
            with self.assertRaises(ValueError):
                reaction_for_family("greeting", value)


if __name__ == "__main__":
    unittest.main()
