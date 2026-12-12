import tempfile
import unittest
from pathlib import Path

try:
    from .identity_memory import IdentityMemory
    from .social_runtime import SocialRuntime
except ImportError:
    from identity_memory import IdentityMemory
    from social_runtime import SocialRuntime


class SocialRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = IdentityMemory(Path(self.tmp.name) / "identities.json")
        self.runtime = SocialRuntime(self.mem)

    def tearDown(self):
        self.tmp.cleanup()

    def observe(self, track="p1", distance=1.5, now=2.0, seq=1):
        return self.runtime.observe(track_id=track, kind="person", distance_m=distance,
                                    observed_at=now, sequence=seq, now=now)

    def test_approach_proposal_disabled_and_name_prompt_is_bounded(self):
        self.assertEqual(self.observe(distance=3.0)["action"], "none")
        result = self.observe(distance=1.5, now=3.0, seq=2)
        self.assertEqual(result["action"], "ask_name")
        self.assertFalse(result["motion_enabled"])

    def test_directed_consent_then_fresh_confirmation_remembers(self):
        self.observe(distance=1.5)
        draft = self.runtime.name_reply(track_id="p1", name="Alex", now=3.0,
                                        addressed_track_id="p1")
        self.assertEqual(draft["action"], "ask_remember")
        self.runtime.consent_reply(track_id="p1", affirmative=True, now=3.0,
                                   addressed_track_id="p1")
        saved = self.runtime.confirm_remember(track_id="p1", now=3.0)
        self.assertEqual(saved["action"], "remembered")
        self.assertEqual(self.mem.snapshot()["profiles"][0]["name"], "Alex")

    def test_ambient_or_wrong_track_cannot_save(self):
        self.observe(distance=1.5)
        with self.assertRaises(ValueError):
            self.runtime.name_reply(track_id="p1", name="Ambient", now=3.0,
                                    addressed_track_id="p2")
        with self.assertRaises(ValueError):
            self.runtime.confirm_remember(track_id="p1", now=3.0)
        self.assertEqual(self.mem.snapshot()["profiles"], [])

    def test_decline_is_not_durable_and_duplicate_reply_is_rejected(self):
        self.observe(distance=1.5)
        declined = self.runtime.name_reply(track_id="p1", name="Nope", now=3.0,
                                            addressed_track_id="p1")
        self.assertEqual(declined["action"], "ask_remember")
        result = self.runtime.consent_reply(track_id="p1", affirmative=False, now=3.0,
                                             addressed_track_id="p1")
        self.assertEqual(result["action"], "remember_declined")
        self.assertEqual(self.mem.snapshot()["profiles"], [])
        with self.assertRaises(ValueError):
            self.runtime.name_reply(track_id="p1", name="Again", now=3.1,
                                    addressed_track_id="p1")

    def test_stop_and_loss_are_forwarded(self):
        self.observe(distance=3.0)
        self.assertTrue(self.runtime.stop()["motion_enabled"] is False)
        result = self.runtime.observe(track_id="p2", kind="person", distance_m=1.5,
                                      observed_at=4.0, sequence=1, now=4.0)
        self.assertIn(result["action"], ("none", "cancel_approach"))
        self.assertFalse(result["motion_enabled"])

    def test_stale_or_lost_consent_cannot_persist(self):
        self.observe(distance=1.5)
        self.runtime.name_reply(track_id="p1", name="Late", now=3.0,
                                addressed_track_id="p1")
        self.runtime.lost("p1")
        with self.assertRaises(ValueError):
            self.runtime.consent_reply(track_id="p1", affirmative=True, now=3.0,
                                       addressed_track_id="p1")
        self.assertEqual(self.mem.snapshot()["profiles"], [])

    def test_revision_conflict_does_not_claim_remembered(self):
        self.observe(distance=1.5)
        self.runtime.name_reply(track_id="p1", name="Alex", now=3.0,
                                addressed_track_id="p1")
        self.runtime.consent_reply(track_id="p1", affirmative=True, now=3.0,
                                   addressed_track_id="p1")
        revision = self.mem.snapshot()["revision"]
        self.mem.enroll(name="Other", kind="person", role="visitor",
                        approval="person_explicit", revision=revision)
        with self.assertRaises(Exception):
            self.runtime.confirm_remember(track_id="p1", now=3.0)
        self.assertEqual([p["name"] for p in self.mem.snapshot()["profiles"]], ["Other"])


if __name__ == "__main__":
    unittest.main()
