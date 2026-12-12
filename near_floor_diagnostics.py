"""Bounded native Kinect depth tiles; image coordinates only, never robot geometry."""
import struct

from kinect_depth_evidence import assess_depth, WIDTH, HEIGHT, FRAME, MAX_BYTES

ROWS, COLS, TILE = 15, 20, 32


def _empty(reason=None):
    out = dict(schema='toto-native-depth-tiles-v1', payload_valid=False,
               native_frame=FRAME, rows=ROWS, cols=COLS,
               total_pixels=WIDTH * HEIGHT, valid_pixels=0,
               unknown_pixels=WIDTH * HEIGHT, tiles=[],
               geometry_usable=False, coverage_qualified=False,
               localization_valid=False, navigation_valid=False,
               navigation_qualified=False, motion_authorized=False,
               localization_qualified=False,
               source_binding_verified=False, common_frame_projection=False)
    if reason:
        out['reason'] = reason
    return out


def depth_tiles(data, *, metadata, backend='numpy'):
    """Summarize 20x15 fixed 32x32 native image tiles.

    Unknown is exactly 0 or 10000; no projection, floor classification, or
    free-space inference is performed. Invalid frames return no tile records.
    """
    required = ('width', 'height', 'encoding', 'step', 'is_bigendian', 'frame_id',
                'receipt_age_s', 'source_age_s')
    if type(metadata) is not dict or len(metadata) != len(required) or not all(k in metadata for k in required):
        return _empty('Metadata missing or malformed')
    keys = required
    md = {k: metadata[k] for k in keys}
    if len(metadata) != len(required):
        return _empty('Metadata changed during snapshot')
    try:
        if type(data) not in (bytes, bytearray):
            return _empty('Depth payload type invalid')
        with memoryview(data) as view:
            if view.nbytes > MAX_BYTES:
                return _empty('Depth payload exceeds bound')
            data = bytes(view[:MAX_BYTES + 1])
            if len(data) != view.nbytes or len(data) > MAX_BYTES:
                return _empty('Depth payload changed during snapshot')
        checked = assess_depth(data, backend=backend, **md)
    except (ValueError, TypeError, RuntimeError, MemoryError):
        return _empty('Depth payload rejected')
    if not checked['payload_valid']:
        return _empty(checked.get('reason', 'Depth payload rejected'))
    endian = '>H' if md['is_bigendian'] else '<H'
    if backend == 'numpy':
        try:
            import numpy as np
            arr = np.ndarray((HEIGHT, WIDTH), dtype=np.dtype(endian.replace('H', 'u2')),
                             buffer=data, strides=(md['step'], 2))
            tiles = []
            for row in range(ROWS):
                for col in range(COLS):
                    tile = arr[row*TILE:(row+1)*TILE, col*TILE:(col+1)*TILE]
                    known = tile[(tile != 0) & (tile != 10000)]
                    tiles.append(dict(image_row=row, image_col=col, total_pixels=TILE*TILE,
                                      valid_pixels=int(known.size), unknown_pixels=int(tile.size-known.size),
                                      min_depth_mm=(int(known.min()) if known.size else None),
                                      max_depth_mm=(int(known.max()) if known.size else None),
                                      near_800_1500_count=int(((known >= 800) & (known <= 1500)).sum())))
            out = _empty(); out.update(payload_valid=True, valid_pixels=checked['valid_pixels'],
                                       unknown_pixels=checked['unknown_pixels'], tiles=tiles,
                                       ages_at_input=dict(receipt_age_s=md['receipt_age_s'], source_age_s=md['source_age_s']))
            return out
        except ImportError:
            pass
    tiles = []
    view = memoryview(data)
    for row in range(ROWS):
        for col in range(COLS):
            valid = unknown = 0
            minimum = maximum = None
            near = 0
            for y in range(row * TILE, (row + 1) * TILE):
                raw = view[y * md['step'] + col * TILE * 2:
                           y * md['step'] + (col + 1) * TILE * 2]
                for (depth,) in struct.iter_unpack(endian, raw):
                    if depth in (0, 10000):
                        unknown += 1
                    else:
                        valid += 1
                        minimum = depth if minimum is None else min(minimum, depth)
                        maximum = depth if maximum is None else max(maximum, depth)
                        if 800 <= depth <= 1500:
                            near += 1
            tiles.append(dict(image_row=row, image_col=col,
                              total_pixels=TILE * TILE, valid_pixels=valid,
                              unknown_pixels=unknown, min_depth_mm=minimum,
                              max_depth_mm=maximum,
                              near_800_1500_count=near))
    out = _empty()
    out.update(payload_valid=True, valid_pixels=checked['valid_pixels'],
               unknown_pixels=checked['unknown_pixels'], tiles=tiles,
               ages_at_input=dict(receipt_age_s=md['receipt_age_s'], source_age_s=md['source_age_s']))
    return out
