"""Disconnected-only integration; healthy snapshots below are SYNTHETIC."""
import copy
import math
import unittest
from dataclasses import replace
from unittest.mock import patch

from navigation_command_gate import SafetySnapshot
from navigation_command_replay import ReplayCommandArbiter, ArbitratedShadowReplay, HISTORY_LIMIT
from test_shadow_navigation import sample, BOOT, IDS
from test_shadow_route_control import Clock


def synthetic_safety(clock):
    stamp = clock.value
    return SafetySnapshot(captured_at=stamp, navigation_valid=True,
        localization_calibrated=True, lidar_clear=True, power_volts=20.,
        inhibit_latched=False, motor_watchdog_stop_verified=True,
        current_provisional=False, localization_observed_at=stamp,
        lidar_observed_at=stamp, power_observed_at=stamp,
        watchdog_observed_at=stamp)


def result(clock, step=2, v=.008, w=0.):
    return dict(decision='STOP', stop=True, model_only=True, motion_authorized=False,
        navigation_qualified=False, physical_stop_confirmed=False,
        actuator_command=dict(left_m_s=0., right_m_s=0.), fault=None,
        route_ready=True, goal_reached=False, steps=step,
        candidate_issued_at=clock.value, candidate_expires_at=clock.value+.075,
        guarded_horizon_s=.075,
        candidate=dict(mode='translate' if v else 'rotate', model_only=True,
            motion_authorized=False, linear_m_s=v, angular_rad_s=w,
            left_m_s=v-w*.3/2, right_m_s=v+w*.3/2))


class ArbitrationTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.arb = ReplayCommandArbiter(clock=self.clock, session='S', wheel_separation_m=.3)

    def safe(self):
        return synthetic_safety(self.clock)

    def zero_actual(self, out):
        self.assertEqual(out['actuator_command'], {'left_m_s':0., 'right_m_s':0.})
        self.assertFalse(out['motion_authorized'])
        self.assertFalse(out['physical_stop_confirmed'])

    def begin(self):
        out = self.arb.begin_model_session(self.safe())
        self.assertEqual(out['model_intent']['state'], 'ARMED')
        self.zero_actual(out)
        self.clock.value += .05

    def active(self):
        self.begin()
        out = self.arb.submit(result(self.clock), self.safe())
        self.assertTrue(out['model_intent']['accepted'], out)
        self.zero_actual(out)
        return out

    def fault(self, out):
        self.zero_actual(out)
        self.assertEqual(out['model_intent']['action'], 'zero')
        self.assertEqual(out['model_intent']['state'], 'FAULT')
        self.assertEqual(out['model_wheels'], {'left_m_s':0., 'right_m_s':0.})

    def test_profiled_commands_and_live_hold_reach_disconnected_sink(self):
        self.active()
        self.clock.value += .025
        out = self.arb.tick(self.safe())
        self.assertEqual(out['model_intent']['action'], 'hold')
        self.assertAlmostEqual(out['model_wheels']['left_m_s'], .008)
        self.zero_actual(out)
        self.clock.value += .025
        self.assertTrue(self.arb.submit(result(self.clock, 3, .016), self.safe())['model_intent']['accepted'])

    def test_stop_is_immediate_not_ramped_and_cannot_restart(self):
        self.active()
        stopped = self.arb.stop('Test source fault')
        self.fault(stopped)
        self.clock.value += .05
        self.fault(self.arb.submit(result(self.clock, 3), self.safe()))
        self.fault(self.arb.begin_model_session(self.safe()))
        self.assertEqual(self.arb.tick(self.safe())['model_intent']['reason'], 'Test source fault')

    def test_deadline_renewal_cannot_revive_expired_candidate(self):
        self.active()
        self.clock.value += .076
        self.fault(self.arb.submit(result(self.clock, 3), self.safe()))
        self.assertIn('deadline', self.arb.tick(self.safe())['model_intent']['reason'])

    def test_lease_expires_without_first_command(self):
        self.begin()
        self.clock.value += .5
        out = self.arb.tick(self.safe())
        self.fault(out)
        self.assertIn('Lease expired', out['model_intent']['reason'])

    def test_missing_and_provisional_qualification_cannot_begin(self):
        for changes in ({'current_provisional':True}, {'navigation_valid':False},
                        {'localization_calibrated':False}, {'motor_watchdog_stop_verified':False},
                        {'inhibit_latched':True}):
            with self.subTest(changes=changes):
                self.setUp()
                self.fault(self.arb.begin_model_session(replace(self.safe(), **changes)))
        self.setUp()
        self.fault(self.arb.begin_model_session(None))

    def test_every_old_snapshot_source_stops_even_with_fresh_envelope(self):
        for source in ('localization_observed_at','lidar_observed_at',
                       'power_observed_at','watchdog_observed_at'):
            with self.subTest(source=source):
                self.setUp(); self.active()
                self.fault(self.arb.tick(replace(self.safe(), **{source:self.clock.value-.101})))

    def test_malformed_replayed_and_nonzero_actual_outputs_stop(self):
        for change in ('step','fault','actual','nan','mix','authority','phase','life','future',
                       'unchecked_hold','missing_hold','settle_nonzero'):
            with self.subTest(change=change):
                self.setUp(); self.active(); self.clock.value += .05
                frame = result(self.clock, 3)
                if change == 'step': frame['steps'] = 2
                elif change == 'fault': frame['fault'] = 'Sensor failed'
                elif change == 'actual': frame['actuator_command']['left_m_s'] = .001
                elif change == 'nan': frame['candidate']['linear_m_s'] = float('nan')
                elif change == 'mix': frame['candidate']['left_m_s'] += .001
                elif change == 'authority': frame['motion_authorized'] = True
                elif change == 'phase': frame['candidate']['mode'] = 'unchecked-arc'
                elif change == 'life': frame['candidate_expires_at'] += .1
                elif change == 'future': frame['candidate_issued_at'] += .001
                elif change == 'unchecked_hold': frame['candidate_expires_at'] += .001
                elif change == 'missing_hold': del frame['guarded_horizon_s']
                else: frame['candidate']['mode'] = 'settle'
                self.fault(self.arb.submit(frame, self.safe()))

    def test_acceleration_violation_is_not_clamped_or_forwarded(self):
        self.begin()
        self.fault(self.arb.submit(result(self.clock, v=.05), self.safe()))

    def test_missing_candidate_does_not_hold_last_command(self):
        self.active(); self.clock.value += .05
        frame = result(self.clock, 3); frame['candidate'] = None
        self.fault(self.arb.submit(frame, self.safe()))

    def test_completion_disarms_but_does_not_hide_expired_fault(self):
        for expired in (False, True):
            with self.subTest(expired=expired):
                self.setUp(); self.active(); self.clock.value += .08 if expired else .05
                frame = result(self.clock, 3); frame.update(candidate=None, goal_reached=True)
                out = self.arb.submit(frame, self.safe()); self.zero_actual(out)
                if expired: self.fault(out)
                else: self.assertEqual(out['model_intent']['state'], 'DISARMED')
                self.fault(self.arb.begin_model_session(self.safe()))

    def test_fault_history_bounded_and_clock_failure_zero(self):
        self.active(); self.clock.value -= 1
        self.fault(self.arb.tick(self.safe()))
        for _ in range(HISTORY_LIMIT+5): self.arb.tick(None)
        self.assertEqual(self.arb.status['retained_records'], HISTORY_LIMIT)
        self.assertGreater(self.arb.status['sink_record_count'], HISTORY_LIMIT)


class ComposedReplayTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.replay = ArbitratedShadowReplay(clock=self.clock, expected_boot=BOOT,
            expected_session='S', tof_identities=IDS, wheel_separation_m=.3,
            depth_backend='numpy')
        self.raw = sample(goal=(.38,.35,.03), pose_observed_at=self.clock.value)

    def safe(self): return synthetic_safety(self.clock)

    def test_delayed_processing_plant_finishes_without_overshoot_or_actuation(self):
        from shadow_navigation import ShadowNavigator
        original = ShadowNavigator.ingest
        for delays in ((.001,), (.009,), (.020,), (.008, .010, .009), (.002, .018, .009)):
            with self.subTest(delays=delays):
                self.setUp()
                self.replay.begin_model_session(self.safe())
                pose = self.raw['start']
                v = w = 0.
                plant_at = self.clock.value
                expected_infeasible = delays == (.002, .018, .009)
                saw_fault = False

                def advance(now):
                    nonlocal pose, plant_at
                    dt = now - plant_at
                    x, y, yaw = pose
                    pose = (x + v*dt*math.cos(yaw), y + v*dt*math.sin(yaw),
                            math.atan2(math.sin(yaw+w*dt), math.cos(yaw+w*dt)))
                    plant_at = now

                def delayed(validator, *args, **kwargs):
                    result = original(validator, *args, **kwargs)
                    self.clock.value += delays[index % len(delays)]
                    return result

                with patch.object(ShadowNavigator, 'ingest', delayed):
                    for index in range(200):
                        self.clock.value = 10. + index*.05
                        advance(self.clock.value)
                        self.raw.update(sequence=index+1, captured_at=self.clock.value,
                                        pose_observed_at=self.clock.value, start=pose)
                        out = self.replay.ingest(self.raw, self.safe())
                        # Old intent persists during processing. Never replace
                        # this plant with the candidate's predicted_pose.
                        advance(self.clock.value)
                        self.assertEqual(out['actuator_command'], {'left_m_s':0., 'right_m_s':0.})
                        self.assertLessEqual(pose[0], .38+1e-9)
                        self.assertLessEqual(abs(pose[2]), .03+1e-9)
                        if out['control']['fault']:
                            self.assertTrue(expected_infeasible, out)
                            self.assertIn('cannot stop within', out['control']['fault'])
                            self.assertEqual(out['arbitration']['model_intent']['state'], 'FAULT')
                            self.assertEqual(out['arbitration']['model_wheels'], {'left_m_s':0., 'right_m_s':0.})
                            saw_fault = True
                            break
                        if out['control']['goal_reached']:
                            self.assertEqual(out['arbitration']['model_intent']['state'], 'DISARMED')
                            break
                        intent = out['arbitration']['model_intent']
                        if intent['accepted']:
                            v, w = intent['linear_velocity'], intent['angular_velocity']
                    else:
                        self.fail('Delayed plant did not finish')
                if expected_infeasible:
                    self.assertTrue(saw_fault)
                else:
                    self.assertLessEqual(math.hypot(pose[0]-.38, pose[1]-.35), 1e-9)
                    self.assertLessEqual(abs(pose[2]-.03), 1e-9)

    def test_raw_to_profile_to_arbitration_completes_without_actuation(self):
        self.replay.begin_model_session(self.safe())
        out = self.replay.ingest(self.raw, self.safe())
        self.assertIsNone(out['control']['fault'], out)
        speeds = []
        for _ in range(200):
            self.clock.value += .05
            self.raw.update(sequence=self.raw['sequence']+1, captured_at=self.clock.value,
                            pose_observed_at=self.clock.value)
            out = self.replay.ingest(self.raw, self.safe())
            self.assertEqual(out['actuator_command'], {'left_m_s':0.,'right_m_s':0.})
            self.assertIsNone(out['control']['fault'], out)
            if out['control']['goal_reached']: break
            intent = out['arbitration']['model_intent']
            self.assertTrue(intent['accepted'], out)
            speeds.append(intent['linear_velocity'])
            self.raw['start'] = out['control']['candidate']['predicted_pose']
        else: self.fail('Model route did not complete')
        self.assertEqual(out['arbitration']['model_intent']['state'], 'DISARMED')
        self.assertTrue(any(a>b>0 for a,b in zip(speeds,speeds[1:])), speeds)
        self.assertAlmostEqual(self.raw['start'][0], .38)
        self.clock.value += 1.
        repeated = self.replay.ingest(self.raw, self.safe())
        self.assertTrue(repeated['control']['goal_reached'])
        self.assertIsNone(repeated['control']['fault'], repeated)
        self.assertEqual(repeated['arbitration']['model_intent']['state'], 'DISARMED')
        self.assertEqual(repeated['actuator_command'], {'left_m_s':0.,'right_m_s':0.})

    def test_sensor_and_gate_faults_latch_both_layers(self):
        for fault in ('sensor', 'snapshot', 'late', 'explicit'):
            with self.subTest(fault=fault):
                self.setUp(); self.replay.begin_model_session(self.safe())
                self.replay.ingest(self.raw, self.safe())
                self.clock.value += .05
                self.raw.update(sequence=2,captured_at=self.clock.value,pose_observed_at=self.clock.value)
                self.replay.ingest(self.raw, self.safe())
                if fault == 'explicit': self.replay.stop('Operator STOP')
                elif fault == 'snapshot': self.replay.tick(replace(self.safe(), lidar_clear=False))
                elif fault == 'late': self.clock.value += .08
                else:
                    self.clock.value += .05
                    self.raw.update(sequence=3,captured_at=self.clock.value,pose_observed_at=self.clock.value,
                                    persistent_fault=True)
                    self.replay.ingest(self.raw, self.safe())
                out = self.replay.tick(self.safe())
                self.assertIsNotNone(out['control']['fault'])
                self.assertEqual(out['arbitration']['model_intent']['state'], 'FAULT')
                self.assertIsNone(out['control']['candidate'])
                self.assertEqual(out['actuator_command'], {'left_m_s':0.,'right_m_s':0.})

    def test_processing_jitter_does_not_grant_extra_acceleration(self):
        from navigation_path_guard import check_path
        self.replay.begin_model_session(self.safe())
        self.replay.ingest(self.raw, self.safe())
        self.clock.value = 10.05
        self.raw.update(sequence=2,captured_at=10.05,pose_observed_at=10.05)
        calls = []
        def delayed(*args, **kwargs):
            assessed = check_path(*args, **kwargs)
            calls.append(1)
            if len(calls) == 2: self.clock.value += .02
            return assessed
        with patch('shadow_route_control.check_path', side_effect=delayed):
            out = self.replay.ingest(self.raw, self.safe())
        self.assertIsNone(out['control']['fault'], out)
        self.assertAlmostEqual(out['control']['candidate_issued_at'], 10.07)
        self.assertAlmostEqual(out['control']['candidate_expires_at'], 10.145)
        self.raw['start'] = out['control']['candidate']['predicted_pose']
        self.clock.value = 10.1
        self.raw.update(sequence=3,captured_at=10.1,pose_observed_at=10.1)
        out = self.replay.ingest(self.raw, self.safe())
        self.assertIsNone(out['control']['fault'], out)
        self.assertTrue(out['arbitration']['model_intent']['accepted'], out)


if __name__ == '__main__':
    unittest.main()
