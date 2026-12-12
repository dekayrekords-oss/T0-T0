"""Continuous front-face intersections with TWO assumed yaw-only ToF envelopes.

Offline mathematical scenario only. Clipped area is not observed coverage,
detection, visibility, a native-zone transform, or free space. This evaluates
one rectangular face, not a box's other faces, occlusion, or a swept volume.
"""
import math

from nominal_tof_envelope import FRAME, evaluate_assumed_point


_FACE_KEYS = {"x_m", "center_y_m", "bottom_z_m", "width_m", "height_m"}
_SENSOR_KEYS = {"name", "origin", "yaw_degrees", "horizontal_fov_degrees",
                "vertical_fov_degrees"}


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def _area(polygon):
    if len(polygon) < 3:
        return 0.0
    # Translate before the shoelace calculation to reduce cancellation.
    y0, z0 = polygon[0]
    return abs(math.fsum(
        (a[0] - y0) * (b[1] - z0) - (b[0] - y0) * (a[1] - z0)
        for a, b in zip(polygon, polygon[1:] + polygon[:1]))) / 2


def _clip(polygon, plane):
    """Sutherland-Hodgman clipping by a*y+b*z+c >= 0 (float arithmetic)."""
    if not polygon:
        return []
    a, b, c = plane
    result = []
    previous = polygon[-1]
    previous_value = a * previous[0] + b * previous[1] + c
    for current in polygon:
        value = a * current[0] + b * current[1] + c
        if (value >= 0) != (previous_value >= 0):
            denominator = previous_value - value
            if denominator == 0 or not math.isfinite(denominator):
                raise ValueError("numerically degenerate face intersection")
            fraction = previous_value / denominator
            result.append([previous[0] + fraction * (current[0] - previous[0]),
                           previous[1] + fraction * (current[1] - previous[1])])
        if value >= 0:
            result.append(list(current))
        previous, previous_value = current, value
    return result


def _planes(x_m, model):
    angle = math.radians(model["yaw_degrees"])
    c, s = math.cos(angle), math.sin(angle)
    dx = x_m - model["origin"][0]
    oy, oz = model["origin"][1:]
    forward = (s, 0., c * dx - s * oy)
    lateral = (c, 0., -s * dx - c * oy)
    vertical = (0., 1., -oz)
    planes = [forward]
    for half_fov, axis in ((model["horizontal_fov_degrees"] / 2, lateral),
                           (model["vertical_fov_degrees"] / 2, vertical)):
        # At the cardinal 45-degree half angle the mathematical slope is
        # exactly one. tan(pi/4) rounds below it on common platforms, moving
        # an otherwise exact 90-degree envelope edge inward by one ULP.
        slope = 1. if half_fov == 45. else math.tan(math.radians(half_fov))
        for sign in (-1., 1.):
            plane = tuple(slope * f + sign * v for f, v in zip(forward, axis))
            scale = max(1., *(abs(value) for value in plane))
            planes.append(tuple(value / scale for value in plane))
    return planes


def _intersection(polygon, planes, face_area):
    for plane in planes:
        polygon = _clip(polygon, plane)
    area = min(face_area, _area(polygon))
    # Tangencies/the apex have zero area; they are not positive-area support.
    return (polygon if area > 0 else []), area


