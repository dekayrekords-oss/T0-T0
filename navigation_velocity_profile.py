"""Discrete model velocity profile; no device, authorization or physical proof.

Stopping distance uses max_hold_s (default dt_s), while predicted_pose advances
dt_s. Changes are no faster than slew_dt_s. Unexpected cadence/pose changes can make a later stop
infeasible, which raises rather than silently relaxing constraints.
Conservative planning acceleration (80% of gate cap) and slew allowance (90%)
leave numerical/timing headroom without changing the existing command gate.
Alignment uses the existing 1e-9 model cross-track tolerance, not an angular
threshold that grows unstable as distance-to-goal shrinks. Residual terminal
pose differences within that tolerance are not localization corrections.
"""
import math

from navigation_command_gate import (MAX_ANGULAR, MAX_LINEAR, MAX_ANGULAR_ACCEL,
                                     MAX_LINEAR_ACCEL)
from navigation_kinematics import MAX_WHEEL_SPEED, _finite, _pose, _wrap, EPS


def _stop_distance(speed, decrement, hold_dt):
    n = max(1, math.ceil(speed / decrement))
    return hold_dt * (n*speed - decrement*n*(n-1)/2)


def _profile(previous, direction, cap, acceleration, slew_dt, hold_dt, distance, latency):
    if previous * direction < 0:
        raise ValueError('Incoming speed opposes target phase')
    # The previous command keeps running while this source sample is processed.
    # Reserve that travel before budgeting the NEW command's complete hold.
    distance -= abs(previous) * latency
    if distance < 0:
        raise ValueError('Incoming command latency exceeds remaining target distance')
    lower = max(0., abs(previous)-.9*acceleration*slew_dt)
    upper = min(cap, abs(previous)+.8*acceleration*slew_dt)
    decrement = .8*acceleration*min(slew_dt, hold_dt)
    if lower > upper or _stop_distance(lower, decrement, hold_dt) > distance:
        raise ValueError('Incoming speed cannot stop within remaining target distance')
    # Monotonic bounded search, always retaining the feasible lower endpoint.
    for _ in range(64):
        mid = (lower+upper)/2
        if _stop_distance(mid, decrement, hold_dt) <= distance:
            lower = mid
        else:
            upper = mid
    return direction * lower


def _result(mode, v, w, pose, separation, dt):
    x, y, yaw = pose
    predicted = (x+v*dt*math.cos(yaw), y+v*dt*math.sin(yaw), _wrap(yaw+w*dt))
    return dict(mode=mode, linear_m_s=v, angular_rad_s=w,
                left_m_s=v-w*separation/2, right_m_s=v+w*separation/2,
                predicted_pose=predicted, motion_authorized=False, model_only=True)


def propose_profiled_step(pose, target, *, dt_s, wheel_separation_m,
                          previous_linear_m_s=0., previous_angular_rad_s=0.,
                          slew_dt_s=None, max_hold_s=None, command_latency_s=0.):
    x, y, yaw = _pose(pose, 'pose')
    tx, ty, tyaw = _pose(target, 'target')
    if not _finite(dt_s) or not 0 < dt_s <= .1:
        raise ValueError('Invalid dt_s')
    if max_hold_s is None:
        max_hold_s = dt_s
    if not _finite(max_hold_s) or not dt_s <= max_hold_s <= .1:
        raise ValueError('Invalid maximum command hold')
    if not _finite(command_latency_s) or not 0 <= command_latency_s <= .1:
        raise ValueError('Invalid command latency bound')
    if not _finite(wheel_separation_m) or not .01 <= wheel_separation_m <= 2:
        raise ValueError('Invalid wheel separation')
    if slew_dt_s is None:
        slew_dt_s = dt_s
    if not _finite(slew_dt_s) or not 0 < slew_dt_s <= .1:
        raise ValueError('Invalid slew_dt_s')
    v0, w0 = previous_linear_m_s, previous_angular_rad_s
    if not _finite(v0) or not _finite(w0):
        raise ValueError('Invalid previous speed')
    yaw_cap = min(MAX_ANGULAR, 2*MAX_WHEEL_SPEED/wheel_separation_m)
    if abs(v0) > MAX_LINEAR or abs(w0) > yaw_cap:
        raise ValueError('Incoming speed exceeds body or wheel cap')
    if v0 != 0 and w0 != 0:
        raise ValueError('Mixed incoming axes are not a profiled phase')
    dt, slew = float(dt_s), float(slew_dt_s)
    distance = math.hypot(tx-x, ty-y)
    desired = math.atan2(ty-y, tx-x) if distance > EPS else tyaw
    delta = _wrap(desired-yaw)
    if distance > EPS:
        along = (tx-x)*math.cos(yaw)+(ty-y)*math.sin(yaw)
        cross = (ty-y)*math.cos(yaw)-(tx-x)*math.sin(yaw)
        aligned = along >= 0 and abs(cross) <= EPS
        phase = 'translate' if aligned else 'rotate'
        if aligned:
            distance = along
    else:
        phase = 'rotate' if abs(delta) > EPS else 'arrived'
        x, y = tx, ty
    # Never carry an old axis into a different geometric phase. A zero frame
    # must be slew-feasible; otherwise reject the inconsistent model state.
    if ((v0 != 0 and phase != 'translate') or (w0 != 0 and phase != 'rotate')):
        # A zero NEW command does not erase motion while it is computed. An
        # observed phase change with material incoming carry is inconsistent
        # with settling at that observation; never rotate back after overshoot.
        if abs(v0)*command_latency_s > EPS or abs(w0)*command_latency_s > EPS:
            raise ValueError('Incoming processing carry crosses target phase')
        if abs(v0) > .9*MAX_LINEAR_ACCEL*slew or abs(w0) > .9*MAX_ANGULAR_ACCEL*slew:
            raise ValueError('Incoming phase cannot settle within bounded slew')
        return _result('settle', 0., 0., (x,y,yaw), wheel_separation_m, dt)
    if phase == 'arrived':
        return _result('arrived', 0., 0., (x,y,yaw), wheel_separation_m, dt)
    if phase == 'translate':
        v = _profile(v0, 1, MAX_LINEAR, MAX_LINEAR_ACCEL, slew, max_hold_s, distance, command_latency_s)
        return _result(phase, v, 0., (x,y,yaw), wheel_separation_m, dt)
    w = _profile(w0, 1 if delta > 0 else -1, yaw_cap,
                 MAX_ANGULAR_ACCEL, slew, max_hold_s, abs(delta), command_latency_s)
    return _result(phase, 0., w, (x,y,yaw), wheel_separation_m, dt)
