"""Bounded pure replay composition. Every output orders STOP, never movement.

Raw sensor/map inputs are not authenticated or calibrated by this module.
Fully observed synthetic frames exercise model-space geometry only. There is
no driver, network, serial, ROS publisher or actuator interface.
"""
from collections import deque
import math
import uuid

from obstacle_evidence import assess_sensor_payloads
from kinect_depth_evidence import assess_depth
from bounded_route_planner import plan_route, MAX_ROUTE_M, MAX_CELLS


def _num(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (ValueError, OverflowError):
        return False


def _age(value, elapsed):
    if not _num(value) or value < 0:
        raise ValueError('Missing or invalid age')
    return value + elapsed


class ShadowNavigator:
    """Identity/clock/explicit faults latch for this replay instance.

    Missing, unknown or stale observations and failed geometry are recoverable
    STOPs: later higher-sequence observations can propose a synthetic candidate.
    Neither that recovery nor creating an instance clears any real device fault;
    every output still orders STOP and has no authority over hardware.
    """
    def __init__(self, *, clock, expected_boot, expected_session, tof_identities,
                 max_history=100, route_budget_m=MAX_ROUTE_M, depth_backend='python'):
        try:
            valid_boot = (type(expected_boot) is str and len(expected_boot) == 36 and
                          str(uuid.UUID(expected_boot)) == expected_boot)
        except (ValueError, AttributeError):
            valid_boot = False
        if not callable(clock) or not valid_boot:
            raise ValueError('Trusted clock and canonical boot UUID required')
        if type(expected_session) is not str or not 0 < len(expected_session) <= 128:
            raise ValueError('Bounded session required')
        if (type(tof_identities) is not dict or
                set(tof_identities) != {'robot_left', 'robot_right'} or
                any(type(v) is not str or not 0 < len(v) <= 128 for v in tof_identities.values()) or
                len(set(tof_identities.values())) != 2):
            raise ValueError('Distinct pinned ToF identities required')
        if type(max_history) is not int or not 1 <= max_history <= 100:
            raise ValueError('History bound invalid')
        if not _num(route_budget_m) or not 0 <= route_budget_m <= MAX_ROUTE_M:
            raise ValueError('Model-space route budget invalid')
        if type(depth_backend) is not str or depth_backend not in ('python', 'numpy'):
            raise ValueError('Explicit supported depth backend required')
        self.clock, self.expected_boot, self.expected_session = clock, expected_boot, expected_session
        self.tof_identities = dict(tof_identities)
        self.history = deque(maxlen=max_history)
        self.route_budget_m = float(route_budget_m)
        self.depth_backend = depth_backend
        self.fault = self.last_time = self.last_sequence = self.last_simulated_goal = None
        self.samples_processed = 0
        self.model_space_simulated_distance_m = 0.

    @property
    def motion_authorized(self):
        return False

    def _stop(self, reason, **extra):
        out = dict(route_found=False, synthetic_route_found=False,
                   motion_authorized=False, navigation_qualified=False,
                   stop=True, decision='STOP', reason=reason, fault=self.fault,
                   model_space_simulated_distance_m=self.model_space_simulated_distance_m,
                   physical_distance_m=None)
        out.update(extra)
        return out

    def _terminal(self, reason):
        self.fault = reason
        return self._stop(reason)

    def _tick(self):
        try:
            now = self.clock()
        except Exception as exc:
            raise ValueError('Trusted clock unavailable') from exc
        if (not _num(now) or not 0 <= now <= 1e15 or
                (self.last_time is not None and now < self.last_time)):
            raise ValueError('Trusted clock invalid or moved backward')
        self.last_time = now
        return now

    def ingest(self, sample):
        if self.fault:
            return self._stop(self.fault)
        if self.samples_processed >= 100:
            return self._terminal('Replay sample bound exhausted')
        self.samples_processed += 1
        try:
            now = self._tick()
            if type(sample) is not dict:
                raise ValueError('Malformed replay envelope')
            if (type(sample.get('boot')) is not str or type(sample.get('session')) is not str or
                    sample['boot'] != self.expected_boot or sample['session'] != self.expected_session):
                raise ValueError('Boot or session identity mismatch')
            seq, captured = sample.get('sequence'), sample.get('captured_at')
            if (type(seq) is not int or not 0 <= seq <= 2**53 or
                    (self.last_sequence is not None and seq <= self.last_sequence)):
                raise ValueError('Replay sequence missing, repeated or out of order')
            if not _num(captured) or not 0 <= captured <= now or now - captured > .5:
                raise ValueError('Envelope time stale, future or invalid')
            for flag in ('disconnected', 'persistent_fault'):
                if type(sample.get(flag)) is not bool or sample[flag]:
                    raise ValueError('Disconnected or persistent fault unknown/active')
            self.last_sequence = seq
            self.history.append(dict(sequence=seq, time=now, candidate=False))
            sensors, depth_spec = sample.get('sensors'), sample.get('depth')
            if type(sensors) is not dict or type(depth_spec) is not dict:
                return self._stop('Raw sensor/depth evidence missing or malformed')
            elapsed = now - captured
            scan, boards = sensors.get('scan'), sensors.get('tof')
            if type(scan) is not dict or type(boards) is not list or len(boards) != 2:
                return self._stop('Raw scan/ToF schema malformed')
            aged = dict(scan={k: scan.get(k) for k in
                              ('ranges', 'angle_min', 'angle_increment')}, tof=[])
            aged['scan']['age_s'] = _age(scan.get('age_s'), elapsed)
            for board in boards:
                if type(board) is not dict:
                    return self._stop('Raw ToF schema malformed')
                item = {k: board.get(k) for k in ('board', 'usb_serial', 'observed_mount_label',
                        'fresh', 'connected', 'location_identified', 'grid_mm')}
                for k in ('orientation_verified', 'navigation_enabled'):
                    if k in board: item[k] = board[k]
                item['age_s'] = _age(board.get('age_s'), elapsed)
                aged['tof'].append(item)
            kw = {k: depth_spec[k] for k in
                  ('width', 'height', 'encoding', 'step', 'is_bigendian', 'frame_id')}
            depth = assess_depth(depth_spec['data'],
                receipt_age_s=_age(depth_spec.get('receipt_age_s'), elapsed),
                source_age_s=_age(depth_spec.get('source_age_s'), elapsed),
                backend=self.depth_backend, **kw)
            analyzed_at = self._tick()
            processing = analyzed_at - now
            aged['scan']['age_s'] += processing
            for board in aged['tof']:
                board['age_s'] += processing
            evidence = assess_sensor_payloads(aged, expected_boot=self.expected_boot,
                                              expected_tof_identities=self.tof_identities)
            if (not depth['payload_valid'] or depth['unknown_pixels'] or
                    depth['source_age_s'] + processing > .5 or
                    depth['receipt_age_s'] + processing > .5):
                return self._stop('Depth unknown, stale or malformed', evidence=evidence, depth=depth)
            if (not evidence['sensor_payloads_valid'] or
                    not evidence['scan']['complete_observed_coverage'] or
                    not evidence['tof']['complete_observed_coverage']):
                return self._stop('Sensor unknowns/stale data are not free space', evidence=evidence, depth=depth)
            grid = sample.get('grid')
            if type(grid) is not dict:
                return self._stop('Occupancy geometry unavailable')
            grid = {k: grid.get(k) for k in ('session', 'frame_id', 'age_s', 'width', 'height',
                    'resolution', 'origin_x', 'origin_y', 'origin_yaw', 'cells')}
            w, h, cells = grid['width'], grid['height'], grid['cells']
            if (type(w) is not int or type(h) is not int or w <= 0 or h <= 0 or
                    w > MAX_CELLS or h > MAX_CELLS or w * h > MAX_CELLS or
                    type(cells) is not list or len(cells) != w * h):
                return self._stop('Map shape exceeds bounded planner contract')
            grid['age_s'] = _age(grid['age_s'], analyzed_at - captured)
            start, goal = sample.get('start'), sample.get('goal')
            if any(type(p) not in (tuple, list) or len(p) != 3 or not all(_num(v) for v in p)
                   for p in (start, goal)):
                return self._stop('Model-space pose malformed')
            if self.last_simulated_goal is not None and tuple(start) != self.last_simulated_goal:
                return self._stop('Simulated path continuity mismatch')
            result = plan_route(grid, sample.get('footprint'), start, goal,
                expected_session=self.expected_session,
                used_distance_m=self.model_space_simulated_distance_m,
                remaining_budget_m=self.route_budget_m - self.model_space_simulated_distance_m)
            final_time = self._tick()
            # All sources continue aging through planning. Never freshen a replay.
            end_age = final_time - analyzed_at
            if (max(aged['scan']['age_s'], depth['source_age_s'] + processing,
                    depth['receipt_age_s'] + processing) + end_age > .5 or
                    any(board['age_s'] + end_age >= 1. for board in aged['tof']) or
                    grid['age_s'] + end_age > 3.):
                return self._stop('Processing made source evidence stale')
            if not result['route_found']:
                return self._stop('Model-space route rejected', candidate_route=result)
            length = result['planned_length_m']
            if not _num(length) or length < 0 or self.model_space_simulated_distance_m + length > self.route_budget_m:
                return self._stop('Model-space route budget rejected')
            self.model_space_simulated_distance_m += length
            self.last_simulated_goal = tuple(goal)
            self.history[-1]['candidate'] = True
            return self._stop('Synthetic candidate only; calibration, coverage, localization and independent stop unqualified',
                synthetic_route_found=True, candidate_route=result, evidence=evidence, depth=depth)
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            return self._terminal('Malformed, stale, replayed or changed source/clock contract')

    replay = ingest

