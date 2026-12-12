"""Compact, read-only telemetry for the living face (living-face.html).

Display only. This turns the dashboard's existing snapshot into the few numbers
the face shows: the provisional odometry pose (the browser differentiates it
into speed and turn) and the F3 board attitude (roll/pitch). It publishes
nothing, opens no serial port and has no actuator path.

Not available to the dashboard today, so reported as None rather than guessed:
bumper, wheel-drop and cliff (only standalone monitor scripts read those).
"""
import json
import math
import os
import re
import time

SCHEMA = 'toto-living-face-v1'
MAX_POSE_AGE_S = 1.0
DEFAULT_DIRECTIVE_PATH = '/home/robot/robot-data/auto-drive-stage/artifacts/living-face-directive.json'
_SAFE_ID = re.compile(r'^[a-z_]{1,24}$')


def _finite(*values):
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def _pose(odometry):
    if not isinstance(odometry, dict):
        return None, None
    age = odometry.get('age_s')
    result = odometry.get('result')
    if not _finite(age) or not 0 <= age <= MAX_POSE_AGE_S or not isinstance(result, dict):
        return None, None
    continuous = result.get('continuous')
    source = continuous if isinstance(continuous, dict) and continuous.get('valid_for_test') is True else (
        result if result.get('valid_for_test') is True else None)
    if source is None:
        return None, None
    x, y, yaw = source.get('x_m'), source.get('y_m'), source.get('yaw_rad')
    if not _finite(x, y, yaw):
        return None, None
    session = result.get('session')
    return {'x_m': float(x), 'y_m': float(y), 'yaw_rad': float(yaw),
            'session': session if isinstance(session, (str, int)) else None,
            'source': 'continuous' if source is continuous else 'test'}, float(age)


def _attitude(imu):
    if not isinstance(imu, dict) or imu.get('fresh') is not True:
        return None
    sample = imu.get('sample')
    if not isinstance(sample, dict):
        return None
    sensors = sample.get('sensors') or {}
    if sensors.get('accelerometer') is not True or sensors.get('gyroscope') is not True:
        return None
    attitude = sample.get('attitude_deg') or {}
    roll, pitch = attitude.get('roll'), attitude.get('pitch')
    if not _finite(roll, pitch):
        return None
    # Board attitude; mounting/sign against the robot body is unverified.
    return {'roll_rad': math.radians(roll), 'pitch_rad': math.radians(pitch)}


def _directive(path, now=None):
    if not path:
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            d = json.load(f)
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    now_w = time.time() if now is None else float(now)
    exp = d.get('expires_at')
    seq = d.get('seq')
    if not _finite(exp) or exp <= now_w:
        return None
    if not isinstance(seq, int) or isinstance(seq, bool):
        return None
    mood = d.get('mood') if isinstance(d.get('mood'), str) and _SAFE_ID.match(d['mood']) else None
    action = d.get('action') if isinstance(d.get('action'), str) and _SAFE_ID.match(d['action']) else None
    if not mood and not action:
        return None
    inten = d.get('intensity', 0.75)
    inten_v = round(max(0.05, min(1.0, float(inten))), 3) if _finite(inten) else 0.75
    reason = str(d.get('reason') or '')[:60]
    out = {'seq': int(seq), 'mood': mood, 'action': action, 'intensity': inten_v, 'reason': reason}
    gx, gy = d.get('gaze_x'), d.get('gaze_y')
    if _finite(gx, gy):
        out['gaze_x'] = round(max(-1.0, min(1.0, float(gx))), 3)
        out['gaze_y'] = round(max(-1.0, min(1.0, float(gy))), 3)
    return out


def build(snapshot, *, directive_path=DEFAULT_DIRECTIVE_PATH, now=None):
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    pose, age = _pose(snapshot.get('odometry_preview'))
    return {'schema': SCHEMA, 'pose': pose, 'pose_age_s': age,
            'attitude': _attitude(snapshot.get('imu')),
            'directive': _directive(directive_path, now=now),
            'bumper': None, 'lift': None,
            'display_only': True}
