import unittest
from unittest.mock import Mock, patch
from pathlib import Path
import commission_session as s
import commission_movement as m

class Events:
    made=[]
    def __init__(self): self.session='stroke-'+str(len(self.made)); self.made.append(self); self.events=[]
    def prepare(self, counts): self.events.append(('prepare',counts))
    def send(self,*args,**kwargs): self.events.append((args[0],kwargs))
    def close(self): self.events.append(('close',))

class SessionTests(unittest.TestCase):
    def setUp(self): Events.made=[]
    def env(self, pulse):
        stack=[]
        path=Mock(); path.is_file.return_value=True; path.read_text.return_value='{"motion_enabled":false}'
        fault=Mock(exists=Mock(return_value=False))
        def query(port, mode, counts=None): return {'counts': counts or (10,10), 'mode': mode, 'requested': (0,0)}
        self.write_mock=Mock(); self.persist_mock=Mock()
        self.lease_cls=Mock(); self.lease_cls.return_value=Mock()
        def fb(*args,**kw):
            if kw.get('report') is not None: kw['report'].update(count=1,pose=(0.1,0.,0.),
                grid=dict(width=2,height=2,resolution_m=.05,known_cells=1))
            return 'origin'
        stack += [patch.object(s,'Path',return_value=path),patch.object(s,'feedback',side_effect=fb),patch.object(s,'Events',Events),patch.object(s.time,'monotonic',return_value=0),patch.object(s.time,'sleep'),patch.object(s.subprocess,'run'),patch.object(m,'ensure_parent'),patch.object(m,'FAULT',fault),patch.object(m,'perform_pulse',side_effect=pulse),patch.object(m,'query',side_effect=query),patch.object(m,'write',self.write_mock),patch.object(m,'arm_latch'),patch.object(m,'persist_reading',self.persist_mock),patch.object(m,'cleanup_port',return_value={'zero_written':True,'power_written':True}),patch.object(m,'Ownership',self.lease_cls),patch.object(m,'FramePort'),patch.object(m,'open_port'),patch.object(m,'validate_fd'),patch.object(m,'StopServer')]
        for p in stack: p.start()
        return stack
    def test_validation_never_owns_or_opens(self):
        with patch.object(m,'Ownership') as lease, patch.object(m,'open_port') as opening:
            for directions,duration in (([],300),(['forward']*5,300),(['bogus'],300),(['forward'],301)):
                with self.assertRaises(ValueError): s.execute(Mock(),directions,duration)
            lease.assert_not_called(); opening.assert_not_called()
    def test_two_pulses_share_idle_and_fresh_strokes(self):
        calls=[]
        def pulse(*args,**kw): args[5].update(command_sent=True,passed=True,stop_verified=True,motion_started_at_s=1.0); calls.append(args[2]); return {'counts':(10,10),'mode':1,'requested':(0,0)}
        stack=self.env(pulse)
        try:
            result=s.execute(Mock(),['forward','reverse'],300)
        finally:
            for p in reversed(stack):p.stop()
        self.assertTrue(result['passed'], result); self.assertEqual(calls,['forward','reverse']); self.assertEqual(len(Events.made),3)
        self.assertEqual(result['initial_map']['known_cells'],1)
        self.assertNotEqual(Events.made[1].session,Events.made[2].session)
        self.assertEqual([x for x in Events.made[1].events if x[0]=='finish'].__len__(),1)
        self.assertNotIn(m.POWER, [x.args[1] for x in self.write_mock.call_args_list])
        self.assertTrue(self.persist_mock.call_args.args[3]); self.lease_cls.return_value.release.assert_called_once()
    def test_cancelled_first_pulse_prevents_second(self):
        calls=[]
        def pulse(*args,**kw): calls.append(args[2]); raise m.Cancelled('stop')
        stack=self.env(pulse)
        try: result=s.execute(Mock(),['forward','reverse'],300)
        finally:
            for p in reversed(stack):p.stop()
        self.assertTrue(result['cancelled'], result); self.assertEqual(calls,['forward']); self.assertFalse(result['command_sent'])

    def test_passive_handoff_failure_stops_sequence(self):
        calls=[]
        def query(port, mode, counts=None):
            if mode == 1 and counts is not None and len(calls): raise RuntimeError('not passive')
            return {'counts': counts or (10,10), 'mode': mode, 'requested': (0,0)}
        def pulse(*args,**kw): args[5].update(command_sent=True,passed=True); calls.append(args[2]); return {'counts':(10,10),'mode':1,'requested':(0,0)}
        stack=self.env(pulse); stack.append(patch.object(m,'query',side_effect=query)); stack[-1].start()
        try: result=s.execute(Mock(),['forward','reverse'],300)
        finally:
            for p in reversed(stack):p.stop()
        self.assertFalse(result['passed']); self.assertEqual(calls,['forward']); self.assertFalse(any(x[0]=='finish' for x in Events.made[1].events))

    def test_active_failure_cleans_up_and_persists(self):
        def pulse(*args,**kw): args[5].update(command_sent=True); raise RuntimeError('active fault')
        stack=self.env(pulse)
        try: result=s.execute(Mock(),['forward'],300)
        finally:
            for p in reversed(stack):p.stop()
        self.assertIn('active fault',result['error']); self.assertEqual(result['cleanup'], {'zero_written':True,'power_written':True})
        self.persist_mock.assert_called_once()

    def test_passive_stop_before_second_pulse_queries_mode1(self):
        calls=[]; modes=[]
        def pulse(*args,**kw):
            if calls: raise m.Cancelled('STOP while passive')
            calls.append(args[2]); args[5].update(command_sent=True,passed=True,stop_verified=True,motion_started_at_s=1.0)
            return {'counts':(11,11),'mode':2,'requested':(0,0)}
        stack=self.env(pulse); stack.append(patch.object(m,'query',side_effect=lambda port,mode,counts=None: (modes.append(mode) or {'counts':counts or (10,10),'mode':mode,'requested':(0,0)}))); stack[-1].start()
        try: result=s.execute(Mock(),['forward','reverse'],300)
        finally:
            for p in reversed(stack):p.stop()
        self.assertTrue(result['cancelled']); self.assertEqual(calls[0],'forward'); self.assertIn(1,modes); self.assertTrue(result.get('stop_verified'))

    def test_missing_feedback_times_out_before_pulse(self):
        called=[]; now=[0]
        stack=self.env(lambda *a,**k: called.append(1)); stack[3].stop(); stack[3]=patch.object(s.time,'monotonic',side_effect=lambda: (now.__setitem__(0,now[0]+1) or now[0])); stack[3].start(); stack[1].stop(); stack[1]=patch.object(s,'feedback',side_effect=RuntimeError('dashboard unavailable')); stack[1].start()
        try: result=s.execute(Mock(),['forward'],300)
        finally:
            for p in reversed(stack):p.stop()
        self.assertFalse(called); self.assertIn('No healthy mapping baseline',result['error'])

    def test_clearance_failure_records_evidence_without_driving(self):
        called=[];now=[0]
        stack=self.env(lambda *a,**k:called.append(1))
        stack[3].stop();stack[3]=patch.object(s.time,'monotonic',side_effect=lambda:
            (now.__setitem__(0,now[0]+1) or now[0]));stack[3].start()
        summary=s.clearance_summary(dict(ranges=[.067,2.],angle_min=0.,angle_increment=.01,age_s=.1))
        stack[1].stop();stack[1]=patch.object(s,'feedback',side_effect=s.LidarClearanceFault(summary));stack[1].start()
        try:result=s.execute(Mock(),['forward'],300)
        finally:
            for p in reversed(stack):p.stop()
        self.assertFalse(called);self.assertFalse(result['command_sent'])
        self.assertGreater(result['clearance_failure_count'],0)
        self.assertLessEqual(len(result['recent_clearance_failures']),6)
        self.assertEqual(result['recent_clearance_failures'][-1]['min_range_m'],.067)
        self.assertEqual(result['recent_clearance_failures'][-1]['completed_pulses'],0)
        self.assertIn('0.067',result['error'])

    def test_missing_stroke_ack_prevents_second_pulse(self):
        calls=[];now=[0]
        def pulse(*args,**kw):
            calls.append(args[2])
            args[5].update(command_sent=True,passed=True,stop_verified=True,motion_started_at_s=100.)
            return {'counts':(11,11),'mode':2,'requested':(0,0)}
        stack=self.env(pulse)
        def feedback(*args,**kwargs):
            if kwargs.get('after') is not None:raise RuntimeError('No stroke acknowledgement')
            if kwargs.get('report') is not None:kwargs['report'].update(count=1,pose=(0.,0.,0.),
                grid=dict(width=2,height=2,resolution_m=.05,known_cells=1))
            return 'origin'
        stack.append(patch.object(s,'feedback',side_effect=feedback));stack[-1].start()
        def clock():now[0]+=.1;return now[0]
        stack.append(patch.object(s.time,'monotonic',side_effect=clock));stack[-1].start()
        try:result=s.execute(Mock(),['forward','reverse'],300)
        finally:
            for p in reversed(stack):p.stop()
        self.assertFalse(result['passed']);self.assertEqual(calls,['forward'])
        self.assertIn('No healthy mapping baseline',result['error'])

if __name__=='__main__': unittest.main()
