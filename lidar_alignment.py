"""Offline planar-panel yaw candidates, never runtime transforms or authority.

Raw-lidar selection and physical panel reference must be independent of the
fitted yaw. Low residuals cannot identify a panel or certify its reference.
This assumes a level scan plane/vertical panel: roll, pitch, translation,
height, sensor bias and real stationarity remain unqualified.
"""
import hashlib
import json
import math
import numpy as np

SCHEMA = 'toto-lidar-panel-yaw-diagnostic-v1'
MAX_RECORDS, MAX_RAYS = 40, 10000
EPS = 1e-9


def wrap(angle):
    return (angle+math.pi) % (2*math.pi)-math.pi


def finite(value):
    if type(value) not in (float, int):
        return False
    try:
        return math.isfinite(value) and abs(value) < 1e12
    except OverflowError:
        return False


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def result():
    return dict(schema=SCHEMA, status='REJECTED', reason='Input not evaluated',
        qualified=False, geometry_qualified=False, navigation_qualified=False,
        source_binding_verified=False, motion_authorized=False, tf_published=False,
        physical_stationarity_verified=False, physical_target_identified=False,
        physical_reference_verified=False, evidence_kind='offline_diagnostic',
        freshness_scope='at_capture_only_not_current', yaw_candidate_rad=None,
        source_sha256=None, reference_sha256=None, selection_sha256=None, frames=[],
        unobserved=['translation', 'roll', 'pitch', 'height', 'sensor_systematic_error',
                    'physical_stationarity', 'target_identity', 'reference_accuracy'],
        uncertainty_components=None)


def validate(records, selection, reference):
    require(type(records) is list and 8 <= len(records) <= MAX_RECORDS, 'Need 8..40 scan records')
    sk = {'center_rad', 'half_width_rad', 'range_min_m', 'range_max_m'}
    require(type(selection) is dict and set(selection) == sk, 'Explicit raw-lidar selection required')
    require(all(finite(selection[k]) for k in sk), 'Selection must be finite numeric values')
    require(-math.pi <= selection['center_rad'] <= math.pi and
            .08 <= selection['half_width_rad'] <= .6 and
            .2 <= selection['range_min_m'] < selection['range_max_m'] <= 3., 'Selection outside bounds')
    rk = {'reference_id', 'method', 'panel_id', 'body_normal_rad', 'uncertainty_rad',
          'panel_side', 'normal_convention'}
    require(type(reference) is dict and set(reference) == rk, 'Independent panel reference required')
    require(all(type(reference[k]) is str and 1 <= len(reference[k]) <= 128 and
                reference[k].strip() == reference[k] and reference[k].isprintable()
                for k in ('reference_id', 'method', 'panel_id')), 'Invalid reference provenance')
    require(reference['normal_convention'] == 'from_robot_toward_panel' and
            type(reference['panel_side']) is str and reference['panel_side'] == 'front' and
            finite(reference['body_normal_rad']) and abs(reference['body_normal_rad']) <= math.pi/3
            and finite(reference['uncertainty_rad']) and
            0 < reference['uncertainty_rad'] <= math.radians(5), 'Invalid front-side reference/uncertainty')
    first = previous = None
    for record in records:
        require(type(record) is dict and set(record) ==
                {'scan', 'source_now_s', 'receipt_monotonic_s'}, 'Malformed scan record')
        wall, mono = record['source_now_s'], record['receipt_monotonic_s']
        require(finite(wall) and finite(mono) and wall > 0 and mono >= 0, 'Invalid capture clocks')
        s = record['scan']
        keys = {'ranges', 'angle_min', 'angle_increment', 'range_min', 'range_max',
                'frame_id', 'source_stamp_s', 'scan_time'}
        require(type(s) is dict and set(s) == keys and s['frame_id'] == 'ld19', 'Malformed/wrong-frame scan')
        require(all(finite(s[k]) for k in keys-{'ranges', 'frame_id'}), 'Invalid scan metadata')
        raw = s['ranges']
        require(type(raw) is list and 50 <= len(raw) <= MAX_RAYS, 'Invalid ray count')
        require(-2*math.pi <= s['angle_min'] <= 2*math.pi and 0 < s['angle_increment'] <= .15
                and (len(raw)-1)*s['angle_increment'] <= 2*math.pi+.01
                and 0 <= s['range_min'] < s['range_max'] <= 100., 'Invalid scan geometry')
        require(0 <= s['scan_time'] <= .5 and 0 < s['source_stamp_s'] <= wall and
                wall-s['source_stamp_s']+s['scan_time'] <= .5+EPS, 'Stale/future source at capture')
        require(all(v is None or finite(v) for v in raw), 'Malformed range value')
        if previous is not None:
            require(s['source_stamp_s'] > previous['scan']['source_stamp_s'] and
                    wall > previous['source_now_s'] and mono > previous['receipt_monotonic_s'],
                    'Repeated/backward source or receipt clock')
            require(abs((wall-first['source_now_s'])-(mono-first['receipt_monotonic_s'])) <= .05+EPS,
                    'Capture clock drift/discontinuity')
        else:
            first = record
        previous = record
    duration = records[-1]['receipt_monotonic_s']-records[0]['receipt_monotonic_s']
    require(.7-EPS <= duration <= 8.+EPS, 'Insufficient/excessive capture duration')


