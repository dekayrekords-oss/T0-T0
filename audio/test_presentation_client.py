import unittest
from audio.presentation_client import PresentationClient

class T:
    def __init__(self): self.calls=[]
    def post(self, route, data, deadline):
        self.calls.append((route, data))
        if route.endswith('/begin'):
            return {'schema':1,'ticket':'b'*32,'ttl_ms':1000,'expression_only':True,'motion_enabled':False}
        return {'schema':1,'accepted':True,'expression_only':True,'motion_enabled':False}

class PresentationClientTests(unittest.TestCase):
    def test_constructor_inert(self): self.assertIsNotNone(PresentationClient(source_id='a'*32))
    def test_invalid_source(self):
        with self.assertRaises(ValueError): PresentationClient(source_id='bad')
    def test_invalid_clock(self):
        with self.assertRaises(ValueError): PresentationClient(clock=3, source_id='a'*32)
    def test_negative_clock_fails(self): self.assertFalse(PresentationClient(T(),clock=lambda:-1,source_id='a'*32).step(lambda:None))
    def test_clock_rollback_fails(self):
        q=iter([1,0]); c=PresentationClient(T(),clock=lambda:next(q),source_id='a'*32); self.assertFalse(c.step(lambda:None)); self.assertFalse(c.step(lambda:None))
    def test_sequence_increments_on_failure(self):
        t=T(); c=PresentationClient(t,source_id='a'*32); c.step(lambda:None); c.step(lambda:None); self.assertEqual([x[1]['sequence'] for x in t.calls if x[0].endswith('begin')],[1,2])
    def test_provider_runs_after_begin(self):
        t=T(); c=PresentationClient(t,source_id='a'*32); c.step(lambda:None); self.assertEqual(len(t.calls),2)
    def test_event_stop(self):
        import threading
        e=threading.Event(); e.set(); self.assertFalse(PresentationClient(T(),source_id='a'*32).step(lambda:1, e))
    def test_stop_during_provider(self):
        import threading
        e=threading.Event()
        def p(): e.set(); return None
        t=T(); self.assertTrue(PresentationClient(t,source_id='a'*32).step(p,e)); self.assertEqual(len(t.calls),2); self.assertIsNone(t.calls[1][1]['reaction'])
    def test_close_before_step(self):
        c=PresentationClient(T(),source_id='a'*32); c.close(); self.assertFalse(c.step(lambda:None))

    def test_direct_terminal_close_relies_on_receiver_lease_no_new_io(self):
        from dashboard.presentation_bridge import PresentationBridge
        now=[1.0];bridge=PresentationBridge(clock=lambda:now[0]);calls=[]
        class Loop:
            def post(self,route,data,deadline):
                calls.append(route)
                return bridge.begin(data) if route.endswith('/begin') else bridge.commit(data)
        reaction=dict(schema=1,catalog_revision='toto-reactions-v1',event_token='a'*32+':1',
                      reaction_id='greeting-01',age_ms=0,remaining_ms=1400,
                      expression_only=True,motion_enabled=False)
        client=PresentationClient(Loop(),clock=lambda:now[0],source_id='b'*32)
        self.assertTrue(client.step(lambda:reaction));client.close()
        self.assertIsNotNone(bridge.snapshot()[1])  # Not an immediate/physical STOP.
        self.assertFalse(client.step(lambda:None));self.assertEqual(len(calls),2)
        now[0]+=.501;self.assertEqual(bridge.snapshot(),(True,None))

    def test_close_during_commit_never_reports_success(self):
        class Closing(T):
            def post(self,route,data,deadline):
                value=super().post(route,data,deadline)
                if route.endswith('/commit'):client.close()
                return value
        client=PresentationClient(Closing(),source_id='b'*32)
        self.assertFalse(client.step(lambda:None));self.assertTrue(client._closed)
    def test_concurrent_lock(self):
        import threading
        gate=threading.Event(); out=[]; t=T(); c=PresentationClient(t,source_id='a'*32)
        def p(): gate.wait(); return None
        th=threading.Thread(target=lambda:out.append(c.step(p))); th.start();
        self.assertTrue(t.calls[0][0].endswith('/begin'))
        out.append(c.step(lambda:None)); gate.set(); th.join(); self.assertIn(False,out)
    def test_bad_ticket_bool_schema(self):
        class X(T):
            def post(self,r,d,deadline): return dict(super().post(r,d,deadline), schema=True) if r.endswith('begin') else super().post(r,d,deadline)
        self.assertFalse(PresentationClient(X(),source_id='a'*32).step(lambda:None))
    def test_bad_ack_bool_schema(self):
        class X(T):
            def post(self,r,d,deadline): return dict(super().post(r,d,deadline), schema=True) if r.endswith('commit') else super().post(r,d,deadline)
        self.assertFalse(PresentationClient(X(),source_id='a'*32).step(lambda:None))
    def test_reaction_extra_field_rejected(self):
        s={'schema':1,'catalog_revision':'toto-reactions-v1','event_token':'a'*32+':1','reaction_id':'greeting-01','age_ms':0,'remaining_ms':1400,'expression_only':True,'motion_enabled':False,'x':1}
        self.assertFalse(PresentationClient(T(),source_id='a'*32).step(lambda:s))
    def test_reaction_token_rejected(self):
        s={'schema':1,'catalog_revision':'toto-reactions-v1','event_token':'bad','reaction_id':'greeting-01','age_ms':0,'remaining_ms':1400,'expression_only':True,'motion_enabled':False}
        self.assertFalse(PresentationClient(T(),source_id='a'*32).step(lambda:s))
    def test_reaction_duration_rejected(self):
        s={'schema':1,'catalog_revision':'toto-reactions-v1','event_token':'a'*32+':1','reaction_id':'greeting-01','age_ms':0,'remaining_ms':1,'expression_only':True,'motion_enabled':False}
        self.assertFalse(PresentationClient(T(),source_id='a'*32).step(lambda:s))
    def test_snapshot_copy_isolated(self):
        s={'schema':1,'catalog_revision':'toto-reactions-v1','event_token':'a'*32+':1','reaction_id':'greeting-01','age_ms':0,'remaining_ms':1400,'expression_only':True,'motion_enabled':False}; t=T(); c=PresentationClient(t,source_id='a'*32); c.step(lambda:s); s['age_ms']=99; self.assertEqual(t.calls[1][1]['reaction']['age_ms'],0)
    def test_no_retry(self):
        t=T(); c=PresentationClient(t,source_id='a'*32); c.step(lambda:None); self.assertEqual(len(t.calls),2)
    def test_final_null_run(self):
        t=T(); c=PresentationClient(t,source_id='a'*32); c.run(lambda:None, lambda:True, interval=.05); self.assertEqual(len(t.calls),2); self.assertIsNone(t.calls[1][1]['reaction'])
    def test_fixed_transport_constants(self):
        from audio.presentation_client import _BEGIN,_COMMIT
        self.assertEqual((_BEGIN,_COMMIT),('/api/companion/presentation/begin','/api/companion/presentation/commit'))
    def test_request_metadata(self):
        t=T(); c=PresentationClient(t,source_id='a'*32); c.step(lambda:None); self.assertEqual(t.calls[0][1],{'schema':1,'source_id':'a'*32,'sequence':1})
    def test_metadata_snapshot_and_null(self):
        t=T(); c=PresentationClient(t, clock=lambda:.1, source_id='a'*32)
        snap={'schema':1,'catalog_revision':'toto-reactions-v1','event_token':'a'*32+':1','reaction_id':'greeting-01','age_ms':0,'remaining_ms':1400,'expression_only':True,'motion_enabled':False}
        self.assertTrue(c.step(lambda:snap)); self.assertEqual(t.calls[1][1]['reaction'],snap)
        self.assertTrue(c.step(lambda:None)); self.assertIsNone(t.calls[3][1]['reaction'])
    def test_stop_before_begin_and_malformed_ack(self):
        t=T(); c=PresentationClient(t, source_id='a'*32)
        self.assertFalse(c.step(lambda:(_ for _ in ()).throw(AssertionError()), stopped=lambda:True)); self.assertEqual(t.calls,[])
        class Bad(T):
            def post(self,r,d,deadline):
                x=super().post(r,d,deadline); return dict(x, extra=1) if r.endswith('/commit') else x
        self.assertFalse(PresentationClient(Bad(),source_id='a'*32).step(lambda:None))

if __name__ == '__main__': unittest.main()
