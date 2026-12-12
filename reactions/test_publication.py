import unittest

from reactions.publication import ReactionPublication
from reactions.events import reaction_for_event
from reactions.catalog import get_reaction
from reactions.catalog import all_reactions


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.t = 10.0
        self.p = ReactionPublication(lambda: self.t, "a" * 32)

    def test_exact_projection_and_expiry(self):
        self.assertTrue(self.p.publish("greeting", 1))
        snap = self.p.snapshot()
        self.assertEqual(set(snap), {"schema", "catalog_revision", "event_token", "reaction_id", "age_ms", "remaining_ms", "expression_only", "motion_enabled"})
        self.assertEqual(snap["reaction_id"], reaction_for_event("greeting", "1")["id"])
        self.assertEqual(snap["age_ms"] + snap["remaining_ms"], get_reaction(snap["reaction_id"])["duration_ms"])
        self.t += 2
        self.assertIsNone(self.p.snapshot())

    def test_order_cancel_and_bad_arguments(self):
        for event in (None, "", "unknown"):
            with self.assertRaises(ValueError): self.p.publish(event, 1)
        for value in (0, -1, True, 1.0):
            with self.assertRaises(ValueError): self.p.publish("greeting", value)
        self.assertTrue(self.p.publish("greeting", 2))
        self.assertFalse(self.p.publish("engage", 2))
        self.assertFalse(self.p.publish("engage", 1))
        self.assertTrue(self.p.cancel(2))
        self.assertFalse(self.p.publish("engage", 2))
        self.assertTrue(self.p.cancel(5))
        self.assertFalse(self.p.publish("engage", 4))
        self.assertTrue(self.p.publish("engage", 6))

    def test_cancel_equal_and_older_barriers(self):
        self.assertTrue(self.p.publish("greeting", 3))
        self.assertTrue(self.p.cancel(3))
        self.assertFalse(self.p.cancel(2))
        self.assertFalse(self.p.publish("engage", 3))

    def test_invalid_clocks_and_inactive_rollback(self):
        self.assertIsNone(self.p.snapshot())
        for value in (float("nan"), float("inf"), -1.0, True, 'x', 2 ** 10000):
            with self.subTest(value_type=type(value).__name__):
                probe = ReactionPublication(lambda: value, 'a' * 32)
                self.assertIsNone(probe.snapshot())
                self.assertFalse(probe.publish('greeting', 1))
        broken = ReactionPublication(lambda: (_ for _ in ()).throw(OSError()), "b" * 32)
        self.assertIsNone(broken.snapshot())

    def test_inactive_clock_rollback_latches(self):
        self.assertIsNone(self.p.snapshot())
        self.t -= 1
        self.assertIsNone(self.p.snapshot())
        self.t += 20
        self.assertFalse(self.p.publish('greeting', 1))

    def test_snapshot_is_independent(self):
        self.p.publish("greeting", 1)
        first = self.p.snapshot()
        first["reaction_id"] = "tampered"
        self.assertNotEqual(self.p.snapshot()["reaction_id"], "tampered")

    def test_clock_fault_is_latched(self):
        self.p.publish("greeting", 1)
        self.t = 9
        self.assertIsNone(self.p.snapshot())
        self.t = 20
        self.assertIsNone(self.p.snapshot())

    def test_publish_reaction_accepts_every_exact_canonical_id(self):
        for event_id, row in enumerate(all_reactions(), 1):
            with self.subTest(reaction_id=row["id"]):
                self.assertTrue(self.p.publish_reaction(row["id"], event_id))
                snap = self.p.snapshot()
                self.assertEqual(snap["reaction_id"], row["id"])
        self.assertEqual(set(self.p.snapshot()), {
            "schema", "catalog_revision", "event_token", "reaction_id",
            "age_ms", "remaining_ms", "expression_only", "motion_enabled"})

    def test_publish_reaction_shares_order_cancel_and_replay_barrier(self):
        self.assertTrue(self.p.publish_reaction("greeting-01", 2))
        self.assertFalse(self.p.publish("engage", 2))
        self.assertTrue(self.p.publish("engage", 3))
        self.assertEqual(self.p.snapshot()["reaction_id"], reaction_for_event("engage", "3")["id"])
        self.assertTrue(self.p.cancel(3))
        self.assertFalse(self.p.publish_reaction("greeting-02", 3))
        self.assertTrue(self.p.publish_reaction("greeting-02", 4))

    def test_publish_reaction_rejects_unknown_or_noncanonical_payload(self):
        for bad in (None, "", "greeting", "greeting-999", "../greeting-01"):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    self.p.publish_reaction(bad, 1)
        for bad in (True, 0, -1, 1.0):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    self.p.publish_reaction("greeting-01", bad)

    def test_publish_reaction_never_forwards_presentation_fields(self):
        self.assertTrue(self.p.publish_reaction("curiosity-01", 1))
        snap = self.p.snapshot()
        self.assertNotIn("text", snap)
        self.assertNotIn("audio", snap)
        self.assertNotIn("pcm", snap)
        self.assertNotIn("display", snap)
        self.assertNotIn("body", snap)
        self.assertNotIn("pose", snap)
        self.assertNotIn("actuator_commands", snap)


if __name__ == "__main__": unittest.main()
