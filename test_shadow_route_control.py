"""Hardware-free integration: real raw replay, planner, sweep and wheel math."""
import copy
import unittest
from unittest.mock import Mock, patch

from shadow_route_control import ShadowRouteController
from test_shadow_navigation import sample, BOOT, IDS


class Clock:
    value = 10.

    def __call__(self):
        return self.value


class RouteControlTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.control = ShadowRouteController(clock=self.clock, expected_boot=BOOT,
            expected_session='S', tof_identities=IDS, wheel_separation_m=.3)
        self.raw = sample(goal=(.36, .35, .03), pose_observed_at=10.)

    def next_frame(self, pose=None, **changes):
        raw = copy.deepcopy(self.raw)
        self.clock.value += .05
        raw.update(sequence=raw['sequence']+1, captured_at=self.clock.value,
                   pose_observed_at=self.clock.value)
        if pose is not None:
            raw['start'] = pose
        raw.update(changes)
        self.raw = raw
        return raw

    def assertNoActuation(self, out):
        self.assertEqual(out['decision'], 'STOP')
        self.assertIs(out['motion_authorized'], False)
        self.assertIs(out['navigation_qualified'], False)
        self.assertIs(out['physical_stop_confirmed'], False)
        self.assertEqual(out['actuator_command'], {'left_m_s': 0., 'right_m_s': 0.})
        self.assertIsNone(out['physical_distance_m'])

    def load(self):
        before = copy.deepcopy(self.raw)
        out = self.control.ingest(self.raw)
        self.assertEqual(self.raw, before)
        self.assertNoActuation(out)
        self.assertTrue(out['route_ready'], out)
        self.assertIsNone(out['fault'])
        self.assertIsNone(out['candidate'])
        return out

    def test_raw_sensor_to_planner_to_wheels_closed_loop_reaches_goal(self):
        self.load()
        pose = self.raw['start']
        modes = []
        for _ in range(100):
            out = self.control.ingest(self.next_frame(pose))
            self.assertNoActuation(out)
            self.assertIsNone(out['fault'], out)
            if out['goal_reached']:
                break
            candidate = out['candidate']
            self.assertIsNotNone(candidate)
            self.assertIs(candidate['motion_authorized'], False)
            for side in ('left_m_s', 'right_m_s'):
                self.assertLessEqual(abs(candidate[side]), .05)
            self.assertLessEqual(out['candidate_expires_at']-self.clock.value, .07500001)
            modes.append(candidate['mode'])
            pose = candidate['predicted_pose']
        self.assertTrue(out['goal_reached'], out)
        self.assertEqual(set(modes), {'translate', 'rotate', 'settle'})
        self.assertAlmostEqual(out['model_observed_distance_m'], .01)
        self.assertEqual(out['candidate'], None)
        self.assertTrue(self.control.ingest(self.next_frame())['goal_reached'])
        self.assertIsNone(self.control.tick()['candidate'])

    def test_unknown_raw_sensor_sources_latch_zero(self):
        for source in ('scan', 'tof', 'depth'):
            with self.subTest(source=source):
                self.setUp()
                self.load()
                frame = self.next_frame()
                if source == 'scan': frame['sensors']['scan']['ranges'][0] = None
                elif source == 'tof': frame['sensors']['tof'][0]['grid_mm'][0][0] = None
                else: frame['depth']['data'] = bytes(len(frame['depth']['data']))
                out = self.control.ingest(frame)
                self.assertNoActuation(out)
                self.assertIsNone(out['candidate'])
                self.assertIsNotNone(out['fault'])
                self.assertEqual(self.control.ingest(sample())['fault'], out['fault'])

    def test_dynamic_unknown_and_occupied_cells_block_next_step(self):
        for value in (-1, 100):
            with self.subTest(occupancy=value):
                self.setUp()
                self.load()
                frame = self.next_frame()
                frame['grid']['cells'][3*30+3] = value
                out = self.control.ingest(frame)
                self.assertIsNotNone(out['fault'])
                self.assertIsNone(out['candidate'])
                self.assertNoActuation(out)

    def test_dynamic_obstacle_intersects_turn_sweep_not_current_footprint(self):
        self.raw.update(start=(.1, .1, 0.), goal=(.1, .1, .015),
            footprint=[(-.03,-.005),(.03,-.005),(.03,.005),(-.03,.005)],
            grid=dict(session='S', frame_id='toto_map', age_s=.01, width=200,
                      height=200, resolution=.001, origin_x=0., origin_y=.0003,
                      origin_yaw=0., cells=[0]*40000))
        self.load()
        frame = self.next_frame()
        frame['grid']['cells'][155*200+129] = 100
        # Isolate the exact swept polygon check here: the reused planner's
        # circular search inflation can reject this new obstacle even earlier.
        # Other tests exercise the real raw-sensor validator end to end.
        validator = Mock()
        validator.ingest.return_value = {'synthetic_route_found': True}
        with patch.object(self.control, '_validator', return_value=validator):
            for _ in range(10):
                out = self.control.ingest(frame)
                if out['fault']:
                    break
                frame = self.next_frame(out['candidate']['predicted_pose'])
        self.assertNoActuation(out)
        self.assertIsNone(out['candidate'])
        self.assertIn('Proposed model sweep', out['fault'])

    def test_communication_loss_and_late_frame_cannot_resume(self):
        self.load()
        out = self.control.ingest(self.next_frame())
        self.assertIsNotNone(out['candidate'])
        self.clock.value += .1
        out = self.control.tick()
        self.assertIn('expired', out['fault'])
        self.assertNoActuation(out)
        self.assertIsNone(self.control.ingest(self.next_frame())['candidate'])

    def test_full_hold_sweep_blocks_obstacle_beyond_nominal_model_step(self):
        from navigation_path_guard import check_path
        self.raw.update(goal=(.65,.35,0.),
                        footprint=[(-.03,-.005),(.03,-.005),(.03,.005),(-.03,.005)])
        self.load()
        pose = self.raw['start']
        for _ in range(3):
            out = self.control.ingest(self.next_frame(pose))
            self.assertIsNone(out['fault'], out)
            pose = out['candidate']['predicted_pose']
        self.assertAlmostEqual(out['candidate']['linear_m_s'], .024)
        frame = self.next_frame(pose)
        grid = dict(session='S',frame_id='toto_map',age_s=.01,width=350,height=200,
                    resolution=.001,origin_x=pose[0]+.082-.250,
                    origin_y=pose[1]-.100,origin_yaw=0.,cells=[0]*70000)
        grid['cells'][100*350+250] = 100
        frame['grid'] = grid
        nominal = (pose[0]+.032*.05,pose[1],pose[2])
        nominal_check = check_path(grid,self.raw['footprint'],
            dict(session='S',frame_id='toto_map',poses=[pose,nominal]),expected_session='S')
        self.assertTrue(nominal_check['path_geometry_clear'], nominal_check)
        # Isolate exact polygon sweep from the more conservative circular
        # raw point validator. The nominal path is clear, the 75ms hold is not.
        validator = Mock()
        validator.ingest.return_value = {'synthetic_route_found':True}
        with patch.object(self.control, '_validator', return_value=validator):
            out = self.control.ingest(frame)
        self.assertIn('Proposed model sweep', out['fault'])
        self.assertNoActuation(out)

    def test_full_hold_distance_not_just_nominal_step_consumes_budget(self):
        self.control = ShadowRouteController(clock=self.clock, expected_boot=BOOT,
            expected_session='S',tof_identities=IDS,wheel_separation_m=.3,
            route_budget_m=.02)
        self.load()
        # Isolate the budget boundary with an already-consumed model distance;
        # separate replay tests verify observed accounting cannot be reset.
        with patch.object(self.control, '_distance', .0195):
            out = self.control.ingest(self.next_frame())
        self.assertIn('Command hold exceeds', out['fault'])
        self.assertNoActuation(out)

    def test_pose_source_age_not_freshened_by_new_envelope(self):
        self.load()
        out = self.control.ingest(self.next_frame(pose_observed_at=9.9))
        self.assertIn('time stale', out['fault'])
        self.assertNoActuation(out)

    def test_pose_cannot_predate_previous_completed_command(self):
        self.load()
        self.control.ingest(self.next_frame())
        out = self.control.ingest(self.next_frame(pose_observed_at=self.control._candidate_at-.001))
        self.assertIn('predates previous', out['fault'])
        self.assertNoActuation(out)

    def test_processing_cannot_renew_an_expired_previous_command(self):
        self.load()
        self.control.ingest(self.next_frame())
        self.clock.value = self.control._deadline-.005
        self.raw.update(sequence=3, captured_at=self.clock.value,
                        pose_observed_at=self.clock.value)
        from navigation_path_guard import check_path
        def delayed(*args, **kwargs):
            result = check_path(*args, **kwargs)
            self.clock.value += .004
            return result
        with patch('shadow_route_control.check_path', delayed):
            out = self.control.ingest(self.raw)
        self.assertIn('Previous command expired during processing', out['fault'])
        self.assertNoActuation(out)
        self.assertIsNone(out['candidate'])

    def test_processing_carry_consumes_budget_and_is_swept(self):
        self.load()
        first = self.control.ingest(self.next_frame())
        self.assertAlmostEqual(first['candidate']['linear_m_s'], .008)
        # New 75ms hold consumes .0012m, with .0002m of old-command carry.
        # Only the combined future bound exceeds this remaining budget.
        with patch.object(self.control, '_distance', self.control._budget-.0013):
            out = self.control.ingest(self.next_frame())
        self.assertIn('Command hold exceeds', out['fault'])
        self.assertNoActuation(out)

        self.setUp(); self.load()
        self.control.ingest(self.next_frame())
        from navigation_path_guard import check_path
        with patch('shadow_route_control.check_path', wraps=check_path) as guard:
            out = self.control.ingest(self.next_frame())
        self.assertIsNone(out['fault'], out)
        poses = guard.call_args.args[2]['poses']
        self.assertEqual(len(poses), 3)
        self.assertAlmostEqual(poses[1][0]-poses[0][0], .008*.025)
        self.assertAlmostEqual(poses[2][0]-poses[1][0], .016*.075)
        self.assertEqual(poses[1], out['processing_carry_pose'])

    def test_replay_identity_fault_disconnect_and_malformed_inputs(self):
        for changes in ({'sequence':1}, {'sequence':True}, {'boot':'other'},
                        {'session':'other'}, {'disconnected':True},
                        {'persistent_fault':True}, {'persistent_fault':'false'},
                        {'start':(.5,.35,0.)}, {'start':(.35,.35,.2)},
                        {'start':(10**1000,.35,0.)}, {'pose_observed_at':float('nan')},
                        {'goal':(.37,.35,0.)}, {'footprint':[]}):
            with self.subTest(changes=changes):
                self.setUp()
                self.load()
                out = self.control.ingest(self.next_frame(**changes))
                self.assertNoActuation(out)
                self.assertIsNotNone(out['fault'])
                self.assertIsNone(out['candidate'])

    def test_model_budget_and_step_bound_cannot_reset(self):
        for budget in (0., .009, 1.525, True):
            with self.subTest(budget=budget):
                if budget in (1.525, True):
                    with self.assertRaises(ValueError):
                        ShadowRouteController(clock=self.clock, expected_boot=BOOT,
                            expected_session='S', tof_identities=IDS,
                            wheel_separation_m=.3, route_budget_m=budget)
                else:
                    control = ShadowRouteController(clock=self.clock, expected_boot=BOOT,
                        expected_session='S', tof_identities=IDS,
                        wheel_separation_m=.3, route_budget_m=budget)
                    out = control.ingest(self.raw)
                    self.assertIsNotNone(out['fault'])
                    self.assertNoActuation(out)
        self.load()
        with patch('shadow_route_control.MAX_CONTROL_STEPS', 1):
            out = self.control.ingest(self.next_frame())
        self.assertIn('bound exhausted', out['fault'])
        self.assertEqual(self.control.ingest(self.next_frame())['fault'], out['fault'])

    def test_observed_model_travel_counts_even_when_input_claims_reset(self):
        self.control = ShadowRouteController(clock=self.clock, expected_boot=BOOT,
            expected_session='S', tof_identities=IDS, wheel_separation_m=.3,
            route_budget_m=.02)
        self.load()
        previous = 0.
        for index in range(10):
            pose = (.3525 if index % 2 == 0 else .35, .35, 0.)
            out = self.control.ingest(self.next_frame(pose, used_distance_m=0.))
            self.assertNoActuation(out)
            self.assertGreaterEqual(out['model_observed_distance_m'], previous)
            previous = out['model_observed_distance_m']
            if out['fault']:
                break
        self.assertIn('budget', out['fault'])
        self.assertGreater(out['model_observed_distance_m'], .01)
        self.assertLessEqual(out['model_observed_distance_m'], .02)

    def test_backward_clock_and_processing_overrun_stop(self):
        self.load()
        self.clock.value = 9.
        self.assertIsNotNone(self.control.tick()['fault'])
        self.setUp()
        original = self.control._validator
        class SlowValidator:
            def ingest(inner, raw):
                result = original(.1).ingest(raw)
                self.clock.value += .06
                return result
        with patch.object(self.control, '_validator', return_value=SlowValidator()):
            out = self.control.ingest(self.raw)
        self.assertIn('Processing exhausted', out['fault'])
        self.assertNoActuation(out)

    def test_every_source_ages_through_sweeps_and_candidate_lifetime(self):
        from navigation_path_guard import check_path
        for source in ('grid', 'scan', 'tof', 'depth_source', 'depth_receipt'):
            with self.subTest(source=source):
                self.setUp()
                self.load()
                frame = self.next_frame()
                if source == 'grid': frame['grid']['age_s'] = 2.945
                elif source == 'scan': frame['sensors']['scan']['age_s'] = .445
                elif source == 'tof': frame['sensors']['tof'][0]['age_s'] = .945
                elif source == 'depth_source': frame['depth']['source_age_s'] = .445
                else: frame['depth']['receipt_age_s'] = .445
                def delayed(*args, **kwargs):
                    result = check_path(*args, **kwargs)
                    self.clock.value += .004
                    return result
                with patch('shadow_route_control.check_path', side_effect=delayed):
                    out = self.control.ingest(frame)
                self.assertIn('Source evidence expires', out['fault'])
                self.assertIsNone(out['candidate'])
                self.assertNoActuation(out)

    def test_backend_requires_explicit_supported_name(self):
        for backend in (None, True, 'auto', [], 1):
            with self.subTest(backend=backend), self.assertRaises(ValueError):
                ShadowRouteController(clock=self.clock, expected_boot=BOOT,
                    expected_session='S', tof_identities=IDS, wheel_separation_m=.3,
                    depth_backend=backend)

    def test_fast_backend_matches_reference_control_and_fault_outputs(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest('Explicit optional NumPy backend unavailable')
        fast = ShadowRouteController(clock=self.clock, expected_boot=BOOT,
            expected_session='S', tof_identities=IDS, wheel_separation_m=.3,
            depth_backend='numpy')
        for _ in range(3):
            reference = self.control.ingest(self.raw)
            self.assertEqual(fast.ingest(self.raw), reference)
            pose = (reference['candidate']['predicted_pose'] if reference['candidate']
                    else self.raw['start'])
            self.next_frame(pose)
        self.raw['depth']['data'] = bytes(len(self.raw['depth']['data']))
        self.assertEqual(fast.ingest(self.raw), self.control.ingest(self.raw))


if __name__ == '__main__':
    unittest.main()
