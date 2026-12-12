"""Conservative occupied-only overlay for the offline Kinect metric projector.

This module adds no provenance, localization, coverage, free-space, or motion
authority.  It only promotes projected endpoint disks to occupied cells.
"""
import math
import time

from kinect_metric_projection import project_depth_points
from kinect_depth_evidence import MAX_BYTES

MAX_CELLS = 200000
MAX_CHECKS = 200000
MAX_COORD = 10000.0


def _num(x):
    try:
        return type(x) in (int, float) and math.isfinite(x)
    except (ValueError, OverflowError):
        return False


def _keys(value, keys):
    # Never traverse caller dictionary keys after a separate mutable length
    # check. Fixed membership probes remain bounded even if its owner grows it.
    return type(value) is dict and len(value) == len(keys) and all(k in value for k in keys)


def _fixed_dict(value, keys):
    if not _keys(value, keys):
        raise ValueError('fixed dictionary schema invalid')
    snapshot = {key:value[key] for key in keys}
    if len(value) != len(keys):
        raise ValueError('dictionary changed during snapshot')
    return snapshot


def _bounded_tuple(value, maximum):
    if type(value) not in (list, tuple) or len(value) > maximum:
        raise ValueError('sequence snapshot bound invalid')
    snapshot = tuple(value[:maximum+1])
    if len(snapshot) > maximum:
        raise ValueError('sequence grew during snapshot')
    return snapshot


def _depth_snapshot(data):
    if type(data) not in (bytes, bytearray):
        raise ValueError('bounded depth buffer required')
    # Acquiring an export prevents a bytearray resize until released. Slice
    # allocation is bounded even if growth happened before acquiring the view.
    with memoryview(data) as view:
        if view.nbytes > MAX_BYTES:
            raise ValueError('depth buffer exceeds bound')
        raw = data if type(data) is bytes else bytes(view[:MAX_BYTES+1])
        if len(raw) > MAX_BYTES or len(raw) != view.nbytes:
            raise ValueError('depth buffer changed during snapshot')
        return raw


def _projection_snapshot(metadata, calibration, expected):
    """Bound shapes BEFORE copying; do not traverse arbitrary nested objects.

    Full values, pins, matrices, modes and byte schemas are then validated by
    the existing projector. Only fixed-size lists/tuples are copied here.
    """
    md = _fixed_dict(metadata, ('serial', 'boot', 'session', 'driver_sha256', 'depth_mode',
                           'width', 'height', 'encoding', 'step', 'is_bigendian',
                           'frame_id', 'receipt_age_s', 'source_age_s'))
    exp = _fixed_dict(expected, ('serial', 'boot', 'session', 'driver_sha256',
                                'model_sha256', 'transform_sha256', 'mount_revision'))
    cal = _fixed_dict(calibration, ('schema', 'serial', 'boot', 'session', 'driver_sha256',
                                   'frame_id', 'depth_mode', 'model', 'transform'))
    model = _fixed_dict(cal['model'], ('kind', 'reference_distance_mm',
                                      'reference_pixel_size_mm'))
    transform = _fixed_dict(cal['transform'], ('kind', 'parent_frame', 'child_frame',
                                              'mount_revision', 'rotation', 'translation_m'))
    rotation = _bounded_tuple(transform['rotation'], 9)
    translation = _bounded_tuple(transform['translation_m'], 3)
    if len(rotation) != 9 or len(translation) != 3:
        raise ValueError('rigid transform shape invalid')
    cal['model'] = model
    transform.update(rotation=rotation, translation_m=translation)
    cal['transform'] = transform
    if any(not _num(md[k]) or md[k] < 0 for k in ('receipt_age_s', 'source_age_s')):
        raise ValueError('depth age missing')
    return md, cal, exp


def _yaw(x):
    return _num(x) and -math.pi <= x <= math.pi


def _clock(clock):
    x = clock()
    if not _num(x) or x < 0 or x > 1e15:
        raise ValueError('invalid clock')
    return float(x)


