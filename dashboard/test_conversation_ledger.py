import copy, math, threading, unittest
from dashboard.conversation_ledger import ConversationLedger, Lease, SessionConflict, SessionUnavailable
class Clock:
 def __init__(self): self.value=0
 def __call__(self): return self.value
class Tests(unittest.TestCase):
 def setUp(self): self.c=Clock(); self.l=ConversationLedger(clock=self.c,random_bytes=lambda n:b'x'*n)
 def test_create_history_copy(self):
  sid=self.l.create(); q=self.l.begin(sid); self.assertEqual(len(sid),43); self.l.commit(q,'u','a'); q=self.l.begin(sid); h=q.history; h[0]['content']='x'; self.assertEqual(q.history[0]['content'],'u'); self.l.abort(q)
 def test_forgery_cross_ledger_replay(self):
  sid=self.l.create(); q=self.l.begin(sid); fake=Lease(sid,(),False)
  with self.assertRaises(SessionConflict): self.l.commit(fake,'u','a')
  with self.assertRaises(SessionConflict): ConversationLedger().commit(q,'u','a')
  self.l.commit(q,'u','a')
  with self.assertRaises(SessionConflict): self.l.commit(q,'u','a')
 def test_capacity_busy_token(self):
  l=ConversationLedger(clock=self.c,max_sessions=1,random_bytes=lambda n:b'');
  with self.assertRaises(SessionUnavailable): l.create()
  l=ConversationLedger(clock=self.c,max_sessions=1,random_bytes=lambda n:b'x'*n); sid=l.create()
  with self.assertRaises(SessionConflict): l.create()
  q=l.begin(sid)
  with self.assertRaises(SessionConflict): l.begin(sid)
  l.abort(q); self.assertTrue(l.revoke(sid))
 def test_expiry_revoke_abort(self):
  sid=self.l.create(); q=self.l.begin(sid); self.c.value=901
  with self.assertRaises(SessionConflict): self.l.commit(q,'u','a')
  self.assertFalse(self.l.abort(q)); sid=self.l.create(); q=self.l.begin(sid); self.assertTrue(self.l.revoke(sid)); self.assertFalse(self.l.abort(q))
 def test_clock_fault_latched(self):
  self.l.create(); self.c.value=-1
  with self.assertRaises(SessionUnavailable): self.l.create()
  self.c.value=2
  with self.assertRaises(SessionUnavailable): self.l.create()
 def test_bounds_pairs_and_text(self):
  l=ConversationLedger(clock=self.c,max_turns=4,max_chars=8,max_user=3,max_assistant=3); sid=l.create()
  for u,a in [('aa','bb'),('cc','dd'),('ee','ff')]: q=l.begin(sid); l.commit(q,u,a)
  q=l.begin(sid); self.assertEqual([x['content'] for x in q.history],['cc','dd','ee','ff']); l.abort(q)
  with self.assertRaises(ValueError): l.commit(l.begin(sid),'x'*4,'a')
 def test_config_concurrency_secret(self):
  for kw in ({'max_turns':3},{'ttl':0},{'max_user':1501}):
   with self.assertRaises(ValueError): ConversationLedger(**kw)
  sid=self.l.create(); out=[]
  def f():
   try: out.append(self.l.begin(sid))
   except SessionConflict: out.append(None)
  ts=[threading.Thread(target=f) for _ in range(8)]
  for t in ts:t.start()
  for t in ts:t.join()
  winners=[x for x in out if x is not None]; self.assertEqual(len(winners),1); self.assertNotIn(sid,repr(winners[0])); self.l.abort(winners[0])
 def test_ids_and_config_bounds(self):
  for value in (None, '', 'x'*42, 'x'*44, '!'*43, 3, True):
   if value is not None:
    with self.assertRaises(ValueError): self.l.begin(value)
  for kw in ({'max_sessions':0},{'max_sessions':129},{'max_turns':1},{'max_turns':21},{'max_chars':1},{'max_chars':32769},{'max_user':0},{'max_user':1501},{'max_assistant':0},{'max_assistant':6001},{'ttl':0},{'ttl':3601},{'ttl':math.nan},{'ttl':math.inf},{'ttl':True}):
   with self.assertRaises(ValueError): ConversationLedger(**kw)
 def test_random_failure_repeated_entropy_and_no_leak(self):
  calls=[False, True]
  def random(n):
   if calls and calls.pop(): raise OSError()
   return b'z'*n
  l=ConversationLedger(random_bytes=random,max_sessions=1)
  with self.assertRaises(SessionUnavailable): l.create()
  self.assertEqual(l.create() and len(l._sessions),1)
  l.revoke(next(iter(l._sessions))); self.assertEqual(len(l.create()),43)
 def test_abort_replay_implicit_and_explicit_capacity(self):
  l=ConversationLedger(max_sessions=1); q=l.begin(); sid=q.session_id; self.assertTrue(l.abort(q)); self.assertFalse(l.abort(q)); self.assertEqual(len(l.create()),43)
  l=ConversationLedger(max_sessions=1); sid=l.create(); q=l.begin(sid); self.assertTrue(l.abort(q)); self.assertTrue(l.begin(sid));
 def test_active_revoke_and_forged_abort(self):
  sid=self.l.create(); q=self.l.begin(sid); fake=Lease(sid,(),False); self.assertFalse(self.l.abort(fake));
  with self.assertRaises(SessionConflict): self.l.begin(sid)
  self.assertTrue(self.l.revoke(sid));
  with self.assertRaises(SessionConflict): self.l.commit(q,'u','a')
 def test_same_ids_cross_ledgers_copy_and_entropy(self):
  a=ConversationLedger(random_bytes=lambda n:b'a'*n); b=ConversationLedger(random_bytes=lambda n:b'a'*n); sa=a.create(); sb=b.create(); self.assertEqual(sa,sb); qa=a.begin(sa); qb=b.begin(sb); self.assertIsNot(qa,qb)
  with self.assertRaises(SessionConflict): a.commit(copy.copy(qa),'u','a')
  a.abort(qa); b.abort(qb)
 def test_clock_fault_types_and_latches_all_operations(self):
  for bad in (True, float('nan'), float('inf'), -1):
   c=Clock(); l=ConversationLedger(clock=c); l.create(); c.value=bad
   for operation in (lambda:l.begin(), lambda:l.create(), lambda:l.revoke('x'*43)):
    with self.assertRaises(SessionUnavailable): operation()
 def test_exact_ttl_idle_cleanup_and_busy_capacity(self):
  l=ConversationLedger(clock=self.c,max_sessions=1,ttl=5); sid=l.create(); q=l.begin(sid); self.c.value=5
  with self.assertRaises(SessionConflict): l.commit(q,'u','a')
  self.assertEqual(len(l.create()),43)
 def test_text_limits_and_independent_budgets(self):
  l=ConversationLedger(max_user=3,max_assistant=3); q=l.begin()
  for bad in ('', '  ', 'x\x00', 1, 'xxxx'):
   with self.assertRaises(ValueError): l.commit(q,bad,'a')
  l.commit(q,'xxx','yyy'); q=l.begin(q.session_id); self.assertEqual(len(q.history),2); l.abort(q)
  l=ConversationLedger(max_turns=4,max_chars=100); sid=l.create()
  for u,a in [('aa','a'),('bb','b'),('cc','c')]: q=l.begin(sid); l.commit(q,u,a)
  q=l.begin(sid); self.assertEqual([x['content'] for x in q.history],['bb','b','cc','c']); l.abort(q)
  l=ConversationLedger(max_turns=6,max_chars=4); sid=l.create()
  for u,a in [('aa','a'),('bb','b'),('cc','c')]: q=l.begin(sid); l.commit(q,u,a)
  q=l.begin(sid); self.assertEqual([x['content'] for x in q.history],['cc','c']); l.abort(q)
