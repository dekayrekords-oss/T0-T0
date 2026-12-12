"""Bounded fixed-buffer analyzer benchmark. No ROS, devices or motion commands."""
import hashlib
import json
from pathlib import Path
import statistics
import struct
import time

from kinect_depth_evidence import assess_depth, WIDTH, HEIGHT, FRAME


def main():
    import numpy
    # Nonuniform input spans every region, with missing pixels and ignored
    # padding. Import/startup is excluded from warm analyzer timing.
    step = WIDTH * 2 + 16
    raw = bytearray()
    for row in range(HEIGHT):
        values = [0 if (row * WIDTH + col) % 13 == 0
                  else 1 + (row * 47 + col * 31) % 10000 for col in range(WIDTH)]
        raw.extend(struct.pack('<' + 'H' * WIDTH, *values))
        raw.extend(b'PAD!' * 4)
    raw = bytes(raw)
    args = dict(width=WIDTH, height=HEIGHT, encoding='16UC1', step=step,
                is_bigendian=False, frame_id=FRAME, receipt_age_s=.1,
                source_age_s=.2)
    expected = assess_depth(raw, backend='python', **args)
    assert expected['payload_valid']
    assert assess_depth(raw, backend='numpy', **args) == expected
    timings = {}
    for backend in ('python', 'numpy'):
        samples = []
        for _ in range(5):
            start = time.perf_counter()
            actual = assess_depth(raw, backend=backend, **args)
            samples.append(time.perf_counter() - start)
            assert actual == expected
        timings[backend] = dict(median_s=statistics.median(samples), samples_s=samples)
    print(json.dumps(dict(mode='FIXED_BUFFER_NO_DEVICE_BENCHMARK',
        motion_authorized=False, numpy_version=numpy.__version__,
        input_sha256=hashlib.sha256(raw).hexdigest(),
        analyzer_sha256=hashlib.sha256(Path('kinect_depth_evidence.py').read_bytes()).hexdigest(),
        parity_checks=11, timings=timings,
        median_speedup=timings['python']['median_s'] / timings['numpy']['median_s'],
        limitations='Warm analysis only; not camera latency or navigation qualification'), allow_nan=False))


if __name__ == '__main__':
    main()
