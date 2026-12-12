"""Optional receive-only ROS archiver and offline verifier; never drive control.

The capture subcommand is NOT a commissioning tool. It needs a distinct agreed
no-motion scene plus externally pinned setup, runtime and software inventory.
Importing this module, fingerprint and verify do not initialize ROS.
"""
import argparse
import json
from pathlib import Path
import re
import time

from live_sensor_shadow_run import read_bounded, require_ros_environment
from sensor_archive_session import (ArchiveSession, PARENT, MAX_DURATION_NS,
                                    digest, json_bytes, source_inventory, verify_archive)


def capture(args):
    session = node = rclpy = None
    initialized = False
    result, failure = None, None
    try:
        require_ros_environment()
        setup_path = Path(args.setup)
        if (not setup_path.is_absolute() or setup_path.parent != PARENT or
                setup_path.resolve(strict=True) != setup_path or
                re.fullmatch(r'sensor-raw-setup\.[A-Za-z0-9_-]{8,48}\.json', setup_path.name) is None):
            raise ValueError('Setup must be a pinned local robot-data regular file')
        session = ArchiveSession(args.output_dir, expected_boot=args.expected_boot,
            expected_fault_sha256=args.expected_fault_sha256,
            setup_bytes=read_bounded(setup_path, 4096),
            expected_setup_sha256=args.expected_setup_sha256,
            expected_code_sha256=args.expected_code_sha256, samples=args.samples)
        # No device drivers or planner imports. Only the two existing ROS topics.
        import rclpy
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
        from sensor_msgs.msg import Image, LaserScan
        rclpy.init(args=[])
        initialized = True
        node = Node('toto_diagnostic_raw_archive', enable_rosout=False,
                    start_parameter_services=False, use_global_arguments=False)
        session.source_clock = lambda: node.get_clock().now().nanoseconds
        qos = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST,
            reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
        node.create_subscription(Image, '/depth/image_raw', lambda m: session.receive('depth', m), qos)
        node.create_subscription(LaserScan, '/scan', lambda m: session.receive('scan', m), qos)
        while rclpy.ok() and not session.completed:
            # Communication silence cannot become a successful empty capture.
            session._guard()
            if time.monotonic_ns() - session.start_ns >= MAX_DURATION_NS:
                raise ValueError('Missing streams at bounded capture deadline')
            rclpy.spin_once(node, timeout_sec=.02)
        result = session.seal()
    except Exception as error:
        failure = error
        if session is not None:
            session.abort(error)
    finally:
        for cleanup in ((node.destroy_node if node is not None else None),
                        (rclpy.shutdown if rclpy is not None and initialized else None)):
            try:
                if cleanup is not None:
                    cleanup()
            except Exception as error:
                failure = failure or error
        if session is not None:
            if failure is not None:
                session.abort(failure)
            try:
                session.close()
            except Exception as error:
                failure = failure or error
    # A completed receipt is emitted only after receiver cleanup succeeds.
    if failure is not None:
        print(json.dumps(dict(schema='toto-diagnostic-sensor-archive-receipt-v1',
            completed=False, error=type(failure).__name__, partial_artifacts_may_remain=True,
            motion_authorized=False, current_live_evidence=False), allow_nan=False))
        return 1
    print(json.dumps(dict(result, schema='toto-diagnostic-sensor-archive-receipt-v1'),
                     sort_keys=True, allow_nan=False))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('fingerprint', help='Hash the exact local five-source software bundle; no ROS')
    verify = modes.add_parser('verify', help='Verify pinned historical bytes; no ROS')
    verify.add_argument('--archive', required=True)
    verify.add_argument('--expected-manifest-sha256', required=True)
    verify.add_argument('--require-same-code', action='store_true',
                        help='Require the exact original five-source software bundle too')
    live = modes.add_parser('capture', help='Explicit bounded receive-only diagnostic attempt')
    live.add_argument('--live-read-only', action='store_true', required=True)
    live.add_argument('--expected-boot', required=True)
    live.add_argument('--expected-fault-sha256', required=True)
    live.add_argument('--setup', required=True)
    live.add_argument('--expected-setup-sha256', required=True)
    live.add_argument('--expected-code-sha256', required=True)
    live.add_argument('--output-dir', required=True)
    live.add_argument('--samples', type=int, default=3)
    args = parser.parse_args(argv)
    if args.mode == 'capture':
        return capture(args)
    try:
        if args.mode == 'fingerprint':
            inventory = source_inventory()
            result = dict(source_inventory=inventory,
                          source_inventory_sha256=digest(json_bytes(inventory)))
        else:
            result = verify_archive(args.archive, args.expected_manifest_sha256,
                                    require_same_code=args.require_same_code)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 0
    except Exception as error:
        print(json.dumps(dict(completed=False, error=type(error).__name__,
                              motion_authorized=False, current_live_evidence=False)))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
