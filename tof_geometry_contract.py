"""Bounded, offline-only ToF geometry-model contract validation.

This module validates a proposed model manifest; it does not measure sensors,
project ranges, open hardware, or qualify navigation.  A valid manifest is
still explicitly an unverified model.
"""
import hashlib
import json
import math


SCHEMA = 'toto-tof-geometry-contract-v1'
KIND = 'unverified_model'
FRAME = 'base_footprint'
CONVENTION = 'x_forward_y_left_z_up'
RANGE_SEMANTICS = 'unverified_model_slant_range_mm'
ZERO = {'left_m_s': 0., 'right_m_s': 0.}
AUTHORITY = ('motion_authorized', 'navigation_qualified', 'geometry_usable',
             'coverage_qualified', 'localization_qualified',
             'source_binding_verified')
BOARD_IDS = ('1', '2')
BOARD_LABELS = {'1': 'robot_right', '2': 'robot_left'}
PIN_FIELDS = ('usb_serial', 'observed_mount_label', 'source_config_sha256',
              'mount_revision')
CONTRACT_FIELDS = ('schema', 'kind', 'frame_id', 'coordinate_convention',
                   'range_semantics', 'boards')
BOARD_FIELDS = ('board', 'usb_serial', 'observed_mount_label',
                'source_config_sha256', 'mount_revision', 'origin_xyz_m',
                'origin_uncertainty_m', 'ray_uncertainty_rad',
                'range_uncertainty_mm', 'rays', 'evidence_ids')
RAY_FIELDS = ('raw_row', 'raw_col', 'direction_base_xyz',
              'angular_half_width_rad')
MAX_TEXT = 160
MAX_EVIDENCE_IDS = 16


def _number(value):
    try:
        return (type(value) in (int, float) and not isinstance(value, bool)
                and math.isfinite(value))
    except (OverflowError, ValueError):
        return False


def _text(value, *, maximum=MAX_TEXT):
    return type(value) is str and 0 < len(value) <= maximum and value.isprintable()


def _sha256(value):
    return (type(value) is str and len(value) == 64
            and all(char in '0123456789abcdef' for char in value))


def _fixed_dict(value, fields):
    return type(value) is dict and len(value) == len(fields) and all(key in value for key in fields)


def _finite_vector(value, *, maximum):
    return (type(value) is list and len(value) == 3
            and all(_number(item) and abs(item) <= maximum for item in value))


def _copy_ray(ray, expected_row, expected_col):
    if not _fixed_dict(ray, RAY_FIELDS):
        raise ValueError('ray schema invalid')
    row, col = ray['raw_row'], ray['raw_col']
    if (type(row) is not int or type(col) is not int
            or row != expected_row or col != expected_col):
        raise ValueError('ray index invalid')
    direction = ray['direction_base_xyz']
    if not _finite_vector(direction, maximum=1.):
        raise ValueError('ray direction invalid')
    norm = math.sqrt(sum(component * component for component in direction))
    if abs(norm - 1.) > 1e-6:
        raise ValueError('ray direction must be unit length')
    width = ray['angular_half_width_rad']
    if not _number(width) or not 0 < width <= math.pi / 2:
        raise ValueError('ray angular width invalid')
    return dict(raw_row=row, raw_col=col,
                direction_base_xyz=list(direction), angular_half_width_rad=width)


