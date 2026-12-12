"""Bounded existing-sensor observer. No device opens or actuator publishers."""
import argparse
import array
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import stat
import sys
import time
from kinect_depth_evidence import MAX_BYTES

PATHS = dict(config='/etc/toto/sensors.json', boot='/proc/sys/kernel/random/boot_id',
    firmware='/etc/toto/no-firmware-writes', drive_gate='/etc/toto/allow-stationary-session',
    fault='/home/robot/robot-data/movement-fault.json')
TOF_DIR = Path('/home/robot/robot-setup/logs')
ZERO = dict(left_m_s=0., right_m_s=0.)


def read_bounded(path, limit):
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ValueError('Not a bounded regular file')
        chunks, size = [], 0
        while size <= limit:
            chunk = os.read(fd, min(4096, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        after, current = os.fstat(fd), os.lstat(path)
        fields = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        if size > limit or fields(before) != fields(after) or fields(after) != fields(current):
            raise ValueError('File changed or exceeded byte limit')
        return b''.join(chunks)
    finally:
        os.close(fd)


def observe_runtime(paths=None, hostname=socket.gethostname, clock=time.monotonic):
    """Observe actual state; expected CLI pins never populate observed fields."""
    paths = PATHS if paths is None else paths
    sampled = clock()
    config = json.loads(read_bounded(paths['config'], 16384))
    boot = read_bounded(paths['boot'], 64).decode('ascii').strip()
    firmware = os.lstat(paths['firmware'])
    try:
        os.lstat(paths['drive_gate'])
        gate_absent = False
    except FileNotFoundError:
        gate_absent = True
    # Pinned to the existing PRESENT fault; missing is an error, never a clear.
    fault = read_bounded(paths['fault'], 16384)
    return dict(host=hostname(), boot=boot, motion_enabled=config.get('motion_enabled'),
        firmware_block=stat.S_ISREG(firmware.st_mode), drive_gate_absent=gate_absent,
        fault_sha256=hashlib.sha256(fault).hexdigest(), fault_active=True, sampled_at_monotonic=sampled)


def runtime_identity(snapshot):
    return {k: v for k, v in snapshot.items() if k != 'sampled_at_monotonic'}


def require_ros_environment():
    for name, value in dict(ROS_LOCALHOST_ONLY='1', ROS_DOMAIN_ID='19',
                           RMW_IMPLEMENTATION='rmw_cyclonedds_cpp').items():
        if os.environ.get(name) != value:
            raise ValueError('Required receive-only ROS environment: ' + name)


def _stamp(message):
    stamp = message.header.stamp
    if (type(stamp.sec) is not int or not 0 < stamp.sec < 10**11 or
            type(stamp.nanosec) is not int or not 0 <= stamp.nanosec < 10**9):
        raise ValueError('Invalid ROS stamp')
    return stamp.sec + stamp.nanosec / 1e9


def image_spec(message):
    raw = message.data
    if (not (type(raw) in (bytes, bytearray) or
             isinstance(raw, array.array) and raw.typecode == 'B') or len(raw) > MAX_BYTES):
        raise ValueError('Image byte bound/type rejected before copy')
    if type(message.is_bigendian) not in (int, bool) or message.is_bigendian not in (0, 1):
        raise ValueError('Invalid image endian flag')
    return dict(data=bytes(raw), width=message.width, height=message.height,
        encoding=message.encoding, step=message.step, is_bigendian=bool(message.is_bigendian),
        frame_id=message.header.frame_id, source_stamp_s=_stamp(message))


def scan_spec(message):
    raw = message.ranges
    if not isinstance(raw, (list, tuple, array.array)) or not 50 <= len(raw) <= 10000:
        raise ValueError('Scan ray bound/type rejected before copy')
    return dict(ranges=list(raw), angle_min=message.angle_min, angle_increment=message.angle_increment,
        range_min=message.range_min, range_max=message.range_max, frame_id=message.header.frame_id,
        source_stamp_s=_stamp(message), scan_time=message.scan_time)


def tof_records():
    records = []
    for board in ('1', '2'):
        try:
            records.append(json.loads(read_bounded(TOF_DIR / ('tof-' + board + '.json'), 8192)))
        except (OSError, ValueError, UnicodeError):
            records.append(None)
    return records


def emit(value):
    print(json.dumps(value, separators=(',', ':'), allow_nan=False), flush=True)


class MappingObserver:
    """Bounded raw-scan archive/mapper seam; never alters planner inputs.

    Adapter sequence is not a hardware acquisition sequence. Native scan boot
    binding and hardware timing remain unverified. Invalid updates invalidate
    the pending sample, rather than reusing old data as a new observation.
    """
    def __init__(self, mapper):
        self.mapper = mapper
        self.pending = None
        self.revision = self.consumed = 0

    def receive(self, spec):
        self.revision += 1
        if (type(spec) is not dict or type(spec.get('ranges')) is not list
                or not 50 <= len(spec['ranges']) <= 10000):
            self.pending = None
            return
        # The ROS conversion has bounded the list; detach to prevent mutation.
        self.pending = dict(spec, ranges=list(spec['ranges']))

    def evaluate(self):
        raw = None
        if self.revision != self.consumed:
            self.consumed = self.revision
            self.mapper.ingest(self.pending)
            if self.pending is not None:
                raw = dict(self.pending)
                raw['ranges'] = [r if type(r) in (int, float) and math.isfinite(r)
                                 else None for r in raw['ranges']]
        return dict(snapshot=self.mapper.snapshot(), raw_scan=raw,
                    adapter_sequence=self.consumed, source_binding_verified=False)


def attach_mapping_diagnostics(result, diagnostic, nominal=None):
    """Post-assessment reporting seam; never passes nominal evidence to planner."""
    result['lidar_mapping_diagnostic'] = diagnostic
    native = result.get('native_obstacle_view')
    if native is not None:
        # Link the native lidar layer, never reproject it onto camera/ToF zones.
        snapshot = diagnostic['snapshot']
        native['layers']['lidar'] = dict(
            native_frame=snapshot['frame_id'], reference_id=snapshot['reference_id'],
            artifact_field='lidar_mapping_diagnostic',
            current_scan_fresh=snapshot['current_scan_fresh'],
            source_age_s_at_snapshot=snapshot['source_age_s'],
            historical_occupied_cells=snapshot['occupied_cells'],
            free_cells=0, common_frame_projection=False,
            geometry_usable=False, coverage_qualified=False,
            navigation_qualified=False, motion_authorized=False)
    if nominal is not None:
        from nominal_navigation_preview import nominal_preview
        result['nominal_body_diagnostic'] = nominal_preview(diagnostic['snapshot'], nominal)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live-read-only', action='store_true', required=True)
    parser.add_argument('--expected-boot', required=True)
    parser.add_argument('--expected-fault-sha256', required=True)
    parser.add_argument('--duration', type=float, default=30.)
    parser.add_argument('--diagnostic-map', action='store_true',
                        help='Generate unqualified lidar-relative hits/pose; no TF/map publishers')
    parser.add_argument('--nominal-factory-config',
                        help='Optional provisional body geometry JSON; diagnostics only, never TF or drive')
    parser.add_argument('--native-obstacle-view', action='store_true',
                        help='Native depth tiles and ToF zones; no common-frame map or motion')
    args = parser.parse_args(argv)
    if not math.isfinite(args.duration) or not 1 <= args.duration <= 45:
        parser.error('duration must be 1..45 seconds')
    if args.nominal_factory_config and not args.diagnostic_map:
        parser.error('--nominal-factory-config requires --diagnostic-map')
    node, initialized, count = None, False, 0
    try:
        nominal = None
        if args.nominal_factory_config:
            from nominal_lidar_geometry import build_nominal_transform
            from nominal_navigation_preview import nominal_preview
            nominal = build_nominal_transform(json.loads(
                read_bounded(args.nominal_factory_config, 4096)))
        require_ros_environment()
        initial = observe_runtime()
        if (initial['host'] != 'toto-orin' or initial['boot'] != args.expected_boot or
                initial['fault_sha256'] != args.expected_fault_sha256 or
                initial['motion_enabled'] is not False or initial['firmware_block'] is not True or
                initial['drive_gate_absent'] is not True):
            raise ValueError('Actual runtime does not match explicit no-motion pins')
        import rclpy
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
        from sensor_msgs.msg import Image, LaserScan
        from live_sensor_shadow import LiveSensorShadow
        rclpy.init(args=[])
        initialized = True
        node = Node('toto_live_sensor_shadow', enable_rosout=False, start_parameter_services=False,
                    use_global_arguments=False)
        bridge = LiveSensorShadow(expected_boot=args.expected_boot, session='live-' + str(os.getpid()),
            expected_fault_sha256=args.expected_fault_sha256,
            native_diagnostics=args.native_obstacle_view,
            source_clock=lambda: node.get_clock().now().nanoseconds / 1e9)
        mapping = None
        if args.diagnostic_map:
            from lidar_shadow_mapping import LidarShadowMapper
            mapping = MappingObserver(LidarShadowMapper(session='live-lidar-' + str(os.getpid()),
                source_clock=lambda: node.get_clock().now().nanoseconds / 1e9))
        qos = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST,
            reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
        def receive(kind, convert, message):
            try:
                spec = convert(message)
            except (AttributeError, TypeError, ValueError, OverflowError):
                spec = None  # invalid input invalidates the previous cached sample
            getattr(bridge, 'receive_' + kind)(spec)
            if kind == 'scan' and mapping is not None:
                mapping.receive(spec)
        node.create_subscription(Image, '/depth/image_raw', lambda m: receive('depth', image_spec, m), qos)
        node.create_subscription(LaserScan, '/scan', lambda m: receive('scan', scan_spec, m), qos)
        start = next_at = time.monotonic()
        while time.monotonic() - start < args.duration and count < 90:
            rclpy.spin_once(node, timeout_sec=.02)
            if time.monotonic() < next_at:
                continue
            runtime = observe_runtime()
            if runtime_identity(runtime) != runtime_identity(initial):
                raise ValueError('Runtime changed before assessment')
            diagnostic = None if mapping is None else mapping.evaluate()
            result = bridge.evaluate(tof_records(), runtime)
            if diagnostic is not None:
                # Deliberately OUTSIDE the planner envelope. Unknown hit-only
                # cells and diagnostic pose cannot supply navigation authority.
                attach_mapping_diagnostics(result, diagnostic, nominal)
            post = observe_runtime()
            if (runtime_identity(post) != runtime_identity(runtime) or
                    time.monotonic() - post['sampled_at_monotonic'] > .5):
                raise ValueError('Runtime changed/expired during assessment')
            emit(result)
            count += 1
            if result.get('bridge_fault'):
                raise ValueError(result['bridge_fault'])
            next_at = time.monotonic() + .5
        publishers = {topic: node.count_publishers(topic) for topic in (
            '/depth/image_raw', '/scan', '/toto/mapping/map', '/toto/mapping/status', '/toto/test/odometry_status')}
        emit(dict(schema='toto-live-sensor-shadow-summary-v1', records=count,
            elapsed_s=time.monotonic() - start, observed_publisher_counts=publishers,
            application_publishers_created=0, serial_opened=False, hardware_actuator_connected=False,
            decision='STOP', actuator=ZERO, runtime_unchanged=True, motion_enabled=False))
        if mapping is not None:
            final_map = mapping.mapper.snapshot(include_grid=True)
            if runtime_identity(observe_runtime()) != runtime_identity(initial):
                raise ValueError('Runtime changed before final map artifact')
            emit(dict(schema='toto-live-lidar-map-artifact-v1', decision='STOP', actuator=ZERO,
                mapping=final_map,
                nominal_body_diagnostic=None if nominal is None else nominal_preview(final_map, nominal),
                boot=initial['boot'], native_fault_sha256=initial['fault_sha256'],
                source_binding_verified=False, motion_authorized=False))
        return 0
    except Exception as exc:
        emit(dict(schema='toto-live-sensor-shadow-run-v1', records=count, decision='STOP',
            actuator=ZERO, motion_enabled=False, error=type(exc).__name__ + ': ' + str(exc)))
        return 2
    finally:
        if node is not None:
            node.destroy_node()
        if initialized:
            rclpy.shutdown()


if __name__ == '__main__':
    sys.exit(main())
