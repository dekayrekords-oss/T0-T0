"""Bounded /scan recorder for stationary alignment; no device opens or publishers.

Records are unqualified offline evidence. A stationary scene is NOT proven by
receiving scans. The operator must independently establish robot/panel stability
and the physical reference before any alignment diagnostic is interpreted.
"""
import argparse
import copy
import hashlib
import json
import math
import re
import sys
import time

from live_sensor_shadow_run import (observe_runtime, require_ros_environment,
                                    runtime_identity, scan_spec)

SCHEMA = 'toto-stationary-lidar-capture-v1'
MAX_RAYS, MAX_RECORDS, MAX_SECONDS = 10000, 40, 8.


def number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and abs(value) < 1e12
    except OverflowError:
        return False


def check_runtime(snapshot, boot, fault_sha):
    if (type(snapshot) is not dict or snapshot.get('host') != 'toto-orin'
            or snapshot.get('boot') != boot or snapshot.get('fault_sha256') != fault_sha
            or snapshot.get('motion_enabled') is not False
            or snapshot.get('firmware_block') is not True
            or snapshot.get('drive_gate_absent') is not True
            or snapshot.get('fault_active') is not True):
        raise ValueError('Runtime changed or no-motion pins not satisfied')


class ScanCapture:
    """Pure bounded record collector; clocks/runtime are observations, not authority."""
    def __init__(self, *, boot, fault_sha, samples=12):
        if (type(boot) is not str or re.fullmatch(r'[0-9a-f-]{36}', boot) is None
                or type(fault_sha) is not str or re.fullmatch(r'[0-9a-f]{64}', fault_sha) is None
                or type(samples) is not int or not 8 <= samples <= MAX_RECORDS):
            raise ValueError('Explicit boot/fault pins and 8..40 samples required')
        self.boot, self.fault_sha, self.samples = boot, fault_sha, samples
        self._records, self.error = [], None
        self.initial_runtime = None

    @property
    def records(self):
        return copy.deepcopy(self._records)

    def reject(self, reason):
        if self.error is None:
            self.error = str(reason)[:180]

    def receive(self, scan, runtime, *, source_now_s, receipt_monotonic_s):
        if self.error or len(self._records) >= self.samples:
            return False
        try:
            check_runtime(runtime, self.boot, self.fault_sha)
            identity = runtime_identity(runtime)
            if self.initial_runtime is not None and identity != self.initial_runtime:
                raise ValueError('Observed runtime identity changed')
            if not number(source_now_s) or not number(receipt_monotonic_s) or receipt_monotonic_s < 0:
                raise ValueError('Invalid receipt clocks')
            if type(scan) is not dict or scan.get('frame_id') != 'ld19':
                raise ValueError('Expected original ld19 scan frame')
            keys = ('angle_min', 'angle_increment', 'range_min', 'range_max',
                    'source_stamp_s', 'scan_time')
            if any(not number(scan.get(key)) for key in keys):
                raise ValueError('Invalid scan metadata')
            raw = scan.get('ranges')
            if type(raw) is not list or not 50 <= len(raw) <= MAX_RAYS:
                raise ValueError('Invalid scan ray count')
            if (not -2*math.pi <= scan['angle_min'] <= 2*math.pi
                    or not 0 < scan['angle_increment'] <= .15
                    or (len(raw)-1)*scan['angle_increment'] > 2*math.pi+.01
                    or not 0 <= scan['range_min'] < scan['range_max'] <= 100
                    or not 0 <= scan['scan_time'] <= .5
                    or not 0 < scan['source_stamp_s'] <= source_now_s
                    or source_now_s-scan['source_stamp_s']+scan['scan_time'] > .5):
                raise ValueError('Invalid geometry or stale/future scan at receipt')
            ranges = []
            for value in raw:
                if value is not None and type(value) not in (int, float):
                    raise ValueError('Invalid range type')
                # Native nonfinite/no-return measurements remain UNKNOWN.
                if value is None or (type(value) is float and not math.isfinite(value)):
                    ranges.append(None)
                elif not number(value):
                    raise ValueError('Range exceeds numeric bound')
                else:
                    ranges.append(value)
            if self._records:
                first, last = self._records[0], self._records[-1]
                if (scan['source_stamp_s'] <= last['scan']['source_stamp_s']
                        or source_now_s <= last['source_now_s']
                        or receipt_monotonic_s <= last['receipt_monotonic_s']):
                    raise ValueError('Source/receipt clock replay or regression')
                mono_delta = receipt_monotonic_s-first['receipt_monotonic_s']
                wall_delta = source_now_s-first['source_now_s']
                if mono_delta > MAX_SECONDS or abs(mono_delta-wall_delta) > .05:
                    raise ValueError('Capture time limit or clock discontinuity')
            self.initial_runtime = identity
            frozen = {key: scan[key] for key in keys}
            frozen.update(frame_id='ld19', ranges=ranges)
            self._records.append(dict(scan=frozen, source_now_s=source_now_s,
                                      receipt_monotonic_s=receipt_monotonic_s))
            return True
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            self.reject(exc)
            return False

    def finish(self, runtime):
        try:
            check_runtime(runtime, self.boot, self.fault_sha)
            if runtime_identity(runtime) != self.initial_runtime:
                raise ValueError('Final runtime differs')
            if len(self._records) != self.samples:
                raise ValueError('Incomplete capture')
            if self._records[-1]['receipt_monotonic_s']-self._records[0]['receipt_monotonic_s'] < .7:
                raise ValueError('Insufficient temporal baseline')
        except (ValueError, IndexError) as exc:
            self.reject(exc)
        records = [] if self.error else self.records
        digest = hashlib.sha256(json.dumps(records, sort_keys=True,
                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        return dict(schema=SCHEMA, status='REJECTED' if self.error else 'CAPTURED_UNQUALIFIED',
            error=self.error, captured_count=len(self._records), records=records,
            records_sha256=digest, expected_boot=self.boot, native_fault_sha256=self.fault_sha,
            evidence_kind='offline_archive', freshness_scope='at_receipt_only',
            source_binding_verified=False, physical_stationarity_verified=False,
            geometry_qualified=False, navigation_qualified=False, motion_authorized=False,
            tf_published=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-only', required=True, action='store_true')
    parser.add_argument('--expected-boot', required=True)
    parser.add_argument('--expected-fault-sha256', required=True)
    parser.add_argument('--samples', type=int, default=12)
    args = parser.parse_args(argv)
    node, initialized, collector = None, False, None
    try:
        collector = ScanCapture(boot=args.expected_boot, fault_sha=args.expected_fault_sha256,
                                samples=args.samples)
        require_ros_environment()
        check_runtime(observe_runtime(), args.expected_boot, args.expected_fault_sha256)
        import rclpy
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
        from sensor_msgs.msg import LaserScan
        rclpy.init(args=[])
        initialized = True
        node = Node('toto_stationary_lidar_capture', enable_rosout=False,
                    start_parameter_services=False, use_global_arguments=False)
        if node.get_parameter('use_sim_time').value is not False:
            raise ValueError('Simulation clock is not live evidence')
        def receive(message):
            try:
                if node.count_publishers('/scan') != 1:
                    raise ValueError('Expected exactly one existing /scan publisher')
                collector.receive(scan_spec(message), observe_runtime(),
                    source_now_s=node.get_clock().now().nanoseconds/1e9,
                    receipt_monotonic_s=time.monotonic())
            except Exception as exc:
                collector.reject(type(exc).__name__ + ': ' + str(exc))
        qos = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST,
            reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
        node.create_subscription(LaserScan, '/scan', receive, qos)
        end = time.monotonic()+MAX_SECONDS
        while not collector.error and len(collector._records) < collector.samples and time.monotonic() < end:
            check_runtime(observe_runtime(), args.expected_boot, args.expected_fault_sha256)
            rclpy.spin_once(node, timeout_sec=.1)
        result = collector.finish(observe_runtime())
        if node.count_publishers('/scan') != 1:
            raise ValueError('Scan source count changed')
        print(json.dumps(result, allow_nan=False, separators=(',', ':')), flush=True)
        return 0 if result['status'] == 'CAPTURED_UNQUALIFIED' else 2
    except Exception as exc:
        print(json.dumps(dict(schema=SCHEMA, status='REJECTED', records=[],
            error=type(exc).__name__+': '+str(exc)[:180], motion_authorized=False,
            geometry_qualified=False, tf_published=False), allow_nan=False), flush=True)
        return 2
    finally:
        if node is not None:
            node.destroy_node()
        if initialized:
            rclpy.shutdown()


if __name__ == '__main__':
    sys.exit(main())
