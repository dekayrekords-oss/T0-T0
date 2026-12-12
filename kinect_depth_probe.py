"""Bounded, read-only ROS2 Kinect depth evidence probe."""
import argparse
import json
import math
import socket
import time
import uuid
from array import array
from pathlib import Path

from kinect_depth_evidence import assess_depth, FRAME, WIDTH, HEIGHT, MAX_AGE_S

EXPECTED_HOST = 'toto-orin'
MAX_SAMPLES = 5


def finite(x):
    try:
        return type(x) in (int, float) and math.isfinite(x)
    except (ValueError, OverflowError):
        return False


def runtime_snapshot():
    """Read only small local policy files; never credentials or control surfaces."""
    with Path('/etc/toto/sensors.json').open('rb') as f:
        raw = f.read(16385)
    if len(raw) > 16384:
        raise ValueError('policy file exceeds bound')
    config = json.loads(raw)
    if type(config) is not dict:
        raise ValueError('policy object required')
    return {'host': socket.gethostname(),
            'boot': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'motion_enabled': config.get('motion_enabled'),
            'firmware_block': Path('/etc/toto/no-firmware-writes').is_file()}


def _stamp(msg):
    stamp = getattr(getattr(msg, 'header', None), 'stamp', None)
    sec, nanosec = getattr(stamp, 'sec', None), getattr(stamp, 'nanosec', None)
    if (type(sec) is not int or not 0 < sec < 2 ** 32 or
            type(nanosec) is not int or not 0 <= nanosec < 1_000_000_000):
        return None
    value = sec + nanosec / 1e9
    return value if finite(value) else None


class DepthProbe:
    """Pure callback/state adapter, suitable for fake ROS messages and clocks."""
    def __init__(self, expected_boot, *, host=EXPECTED_HOST, clock=time.monotonic,
                 node_clock=time.time, max_age=MAX_AGE_S, samples=3, backend='python'):
        if (type(expected_boot) is not str or str(uuid.UUID(expected_boot)) != expected_boot or
                not finite(max_age) or not 0 < max_age <= MAX_AGE_S or
                type(samples) is not int or not 1 <= samples <= MAX_SAMPLES or
                backend not in ('python', 'numpy')):
            raise ValueError('Invalid bounded probe identity or limits')
        # Explicit opt-in only. Import before subscription/deadline, never during
        # first-frame timing and never silently fall back to slower processing.
        if backend == 'numpy':
            import numpy  # noqa: F401
        self.backend = backend
        self.expected_boot, self.host = expected_boot, host
        self.clock, self.node_clock, self.max_age = clock, node_clock, max_age
        self.records, self.error, self.last_receipt = [], None, None
        self.samples, self.last_tick, self.last_ros = samples, None, None
        self.deadline = self.tick() + 15.

    def tick(self):
        now = self.clock()
        if (not finite(now) or now < 0 or
                (self.last_tick is not None and now < self.last_tick)):
            raise ValueError('Invalid or backward monotonic clock')
        self.last_tick = now
        return now

    def policy(self, runtime):
        return (isinstance(runtime, dict) and runtime.get('host') == self.host
                and runtime.get('boot') == self.expected_boot
                and runtime.get('motion_enabled') is False
                and runtime.get('firmware_block') is True)

    def callback(self, msg, runtime_before=None, runtime_after=None, runtime_reader=None):
        if self.error is not None or len(self.records) >= self.samples:
            return None
        try:
            receipt = self.tick(); now = self.node_clock()
            if not finite(receipt) or not finite(now) or receipt < 0:
                raise ValueError('clock anomaly')
            if self.last_receipt is not None and receipt < self.last_receipt:
                raise ValueError('receipt clock moved backward')
            if receipt >= self.deadline or (self.last_ros is not None and now < self.last_ros):
                raise ValueError('Probe deadline or ROS clock anomaly')
            if runtime_reader is not None:
                runtime_before = runtime_reader()
            if not self.policy(runtime_before):
                raise ValueError('runtime policy changed')
            stamp = _stamp(msg)
            source_age = None if stamp is None else now - stamp
            receipt_age = 0.0
            if not finite(source_age) or source_age < 0 or source_age > self.max_age:
                raise ValueError('stale or future source timestamp')
            if not finite(receipt_age) or receipt_age < 0 or receipt_age > self.max_age:
                raise ValueError('stale receipt')
            data = msg.data
            if (type(data) not in (bytes, bytearray, array) or
                    (type(data) is array and data.typecode != 'B') or
                    len(data) > HEIGHT * (WIDTH * 2 + 256)):
                raise ValueError('Unsupported or oversized depth buffer')
            data = bytes(data)
            # sensor_msgs/Image declares uint8 is_bigendian, not a ROS bool.
            endian = msg.is_bigendian
            if type(endian) is int and endian in (0, 1):
                endian = bool(endian)
            if type(endian) is not bool:
                raise ValueError('Invalid Image endian flag')
            out = assess_depth(data, width=msg.width, height=msg.height,
                               encoding=msg.encoding, step=msg.step,
                               is_bigendian=endian,
                               frame_id=msg.header.frame_id,
                               receipt_age_s=receipt_age, source_age_s=source_age,
                               backend=self.backend)
            if not out['payload_valid']:
                raise ValueError(out.get('reason', 'invalid frame'))
            out['index'] = len(self.records) + 1
            if runtime_reader is not None:
                runtime_after = runtime_reader()
            if not self.policy(runtime_after):
                raise ValueError('runtime policy changed')
            final_tick = self.tick()
            final_ros = self.node_clock()
            elapsed = final_tick - receipt
            if not finite(elapsed) or elapsed < 0 or elapsed > self.max_age:
                raise ValueError('processing deadline exceeded')
            if not finite(final_ros) or final_ros < now or final_tick >= self.deadline:
                raise ValueError('Probe deadline or ROS clock anomaly')
            out['receipt_age_s'] = elapsed
            out['source_age_s'] = max(out['source_age_s'] + elapsed, final_ros - stamp)
            if out['source_age_s'] > self.max_age:
                raise ValueError('processing made source stale')
            self.records.append(out); self.last_receipt = receipt; self.last_ros = final_ros
            return out
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RuntimeError):
            self.error = 'Depth frame, clock, identity or safety policy invalid'
            return None


