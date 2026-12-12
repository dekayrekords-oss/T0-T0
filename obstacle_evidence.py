"""Pure bounded sensor evidence; unknown is never free and no output drives motors."""
import math

LABELS = {'1': 'robot_right', '2': 'robot_left'}

def finite(v):
    try:
        return type(v) in (int, float) and math.isfinite(v)
    except (ValueError, OverflowError):
        return False

def age_ok(v, limit):
    return finite(v) and 0 <= v < limit

def scalar_text(v):
    return v if type(v) is str and 0 < len(v) <= 128 else None

def assess_sensor_payloads(state, *, expected_boot, expected_tof_identities,
                           scan_max_age=.5, tof_max_age=1.):
    reasons = []
    scan_out = dict(valid=False, frame='raw lidar sensor frame', total_rays=0,
                    known_rays=0, unknown_rays=0, usable_fraction=0.,
                    minimum_distance_m=None, threshold_near_count=0,
                    complete_observed_coverage=False)
    tof_out = dict(valid=False, sensors=[], total_cells=128, known_cells=0,
                   unknown_cells=128, usable_fraction=0.,
                   minimum_distance_mm_by_board={}, complete_observed_coverage=False)
    limits_ok = (finite(scan_max_age) and 0 < scan_max_age <= .5
                 and finite(tof_max_age) and 0 < tof_max_age <= 1.)
    if not limits_ok:
        reasons.append('Invalid sensor age limits')
    if type(state) is not dict:
        reasons.append('Dashboard state is missing or malformed')
        state = {}
    scan = state.get('scan')
    if type(scan) is not dict:
        reasons.append('Valid scan evidence unavailable')
    else:
        ranges = scan.get('ranges')
        shape = type(ranges) is list and 50 <= len(ranges) <= 10000
        metadata = (limits_ok and finite(scan.get('angle_min'))
                    and abs(scan['angle_min']) <= 2*math.pi
                    and finite(scan.get('angle_increment'))
                    and scan['angle_increment'] != 0
                    and age_ok(scan.get('age_s'), scan_max_age))
        if not shape or not metadata:
            reasons.append('Invalid scan shape, metadata or freshness')
        elif abs(scan['angle_increment'])*(len(ranges)-1) > 2*math.pi+.1:
            reasons.append('Scan angular span exceeds a full turn')
        else:
            known = [x for x in ranges if finite(x) and 0 < x <= 100]
            malformed = any(x is not None and not (finite(x) and 0 < x <= 100)
                            for x in ranges)
            scan_out.update(valid=not malformed, total_rays=len(ranges),
                            known_rays=len(known), unknown_rays=len(ranges)-len(known),
                            usable_fraction=len(known)/len(ranges))
            if malformed:
                reasons.append('Malformed lidar range; distances not accepted')
            elif known:
                scan_out.update(minimum_distance_m=min(known),
                                threshold_near_count=sum(x <= .4 for x in known))
            scan_out['complete_observed_coverage'] = not malformed and len(known) == len(ranges)
            if len(known) < len(ranges):
                reasons.append('Unknown lidar rays are not free space')
    expected = expected_tof_identities
    expected_ok = (type(expected) is dict and len(expected) == 2
                   and set(expected) == set(LABELS.values())
                   and all(scalar_text(v) is not None for v in expected.values())
                   and len(set(expected.values())) == 2)
    if not expected_ok:
        reasons.append('Two unique labelled ToF serial identities required')
    tofs = state.get('tof')
    shape_ok = type(tofs) is list and len(tofs) == 2
    if not shape_ok:
        reasons.append('Exactly two ToF board entries required')
    seen_boards, seen_serials = set(), set()
    all_valid = limits_ok and expected_ok and shape_ok
    for item in tofs if shape_ok else []:
        if type(item) is not dict:
            all_valid = False
            reasons.append('Malformed ToF board entry')
            continue
        board, serial, label = (scalar_text(item.get(k)) for k in
                                ('board', 'usb_serial', 'observed_mount_label'))
        entry = dict(board=board, usb_serial=serial, observed_mount_label=label,
                     frame='raw ToF board row/column frame', valid=False,
                     known_cells=0, unknown_cells=64, minimum_distance_mm=None)
        tof_out['sensors'].append(entry)
        grid = item.get('grid_mm')
        grid_ok = (type(grid) is list and len(grid) == 8
                   and all(type(row) is list and len(row) == 8 for row in grid))
        if grid_ok:
            grid_ok = all(x is None or (type(x) is int and 20 <= x <= 3500)
                          for row in grid for x in row)
        flags_ok = all(k not in item or type(item[k]) is bool
                       for k in ('orientation_verified', 'navigation_enabled'))
        valid = (limits_ok and expected_ok and board in LABELS
                 and label == LABELS[board] and serial == expected.get(label)
                 and board not in seen_boards and serial not in seen_serials
                 and item.get('fresh') is True and item.get('connected') is True
                 and item.get('location_identified') is True
                 and age_ok(item.get('age_s'), tof_max_age) and grid_ok and flags_ok)
        if not valid:
            all_valid = False
            reasons.append('ToF identity, freshness, flags or nested 8x8 grid invalid')
            continue
        seen_boards.add(board)
        seen_serials.add(serial)
        known = [x for row in grid for x in row if x is not None]
        entry.update(valid=True, known_cells=len(known), unknown_cells=64-len(known),
                     minimum_distance_mm=min(known) if known else None)
        tof_out['known_cells'] += len(known)
        if known:
            tof_out['minimum_distance_mm_by_board'][board] = min(known)
    tof_out['valid'] = bool(all_valid and seen_boards == set(LABELS))
    tof_out['unknown_cells'] = 128-tof_out['known_cells']
    tof_out['usable_fraction'] = tof_out['known_cells']/128
    tof_out['complete_observed_coverage'] = tof_out['valid'] and tof_out['known_cells'] == 128
    if not tof_out['valid']:
        reasons.append('Expected unique ToF boards are not all valid')
    if tof_out['unknown_cells']:
        reasons.append('Unknown ToF cells are not free space')
    if type(expected_boot) is not str or not 0 < len(expected_boot) <= 64:
        reasons.append('Expected boot evidence unavailable')
    reasons.extend(('Dashboard omits source boot IDs; source boot binding not independently verified',
                    'Calibrated lidar and ToF extrinsics unavailable',
                    'Metric depth geometry unavailable'))
    return dict(motion_authorized=False, navigation_valid=False, geometry_usable=False,
                valid=False, sensor_payloads_valid=scan_out['valid'] and tof_out['valid'],
                source_boot_binding_verified=False, reasons=list(dict.fromkeys(reasons)),
                scan=scan_out, tof=tof_out,
                rgb_depth=dict(freshness_only=True, geometry_usable=False))
