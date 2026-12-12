"""Offline native coverage diagnostics. No sensor, ROS, TF, map or motor access.

Archive SHA/boot/fault pins check saved claims, not physical provenance. Native
no-return persistence is NOT a robot-space blind spot or a free-space mask.
"""
import hashlib
import json
import math
import uuid

from native_zone_coverage import summarize_native_zones

MAX_BYTES = 16 * 1024 * 1024
MAX_LINE = 256 * 1024
MAX_RECORDS = 90
AUTHORITY = ('geometry_usable', 'coverage_qualified', 'localization_qualified',
             'navigation_qualified', 'motion_authorized', 'source_binding_verified')
IDENTITIES = {'robot_right': 'E66554A14B174023', 'robot_left': 'E66554A14B623A23'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (ValueError, OverflowError):
        return False


def digest(value):
    return (type(value) is str and len(value) == 64 and
            all(c in '0123456789abcdef' for c in value))


def false_flags(value, flags=AUTHORITY):
    require(type(value) is dict and all(value.get(k) is False for k in flags),
            'Unqualified diagnostic flags missing or changed')


def zero(command):
    require(type(command) is dict and len(command) == 2 and
            all(finite(command.get(k)) and command[k] == 0
                for k in ('left_m_s', 'right_m_s')), 'Nonzero/malformed actuator command')


def _object(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, 'Duplicate JSON key')
        out[key] = value
    return out


def _constant(value):
    raise ValueError('Nonfinite JSON constant')


def _reject_authority_claims(records):
    """Reject embedded positive authority/clearance claims, even in unused layers."""
    forbidden = AUTHORITY + ('navigation_valid', 'localization_valid',
        'common_frame_projection', 'orientation_verified', 'free_space_inferred',
        'physical_blindspot_claim', 'current_freshness_claim')
    stack = [(record, 0) for record in records]
    visited = 0
    while stack:
        value, depth = stack.pop()
        visited += 1
        require(depth <= 32 and visited <= 1000000, 'Archive nesting/work bound exceeded')
        if type(value) is dict:
            require(len(value) <= 512, 'Archive object bound exceeded')
            for key, child in value.items():
                if key in forbidden:
                    require(child is False, 'Embedded authority/freshness/clearance claim')
                if key == 'common_metric_grid':
                    require(child is None, 'Embedded common metric grid')
                if key == 'free_cells':
                    require(type(child) is int and child == 0, 'Embedded free-space cells')
                if type(child) in (dict, list):
                    stack.append((child, depth + 1))
        elif type(value) is list:
            require(len(value) <= 200000, 'Archive list bound exceeded')
            stack.extend((child, depth + 1) for child in value if type(child) in (dict, list))


def _validate_lidar_link(layer):
    fields = ('native_frame', 'reference_id', 'artifact_field', 'current_scan_fresh',
              'source_age_s_at_snapshot', 'historical_occupied_cells', 'free_cells',
              'common_frame_projection', 'geometry_usable', 'coverage_qualified',
              'navigation_qualified', 'motion_authorized')
    require(type(layer) is dict and len(layer) == len(fields) and
            all(k in layer for k in fields), 'Lidar native-link schema invalid')
    for key in ('native_frame',):
        require(type(layer[key]) is str and 0 < len(layer[key]) <= 256 and
                layer[key].isprintable(), 'Lidar link identity invalid')
    require(layer['native_frame'].startswith('unqualified_lidar_reference/') and
            layer['artifact_field'] == 'lidar_mapping_diagnostic' and
            type(layer['current_scan_fresh']) is bool, 'Lidar link frame invalid')
    age = layer['source_age_s_at_snapshot']
    require(age is None or (finite(age) and 0 <= age <= 1e15), 'Lidar saved age invalid')
    require(type(layer['historical_occupied_cells']) is int and
            0 <= layer['historical_occupied_cells'] <= 200000, 'Lidar link count invalid')
    reference = layer['reference_id']
    if reference is None:
        require(layer['current_scan_fresh'] is False and age is None and
                layer['historical_occupied_cells'] == 0, 'Uninitialized lidar link retained observations')
    else:
        require(type(reference) is str and 0 < len(reference) <= 256 and reference.isprintable(),
                'Lidar saved reference invalid')
    if layer['current_scan_fresh']:
        require(finite(age) and 0 <= age <= .5, 'Fresh lidar link age invalid')
    false_flags(layer, ('common_frame_projection', 'geometry_usable',
                       'coverage_qualified', 'navigation_qualified', 'motion_authorized'))
    require(type(layer['free_cells']) is int and layer['free_cells'] == 0, 'Lidar link cleared cells')


def load_archive(raw, *, expected_sha256, expected_boot, expected_fault_sha256):
    """Hash-bind and validate a bounded saved shadow stream, never renew ages."""
    require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, 'Archive size/type invalid')
    require(digest(expected_sha256) and digest(expected_fault_sha256), 'SHA pins missing')
    try:
        require(type(expected_boot) is str and str(uuid.UUID(expected_boot)) == expected_boot,
                'Boot pin invalid')
    except (ValueError, AttributeError, TypeError):
        raise ValueError('Boot pin invalid') from None
    require(hashlib.sha256(raw).hexdigest() == expected_sha256, 'Archive SHA mismatch')
    lines = raw.splitlines()
    require(3 <= len(lines) <= MAX_RECORDS + 2 and
            all(0 < len(line) <= MAX_LINE for line in lines), 'Record bounds invalid')
    try:
        records = [json.loads(line, object_pairs_hook=_object, parse_constant=_constant)
                   for line in lines]
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ValueError('Archive JSON rejected') from None
    require(all(type(item) is dict for item in records), 'Record type invalid')
    _reject_authority_claims(records)
    rows, summary, final = records[:-2], records[-2], records[-1]
    require(summary.get('schema') == 'toto-live-sensor-shadow-summary-v1' and
            final.get('schema') == 'toto-live-lidar-map-artifact-v1', 'Final records missing')
    require(type(summary.get('records')) is int and summary['records'] == len(rows),
            'Summary count mismatch')
    require(finite(summary.get('elapsed_s')) and 0 < summary['elapsed_s'] <= 46,
            'Duration invalid')
    require(final.get('boot') == expected_boot and
            final.get('native_fault_sha256') == expected_fault_sha256, 'Saved boot/fault mismatch')
    for item in (summary, final):
        require(item.get('decision') == 'STOP', 'Non-STOP final record')
        zero(item.get('actuator'))
    require(summary.get('runtime_unchanged') is True and summary.get('motion_enabled') is False
            and type(summary.get('application_publishers_created')) is int
            and summary['application_publishers_created'] == 0
            and summary.get('serial_opened') is False
            and summary.get('hardware_actuator_connected') is False, 'Runtime boundary changed')
    require(final.get('motion_authorized') is final.get('source_binding_verified') is False,
            'Final authority changed')
    last_time = None
    for sequence, row in enumerate(rows, 1):
        require(row.get('schema') == 'toto-live-sensor-shadow-v1' and
                type(row.get('sequence')) is int and row['sequence'] == sequence,
                'Row schema/sequence invalid')
        stamp = row.get('captured_at_monotonic')
        require(finite(stamp) and 0 <= stamp <= 1e15 and
                (last_time is None or stamp > last_time), 'Capture time reversed')
        last_time = stamp
        false_flags(row)
        require(row.get('decision') == 'STOP' and row.get('stop') is True and
                row.get('bridge_fault') is None, 'Bridge fault or non-STOP row')
        # Preserve stopped planner faults; do not erase them to analyze returns.
        planner_fault = row.get('planner_fault')
        require(planner_fault is None or (type(planner_fault) is str and
                0 < len(planner_fault) <= 256 and planner_fault.isprintable()),
                'Planner fault metadata malformed')
        require(all(row.get(k) is False for k in
                    ('device_opened', 'serial_opened', 'hardware_actuator_connected')),
                'Hardware boundary changed')
        zero(row.get('actuator_command'))
        view = row.get('native_obstacle_view')
        false_flags(view)
        require(view.get('schema') == 'toto-native-obstacle-view-v1' and
                view.get('decision') == 'STOP' and view.get('common_metric_grid') is None and
                view.get('sources_share_coordinates') is False and
                view.get('hardware_actuator_connected') is False, 'Native view boundary changed')
        layers = view.get('layers')
        require(type(layers) is dict and 3 <= len(layers) <= 4 and
                set(layers) in ({'kinect', 'tof_left', 'tof_right'},
                               {'kinect', 'tof_left', 'tof_right', 'lidar'}), 'Native layers invalid')
        if 'lidar' in layers:
            _validate_lidar_link(layers['lidar'])
    return rows, summary, final