def line_fit(points):
    mean = np.mean(points, axis=0)
    _, _, axes = np.linalg.svd(points-mean, full_matrices=False)
    tangent = axes[0]
    normal = np.array([-tangent[1], tangent[0]])
    rho = float(normal @ mean)
    if rho < 0:
        normal, rho = -normal, -rho
    residual = (points-mean) @ normal
    span = float(np.ptp((points-mean) @ tangent))
    return normal, rho, span, float(np.sqrt(np.mean(residual**2))), float(np.max(np.abs(residual)))


def fit_frame(scan, selection, reference):
    center, half = selection['center_rad'], selection['half_width_rad']
    sector = sorted((wrap(scan['angle_min']+i*scan['angle_increment']-center), i, value)
                    for i, value in enumerate(scan['ranges'])
                    if abs(wrap(scan['angle_min']+i*scan['angle_increment']-center)) <= half)
    require(len(sector) >= 12, 'Too few sector rays')
    require(sector[0][0] <= -half+1.5*scan['angle_increment']+EPS and
            sector[-1][0] >= half-1.5*scan['angle_increment']-EPS,
            'Requested sector edge coverage is unknown')
    require(all(b[0]-a[0] <= 1.5*scan['angle_increment']+EPS
                for a, b in zip(sector, sector[1:])), 'Sector has unobserved angular gap')
    points, holes, gap = [], 0, 0
    for delta, _, value in sector:
        if value is None or not scan['range_min'] <= value <= scan['range_max']:
            holes += 1
            gap += 1
            require(gap <= 2, 'Long unknown sector hole')
            continue
        gap = 0
        require(selection['range_min_m'] <= value <= selection['range_max_m'],
                'Sector return outside target range; do not discard foreground/background')
        angle = center+delta
        points.append((value*math.cos(angle), value*math.sin(angle)))
    require(len(points) >= 12 and holes <= .1*len(sector), 'Insufficient usable sector rays')
    points = np.array(points)
    normal, rho, span, rms, worst = line_fit(points)
    require(rho >= .2 and span >= .25 and rms <= .015 and worst <= .04,
            'Nonplanar/ambiguous surface or insufficient target span')
    require(float(normal @ np.array([math.cos(center), math.sin(center)])) >= math.cos(math.radians(55)),
            'Grazing panel geometry')
    heldout_rms, half_normals = [], []
    for training, heldout in ((points[::2], points[1::2]), (points[1::2], points[::2])):
        n, d, width, _, _ = line_fit(training)
        residual = heldout@n-d
        err = float(np.sqrt(np.mean(residual**2)))
        require(width >= .2 and err <= .02 and float(np.max(np.abs(residual))) <= .05,
                'Held-out panel fit failed')
        heldout_rms.append(err)
        half_normals.append(math.atan2(n[1], n[0]))
    require(abs(wrap(half_normals[0]-half_normals[1])) <= math.radians(1.5),
            'Alternating-ray normals disagree')
    angle = math.atan2(normal[1], normal[0])
    return dict(source_stamp_s=scan['source_stamp_s'], ray_count=len(points), unknown_count=holes,
        span_m=span, perpendicular_distance_m=rho, rms_m=rms, max_residual_m=worst,
        heldout_rms_m=heldout_rms, lidar_normal_rad=angle,
        yaw_candidate_rad=wrap(reference['body_normal_rad']-angle),
        residual_sensitivity_rad=math.atan2(2*worst, span))


def estimate_alignment(records, selection, reference):
    """Return candidate-only evidence or a bounded rejection; never mutate inputs."""
    out = result()
    try:
        validate(records, selection, reference)
        out.update(source_sha256=digest(records), reference_sha256=digest(reference),
                   selection_sha256=digest(selection))
        frames = [fit_frame(record['scan'], selection, reference) for record in records]
        angles = [f['yaw_candidate_rad'] for f in frames]
        yaw = math.atan2(sum(math.sin(a) for a in angles), sum(math.cos(a) for a in angles))
        spread = max(abs(wrap(a-yaw)) for a in angles)
        distances = [f['perpendicular_distance_m'] for f in frames]
        distance_spread = max(distances)-min(distances)
        require(spread <= math.radians(1), 'Panel/robot orientation unstable')
        require(distance_spread <= .02, 'Panel/robot distance unstable')
        out.update(status='DIAGNOSTIC_ONLY', reason=None, yaw_candidate_rad=wrap(yaw),
            frames=frames, perpendicular_distance_spread_m=distance_spread,
            normal_sign_basis='positive lidar distance plus operator front-side reference; unverified',
            uncertainty_components=dict(reference_bound_rad=reference['uncertainty_rad'],
                observed_spread_rad=spread,
                angular_resolution_rad=max(r['scan']['angle_increment'] for r in records),
                residual_sensitivity_rad=max(f['residual_sensitivity_rad'] for f in frames),
                certified_total_rad=None,
                note='Components only; not certified absolute accuracy or a statistical confidence interval'))
    except (ValueError, TypeError, KeyError, OverflowError, np.linalg.LinAlgError) as exc:
        out['reason'] = str(exc)[:180]
        out['frames'] = []
        out['yaw_candidate_rad'] = None
    return out
