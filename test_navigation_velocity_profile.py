import math, unittest
from navigation_velocity_profile import propose_profiled_step

class ProfileTests(unittest.TestCase):
    def test_processing_carry_reserves_linear_and_angular_distance(self):
        for angular in (False, True):
            kwargs = {'previous_angular_rad_s' if angular else 'previous_linear_m_s': .008}
            target = (0,0,.0004) if angular else (.0004,0,0)
            r = propose_profiled_step((0,0,0), target, dt_s=.05,
                max_hold_s=.075, command_latency_s=.025, wheel_separation_m=.3, **kwargs)
            speed = r['angular_rad_s' if angular else 'linear_m_s']
            self.assertLessEqual(.008*.025 + speed*.075, .0004+1e-12)
            with self.assertRaisesRegex(ValueError, 'latency'):
                propose_profiled_step((0,0,0), (0,0,.0001) if angular else (.0001,0,0),
                    dt_s=.05, max_hold_s=.075, command_latency_s=.025,
                    wheel_separation_m=.3, **kwargs)

    def test_processing_carry_validation(self):
        for value in (-.001, .101, True, float('nan'), float('inf')):
            with self.assertRaisesRegex(ValueError, 'latency'):
                propose_profiled_step((0,0,0), (1,0,0), dt_s=.05,
                    command_latency_s=value, wheel_separation_m=.3)

    def test_phase_change_cannot_hide_incoming_processing_carry(self):
        for target, previous in (((0,0,0), {'previous_linear_m_s':.008}),
                                 ((0,0,.2), {'previous_linear_m_s':.008}),
                                 ((1,0,0), {'previous_angular_rad_s':.02}),
                                 ((0,0,0), {'previous_angular_rad_s':.02})):
            with self.assertRaisesRegex(ValueError, 'carry crosses target phase'):
                propose_profiled_step((0,0,0), target, dt_s=.05,
                    command_latency_s=.025, wheel_separation_m=.3, **previous)

    def test_complete_straight_short_and_long(self):
        for dt in (.05, .1):
          for goal in (.0001, .03, 1.0):
            p=(0.,0.,0.); prev=0.; prev_w=0.; last=0.
            for _ in range(5000):
                r=propose_profiled_step(p,(goal,0,0),dt_s=dt,wheel_separation_m=.3,previous_linear_m_s=prev,previous_angular_rad_s=prev_w)
                self.assertLessEqual(abs(r['linear_m_s']-prev), .2*dt+1e-12)
                self.assertLessEqual(max(abs(r['left_m_s']),abs(r['right_m_s'])),.05+1e-8)
                self.assertGreaterEqual(r['predicted_pose'][0]+1e-9,last)
                self.assertLessEqual(r['predicted_pose'][0], goal+1e-9)
                p,prev,prev_w=r['predicted_pose'],r['linear_m_s'],r['angular_rad_s']; last=p[0]
                if r['mode']=='arrived': break
            else: self.fail('straight profile did not arrive')
            self.assertAlmostEqual(p[0],goal,places=7)

    def test_complete_straight_repeated_slew_trajectories(self):
        for dt, slew in ((.05,.025), (.1,.025), (.05,.1)):
            p=(0.,0.,0.); v=0.; w=0.
            for _ in range(5000):
                r=propose_profiled_step(p,(.03,0,0),dt_s=dt,slew_dt_s=slew,
                    wheel_separation_m=.3,previous_linear_m_s=v,previous_angular_rad_s=w)
                self.assertLessEqual(abs(r['linear_m_s']-v), .2*slew+1e-12)
                self.assertAlmostEqual(r['angular_rad_s'],0.)
                p,v,w=r['predicted_pose'],r['linear_m_s'],r['angular_rad_s']
                if r['mode']=='arrived': break
            else: self.fail('repeated slew straight profile did not arrive')
            self.assertAlmostEqual(p[0],.03,places=7)

    def test_complete_rotate_translate_repeated_slew_trajectories(self):
        for dt, slew in ((.05,.025), (.1,.025), (.05,.1)):
            p=(0.,0.,0.); v=0.; w=0.
            for _ in range(5000):
                r=propose_profiled_step(p,(0,.1,-.4),dt_s=dt,slew_dt_s=slew,
                    wheel_separation_m=.3,previous_linear_m_s=v,previous_angular_rad_s=w)
                self.assertLessEqual(abs(r['linear_m_s']-v), .2*slew+1e-12)
                self.assertLessEqual(abs(r['angular_rad_s']-w), slew+1e-12)
                self.assertLessEqual(max(abs(r['left_m_s']),abs(r['right_m_s'])),.05+1e-8)
                p,v,w=r['predicted_pose'],r['linear_m_s'],r['angular_rad_s']
                if r['mode']=='arrived': break
            else: self.fail('repeated slew rotate profile did not arrive')
            self.assertAlmostEqual(p[1],.1,places=7)
            self.assertAlmostEqual(p[2],-.4,places=7)

    def test_full_mixed_trajectory_with_validity_hold(self):
        p=(0.,0.,0.); v=0.; w=0.
        for _ in range(5000):
            r=propose_profiled_step(p,(0,.1,-.4),dt_s=.05,slew_dt_s=.05,max_hold_s=.075,
                wheel_separation_m=.3,previous_linear_m_s=v,previous_angular_rad_s=w)
            self.assertLessEqual(abs(r['linear_m_s']-v), .2*.05+1e-12)
            self.assertLessEqual(abs(r['angular_rad_s']-w), 1.0*.05+1e-12)
            p,v,w=r['predicted_pose'],r['linear_m_s'],r['angular_rad_s']
            if r['mode']=='arrived': break
        else: self.fail('max-hold mixed profile did not arrive')
        self.assertAlmostEqual(p[1],.1,places=7); self.assertAlmostEqual(p[2],-.4,places=7)

    def test_max_hold_never_passes_short_translation_or_yaw(self):
        r=propose_profiled_step((0,0,0),(.0001,0,0),dt_s=.05,slew_dt_s=.05,max_hold_s=.075,
            wheel_separation_m=.3)
        for hold in (.05,.075):
            self.assertLessEqual(r['linear_m_s']*hold, .0001+1e-12)
        r=propose_profiled_step((0,0,0),(0,0,.0001),dt_s=.05,slew_dt_s=.05,max_hold_s=.075,
            wheel_separation_m=.3)
        for hold in (.05,.075):
            self.assertLessEqual(abs(r['angular_rad_s'])*hold, .0001+1e-12)

    def test_max_hold_validation(self):
        for value in (0.049, .101, True, float('nan')):
            with self.assertRaises(ValueError):
                propose_profiled_step((0,0,0),(1,0,0),dt_s=.05,max_hold_s=value,wheel_separation_m=.3)

    def test_small_cross_track_error_does_not_request_mid_translation_turn(self):
        # Integrate command values directly; do not replace the simulated plant
        # with any numerical arrival normalization in predicted_pose.
        p=(0.,0.,math.pi/2-6e-10); v=w=0.
        for _ in range(2000):
            r=propose_profiled_step(p,(0,.1,-.4),dt_s=.05,max_hold_s=.075,
                wheel_separation_m=.3,previous_linear_m_s=v,previous_angular_rad_s=w)
            v,w=r['linear_m_s'],r['angular_rad_s']
            if r['mode']=='arrived': break
            x,y,yaw=p
            p=(x+v*.05*math.cos(yaw),y+v*.05*math.sin(yaw),
               math.atan2(math.sin(yaw+w*.05),math.cos(yaw+w*.05)))
        else: self.fail('Directly integrated plant failed to arrive')
        self.assertLessEqual(math.hypot(p[0],p[1]-.1),1e-9)
    def test_complete_rotate_translate_final_yaw(self):
        p=(0.,0.,0.); prev=0.; prev_v=0.
        for _ in range(5000):
            r=propose_profiled_step(p,(0,.1,-.4),dt_s=.1,wheel_separation_m=.3,previous_linear_m_s=prev_v,previous_angular_rad_s=prev)
            self.assertLessEqual(abs(r['angular_rad_s']-prev), .1+1e-12)
            self.assertLessEqual(abs(r['linear_m_s']-prev_v), .02+1e-12)
            self.assertLessEqual(max(abs(r['left_m_s']),abs(r['right_m_s'])),.05+1e-8)
            p,prev,prev_v=r['predicted_pose'],r['angular_rad_s'],r['linear_m_s']
            if r['mode']=='arrived': break
        else: self.fail('profile did not arrive')
        self.assertAlmostEqual(p[1],.1,places=7)
    def test_slew_and_deceleration(self):
        p=(0.,0.,0.); prev=0.
        for _ in range(8):
            r=propose_profiled_step(p,(1,0,0),dt_s=.05,wheel_separation_m=.3,previous_linear_m_s=prev)
            self.assertLessEqual(abs(r['linear_m_s']-prev),.01+1e-8); p,prev=r['predicted_pose'],r['linear_m_s']
        r=propose_profiled_step((.8,0,0),(.805,0,0),dt_s=.1,wheel_separation_m=.3,previous_linear_m_s=.05)
        self.assertLessEqual(r['linear_m_s'],.05)
        self.assertLess(r['linear_m_s'], .05)
    def test_wide_separation_pose_consistency(self):
        r=propose_profiled_step((0,0,0),(0,1,0),dt_s=.1,wheel_separation_m=2)
        self.assertLessEqual(max(abs(r['left_m_s']),abs(r['right_m_s'])),.05+1e-9)
        self.assertAlmostEqual(r['predicted_pose'][2],r['angular_rad_s']*.1,places=9)
    def test_slew_dt_variants(self):
        for slew in (.025,.1):
            r=propose_profiled_step((0,0,0),(1,0,0),dt_s=.05,slew_dt_s=slew,wheel_separation_m=.3)
            self.assertLessEqual(abs(r['linear_m_s']),.2*slew+1e-8)

    def test_stopping_bound_nonzero_distance(self):
        with self.assertRaises(ValueError):
            propose_profiled_step((0,0,0),(.00001,0,0),dt_s=.1,wheel_separation_m=.3,previous_linear_m_s=.05)
    def test_zero_distance_small_prev(self):
        r=propose_profiled_step((0,0,0),(0,0,0),dt_s=.05,wheel_separation_m=.3,previous_linear_m_s=1e-12)
        self.assertAlmostEqual(r['linear_m_s'],0.)
    def test_reject_infeasible_mixed_speed_and_reversal(self):
        with self.assertRaises(ValueError): propose_profiled_step((0,0,0),(0,0,0),dt_s=.1,wheel_separation_m=.3,previous_linear_m_s=.05)
        with self.assertRaises(ValueError): propose_profiled_step((0,0,0),(1,0,0),dt_s=.1,wheel_separation_m=.3,previous_linear_m_s=.02,previous_angular_rad_s=.02)
        with self.assertRaises(ValueError): propose_profiled_step((0,0,0),(-1,0,0),dt_s=.05,wheel_separation_m=.3,previous_linear_m_s=.05)
        with self.assertRaises(ValueError): propose_profiled_step((0,0,0),(0,1,0),dt_s=.05,wheel_separation_m=.3,previous_angular_rad_s=-.02)
    def test_invalid_numbers_and_caps(self):
        with self.assertRaises(ValueError): propose_profiled_step((0,0,0),(1,0,0),dt_s=.1,wheel_separation_m=.3,previous_linear_m_s=.051)
        for value in (True,float('nan'),float('inf'),10**1000):
            with self.assertRaises(ValueError): propose_profiled_step((value,0,0),(0,0,0),dt_s=.05,wheel_separation_m=.3)
            with self.assertRaises(ValueError): propose_profiled_step((0,0,0),(0,0,0),dt_s=value,wheel_separation_m=.3)
    def test_model_only_and_immutable(self):
        p=[0.,0.,0.]; t=[1.,0.,0.]; r=propose_profiled_step(p,t,dt_s=.05,wheel_separation_m=.3)
        self.assertFalse(r['motion_authorized']); self.assertTrue(r['model_only']); self.assertEqual(p,[0.,0.,0.]); self.assertEqual(t,[1.,0.,0.])

if __name__=='__main__': unittest.main()