class BoundaryTests(unittest.TestCase):
    def test_all_integer_configuration_fields_reject_booleans(self):
        for field in ('max_sessions', 'max_turns', 'max_chars', 'max_user', 'max_assistant'):
            for bad in (True, False, 1.0, '2', None):
                with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                    ConversationLedger(**{field: bad})

    def test_ids_are_strict_for_revoke_and_begin(self):
        ledger = ConversationLedger()
        for bad in ('', 'x'*42, 'x'*44, 'x'*42+'=', 7, True, [], {}):
            for operation in (ledger.begin, ledger.revoke):
                with self.subTest(bad=bad, operation=operation.__name__), self.assertRaises(ValueError):
                    operation(bad)
        with self.assertRaises(ValueError):
            ledger.revoke(None)

    def test_repeated_entropy_never_reuses_a_retired_id(self):
        ledger = ConversationLedger(random_bytes=lambda n: b'x'*n, max_sessions=1)
        issued = []
        for _ in range(50):
            sid = ledger.create()
            self.assertRegex(sid, r'^[A-Za-z0-9_-]{43}$')
            self.assertNotIn(sid, issued)
            issued.append(sid)
            ledger.revoke(sid)

    def test_token_exception_has_no_capacity_or_error_content_leak(self):
        def broken(_):
            raise OSError('private entropy failure')
        ledger = ConversationLedger(random_bytes=broken, max_sessions=1)
        with self.assertRaises(SessionUnavailable) as caught:
            ledger.begin()
        self.assertNotIn('private', str(caught.exception))
        ledger._random = lambda n: b'x'*n
        lease = ledger.begin()
        self.assertTrue(ledger.abort(lease))
        self.assertEqual(len(ledger.create()), 43)

    def test_cross_ledger_active_identical_id_cannot_commit_or_abort(self):
        first = ConversationLedger(random_bytes=lambda n: b'x'*n)
        second = ConversationLedger(random_bytes=lambda n: b'x'*n)
        a, b = first.begin(), second.begin()
        self.assertEqual(a.session_id, b.session_id)
        with self.assertRaises(SessionConflict):
            second.commit(a, 'user', 'assistant')
        self.assertFalse(second.abort(a))
        with self.assertRaises(SessionConflict):
            second.begin(b.session_id)
        second.commit(b, 'user', 'assistant')
        first.abort(a)

    def test_clock_exception_or_backwards_time_latches_and_invalidates_lease(self):
        for value in (True, float('nan'), float('inf'), -1, 'bad', None):
            clock = Clock()
            clock.value = 10
            ledger = ConversationLedger(clock=clock)
            lease = ledger.begin()
            clock.value = value
            with self.assertRaises(SessionUnavailable):
                ledger.commit(lease, 'user', 'assistant')
            clock.value = 11
            for operation in (lambda: ledger.abort(lease), lambda: ledger.create(),
                              lambda: ledger.revoke(lease.session_id)):
                with self.assertRaises(SessionUnavailable):
                    operation()
        def raising():
            raise OSError('private clock error')
        ledger = ConversationLedger(clock=raising)
        with self.assertRaises(SessionUnavailable) as caught:
            ledger.create()
        self.assertNotIn('private', str(caught.exception))

    def test_exact_message_limits_and_exchange_budget_are_atomic(self):
        ledger = ConversationLedger()
        lease = ledger.begin()
        for bad in ('', ' ', 'a\x00', 'a\r', 7, True, 'a'*6001):
            with self.assertRaises(ValueError):
                ledger.commit(lease, 'u', bad)
        ledger.commit(lease, 'u'*1500, 'a'*6000)
        next_lease = ledger.begin(lease.session_id)
        self.assertEqual([len(m['content']) for m in next_lease.history], [1500, 6000])
        ledger.abort(next_lease)
        bounded = ConversationLedger(max_chars=3)
        lease = bounded.begin()
        with self.assertRaises(ValueError):
            bounded.commit(lease, 'uu', 'aa')
        bounded.commit(lease, 'u', 'aa')

    def test_busy_capacity_is_not_evicted_and_implicit_abort_frees_it(self):
        ledger = ConversationLedger(max_sessions=1)
        lease = ledger.begin()
        with self.assertRaises(SessionConflict):
            ledger.create()
        self.assertTrue(ledger.abort(lease))
        sid = ledger.create()
        explicit = ledger.begin(sid)
        self.assertTrue(ledger.abort(explicit))
        with self.assertRaises(SessionConflict):
            ledger.create()
        explicit = ledger.begin(sid)
        ledger.abort(explicit)

    def test_errors_and_repr_never_echo_token_or_history(self):
        ledger = ConversationLedger()
        lease = ledger.begin()
        sid = lease.session_id
        for value in (repr(lease), repr(ledger)):
            self.assertNotIn(sid, value)
        ledger.revoke(sid)
        with self.assertRaises(SessionConflict) as caught:
            ledger.commit(lease, 'private user', 'private assistant')
        message = str(caught.exception)
        self.assertNotIn(sid, message)
        self.assertNotIn('private', message)


if __name__ == '__main__':
    unittest.main()
