"""Bounded historical native ToF persistence; never geometry or free space."""
import math

FLAGS = ('geometry_usable', 'coverage_qualified', 'localization_qualified',
         'navigation_valid', 'navigation_qualified', 'motion_authorized',
         'source_binding_verified', 'orientation_verified', 'common_frame_projection')
BASE_FIELDS = ('native_frame', 'rows', 'cols', 'payload_valid', 'grid_mm',
               'valid_cells', 'unknown_cells', 'age_s_at_snapshot') + FLAGS
IDENTITY_FIELDS = ('usb_serial', 'observed_mount_label')


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (ValueError, OverflowError):
        return False


def summarize_native_zones(samples, *, expected_serial, expected_mount,
                           max_age_s=1., persistence_fraction=.8, near_mm=(200, 500)):
    """Count valid payload snapshots only, excluding withheld evaluations.

    Masks describe native row/column return persistence, not physically visible
    space. A threshold <=.5 can mark both known and unknown persistence; neither
    is clearance. Snapshots are not independently identified optical acquisitions.
    Metadata is descriptive historical evidence, not a live lease.
    """
    _require(type(samples) in (list, tuple) and len(samples) <= 4096,
             'Bounded sample list required')
    size = len(samples)
    _require(type(expected_serial) is str and 0 < len(expected_serial) <= 64
             and expected_serial.isprintable() and type(expected_mount) is str
             and expected_mount in ('robot_left', 'robot_right'), 'Invalid expected identity')
    _require(_finite(max_age_s) and 0 < max_age_s <= 1, 'Invalid age limit')
    _require(_finite(persistence_fraction) and 0 < persistence_fraction <= 1,
             'Invalid persistence fraction')
    _require(type(near_mm) in (list, tuple) and len(near_mm) == 2
             and all(type(v) is int for v in near_mm)
             and 20 <= near_mm[0] <= near_mm[1] <= 3500, 'Invalid near band')
    near_mm = tuple(near_mm)
    valid, withheld = [], []
    previous = 0
    for sample in samples:
        _require(type(sample) is dict and len(sample) == 2
                 and 'sequence' in sample and 'layer' in sample, 'Sample schema invalid')
        sequence, layer = sample['sequence'], sample['layer']
        _require(type(sequence) is int and previous < sequence <= 10**9,
                 'Sequence must be bounded positive/increasing')
        previous = sequence
        _require(type(layer) is dict and len(layer) in (len(BASE_FIELDS), len(BASE_FIELDS) + 2)
                 and all(k in layer for k in BASE_FIELDS), 'Native layer schema invalid')
        has_identity = len(layer) == len(BASE_FIELDS) + 2
        _require(not has_identity or all(k in layer for k in IDENTITY_FIELDS),
                 'Native layer has unknown fields')
        layer = {k: layer[k] for k in BASE_FIELDS + (IDENTITY_FIELDS if has_identity else ())}
        _require(type(layer['rows']) is type(layer['cols']) is int
                 and layer['rows'] == layer['cols'] == 8
                 and layer['native_frame'] == 'tof_' + expected_mount + '_unverified_row_col'
                 and type(layer['payload_valid']) is bool, 'Native shape/frame invalid')
        _require(all(layer[k] is False for k in FLAGS), 'Authority/orientation flag changed')
        _require(all(type(layer[k]) is int and 0 <= layer[k] <= 64
                     for k in ('valid_cells', 'unknown_cells'))
                 and layer['valid_cells'] + layer['unknown_cells'] == 64, 'Native counts invalid')
        if has_identity:
            _require(layer['usb_serial'] == expected_serial
                     and layer['observed_mount_label'] == expected_mount, 'Native identity mismatch')
        age = layer['age_s_at_snapshot']
        if not layer['payload_valid']:
            _require(layer['grid_mm'] is None and layer['valid_cells'] == 0
                     and layer['unknown_cells'] == 64, 'Withheld layer kept optical observations')
            _require(age is None or (_finite(age) and 0 <= age <= 1e15),
                     'Withheld age malformed')
            withheld.append(sequence)
            continue
        _require(has_identity and _finite(age) and 0 <= age < max_age_s,
                 'Valid layer identity/age missing or stale')
        grid = layer['grid_mm']
        _require(type(grid) is list and len(grid) == 8, 'Grid shape invalid')
        copied = []
        for row in grid:
            _require(type(row) is list and len(row) == 8, 'Grid row shape invalid')
            values = list(row)
            _require(all(v is None or (type(v) is int and 20 <= v <= 3500) for v in values),
                     'Grid value invalid')
            copied.append(values)
        known = sum(v is not None for row in copied for v in row)
        _require(known == layer['valid_cells'], 'Grid/count conservation failed')
        valid.append((sequence, copied))
    _require(len(samples) == size and len(valid) + len(withheld) == size,
             'Sample list changed while snapshotting')
    n = len(valid)
    threshold = math.ceil(n * persistence_fraction) if n else None
    zones = []
    for index in range(64):
        values = [g[index // 8][index % 8] for _, g in valid]
        known = sum(v is not None for v in values)
        zones.append(dict(image_row=index // 8, image_col=index % 8, known_count=known,
                          unknown_count=n - known,
                          near_count=sum(v is not None and near_mm[0] <= v <= near_mm[1]
                                         for v in values)))
    return dict(schema='toto-native-zone-persistence-v1', decision='STOP',
        actuator_command={'left_m_s': 0., 'right_m_s': 0.}, valid_samples=n,
        withheld_samples=len(withheld), valid_sequences=[seq for seq, _ in valid],
        withheld_sequences=withheld, zones=zones, persistence_fraction=persistence_fraction,
        threshold_samples=threshold, near_mm=list(near_mm),
        persistent_known_mask=([z['known_count'] >= threshold for z in zones] if n else None),
        persistent_unknown_mask=([z['unknown_count'] >= threshold for z in zones] if n else None),
        authority={k: False for k in FLAGS}, hardware_actuator_connected=False,
        common_metric_grid=None, evidence_historical=True, current_freshness_claim=False,
        free_space_inferred=False, physical_blindspot_claim=False)
