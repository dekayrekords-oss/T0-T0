"""Hardware-free backend tests; every healthy input is SYNTHETIC."""
import ast
import inspect
from pathlib import Path
import unittest
from unittest.mock import patch
import navigation_motor_shadow as module
from navigation_motor_shadow import MotorShadowBackend, HISTORY_LIMIT

ZERO = bytes((145, 0, 0, 0, 0))


class MotorShadowTests(unittest.TestCase):
    def setUp(self):
        self.backend = MotorShadowBackend(session='model-session')

    def candidate(self, sequence=0, issued=1., **changes):
        value = dict(session='model-session', sequence=sequence, issued_at=issued,
                     deadline=issued+.075, left_m_s=.0109, right_m_s=.0209)
        value.update(changes)
        return value

    def invariant(self, out):
        self.assertTrue(out['model_only'])
        self.assertFalse(out['motion_authorized'])
        self.assertFalse(out['hardware_actuator_connected'])
        self.assertEqual(out['actual_output'], {'left_m_s':0., 'right_m_s':0.})
        self.assertFalse(out['physical_stop_confirmed'])
        return out

    def submit(self, value=None, **event):
        event.setdefault('now', 1.)
        return self.invariant(self.backend.submit(
            self.candidate() if value is None else value, **event))

    def fault(self, out):
        self.invariant(out)
        self.assertFalse(out['accepted'])
        self.assertEqual(out['state'], 'FAULT')
        return out

    def frames(self):
        return [record['frame'] for record in self.backend.history]

    def test_frame_order_and_quantization_toward_zero(self):
        out = self.submit()
        self.assertTrue(out['accepted'])
        self.assertEqual(out['proposed_frame'], bytes((145,0,20,0,10)))
        self.assertTrue(out['simulated_write']['success'])
        self.invariant(self.backend.status)

    def test_negative_and_submillimetre_speeds_do_not_round_up(self):
        out = self.submit(self.candidate(left_m_s=-.0009, right_m_s=-.0209))
        self.assertEqual(out['proposed_frame'], bytes((145,255,236,0,0)))

    def test_zero_quantized_candidate_is_settle_not_drive(self):
        out = self.submit(self.candidate(left_m_s=.0009, right_m_s=.0009))
        self.assertTrue(out['accepted'])
        self.assertEqual(out['proposed_frame'], ZERO)
        self.assertEqual(out['action'], 'settle')
        self.assertFalse(out['physical_stop_confirmed'])

    def test_straight_and_rotation_keep_quantized_symmetry(self):
        for speed in (.0009, .0011, .0089, .0499, .05):
            for sign in (1, -1):
                self.setUp()
                out = self.submit(self.candidate(left_m_s=speed, right_m_s=sign*speed))
                frame = out['proposed_frame']
                right = int.from_bytes(frame[1:3], 'big', signed=True)
                left = int.from_bytes(frame[3:5], 'big', signed=True)
                self.assertEqual(right, sign*left)
                self.assertLessEqual(abs(left)/1000, speed)

    def test_constructor_identity_and_history_bounds(self):
        for session in ('', 'x'*65, '../device', True, None):
            with self.subTest(session=session), self.assertRaises(ValueError):
                MotorShadowBackend(session=session)
        for limit in (0,-1,True,1.5,HISTORY_LIMIT+1,10**100):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                MotorShadowBackend(session='s', history_limit=limit)

    def test_invalid_sequences(self):
        for sequence in (True,-1,1.0,2049,float('nan')):
            self.setUp()
            self.fault(self.submit(self.candidate(sequence=sequence)))

    def test_wrong_session(self):
        self.fault(self.submit(self.candidate(session='different')))

    def test_duplicate_and_backward_sequence_latch(self):
        for sequence in (1,0):
            self.setUp(); self.submit(self.candidate(sequence=1))
            self.fault(self.submit(self.candidate(sequence=sequence, issued=1.02), now=1.02))

    def test_invalid_numeric_fields(self):
        for field in ('issued_at','deadline','left_m_s','right_m_s'):
            for value in (True,None,'0',float('nan'),float('inf'),-float('inf'),10**1000):
                self.setUp()
                with self.subTest(field=field, value=repr(value)[:20]):
                    self.fault(self.submit(self.candidate(**{field:value})))

    def test_missing_and_extra_candidate_fields(self):
        for field in self.candidate():
            self.setUp(); value = self.candidate(); del value[field]
            self.fault(self.submit(value))
        self.setUp(); self.fault(self.submit(self.candidate(extra='untrusted')))

    def test_overspeed_is_not_clamped(self):
        for field in ('left_m_s','right_m_s'):
            for speed in (-.05001,.05001):
                self.setUp(); self.fault(self.submit(self.candidate(**{field:speed})))

    def test_future_stale_and_excess_horizon(self):
        for changes in ({'issued_at':1.001},{'deadline':1.},{'deadline':1.076},{'issued_at':-.1}):
            self.setUp(); self.fault(self.submit(self.candidate(**changes)))

    def test_exact_expiry_before_write(self):
        value = self.candidate()
        out = self.fault(self.submit(value, now=value['deadline']))
        self.assertTrue(out['simulated_zero_write_attempted']); self.assertTrue(out['simulated_zero_write_succeeded'])
        self.assertEqual(self.frames(), [ZERO])

    def test_tick_expires_active_command(self):
        value = self.candidate(); self.submit(value)
        self.assertNotEqual(self.invariant(self.backend.tick(now=1.02))['state'], 'FAULT')
        self.assertTrue(self.fault(self.backend.tick(now=value['deadline']))['simulated_zero_write_succeeded'])

    def test_replacement_cannot_revive_expired_command(self):
        value = self.candidate(); self.submit(value)
        self.fault(self.submit(self.candidate(sequence=1, issued=value['deadline']), now=value['deadline']))
        self.assertEqual(len([frame for frame in self.frames() if frame != ZERO]), 1)

    def test_backward_clock_tick_and_submit(self):
        for action in ('tick','submit'):
            self.setUp(); self.submit()
            out = (self.backend.tick(now=.99) if action == 'tick' else
                   self.backend.submit(self.candidate(sequence=1, issued=.99), now=.99))
            self.fault(out)

    def test_backward_issued_time(self):
        self.submit()
        self.fault(self.submit(self.candidate(sequence=1, issued=.999), now=1.02))

    def test_bad_or_low_resolution_clock(self):
        for now in (True,-1.,float('nan'),float('inf'),10**1000,2.**50):
            self.setUp(); self.fault(self.backend.tick(now=now))

    def test_stop_ownership_and_fault_precedence(self):
        for control in ({'stop_requested':True},{'owner_present':False},{'upstream_fault':True}):
            for action in ('submit','tick'):
                self.setUp()
                out = self.submit(**control) if action == 'submit' else self.backend.tick(now=1., **control)
                self.fault(out)
                if control.get('owner_present') is False:
                    self.assertEqual(self.frames(), [])
                    self.assertFalse(out['simulated_zero_write_attempted'])
                    self.assertEqual(out['simulated_zero_write_blocked'], 'ownership_lost')
                else:
                    self.assertEqual(self.frames(), [ZERO])

    def test_control_flags_exact_booleans(self):
        for key in ('stop_requested','owner_present','upstream_fault','transport_fault'):
            for value in (0,1,None,'false'):
                self.setUp(); self.fault(self.submit(**{key:value}))

    def test_terminal_first_reason_and_no_zero_retries(self):
        self.submit(); first = self.fault(self.backend.stop('User STOP'))
        for out in (self.backend.tick(now=1.01), self.backend.stop('Different'),
                    self.backend.submit(self.candidate(sequence=1), now=1.02)):
            self.assertEqual(self.fault(out)['reason'], first['reason'])
        self.assertEqual(self.frames().count(ZERO), 1)

    def test_late_full_write_evidence_then_zero(self):
        out = self.fault(self.submit(write_elapsed=.08))
        self.assertTrue(out['simulated_zero_write_attempted']); self.assertTrue(out['simulated_zero_write_succeeded'])
        self.assertEqual(len(self.frames()), 2)
        self.assertNotEqual(self.frames()[0], ZERO); self.assertEqual(self.frames()[1], ZERO)
        self.assertTrue(self.backend.history[0]['write']['success'])

    def test_completion_time_is_next_clock_floor(self):
        self.submit(write_elapsed=.01); self.fault(self.backend.tick(now=1.005))

    def test_invalid_write_events(self):
        for event in ({'write_outcome':[]},{'write_outcome':True},{'write_outcome':'bad'},
                      {'write_elapsed':True},{'write_elapsed':-1.},
                      {'write_elapsed':float('nan')},{'write_elapsed':2.}):
            self.setUp(); self.fault(self.submit(**event))

    def test_unknown_partial_frame_prohibits_guessed_zero(self):
        for outcome in ('short','error','ambiguous'):
            self.setUp(); out = self.fault(self.submit(write_outcome=outcome))
            self.assertTrue(out['framing_unknown'])
            self.assertFalse(out['simulated_zero_write_attempted']); self.assertFalse(out['simulated_zero_write_succeeded'])
            self.assertNotIn(ZERO, self.frames()); self.fault(self.backend.stop())
            self.assertEqual(len(self.frames()), 1)

    def test_failed_zero_never_claims_stop_or_retries(self):
        for outcome in ('short','error','ambiguous'):
            self.setUp(); out = self.fault(self.backend.stop(zero_outcome=outcome))
            self.assertTrue(out['simulated_zero_write_attempted']); self.assertFalse(out['simulated_zero_write_succeeded'])
            self.assertTrue(out['framing_unknown']); self.fault(self.backend.tick(now=1.))
            self.assertEqual(self.frames(), [ZERO])

    def test_late_ambiguous_write_still_prohibits_zero(self):
        out = self.fault(self.submit(write_outcome='ambiguous', write_elapsed=.08))
        self.assertTrue(out['framing_unknown'])
        self.assertFalse(out['simulated_zero_write_attempted'])
        self.assertEqual(len(self.frames()), 1)

    def test_negative_issued_cannot_pass_near_clock_origin(self):
        self.fault(self.submit(self.candidate(issued=-.001), now=0.))

    def test_malformed_zero_event_never_invents_success(self):
        for value in (True, None, [], 'bogus'):
            for method in ('stop', 'tick', 'submit'):
                self.setUp()
                if method == 'stop': out = self.backend.stop(zero_outcome=value)
                elif method == 'tick': out = self.backend.tick(now=1., zero_outcome=value)
                else: out = self.submit(zero_outcome=value)
                self.fault(out)
                self.assertFalse(out['simulated_zero_write_attempted'])
                self.assertFalse(out['simulated_zero_write_succeeded'])
                self.assertEqual(self.frames(), [])

    def test_state_and_identity_have_no_public_reset(self):
        self.backend.stop()
        for field, value in (('state', 'ARMED'), ('session', 'new-session')):
            with self.assertRaises(AttributeError):
                setattr(self.backend, field, value)
        self.fault(self.backend.tick(now=1.))

    def test_stop_cannot_write_after_model_ownership_loss(self):
        self.submit()
        out = self.fault(self.backend.tick(now=1.01, stop_requested=True, owner_present=False))
        self.assertFalse(out['simulated_zero_write_attempted'])
        self.assertTrue(out['framing_unknown'])
        self.assertTrue(out['write_authority_lost'])
        self.assertNotIn(ZERO, self.frames())
        self.fault(self.backend.stop())
        self.assertEqual(len(self.frames()), 1)

    def test_unverified_ownership_cannot_claim_zero_attempt(self):
        for value in (1, None, 'yes'):
            self.setUp()
            out = self.fault(self.submit(owner_present=value))
            self.assertFalse(out['simulated_zero_write_attempted'])
            self.assertEqual(self.frames(), [])

    def test_incomplete_events_never_invent_exact_byte_counts(self):
        for outcome in ('short', 'error', 'ambiguous'):
            self.setUp()
            self.fault(self.submit(write_outcome=outcome))
            self.assertIsNone(self.backend.history[0]['write']['bytes_written'])
            self.setUp()
            self.fault(self.backend.stop(zero_outcome=outcome))
            self.assertIsNone(self.backend.history[0]['write']['bytes_written'])

    def test_transport_fault_preempts_upstream_stop_and_never_writes(self):
        for transport in (True, None, 0, 'false'):
            for action in ('tick', 'submit'):
                self.setUp(); self.submit()
                options = dict(now=1.01, transport_fault=transport,
                               upstream_fault=True, stop_requested=True)
                out = (self.backend.tick(**options) if action == 'tick' else
                       self.backend.submit(self.candidate(sequence=1, issued=1.01), **options))
                self.fault(out)
                self.assertTrue(out['framing_unknown'])
                self.assertFalse(out['simulated_zero_write_attempted'])
                self.assertEqual(out['simulated_zero_write_blocked'], 'framing_unknown')
                self.assertNotIn(ZERO, self.frames())

    def test_transport_fault_preempts_expired_or_late_command(self):
        for expired in (False, True):
            self.setUp(); self.submit()
            now = 1.075 if expired else 1.02
            out = self.fault(self.submit(self.candidate(sequence=1, issued=now),
                now=now, write_elapsed=.08, transport_fault=True))
            self.assertTrue(out['framing_unknown'])
            self.assertFalse(out['simulated_zero_write_attempted'])
            self.assertEqual(len(self.frames()), 1)

    def test_transport_and_owner_loss_never_guess_write(self):
        self.submit()
        out = self.fault(self.backend.tick(now=1.01, owner_present=False,
                                          transport_fault=True, stop_requested=True))
        self.assertTrue(out['framing_unknown'])
        self.assertTrue(out['write_authority_lost'])
        self.assertFalse(out['simulated_zero_write_attempted'])
        self.assertEqual(len(self.frames()), 1)

    def test_history_bounds_and_defensive_copy(self):
        self.backend = MotorShadowBackend(session='model-session', history_limit=3)
        for sequence in range(8):
            issued = 1.+sequence*.02
            self.assertTrue(self.submit(self.candidate(sequence=sequence, issued=issued), now=issued)['accepted'])
        self.assertEqual(len(self.backend.history), 3)
        snapshot = self.backend.history
        # Lists may be immutable, but nested write dictionaries must never alias.
        try:
            snapshot[0]['write']['success'] = False
        except TypeError:
            pass
        self.assertTrue(self.backend.history[0]['write']['success'])
        self.assertEqual(len(self.backend.history), 3)

    def test_mutation_cannot_change_deadline_or_evidence(self):
        value = self.candidate(); out = self.submit(value)
        value['deadline'] = 999.; out['simulated_write']['success'] = False
        self.assertTrue(self.backend.history[0]['write']['success'])
        self.fault(self.backend.tick(now=1.075))

    def test_no_device_or_writer_surface(self):
        imports = []
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if isinstance(node, ast.Import): imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom): imports.append(node.module)
        self.assertFalse(set(imports) & {'serial','socket','subprocess','os','rclpy',
                                       'commission_movement','oi_frame_transport'})
        with patch('builtins.open', side_effect=AssertionError('I/O forbidden')):
            self.submit(); self.invariant(self.backend.stop())

    def test_all_write_evidence_explicitly_simulated(self):
        out = self.submit()
        self.assertTrue(out['simulated_write']['simulated'])
        out = self.backend.stop()
        self.assertTrue(out['simulated_zero_write_attempted'])
        self.assertTrue(out['simulated_zero_write_succeeded'])
        self.assertNotIn('zero_write_succeeded', out)
        for record in self.backend.history:
            self.assertTrue(record['simulated'])
            self.assertTrue(record['write']['simulated'])

    def test_local_dependency_closure_has_no_device_imports(self):
        # Static regression guard, not OS sandboxing or third-party code audit.
        local = {'navigation_motor_shadow', 'navigation_command_gate',
                 'navigation_kinematics', 'navigation_path_guard', 'shadow_route_control',
                 'navigation_velocity_profile', 'shadow_navigation',
                 'bounded_route_planner', 'obstacle_evidence', 'kinect_depth_evidence'}
        trusted = {'math', 'types', 'dataclasses', 'time', 'collections',
                   'uuid', 'heapq', 'struct', 'numpy'}
        root = Path(__file__).resolve().parent
        pending, checked = ['navigation_motor_shadow'], set()
        while pending:
            name = pending.pop()
            if name in checked:
                continue
            checked.add(name)
            tree = ast.parse((root / (name + '.py')).read_text())
            for node in ast.walk(tree):
                imported = []
                if isinstance(node, ast.Import):
                    imported = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    self.assertEqual(node.level, 0)
                    imported = [node.module]
                for dependency in imported:
                    self.assertIn(dependency, local | trusted, (name, dependency))
                    if dependency in local:
                        pending.append(dependency)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, {'open', 'exec', 'eval', '__import__'}, name)
        self.assertEqual(checked, local)

    def test_accepted_replay_intent_reaches_only_model_frame(self):
        from navigation_command_replay import ReplayCommandArbiter
        from test_navigation_command_replay import Clock, synthetic_safety, result
        clock = Clock()
        arbiter = ReplayCommandArbiter(clock=clock, session='model-session', wheel_separation_m=.3)
        arbiter.begin_model_session(synthetic_safety(clock))
        clock.value += .05
        control = result(clock)
        arbitration = arbiter.submit(control, synthetic_safety(clock))
        self.assertTrue(arbitration['model_intent']['accepted'])
        model = self.candidate(sequence=control['steps'], issued=control['candidate_issued_at'],
            deadline=control['candidate_expires_at'], **arbitration['model_wheels'])
        out = self.submit(model, now=clock.value)
        self.assertTrue(out['accepted'])
        self.assertEqual(out['proposed_frame'], bytes((145,0,8,0,8)))
        self.assertEqual(arbitration['actuator_command'], {'left_m_s':0., 'right_m_s':0.})
        fault = arbiter.stop('Model source lost')
        self.fault(self.backend.stop(fault['model_intent']['reason']))
        self.assertEqual(self.frames()[-1], ZERO)

    def test_replay_and_backend_independently_expire_same_command(self):
        from navigation_command_replay import ReplayCommandArbiter
        from test_navigation_command_replay import Clock, synthetic_safety, result
        clock = Clock()
        arbiter = ReplayCommandArbiter(clock=clock, session='model-session', wheel_separation_m=.3)
        arbiter.begin_model_session(synthetic_safety(clock))
        clock.value += .05
        control = result(clock)
        arbitration = arbiter.submit(control, synthetic_safety(clock))
        self.assertTrue(arbitration['model_intent']['accepted'])
        self.submit(self.candidate(sequence=control['steps'], issued=control['candidate_issued_at'],
            deadline=control['candidate_expires_at'], **arbitration['model_wheels']), now=clock.value)
        clock.value = control['candidate_expires_at']
        self.assertEqual(arbiter.tick(synthetic_safety(clock))['model_intent']['state'], 'FAULT')
        self.fault(self.backend.tick(now=clock.value))


if __name__ == '__main__':
    unittest.main()
