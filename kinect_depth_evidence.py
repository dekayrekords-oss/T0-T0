"""Pure Kinect depth statistics, NOT robot-frame clearance or motion authority.

The installed camera publishes unregistered FREENECT_DEPTH_MM 640x480 16UC1.
libfreenect's millimeter conversion clamps metric depth at 10000 mm, so zero
and 10000 are unknown (missing/saturated), not known distances.
No intrinsics, optical-to-base extrinsics, floor removal or coverage is invented.
Regions are image rows/columns, never robot left/right or a 3-D safety envelope.
"""
import math
import struct

WIDTH, HEIGHT = 640, 480
FRAME = 'kinect_depth_optical_frame'
MAX_MM = 10000
MAX_AGE_S = .5
MAX_BYTES = HEIGHT * (WIDTH * 2 + 256)


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (ValueError, OverflowError):
        return False


def _result():
    return dict(payload_valid=False, motion_authorized=False,
                navigation_valid=False, geometry_usable=False,
                frame_id=FRAME, units='optical_depth_mm',
                valid_pixels=0, unknown_pixels=WIDTH * HEIGHT,
                minimum_depth_mm=None, regions=[],
                limitations=['No verified intrinsics or optical-to-base transform',
                             'Header is a driver callback timestamp, not verified hardware exposure time',
                             'Image depth is not a robot-frame obstacle distance',
                             '10000 mm is a libfreenect saturation value and is unknown, not a measured 10 m distance',
                             'Unknown pixels are not free space; no floor or coverage qualification'])


def assess_depth(data, *, width, height, encoding, step, is_bigendian,
                 frame_id, receipt_age_s, source_age_s, backend='python'):
    """Inspect every pixel within fixed bounds; padding never becomes a pixel.

    Ages must be supplied by the trusted local receive adapter, increasing with
    time. Header age and receipt age are both required: a new receipt of an old
    stamped image is not fresh evidence. Caller-supplied ages do not authenticate
    a producer. Even a fully observed image does not establish navigable space.
    """
    result = _result()
    if backend not in ('python', 'numpy'):
        raise ValueError("backend must be 'python' or 'numpy'")
    if (type(width) is not int or type(height) is not int or
            (width, height) != (WIDTH, HEIGHT) or encoding != '16UC1' or
            frame_id != FRAME or type(is_bigendian) is not bool or
            type(step) is not int or not WIDTH * 2 <= step <= WIDTH * 2 + 256 or
            step % 2 or type(data) not in (bytes, bytearray) or
            len(data) != HEIGHT * step or len(data) > MAX_BYTES):
        result['reason'] = 'Depth encoding, frame, dimensions, stride or bounded buffer invalid'
        return result
    if any(not finite(age) or not 0 <= age <= MAX_AGE_S
           for age in (receipt_age_s, source_age_s)):
        result['reason'] = 'Depth source or receipt age invalid/stale'
        return result
    # Freeze mutable input after checking its fixed size, before either backend
    # takes views. Both analyzers must inspect one consistent buffer snapshot.
    if type(data) is bytearray:
        data = bytes(data)
    if backend == 'numpy':
        try:
            import numpy as np
        except ImportError as exc:
            raise RuntimeError('numpy backend requested but numpy is unavailable') from exc
        dtype = np.dtype('>u2' if is_bigendian else '<u2')
        depth = np.ndarray((HEIGHT, WIDTH), dtype=dtype, buffer=data,
                           strides=(step, 2))
        if np.any(depth > MAX_MM):
            result['reason'] = 'Pixel exceeds libfreenect millimeter-mode range'
            return result
        regions = []
        for r in range(3):
            for c in range(3):
                # Match row * 3 // HEIGHT and col * 3 // WIDTH exactly:
                # boundaries are ceil(index * dimension / 3).
                row0, row1 = (r * HEIGHT + 2) // 3, ((r + 1) * HEIGHT + 2) // 3
                col0, col1 = (c * WIDTH + 2) // 3, ((c + 1) * WIDTH + 2) // 3
                tile = depth[row0:row1, col0:col1]
                valid = tile[(tile != 0) & (tile < MAX_MM)]
                regions.append(dict(image_row=r, image_col=c,
                                    total_pixels=int(tile.size),
                                    valid_pixels=int(valid.size),
                                    unknown_pixels=int(tile.size - valid.size),
                                    minimum_depth_mm=(int(valid.min()) if valid.size else None)))
    else:
        regions = [dict(image_row=r, image_col=c, total_pixels=0, valid_pixels=0,
                        unknown_pixels=0, minimum_depth_mm=None)
                   for r in range(3) for c in range(3)]
    endian = '>H' if is_bigendian else '<H'
    if backend == 'python':
        view = memoryview(data)
        for row in range(HEIGHT):
            raw = view[row * step:row * step + WIDTH * 2]
            for col, (depth,) in enumerate(struct.iter_unpack(endian, raw)):
                if depth > MAX_MM:
                    result['reason'] = 'Pixel exceeds libfreenect millimeter-mode range'
                    return result
                region = regions[(row * 3 // HEIGHT) * 3 + col * 3 // WIDTH]
                region['total_pixels'] += 1
                if depth == 0 or depth == MAX_MM:
                    region['unknown_pixels'] += 1
                else:
                    region['valid_pixels'] += 1
                    prior = region['minimum_depth_mm']
                    region['minimum_depth_mm'] = depth if prior is None else min(prior, depth)
    valid = sum(region['valid_pixels'] for region in regions)
    minima = [region['minimum_depth_mm'] for region in regions
              if region['minimum_depth_mm'] is not None]
    result.update(payload_valid=True, valid_pixels=valid,
                  unknown_pixels=WIDTH * HEIGHT - valid,
                  minimum_depth_mm=min(minima) if minima else None,
                  regions=regions, receipt_age_s=receipt_age_s,
                  source_age_s=source_age_s,
                  reason='Bounded fresh optical-depth statistics only')
    return result
