import unittest
from dashboard.presentation_bridge import PresentationBridge


class Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t
    def ms(self, n): self.t += n / 1000


def envelope(seq=1, rid='greeting-01', age=0):
    from reactions.catalog import get_reaction
    d = get_reaction(rid)['duration_ms']
    return {'schema': 1, 'catalog_revision': 'toto-reactions-v1',
            'event_token': 'a' * 32 + ':' + str(seq), 'reaction_id': rid,
            'age_ms': age, 'remaining_ms': d - age,
            'expression_only': True, 'motion_enabled': False}


class PresentationBridgeTests(unittest.TestCase):
    def setUp(self):
        self.c = Clock(); self._ticket_n = 0
        def ticket(n):
            self._ticket_n += 1
            return format(self._ticket_n, 'x').rjust(n * 2, 'b')
        self.ticket_factory = ticket
        self.b = PresentationBridge(self.c, ticket)
        self.req = {'schema': 1, 'source_id': 'b' * 32, 'sequence': 1}

    def test_exact_begin_commit_snapshot_and_copy(self):
        ticket = self.b.begin(self.req)['ticket']; r = envelope()
        self.b.commit({'schema': 1, 'ticket': ticket, 'reaction': r})
        r['reaction_id'] = 'bad'; self.assertEqual(self.b.snapshot()[1]['reaction_id'], 'greeting-01')

    def test_delayed_ticket_and_replay_rejected(self):
        ticket = self.b.begin(self.req)['ticket']; self.c.ms(1001)
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':ticket,'reaction':None})
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':ticket,'reaction':None})

    def test_none_claims_and_freshness_loss(self):
        t = self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':None})
        self.assertEqual(self.b.snapshot(), (True, None))

    def test_reverse_order_newer_pending_wins(self):
        t = self.b.begin(self.req)['ticket']; self.req['sequence'] = 2
        t2 = self.b.begin(self.req)['ticket']
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':t,'reaction':None})
        self.b.commit({'schema':1,'ticket':t2,'reaction':None})

    def test_clock_fault_latches(self):
        t = self.b.begin(self.req)['ticket']; self.c.t = -1
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':t,'reaction':None})
        self.assertEqual(self.b.snapshot(), (True, None))

    def test_exact_shapes(self):
        self.assertEqual(set(self.b.begin(self.req)), {'schema','ticket','ttl_ms','expression_only','motion_enabled'})

    def test_bool_schema_rejected(self):
        with self.assertRaises(ValueError): self.b.begin({'schema': True, 'source_id':'a'*32, 'sequence':1})

    def test_invalid_source_rejected(self):
        with self.assertRaises(ValueError): self.b.begin({'schema':1,'source_id':'A'*32,'sequence':1})

    def test_stale_begin_rejected(self):
        self.b.begin(self.req)
        with self.assertRaises(ValueError): self.b.begin(self.req)

    def test_invalid_reaction_rejected(self):
        t=self.b.begin(self.req)['ticket']
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':t,'reaction':{}})

    def test_cancel_consumes_active_event(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope()})
        t=self.b.begin({'schema':1,'source_id':'b'*32,'sequence':2})['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':None})
        self.assertEqual(self.b.snapshot(), (True,None))

    def test_event_replay_rejected(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope()})
        t=self.b.begin({'schema':1,'source_id':'b'*32,'sequence':2})['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':None})
        t=self.b.begin({'schema':1,'source_id':'b'*32,'sequence':3})['ticket']
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':t,'reaction':envelope()})

    def test_source_rollover(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':None}); self.c.ms(501)
        self.b.begin({'schema':1,'source_id':'c'*32,'sequence':1})

    def test_old_source_rejected(self):
        self.test_source_rollover()
        with self.assertRaises(ValueError): self.b.begin(self.req)

    def test_snapshot_copy(self):
        t=self.b.begin(self.req)['ticket']; r=envelope(); self.b.commit({'schema':1,'ticket':t,'reaction':r}); out=self.b.snapshot()[1]; out['age_ms']=9999
        self.assertNotEqual(self.b.snapshot()[1]['age_ms'],9999)

    def test_expiry(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope()}); self.c.ms(501)
        self.assertEqual(self.b.snapshot(),(True,None))

    def test_none_before_any_claims(self):
        self.assertEqual(self.b.snapshot(),(False,None))

    def test_ticket_mismatch(self):
        self.b.begin(self.req)
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':'c'*32,'reaction':None})

    def test_event_different_id(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope()}); self.assertEqual(self.b.snapshot()[1]['reaction_id'],'greeting-01')

    def test_independent_publisher_epoch_is_accepted(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1)})
        self.assertEqual(self.b.snapshot()[1]['event_token'].split(':')[0], 'a'*32)

    def test_ticket_age_is_included_in_snapshot(self):
        t=self.b.begin(self.req)['ticket']; self.c.ms(101); self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1)})
        self.c.ms(9); out=self.b.snapshot()[1]; self.assertEqual(out['age_ms']+out['remaining_ms'], 1400)

    def test_refresh_same_event_allowed_non_decreasing_age(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1, age=10)})
        self.req['sequence']=2; t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1, age=20)})

    def test_refresh_cannot_extend_original_deadline(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1, age=1000)})
        self.c.ms(300); self.req['sequence']=2; t=self.b.begin(self.req)['ticket']
        self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1, age=1000)})
        self.c.ms(101)  # New freshness lease still alive, original event expiry passed.
        self.assertEqual(self.b.snapshot(),(True,None))

    def test_same_token_mutation_rejected(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1)})
        self.req['sequence']=2; t=self.b.begin(self.req)['ticket']; bad=envelope(1); bad['reaction_id']='delight-01'
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':t,'reaction':bad})

    def test_lower_publisher_sequence_rejected(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope(2)})
        self.req['sequence']=2; t=self.b.begin(self.req)['ticket']
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1)})

    def test_old_publisher_epoch_rejected_after_new(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':envelope(1)})
        self.req['sequence']=2; t=self.b.begin(self.req)['ticket']; new=envelope(1)
        new['event_token']='c'*32+':1'; self.b.commit({'schema':1,'ticket':t,'reaction':new})
        self.req['sequence']=3; t=self.b.begin(self.req)['ticket']
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':t,'reaction':envelope(3)})

    def test_cancel_late_old_ticket_cannot_override_new(self):
        old=self.b.begin(self.req)['ticket']; self.req['sequence']=2; new=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':new,'reaction':None})
        with self.assertRaises(ValueError): self.b.commit({'schema':1,'ticket':old,'reaction':envelope(1)})

    def test_none_freshness_pins_source(self):
        t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':None})
        with self.assertRaises(ValueError): self.b.begin({'schema':1,'source_id':'c'*32,'sequence':1})
        self.c.ms(501); self.b.begin({'schema':1,'source_id':'c'*32,'sequence':1})

    def test_retired_source_capacity_latches(self):
        b=PresentationBridge(self.c, self.ticket_factory, source_capacity=2); t=b.begin({'schema':1,'source_id':'a'*32,'sequence':1})['ticket']; b.commit({'schema':1,'ticket':t,'reaction':None}); self.c.ms(501); b.begin({'schema':1,'source_id':'b'*32,'sequence':1})
        self.c.ms(501)
        with self.assertRaises(ValueError): b.begin({'schema':1,'source_id':'c'*32,'sequence':1})

    def test_event_history_capacity_latches(self):
        b=PresentationBridge(self.c, self.ticket_factory, history_capacity=1); t=b.begin({'schema':1,'source_id':'b'*32,'sequence':1})['ticket']; b.commit({'schema':1,'ticket':t,'reaction':envelope(1)}); self.req['sequence']=2; t=b.begin(self.req)['ticket']
        with self.assertRaises(ValueError): b.commit({'schema':1,'ticket':t,'reaction':envelope(2)})

    def test_clock_fault_does_not_recover(self):
        self.c.t=1; self.b.begin(self.req); self.c.t=0
        self.assertEqual(self.b.snapshot(), (True, None))
        self.c.t=2; self.assertEqual(self.b.snapshot(),(True,None))

    def test_null_steps_do_not_consume_event_history(self):
        for i in range(5000):
            self.req['sequence']=i+1; t=self.b.begin(self.req)['ticket']; self.b.commit({'schema':1,'ticket':t,'reaction':None}); self.c.ms(.1)


if __name__ == '__main__': unittest.main()
