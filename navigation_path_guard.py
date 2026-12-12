"""Pure swept-footprint collision gate for a future navigation integration.

This checks a 2-D map/path contract, not obstacle sensor coverage, braking,
localization quality, physical STOP, or authorization. There is no device,
ROS, serial, network or motor interface. A clear verdict must never be used
alone to move Toto. Pose edges mean linear translation and shortest-arc yaw.
"""
import math

MAX_CELLS = 1000000
MAX_POSES = 1024
MAX_SAMPLES = 5000
MAX_CELL_CHECKS = 200000
MAX_MAP_AGE_S = 3.
MAX_COORDINATE_M = 10000.
EPS = 1e-10


class Invalid(ValueError):
    pass


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def convex(vertices):
    if (not isinstance(vertices, (list, tuple)) or not 3 <= len(vertices) <= 32 or
        any(not isinstance(p, (list, tuple)) or len(p) != 2 or
            not all(number(v) for v in p) for p in vertices)):
        raise Invalid('Footprint requires 3-32 finite convex vertices')
    area = sum(a[0]*b[1]-b[0]*a[1] for a, b in zip(vertices, vertices[1:]+vertices[:1]))
    if not number(area) or abs(area) <= EPS:
        raise Invalid('Degenerate footprint')
    sign = 1 if area > 0 else -1
    for a, b in zip(vertices, vertices[1:]+vertices[:1]):
        if math.dist(a, b) <= EPS:
            raise Invalid('Duplicate footprint vertices')
        # Every vertex must lie on the same side of every perimeter edge.
        # This also rejects star/self-intersecting orderings.
        if any(sign*cross(a, b, p) < -EPS for p in vertices):
            raise Invalid('Nonconvex or self-intersecting footprint')
    return tuple(tuple(p) for p in vertices)


def inside(p, polygon):
    values = [cross(a, b, p) for a, b in zip(polygon, polygon[1:]+polygon[:1])]
    return all(v >= -EPS for v in values) or all(v <= EPS for v in values)


def point_segment_distance(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    t = max(0., min(1., ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy)))
    return math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy)


def intersects(a, b, c, d):
    ab = cross(a, b, c), cross(a, b, d)
    cd = cross(c, d, a), cross(c, d, b)
    if ab[0]*ab[1] < 0 and cd[0]*cd[1] < 0:
        return True
    return (point_segment_distance(c, a, b) <= EPS or
            point_segment_distance(d, a, b) <= EPS or
            point_segment_distance(a, c, d) <= EPS or
            point_segment_distance(b, c, d) <= EPS)


def polygons_distance(a, b):
    if inside(a[0], b) or inside(b[0], a):
        return 0.
    ae, be = list(zip(a, a[1:]+a[:1])), list(zip(b, b[1:]+b[:1]))
    if any(intersects(x, y, u, v) for x, y in ae for u, v in be):
        return 0.
    return min([point_segment_distance(p, u, v) for p in a for u, v in be]+
               [point_segment_distance(p, x, y) for p in b for x, y in ae])


def contract(grid, footprint, path, expected_session, expected_frame, clearance_m):
    if not isinstance(grid, dict):
        raise Invalid('Missing map')
    if not isinstance(expected_session, str) or not expected_session or grid.get('session') != expected_session:
        raise Invalid('Map session mismatch')
    if not isinstance(expected_frame, str) or not expected_frame or grid.get('frame_id') != expected_frame:
        raise Invalid('Map frame missing or mismatched')
    age = grid.get('age_s')
    if not number(age) or not 0 <= age <= MAX_MAP_AGE_S:
        raise Invalid('Map age invalid or stale')
    width, height, resolution = grid.get('width'), grid.get('height'), grid.get('resolution')
    cells = grid.get('cells')
    if (type(width) is not int or type(height) is not int or width <= 0 or height <= 0 or
        width*height > MAX_CELLS or not number(resolution) or not .001 <= resolution <= 1 or
        not isinstance(cells, (list, tuple)) or len(cells) != width*height or
        any(type(c) is not int or not -1 <= c <= 100 for c in cells)):
        raise Invalid('Invalid map geometry or occupancy data')
    origin = tuple(grid.get(k) for k in ('origin_x', 'origin_y', 'origin_yaw'))
    if not all(number(v) for v in origin):
        raise Invalid('Full finite planar map origin required')
    if any(abs(v) > MAX_COORDINATE_M for v in origin[:2]):
        raise Invalid('Map origin exceeds supported indoor coordinate bounds')
    if not -math.pi <= origin[2] <= math.pi:
        raise Invalid('Map origin yaw must be canonical in [-pi, pi]')
    if not number(clearance_m) or not 0 <= clearance_m <= 1:
        raise Invalid('Invalid clearance margin')
    vertices = convex(footprint)
    if not inside((0., 0.), vertices):
        raise Invalid('Footprint must enclose the body reference origin')
    if not isinstance(path, dict) or path.get('frame_id') != expected_frame or path.get('session') != expected_session:
        raise Invalid('Path frame/session mismatch')
    poses = path.get('poses')
    if (not isinstance(poses, (list, tuple)) or not 1 <= len(poses) <= MAX_POSES or
        any(not isinstance(p, (list, tuple)) or len(p) != 3 or not all(number(v) for v in p) for p in poses)):
        raise Invalid('Path requires finite SE(2) poses')
    if any(not -math.pi <= p[2] <= math.pi for p in poses):
        raise Invalid('Path yaw must be canonical in [-pi, pi]')
    if any(abs(v) > MAX_COORDINATE_M for p in poses for v in p[:2]):
        raise Invalid('Path exceeds supported indoor coordinate bounds')
    radius = max(math.hypot(*p) for p in vertices)
    if not number(radius) or radius <= EPS or radius > 2:
        raise Invalid('Footprint radius outside supported bounds')
    return vertices, poses, radius, origin, width, height, resolution, cells


