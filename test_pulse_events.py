"""Producer/receiver contract tests using the real bounded pulse implementation."""
from contextlib import ExitStack
from unittest.mock import patch
import unittest

import commission_movement as m
import test_commission_movement as fixtures
from odom_preview_core import Preview
from odom_continuity import Continuity


class Emitter:
    def __init__(self, core, continuity, clock, session):
        self.core=core;self.continuity=continuity;self.clock=clock
        self.session=session;self.seq=0;self.events=[]

    def send(self, kind, **values):
        event=dict(kind=kind,session=self.session,seq=self.seq,
                   time_s=self.clock.now+1000,**values)
        self.seq+=1;self.events.append(event)
        self.core.accept(event,event['time_s'])
        self.continuity.test_event(event,self.core,event['time_s'])


class Tests(unittest.TestCase):
    def test_two_pulses_preserve_real_receiver_origin(self):
        with ExitStack() as stack:
            port,connection,_=fixtures.Tests().setup_owner(stack)
            stack.enter_context(patch.object(m,'_STOP_CHANNEL',m.StopServer.return_value))
            clock=m.time.monotonic.side_effect.__self__
            stack.enter_context(patch.object(m.time,'time',side_effect=lambda:clock.now+1000))
            continuity=Continuity();core=Preview(.00045357142857142856,.2988)
            counts=(100,200);idle_seq=0
            def idle():
                nonlocal idle_seq
                event=dict(kind='idle',session='a'*32,seq=idle_seq,time_s=clock.now+1000,
                           counts=counts,mode=1,requested=(0,0),safety_clear=True)
                idle_seq+=1;continuity.observe(event,event['time_s'])
            for _ in range(3):idle();clock.sleep(.1)
            origin=continuity.origin
            for direction,session in (('forward','b'*32),('reverse','c'*32)):
                event=dict(kind='prepare',session=session,seq=-1,time_s=clock.now+1000,
                           counts=counts,mode=1,requested=(0,0),safety_clear=True)
                continuity.observe(event,event['time_s'])
                self.assertEqual(continuity.phase,'reserved')
                before=dict(counts=counts,mode=2,requested=(0,0))
                after=tuple(c+30 for c in counts)
                def active(*_):
                    clock.sleep(.03)
                    return dict(counts=counts,mode=2,requested=m.PROFILES[direction])
                m.query_motion.side_effect=active
                m.query.side_effect=lambda *_:dict(counts=after,mode=2,requested=(0,0))
                pulse=dict(command_sent=False,active_samples=[])
                emitter=Emitter(core,continuity,clock,session)
                stopped=m.perform_pulse(connection,port,direction,300,before,pulse,emitter)
                self.assertTrue(pulse['stop_verified']);self.assertTrue(core.valid,core.reason)
                self.assertEqual(core.phase,'coasting')
                clock.sleep(.1)
                emitter.send('finish',counts=stopped['counts'],mode=1,
                             requested=(0,0),safety_clear=True)
                self.assertTrue(continuity.valid,continuity.reason)
                self.assertEqual(core.phase,'finished')
                counts=after;idle();clock.sleep(.1)
                self.assertEqual(continuity.origin,origin)
            self.assertEqual(continuity.completed,2)
            self.assertAlmostEqual(continuity.pose[0],0,places=12)
            self.assertAlmostEqual(continuity.pose[1],0,places=12)
            self.assertFalse(continuity.status()['navigation_valid'])

    def test_telemetry_exception_after_command_still_sends_zero(self):
        with ExitStack() as stack:
            port,connection,_=fixtures.Tests().setup_owner(stack)
            stack.enter_context(patch.object(m,'_STOP_CHANNEL',m.StopServer.return_value))
            class Broken:
                def send(self,kind,**values):
                    if kind=='sample':raise RuntimeError('event failure')
            m.query_motion.side_effect=lambda *_:dict(counts=(100,200),mode=2,requested=(50,50))
            with self.assertRaisesRegex(RuntimeError,'event failure'):
                m.perform_pulse(connection,port,'forward',300,
                    dict(counts=(100,200),mode=2),dict(command_sent=False,active_samples=[]),Broken())
            self.assertEqual(port.write.call_args_list[-1].args[0],m.ZERO)

    def test_failed_nonzero_write_never_announces_start(self):
        with ExitStack() as stack:
            port,connection,_=fixtures.Tests().setup_owner(stack)
            stack.enter_context(patch.object(m,'_STOP_CHANNEL',m.StopServer.return_value))
            command=m.validate_profile('forward',300)
            port.write.side_effect=lambda data:0 if data==command else len(data)
            class Recorder:
                kinds=[]
                def send(self,kind,**values):self.kinds.append(kind)
            events=Recorder()
            with self.assertRaisesRegex(RuntimeError,'Short serial write'):
                m.perform_pulse(connection,port,'forward',300,
                    dict(counts=(100,200),mode=2),dict(command_sent=False,active_samples=[]),events)
            self.assertNotIn('start',events.kinds)
            self.assertEqual(port.write.call_args_list[-1].args[0],m.ZERO)


if __name__=='__main__':unittest.main()
