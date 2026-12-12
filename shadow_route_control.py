"""Sensor replay -> route -> bounded differential-wheel candidates, NEVER drive.

All public outputs retain STOP and zero actuator values. Candidates are model
predictions only, with no transport, device owner, ROS publisher or arm API.
Each input must include fresh raw sensor/map evidence in ShadowNavigator's
schema, plus pose_observed_at. Model wheel separation is explicit, not accepted
calibration. Acceleration/braking are discrete MODEL predictions, not measured
robot dynamics or a physical stop.
"""
import math

from bounded_route_planner import MAX_ROUTE_M
from navigation_command_gate import MAX_LINEAR, MAX_ANGULAR
from navigation_kinematics import propose_step
from navigation_velocity_profile import propose_profiled_step
from navigation_path_guard import check_path
from shadow_navigation import ShadowNavigator, _num

MAX_CONTROL_STEPS = 2048
MAX_INPUT_AGE_S = .1
STEP_S = .05
COMMAND_HORIZON_S = .075  # renewal margin, all of it swept and source-age checked
PROCESSING_BOUND_S = MAX_INPUT_AGE_S - COMMAND_HORIZON_S


class ShadowRouteController:
    """One route, cumulative observed model travel, terminal faults, no reset.

    A fresh ShadowNavigator is used only as a raw-evidence validator for each
    frame. This enclosing controller retains sequence, identity, fault, travel
    and time bounds across all frames, so validator construction cannot erase
    history. No real persistent fault or consumed request is read or changed.
    """
    def __init__(self, *, clock, expected_boot, expected_session, tof_identities,
                 wheel_separation_m, route_budget_m=MAX_ROUTE_M, depth_backend='python'):
        # Validate the same identity and budget contract used by the planner.
        ShadowNavigator(clock=clock, expected_boot=expected_boot,
                        expected_session=expected_session, tof_identities=tof_identities,
                        route_budget_m=route_budget_m, depth_backend=depth_backend)
        if depth_backend == 'numpy':
            # Preload outside timed intake; never auto-install or silently
            # substitute a decoder that changes the control-loop timing.
            import numpy  # noqa: F401
        propose_step((0., 0., 0.), (0., 0., 0.), dt_s=STEP_S,
                     wheel_separation_m=wheel_separation_m)
        self._clock = clock
        self._boot, self._session = expected_boot, expected_session
        self._ids = dict(tof_identities)
        self._depth_backend = depth_backend
        self._separation, self._budget = wheel_separation_m, route_budget_m
        self._route = self._footprint = self._pose = None
        self._sequence = self._last_time = self._pose_stamp = self._deadline = None
        self._fault = None
        self._index, self._steps, self._distance = 0, 0, 0.
        self._complete = False
        self._previous_v = self._previous_w = 0.
        self._candidate_at = None

    def _out(self, reason, **fields):
        return dict(decision='STOP', stop=True, motion_authorized=False,
                    navigation_qualified=False, model_only=True,
                    physical_stop_confirmed=False,
                    actuator_command=dict(left_m_s=0., right_m_s=0.),
                    candidate=None, reason=reason, fault=self._fault,
                    route_ready=self._route is not None, goal_reached=self._complete,
                    model_observed_distance_m=self._distance, physical_distance_m=None,
                    steps=self._steps, **fields)

    def _fail(self, reason):
        if self._fault is None:
            self._fault = reason
        return self._out(self._fault)

    def stop(self, reason='Explicit controller STOP'):
        """Immediate terminal zero output; faults are never ramped or reset."""
        return self._fail(reason if type(reason) is str and 0 < len(reason) <= 160
                          else 'Explicit controller STOP')

    def _now(self):
        now = self._clock()
        if (not _num(now) or now < 0 or math.ulp(float(now)) > .001 or
                (self._last_time is not None and now < self._last_time)):
            raise ValueError('Invalid or backward controller clock')
        self._last_time = now
        return now

    def _validator(self, budget):
        return ShadowNavigator(clock=self._now, expected_boot=self._boot,
                               expected_session=self._session, tof_identities=self._ids,
                               route_budget_m=budget, depth_backend=self._depth_backend)

    @staticmethod
    def _fresh_through_step(sample, now):
        # Preserve original source ages through BOTH local sweeps and the
        # proposed step horizon. A fresh pose cannot refresh an old map/image.
        elapsed = now - sample['captured_at'] + COMMAND_HORIZON_S
        sensors, depth = sample['sensors'], sample['depth']
        if (sensors['scan']['age_s'] + elapsed > .5 or
                depth['source_age_s'] + elapsed > .5 or
                depth['receipt_age_s'] + elapsed > .5 or
                any(board['age_s'] + elapsed >= 1. for board in sensors['tof']) or
                sample['grid']['age_s'] + elapsed > 3.):
            raise ValueError('Source evidence expires during processing or proposed step')

    def tick(self):
        """No sample means no new candidate; expired input permanently stops replay."""
        if self._fault:
            return self._out(self._fault)
        try:
            now = self._now()
            if not self._complete and self._deadline is not None and now >= self._deadline:
                return self._fail('Control input expired / communication lost')
            return self._out('Model goal reached' if self._complete else 'Awaiting fresh input')
        except Exception:
            return self._fail('Controller clock unavailable or invalid')

    def ingest(self, sample):
        if self._fault:
            return self._out(self._fault)
        if self._complete:
            return self._out('Model goal reached; route cannot restart')
        if self._steps >= MAX_CONTROL_STEPS:
            return self._fail('Control replay step bound exhausted')
        self._steps += 1
        try:
            now = self._now()
            if self._deadline is not None and now >= self._deadline:
                raise ValueError('Control input expired / communication lost')
            if type(sample) is not dict:
                raise ValueError('Malformed control envelope')
            seq = sample.get('sequence')
            if (type(seq) is not int or not 0 <= seq <= 2**53 or
                    (self._sequence is not None and seq <= self._sequence)):
                raise ValueError('Replayed or invalid control sequence')
            captured, stamp = sample.get('captured_at'), sample.get('pose_observed_at')
            if (not _num(captured) or not _num(stamp) or
                    not 0 <= stamp <= captured <= now or now-stamp >= MAX_INPUT_AGE_S):
                raise ValueError('Pose/source time stale, future, missing or invalid')
            pose = sample.get('start')
            # Strict canonical numeric pose validation without moving anything.
            propose_step(pose, pose, dt_s=STEP_S, wheel_separation_m=self._separation)
            pose = tuple(pose)
            if self._candidate_at is not None and stamp < self._candidate_at:
                raise ValueError('Pose observation predates previous completed output')
            if self._pose is not None:
                dt = stamp - self._pose_stamp
                distance = math.dist(pose[:2], self._pose[:2])
                angle = abs(math.atan2(math.sin(pose[2]-self._pose[2]),
                                      math.cos(pose[2]-self._pose[2])))
                if (dt <= 0 or distance > MAX_LINEAR*dt+1e-9 or
                        angle > MAX_ANGULAR*dt+1e-9):
                    raise ValueError('Model pose jump or non-advancing pose source')
                if self._distance + distance > self._budget:
                    raise ValueError('Cumulative 1.524 m model-space budget exceeded')
            else:
                distance = 0.
            if self._route is None:
                assessed = self._validator(self._budget).ingest(sample)
            else:
                goal, footprint = sample.get('goal'), sample.get('footprint')
                if (type(goal) not in (tuple, list) or len(goal) != 3 or
                        tuple(goal) != self._route[-1]):
                    raise ValueError('Goal changed during fixed-route replay')
                if (type(footprint) not in (tuple, list) or not 3 <= len(footprint) <= 32 or
                        any(type(p) not in (tuple, list) or len(p) != 2 for p in footprint) or
                        tuple(tuple(p) for p in footprint) != self._footprint):
                    raise ValueError('Footprint changed during replay')
                # Validate current raw sensors/map at this pose, without
                # pretending each control frame has already travelled a route.
                point_sample = dict(sample, goal=pose)
                assessed = self._validator(0.).ingest(point_sample)
            if assessed.get('synthetic_route_found') is not True:
                raise ValueError('Raw sensor/map evidence rejected: ' + assessed['reason'])
            after_validation = self._now()
            if after_validation-stamp + COMMAND_HORIZON_S >= MAX_INPUT_AGE_S:
                raise ValueError('Processing exhausted pose evidence lifetime')
            grid = dict(sample['grid'])
            grid['age_s'] += after_validation - captured
            if self._route is None:
                self._fresh_through_step(sample, after_validation)
                self._route = tuple(tuple(p) for p in assessed['candidate_route']['poses'])
                self._footprint = tuple(tuple(p) for p in sample['footprint'])
                self._index = 1 if len(self._route) > 1 else 0
                self._pose, self._pose_stamp, self._sequence = pose, stamp, seq
                self._deadline = stamp + MAX_INPUT_AGE_S
                self._candidate_at = after_validation
                return self._out('Model route loaded; no movement commanded',
                                 planned_length_m=assessed['candidate_route']['planned_length_m'])
            # Account incoming observed model travel before proposing another
            # step. Neither predicted distance nor an external reset replaces it.
            self._distance += distance
            traversed = check_path(grid, self._footprint,
                dict(session=self._session, frame_id='toto_map', poses=[self._pose, pose]),
                expected_session=self._session)
            if not traversed['path_geometry_clear']:
                raise ValueError('Observed model sweep rejected: ' + traversed['reason'])
            proposal = None
            reached_goal = False
            planning_at = self._now()
            # Previous completed output time, not its earlier planning time.
            # Processing jitter must not grant acceleration twice.
            slew_dt = min(STEP_S, planning_at-self._candidate_at)
            for _ in range(len(self._route)):
                proposal = propose_profiled_step(pose, self._route[self._index], dt_s=STEP_S,
                    max_hold_s=COMMAND_HORIZON_S,
                    command_latency_s=PROCESSING_BOUND_S,
                    wheel_separation_m=self._separation, slew_dt_s=slew_dt,
                    previous_linear_m_s=self._previous_v, previous_angular_rad_s=self._previous_w)
                if proposal['mode'] != 'arrived':
                    break
                if self._index == len(self._route)-1:
                    reached_goal = True
                    break
                self._index += 1
            # A command can survive beyond the nominal model interval until
            # its deadline. Sweep the entire valid hold, not just the 50ms pose.
            v, w = proposal['linear_m_s'], proposal['angular_rad_s']
            # Cover the still-active old command during the entire permitted
            # processing age, then the new command's full hold. Axis changes
            # require a zero settle frame, so this envelope has no mixed arc.
            carried = (pose[0]+self._previous_v*PROCESSING_BOUND_S*math.cos(pose[2]),
                       pose[1]+self._previous_v*PROCESSING_BOUND_S*math.sin(pose[2]),
                       math.atan2(math.sin(pose[2]+self._previous_w*PROCESSING_BOUND_S),
                                  math.cos(pose[2]+self._previous_w*PROCESSING_BOUND_S)))
            guarded = (carried[0]+v*COMMAND_HORIZON_S*math.cos(carried[2]),
                       carried[1]+v*COMMAND_HORIZON_S*math.sin(carried[2]),
                       math.atan2(math.sin(carried[2]+w*COMMAND_HORIZON_S),
                                  math.cos(carried[2]+w*COMMAND_HORIZON_S)))
            future_distance = (math.dist(pose[:2], carried[:2]) +
                               math.dist(carried[:2], guarded[:2]))
            if self._distance + future_distance > self._budget:
                raise ValueError('Command hold exceeds remaining model-space budget')
            checked = check_path(grid, self._footprint,
                dict(session=self._session, frame_id='toto_map', poses=[pose, carried, guarded]),
                expected_session=self._session)
            if not checked['path_geometry_clear']:
                raise ValueError('Proposed model sweep rejected: ' + checked['reason'])
            completed_at = self._now()
            if self._deadline is not None and completed_at >= self._deadline:
                raise ValueError('Previous command expired during processing')
            if completed_at-stamp + COMMAND_HORIZON_S >= MAX_INPUT_AGE_S:
                raise ValueError('Sweep processing exhausted pose evidence lifetime')
            self._fresh_through_step(sample, completed_at)
            self._pose, self._pose_stamp, self._sequence = pose, stamp, seq
            self._deadline = min(stamp + MAX_INPUT_AGE_S, completed_at+COMMAND_HORIZON_S)
            self._previous_v, self._previous_w, self._candidate_at = v, w, completed_at
            self._complete = reached_goal
            if self._complete:
                return self._out('Model goal reached')
            out = self._out('Candidate wheel speeds only; actual output remains STOP',
                            waypoint_index=self._index,
                            candidate_issued_at=completed_at,
                            candidate_expires_at=completed_at+COMMAND_HORIZON_S,
                            processing_carry_pose=carried,
                            processing_carry_bound_s=PROCESSING_BOUND_S,
                            guarded_pose=guarded, guarded_horizon_s=COMMAND_HORIZON_S)
            out['candidate'] = proposal
            return out
        except Exception as error:
            return self._fail(str(error) or 'Control replay failed')
