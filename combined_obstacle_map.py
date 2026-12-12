"""Strict occupied-only merger for detached model-space obstacle grids."""
import math

MAX_CELLS = 200000
MAX_TEXT = 128
SOURCES = ('lidar', 'kinect', 'tof_left', 'tof_right')
FIELDS = ('source', 'session', 'frame_id', 'reference_id', 'age_s', 'width',
          'height', 'resolution', 'origin_x', 'origin_y', 'origin_yaw',
          'cells', 'binding')


def _finite(v):
    try:
        return type(v) in (int, float) and not isinstance(v, bool) and math.isfinite(v)
    except (OverflowError, ValueError):
        return False


def _text(v):
    return type(v) is str and 0 < len(v) <= MAX_TEXT and v.isprintable()


def _copy_layer(layer, expected):
    if type(layer) is not dict or len(layer) != len(FIELDS) or not all(k in layer for k in FIELDS):
        raise ValueError('layer schema invalid')
    # Fixed probes precede any nested traversal; copies are bounded below.
    snap = {k: layer[k] for k in FIELDS}
    if type(snap['source']) is not str or snap['source'] not in SOURCES:
        raise ValueError('source invalid')
    if any(not _text(snap[k]) for k in ('session', 'frame_id', 'reference_id')):
        raise ValueError('identity invalid')
    if snap['session'] != expected['session'] or snap['frame_id'] != expected['frame_id'] or snap['reference_id'] != expected['reference_id']:
        raise ValueError('layer identity mismatch')
    if not _finite(snap['age_s']) or not 0 <= snap['age_s'] <= expected['max_age']:
        raise ValueError('age invalid')
    w, h = snap['width'], snap['height']
    if type(w) is not int or type(h) is not int or not 1 <= w <= MAX_CELLS or not 1 <= h <= MAX_CELLS or w*h > MAX_CELLS:
        raise ValueError('dimensions invalid')
    if not _finite(snap['resolution']) or not .001 <= snap['resolution'] <= 1:
        raise ValueError('resolution invalid')
    if any(not _finite(snap[k]) or abs(snap[k]) > 10000 for k in ('origin_x', 'origin_y', 'origin_yaw')):
        raise ValueError('origin invalid')
    if abs(snap['origin_yaw']) > math.pi:
        raise ValueError('yaw invalid')
    cells = snap['cells']
    if type(cells) not in (list, tuple) or len(cells) > MAX_CELLS:
        raise ValueError('cells invalid')
    copied = list(cells[:MAX_CELLS + 1])
    if len(copied) != w*h or len(copied) > MAX_CELLS:
        raise ValueError('cells invalid')
    if any(type(c) is not int or c not in (-1, 100) for c in copied):
        raise ValueError('cells must be occupied or unknown')
    b = snap['binding']
    if type(b) is not dict or len(b) != 2 or not ('kind' in b and 'binding_id' in b):
        raise ValueError('binding invalid')
    binding = {'kind': b['kind'], 'binding_id': b['binding_id']}
    if binding['kind'] != 'explicit_model_grid_binding' or not _text(binding['binding_id']):
        raise ValueError('binding invalid')
    snap['cells'] = copied
    snap['binding'] = binding
    return snap


def merge_obstacle_layers(layers, *, expected_session, expected_frame,
                          expected_reference, max_age_s=.5):
    """Merge aligned model grids; never creates free space or authority."""
    out = dict(schema='toto-combined-obstacle-map-v1', decision='STOP', stop=True,
        model_only=True, geometry_usable=False, coverage_qualified=False,
        localization_qualified=False, navigation_valid=False,
        navigation_qualified=False, motion_authorized=False,
        source_binding_verified=False, actuator_command={'left_m_s': 0., 'right_m_s': 0.},
        hardware_actuator_connected=False, status='INCOMPLETE', reason='Missing required source layers', merged_grid=None, received_sources=[],
        missing_sources=list(SOURCES), contributor_hit_counts={}, complete=False,
        limitations=['Model-space consistency only; transforms are not physically verified',
                     'Occupied endpoints only; unknown is never free space',
                     'All four explicit source layers are required for completeness'])
    try:
        if not _text(expected_session) or not _text(expected_frame) or not _text(expected_reference) or not _finite(max_age_s) or not 0 < max_age_s <= .5:
            raise ValueError('merge bounds invalid')
        if type(layers) not in (list, tuple) or len(layers) > 4:
            raise ValueError('layers invalid')
        layer_items = list(layers[:5])
        if len(layer_items) != len(layers) or len(layer_items) > 4:
            raise ValueError('layers invalid')
        expected = dict(session=expected_session, frame_id=expected_frame, reference_id=expected_reference, max_age=max_age_s)
        copied = [_copy_layer(layer, expected) for layer in layer_items]
        names = [x['source'] for x in copied]
        if len(set(names)) != len(names):
            raise ValueError('duplicate source')
        out['received_sources'] = sorted(names, key=SOURCES.index)
        out['missing_sources'] = [s for s in SOURCES if s not in names]
        if not copied:
            return out
        first = copied[0]
        for x in copied[1:]:
            if any(x[k] != first[k] for k in ('session','frame_id','reference_id','width','height','resolution','origin_x','origin_y','origin_yaw')):
                raise ValueError('grid alignment mismatch')
        out['contributor_hit_counts'] = {x['source']: sum(c == 100 for c in x['cells']) for x in copied}
        if len(copied) != 4:
            out['status'] = 'INCOMPLETE'
            out['reason'] = 'Missing required source layers'
            return out
        cells = [100 if any(x['cells'][i] == 100 for x in copied) else -1 for i in range(len(first['cells']))]
        out['merged_grid'] = {k: first[k] for k in FIELDS if k != 'source' and k != 'binding'}
        out['merged_grid'].update(age_s=max(x['age_s'] for x in copied), cells=cells, free_cells=0, evidence_kind='combined_occupied_only_model_space', contributors=list(out['received_sources']))
        out['complete'] = True
        out['status'] = 'COMPLETE'
        out['reason'] = 'All required source layers merged'
        return out
    except (ValueError, TypeError, OverflowError, KeyError):
        out.update(status='INVALID', reason='Invalid or inconsistent source layer', merged_grid=None, received_sources=[], missing_sources=list(SOURCES), contributor_hit_counts={}, complete=False)
        return out