def summarize_depth_tiles(samples, persistence_fraction=.8):
    """Separate withheld evaluations from optical no-returns in native tiles."""
    require(type(samples) in (list, tuple) and 0 < len(samples) <= MAX_RECORDS,
            'Depth sample bounds invalid')
    require(finite(persistence_fraction) and 0 < persistence_fraction <= 1,
            'Persistence fraction invalid')
    valid, withheld = [], []
    for sample in samples:
        sequence, layer = sample['sequence'], sample['native_obstacle_view']['layers']['kinect']
        false_flags(layer, AUTHORITY + ('navigation_valid', 'localization_valid',
                                       'common_frame_projection'))
        require(layer.get('schema') == 'toto-native-depth-tiles-v1' and
                layer.get('native_frame') == 'kinect_depth_optical_frame', 'Native depth frame invalid')
        for key, expected in (('rows', 15), ('cols', 20), ('total_pixels', 307200)):
            require(type(layer.get(key)) is int and layer[key] == expected, 'Depth dimensions invalid')
        require(type(layer.get('payload_valid')) is bool, 'Depth validity flag invalid')
        for key in ('valid_pixels', 'unknown_pixels'):
            require(type(layer.get(key)) is int and 0 <= layer[key] <= 307200,
                    'Depth pixel count invalid')
        require(layer['valid_pixels'] + layer['unknown_pixels'] == 307200,
                'Depth pixel conservation failed')
        tiles = layer.get('tiles')
        require(type(tiles) is list and len(tiles) <= 300, 'Tile bounds invalid')
        if not layer['payload_valid']:
            require(not tiles and layer['valid_pixels'] == 0, 'Withheld depth retained observations')
            withheld.append(sequence)
            continue
        require(len(tiles) == 300, 'Valid depth tile count invalid')
        for name in ('ages_at_input', 'ages_at_snapshot'):
            ages = layer.get(name)
            require(type(ages) is dict and len(ages) == 2 and
                    all(finite(ages.get(k)) and 0 <= ages[k] <= .5
                        for k in ('receipt_age_s', 'source_age_s')), 'Depth age invalid')
        require(all(layer['ages_at_snapshot'][k] >= layer['ages_at_input'][k]
                    for k in ('receipt_age_s', 'source_age_s')), 'Depth age reversed')
        fields = ('image_row', 'image_col', 'total_pixels', 'valid_pixels',
                  'unknown_pixels', 'min_depth_mm', 'max_depth_mm', 'near_800_1500_count')
        snapshot = []
        for index, tile in enumerate(tiles):
            require(type(tile) is dict and len(tile) == len(fields) and
                    all(k in tile for k in fields), 'Tile schema invalid')
            require(all(type(tile[k]) is int for k in fields[:5]) and
                    tile['image_row'] == index // 20 and tile['image_col'] == index % 20 and
                    tile['total_pixels'] == 1024, 'Tile native coordinates invalid')
            known, unknown, near = tile['valid_pixels'], tile['unknown_pixels'], tile['near_800_1500_count']
            require(0 <= known <= 1024 and 0 <= unknown <= 1024 and known + unknown == 1024 and
                    type(near) is int and 0 <= near <= known, 'Tile count invalid')
            lo, hi = tile['min_depth_mm'], tile['max_depth_mm']
            if known:
                require(type(lo) is int and type(hi) is int and 1 <= lo <= hi <= 9999,
                        'Tile extrema invalid')
            else:
                require(lo is hi is None and near == 0, 'Unknown tile has measured range')
            snapshot.append((known, unknown))
        require(sum(t[0] for t in snapshot) == layer['valid_pixels'] and
                sum(t[1] for t in snapshot) == layer['unknown_pixels'], 'Tile conservation failed')
        valid.append((sequence, snapshot))
    n = len(valid)
    threshold = math.ceil(n * persistence_fraction) if n else None
    counts = [sum(tiles[i][0] == 0 for _, tiles in valid) for i in range(300)]
    return dict(valid_samples=n, withheld_samples=len(withheld),
                valid_sequences=[sequence for sequence, _ in valid], withheld_sequences=withheld,
                persistence_fraction=persistence_fraction, threshold_samples=threshold,
                fully_unknown_tile_counts=counts,
                persistent_fully_unknown_tile_mask=([v >= threshold for v in counts] if n else None),
                native_frame='kinect_depth_optical_frame', physical_floor_identified=False,
                raw_depth_archived=False, common_frame_projection=False)


