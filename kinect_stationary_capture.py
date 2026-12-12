"""Bounded receive-only depth archive; no device, publisher or motion APIs.

Files preserve exact Image bytes, strides, endian flag and callback timestamp.
Fresh-at-receipt evidence becomes OFFLINE evidence, never current navigation.
The existing camera is left running. This is not authenticated source binding.
"""
import argparse
import hashlib
import json
import os
import re
import time
from array import array
from pathlib import Path
from types import SimpleNamespace

from kinect_depth_evidence import MAX_BYTES, MAX_AGE_S, finite
from kinect_depth_probe import DepthProbe, runtime_snapshot, _stamp

SCHEMA = 'toto-stationary-depth-capture-v1'
MAX_FRAMES = 3
AUTHORITY = dict(geometry_usable=False, floor_qualified=False,
                 coverage_qualified=False, localization_qualified=False,
                 navigation_valid=False, motion_authorized=False,
                 source_binding_verified=False)
ROS_ENV = dict(ROS_LOCALHOST_ONLY='1', ROS_DOMAIN_ID='19',
               RMW_IMPLEMENTATION='rmw_cyclonedds_cpp')


def require_ros_environment(environment=None):
    environment = os.environ if environment is None else environment
    if any(key in environment and environment[key] != value for key,value in ROS_ENV.items()):
        raise ValueError('Unexpected ROS domain, transport or nonlocal configuration')
    environment.update(ROS_ENV)


def validate_output_directory(value, parent=Path('/home/robot/robot-data')):
    parent, path = Path(parent), Path(value)
    if (not path.is_absolute() or not parent.is_absolute() or path.parent != parent or
            parent.resolve(strict=True) != parent or not parent.is_dir() or
            parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o022 or
            re.fullmatch(r'stationary-depth-capture\.[A-Za-z0-9_-]{6,48}', path.name) is None or
            path.exists() or path.is_symlink()):
        raise ValueError('Output must be a new private capture under the canonical evidence parent')
    return path


def capture_runtime():
    out = runtime_snapshot()
    out['drive_gate_absent'] = not Path('/etc/toto/allow-stationary-session').exists()
    return out


class StationaryCapture:
    def __init__(self, boot, *, samples=3, backend='python',
                 clock=time.monotonic, node_clock=time.time):
        if type(samples) is not int or not 1 <= samples <= MAX_FRAMES:
            raise ValueError('Capture frame count outside bound')
        self.probe = DepthProbe(boot, samples=samples, backend=backend,
                                clock=clock, node_clock=node_clock)
        self.frames, self.error, self.last_stamp = [], None, None

    def policy(self, runtime):
        return self.probe.policy(runtime) and runtime.get('drive_gate_absent') is True

    def receive(self, message, runtime_reader):
        if self.error or len(self.frames) >= self.probe.samples:
            return None
        try:
            def checked_runtime():
                runtime = runtime_reader()
                if not self.policy(runtime):
                    raise ValueError('Stationary runtime policy changed')
                return runtime
            checked_runtime()  # Reject policy changes before touching a buffer.
            data = message.data
            if (type(data) not in (bytes, bytearray, array) or
                    (type(data) is array and data.typecode != 'B') or
                    len(data) > MAX_BYTES):
                raise ValueError('Depth buffer type or size invalid')
            # Analyze and archive the SAME immutable snapshot and metadata.
            stamp = message.header.stamp
            frozen = SimpleNamespace(data=bytes(data), width=message.width,
                height=message.height, encoding=message.encoding,
                step=message.step, is_bigendian=message.is_bigendian,
                header=SimpleNamespace(frame_id=message.header.frame_id,
                    stamp=SimpleNamespace(sec=stamp.sec, nanosec=stamp.nanosec)))
            source_stamp = _stamp(frozen)
            if source_stamp is None or (self.last_stamp is not None and
                                        source_stamp <= self.last_stamp):
                raise ValueError('Missing, repeated or backward image stamp')
            stats = self.probe.callback(frozen, runtime_reader=checked_runtime)
            if stats is None:
                raise ValueError(self.probe.error or 'Invalid depth frame')
            checked_at = self.probe.node_clock()
            if (not finite(checked_at) or not 0 <= checked_at - source_stamp <= MAX_AGE_S or
                    checked_at < source_stamp + stats['source_age_s'] - 1e-6):
                raise ValueError('Clock changed after depth analysis')
            metadata = dict(width=frozen.width, height=frozen.height,
                encoding=frozen.encoding, step=frozen.step,
                is_bigendian=bool(frozen.is_bigendian),
                frame_id=frozen.header.frame_id,
                source_stamp_unix=source_stamp,
                checked_at_unix=checked_at,
                source_age_at_capture_s=max(stats['source_age_s'], checked_at-source_stamp),
                receipt_processing_s=stats['receipt_age_s'],
                byte_count=len(frozen.data),
                sha256=hashlib.sha256(frozen.data).hexdigest())
            self.frames.append(dict(data=frozen.data, metadata=metadata, statistics=stats))
            self.last_stamp = source_stamp
            return metadata
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RuntimeError):
            self.error = 'Depth capture rejected: frame, timestamp or stationary policy invalid'
            return None

    @property
    def completed(self):
        return (self.error is None and self.probe.error is None and
                len(self.frames) == self.probe.samples)


