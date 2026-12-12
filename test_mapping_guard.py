import unittest
from mapping_guard import Guard

class Tests(unittest.TestCase):
    def setUp(self):
        self.g=Guard();self.c=dict(origin='a'*32,valid_for_test=True,phase='idle',
            observation_time_s=10.,x_m=0.,y_m=0.,yaw_rad=0.)
    def test_valid(self):self.assertTrue(self.g.accept(self.c,10.1))
    def test_original_fault_preserved(self):
        self.g.fail('timeout');self.g.fail('child exited');self.assertEqual(self.g.reason,'timeout')
    def test_initial_invalid_waits(self):
        self.c['valid_for_test']=False;self.g.accept(self.c,10.);self.assertEqual(self.g.phase,'waiting')
    def test_fault_latches(self):
        self.g.accept(self.c,10.);self.c['valid_for_test']=False;self.g.accept(self.c,10.1)
        self.c['valid_for_test']=True;self.assertFalse(self.g.accept(self.c,10.2));self.assertEqual(self.g.phase,'halted')
    def test_changed_origin(self):
        self.g.accept(self.c,10.);self.c['origin']='b'*32;self.g.accept(self.c,10.1);self.assertEqual(self.g.phase,'halted')
    def test_missing_status(self):
        self.g.accept(self.c,10.);self.g.expire(11.);self.assertEqual(self.g.phase,'halted')
    def test_stale(self):self.assertFalse(self.g.accept(self.c,11.))
    def test_nan(self):
        self.c['x_m']=float('nan');self.assertFalse(self.g.accept(self.c,10.))
    def test_reserved_pauses(self):
        self.g.accept(self.c,10.);self.c['phase']='reserved';self.assertFalse(self.g.accept(self.c,10.2))
        self.assertEqual(self.g.phase,'paused');self.c.update(phase='moving',observation_time_s=10.3)
        self.assertTrue(self.g.accept(self.c,10.3))
    def test_no_start_during_motion(self):
        self.c['phase']='moving';self.assertFalse(self.g.accept(self.c,10.));self.assertIsNone(self.g.origin)
    def test_expired_observation_even_with_status(self):
        self.g.accept(self.c,10.);self.g.received=11.;self.g.expire(11.);self.assertEqual(self.g.phase,'halted')
    def test_backwards_stamp(self):
        self.g.accept(self.c,10.);self.c['observation_time_s']=9.9
        self.assertFalse(self.g.accept(self.c,10.1))

    def test_idle_clock_rejects_bool_nan_and_future_and_latches(self):
        for stamp, now in ((True, 10.), (float('nan'), 10.), (10.1, 10.)):
            self.g=Guard();self.c['observation_time_s']=stamp
            self.assertFalse(self.g.accept(self.c,now));self.assertEqual(self.g.phase,'halted')

    def test_reserved_clock_validation_does_not_freshen_and_expires(self):
        self.assertTrue(self.g.accept(self.c,10.));self.c['phase']='reserved'
        old_observed=self.g.observed;old_pose=self.g.pose
        self.assertFalse(self.g.accept(self.c,13.));self.assertEqual(self.g.observed,old_observed)
        self.assertEqual(self.g.pose,old_pose);self.assertEqual(self.g.phase,'paused')
        self.g.expire(17.1);self.assertEqual(self.g.phase,'halted')

    def test_reserved_bad_clock_latches_mapping_fault(self):
        self.assertTrue(self.g.accept(self.c,10.));self.c['phase']='reserved';self.c['observation_time_s']=9.9
        self.assertFalse(self.g.accept(self.c,10.));self.assertEqual(self.g.phase,'halted')
        self.c['observation_time_s']=10.;self.assertFalse(self.g.accept(self.c,10.1));self.assertEqual(self.g.phase,'halted')

    def test_expire_rejects_nonfinite_or_backwards_clock(self):
        self.assertTrue(self.g.accept(self.c,10.));self.g.expire(float('nan'));self.assertEqual(self.g.phase,'halted')
        self.g=Guard();self.assertTrue(self.g.accept(self.c,10.));self.g.expire(9.9);self.assertEqual(self.g.phase,'halted')

    def test_rejects_absurd_pose(self):
        for key in ('x_m','y_m','yaw_rad'):
            self.g=Guard();self.c[key]=10001.;self.assertFalse(self.g.accept(self.c,10.));self.assertEqual(self.g.phase,'halted')
if __name__=='__main__':unittest.main()
