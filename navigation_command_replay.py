"""Disconnected route-controller/command-gate integration, not a hardware owner.

This module has NO transport, output callback, device access or live arm API.
The sole sink stores bounded model intents and always returns zero actuator
outputs. Explicit synthetic SafetySnapshot fixtures are required to exercise
accepted commands; shadow sensor results never manufacture qualifications.
Instances are single-threaded, single-session, terminal on stop/fault/completion.
"""
from collections import deque
from dataclasses import asdict

from navigation_command_gate import (NavigationCommandGate, NavigationCommand,
    ACTIVE, ARMED, FAULT, finite, identity, MAX_LINEAR, MAX_ANGULAR)
from navigation_kinematics import MAX_WHEEL_SPEED, propose_step
from shadow_route_control import ShadowRouteController, COMMAND_HORIZON_S

MODEL_LEASE_S = .5
HISTORY_LIMIT = 256


class ReplayCommandArbiter:
    """One pinned model owner; accepted intentions never become actual output."""
    def __init__(self, *, clock, session, wheel_separation_m):
        if not callable(clock) or not identity(session):
            raise ValueError('Explicit model clock and session required')
        propose_step((0, 0, 0), (0, 0, 0), dt_s=.05,
                     wheel_separation_m=wheel_separation_m)
        self._gate = NavigationCommandGate(clock=clock)
        self._session, self._separation = session, wheel_separation_m
        self._authority = 'disconnected-route-replay'
        self._steps = -1
        self._begun = self._closed = False
        self._history = deque(maxlen=HISTORY_LIMIT)
        self._records = 0

    @property
    def status(self):
        return dict(self._gate.status, model_only=True, closed=self._closed,
                    sink_record_count=self._records, retained_records=len(self._history))

    def _emit(self, intent):
        self._records += 1
        # Only immutable scalar tuples are retained. No user-supplied callbacks.
        self._history.append((intent.action, intent.state,
                              intent.linear_velocity, intent.angular_velocity))
        if intent.state == FAULT:
            self._closed = True
        return dict(model_only=True, motion_authorized=False,
                    physical_stop_confirmed=False, decision='STOP',
                    actuator_command=dict(left_m_s=0., right_m_s=0.),
                    model_intent=asdict(intent), gate_status=self.status,
                    model_wheels=dict(
                        left_m_s=intent.linear_velocity-intent.angular_velocity*self._separation/2,
                        right_m_s=intent.linear_velocity+intent.angular_velocity*self._separation/2))

    def begin_model_session(self, safety):
        if self._begun or self._closed:
            return self.stop('Model session cannot restart')
        self._begun = True
        return self._emit(self._gate.arm(self._authority, self._session, MODEL_LEASE_S, safety))

    def stop(self, reason='Explicit replay STOP'):
        self._closed = True
        return self._emit(self._gate.stop(reason))

    def tick(self, safety):
        return self._emit(self._gate.tick(safety))

    def submit(self, result, safety):
        try:
            if self._closed or self._gate.state not in (ARMED, ACTIVE):
                raise ValueError('Model session is not accepting candidates')
            if (type(result) is not dict or result.get('decision') != 'STOP' or
                    result.get('stop') is not True or result.get('model_only') is not True or
                    result.get('motion_authorized') is not False or
                    result.get('navigation_qualified') is not False or
                    result.get('physical_stop_confirmed') is not False):
                raise ValueError('Invalid disconnected controller contract')
            actual = result.get('actuator_command')
            if (type(actual) is not dict or set(actual) != {'left_m_s', 'right_m_s'} or
                    any(not finite(v) or v != 0 for v in actual.values())):
                raise ValueError('Nonzero or invalid actual actuator output')
            if result.get('fault') is not None:
                raise ValueError('Controller fault: ' + str(result['fault'])[:100])
            steps = result.get('steps')
            if type(steps) is not int or not self._steps < steps <= 2048:
                raise ValueError('Replayed or invalid controller frame')
            self._steps = steps
            if (type(result.get('goal_reached')) is not bool or
                    result.get('route_ready') is not True):
                raise ValueError('Route readiness missing')
            proposal = result.get('candidate')
            if result['goal_reached']:
                if proposal is not None:
                    raise ValueError('Completed route supplied a candidate')
                # Check live fault/expiry BEFORE clean completion can disarm.
                live = self._gate.tick(safety)
                if live.state == FAULT:
                    return self._emit(live)
                self._closed = True
                return self._emit(self._gate.disarm())
            if proposal is None:
                if self._gate.state == ACTIVE:
                    raise ValueError('Active route supplied no replacement candidate')
                return self._emit(self._gate.tick(safety))
            if (type(proposal) is not dict or proposal.get('model_only') is not True or
                    proposal.get('motion_authorized') is not False or
                    proposal.get('mode') not in ('rotate', 'translate', 'settle')):
                raise ValueError('Invalid model candidate')
            values = [proposal.get(k) for k in
                      ('linear_m_s', 'angular_rad_s', 'left_m_s', 'right_m_s')]
            if not all(finite(v) for v in values):
                raise ValueError('Nonfinite model candidate')
            v, w, left, right = values
            if (abs(v) > MAX_LINEAR or abs(w) > MAX_ANGULAR or
                    max(abs(left), abs(right)) > MAX_WHEEL_SPEED or (v != 0 and w != 0) or
                    abs(left-(v-w*self._separation/2)) > 1e-12 or
                    abs(right-(v+w*self._separation/2)) > 1e-12):
                raise ValueError('Candidate speed, phase or wheel mixing invalid')
            mode = proposal['mode']
            if ((mode == 'translate' and (v < 0 or w != 0)) or
                    (mode == 'rotate' and v != 0) or
                    (mode == 'settle' and (v != 0 or w != 0))):
                raise ValueError('Candidate does not match its profiled phase')
            issued, expires = result.get('candidate_issued_at'), result.get('candidate_expires_at')
            horizon = result.get('guarded_horizon_s')
            if (not all(finite(n) for n in (issued, expires, horizon)) or
                    not 0 < horizon <= COMMAND_HORIZON_S or
                    expires > issued+horizon):
                raise ValueError('Command exceeds its collision-checked hold window')
            # A renewal cannot revive a dead command or refresh its old deadline.
            live = self._gate.renew(self._authority, self._session, MODEL_LEASE_S, safety)
            if live.state == FAULT:
                return self._emit(live)
            command = NavigationCommand(self._authority, self._session, steps,
                issued, expires, v, w)
            return self._emit(self._gate.submit(command, safety))
        except Exception as error:
            return self.stop(str(error)[:160] or 'Replay arbitration failed')


