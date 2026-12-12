import unittest
from wake_conversation import ConversationCore


class WakeConversationTests(unittest.TestCase):
    def setUp(self):
        self.c = ConversationCore(now=0, places=("kitchen", "living room"))

    def event(self, phrase):
        return self.c.handle("Toto " + phrase, now=1)[0]

    def test_strict_wake_aliases(self):
        for word in ("total", "todo", "hey there", "cocoa", "cat", "potato", "Totoro", "Toto's hat", "Toto2"):
            with self.subTest(word=word):
                self.assertEqual(ConversationCore().handle(word, now=1), [])

    def test_supported_wakes(self):
        for word in ("Toto", "Hey Toto!", "HEY TO TO", "Toto?", "  hey   toto  "):
            with self.subTest(word=word):
                self.assertEqual(ConversationCore().handle(word, now=1)[0]["type"], "ack")

    def test_commands_need_wake(self):
        for text in ("come here", "go to kitchen", "find me", "stop"):
            self.assertEqual(self.c.handle(text, now=1), [])

    def test_active_followup(self):
        self.c.handle("Toto", now=1)
        self.assertEqual(self.c.handle("what time is it", now=2)[0]["type"], "chat_proposal")

    def test_active_repeated_wake(self):
        self.c.handle("Toto", now=1)
        self.assertEqual(self.c.handle("Hey Toto come here", now=2)[0]["intent"], "come_here")

    def test_come_proposal_not_location(self):
        for phrase in ("come here", "come over", "come to me", "could you please come here?", "come here please"):
            e = self.event(phrase)
            self.assertEqual(e["intent"], "come_here")
            self.assertEqual(e["target"], "speaker_unknown")
            self.assertFalse(e["execute"])
            self.assertTrue(e["target_not_located"])
            self.assertTrue(e["requires_controller_acceptance"])

    def test_find_me(self):
        for phrase in ("find me", "go find me", "please find me"):
            self.assertEqual(self.event(phrase)["intent"], "find_me")

    def test_named_and_generic_cats(self):
        for phrase, target in (("find Bonez", "bonez"), ("go find Mochi", "mochi"),
                               ("find a cat", "any_cat"), ("find the cat", "any_cat"), ("find cats", "any_cat")):
            self.assertEqual(self.event(phrase)["target"], target)

    def test_unknown_cat(self):
        self.assertEqual(self.event("find Bob")["reason"], "unknown_pet")

    def test_known_place_label_not_pose(self):
        e = self.event("go to living room")
        self.assertEqual(e["place"], "living room")
        self.assertTrue(e["target_not_located"])

    def test_unknown_place(self):
        self.assertEqual(self.event("go to garage")["reason"], "unknown_place")

    def test_discussed_and_quoted_remain_chat(self):
        for phrase in ('what does "come here" mean?', "why should I come here", "how do I stop a leak?",
                       'say "find Bonez"', '"come here"', "tell me how to go to kitchen"):
            self.assertEqual(self.event(phrase)["type"], "chat_proposal", phrase)

    def test_compound_not_single_action(self):
        self.assertEqual(self.event("come here then find Bonez")["type"], "chat_proposal")
        self.assertEqual(self.event("go to kitchen and chase Mochi")["reason"], "unknown_place")

    def test_negation(self):
        for phrase in ("don't move", "don’t come here", "do not go to kitchen", "never find Bonez", "please don't move"):
            self.assertEqual(self.event(phrase)["reason"], "negation")

    def test_initial_stop_not_motor_confirmation(self):
        e = self.event("stop")
        self.assertEqual(e["type"], "cancelled")
        self.assertFalse(e["physical_stop_confirmed"])
        self.assertIsNone(self.c.awake_until)

    def test_polite_active_cancellation(self):
        for phrase in ("stop", "please stop", "stop please", "cancel that", "stop talking"):
            c = ConversationCore()
            ack = c.handle("Toto", now=1)[0]
            self.assertEqual(c.handle(phrase, now=2)[0]["type"], "cancelled")
            self.assertFalse(c.accepts_completion(ack["generation"], ack["request_id"], now=3))

    def test_all_events_have_tokens(self):
        for e in self.c.handle("Toto", now=1):
            self.assertEqual((e["generation"], e["request_id"]), (1, 1))
            self.assertFalse(e["execute"])

    def test_followup_supersedes_completion(self):
        a = self.c.handle("Toto hi", now=1)[0]
        b = self.c.handle("new question", now=2)[0]
        self.assertFalse(self.c.accepts_completion(a["generation"], a["request_id"], now=3))
        self.assertTrue(self.c.accepts_completion(b["generation"], b["request_id"], now=3))

    def test_completion_requires_clock_strict_tokens(self):
        e = self.event("hi")
        with self.assertRaises(TypeError):
            self.c.accepts_completion(e["generation"], e["request_id"])
        self.assertFalse(self.c.accepts_completion(True, True, now=2))

    def test_completion_expiry_boundary(self):
        e = self.event("hi")
        self.assertTrue(self.c.accepts_completion(e["generation"], e["request_id"], now=10.99))
        self.assertFalse(self.c.accepts_completion(e["generation"], e["request_id"], now=11))
        self.assertEqual(self.c.handle("hello", now=12), [])

    def test_quiet_invalidates_and_suppresses_audio(self):
        e = self.event("hi")
        self.c.set_quiet(True)
        self.assertFalse(self.c.accepts_completion(e["generation"], e["request_id"], now=2))
        new = self.c.handle("more", now=3)[0]
        self.assertFalse(self.c.accepts_completion(new["generation"], new["request_id"], now=4))
        self.assertTrue(self.c.accepts_completion(new["generation"], new["request_id"], now=4, for_audio=False))

    def test_unquiet_does_not_revive(self):
        e = self.event("hi")
        self.c.set_quiet(True)
        self.c.set_quiet(False)
        self.assertFalse(self.c.accepts_completion(e["generation"], e["request_id"], now=2))

    def test_input_rejection_controls(self):
        for text in ("x" * 1501, "bad\x00", "bad\x7f"):
            with self.assertRaises(ValueError):
                self.c.handle(text, now=1)
        with self.assertRaises(TypeError):
            self.c.handle(None, now=1)
        self.assertEqual(self.c.handle("\t\r\n", now=1), [])

    def test_clock_validation(self):
        for bad in (True, float('nan'), float('inf'), '3'):
            with self.assertRaises(ValueError):
                self.c.handle("hi", now=bad)
        self.c.handle("Toto", now=2)
        with self.assertRaises(ValueError):
            self.c.handle("hello", now=1)

    def test_config_validation(self):
        for places in ('kitchen', [None], [""], ['x'] * 65, ['x' * 81]):
            with self.assertRaises((ValueError, TypeError)):
                ConversationCore(places=places)
        with self.assertRaises(TypeError):
            ConversationCore(quiet=1)
        with self.assertRaises(TypeError):
            self.c.set_quiet('false')

    def test_metadata_history_bounded(self):
        for i in range(20):
            self.c.handle("Toto secret question " + str(i), now=i)
        self.assertEqual(len(self.c.history), 6)
        self.assertNotIn('secret', str(self.c.history))


if __name__ == '__main__':
    unittest.main()
