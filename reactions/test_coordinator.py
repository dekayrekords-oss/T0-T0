import math
import unittest

from reactions.coordinator import ReactionCoordinator


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.player = ReactionCoordinator(lambda: self.now)

    def start(self, name="greeting-01", event="a", age=0):
        return self.player.start(name, event_id=event, observed_at_s=self.now - age)

    def test_quiet_default_sound_consumed_without_playback(self):
        self.assertTrue(self.start()["accepted"])
        snap = self.player.snapshot()
        self.assertTrue(snap["quiet"])
        self.assertIsNone(snap["sound"])
        self.player.controls(quiet=False, visible=True, fault=False)
        self.assertFalse(self.player.snapshot()["active"])
        self.assertEqual(self.start()["reason"], "duplicate")

    def test_once_sound_timing_no_double_delay_and_no_body_commands(self):
        self.player.controls(quiet=False, visible=True, fault=False)
        self.start("greeting-10")
        self.assertIsNone(self.player.snapshot()["sound"])
        self.now += .2
        snap = self.player.snapshot()
        self.assertEqual(snap["sound"]["start_ms"], 0)
        self.assertFalse(snap["motion_enabled"])
        self.assertTrue(snap["body_blocked"])
        self.assertEqual(snap["actuator_commands"], [])
        self.assertIsNone(self.player.snapshot()["sound"])

    def test_completion_and_preemption_have_no_queue(self):
        first = self.start()
        second = self.start("curiosity-02", "b")
        self.assertGreater(second["epoch"], first["epoch"])
        self.assertEqual(self.player.snapshot()["reaction_id"], "curiosity-02")
        self.now += 3
        self.assertFalse(self.player.snapshot()["active"])
        self.assertFalse(self.player.snapshot()["active"])
        self.assertEqual(self.start(event="b")["reason"], "duplicate")

    def test_stale_and_future_events_do_not_preempt(self):
        self.start()
        for age in (1.001, -0.001, math.nan, math.inf):
            self.assertEqual(self.start(event="b", age=age)["reason"], "stale_or_future")
        self.assertEqual(self.player.snapshot()["reaction_id"], "greeting-01")

    def test_hidden_cancels_and_visible_never_replays(self):
        self.start()
        self.player.controls(quiet=False, visible=False, fault=False)
        self.assertFalse(self.start(event="b")["accepted"])
        self.assertFalse(self.player.snapshot()["active"])
        self.player.controls(quiet=False, visible=True, fault=False)
        self.assertFalse(self.player.snapshot()["active"])

    def test_fault_is_latched_and_not_clearable(self):
        self.start()
        self.player.controls(quiet=False, visible=True, fault=True)
        self.player.controls(quiet=False, visible=True, fault=False)
        self.assertFalse(self.start(event="b")["accepted"])
        self.assertFalse(self.player.snapshot()["active"])

    def test_clock_rollback_and_invalid_clock_latch(self):
        for bad in (99., math.nan, math.inf, True, None):
            self.now = 100.
            self.player = ReactionCoordinator(lambda: self.now)
            self.start()
            self.now = bad
            self.assertTrue(self.player.snapshot()["clock_fault"])
            self.now = 200.
            self.assertFalse(self.start(event="b")["accepted"])
            self.assertFalse(self.player.snapshot()["active"])

    def test_clock_exception_is_closed(self):
        def broken():
            raise OSError("clock unavailable")
        self.player = ReactionCoordinator(broken)
        self.assertTrue(self.player.snapshot()["clock_fault"])

    def test_replay_table_full_is_closed_not_evicted(self):
        for n in range(4096):
            self.assertTrue(self.start(event=str(n))["accepted"])
        self.assertEqual(self.start(event="more")["reason"], "event_capacity")
        self.assertEqual(self.start(event="0")["reason"], "duplicate")

    def test_bad_control_and_event_arguments(self):
        for bad in (None, True, "", "a" * 129):
            with self.assertRaises(ValueError):
                self.start(event=bad)
        with self.assertRaises(ValueError):
            self.player.controls(quiet="false", visible=True, fault=False)
        with self.assertRaises(ValueError):
            ReactionCoordinator(None)


if __name__ == "__main__":
    unittest.main()
