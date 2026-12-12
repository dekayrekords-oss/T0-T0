import math
import unittest
from odom_preview_core import Preview

class Tests(unittest.TestCase):
    def setUp(self):
        self.p=Preview(.0254/56,.2988);self.seq=0;self.t=10.
        self.session='a'*32

    def event(self,kind,**kwargs):
        self.t+=.1
        e=dict(kind=kind,session=self.session,seq=self.seq,time_s=self.t,**kwargs)
        self.seq+=1
        self.p.accept(e,self.t)
        return e

    def start(self,command=(50,50),counts=(100,100)):
        self.event('start',command=command,counts=counts,mode=2,safety_clear=True)

    def sample(self,counts,requested=(50,50),mode=2):
        self.event('sample',counts=counts,requested=requested,mode=mode,safety_clear=True)

    def finish(self,counts):
        self.event('stop')
        for _ in range(3):self.sample(counts,(0,0))
        self.event('finish',counts=counts,requested=(0,0),mode=1,safety_clear=True)

    def test_forward_and_finish(self):
        self.start();self.sample((156,156));self.finish((156,156))
        self.assertTrue(self.p.valid);self.assertEqual(self.p.phase,'finished')
        self.assertAlmostEqual(self.p.x,.0254)
        self.assertFalse(self.p.status()['navigation_valid'])

    def test_reverse(self):
        self.start((-50,-50));self.sample((156,156),(-50,-50))
        self.assertAlmostEqual(self.p.x,-.0254)

    def test_turn_signs(self):
        self.start((-50,50));self.sample((158,155),( -50,50))
        self.assertGreater(self.p.yaw,0)

    def test_stop_coast_inferred(self):
        self.start();self.sample((150,150));self.event('stop')
        for _ in range(3):self.sample((156,156),(0,0))
        self.event('finish',counts=(156,156),requested=(0,0),mode=1,safety_clear=True)
        self.assertTrue(self.p.valid);self.assertAlmostEqual(self.p.x,.0254)

    def test_wrap(self):
        self.start(counts=(65530,65530));self.sample((4,4))
        self.assertTrue(self.p.valid)

    def test_counter_reset(self):
        self.start();self.sample((0,0));self.assertFalse(self.p.valid)

    def test_wrong_speed(self):
        self.start();self.sample((110,110),(0,0));self.assertFalse(self.p.valid)

    def test_uncommanded_wheel(self):
        self.start((0,50));self.sample((101,110),(0,50));self.assertFalse(self.p.valid)

    def test_sequence_loss(self):
        self.start();self.seq+=1;self.sample((110,110));self.assertFalse(self.p.valid)

    def test_replay_start(self):
        e=self.event('start',command=(50,50),counts=(100,100),mode=2,safety_clear=True)
        self.p.accept(e,self.t);self.assertFalse(self.p.valid)

    def test_timeout(self):
        self.start();self.p.expire(self.t+1);self.assertFalse(self.p.valid)

    def test_error_latched(self):
        self.start();self.event('error');self.sample((110,110))
        self.assertFalse(self.p.valid)

    def test_settle_required(self):
        self.start();self.event('stop')
        self.event('finish',counts=(100,100),requested=(0,0),mode=1,safety_clear=True)
        self.assertFalse(self.p.valid)

    def test_new_session_resets_origin(self):
        self.start();self.sample((156,156));self.finish((156,156))
        self.seq=0;self.session='b'*32;self.start(counts=(156,156))
        self.assertTrue(self.p.valid);self.assertEqual(self.p.x,0)

    def test_invalid_mode_and_safety(self):
        self.start();self.sample((110,110),mode=1);self.assertFalse(self.p.valid)

    def test_stale_data(self):
        e=dict(kind='start',time_s=10,seq=0,session='a'*32,command=(50,50),counts=(1,1),mode=2,safety_clear=True)
        self.p.accept(e,12);self.assertFalse(self.p.valid)

    def test_clock_rejects_bool_nan_and_future(self):
        for stamp, now in ((True, 10.0), (float('nan'), 10.0), (10.1, 10.0)):
            e=dict(kind='start',time_s=stamp,seq=0,session='a'*32,command=(50,50),counts=(1,1),mode=2,safety_clear=True)
            self.p.accept(e,now);self.assertFalse(self.p.valid);self.p=Preview(.0254/56,.2988)

    def test_expire_rejects_bad_or_backwards_clock(self):
        self.start();self.p.expire(float('nan'));self.assertFalse(self.p.valid)
        self.start();self.p.expire(self.t-.1);self.assertFalse(self.p.valid)

    def test_constructor_rejects_invalid_geometry_types(self):
        for scale, separation in ((True, .3), (.01, '0.3'), (float('nan'), .3), (.01, float('inf')), (1e-7, .3), (.01, .01), (.02, 1.1)):
            with self.assertRaises(ValueError):
                Preview(scale, separation)

if __name__=='__main__':unittest.main()
