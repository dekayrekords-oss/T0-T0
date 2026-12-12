"""Native sensor layers only. No cross-sensor projection or navigation input."""
import math

from near_floor_diagnostics import depth_tiles

FLAGS = dict(geometry_usable=False, coverage_qualified=False,
             localization_qualified=False, navigation_valid=False,
             navigation_qualified=False, motion_authorized=False,
             source_binding_verified=False)


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def native_sensor_layers(depth, tofs, *, expected_tof_identities, backend='numpy'):
    """Consume detached bridge inputs; keep camera pixels and board zones separate.

    Call finish_native_layers after processing to expire these diagnostics.
    Neither a zone nor an image tile is an occupied/free robot-map cell.
    """
    keys = ('width', 'height', 'encoding', 'step', 'is_bigendian', 'frame_id',
            'receipt_age_s', 'source_age_s')
    data, metadata = None, {}
    if type(depth) is dict:
        data = depth.get('data')
        metadata = {key: depth.get(key) for key in keys}
    camera = depth_tiles(data, metadata=metadata, backend=backend)
    layers = {'kinect': camera}
    records = tuple(tofs[:3]) if type(tofs) in (list, tuple) and len(tofs) == 2 else ()
    if len(records) != 2:
        records = ()
    for label in ('robot_left', 'robot_right'):
        layer = dict(native_frame='tof_' + label + '_unverified_row_col',
                     rows=8, cols=8, payload_valid=False, grid_mm=None,
                     valid_cells=0, unknown_cells=64, age_s_at_snapshot=None,
                     orientation_verified=False, common_frame_projection=False,
                     **FLAGS)
        matches = [record for record in records if type(record) is dict
                   and record.get('observed_mount_label') == label]
        if len(matches) == 1:
            record = matches[0]
            age, grid = record.get('age_s'), record.get('grid_mm')
            expected = expected_tof_identities.get(label) if type(expected_tof_identities) is dict else None
            good = (type(expected) is str and record.get('usb_serial') == expected
                    and record.get('fresh') is True and record.get('connected') is True
                    and record.get('location_identified') is True
                    and _number(age) and 0 <= age < 1.
                    and type(grid) is list and len(grid) == 8)
            copied = []
            if good:
                for row in grid[:9]:
                    if type(row) is not list or len(row) != 8:
                        good = False
                        break
                    values = row[:9]
                    if len(values) != 8 or any(v is not None and
                            (type(v) is not int or not 20 <= v <= 3500) for v in values):
                        good = False
                        break
                    copied.append(values)
                good = good and len(copied) == 8
            if good:
                known = sum(v is not None for row in copied for v in row)
                layer.update(payload_valid=True, grid_mm=copied, valid_cells=known,
                             unknown_cells=64-known, age_s_at_snapshot=age,
                             usb_serial=expected, observed_mount_label=label)
        layers['tof_left' if label == 'robot_left' else 'tof_right'] = layer
    return dict(schema='toto-native-obstacle-view-v1', decision='STOP',
                hardware_actuator_connected=False, common_metric_grid=None,
                sources_share_coordinates=False, layers=layers, **FLAGS,
                blockers=['Kinect image tiles are not robot-frame cells',
                          'ToF beam directions and robot transforms unavailable',
                          'Lidar-height endpoint map does not establish near-floor coverage',
                          'No cross-sensor coverage or free-space inference'],
                temporal_note='Ages describe this evaluation only; not a renewable lease')


def finish_native_layers(view, elapsed_s, *, policy_ok, depth_source_age_s=None):
    """Finalize our private, newly built view in place; never cache it for reuse."""
    usable = policy_ok is True and _number(elapsed_s) and elapsed_s >= 0
    camera = view['layers']['kinect']
    if camera['payload_valid']:
        initial = camera['ages_at_input']
        receipt = initial['receipt_age_s'] + elapsed_s if usable else None
        source = initial['source_age_s'] + elapsed_s if usable else None
        if usable and depth_source_age_s is not None:
            usable = _number(depth_source_age_s) and depth_source_age_s >= 0
            if usable:
                source = max(source, depth_source_age_s)
        camera['ages_at_snapshot'] = dict(receipt_age_s=receipt, source_age_s=source)
        if not usable or receipt > .5 or source > .5:
            camera.update(payload_valid=False, tiles=[], valid_pixels=0,
                          unknown_pixels=640*480, reason='Source expired or policy invalid')
    for name in ('tof_left', 'tof_right'):
        layer = view['layers'][name]
        if layer['payload_valid']:
            age = layer['age_s_at_snapshot'] + elapsed_s if usable else None
            layer['age_s_at_snapshot'] = age
            if not usable or age >= 1.:
                layer.update(payload_valid=False, grid_mm=None, valid_cells=0,
                             unknown_cells=64)
    return view
