import threading
import unittest

from curiosity_runtime import CuriosityConflict, CuriosityRuntime


class RT(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]; self.busy = [False]
        self.r = CuriosityRuntime(clock=lambda: self.t[0], busy=lambda: self.busy[0], token_factory=lambda: "session")
        self.s = self.r.start(quiet=False, sleeping=False, topics=["painting"])

    def tx(self, action="poll", **kw):
        return self.r.transact(action, session=self.s["session"], seq=kw.pop("seq", self.r._seq + 1), quiet=kw.pop("quiet", False), sleeping=kw.pop("sleeping", False), **kw)

    def test_start_status(self): self.assertEqual(self.s["seq"], 0); self.assertFalse(self.s["execute"]); self.assertFalse(self.s["motion_enabled"])
    def test_proposal_shape(self):
        p = self.tx()["proposal"]; self.assertEqual(set(p), {"question", "token", "lease_seconds"}); self.assertIn("painting", p["question"])
    def test_poll_reuses_lease(self):
        a = self.tx(); self.t[0] += 1; b = self.tx(); self.assertEqual(a["proposal"]["token"], b["proposal"]["token"])
    def test_pulse_only_refreshes(self): self.assertIsNone(self.tx("pulse")["proposal"])
    def test_presence_expiry(self): self.t[0] += 60; self.assertFalse(self.tx()["presence_fresh"])
    def test_poll_does_not_refresh_presence(self): self.t[0] += 59; self.tx(); self.t[0] += 2; self.assertFalse(self.tx()["presence_fresh"])
    def test_pulse_refreshes_presence(self): self.t[0] += 59; self.tx("pulse"); self.t[0] += 59; self.assertTrue(self.tx()["presence_fresh"])
    def test_quiet_gate(self): self.assertIsNone(self.tx(quiet=True)["proposal"])
    def test_sleep_gate(self): self.assertIsNone(self.tx(sleeping=True)["proposal"])
    def test_busy_gate(self): self.busy[0] = True; self.assertIsNone(self.tx()["proposal"])
    def test_gate_transition_cancels(self):
        p = self.tx()["proposal"]; self.assertIsNone(self.tx(quiet=True)["proposal"])
    def test_accept_once(self):
        p = self.tx()["proposal"]; self.assertEqual(self.tx("accept", token=p["token"])["accepted_question"], p["question"]); self.assertIsNone(self.tx("accept", token=p["token"])["proposal"])
    def test_accept_expiry(self):
        p = self.tx()["proposal"]; self.t[0] += 15; self.assertIsNone(self.tx("accept", token=p["token"])["proposal"])
    def test_dismiss_snooze(self):
        p = self.tx()["proposal"]; self.tx("dismiss", token=p["token"]); self.t[0] += 1800; self.tx("pulse"); self.assertIsNone(self.tx()["proposal"])
    def test_wrong_dismiss_does_not_snooze(self):
        self.tx("dismiss", token="bad"); self.t[0] += 1800; self.tx("pulse"); self.assertIsNotNone(self.tx()["proposal"])
    def test_replay_rejected(self):
        self.tx();
        with self.assertRaises(CuriosityConflict): self.tx(seq=1)
    def test_reorder_rejected(self):
        with self.assertRaises(CuriosityConflict): self.tx(seq=2)
    def test_unknown_session_rejected(self):
        with self.assertRaises(CuriosityConflict): self.r.transact("poll", session="x", seq=1, quiet=False, sleeping=False)
    def test_stop_revokes(self): self.tx("stop"); self.assertIsNone(self.r._session)
    def test_cross_session_cadence(self):
        self.tx(); self.tx("stop"); self.s = self.r.start(quiet=False, sleeping=False, topics=[]); self.assertIsNone(self.tx()["proposal"])
    def test_session_expiry(self):
        self.t[0] += 7200
        with self.assertRaises(CuriosityConflict): self.tx()
    def test_invalid_factory(self):
        r = CuriosityRuntime(clock=lambda: 1, token_factory=lambda: "")
        with self.assertRaises(CuriosityConflict): r.start(quiet=False, sleeping=False, topics=[])
    def test_clock_fault_permanent(self):
        bad = [1000.0]; r = CuriosityRuntime(clock=lambda: bad[0]); r.start(quiet=False, sleeping=False, topics=[]); bad[0] = 999
        with self.assertRaises(CuriosityConflict): r.transact("poll", session=r._session, seq=1, quiet=False, sleeping=False)
        bad[0] = 1001
        with self.assertRaises(CuriosityConflict): r.start(quiet=False, sleeping=False, topics=[])
    def test_status_copy(self):
        p = self.tx()["proposal"]; p["question"] = "changed"; self.assertNotEqual(self.tx()["proposal"]["question"], "changed")
    def test_double_accept(self):
        p = self.tx()["proposal"]; out = []; barrier=threading.Barrier(3)
        sequence=self.r._seq+1
        def f():
            barrier.wait(timeout=2)
            try: out.append(self.tx("accept", seq=sequence, token=p["token"]))
            except CuriosityConflict: out.append('conflict')
        a, b = threading.Thread(target=f), threading.Thread(target=f)
        a.start(); b.start(); barrier.wait(timeout=2); a.join(2); b.join(2)
        self.assertFalse(a.is_alive() or b.is_alive())
        self.assertEqual(len([x for x in out if isinstance(x,dict) and "accepted_question" in x]),1)
        self.assertEqual(out.count('conflict'),1)

    def test_invalid_schema_cannot_consume_sequence_or_cancel_offer(self):
        proposal=self.tx()['proposal']; sequence=self.r._seq+1
        for bad in ({'seq':True},{'quiet':0},{'sleeping':None},{'token':None}):
            with self.assertRaises((ValueError,TypeError,CuriosityConflict)):
                self.tx('accept',**dict({'seq':sequence,'token':proposal['token']},**bad))
            self.assertEqual(self.r._seq,sequence-1)
        self.assertEqual(self.tx('accept',seq=sequence,token=proposal['token'])['accepted_question'],proposal['question'])

    def test_all_gate_transitions_cancel_prior_offer(self):
        for gate in ('quiet','sleeping','busy'):
            self.setUp(); p=self.tx()['proposal']
            if gate=='busy': self.busy[0]=True; self.tx(); self.busy[0]=False
            else: self.tx(**{gate:True})
            self.assertNotIn('accepted_question',self.tx('accept',token=p['token']))
            self.assertIsNone(self.tx()['proposal'])  # Turning back on cannot revive.

    def test_cancel_does_not_reset_cadence(self):
        p=self.tx()['proposal']; self.tx('cancel')
        self.assertNotIn('accepted_question',self.tx('accept',token=p['token']))
        self.t[0]+=1799; self.tx('pulse'); self.assertIsNone(self.tx()['proposal'])
        self.t[0]+=1; self.assertIsNotNone(self.tx()['proposal'])

    def test_revocation_drops_topics_and_cross_session_snooze_persists(self):
        p=self.tx()['proposal']; self.tx('dismiss',token=p['token']); self.r.revoke()
        self.assertEqual(self.r._policy.topics,()); self.assertFalse(self.r._policy.consent)
        self.t[0]+=7199; self.s=self.r.start(quiet=False,sleeping=False,topics=[])
        self.assertIsNone(self.tx()['proposal'])
        self.t[0]+=1; self.assertIsNotNone(self.tx()['proposal'])
        self.tx('stop'); self.assertEqual(self.r._policy.topics,())

    def test_unknown_presence_and_stale_accept_do_not_offer(self):
        self.r._presence=None; self.assertIsNone(self.tx()['proposal'])
        self.tx('pulse'); p=self.tx()['proposal']; self.t[0]+=60
        self.assertNotIn('accepted_question',self.tx('accept',token=p['token']))
        self.assertIsNone(self.tx()['proposal'])

    def test_clock_faults_permanently_revoke_and_cannot_resume(self):
        for value in (True,None,float('nan'),float('inf'),999.0,10**10000):
            self.setUp(); self.tx(); self.t[0]=value
            with self.assertRaises(CuriosityConflict): self.tx()
            self.assertIsNone(self.r._session); self.assertEqual(self.r._policy.topics,())
            self.t[0]=2000
            with self.assertRaises(CuriosityConflict): self.r.start(quiet=False,sleeping=False,topics=[])

    def test_clock_exception_and_busy_faults_fail_closed(self):
        def fail(): raise OSError('not exposed')
        self.r._clock=fail
        with self.assertRaises(CuriosityConflict): self.tx()
        for value in (None,1,fail):
            self.setUp()
            self.r._busy=value if callable(value) else lambda:value
            with self.assertRaises(CuriosityConflict): self.tx()
            self.assertIsNone(self.r._session)
            self.r._busy=lambda:False
            with self.assertRaises(CuriosityConflict): self.r.start(quiet=False,sleeping=False,topics=[])

    def test_bad_factory_leaves_no_partially_live_session(self):
        for value in ('',None,'bad\x00token'):
            r=CuriosityRuntime(clock=lambda:1,token_factory=lambda:value)
            with self.assertRaises(CuriosityConflict): r.start(quiet=False,sleeping=False,topics=[])
            self.assertIsNone(r._session)
            r._token_factory=lambda:'good'; self.assertEqual(r.start(quiet=False,sleeping=False,topics=[])['session'],'good')
        def fail(): raise OSError('token unavailable')
        r=CuriosityRuntime(clock=lambda:1,token_factory=fail)
        with self.assertRaises(CuriosityConflict): r.start(quiet=False,sleeping=False,topics=[])
        self.assertIsNone(r._session)

    def test_clock_reads_are_serialized_before_and_after_provider(self):
        entered,release=threading.Event(),threading.Event(); reads=[]; block=[True]; result=[]
        def clock():
            reads.append(threading.current_thread().name)
            if block[0]:
                block[0]=False; entered.set()
                if not release.wait(2): raise RuntimeError('test barrier timed out')
            return self.t[0]
        self.r._clock=clock
        def poll():
            try: result.append(self.tx())
            except Exception as error: result.append(error)
        first=threading.Thread(target=poll,name='first'); second=threading.Thread(target=poll,name='second')
        first.start(); self.assertTrue(entered.wait(2)); second.start()
        self.assertEqual(reads,['first']); self.t[0]+=1; release.set()
        first.join(2); second.join(2)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(len(result),2)
        self.assertEqual(sum(isinstance(v,dict) for v in result),1)
        self.assertEqual(sum(isinstance(v,CuriosityConflict) for v in result),1)
        self.assertFalse(self.r._disabled); self.assertIsInstance(self.tx(),dict)

    def test_slow_provider_cannot_extend_presence_budget(self):
        def slow(): self.t[0]+=61; return False
        self.r._busy=slow
        result=self.tx(); self.assertFalse(result['presence_fresh']); self.assertIsNone(result['proposal'])


if __name__ == "__main__": unittest.main()
