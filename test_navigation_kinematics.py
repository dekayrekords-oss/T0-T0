import math
import unittest

from navigation_kinematics import propose_step


class KinematicsTests(unittest.TestCase):
    def test_rotate_signs(self):
        a = propose_step((0, 0, 0), (0, 1, 0), dt_s=.1, wheel_separation_m=.3)
        self.assertEqual(a['mode'], 'rotate'); self.assertLess(a['left_m_s'], 0); self.assertGreater(a['right_m_s'], 0)
        a = propose_step((0, 0, 0), (0, -1, 0), dt_s=.1, wheel_separation_m=.3)
        self.assertGreater(a['left_m_s'], 0); self.assertLess(a['right_m_s'], 0)

    def test_forward_and_arrive_final_yaw(self):
        a = propose_step((0, 0, 0), (1, 0, 0), dt_s=.1, wheel_separation_m=.3)
        self.assertEqual(a['mode'], 'translate'); self.assertAlmostEqual(a['predicted_pose'][0], .005)
        a = propose_step((1, 0, 0), (1, 0, math.pi/2), dt_s=.1, wheel_separation_m=.3)
        self.assertEqual(a['mode'], 'rotate'); self.assertGreater(a['angular_rad_s'], 0)
        a = propose_step((1, 0, math.pi/2), (1, 0, math.pi/2), dt_s=.1, wheel_separation_m=.3)
        self.assertEqual(a['mode'], 'arrived')

    def test_wide_separation_wheel_cap(self):
        a = propose_step((0, 0, 0), (0, 1, 0), dt_s=.1, wheel_separation_m=2)
        self.assertLessEqual(max(abs(a['left_m_s']), abs(a['right_m_s'])), .05 + 1e-12)

    def test_wrap_and_invalid(self):
        a = propose_step((0, 0, math.pi-.01), (0, 0, -math.pi+.01), dt_s=.1, wheel_separation_m=.3)
        self.assertGreater(a['angular_rad_s'], 0)
        for args in [((True, 0, 0), (0, 0, 0)), ((0, 0, 4), (0, 0, 0))]:
            with self.assertRaises(ValueError): propose_step(args[0], args[1], dt_s=.1, wheel_separation_m=.3)
        with self.assertRaises(ValueError): propose_step((0,0,0),(0,0,0),dt_s=.2,wheel_separation_m=.3)

    def test_rejects_nonfinite_bool_and_huge_numbers(self):
        bad = (True, float('nan'), float('inf'), 10**1000)
        for value in bad:
            with self.assertRaises(ValueError):
                propose_step((value, 0, 0), (0, 0, 0), dt_s=.1, wheel_separation_m=.3)
            with self.assertRaises(ValueError):
                propose_step((0, 0, 0), (value, 0, 0), dt_s=.1, wheel_separation_m=.3)
            with self.assertRaises(ValueError):
                propose_step((0, 0, 0), (0, 0, 0), dt_s=value, wheel_separation_m=.3)
            with self.assertRaises(ValueError):
                propose_step((0, 0, 0), (0, 0, 0), dt_s=.1, wheel_separation_m=value)

    def test_exact_step_clamps_and_mixes(self):
        a = propose_step((0, 0, 0), (1, 0, 0), dt_s=.1, wheel_separation_m=.3)
        self.assertAlmostEqual(a['left_m_s'], .05)
        self.assertAlmostEqual(a['right_m_s'], .05)
        self.assertAlmostEqual(a['predicted_pose'][0], .005)
        a = propose_step((0, 0, 0), (0, 1, 0), dt_s=.1, wheel_separation_m=.3)
        self.assertAlmostEqual(a['left_m_s'], -.045)
        self.assertAlmostEqual(a['right_m_s'], .045)

    def test_zero_distance_arrives_exactly(self):
        a = propose_step((2, -3, -.4), (2, -3, -.4), dt_s=.1, wheel_separation_m=.3)
        self.assertEqual(a['mode'], 'arrived')
        self.assertEqual(a['predicted_pose'], (2., -3., -.4))

    def test_model_only_and_no_mutation(self):
        p = [0., 0., 0.]; t = [1., 0., 0.]
        a = propose_step(p, t, dt_s=.1, wheel_separation_m=.3)
        self.assertFalse(a['motion_authorized']); self.assertTrue(a['model_only']); self.assertEqual(p, [0.,0.,0.]); self.assertEqual(t,[1.,0.,0.])


if __name__ == '__main__': unittest.main()
