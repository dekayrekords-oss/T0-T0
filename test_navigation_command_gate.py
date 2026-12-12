"""Device-free contract tests; synthetic state cannot authorize real motors."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from navigation_command_gate import (
    ACTIVE, ARMED, DISARMED, FAULT, NavigationCommand, NavigationCommandGate,
    SafetySnapshot,
)

_RawNavigationCommandGate = NavigationCommandGate
def NavigationCommandGate(*args, **kwargs):
    kwargs.setdefault('clock', _CLOCK)
    return _RawNavigationCommandGate(*args, **kwargs)


class FakeClock:
    def __init__(self, value=0.):
        self.value = value

    def __call__(self):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


_CLOCK = FakeClock()


def healthy(now=0., **changes):
    _CLOCK.value = now
    fields = dict(captured_at=now, navigation_valid=True,
                  localization_calibrated=True, lidar_clear=True,
                  power_volts=18., inhibit_latched=False,
                  motor_watchdog_stop_verified=True, current_provisional=False,
                  localization_observed_at=now, lidar_observed_at=now,
                  power_observed_at=now, watchdog_observed_at=now)
    fields.update(changes)
    return SafetySnapshot(**fields)


def command(now=.05, sequence=0, **changes):
    fields = dict(authority='planner', session='session-1', sequence=sequence,
                  issued_at=now, expires_at=now+.05,
                  linear_velocity=.009, angular_velocity=.04)
    fields.update(changes)
    return NavigationCommand(**fields)


class GateTests(unittest.TestCase):
    def armed(self, ttl=1., now=0., session='session-1'):
        gate = NavigationCommandGate(clock=_CLOCK)
        result = gate.arm('planner', session, ttl, healthy(now))
        self.assertEqual(result.state, ARMED)
        self.assertZero(result)
        return gate

    def active(self, ttl=1.):
        gate = self.armed(ttl=ttl)
        result = gate.submit(command(), healthy(.05))
        self.assertTrue(result.accepted)
        self.assertEqual(result.state, ACTIVE)
        self.assertEqual(result.action, 'drive')
        self.assertEqual((result.linear_velocity, result.angular_velocity), (.009, .04))
        self.assertFalse(result.physical_stop_confirmed)
        return gate

    def assertZero(self, result, fault=False):
        self.assertEqual(result.action, 'zero')
        self.assertFalse(result.accepted)
        self.assertEqual((result.linear_velocity, result.angular_velocity), (0., 0.))
        self.assertFalse(result.physical_stop_confirmed)
        if fault:
            self.assertEqual(result.state, FAULT)

    def test_nonzero_accept_hold_then_exact_deadline_zero_and_latch(self):
        gate = self.active()
        held = gate.tick(healthy(.08))
        self.assertEqual(held.action, 'hold')
        self.assertFalse(held.accepted)
        self.assertEqual((held.linear_velocity, held.angular_velocity), (.009, .04))
        self.assertZero(gate.tick(healthy(.1)), fault=True)
        self.assertIn('deadline', gate.status['inhibit_reason'])
        self.assertZero(gate.tick(healthy(.11)), fault=True)

    def test_expired_command_cannot_be_resurrected_by_submit_or_renew(self):
        for method in ('submit', 'renew'):
            with self.subTest(method=method):
                gate = self.active()
                if method == 'submit':
                    result = gate.submit(command(.1, 1), healthy(.1))
                else:
                    result = gate.renew('planner', 'session-1', 1., healthy(.1))
                self.assertZero(result, fault=True)
                self.assertIn('deadline', result.reason)

    def test_renew_does_not_extend_command_lifetime(self):
        gate = self.active()
        renewed = gate.renew('planner', 'session-1', 1., healthy(.08))
        self.assertEqual(renewed.action, 'hold')
        self.assertEqual(gate.status['command_deadline'], .1)
        self.assertAlmostEqual(gate.status['lease_expiry'], 1.08)
        self.assertZero(gate.tick(healthy(.1)), fault=True)

    def test_expired_lease_cannot_be_resurrected(self):
        for method in ('tick', 'submit', 'renew'):
            with self.subTest(method=method):
                gate = self.armed(ttl=.04)
                if method == 'tick':
                    result = gate.tick(healthy(.04))
                elif method == 'submit':
                    result = gate.submit(command(.04), healthy(.04))
                else:
                    result = gate.renew('planner', 'session-1', 1., healthy(.04))
                self.assertZero(result, fault=True)
                self.assertEqual(result.reason, 'Lease expired')

    def test_renew_requires_owner_and_bounded_ttl(self):
        for changes in (dict(authority='other'), dict(session='other'),
                        dict(lease_ttl=True), dict(lease_ttl=0.),
                        dict(lease_ttl=1.001), dict(lease_ttl=float('inf'))):
            with self.subTest(changes=changes):
                gate = self.active()
                fields = dict(authority='planner', session='session-1', lease_ttl=1.)
                fields.update(changes)
                self.assertZero(gate.renew(**fields, safety=healthy(.07)), fault=True)

    def test_tick_does_not_reset_slew_elapsed_time(self):
        gate = self.armed()
        self.assertZero(gate.tick(healthy(.04)))
        self.assertTrue(gate.submit(command(), healthy(.05)).accepted)
        gate = self.armed()
        self.assertZero(gate.submit(command(.001), healthy(.001)), fault=True)

    def test_updated_setpoint_slew_uses_previous_acceptance_not_last_tick(self):
        gate = self.active()
        gate.tick(healthy(.07))
        result = gate.submit(command(.08, 1, linear_velocity=.014,
                                     angular_velocity=.06), healthy(.08))
        self.assertTrue(result.accepted)
        result = gate.submit(command(.081, 2, linear_velocity=.04),
                             healthy(.081))
        self.assertZero(result, fault=True)
        self.assertIn('acceleration', result.reason)

    def test_each_live_safety_failure_forces_zero_and_latches(self):
        changes = (dict(navigation_valid=False), dict(localization_calibrated=False),
                   dict(lidar_clear=False), dict(power_volts=17.3),
                   dict(inhibit_latched=True), dict(motor_watchdog_stop_verified=False),
                   dict(current_provisional=True))
        for change in changes:
            with self.subTest(change=change):
                gate = self.active()
                self.assertZero(gate.tick(healthy(.07, **change)), fault=True)
                self.assertZero(gate.tick(healthy(.08)), fault=True)

    def test_each_source_age_is_checked_even_with_fresh_assembly_time(self):
        for field in ('captured_at', 'localization_observed_at', 'lidar_observed_at',
                      'power_observed_at', 'watchdog_observed_at'):
            for stamp in (None, True, float('nan'), float('inf'), -.1, .21, .09):
                with self.subTest(field=field, stamp=stamp):
                    gate = NavigationCommandGate()
                    self.assertZero(gate.arm('planner', 'session-1', 1.,
                                             healthy(.2, **{field: stamp})), fault=True)

    def test_observation_newer_than_assembled_snapshot_is_rejected(self):
        gate = NavigationCommandGate()
        snapshot = healthy(.05, captured_at=.04)
        _CLOCK.value = .05
        self.assertZero(gate.arm('planner', 'session-1', 1., snapshot), fault=True)
        self.assertIn('newer than assembled', gate.status['inhibit_reason'])

    def test_safety_flags_require_exact_booleans(self):
        for field in ('navigation_valid', 'localization_calibrated', 'lidar_clear',
                      'inhibit_latched', 'motor_watchdog_stop_verified',
                      'current_provisional'):
            for value in (None, 0, 1, 'true'):
                with self.subTest(field=field, value=value):
                    gate = NavigationCommandGate()
                    self.assertZero(gate.arm('planner', 'session-1', 1.,
                                             healthy(**{field: value})), fault=True)

    def test_power_bounds_and_current_robot_conditions_refuse_arm(self):
        for value in (True, None, float('nan'), float('inf'), 17.3, 0., 23.501):
            with self.subTest(volts=value):
                gate = NavigationCommandGate()
                self.assertZero(gate.arm('planner', 'session-1', 1.,
                                         healthy(power_volts=value)), fault=True)
        for change in (dict(current_provisional=True), dict(navigation_valid=False),
                       dict(motor_watchdog_stop_verified=False)):
            gate = NavigationCommandGate()
            self.assertZero(gate.arm('planner', 'session-1', 1.,
                                     healthy(**change)), fault=True)
        # Dataclass defaults are deliberately not navigation authorization.
        unsafe_defaults = SafetySnapshot(0., True, True, True, 18., False, True)
        self.assertZero(NavigationCommandGate().arm('planner', 'session-1', 1.,
                                                    unsafe_defaults), fault=True)

    def test_invalid_command_and_exact_sequence_contract(self):
        for bad in (None, {}, replace(command(), authority='other'),
                    replace(command(), session='other'),
                    replace(command(), sequence=True),
                    replace(command(), sequence=-1),
                    replace(command(), sequence=2**63)):
            with self.subTest(bad=bad):
                self.assertZero(self.armed().submit(bad, healthy(.05)), fault=True)
        for seq in (0, -1):
            gate = self.active()
            self.assertZero(gate.submit(command(.07, seq), healthy(.07)), fault=True)

    def test_command_numeric_fields_must_be_finite_exact_numbers(self):
        for field in ('issued_at', 'expires_at', 'linear_velocity', 'angular_velocity'):
            for value in (True, None, float('nan'), float('inf'), 10**1000):
                with self.subTest(field=field, value_type=type(value).__name__):
                    self.assertZero(self.armed().submit(
                        replace(command(), **{field: value}), healthy(.05)), fault=True)

    def test_future_prelease_backward_and_expired_commands_refused(self):
        for change in (dict(issued_at=.051), dict(issued_at=-.001),
                       dict(expires_at=.05), dict(expires_at=.04),
                       dict(expires_at=.151)):
            with self.subTest(change=change):
                self.assertZero(self.armed().submit(command(**change),
                                                     healthy(.05)), fault=True)
        gate = self.active()
        self.assertZero(gate.submit(command(.07, 1, issued_at=.04),
                                    healthy(.07)), fault=True)

    def test_velocity_limits_are_rejections_not_clamps(self):
        for field, values in (('linear_velocity', (.05001, -.05001)),
                              ('angular_velocity', (.30001, -.30001))):
            for value in values:
                with self.subTest(field=field, value=value):
                    result = self.armed().submit(command(**{field: value}),
                                                 healthy(.05))
                    self.assertZero(result, fault=True)
                    self.assertIn('Velocity', result.reason)

    def test_invalid_extreme_and_backward_owner_clocks_zero(self):
        for stamp in (True, float('nan'), float('inf'), -.1, 1e30, 10**1000,
                      RuntimeError('Synthetic active clock failure')):
            with self.subTest(stamp_type=type(stamp).__name__):
                gate = self.active()
                snapshot = healthy(.05)
                _CLOCK.value = stamp
                result = gate.tick(snapshot)
                self.assertZero(result, fault=True)
                self.assertEqual(result.reason, 'Invalid or backward owner clock')
        for method in ('tick', 'submit', 'renew', 'disarm'):
            gate = self.active()
            if method == 'tick':
                result = gate.tick(healthy(.04))
            elif method == 'submit':
                result = gate.submit(command(.04, 1), healthy(.04))
            elif method == 'renew':
                result = gate.renew('planner', 'session-1', 1., healthy(.04))
            else:
                _CLOCK.value = .04
                result = gate.disarm()
            self.assertZero(result, fault=True)
        def failing_clock():
            raise RuntimeError('Synthetic clock failure')
        gate = NavigationCommandGate(clock=failing_clock)
        self.assertZero(gate.arm('planner', 'session-1', 1., healthy()), fault=True)

    def test_stop_disarm_and_healthy_new_session_cannot_clear_fault(self):
        gate = self.active()
        self.assertZero(gate.stop(), fault=True)
        self.assertZero(gate.disarm(), fault=True)
        self.assertZero(gate.arm('planner', 'session-1', 1., healthy(.07)), fault=True)
        self.assertZero(gate.arm('planner', 'session-2', 1.,
                                 healthy(.08, lidar_clear=False)), fault=True)
        self.assertZero(gate.arm('planner', 'session-2', 1., healthy(.09)), fault=True)

    def test_public_transitions_reject_now_keyword_and_clock_cannot_be_forged(self):
        gate = self.armed()
        with self.assertRaises(TypeError):
            gate.tick(healthy(.01), now=.01)
        with self.assertRaises(TypeError):
            gate.submit(command(), healthy(.01), now=.01)
        with self.assertRaises(TypeError):
            gate.renew('planner', 'session-1', 1., healthy(.01), now=.01)
        with self.assertRaises(TypeError):
            gate.arm('planner', 'other', 1., healthy(.01), now=.01)
        with self.assertRaises(TypeError):
            gate.disarm(now=.01)

        gate = self.active()
        snapshot = healthy(.01)
        _CLOCK.value = .2
        forged = command(.05, 99)
        result = gate.submit(forged, snapshot)
        self.assertZero(result, fault=True)
        self.assertEqual(result.reason, 'Command deadline expired')

    def test_identity_comparison_impostors_and_dataclass_subclasses_refused(self):
        class EqualToAnything:
            def __eq__(self, other):
                return True
        class DerivedCommand(NavigationCommand):
            pass
        class DerivedSnapshot(SafetySnapshot):
            pass
        for field in ('authority', 'session'):
            gate = self.active()
            self.assertZero(gate.submit(command(.07, 1, **{field: EqualToAnything()}),
                                        healthy(.07)), fault=True)
            gate = self.active()
            fields = dict(authority='planner', session='session-1', lease_ttl=1.)
            fields[field] = EqualToAnything()
            self.assertZero(gate.renew(**fields, safety=healthy(.07)), fault=True)
        gate = self.armed()
        derived = DerivedCommand(**vars(command()))
        self.assertZero(gate.submit(derived, healthy(.05)), fault=True)
        derived = DerivedSnapshot(**vars(healthy()))
        self.assertZero(NavigationCommandGate().arm('planner', 'session-1', 1.,
                                                    derived), fault=True)

    def test_session_history_is_bounded_without_eviction_or_replay(self):
        with patch('navigation_command_gate.MAX_SESSION_HISTORY', 2):
            gate = self.armed(session='one')
            _CLOCK.value = .01
            self.assertZero(gate.disarm())
            self.assertEqual(gate.arm('planner', 'two', 1., healthy(.02)).state, ARMED)
            _CLOCK.value = .03
            self.assertZero(gate.disarm())
            self.assertZero(gate.arm('planner', 'three', 1., healthy(.04)), fault=True)
            self.assertIn('exhausted', gate.status['inhibit_reason'])
            self.assertZero(gate.arm('planner', 'one', 1., healthy(.05)), fault=True)
            self.assertEqual(len(gate._sessions), 2)

    def test_clean_disarm_does_not_allow_old_session_replay(self):
        gate = self.armed()
        _CLOCK.value = .01
        self.assertZero(gate.disarm())
        result = gate.arm('planner', 'session-1', 1., healthy(.02))
        self.assertZero(result, fault=True)
        self.assertEqual(result.reason, 'Session already used')

    def test_fault_releases_live_lease_and_preserves_first_reason(self):
        gate = self.active()
        stopped = gate.stop('Operator STOP')
        gate.stop('Later fault')
        self.assertEqual(stopped.reason, 'Operator STOP')
        status = gate.status
        for key in ('authority', 'session', 'lease_expiry', 'command_deadline'):
            self.assertIsNone(status[key])
        self.assertEqual(status['inhibit_reason'], 'Operator STOP')
        self.assertFalse(status['physical_stop_confirmed'])

    def test_lease_caps_live_command_deadline(self):
        gate = self.active(ttl=.08)
        self.assertEqual(gate.status['command_deadline'], .08)
        self.assertZero(gate.tick(healthy(.08)), fault=True)

    def test_invalid_identity_lifetime_and_second_arm_refuse(self):
        for authority, session in (('', 's'), ('p', ''), ('p', 'space name'),
                                   ('p', 's'*65), (True, 's'), ('p', 'ünicode')):
            gate = NavigationCommandGate()
            self.assertZero(gate.arm(authority, session, 1., healthy()), fault=True)
        for ttl in (True, 0., -1., 1.001, float('inf'), 10**1000):
            gate = NavigationCommandGate()
            self.assertZero(gate.arm('planner', 'session-1', ttl, healthy()), fault=True)
        gate = self.active()
        self.assertZero(gate.arm('other', 'other', 1., healthy(.07)), fault=True)

    def test_disarmed_gate_never_holds_and_status_cannot_mutate_it(self):
        gate = NavigationCommandGate()
        self.assertEqual(gate.state, DISARMED)
        self.assertZero(gate.tick(healthy()))
        gate.status['state'] = ACTIVE
        self.assertEqual(gate.state, DISARMED)
        self.assertZero(gate.submit(command(0.), healthy()), fault=True)


if __name__ == '__main__':
    unittest.main()
