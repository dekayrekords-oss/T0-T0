import unittest
from dashboard.curiosity_policy import CuriosityPolicy


class CuriosityPolicyTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1000.0]
        self.policy = CuriosityPolicy(lambda: self.clock[0], topics=["learning"], consent=True)
        self.kw = dict(quiet=False, sleeping=False, busy=False, presence_fresh=True, present=True)

    def test_default_no_consent_and_strict_gates(self):
        self.assertIsNone(CuriosityPolicy(lambda: 1).propose(**self.kw))
        for key in ("quiet", "sleeping", "busy", "presence_fresh", "present"):
            args = dict(self.kw); args[key] = 1 if key != "present" else False
            self.assertIsNone(self.policy.propose(**args))

    def test_gap_and_dismissal_snooze(self):
        self.assertIsNotNone(self.policy.propose(**self.kw))
        self.clock[0] += 1799; self.assertIsNone(self.policy.propose(**self.kw))
        self.clock[0] += 1; self.policy.dismiss(); self.clock[0] += 7199
        self.assertIsNone(self.policy.propose(**self.kw))

    def test_topics_are_bounded_and_never_inferred(self):
        with self.assertRaises(ValueError): CuriosityPolicy(lambda: 1, topics=["x" * 81])
        with self.assertRaises(ValueError): CuriosityPolicy(lambda: 1, topics=list(map(str, range(17))))
        p = CuriosityPolicy(lambda: 1, consent=True)
        result = p.propose(**self.kw)
        self.assertEqual(result["topic_source"], "user opt-in")
        self.assertNotIn("name", result["question"].lower())

    def test_proposal_is_non_executing_and_lease_is_stateful(self):
        result = self.policy.propose(**self.kw); self.assertFalse(result["execute"])
        self.assertEqual(self.policy.accept(result["token"])["accepted"], True)
        self.assertIsNone(self.policy.accept(result["token"]))
        self.clock[0] += 1800
        result = self.policy.propose(**self.kw); self.assertIsNone(self.policy.accept(result["token"], quiet=True))

    def test_cancel_and_expiry(self):
        result = self.policy.propose(**self.kw); self.policy.cancel()
        self.assertIsNone(self.policy.accept(result["token"]))
        self.clock[0] += 1800; result = self.policy.propose(**self.kw)
        self.clock[0] += 16; self.assertIsNone(self.policy.accept(result["token"]))

    def test_unknown_topic_rejected(self): self.assertIsNone(self.policy.propose(**self.kw, topic="private", speaker_known=True))
    def test_unknown_presence_rejected(self): self.assertIsNone(self.policy.propose(**dict(self.kw, present=None)))
    def test_unknown_freshness_rejected(self): self.assertIsNone(self.policy.propose(**dict(self.kw, presence_fresh=None)))
    def test_busy_rejected(self): self.assertIsNone(self.policy.propose(**dict(self.kw, busy=False, quiet=True)))
    def test_sleeping_rejected(self): self.assertIsNone(self.policy.propose(**dict(self.kw, sleeping=True)))
    def test_false_consent_rejected(self):
        with self.assertRaises(TypeError): CuriosityPolicy(lambda: 1, consent=1)
    def test_topic_source_explicit(self):
        self.assertEqual(self.policy.propose(**self.kw, topic="learning", speaker_known=True)["topic_source"], "learning")
    def test_lease_limit(self):
        result = self.policy.propose(**self.kw); self.assertEqual(result["lease_seconds"], 15)
    def test_state_change_invalidates(self):
        result = self.policy.propose(**self.kw); self.assertIsNone(self.policy.accept(result["token"], state_changed=True))
    def test_invalid_token_rejected(self):
        self.policy.propose(**self.kw); self.assertIsNone(self.policy.accept(42))

    def test_nonfinite_and_rollback_invalidate(self):
        for value in (float('nan'), float('inf'), True, 999.0):
            p = CuriosityPolicy(lambda: self.clock[0], consent=True)
            r = p.propose(**self.kw)
            self.clock[0] = value
            self.assertIsNone(p.accept(r['token']))
            self.clock[0] = 1000.0
            self.assertIsNone(p.accept(r['token']))

    def test_unknown_quiet_and_state_never_revive(self):
        for kwargs in ({'quiet': 1}, {'quiet': None}, {'state_changed': 1}):
            p = CuriosityPolicy(lambda: self.clock[0], consent=True)
            r = p.propose(**self.kw)
            self.assertIsNone(p.accept(r['token'], **kwargs))
            self.assertIsNone(p.accept(r['token']))

    def test_quiet_propose_invalidates_previous(self):
        r = self.policy.propose(**self.kw)
        self.policy.propose(**dict(self.kw, quiet=True))
        self.assertIsNone(self.policy.accept(r['token']))

    def test_revoked_consent_rejects_existing_lease(self):
        r = self.policy.propose(**self.kw)
        self.policy.consent = False
        self.assertIsNone(self.policy.accept(r['token']))

    def test_topics_controls_generators_and_oversize_list(self):
        for topics in (["x\x00"], ["x\x7f"], (x for x in ['x']), ['x'] * 17):
            with self.assertRaises(ValueError):
                CuriosityPolicy(lambda: 1, topics=topics)

    def test_unknown_speaker_cannot_leak_topic(self):
        r = self.policy.propose(**self.kw, speaker_known=1, topic='learning')
        self.assertNotIn('learning', r['question'])
        self.assertEqual(r['topic_source'], 'user opt-in')

    def test_exact_expiry_fails(self):
        r = self.policy.propose(**self.kw)
        self.clock[0] += 15
        self.assertIsNone(self.policy.accept(r['token']))

    def test_new_session_topic_opt_in_is_not_speaker_recognition(self):
        p=CuriosityPolicy(lambda:1,consent=True,topics=['astronomy'],topic_opt_in=True)
        self.assertIn('astronomy',p.propose(**self.kw,speaker_known=False)['question'])
        p=CuriosityPolicy(lambda:1,consent=True,topics=['old private note'])
        self.assertNotIn('old private note',p.propose(**self.kw,speaker_known=False)['question'])
        with self.assertRaises(TypeError): CuriosityPolicy(lambda:1,topic_opt_in=1)

    def test_known_speaker_legacy_topic_selection_preserved(self):
        self.assertIn('learning',self.policy.propose(**self.kw,speaker_known=True)['question'])


if __name__ == '__main__':
    unittest.main()
