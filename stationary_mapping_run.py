"""Manual, bounded stationary-map experiment. Never enables navigation/motion.

Run only from an isolated, hash-verified staging directory on Toto. The caller
must supply the current boot ID and an exact dependency manifest. ROS imports
are intentionally in main so acceptance fixtures remain device/graph-free.
"""
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

from stationary_mapping_probe import Probe, PORT

SETUP = Path('/home/robot/robot-setup')
STAGE_CLOSURE = frozenset((
    'stationary_mapping_probe.py', 'stationary_mapping_run.py',
    'test_stationary_mapping_probe.py', 'test_stationary_mapping_run.py',
    'oi_frame_transport.py', 'oi_snapshot.py', 'serial_ownership.py', 'odom_events.py',
    'usb_identity.py', 'test_oi_frame_transport.py', 'test_serial_ownership.py',
    'test_mapping_guard.py', 'test_mapping_scan_gate.py', 'test_odom_preview.py',
    'test_odom_continuity.py', 'test_lidar_normalize.py', 'mapping_guard.py',
    'mapping_scan_gate.py', 'odom_preview_core.py', 'odom_continuity.py', 'lidar_normalize.py'))
INSTALLED_CLOSURE = frozenset((
    'mapping/mapping_session.py', 'mapping/mapping_guard.py', 'mapping/mapping_scan_gate.py',
    'mapping/lidar_normalize.py', 'mapping/slam.yaml', 'encoder-diagnostics/odom_preview_core.py',
    'encoder-diagnostics/odom_continuity.py', 'encoder-diagnostics/odom_preview_ros.py',
    'encoder-diagnostics/odometry-calibration.json', 'start-mapping-orin.sh',
    'start-odom-preview-orin.sh', 'ros-local-udp.xml', 'start-lidar-transform-orin.sh'))
BLOCKED = ('mapping_session.py', 'odom_preview_ros.py', 'stationary_watch.py',
           'idle_encoder_watch.py', 'commission_movement.py', 'commission_session.py',
           'stationary_mapping_probe.py', 'async_slam_toolbox_node',
           'static_transform_publisher', 'install_inactive_mapping.py',
           'pip install', 'apt install')


def checked_files(root, expected, required):
    if not isinstance(expected, dict) or set(expected) != required:
        raise RuntimeError('exact dependency closure required')
    for name, digest in expected.items():
        if type(digest) is not str or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise RuntimeError('invalid source digest: ' + name)
        path = root / name
        if (Path(name).is_absolute() or '..' in Path(name).parts or
                any(p.is_symlink() for p in (path, *path.parents)) or
                not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            raise RuntimeError('source closure changed: ' + name)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _accept_evidence(state, now, started):
    """Reject stale/foreign/provisional-as-navigation evidence; no actuator I/O."""
    if not finite(now) or not finite(started) or now < started:
        return False
    for key in ('odom', 'status', 'map'):
        if key not in state or not finite(state.get(key + '_received')) or not 0 <= now - state[key + '_received'] <= 1:
            return False
    c, m, grid = state['odom'].get('continuous', {}), state['status'], state['map']
    if (c.get('valid_for_test') is not True or c.get('navigation_valid') is not False or
            c.get('stationary_only') is not True or c.get('reset_required') is not False or
            c.get('phase') != 'idle' or m.get('phase') != 'mapping' or
            m.get('navigation_enabled') is not False or m.get('reset_required') is not False or
            not isinstance(m.get('origin'), str) or len(m['origin']) != 32 or
            m.get('origin') != c.get('origin') or
            not isinstance(m.get('session'), str) or len(m['session']) != 32):
        return False
    stamp, session_start = c.get('observation_time_s'), m.get('session_started_at_s')
    if (not finite(stamp) or not 0 <= now - stamp <= .75 or
            not finite(session_start) or not started <= session_start <= now or
            not all(finite(c.get(k)) and abs(c[k]) < 1e-9 for k in ('x_m', 'y_m', 'yaw_rad')) or
            not finite(c.get('remaining_s')) or not 0 < c['remaining_s'] <= 60):
        return False
    if (type(m.get('scans_forwarded')) is not int or m['scans_forwarded'] <= 0 or
            type(m.get('scans_incorporated')) is not int or m['scans_incorporated'] <= 0 or
            not finite(m.get('last_synchronized_scan_time_s')) or
            not session_start <= m['last_synchronized_scan_time_s'] <= now):
        return False
    if (grid.get('frame') != 'toto_map' or not finite(grid.get('stamp')) or
            not session_start <= grid['stamp'] <= now or
            type(grid.get('width')) is not int or type(grid.get('height')) is not int or
            not 0 < grid['width'] <= 4096 or not 0 < grid['height'] <= 4096 or
            not finite(grid.get('resolution')) or not 0 < grid['resolution'] <= 1 or
            len(grid.get('data', [])) != grid['width'] * grid['height'] or
            not all(type(v) is int and -1 <= v <= 100 for v in grid['data']) or
            not any(v >= 0 for v in grid['data'])):
        return False
    origin = grid.get('origin', {})
    if (not all(finite(origin.get(k)) for k in ('x', 'y', 'z', 'qx', 'qy', 'qz', 'qw')) or
            abs(origin['z']) > 1e-6 or abs(origin['qx']) > 1e-6 or abs(origin['qy']) > 1e-6 or
            abs(origin['qz'] ** 2 + origin['qw'] ** 2 - 1) > 1e-6):
        return False
    # The namespaced map is a stationary experimental artifact, never a
    # navigation-ready grid. It must coincide with fresh zero-pose TF.
    for key in ('map_tf', 'odom_tf'):
        tf = state.get(key, {})
        if (not finite(tf.get('stamp')) or not 0 <= now - tf['stamp'] <= 1 or
                not all(finite(tf.get(k)) for k in ('x', 'y', 'yaw'))):
            return False
    if any(abs(state['odom_tf'][k]) > 1e-9 for k in ('x', 'y', 'yaw')):
        return False
    return True


def accept_evidence(state, now, started):
    """Malformed observation fields are rejection, never an acceptance default."""
    try:
        return _accept_evidence(state, now, started)
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return False


def terminate_owned(child, first=signal.SIGINT):
    if child.poll() is not None:
        return
    os.killpg(child.pid, first)
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=2)


