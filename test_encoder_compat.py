from dataclasses import replace
import unittest
from encoder_compat import Sample, signed_delta, body_delta


class Tests(unittest.TestCase):
    def pair(self, command=(50,50), start=(100,100), end=(156,156)):
        return (Sample(1., start, command, command, 1),
                Sample(1.5, end, command, command, 1))

    def test_forward(self):
        self.assertEqual(signed_delta(*self.pair()).ticks, (56,56))

    def test_both_reverse(self):
        self.assertEqual(signed_delta(*self.pair((-50,-50))).ticks, (-56,-56))

    def test_observed_left_reverse_in_motion(self):
        a=Sample(.111,(2105,1927),(-50,0),(-50,0),1)
        b=Sample(.288,(2125,1927),(-50,0),(-50,0),1)
        self.assertEqual(signed_delta(a,b).ticks,(-20,0))

    def test_observed_right_reverse_in_motion(self):
        a=Sample(.096,(2155,1931),(0,-50),(0,-50),1)
        b=Sample(.287,(2155,1952),(0,-50),(0,-50),1)
        self.assertEqual(signed_delta(a,b).ticks,(0,-21))

    def test_left_turn(self):
        self.assertEqual(signed_delta(*self.pair((-50,50),end=(162,160))).ticks,(-62,60))

    def test_wrap(self):
        self.assertEqual(signed_delta(*self.pair(start=(65530,65530),end=(4,4))).ticks,(10,10))

    def test_counter_reset(self):
        self.assertFalse(signed_delta(*self.pair(end=(0,0))).valid)

    def test_zero_command_motion_rejected(self):
        self.assertFalse(signed_delta(*self.pair((0,0))).valid)

    def test_stationary(self):
        self.assertTrue(signed_delta(*self.pair((0,0),end=(100,100))).valid)

    def test_transition_epoch_even_if_same_command(self):
        a,b=self.pair()
        self.assertFalse(signed_delta(a,replace(b,epoch=3)).valid)

    def test_stop_and_reversal(self):
        a,b=self.pair()
        for command in [(0,0),(-50,-50)]:
            self.assertFalse(signed_delta(a,replace(b,command=command,requested=command)).valid)

    def test_readback_mismatch(self):
        a,b=self.pair()
        self.assertFalse(signed_delta(a,replace(b,requested=(0,0))).valid)

    def test_timeout_and_timestamp(self):
        a,b=self.pair()
        for stamp in [1.,.9,3.,float('nan')]:
            self.assertFalse(signed_delta(a,replace(b,time_s=stamp)).valid)

    def test_mode_and_safety(self):
        a,b=self.pair()
        for bad in [replace(b,mode=1),replace(b,mode=3),replace(b,safety_clear=False)]:
            self.assertFalse(signed_delta(a,bad).valid)

    def test_invalid_input(self):
        a,b=self.pair()
        self.assertFalse(signed_delta(a,replace(b,counts=(-1,5))).valid)
        self.assertFalse(signed_delta(a,replace(b,command=(501,501))).valid)

    def test_geometry_explicit(self):
        d=signed_delta(*self.pair((-50,50),end=(150,150)))
        distance,yaw=body_delta(d,.001,.2)  # synthetic geometry, not robot calibration
        self.assertEqual(distance,0)
        self.assertAlmostEqual(yaw,.5)
        with self.assertRaises(ValueError):body_delta(d,0,.2)
        with self.assertRaises(ValueError):body_delta(signed_delta(*self.pair((0,0))),.001,.2)

if __name__=='__main__':unittest.main()