def _write_new(path, payload):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(path, flags, 0o600), 'wb') as output:
        output.write(payload)


def save_capture(capture, output_dir, runtime_reader):
    """New private directory only; retain partial artifacts on failure, never overwrite."""
    if not capture.completed or not capture.policy(runtime_reader()):
        raise ValueError('Incomplete capture or changed stationary policy')
    directory = Path(output_dir)
    directory.mkdir(mode=0o700, exist_ok=False)
    records = []
    for index, frame in enumerate(capture.frames, 1):
        name = 'frame-%03d.depth16' % index
        _write_new(directory / name, frame['data'])
        records.append(dict(filename=name, metadata=frame['metadata'],
                            statistics=frame['statistics']))
    if not capture.policy(runtime_reader()):
        raise ValueError('Stationary policy changed while saving; partial files retained')
    result = dict(schema=SCHEMA, completed=True, evidence_kind='offline_archive',
        expected_boot=capture.probe.expected_boot, host=capture.probe.host,
        captured_frames=len(records), frames=records, analysis_backend=capture.probe.backend,
        maximum_source_age_at_capture_s=MAX_AGE_S,
        timestamp_reference='driver callback clock, not verified hardware exposure',
        application_publishers_created=0, device_opened=False, serial_opened=False,
        head_commands_sent=0, wheel_commands_sent=0, **AUTHORITY)
    _write_new(directory / 'manifest.json',
               (json.dumps(result, allow_nan=False, indent=2) + '\n').encode())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live-read-only', action='store_true', required=True)
    parser.add_argument('--expected-boot', required=True)
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--samples', type=int, default=3)
    parser.add_argument('--backend', choices=('python', 'numpy'), default='python')
    args = parser.parse_args()
    node = rclpy = None
    try:
        require_ros_environment()  # Before rclpy import/initialization.
        output_dir = validate_output_directory(args.output_dir)
        capture = StationaryCapture(args.expected_boot, samples=args.samples, backend=args.backend)
        if not capture.policy(capture_runtime()):
            raise ValueError('Initial stationary policy invalid')
        import rclpy
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
        from sensor_msgs.msg import Image
        rclpy.init(args=[])
        node = Node('toto_stationary_depth_archive', enable_rosout=False,
                    start_parameter_services=False)
        capture = StationaryCapture(args.expected_boot, samples=args.samples, backend=args.backend,
            node_clock=lambda: node.get_clock().now().nanoseconds / 1e9)
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                         history=HistoryPolicy.KEEP_LAST)
        node.create_subscription(Image, '/depth/image_raw',
                                 lambda msg: capture.receive(msg, capture_runtime), qos)
        while rclpy.ok() and not capture.completed and capture.error is None:
            remaining = capture.probe.deadline - capture.probe.tick()
            if remaining <= 0:
                break
            rclpy.spin_once(node, timeout_sec=min(.1, remaining))
        # Recheck the canonical evidence parent after the bounded capture.
        output_dir = validate_output_directory(output_dir)
        result = save_capture(capture, output_dir, capture_runtime)
        print(json.dumps(dict(schema=SCHEMA, completed=True, output_dir=args.output_dir,
                              captured_frames=result['captured_frames'], **AUTHORITY), allow_nan=False))
        return 0
    except Exception as error:
        print(json.dumps(dict(schema=SCHEMA, completed=False,
            error=type(error).__name__, partial_artifacts_may_remain=True, **AUTHORITY)))
        return 1
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy is not None and rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
