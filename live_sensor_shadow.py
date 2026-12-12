"""Real receive data -> existing shadow planner, with no actuator interface.

This bridge deliberately provides NO map, pose, footprint or qualification.
Sensor availability is not evidence of known-free robot-space geometry.
Diagnostics continue through an existing fault, but the same real fault is
passed unchanged to the planner. No test fixtures or simulated poses are used.
"""
import copy
import math
import threading
import time

from kinect_depth_evidence import assess_depth, finite, MAX_BYTES
from obstacle_evidence import assess_sensor_payloads
from shadow_navigation import ShadowNavigator

SERIALS = {'1': 'E66554A14B174023', '2': 'E66554A14B623A23'}
LABELS = {'1': 'robot_right', '2': 'robot_left'}
IDS = {LABELS[b]: serial for b, serial in SERIALS.items()}
ZERO = {'left_m_s': 0., 'right_m_s': 0.}


class LiveSensorShadow:
    def __init__(self, *, expected_boot, session, expected_fault_sha256,
                 clock=time.monotonic, source_clock=time.time, backend='numpy',
                 native_diagnostics=False):
        if type(native_diagnostics) is not bool:
            raise ValueError('Native diagnostics flag must be boolean')
        if (type(expected_fault_sha256) is not str or len(expected_fault_sha256) != 64
                or any(c not in '0123456789abcdef' for c in expected_fault_sha256)):
            raise ValueError('Explicit persistent fault hash pin required')
        if backend == 'numpy':
            import numpy  # noqa: F401: preload outside receive timing
        self.clock, self.source_clock = clock, source_clock
        self.boot, self.session, self.fault_hash = expected_boot, session, expected_fault_sha256
        self.backend = backend
        self.native_diagnostics = native_diagnostics
        self._lock = threading.RLock()
        self.navigator = ShadowNavigator(clock=clock, expected_boot=expected_boot,
            expected_session=session, tof_identities=IDS, depth_backend=backend)
        self.cache, self.last_stamp, self.errors = {}, {}, {}
        self.received = {'depth': 0, 'scan': 0}
        self.rejected = {'depth': 0, 'scan': 0}
        self.origin = self.previous = None
        self.latched = None
        self.planner_fault = None
        self.sequence = 0
        self.tof_seen = {}

    def _times(self):
        mono, source = self.clock(), self.source_clock()
        if (not finite(mono) or not finite(source) or
                not 0 <= mono <= 1e15 or not 0 < source <= 1e15):
            raise ValueError('Invalid receive clock')
        if self.previous is not None:
            pm, ps = self.previous
            if mono < pm or source < ps:
                raise ValueError('Receive clock regressed')
        if self.origin is None:
            self.origin = mono, source
        om, os = self.origin
        drift = (mono-om)-(source-os)
        if abs(drift) > .05:
            raise ValueError('Source/monotonic clock discontinuity')
        self.previous = mono, source
        return mono, source, max(0., drift)

    def _receive(self, kind, spec):
        try:
            if self.latched:
                raise ValueError(self.latched)
            mono, source, drift = self._times()
            if type(spec) is not dict:
                raise ValueError('Raw message dictionary required')
            stamp = spec.get('source_stamp_s')
            if (not finite(stamp) or stamp <= 0 or stamp > source or
                    source-stamp+drift > .5 or stamp <= self.last_stamp.get(kind, 0)):
                raise ValueError('Missing, stale, future or repeated source stamp')
            if kind == 'depth':
                data = spec.get('data')
                if type(data) not in (bytes, bytearray) or not 0 < len(data) <= MAX_BYTES:
                    raise ValueError('Invalid bounded depth bytes')
                item = {key: spec.get(key) for key in
                        ('width','height','encoding','step','is_bigendian','frame_id')}
                item['data'] = bytes(data)
            else:
                ranges = spec.get('ranges')
                low, high, scan_time = spec.get('range_min'), spec.get('range_max'), spec.get('scan_time')
                if (type(ranges) is not list or not 50 <= len(ranges) <= 10000 or
                        not finite(low) or not finite(high) or not 0 <= low < high <= 100 or
                        not finite(scan_time) or not 0 <= scan_time <= .5 or
                        type(spec.get('frame_id')) is not str or not spec['frame_id']):
                    raise ValueError('Invalid bounded scan metadata')
                item = {key: spec.get(key) for key in ('angle_min','angle_increment','frame_id')}
                item['ranges'] = [r if finite(r) and max(0., low) < r <= high else None
                                  for r in ranges]
                item['scan_time'] = scan_time
            self.cache[kind] = (item, mono, source-stamp+drift, stamp)
            self.last_stamp[kind] = stamp
            self.received[kind] += 1
            self.errors.pop(kind, None)
            return True
        except (ValueError, TypeError, OverflowError) as error:
            self.cache.pop(kind, None)
            self.errors[kind] = str(error)
            self.rejected[kind] += 1
            if 'clock' in str(error).lower():
                self.latched = self.latched or str(error)
            return False

    def receive_depth(self, spec):
        with self._lock:
            return self._receive('depth', spec)

    def receive_scan(self, spec):
        with self._lock:
            return self._receive('scan', spec)

    def _aged(self, kind, mono, source, drift):
        if kind not in self.cache:
            return None
        data, receipt, original_age, stamp = self.cache[kind]
        elapsed = mono-receipt
        age = max(original_age+elapsed, source-stamp+drift)
        if elapsed < 0 or age < 0:
            raise ValueError('Negative sensor age')
        out = dict(data)
        if kind == 'depth':
            out.update(receipt_age_s=elapsed, source_age_s=age)
        else:
            # Conservative oldest-ray allowance; neither callback nor scan-end
            # timestamp is certified as acquisition time by this bridge.
            out['age_s'] = age+out.pop('scan_time')
        return out

    def _tofs(self, records, mono):
        result = []
        records = records if type(records) is list and len(records) == 2 else [None, None]
        for board, raw in zip(('1','2'), records):
            item = dict(board=board, usb_serial=SERIALS[board], observed_mount_label=None,
                fresh=False, connected=False, location_identified=False,
                grid_mm=None, age_s=1e9, orientation_verified=False, navigation_enabled=False)
            if type(raw) is dict:
                stamp = raw.get('sampled_monotonic')
                age = mono-stamp if finite(stamp) else -1
                counter, connections = raw.get('grids'), raw.get('connections')
                grid = raw.get('grid_mm')
                shape = (type(grid) is list and len(grid) == 8 and
                    all(type(row) is list and len(row) == 8 and
                        all(v is None or type(v) is int and 20 <= v <= 3500 for v in row) for row in grid))
                valid = (raw.get('boot_id') == self.boot and raw.get('board') == board
                    and raw.get('usb_serial') == SERIALS[board] and 0 <= age < 1
                    and raw.get('observed_mount_label') == LABELS[board]
                    and raw.get('location_identified') is True and raw.get('connected') is True and shape)
                valid = valid and (type(counter) is int and 1 <= counter <= 2**53
                                   and type(connections) is int and 1 <= connections <= 2**53)
                prior = self.tof_seen.get(board)
                if valid and prior is not None:
                    old_counter, old_stamp, old_connections, old_grid, receipt, initial_age = prior
                    if (counter < old_counter or stamp < old_stamp or connections < old_connections
                            or counter == old_counter and (stamp != old_stamp or grid != old_grid
                                                          or connections != old_connections)
                            or counter > old_counter and stamp <= old_stamp):
                        valid = False
                        self.errors['tof_'+board] = 'ToF source counter/stamp replay or inconsistent renewal'
                    elif counter == old_counter:
                        age = max(age, initial_age+mono-receipt)
                        valid = age < 1.
                if valid:
                    if prior is None or counter > prior[0]:
                        self.tof_seen[board] = (counter, stamp, connections, copy.deepcopy(grid), mono, age)
                    self.errors.pop('tof_'+board, None)
                    item.update(fresh=True, connected=True, location_identified=True,
                                observed_mount_label=LABELS[board], grid_mm=copy.deepcopy(grid), age_s=age)
            result.append(item)
        return result

    def evaluate(self, tof_records, runtime):
        with self._lock:
            return self._evaluate(tof_records, runtime)

    def _evaluate(self, tof_records, runtime):
        self.sequence += 1
        reasons = ['Qualified occupancy map unavailable', 'Qualified localization/pose unavailable',
                   'Accepted robot footprint/extrinsics/coverage unavailable']
        depth_result = sensor_result = None
        native = None
        captured = None
        try:
            mono, source, drift = self._times()
            captured = mono
            valid_runtime = (type(runtime) is dict and runtime.get('host') == 'toto-orin'
                and runtime.get('boot') == self.boot and runtime.get('motion_enabled') is False
                and runtime.get('firmware_block') is True and runtime.get('drive_gate_absent') is True
                and runtime.get('fault_sha256') == self.fault_hash
                and finite(runtime.get('sampled_at_monotonic'))
                and 0 <= mono-runtime['sampled_at_monotonic'] <= .5
                and type(runtime.get('fault_active')) is bool)
            if not valid_runtime:
                self.latched = self.latched or 'Runtime identity, no-motion policy or fault pin changed'
            persistent = not valid_runtime or runtime['fault_active']
            if persistent:
                reasons.append('Persistent native fault active/unknown; not cleared')
            depth = self._aged('depth', mono, source, drift)
            scan = self._aged('scan', mono, source, drift)
            sensors = dict(scan=scan, tof=self._tofs(tof_records, mono))
            if depth is not None:
                depth_result = assess_depth(backend=self.backend, **depth)
            if depth_result is None or not depth_result['payload_valid']:
                reasons.append('Depth missing, stale or malformed')
            elif depth_result['unknown_pixels']:
                reasons.append('Unknown depth pixels are not free space')
            sensor_result = assess_sensor_payloads(sensors, expected_boot=self.boot,
                                                  expected_tof_identities=IDS)
            if not sensor_result['sensor_payloads_valid']:
                reasons.append('Lidar/ToF missing, stale or malformed')
            if not sensor_result['scan']['complete_observed_coverage']:
                reasons.append('Lidar unknown rays/coverage incomplete')
            if not sensor_result['tof']['complete_observed_coverage']:
                reasons.append('ToF unknown cells/coverage incomplete')
            envelope = dict(boot=self.boot, session=self.session, sequence=self.sequence,
                captured_at=captured, disconnected=bool(self.latched), persistent_fault=persistent,
                sensors=sensors, depth=depth, grid=None, start=None, goal=None, footprint=None)
            planner = self.navigator.ingest(envelope)
            if planner.get('fault') is not None:
                # A ShadowNavigator fault is terminal for this bounded bridge
                # session too.  Do not hide exhaustion or reconstruct/reset the
                # navigator after a source/clock contract failure.  This is
                # deliberately separate from the bridge fault: raw diagnostics
                # must continue while a native fault is present.
                self.planner_fault = self.planner_fault or str(planner['fault'])[:160]
            if planner['synthetic_route_found'] or planner['motion_authorized']:
                raise ValueError('Unexpected planner authority or route without geometry')
            if self.native_diagnostics:
                from native_obstacle_view import native_sensor_layers
                native = native_sensor_layers(depth, sensors['tof'],
                    expected_tof_identities=IDS, backend=self.backend)
            end_mono, end_source, end_drift = self._times()
            if valid_runtime and end_mono-runtime['sampled_at_monotonic'] > .5:
                self.latched = self.latched or 'Runtime fault/policy snapshot expired during assessment'
                planner = self.navigator.ingest(None)
            # Diagnostics retain processing age too; never report a formerly
            # fresh input as still fresh just because assessment completed.
            if depth is not None:
                age = max(depth['source_age_s']+end_mono-captured,
                          end_source-self.cache['depth'][3]+end_drift)
                if age > .5:
                    reasons.append('Depth expired during assessment')
                    depth_result['payload_valid'] = False
                depth_result['source_age_s'] = age
                depth_result['receipt_age_s'] = end_mono-self.cache['depth'][1]
            if scan is not None and scan['age_s']+end_mono-captured >= .5:
                sensor_result['sensor_payloads_valid'] = False
                sensor_result['scan']['valid'] = False
                sensor_result['scan']['complete_observed_coverage'] = False
                reasons.append('Lidar expired during assessment')
            if any(item['age_s']+end_mono-captured >= 1. for item in sensors['tof']):
                sensor_result['sensor_payloads_valid'] = False
                sensor_result['tof']['valid'] = False
                sensor_result['tof']['complete_observed_coverage'] = False
                reasons.append('ToF expired during assessment')
            if native is not None:
                from native_obstacle_view import finish_native_layers
                finish_native_layers(native, end_mono-captured,
                    policy_ok=valid_runtime and self.latched is None,
                    depth_source_age_s=None if depth_result is None else depth_result.get('source_age_s'))
        except Exception as error:
            native = None
            self.latched = self.latched or str(error) or 'Live bridge failed'
            # Invalid intake is terminal in the existing planner, with no
            # reset/reconstruction or fabricated healthy envelope.
            planner = self.navigator.ingest(None)
        if self.latched:
            reasons.append(self.latched)
        if self.planner_fault:
            reasons.append('Shadow planner terminal fault: ' + self.planner_fault)
        result = dict(schema='toto-live-sensor-shadow-v1', sequence=self.sequence,
            captured_at_monotonic=captured, evidence_kind='live_received_diagnostics',
            motion_authorized=False, navigation_qualified=False, geometry_usable=False,
            coverage_qualified=False, localization_qualified=False, source_binding_verified=False,
            decision='STOP', stop=True, actuator_command=dict(ZERO), device_opened=False,
            serial_opened=False, hardware_actuator_connected=False, planner=planner,
            depth=depth_result, sensors=sensor_result, blockers=list(dict.fromkeys(reasons)),
            received=dict(self.received), rejected=dict(self.rejected), receive_errors=dict(self.errors),
            bridge_fault=self.latched, planner_fault=self.planner_fault)
        if self.native_diagnostics:
            result['native_obstacle_view'] = native
        return result