def summary(probe, *, samples, expected_boot, completed=False):
    return {'mode': 'READ_ONLY_KINECT_DEPTH_PROBE',
            'completed': bool(completed and probe.error is None and len(probe.records) == samples),
            'motion_authorized': False, 'navigation_valid': False,
            'geometry_usable': False, 'application_publishers_created': 0,
            'serial_opened': False, 'expected_boot': expected_boot,
            'analysis_backend': probe.backend,
            'samples_requested': samples, 'samples_received': len(probe.records),
            'records': probe.records, **({'error': probe.error} if probe.error else {})}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--live-read-only', action='store_true', required=True)
    p.add_argument('--expected-boot', required=True)
    p.add_argument('--samples', type=int, default=3)
    p.add_argument('--backend', choices=('python', 'numpy'), default='python')
    args = p.parse_args()
    if not args.expected_boot or not 1 <= args.samples <= MAX_SAMPLES:
        print(json.dumps({'completed': False, 'error': 'Invalid bounded probe arguments'})); return 2
    node = rclpy = None
    try:
        probe = DepthProbe(args.expected_boot, samples=args.samples, backend=args.backend)
        if not probe.policy(runtime_snapshot()):
            raise ValueError('Initial runtime policy invalid')
        import rclpy
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
        from sensor_msgs.msg import Image
        rclpy.init(args=[])
        node = Node('toto_kinect_depth_probe', enable_rosout=False, start_parameter_services=False)
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                         history=HistoryPolicy.KEEP_LAST)
        probe = DepthProbe(args.expected_boot, clock=time.monotonic,
                           node_clock=lambda: node.get_clock().now().nanoseconds / 1e9,
                           samples=args.samples, backend=args.backend)
        def cb(msg):
            probe.callback(msg, runtime_reader=runtime_snapshot)
        node.create_subscription(Image, '/depth/image_raw', cb, qos)
        while rclpy.ok() and len(probe.records) < args.samples and probe.error is None:
            remaining = probe.deadline - probe.tick()
            if remaining <= 0:
                break
            rclpy.spin_once(node, timeout_sec=min(.1, remaining))
        done = len(probe.records) == args.samples and probe.error is None
        if not done and probe.error is None: probe.error = 'No fresh valid depth frame before timeout'
        print(json.dumps(summary(probe, samples=args.samples, expected_boot=args.expected_boot, completed=done), allow_nan=False))
        return 0 if done else 1
    except Exception:
        print(json.dumps({'mode':'READ_ONLY_KINECT_DEPTH_PROBE','completed':False,
                          'motion_authorized':False,'error':'ROS2 probe unavailable or failed'})); return 1
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy is not None and rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
