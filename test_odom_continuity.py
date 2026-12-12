import unittest
from odom_continuity import Continuity
from odom_preview_core import Preview

class Tests(unittest.TestCase):
    def setUp(self):
        self.c=Continuity();self.p=Preview(.001,.2)
        self.now=10.;self.idle_seq=0;self.seq=0;self.session='a'*32
        self.idle();self.idle()
    def idle(self,counts=(100,100),**overrides):
        self.now+=.1
        e=dict(kind='idle',counts=counts,requested=(0,0),mode=1,safety_clear=True,
               session='w'*32,seq=self.idle_seq,time_s=self.now)
        e.update(overrides);self.idle_seq+=1;self.c.observe(e,self.now)
    def prepare(self,counts):
        self.now+=.1
        self.c.observe(dict(kind='prepare',session=self.session,seq=-1,time_s=self.now,
                            counts=counts,requested=(0,0),mode=1,safety_clear=True),self.now)
    def emit(self,kind,**values):
        self.now+=.1
        e=dict(kind=kind,session=self.session,seq=self.seq,time_s=self.now,**values)
        self.seq+=1;self.p.accept(e,self.now);self.c.test_event(e,self.p,self.now)
    def stroke(self,before,after,command=(50,50)):
        self.prepare(before)
        self.emit('start',counts=before,command=command,mode=2,safety_clear=True)
        self.emit('sample',counts=after,requested=command,mode=2,safety_clear=True)
        self.emit('stop')
        for _ in range(3):self.emit('sample',counts=after,requested=(0,0),mode=2,safety_clear=True)
        self.emit('finish',counts=after,requested=(0,0),mode=1,safety_clear=True)
    def test_idle_baseline(self):
        self.idle();self.idle();self.assertTrue(self.c.valid);self.assertEqual(self.c.pose,(0,0,0))
    def test_stationary_safe_requires_explicit_flag(self):
        self.idle(mode=2);self.assertFalse(self.c.valid);self.assertTrue(self.c.broken)
    def test_stationary_safe_baseline_and_no_mode_fallback(self):
        self.idle(mode=2,stationary_only=True,remaining_s=3500,battery={'voltage_mv':14500})
        self.assertTrue(self.c.valid);self.assertTrue(self.c.status()['stationary_only'])
        self.assertEqual(self.c.status()['battery']['voltage_mv'],14500)
        self.idle();self.assertTrue(self.c.broken)
    def test_stationary_safe_bad_lifetime(self):
        self.idle(mode=2,stationary_only=True,remaining_s=float('nan'));self.assertTrue(self.c.broken)
    def test_stationary_safe_blocks_prepare(self):
        self.idle(mode=2,stationary_only=True,remaining_s=3500)
        self.prepare((100,100));self.assertTrue(self.c.broken)
    def test_health_updates_do_not_clear_invalid_pose(self):
        self.idle();self.c.fail('test fault')
        self.idle(serial_health=dict(reads=5,errors=1,keepalives=2))
        self.assertEqual(self.c.serial_health['reads'],5)
        self.assertFalse(self.c.valid);self.assertEqual(self.c.reason,'test fault')
    def test_two_strokes_same_origin(self):
        self.idle();origin=self.c.origin;self.stroke((100,100),(120,120));self.idle((120,120))
        self.seq=0;self.session='b'*32;self.stroke((120,120),(140,140));self.idle((140,140))
        self.assertTrue(self.c.valid);self.assertAlmostEqual(self.c.pose[0],.04)
        self.assertEqual(self.c.completed,2);self.assertEqual(self.c.origin,origin)
    def test_heading_composition(self):
        self.idle();self.stroke((100,100),(110,110),(-50,50));self.idle((110,110))
        self.seq=0;self.session='b'*32;self.stroke((110,110),(130,130))
        self.assertTrue(self.c.valid);self.assertGreater(self.c.pose[1],0)
    def test_uncommanded_movement_latches(self):
        self.idle();self.idle((101,100));self.idle((100,100))
        self.assertFalse(self.c.valid);self.assertTrue(self.c.broken)
    def test_missing_watcher(self):
        self.idle();self.c.expire(self.now+1,self.p);self.assertFalse(self.c.valid)
    def test_lost_idle_datagram(self):
        self.idle();self.idle_seq+=1;self.idle();self.assertFalse(self.c.valid)
    def test_watcher_restart(self):
        self.idle();self.idle(session='v'*32);self.assertFalse(self.c.valid)
    def test_safety_fault(self):
        self.idle(safety_clear=False);self.assertFalse(self.c.valid)
    def test_unreserved_start(self):
        self.idle();self.emit('start',counts=(100,100),command=(50,50),mode=2,safety_clear=True)
        self.assertFalse(self.c.valid)
    def test_prepare_timeout(self):
        self.idle();self.prepare((100,100));self.c.expire(self.now+7,self.p)
        self.assertFalse(self.c.valid)
    def test_prepare_allows_bounded_gap(self):
        self.idle();self.prepare((100,100));self.c.expire(self.now+3,self.p)
        self.assertTrue(self.c.valid)
    def test_prepare_count_mismatch(self):
        self.idle();self.prepare((101,100));self.assertFalse(self.c.valid)
    def test_movement_during_prepare(self):
        self.idle();self.prepare((100,100));self.emit('start',counts=(101,100),command=(50,50),mode=2,safety_clear=True)
        self.assertFalse(self.c.valid)
    def test_owner_fault(self):
        self.idle();self.prepare((100,100));self.emit('error')
        self.assertFalse(self.c.valid)
    def test_reject_overlapping_observer(self):
        self.idle();self.prepare((100,100));self.idle();self.assertFalse(self.c.valid)
    def test_startup_fault_requires_new_stable_baseline(self):
        self.c.observe(dict(kind='idle_fault',session='w'*32,seq=self.idle_seq,time_s=self.now,reason='timeout'),self.now)
        self.idle_seq+=1
        self.assertFalse(self.c.valid);self.assertFalse(self.c.broken)
        self.idle();self.idle();self.assertFalse(self.c.valid)
        self.idle();self.assertTrue(self.c.valid)

    def test_clock_rejects_bool_nan_and_future_observation(self):
        for stamp, now in ((True, 10.), (float('nan'), 10.), (10.1, 10.)):
            self.c=Continuity();self.c.observe(dict(kind='idle',counts=(100,100),requested=(0,0),mode=1,
                safety_clear=True,session='w'*32,seq=0,time_s=stamp),now)
            self.assertFalse(self.c.valid);self.assertTrue(self.c.broken)

    def test_active_expire_rejects_bad_or_backwards_clock(self):
        self.idle();self.prepare((100,100));self.emit('start',counts=(100,100),command=(50,50),mode=2,safety_clear=True)
        self.c.expire(float('inf'),self.p);self.assertTrue(self.c.broken)
        self.c=Continuity();self.now=10.;self.idle_seq=0;self.seq=0;self.idle();self.idle()
        self.prepare((100,100));self.emit('start',counts=(100,100),command=(50,50),mode=2,safety_clear=True)
        self.c.expire(self.c.last_time-.1,self.p);self.assertTrue(self.c.broken)

if __name__=='__main__':unittest.main()
