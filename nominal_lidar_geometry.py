"""Strict hardware-free provisional LD19-to-body SE(2) geometry."""

from dataclasses import dataclass
import math


def _finite(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(float(value)) and abs(float(value)) < 1e6
    except (OverflowError, ValueError):
        return False


def _wrap(angle):
    return (angle + math.pi) % (2 * math.pi) - math.pi


@dataclass(frozen=True)
class NominalTransform:
    reference_id: str
    provenance: str
    x_m: float
    y_m: float
    yaw_rad: float
    uncertainty_rad: object = None
    schema: str = 'toto-nominal-lidar-geometry-v1'
    status: str = 'PROVISIONAL_NOMINAL'
    physical_reference_verified: bool = False
    geometry_qualified: bool = False
    navigation_qualified: bool = False
    motion_authorized: bool = False
    tf_published: bool = False

    def __post_init__(self):
        if self.schema != 'toto-nominal-lidar-geometry-v1' or self.status != 'PROVISIONAL_NOMINAL':
            raise ValueError('forged nominal contract')
        flags = ('physical_reference_verified', 'geometry_qualified',
                 'navigation_qualified', 'motion_authorized', 'tf_published')
        if any(getattr(self, key) is not False for key in flags):
            raise ValueError('forged nominal authority')
        for value in (self.reference_id, self.provenance):
            if (type(value) is not str or not 1 <= len(value) <= 128 or
                    value.strip() != value or not value.isprintable()):
                raise ValueError('invalid provenance')
        if (not all(_finite(value) for value in (self.x_m, self.y_m, self.yaw_rad))
                or abs(self.x_m) > 2 or abs(self.y_m) > 2):
            raise ValueError('invalid nominal geometry')
        if (self.uncertainty_rad is not None and
                (not _finite(self.uncertainty_rad) or self.uncertainty_rad <= 0
                 or self.uncertainty_rad > math.pi)):
            raise ValueError('invalid uncertainty')
        object.__setattr__(self, 'yaw_rad', _wrap(self.yaw_rad))


def build_nominal_transform(config):
    required = {'reference_id', 'provenance', 'x_m', 'y_m', 'yaw_rad', 'uncertainty_rad'}
    if type(config) is not dict or set(config) != required:
        raise ValueError('exact transform config required')
    return NominalTransform(config['reference_id'], config['provenance'], config['x_m'],
                            config['y_m'], config['yaw_rad'], config['uncertainty_rad'])


def _valid_transform(transform):
    if type(transform) is not NominalTransform:
        raise ValueError('frozen NominalTransform required')
    return transform


def transform_scan(scan, transform):
    transform = _valid_transform(transform)
    required = {'ranges', 'angle_min', 'angle_increment', 'range_min', 'range_max', 'frame_id'}
    if (type(scan) is not dict or set(scan) != required or scan['frame_id'] != 'ld19'
            or type(scan['ranges']) is not list or not 50 <= len(scan['ranges']) <= 10000):
        raise ValueError('strict ld19 scan required')
    if (not _finite(scan['angle_min']) or not _finite(scan['angle_increment'])
            or not 0 < scan['angle_increment'] <= .15
            or (len(scan['ranges']) - 1) * scan['angle_increment'] > 2 * math.pi + .01
            or not _finite(scan['range_min']) or not _finite(scan['range_max'])
            or not 0 <= scan['range_min'] < scan['range_max'] <= 100):
        raise ValueError('invalid scan metadata')
    c, s = math.cos(transform.yaw_rad), math.sin(transform.yaw_rad)
    endpoints = []
    for index, distance in enumerate(scan['ranges']):
        if distance is None:
            endpoints.append(None)
            continue
        if (not _finite(distance) or
                not scan['range_min'] <= distance <= scan['range_max']):
            raise ValueError('invalid range')
        angle = scan['angle_min'] + index * scan['angle_increment']
        x, y = distance * math.cos(angle), distance * math.sin(angle)
        endpoints.append({'x_m': c * x - s * y + transform.x_m,
                          'y_m': s * x + c * y + transform.y_m})
    return {'schema': 'toto-nominal-lidar-endpoints-v1',
            'frame_id': 'base_footprint_nominal', 'source_frame': 'ld19',
            'endpoints': endpoints, 'provisional': True,
            'motion_authorized': False, 'tf_published': False}


def conjugate_lidar_pose(pose, transform):
    transform = _valid_transform(transform)
    if (type(pose) is not dict or set(pose) != {'x_m', 'y_m', 'yaw_rad'}
            or not all(_finite(pose[key]) for key in pose)):
        raise ValueError('strict relative pose required')
    angle = pose['yaw_rad']
    ct, st = math.cos(transform.yaw_rad), math.sin(transform.yaw_rad)
    cp, sp = math.cos(angle), math.sin(angle)
    rotated_x = ct * pose['x_m'] - st * pose['y_m']
    rotated_y = st * pose['x_m'] + ct * pose['y_m']
    lever_x = cp * transform.x_m - sp * transform.y_m
    lever_y = sp * transform.x_m + cp * transform.y_m
    return {'x_m': rotated_x + transform.x_m - lever_x,
            'y_m': rotated_y + transform.y_m - lever_y,
            'yaw_rad': _wrap(angle), 'provisional': True,
            'motion_authorized': False, 'tf_published': False}
