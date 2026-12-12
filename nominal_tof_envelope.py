"""Offline, assumption-only SEN0628 envelope diagnostic."""
import math

FRAME = "operator_reported_front_bumper_plane_floor"
_LIMIT = 10.0


def _vector(value, name):
    if type(value) not in (list, tuple) or len(value) != 3:
        raise ValueError(f"{name} must be a length-3 list or tuple")
    if any(type(x) not in (int, float) or (not _finite(x)) or abs(x) > _LIMIT for x in value):
        raise ValueError(f"{name} must contain finite numeric values bounded to 10 m")
    return tuple(float(x) for x in value)


def _finite(value):
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError):
        return False


def evaluate_assumed_point(point, *, origin, yaw_degrees, horizontal_fov_degrees,
                           vertical_fov_degrees, frame_id):
    p = _vector(point, "point")
    o = _vector(origin, "origin")
    if type(yaw_degrees) not in (int, float) or not _finite(yaw_degrees) or not -180 <= yaw_degrees <= 180:
        raise ValueError("yaw_degrees must be finite and in [-180, 180]")
    for value, name in ((horizontal_fov_degrees, "horizontal_fov_degrees"), (vertical_fov_degrees, "vertical_fov_degrees")):
        if type(value) not in (int, float) or not _finite(value) or not 0 < value < 180:
            raise ValueError(f"{name} must be finite and strictly between 0 and 180")
    if type(frame_id) is not str or frame_id != FRAME:
        raise ValueError(f"frame_id must be exactly {FRAME!r}")
    dx, dy, dz = (a - b for a, b in zip(p, o))
    angle = math.radians(float(yaw_degrees))
    forward = dx * math.cos(angle) + dy * math.sin(angle)
    lateral = -dx * math.sin(angle) + dy * math.cos(angle)
    # Comparing angles preserves inclusive exact edges such as 90-degree FOV
    # at [1,1,0]; tan(pi/4) rounds just below 1 on common platforms.
    horizontal_angle = abs(math.atan2(lateral, forward))
    vertical_angle = abs(math.atan2(dz, forward))
    within = (forward > 0
              and horizontal_angle <= math.radians(float(horizontal_fov_degrees)) / 2
              and vertical_angle <= math.radians(float(vertical_fov_degrees)) / 2)
    return {
        "frame_id": str(frame_id), "point": list(p), "origin": list(o),
        "yaw_degrees": float(yaw_degrees), "horizontal_fov_degrees": float(horizontal_fov_degrees),
        "vertical_fov_degrees": float(vertical_fov_degrees),
        "local_forward": forward, "local_lateral": lateral, "local_vertical": dz,
        "within_assumed_envelope": bool(within), "model_only": True, "assumed_only": True,
        "geometry_usable": False, "coverage_qualified": False, "navigation_qualified": False,
        "localization_qualified": False, "source_binding_verified": False,
        "motion_authorized": False, "physical_reference_verified": False,
        "common_metric_grid": None, "runtime_changed": False,
        "decision": "STOP", "stop": True,
        "actuator_command": {"left_m_s": 0.0, "right_m_s": 0.0},
        "hardware_actuator_connected": False,
        "assumed_pitch_degrees": 0.0, "assumed_roll_degrees": 0.0,
        "interpretation": "hypothetical_geometric_membership_only",
        "caveat": "Membership is not an observation, visibility, coverage, or free-space result. Assumed pinhole rectangle only; no native zones, real ranges, or occlusion are represented.",
    }
