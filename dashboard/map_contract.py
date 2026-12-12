"""Read-only OccupancyGrid boundary for navigation evidence and visualization.

ROS is deliberately not imported: ordinary message-shaped objects exercise
this adapter offline. Receiving an old transient-local map does not make its
source time fresh or assign it to a newer mapping session.
"""
import math

MAX_CELLS = 1000000
MAX_AGE_S = 3.
MAX_COORDINATE_M = 10000.


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def from_message(msg, status, *, now_s, received_s):
    """Return a validated planar grid, or None; never control a device."""
    try:
        if not finite(now_s) or not finite(received_s) or received_s < 0:
            return None
        if (not isinstance(status, dict) or status.get('phase') != 'mapping' or
                status.get('reset_required') is not False or
                not isinstance(status.get('session'), str) or not status['session']):
            return None
        started = status.get('session_started_at_s')
        if not finite(started) or not 0 < started <= now_s:
            return None
        if msg.header.frame_id != 'toto_map':
            return None
        sec, ns = msg.header.stamp.sec, msg.header.stamp.nanosec
        if type(sec) is not int or sec < 0 or type(ns) is not int or not 0 <= ns < 1000000000:
            return None
        observed = sec + ns/1e9
        if not finite(observed) or not started <= observed <= now_s or now_s-observed > MAX_AGE_S:
            return None
        width, height, resolution = msg.info.width, msg.info.height, msg.info.resolution
        if (type(width) is not int or type(height) is not int or width <= 0 or height <= 0 or
                width*height > MAX_CELLS or not finite(resolution) or not .001 <= resolution <= 1 or
                len(msg.data) != width*height or
                any(type(c) is not int or not -1 <= c <= 100 for c in msg.data)):
            return None
        p, q = msg.info.origin.position, msg.info.origin.orientation
        if not all(finite(v) for v in (p.x, p.y, p.z, q.x, q.y, q.z, q.w)):
            return None
        if abs(p.x) > MAX_COORDINATE_M or abs(p.y) > MAX_COORDINATE_M:
            return None
        # A map must be planar; zero/unnormalized quaternions are not yaw=0.
        norm = math.hypot(q.x, q.y, q.z, q.w)
        if not .999 <= norm <= 1.001 or abs(p.z) > 1e-6 or abs(q.x) > 1e-6 or abs(q.y) > 1e-6:
            return None
        z, w = q.z/norm, q.w/norm
        yaw = math.atan2(2*w*z, 1-2*z*z)
        return dict(received=received_s, observation_time_s=observed,
                    session=status['session'], session_started_at_s=started,
                    frame_id=msg.header.frame_id, width=width, height=height,
                    resolution=resolution, origin_x=p.x, origin_y=p.y,
                    origin_yaw=yaw, cells=list(msg.data))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def snapshot(grid, *, now_s, received_clock_s):
    """Age both source and receipt clocks; reject stale or backward clocks."""
    try:
        if not grid or not finite(now_s) or not finite(received_clock_s):
            return None
        source_age = now_s-grid['observation_time_s']
        receipt_age = received_clock_s-grid['received']
        if (not finite(source_age) or not finite(receipt_age) or
                not 0 <= source_age <= MAX_AGE_S or not 0 <= receipt_age <= MAX_AGE_S):
            return None
        result = dict(grid, age_s=max(source_age, receipt_age))
        del result['received']
        return result
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