def analyze_native_coverage(raw, *, expected_sha256, expected_boot,
                            expected_fault_sha256, expected_tof_identities,
                            persistence_fraction=.8):
    """Return detached historical diagnostics only; never a planner input."""
    require(type(expected_tof_identities) is dict and len(expected_tof_identities) == 2 and
            expected_tof_identities == IDENTITIES, 'Explicit native ToF identities required')
    rows, summary, final = load_archive(raw, expected_sha256=expected_sha256,
        expected_boot=expected_boot, expected_fault_sha256=expected_fault_sha256)
    tof = {}
    for name, label in (('tof_left', 'robot_left'), ('tof_right', 'robot_right')):
        samples = [{'sequence': row['sequence'], 'layer': row['native_obstacle_view']['layers'][name]}
                   for row in rows]
        tof[name] = summarize_native_zones(samples, expected_serial=expected_tof_identities[label],
            expected_mount=label, persistence_fraction=persistence_fraction)
    return dict(schema='toto-offline-native-coverage-replay-v1', evidence_historical=True,
        input_sha256=expected_sha256, saved_boot=final['boot'],
        saved_fault_sha256=final['native_fault_sha256'], records=len(rows),
        elapsed_s_at_capture=summary['elapsed_s'], tof=tof,
        saved_planner_faults=list(dict.fromkeys(row['planner_fault'] for row in rows
                                               if row['planner_fault'] is not None)),
        kinect=summarize_depth_tiles(rows, persistence_fraction),
        decision='STOP', actuator_command={'left_m_s': 0., 'right_m_s': 0.},
        hardware_actuator_connected=False, common_metric_grid=None,
        **{key: False for key in AUTHORITY}, current_freshness_claim=False,
        physical_blindspot_claim=False, free_space_inferred=False,
        alignment_status='BLOCKED_MISSING_GEOMETRY',
        missing_geometry=['ToF zone directions, angular support and optical origins',
                          'Source-bound sensor-to-body transforms and uncertainty bounds',
                          'Near-floor and full swept-volume observation/occlusion acceptance'],
        limitations=['Native row/column masks are not robot-space visibility or clearance',
                     'Unknown returns and withheld samples never establish free space',
                     'Archive pins check saved claims, not authenticated hardware provenance',
                     'Ages were valid only at capture, never renewable live leases',
                     'Evaluation snapshots lack independent acquisition/counter identity',
                     'No raw camera bytes or calibrated multi-sensor common frame are reconstructed'])