def overlay_depth_hits(data, pixels, *, grid, pose, metadata, calibration,
                       expected, expected_map_session,
                       expected_map_frame='toto_map', hit_radius_m=.05,
                       clock=time.monotonic):
    """Project depth and atomically overlay conditional endpoints as occupied.

    Unknown/saturated samples are ignored.  No rays are cleared and no cell is
    inferred free; callers must consume this evidence through their durable
    receiver ledger (there is no replay tracker here).
    """
    out = dict(overlay_valid=False, stop=True, decision='STOP', motion_authorized=False,
               navigation_valid=False, source_binding_verified=False,
               geometry_usable=False, coverage_qualified=False, navigation_qualified=False,
               changed_cells=[], checks=0, projected_count=0, unknown_count=0,
               outside_count=0, reason='Overlay unavailable', grid=None,
               limitations=['No height filtering; conservative false positives possible',
                            'Projection pins are consistency checks, not provenance',
                            'Caller must consume through the durable receiver ledger'])
    try:
        started = _clock(clock)
        if (type(expected_map_session) is not str or not 0 < len(expected_map_session) <= 128 or
                type(expected_map_frame) is not str or not 0 < len(expected_map_frame) <= 128 or
                not _num(hit_radius_m) or not 0 <= hit_radius_m <= 1):
            raise ValueError('overlay bounds invalid')
        pose = _fixed_dict(pose, ('session','frame_id','boot','x','y','yaw','age_s'))
        if (pose['session'] != expected_map_session or pose['frame_id'] != expected_map_frame or
            type(pose['boot']) is not str or not 0 < len(pose['boot']) <= 128 or
            type(expected) is not dict or pose['boot'] != expected.get('boot') or
            not all(_num(pose[k]) for k in ('x','y','yaw','age_s')) or
            abs(pose['x']) > MAX_COORD or abs(pose['y']) > MAX_COORD or
            not _yaw(pose['yaw']) or not 0 <= pose['age_s'] <= 1e6):
            raise ValueError('pose contract invalid')
        grid = _fixed_dict(grid, ('session','frame_id','age_s','width','height','resolution',
                                  'origin_x','origin_y','origin_yaw','cells'))
        width, height, res = grid['width'], grid['height'], grid['resolution']
        cells = _bounded_tuple(grid['cells'], MAX_CELLS)
        if (grid['session'] != expected_map_session or grid['frame_id'] != expected_map_frame or
            type(width) is not int or type(height) is not int or not 1 <= width <= MAX_CELLS or
            not 1 <= height <= MAX_CELLS or
            width*height > MAX_CELLS or not _num(res) or not .001 <= res <= 1 or
            type(cells) not in (list, tuple) or len(cells) != width*height or
            any(type(c) is not int or not -1 <= c <= 100 for c in cells) or
            not _num(grid['age_s']) or not 0 <= grid['age_s'] <= 1e6 or
            not all(_num(grid[k]) for k in ('origin_x','origin_y','origin_yaw')) or
            abs(grid['origin_x']) > MAX_COORD or abs(grid['origin_y']) > MAX_COORD or
            not _yaw(grid['origin_yaw'])):
            raise ValueError('grid contract invalid')
        # Snapshot bounded mutable inputs before calling the projector.
        raw = _depth_snapshot(data)
        samples = _bounded_tuple(pixels, 4096)
        if not 1 <= len(samples) <= 4096:
            raise ValueError('pixel sample bound invalid')
        px = tuple(_bounded_tuple(q, 2) for q in samples)
        if any(len(q) != 2 or type(q[0]) is not int or type(q[1]) is not int for q in px):
            raise ValueError('pixel sample shape invalid')
        md, cal, exp = _projection_snapshot(metadata, calibration, expected)
        if pose['boot'] != exp['boot']:
            raise ValueError('snapshotted pose boot mismatch')
        original_depth_age = max(md['receipt_age_s'], md['source_age_s'])
        grid_snapshot = dict(session=grid['session'], frame_id=grid['frame_id'], age_s=grid['age_s'], width=width,
                             height=height, resolution=res, origin_x=grid['origin_x'], origin_y=grid['origin_y'],
                             origin_yaw=grid['origin_yaw'], cells=list(cells))
        pose_snapshot = dict(pose)
        tick_last = [started]
        def tick():
            now = _clock(clock)
            if now < tick_last[0]: raise ValueError('clock moved backwards')
            tick_last[0] = now
            return now
        preproject = tick()
        pre_elapsed = preproject - started
        for key in ('receipt_age_s', 'source_age_s'):
            md[key] += pre_elapsed
        projected = project_depth_points(raw, px, metadata=md, calibration=cal,
                                         expected=exp, clock=tick)
        if not projected.get('projection_valid'):
            raise ValueError('depth projection invalid')
        unknown = sum(p.get('status') == 'unknown' for p in projected.get('points', ()))
        base = [p for p in projected.get('points', ()) if p.get('status') == 'conditional_metric_point'
                and type(p.get('base_xyz_m')) in (list, tuple) and len(p['base_xyz_m']) == 3]
        if len(base) > 4096:
            raise ValueError('projected sample budget exceeded')
        pose, grid = pose_snapshot, grid_snapshot
        co, so = math.cos(pose['yaw']), math.sin(pose['yaw'])
        oc, os = math.cos(grid['origin_yaw']), math.sin(grid['origin_yaw'])
        work = list(grid['cells']); changed = set(); checks = 0; outside = 0
        for point in base:
            bx, by = point['base_xyz_m'][:2]
            if not all(_num(v) and abs(v) <= MAX_COORD for v in (bx, by)):
                raise ValueError('nonfinite endpoint')
            wx, wy = pose['x'] + co*bx - so*by, pose['y'] + so*bx + co*by
            if any(not _num(v) or abs(v) > MAX_COORD for v in (wx, wy)):
                raise ValueError('world endpoint outside supported bounds')
            dx, dy = wx-grid['origin_x'], wy-grid['origin_y']
            x, y = oc*dx + os*dy, -os*dx + oc*dy
            # Expand one cell so exact boundary points (including radius zero)
            # conservatively include both touching closed cells.
            lo, hi = math.floor((x-hit_radius_m)/res)-1, math.floor((x+hit_radius_m)/res)+1
            lr, hr = math.floor((y-hit_radius_m)/res)-1, math.floor((y+hit_radius_m)/res)+1
            if not (0 <= x <= width*res and 0 <= y <= height*res):
                outside += 1
            if hi < 0 or lo >= width or hr < 0 or lr >= height:
                continue
            for row in range(max(0,lr), min(height-1,hr)+1):
                for col in range(max(0,lo), min(width-1,hi)+1):
                    checks += 1
                    if checks > MAX_CHECKS: raise ValueError('overlay cell-check budget exceeded')
                    nearest_x, nearest_y = max(col*res, min(x,(col+1)*res)), max(row*res, min(y,(row+1)*res))
                    # Arithmetic pad only, NOT a calibrated uncertainty bound.
                    if math.hypot(nearest_x-x, nearest_y-y) <= hit_radius_m + 1e-10:
                        idx = row*width+col
                        if work[idx] != 100:
                            work[idx] = 100; changed.add(idx)
        finished = tick()
        if finished < started: raise ValueError('clock moved backwards')
        elapsed = finished-started
        depth_age = original_depth_age + elapsed
        ages = [grid['age_s'] + elapsed, pose['age_s'] + elapsed,
                depth_age]
        if not all(_num(a) and a >= 0 for a in ages) or max(ages) > 1e6: raise ValueError('age invalid')
        if ages[1] > .5 or ages[2] > .5:
            raise ValueError('depth and pose evidence stale')
        if grid['age_s'] + finished-started > 3:
            raise ValueError('map evidence stale')
        out.update(overlay_valid=True, projected_count=len(base), unknown_count=unknown,
                   outside_count=outside, checks=checks, changed_cells=sorted(changed),
                   grid=dict(grid, cells=work, age_s=max(ages)),
                   reason='Occupied endpoint overlay only; no free-space or motion authority')
    except Exception as exc:
        out['reason'] = str(exc) or 'Overlay contract invalid'
    return out