def evaluate_assumed_face(face, *, sensors, frame_id):
    """Clip the complete y/z rectangle, including intersections at no corners.

    Inputs are finite bounded model coordinates in the separate operator datum.
    Two envelopes allow inclusion-exclusion of their continuous face polygons.
    Boundary comparisons use floating point, not certified interval arithmetic.
    All outputs remain unqualified and stopped, including a full model overlap.
    """
    if type(face) is not dict or set(face) != _FACE_KEYS:
        raise ValueError("face must have exactly the five documented fields")
    if any(not _number(v) or abs(v) > 10 for v in face.values()):
        raise ValueError("face values must be strict finite numbers bounded to 10 m")
    if face["width_m"] <= 0 or face["height_m"] <= 0:
        raise ValueError("face width and height must be positive")
    values = {key: float(value) for key, value in face.items()}
    x, cy, bottom = values["x_m"], values["center_y_m"], values["bottom_z_m"]
    low, high = cy - values["width_m"] / 2, cy + values["width_m"] / 2
    top = bottom + values["height_m"]
    if low < -10 or high > 10 or top > 10:
        raise ValueError("all face endpoints must stay within +/-10 m")
    if high <= low or top <= bottom:
        raise ValueError("face extents must be representable at this coordinate scale")
    if type(sensors) is not list or len(sensors) != 2:
        raise ValueError("sensors must be a list of exactly two model dictionaries")
    models = []
    for sensor in sensors:
        if type(sensor) is not dict or set(sensor) != _SENSOR_KEYS:
            raise ValueError("sensor must have exactly the documented fields")
        name = sensor["name"]
        if type(name) is not str or not 0 < len(name) <= 64 or not name.isprintable():
            raise ValueError("sensor name must be printable nonempty text of <=64 characters")
        if any(name == model["name"] for model in models):
            raise ValueError("sensor model names must be distinct")
        validated = evaluate_assumed_point(
            [x, cy, bottom], origin=sensor["origin"],
            yaw_degrees=sensor["yaw_degrees"],
            horizontal_fov_degrees=sensor["horizontal_fov_degrees"],
            vertical_fov_degrees=sensor["vertical_fov_degrees"], frame_id=frame_id)
        models.append({"name": name, **{key: validated[key] for key in
                      ("origin", "yaw_degrees", "horizontal_fov_degrees", "vertical_fov_degrees")}})
    polygon = [[low, bottom], [high, bottom], [high, top], [low, top]]
    face_area = values["width_m"] * values["height_m"]
    if face_area <= 0 or not math.isfinite(face_area):
        raise ValueError("face area is not representable")
    plane_sets = [_planes(x, model) for model in models]
    results = []
    for model, planes in zip(models, plane_sets):
        clipped, area = _intersection(polygon, planes, face_area)
        results.append({"name": model["name"], "intersection_area_m2": area,
                        "intersection_polygon_yz_m": clipped})
    _, shared = _intersection(polygon, plane_sets[0] + plane_sets[1], face_area)
    # Only contain roundoff in the continuous model's area identities. These
    # clamps are not a physical-coverage tolerance or measurement uncertainty.
    shared = min(shared, *(item["intersection_area_m2"] for item in results))
    union = min(face_area, max(0., math.fsum(
        [item["intersection_area_m2"] for item in results] + [-shared])))
    return {
        "frame_id": FRAME, "face": values, "sensor_models": models,
        "face_area_m2": face_area, "sensor_results": results,
        "shared_intersection_area_m2": shared,
        "union_intersection_area_m2": union,
        "outside_both_assumed_envelopes_area_m2": max(0., face_area - union),
        "model_only": True, "assumed_only": True,
        "geometry_usable": False, "coverage_qualified": False,
        "navigation_qualified": False, "localization_qualified": False,
        "source_binding_verified": False, "motion_authorized": False,
        "physical_reference_verified": False, "runtime_changed": False,
        "decision": "STOP", "stop": True,
        "actuator_command": {"left_m_s": 0., "right_m_s": 0.},
        "common_metric_grid": None, "hardware_actuator_connected": False,
        "assumed_pitch_degrees": 0., "assumed_roll_degrees": 0.,
        "interpretation": "continuous_face_intersection_with_assumed_envelopes_only",
        "caveat": "Not observation, visibility, detection, coverage or free space. One front face only, not full box/swept-volume coverage. Native zones, range semantics, uncertainty, occlusion and reflectivity are not represented. Floating-point model boundaries are not certified physical bounds.",
    }
