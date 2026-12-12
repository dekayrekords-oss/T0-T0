"""Hardware-free rotate-then-translate candidate kinematics.

This is a bounded model step for a future route follower.  It has no serial,
ROS, network, actuator, braking, physical-stop, or authorization semantics;
``motion_authorized`` is deliberately always false.  Wheel separation is an
explicit model input and is not a calibration claim.
"""
import math

from navigation_command_gate import MAX_ANGULAR, MAX_LINEAR
from navigation_path_guard import MAX_COORDINATE_M

MAX_WHEEL_SPEED = 0.05  # candidate command-space cap, not measured wheel speed
MIN_WHEEL_SEPARATION = 0.01
MAX_WHEEL_SEPARATION = 2.0
EPS = 1e-9


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (TypeError, ValueError, OverflowError):
        return False


def _pose(value, name):
    if type(value) not in (tuple, list) or len(value) != 3 or not all(_finite(v) for v in value):
        raise ValueError(name + ' must be three finite numeric values')
    x, y, yaw = value
    if abs(x) > MAX_COORDINATE_M or abs(y) > MAX_COORDINATE_M or not -math.pi <= yaw <= math.pi:
        raise ValueError(name + ' outside bounded canonical SE(2) coordinates')
    return float(x), float(y), float(yaw)


def _wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


def _mixed(linear, angular, separation):
    left = linear - angular * separation / 2.0
    right = linear + angular * separation / 2.0
    scale = max(1.0, abs(left) / MAX_WHEEL_SPEED, abs(right) / MAX_WHEEL_SPEED)
    return linear / scale, angular / scale


def propose_step(pose, target, *, dt_s, wheel_separation_m):
    """Return one bounded model step toward ``target``.

    The first step rotates toward the target position, then translates, then
    rotates to the target yaw.  The only tolerance is ``EPS`` for floating
    point arrival/angle comparisons; no acceleration or physical stopping is
    represented.
    """
    x, y, yaw = _pose(pose, 'pose')
    tx, ty, tyaw = _pose(target, 'target')
    if not _finite(dt_s) or not 0 < dt_s <= .1:
        raise ValueError('dt_s must be finite and in (0, .1]')
    if not _finite(wheel_separation_m) or not MIN_WHEEL_SEPARATION <= wheel_separation_m <= MAX_WHEEL_SEPARATION:
        raise ValueError('wheel_separation_m must be finite and in [.01, 2]')
    dt = float(dt_s)
    separation = float(wheel_separation_m)
    distance = math.hypot(tx - x, ty - y)
    if distance > EPS:
        desired = math.atan2(ty - y, tx - x)
        delta = _wrap(desired - yaw)
        if abs(delta) > EPS:
            angular = math.copysign(min(MAX_ANGULAR, abs(delta) / dt), delta)
            linear, angular = _mixed(0.0, angular, separation)
            next_yaw = _wrap(yaw + angular * dt)
            return dict(mode='rotate', linear_m_s=linear, angular_rad_s=angular,
                        left_m_s=linear-angular*separation/2, right_m_s=linear+angular*separation/2,
                        predicted_pose=(x, y, next_yaw), motion_authorized=False, model_only=True)
        linear = min(MAX_LINEAR, distance / dt)
        linear, angular = _mixed(linear, 0.0, separation)
        step = linear * dt
        return dict(mode='translate', linear_m_s=linear, angular_rad_s=angular,
                    left_m_s=linear-angular*separation/2, right_m_s=linear+angular*separation/2,
                    predicted_pose=(x + step*math.cos(yaw), y + step*math.sin(yaw), yaw),
                    motion_authorized=False, model_only=True)
    delta = _wrap(tyaw - yaw)
    if abs(delta) <= EPS:
        return dict(mode='arrived', linear_m_s=0.0, angular_rad_s=0.0, left_m_s=0.0, right_m_s=0.0,
                    predicted_pose=(tx, ty, tyaw), motion_authorized=False, model_only=True)
    angular = math.copysign(min(MAX_ANGULAR, abs(delta) / dt), delta)
    linear, angular = _mixed(0.0, angular, separation)
    return dict(mode='rotate', linear_m_s=linear, angular_rad_s=angular,
                left_m_s=linear-angular*separation/2, right_m_s=linear+angular*separation/2,
                predicted_pose=(tx, ty, _wrap(yaw + angular*dt)), motion_authorized=False, model_only=True)
