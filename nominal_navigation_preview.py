"""Pure nominal-body diagnostics, never input to the live navigation gate.

T maps lidar coordinates into the nominal body frame. A lidar-relative pose P
maps into body-relative pose T P T^-1. Grid cells are not resampled: only their
origin is transformed, preserving every historical hit and unknown cell.
"""
from dataclasses import asdict
import math
import re

from bounded_route_planner import plan_route
from nominal_lidar_geometry import NominalTransform, conjugate_lidar_pose


FALSE_FLAGS = (
    'mapping_qualified', 'localization_qualified', 'navigation_qualified',
    'motion_authorized', 'geometry_usable', 'coverage_qualified',
    'source_binding_verified',
)


def _number(value, bound=1e6):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and abs(value) < bound
    except OverflowError:
        return False


def nominal_preview(snapshot, transform, *, model_goal=None, model_footprint=None):
    """Return detached diagnostic evidence or STOP with no usable candidate.

Optional route probes require BOTH explicitly supplied model-space goal and
footprint. The hit-only map has no known-free cells, so it cannot yield a route.
Snapshot ages are ages at evaluation, not a renewed lease or current telemetry.
"""
    out = dict(
        schema='toto-nominal-navigation-preview-v1', decision='STOP',
        actuator_command={'left_m_s': 0., 'right_m_s': 0.},
        command_is_diagnostic_only=True, hardware_actuator_connected=False,
        model_only=True,
        provisional=True, tf_published=False, physical_reference_verified=False,
        nominal_body_pose=None, nominal_grid=None, route_probe=None,
        model_space_budget_m=1.524, **{key: False for key in FALSE_FLAGS},
        limitations=[
            'Factory features define nominal axes, not measured mounting accuracy',
            'Historical lidar-height hits and unknown cells; no full-volume clearance',
            'Unqualified scan matching is not verified body localization',
            '1.524 m model-space budget is not a physical geofence',
        ],
    )
    try:
        if type(transform) is not NominalTransform:
            raise ValueError('Validated nominal transform required')
        # Revalidation also protects this consumer from mutated/deserialized data.
        transform = NominalTransform(**asdict(transform))
        out['nominal_reference'] = asdict(transform)
        if type(snapshot) is not dict or snapshot.get('schema') != 'toto-lidar-shadow-map-v2':
            raise ValueError('Lidar diagnostic snapshot required')
        if any(snapshot.get(key) is not False for key in FALSE_FLAGS):
            raise ValueError('Diagnostic qualification flags changed')
        session = snapshot.get('session')
        if type(session) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', session):
            raise ValueError('Invalid diagnostic session')
        if snapshot.get('frame_id') != 'unqualified_lidar_reference/' + session:
            raise ValueError('Lidar reference frame mismatch')
        if snapshot.get('transform_direction') != 'current_lidar_coordinates_to_reference_lidar_coordinates':
            raise ValueError('Unexpected transform direction')
        reference = snapshot.get('reference_id')
        if (type(reference) is not str or not reference.startswith(session + ':')
                or len(reference) > 256 or not reference.isprintable()):
            raise ValueError('Missing or invalid scan reference')
        out.update(session=session, reference_id=reference,
                   frame_id='unqualified_nominal_body_reference/' + session)
        if snapshot.get('fault') is not None:
            raise ValueError('Mapper fault retained')
        age = snapshot.get('accepted_source_age_s')
        if (snapshot.get('current_scan_fresh') is not True or not _number(age)
                or not 0 <= age <= .5 or snapshot.get('source_age_s') != age):
            raise ValueError('No fresh accepted scan at snapshot evaluation')
        out['source_age_s_at_snapshot'] = age
        if snapshot.get('pose_status') != 'MATCHED_UNQUALIFIED':
            raise ValueError('No matched relative body pose; origin is only a convention')
        pose, anchor = snapshot.get('diagnostic_pose'), snapshot.get('relative_anchor')
        stamp = snapshot.get('accepted_source_stamp_s')
        if (type(pose) is not dict or set(pose) != {'x', 'y', 'yaw'}
                or not all(_number(v) for v in pose.values())
                or type(anchor) is not dict or anchor.get('qualified') is not False
                or anchor.get('reference_id') != reference
                or anchor.get('transform_current_lidar_to_reference') != pose
                or not _number(stamp, 1e15) or stamp <= 0
                or anchor.get('current_scan_stamp_s') != stamp
                or snapshot.get('last_seen_source_stamp_s') != stamp):
            raise ValueError('Pose and accepted source binding mismatch')
        body = conjugate_lidar_pose(
            {'x_m': pose['x'], 'y_m': pose['y'], 'yaw_rad': pose['yaw']}, transform)
        out['nominal_body_pose'] = body
        raw_grid = snapshot.get('diagnostic_grid')
        if raw_grid is not None:
            grid = _transform_grid(raw_grid, snapshot, transform, out['frame_id'], age)
            out['nominal_grid'] = grid
        if (model_goal is None) != (model_footprint is None):
            raise ValueError('Supply both explicit model goal and footprint')
        if model_goal is not None:
            if out['nominal_grid'] is None:
                raise ValueError('Route probe requires diagnostic grid')
            out['route_probe'] = plan_route(
                out['nominal_grid'], model_footprint,
                [body['x_m'], body['y_m'], body['yaw_rad']], model_goal,
                expected_session=session, expected_frame=out['frame_id'])
        out['status'] = 'PROVISIONAL_PREVIEW_ONLY'
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        # An invalid new update must never leak the previous or partial candidate.
        out.update(status='UNAVAILABLE', reason=str(exc), nominal_body_pose=None,
                   nominal_grid=None, route_probe=None)
    return out


def _transform_grid(grid, snapshot, transform, frame, age):
    if type(grid) is not dict:
        raise ValueError('Invalid grid')
    width, height = grid.get('width'), grid.get('height')
    cells = grid.get('cells')
    if (type(width) is not int or type(height) is not int
            or not 1 <= width <= 1000 or not 1 <= height <= 1000
            or width * height > 200000 or type(cells) is not list
            or len(cells) != width * height
            or any(type(v) is not int or v not in (-1, 100) for v in cells)
            or grid.get('free_cells') != 0 or type(grid.get('free_cells')) is not int):
        raise ValueError('Grid must retain only historical hits and unknown cells')
    if (grid.get('frame_id') != snapshot['frame_id']
            or grid.get('reference_id') != snapshot['reference_id']
            or grid.get('evidence_kind') != 'unqualified_historical_endpoint_hits'
            or 'origin_yaw' in grid):
        raise ValueError('Grid source convention changed')
    resolution, ox, oy = (grid.get(key) for key in ('resolution', 'origin_x', 'origin_y'))
    if not all(_number(v) for v in (resolution, ox, oy)) or not .001 <= resolution <= 1:
        raise ValueError('Invalid grid geometry')
    c, s = math.cos(transform.yaw_rad), math.sin(transform.yaw_rad)
    return dict(
        session=snapshot['session'], frame_id=frame,
        reference_id=snapshot['reference_id'], age_s=age,
        width=width, height=height, resolution=resolution,
        origin_x=c * ox - s * oy + transform.x_m,
        origin_y=s * ox + c * oy + transform.y_m,
        origin_yaw=transform.yaw_rad, cells=list(cells), free_cells=0,
        evidence_kind='unqualified_historical_endpoint_hits',
        geometry_usable=False, motion_authorized=False,
    )