def check_path(grid, footprint, path, *, expected_session, expected_frame='toto_map', clearance_m=.05):
    """Return bounded geometry evidence, never permission or a motor command.

    Every cell except known-free zero is blocked. Each interpolation interval
    is checked at its midpoint with a conservative sweep pad:
        |translation|/2 + 2*radius*sin(|yaw_change|/4).
    Every body point during the interval lies within that distance of its
    midpoint position. Thus cell-sized obstacles cannot hide between samples.
    Map exterior and cells touching the inflated footprint are also blocked.
    Origin and path yaws must be canonical in [-pi, pi]; do not silently
    reduce untrustworthy extreme angles using lossy floating-point modulo.
    Coordinates are limited to +/-10 km in this local indoor frame so float
    precision remains well below the minimum 1 mm grid and numerical pad.
    """
    result = dict(path_geometry_clear=False, motion_authorized=False, samples_checked=0,
                  cell_checks=0, limitation='2-D geometry only; requires independent live safety and calibration')
    try:
        vertices, poses, radius, origin, width, height, resolution, cells = contract(
            grid, footprint, path, expected_session, expected_frame, clearance_m)
        ox, oy, map_yaw = origin
        co, so = math.cos(map_yaw), math.sin(map_yaw)

        def check_pose(pose, sweep_pad, segment):
            if result['samples_checked'] >= MAX_SAMPLES:
                raise Invalid('Path sample budget exceeded')
            result['samples_checked'] += 1
            x, y, yaw = pose
            dx, dy = x-ox, y-oy
            mx, my = co*dx+so*dy, -so*dx+co*dy
            c, s = math.cos(yaw-map_yaw), math.sin(yaw-map_yaw)
            polygon = tuple((mx+c*a-s*b, my+s*a+c*b) for a, b in vertices)
            pad = clearance_m+sweep_pad+EPS
            xmin, xmax = min(p[0] for p in polygon)-pad, max(p[0] for p in polygon)+pad
            ymin, ymax = min(p[1] for p in polygon)-pad, max(p[1] for p in polygon)+pad
            if not all(number(v) for v in (xmin, xmax, ymin, ymax)):
                raise Invalid('Transformed path overflow')
            if xmin <= 0 or ymin <= 0 or xmax >= width*resolution or ymax >= height*resolution:
                result['blocked_segment'] = segment
                raise Invalid('Swept footprint reaches map boundary or exterior')
            for row in range(math.floor(ymin/resolution), math.floor(ymax/resolution)+1):
                for col in range(math.floor(xmin/resolution), math.floor(xmax/resolution)+1):
                    if result['cell_checks'] >= MAX_CELL_CHECKS:
                        raise Invalid('Path cell-check budget exceeded')
                    result['cell_checks'] += 1
                    value = cells[row*width+col]
                    if value == 0:
                        continue
                    rect = ((col*resolution, row*resolution), ((col+1)*resolution, row*resolution),
                            ((col+1)*resolution, (row+1)*resolution), (col*resolution, (row+1)*resolution))
                    if polygons_distance(polygon, rect) <= pad:
                        result.update(blocked_segment=segment, blocked_cell=[col, row], occupancy=value)
                        raise Invalid('Unknown cell intersects sweep' if value == -1 else 'Occupied/uncertain cell intersects sweep')

        if len(poses) == 1:
            check_pose(poses[0], 0., 0)
        for segment, (a, b) in enumerate(zip(poses, poses[1:])):
            distance = math.hypot(b[0]-a[0], b[1]-a[1])
            yaw = math.atan2(math.sin(b[2]-a[2]), math.cos(b[2]-a[2]))
            movement = distance+radius*abs(yaw)
            if not number(movement):
                raise Invalid('Path segment overflow')
            intervals = max(1, math.ceil(movement/(resolution*.25)))
            if intervals > MAX_SAMPLES-result['samples_checked']:
                raise Invalid('Path sample budget exceeded')
            pad = distance/(2*intervals)+2*radius*math.sin(abs(yaw)/(4*intervals))
            for i in range(intervals):
                fraction = (i+.5)/intervals
                pose = (a[0]+fraction*(b[0]-a[0]), a[1]+fraction*(b[1]-a[1]), a[2]+fraction*yaw)
                check_pose(pose, pad, segment)
        result.update(path_geometry_clear=True, reason='Entire 2-D sweep lies in known-free map cells')
    except (Invalid, TypeError, ValueError, OverflowError) as error:
        result['reason'] = str(error)
    return result