class ArbitratedShadowReplay:
    """Raw sensor replay through profiled route control and disconnected gate."""
    def __init__(self, *, clock, expected_boot, expected_session, tof_identities,
                 wheel_separation_m, route_budget_m=1.524, depth_backend='python'):
        self._control = ShadowRouteController(clock=clock, expected_boot=expected_boot,
            expected_session=expected_session, tof_identities=tof_identities,
            wheel_separation_m=wheel_separation_m, route_budget_m=route_budget_m,
            depth_backend=depth_backend)
        self._arbiter = ReplayCommandArbiter(clock=clock, session=expected_session,
                                            wheel_separation_m=wheel_separation_m)
        self._completed = False

    def begin_model_session(self, safety):
        return self._arbiter.begin_model_session(safety)

    def stop(self, reason='Explicit replay STOP'):
        self._control.stop(reason)
        return self._arbiter.stop(reason)

    def _combine(self, control, arbitration):
        if arbitration['model_intent']['state'] == FAULT:
            control = self._control.stop(arbitration['model_intent']['reason'])
        elif control['goal_reached'] and arbitration['model_intent']['state'] == 'DISARMED':
            self._completed = True
        return dict(control=control, arbitration=arbitration,
                    decision='STOP', motion_authorized=False, model_only=True,
                    physical_stop_confirmed=False,
                    actuator_command=dict(left_m_s=0., right_m_s=0.))

    def tick(self, safety):
        control = self._control.tick()
        arbitration = (self._arbiter.stop(control['fault']) if control['fault']
                       else self._arbiter.tick(safety))
        return self._combine(control, arbitration)

    def ingest(self, sample, safety):
        if self._completed:
            # Terminal completion is stable; extra sensor frames cannot turn a
            # successful route into a new command, restart, or spurious fault.
            return self.tick(safety)
        live = self._arbiter.tick(safety)
        if live['model_intent']['state'] == FAULT:
            return self._combine(self._control.tick(), live)
        control = self._control.ingest(sample)
        return self._combine(control, self._arbiter.submit(control, safety))