def _copy_board(value):
    if not _fixed_dict(value, BOARD_FIELDS):
        raise ValueError('board schema invalid')
    board = value['board']
    if board not in BOARD_IDS:
        raise ValueError('board invalid')
    if (not _text(value['usb_serial'])
            or value['observed_mount_label'] != BOARD_LABELS[board]
            or not _sha256(value['source_config_sha256'])
            or not _text(value['mount_revision'])):
        raise ValueError('board identity invalid')
    origin = value['origin_xyz_m']
    if not _finite_vector(origin, maximum=10.):
        raise ValueError('origin invalid')
    origin_uncertainty = value['origin_uncertainty_m']
    ray_uncertainty = value['ray_uncertainty_rad']
    range_uncertainty = value['range_uncertainty_mm']
    if (not _number(origin_uncertainty) or not 0 <= origin_uncertainty <= 10
            or not _number(ray_uncertainty) or not 0 <= ray_uncertainty <= math.pi
            or not _number(range_uncertainty) or not 0 <= range_uncertainty <= 10000):
        raise ValueError('uncertainty invalid')
    rays = value['rays']
    if type(rays) is not list or len(rays) != 64:
        raise ValueError('ray count invalid')
    copied_rays = [_copy_ray(ray, index // 8, index % 8)
                   for index, ray in enumerate(rays)]
    evidence = value['evidence_ids']
    if (type(evidence) is not list or not 1 <= len(evidence) <= MAX_EVIDENCE_IDS
            or any(not _text(item) for item in evidence) or len(set(evidence)) != len(evidence)):
        raise ValueError('evidence identifiers invalid')
    return dict(board=board, usb_serial=value['usb_serial'],
                observed_mount_label=value['observed_mount_label'],
                source_config_sha256=value['source_config_sha256'],
                mount_revision=value['mount_revision'], origin_xyz_m=list(origin),
                origin_uncertainty_m=origin_uncertainty,
                ray_uncertainty_rad=ray_uncertainty,
                range_uncertainty_mm=range_uncertainty, rays=copied_rays,
                evidence_ids=list(evidence))


def _copy_contract(contract):
    if not _fixed_dict(contract, CONTRACT_FIELDS):
        raise ValueError('contract schema invalid')
    if (contract['schema'] != SCHEMA or contract['kind'] != KIND
            or contract['frame_id'] != FRAME
            or contract['coordinate_convention'] != CONVENTION
            or contract['range_semantics'] != RANGE_SEMANTICS):
        raise ValueError('contract identity invalid')
    boards = contract['boards']
    if type(boards) is not list or len(boards) != len(BOARD_IDS):
        raise ValueError('board count invalid')
    copied = [_copy_board(board) for board in boards]
    if {board['board'] for board in copied} != set(BOARD_IDS):
        raise ValueError('board identity duplicate or missing')
    if len({board['usb_serial'] for board in copied}) != len(copied):
        raise ValueError('serial identity duplicate')
    if len({board['observed_mount_label'] for board in copied}) != len(copied):
        raise ValueError('mount identity duplicate')
    return dict(schema=SCHEMA, kind=KIND, frame_id=FRAME,
                coordinate_convention=CONVENTION, range_semantics=RANGE_SEMANTICS,
                boards=copied)


def _copy_expected(expected):
    fields = ('schema', 'kind', 'frame_id', 'coordinate_convention',
              'range_semantics', 'manifest_sha256', 'pins')
    if not _fixed_dict(expected, fields):
        raise ValueError('expected schema invalid')
    if (expected['schema'] != SCHEMA or expected['kind'] != KIND
            or expected['frame_id'] != FRAME
            or expected['coordinate_convention'] != CONVENTION
            or expected['range_semantics'] != RANGE_SEMANTICS
            or not _sha256(expected['manifest_sha256'])):
        raise ValueError('expected identity invalid')
    pins = expected['pins']
    if type(pins) is not dict or len(pins) != len(BOARD_IDS) or set(pins) != set(BOARD_IDS):
        raise ValueError('expected board pins invalid')
    copied = {}
    for board in BOARD_IDS:
        pin = pins[board]
        if not _fixed_dict(pin, PIN_FIELDS):
            raise ValueError('expected pin schema invalid')
        if (not _text(pin['usb_serial'])
                or pin['observed_mount_label'] != BOARD_LABELS[board]
                or not _sha256(pin['source_config_sha256'])
                or not _text(pin['mount_revision'])):
            raise ValueError('expected pin invalid')
        copied[board] = {field: pin[field] for field in PIN_FIELDS}
    if len({pin['usb_serial'] for pin in copied.values()}) != len(copied):
        raise ValueError('expected serial identity duplicate')
    if len({pin['observed_mount_label'] for pin in copied.values()}) != len(copied):
        raise ValueError('expected mount identity duplicate')
    return dict(schema=SCHEMA, kind=KIND, frame_id=FRAME,
                coordinate_convention=CONVENTION, range_semantics=RANGE_SEMANTICS,
                manifest_sha256=expected['manifest_sha256'], pins=copied)


def manifest_digest(contract):
    """Return a canonical SHA-256 only for a bounded, syntactically valid model."""
    copied = _copy_contract(contract)
    encoded = json.dumps(copied, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=True, allow_nan=False).encode('ascii')
    return hashlib.sha256(encoded).hexdigest()


def _stopped(reason, *, contract_valid=False, manifest_sha256=None, manifest=None):
    out = dict(schema='toto-tof-geometry-contract-result-v1', decision='STOP', stop=True,
               actuator_command=dict(ZERO), hardware_actuator_connected=False,
               common_metric_grid=None, model_only=True, contract_valid=contract_valid,
               manifest_sha256=manifest_sha256, manifest=manifest, reason=reason,
               provenance='UNVERIFIED_MODEL')
    out.update({field: False for field in AUTHORITY})
    return out


def validate_tof_geometry(contract, *, expected):
    """Validate exact model pins and return STOP-only detached model evidence.

    No result from this function constitutes measured source binding, geometry,
    coverage, navigation, or motion authority.
    """
    if contract is None:
        return _stopped('missing geometry')
    try:
        expected_copy = _copy_expected(expected)
        copied = _copy_contract(contract)
        digest = manifest_digest(copied)
        if digest != expected_copy['manifest_sha256']:
            raise ValueError('manifest hash mismatch')
        for board in copied['boards']:
            if any(board[field] != expected_copy['pins'][board['board']][field]
                   for field in PIN_FIELDS):
                raise ValueError('board pin mismatch')
        return _stopped('valid unverified model only', contract_valid=True,
                        manifest_sha256=digest, manifest=copied)
    except (ValueError, TypeError, OverflowError, KeyError):
        return _stopped('invalid geometry contract')