def main(boot, manifest_path):
    stage = Path(__file__).resolve().parent
    report = dict(passed=False, motion_commands_sent=0, navigation_enabled=False,
                  limitations=['stationary experimental map only', 'provisional lidar extrinsics',
                               'no trusted navigation odometry or physical E-stop acceptance'])
    children, streams = {}, []
    node = None
    lock = None
    rclpy = None
    probe = Probe(boot, 30)
    try:
        if os.geteuid() == 0:
            raise RuntimeError('must run unprivileged, never sudo')
        manifest = json.loads(Path(manifest_path).read_text())
        checked_files(stage, manifest['stage'], STAGE_CLOSURE)
        checked_files(SETUP, manifest['installed'], INSTALLED_CLOSURE)
        required_env = dict(ROS_LOCALHOST_ONLY='1', ROS_DOMAIN_ID='19',
                            FASTRTPS_DEFAULT_PROFILES_FILE=str(SETUP / 'ros-local-udp.xml'),
                            RMW_IMPLEMENTATION='rmw_fastrtps_cpp')
        if any(os.environ.get(key) != value for key, value in required_env.items()):
            raise RuntimeError('explicit local ROS domain/profile environment required')
        report['ros_environment'] = required_env
        probe.preflight()
        lock = open('/home/robot/robot-data/stationary-mapping-run.lock', 'a')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if subprocess.check_output(['systemctl', 'list-jobs', '--no-legend'], timeout=2).strip():
            raise RuntimeError('system jobs active')
        subprocess.run(['systemctl', 'is-active', '--quiet', 'toto-nano-power-guard.service'], check=True, timeout=2)
        if subprocess.run(['fuser', PORT], capture_output=True, timeout=2).returncode != 1:
            raise RuntimeError('serial owner or identity unknown')
        ps = subprocess.check_output(['ps', '-eo', 'args'], text=True, timeout=2)
        if any(word in line for line in ps.splitlines() for word in BLOCKED):
            raise RuntimeError('conflicting observer, motor test, transform or installer')
        if Path('/home/robot/robot-data/control/commission-stop.sock').exists():
            raise RuntimeError('another bounded-test STOP socket exists')
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as check:
            check.bind(('127.0.0.1', 17819))

        import rclpy as ros
        rclpy = ros
        from rclpy.qos import QoSProfile, DurabilityPolicy
        from std_msgs.msg import String
        from nav_msgs.msg import OccupancyGrid
        from tf2_msgs.msg import TFMessage
        from tf2_ros import Buffer, TransformListener
        rclpy.init()
        node = rclpy.create_node('toto_stationary_map_observer')
        state, seen_tf = {}, set()
        buffer = Buffer()
        listener = TransformListener(buffer, node)
        def receive_json(key, message):
            state[key] = json.loads(message.data)
            state[key + '_received'] = time.time()
        def receive_map(message):
            p, q = message.info.origin.position, message.info.origin.orientation
            state['map'] = dict(frame=message.header.frame_id,
                stamp=message.header.stamp.sec + message.header.stamp.nanosec / 1e9,
                width=message.info.width, height=message.info.height, resolution=message.info.resolution,
                origin=dict(x=p.x, y=p.y, z=p.z, qx=q.x, qy=q.y, qz=q.z, qw=q.w), data=list(message.data))
            state['map_received'] = time.time()
        def receive_tf(message):
            seen_tf.update((t.header.frame_id, t.child_frame_id) for t in message.transforms)
        node.create_subscription(String, '/toto/test/odometry_status', lambda m: receive_json('odom', m), 10)
        node.create_subscription(String, '/toto/mapping/status', lambda m: receive_json('status', m), 10)
        durable = QoSProfile(depth=100, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        node.create_subscription(OccupancyGrid, '/toto/mapping/map', receive_map,
                                 QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        node.create_subscription(TFMessage, '/tf', receive_tf, 100)
        node.create_subscription(TFMessage, '/tf_static', receive_tf, durable)
        end = time.monotonic() + 4
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.05)
            probe.preflight()
        if any(child in ('base_footprint', 'ld19', 'toto_mapping_odom') for _, child in seen_tf):
            raise RuntimeError('pre-existing target TF authority; no duplicate allowed')
        for topic in ('/toto/test/odometry_status', '/toto/mapping/status', '/toto/mapping/map', '/cmd_vel'):
            if node.count_publishers(topic):
                raise RuntimeError('pre-existing publisher: ' + topic)
        report['initial_tf_edges'] = sorted(seen_tf)
        report['started_at'] = time.time()
        # Recheck closure immediately before executing its entry points.
        checked_files(stage, manifest['stage'], STAGE_CLOSURE)
        checked_files(SETUP, manifest['installed'], INSTALLED_CLOSURE)
        def launch(name, command):
            stream = open(stage / (name + '.log'), 'xb')
            streams.append(stream)
            children[name] = subprocess.Popen(command, cwd=stage, stdout=stream,
                stderr=subprocess.STDOUT, start_new_session=True)
        launch('odom', ['bash', str(SETUP / 'start-odom-preview-orin.sh')])
        launch('mapping', ['bash', str(SETUP / 'start-mapping-orin.sh')])
        launch('static_tf', ['bash', str(SETUP / 'start-lidar-transform-orin.sh')])
        # Let the event receiver and status subscriber discover one another
        # before the first valid stationary event is emitted by the owner.
        end = time.monotonic() + 3
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.05)
            probe.preflight()
            if any(p.poll() is not None for p in children.values()):
                raise RuntimeError('observation process exited during startup')
        launch('probe', [sys.executable, str(stage / 'stationary_mapping_probe.py'), boot, '30'])
        end = time.monotonic() + 38
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.03)
            probe.preflight()
            if any(children[k].poll() is not None for k in ('odom', 'mapping', 'static_tf')):
                raise RuntimeError('observation process exited unexpectedly')
            if children['probe'].poll() is not None:
                break
            if state.get('status', {}).get('phase') == 'halted':
                raise RuntimeError('mapping halted: ' + str(state['status'].get('reason')))
            for key, parent in (('map_tf', 'toto_map'), ('odom_tf', 'toto_mapping_odom')):
                try:
                    t = buffer.lookup_transform(parent, 'base_footprint', rclpy.time.Time())
                except Exception:
                    continue
                p, q = t.transform.translation, t.transform.rotation
                state[key] = dict(stamp=t.header.stamp.sec + t.header.stamp.nanosec / 1e9,
                    x=p.x, y=p.y, yaw=math.atan2(2 * (q.w*q.z + q.x*q.y), 1 - 2*(q.y*q.y + q.z*q.z)))
            now = time.time()
            if accept_evidence(state, now, report['started_at']) and 'map_evidence' not in report:
                report['map_evidence'] = json.loads(json.dumps(state, allow_nan=False))
                report['accepted_at'] = now
        if children['probe'].poll() is None:
            raise RuntimeError('bounded observer failed to exit')
        report['probe_exit'] = children['probe'].returncode
        # Child log may contain an error diagnostic; require an actual complete
        # final report, not a missing-field default or a successful process alone.
        report['probe'] = json.loads((stage / 'probe.log').read_text().splitlines()[-1])
        if children['probe'].returncode != 0 or report['probe'].get('passed') is not True:
            raise RuntimeError('stationary observer did not pass')
        if 'map_evidence' not in report:
            raise RuntimeError('no fresh current-session map/TF acceptance')
        report['passed'] = True
    except BaseException as error:
        report['error'] = type(error).__name__ + ': ' + str(error)
    finally:
        report['cleanup_errors'] = []
        # Always stop sole serial owner FIRST, allowing ZERO/POWER cleanup.
        for name in ('probe', 'mapping', 'odom', 'static_tf'):
            if name in children:
                try:
                    terminate_owned(children[name], signal.SIGTERM if name == 'probe' else signal.SIGINT)
                except BaseException as error:
                    report['cleanup_errors'].append(name + ': ' + str(error))
        for stream in streams:
            stream.close()
        if 'probe' in children and 'probe' not in report:
            try:
                report['probe'] = json.loads((stage / 'probe.log').read_text().splitlines()[-1])
            except (ValueError, IndexError, OSError) as error:
                report['cleanup_errors'].append('missing probe cleanup report: ' + str(error))
        if node is not None:
            node.destroy_node()
        if rclpy is not None and rclpy.ok():
            rclpy.shutdown()
        if lock is not None:
            lock.close()
        report['finished_at'] = time.time()
        if report['cleanup_errors']:
            report['passed'] = False
        (stage / 'result.json').write_text(json.dumps(report, sort_keys=True, allow_nan=False))
        print(json.dumps({k: v for k, v in report.items() if k not in ('probe', 'map_evidence')}, sort_keys=True), flush=True)
    return 0 if report['passed'] is True else 1


if __name__ == '__main__':
    def interrupted(signum, _frame):
        raise KeyboardInterrupt('signal ' + str(signum))
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    raise SystemExit(main(*sys.argv[1:]))
