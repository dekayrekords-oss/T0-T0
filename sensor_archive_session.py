"""Diagnostic-only bounded archive session and offline verifier.

No ROS, device, actuator or network APIs. A completed archive is historical
bytes, not qualified geometry, source authenticity, live data or motion input.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import time

from live_sensor_shadow_run import observe_runtime, read_bounded
from sensor_raw_archive import AUTHORITY, encode_depth, encode_scan, decode_record

SCHEMA = 'toto-diagnostic-sensor-archive-v1'
PARENT = Path('/home/robot/robot-data')
MAX_RECORDS_PER_KIND = 6
MAX_MANIFEST = 131072
MAX_PAYLOAD = 480 * 1536
MAX_DURATION_NS = 15_000_000_000
RUNTIME_KEYS = {'host', 'boot', 'motion_enabled', 'firmware_block',
                'drive_gate_absent', 'fault_sha256', 'fault_active',
                'sampled_at_monotonic'}
SOURCES = ('sensor_raw_archive.py', 'sensor_archive_session.py',
           'sensor_archive_run.py', 'live_sensor_shadow_run.py',
           'kinect_depth_evidence.py')
TRANSPORT = dict(topics=dict(depth='/depth/image_raw', scan='/scan'),
    qos=dict(history='KEEP_LAST', depth=1, reliability='BEST_EFFORT', durability='VOLATILE'),
    environment=dict(ROS_LOCALHOST_ONLY='1', ROS_DOMAIN_ID='19',
                     RMW_IMPLEMENTATION='rmw_cyclonedds_cpp'),
    source_authentication_verified=False,
    evidence='configured_receive_transport_only_not_hardware_identity')
MANIFEST_KEYS = {'schema', 'completed', 'attempt', 'attempt_sha256', 'records',
    'header_plausibility_receipts', 'elapsed_monotonic_ns', 'final_runtime',
    'authority', 'current_live_evidence', 'application_publishers_created',
    'device_opened', 'serial_opened', 'head_commands_sent', 'wheel_commands_sent'}
RECORD_KEYS = {'filename', 'kind', 'observer_sequence', 'stream_sequence',
    'metadata', 'header_relation', 'diagnostic_quota_eligible', 'guard_times_ns',
    'runtime_pre', 'runtime_post_copy', 'runtime_post_write', 'topic'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'),
                       allow_nan=False) + '\n').encode('utf-8')


def strict_json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    def reject(_value):
        raise ValueError('Nonfinite JSON value')
    return json.loads(data, object_pairs_hook=pairs, parse_constant=reject)


def sha(value):
    if type(value) is not str or re.fullmatch('[0-9a-f]{64}', value) is None:
        raise ValueError('Invalid SHA256 pin')
    return value


def authority(value):
    if (type(value) is not dict or set(value) != set(AUTHORITY) or
            any(value[k] is not False for k in AUTHORITY)):
        raise ValueError('Archive authority must remain explicitly false')


def source_inventory():
    root = Path(__file__).resolve().parent
    return {name: digest(read_bounded(root / name, 131072)) for name in SOURCES}


def validate_setup(data, expected_sha256):
    if type(data) is not bytes or not 1 <= len(data) <= 4096:
        raise ValueError('Setup size/type')
    if digest(data) != sha(expected_sha256):
        raise ValueError('Setup digest mismatch')
    value = strict_json(data)
    required = {'schema', 'scene_label', 'reported_context',
                'placement_verified', 'motion_authorized'}
    if (type(value) is not dict or set(value) != required or
            value['schema'] != 'toto-raw-scene-description-v1' or
            type(value['scene_label']) is not str or
            not 1 <= len(value['scene_label']) <= 160 or
            type(value['reported_context']) is not dict or
            value['placement_verified'] is not False or
            value['motion_authorized'] is not False):
        raise ValueError('Invalid unverified scene description')
    return value


def validate_runtime(value, expected_boot, expected_fault_sha256, now_ns):
    if (type(expected_boot) is not str or
            re.fullmatch('[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot) is None):
        raise ValueError('Expected boot must be an exact UUID')
    sha(expected_fault_sha256)
    if type(value) is not dict or set(value) != RUNTIME_KEYS:
        raise ValueError('Incomplete observed runtime')
    sampled = value['sampled_at_monotonic']
    if (type(now_ns) is not int or now_ns <= 0 or
            type(sampled) not in (int, float) or not math.isfinite(sampled) or
            not 0 <= now_ns / 1e9 - sampled <= .5 or
            value['host'] != 'toto-orin' or value['boot'] != expected_boot or
            value['fault_sha256'] != expected_fault_sha256 or
            value['motion_enabled'] is not False or
            value['firmware_block'] is not True or
            value['drive_gate_absent'] is not True or
            value['fault_active'] is not True):
        raise ValueError('No-motion runtime/fault pin changed, unknown or stale')
    return {k: v for k, v in value.items() if k != 'sampled_at_monotonic'}


def _private_directory(path, parent):
    path, parent = Path(path), Path(parent)
    if (not path.is_absolute() or not parent.is_absolute() or path.parent != parent
            or parent.resolve(strict=True) != parent or
            re.fullmatch(r'sensor-raw-capture\.[A-Za-z0-9_-]{8,48}', path.name) is None):
        raise ValueError('Archive must be a direct private canonical child')
    info = parent.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError('Unsafe archive parent')
    return path, parent


def _open_dir(path, *, dir_fd=None):
    fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise ValueError('Archive directory must be private and owned')
    return fd


def _read_at(fd, name, limit):
    if type(name) is not str or '/' in name or name in ('', '.', '..'):
        raise ValueError('Nonlocal archive filename')
    source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        before = os.fstat(source)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or
                before.st_uid != os.getuid() or before.st_mode & 0o077 or
                before.st_size > limit):
            raise ValueError('Unsafe or oversized archive member')
        chunks, size = [], 0
        while size <= limit:
            chunk = os.read(source, min(65536, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        after = os.fstat(source)
        current = os.stat(name, dir_fd=fd, follow_symlinks=False)
        fields = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        if size > limit or fields(before) != fields(after) or fields(after) != fields(current):
            raise ValueError('Archive member changed during read')
        return b''.join(chunks)
    finally:
        os.close(source)


def _write_at(fd, name, payload):
    target = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=fd)
    with os.fdopen(target, 'wb') as stream:
        if stream.write(payload) != len(payload):
            raise OSError('Short archive member write')
        stream.flush()
        os.fsync(stream.fileno())


def relation(stamp, previous):
    if previous is None:
        return 'first_observed_header'
    return ('increasing_observed_header' if stamp > previous else
            'duplicate_observed_header' if stamp == previous else 'backward_observed_header')


class ArchiveSession:
    """Independent diagnostic receiver. Native fault remains ACTIVE throughout.

    Three increasing, age-within-bound callback headers per kind are requested;
    they are not three authenticated hardware acquisitions. Up to six receipts
    per kind retain duplicates/backward/stale/future diagnostics without letting
    them satisfy that quota. Any guard/copy/write/clock error terminates attempt.
    """
    def __init__(self, output, *, expected_boot, expected_fault_sha256,
                 setup_bytes, expected_setup_sha256, expected_code_sha256,
                 samples=3, parent=PARENT, runtime_reader=observe_runtime,
                 clock=time.monotonic_ns, source_clock=time.time_ns):
        if type(samples) is not int or not 1 <= samples <= 3:
            raise ValueError('Samples must be 1..3 per stream')
        self.path, parent = _private_directory(output, parent)
        self.expected_boot, self.expected_fault_sha256 = expected_boot, expected_fault_sha256
        self.runtime_reader, self.clock, self.source_clock = runtime_reader, clock, source_clock
        self.start_ns = self.last_ns = clock()
        self.initial = runtime_reader()
        initial_checked = clock()
        validate_runtime(self.initial, expected_boot, expected_fault_sha256, initial_checked)
        if type(self.start_ns) is not int or not self.start_ns <= initial_checked <= self.start_ns + MAX_DURATION_NS:
            raise ValueError('Invalid initial monotonic interval')
        self.last_ns = initial_checked
        validate_setup(setup_bytes, expected_setup_sha256)
        self.inventory = source_inventory()
        if digest(json_bytes(self.inventory)) != sha(expected_code_sha256):
            raise ValueError('Source inventory digest mismatch')
        self.samples, self.records = samples, []
        self.counts = {'depth': 0, 'scan': 0}
        self.seen = {'depth': 0, 'scan': 0}
        self.previous = {'depth': None, 'scan': None}
        self.fd, self.error, self.sealed, self.commit_uncertain = None, None, False, False
        pfd = os.open(str(parent), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            before = os.fstat(pfd)
            if (before.st_uid != os.getuid() or before.st_mode & 0o022 or
                    (before.st_dev, before.st_ino) != (parent.stat().st_dev, parent.stat().st_ino)):
                raise ValueError('Archive parent changed')
            os.mkdir(self.path.name, 0o700, dir_fd=pfd)
            self.fd = _open_dir(self.path.name, dir_fd=pfd)
            info, current = os.fstat(self.fd), os.stat(self.path.name, dir_fd=pfd, follow_symlinks=False)
            self.directory_identity = (info.st_dev, info.st_ino)
            if self.directory_identity != (current.st_dev, current.st_ino):
                raise ValueError('Archive directory replaced during creation')
            self.attempt = dict(schema=SCHEMA, evidence_kind='diagnostic_offline_bytes',
                expected_boot=expected_boot, expected_fault_sha256=expected_fault_sha256,
                setup_sha256=expected_setup_sha256, source_inventory=self.inventory,
                source_inventory_sha256=expected_code_sha256, requested_per_kind=samples,
                max_receipts_per_kind=MAX_RECORDS_PER_KIND, started_monotonic_ns=self.start_ns,
                initial_runtime=self.initial, initial_checked_monotonic_ns=initial_checked,
                authority=dict(AUTHORITY),
                source_identity='unverified_ROS_topic',
                header_time='driver_header_clock_not_verified_hardware_exposure',
                receipt_time='local_monotonic_callback_receipt',
                pairing='separate_streams_no_synchronization_claim',
                transport_context=strict_json(json_bytes(TRANSPORT)),
                header_age_assumption='numeric_header_vs_ROS_node_clock_only_not_verified_common_clock_or_freshness',
                observer_sequence='callback_order_not_hardware_acquisition_sequence')
            self.attempt_bytes = json_bytes(self.attempt)
            _write_at(self.fd, 'setup.json', setup_bytes)
            _write_at(self.fd, 'attempt.json', self.attempt_bytes)
            os.fsync(self.fd)
        except Exception:
            self.close()
            raise
        finally:
            os.close(pfd)

    @property
    def completed(self):
        return self.error is None and all(n == self.samples for n in self.counts.values())

    def _guard(self):
        current = os.lstat(self.path)
        if (not stat.S_ISDIR(current.st_mode) or
                (current.st_dev, current.st_ino) != self.directory_identity):
            raise ValueError('Archive directory location changed')
        now = self.clock()
        if (type(now) is not int or now < self.last_ns or
                not 0 <= now - self.start_ns <= MAX_DURATION_NS):
            raise ValueError('Monotonic rollback or attempt deadline')
        self.last_ns = now
        runtime = self.runtime_reader()
        now = self.clock()
        if (type(now) is not int or now < self.last_ns or
                not 0 <= now - self.start_ns <= MAX_DURATION_NS):
            raise ValueError('Monotonic rollback or attempt deadline')
        self.last_ns = now
        identity = validate_runtime(runtime, self.expected_boot, self.expected_fault_sha256, now)
        if identity != {k: v for k, v in self.initial.items() if k != 'sampled_at_monotonic'}:
            raise ValueError('Runtime identity changed')
        return now, runtime

    def abort(self, reason):
        self.error = type(reason).__name__ if isinstance(reason, Exception) else 'AttemptAborted'
        if self.fd is not None:
            try:
                _write_at(self.fd, 'failure.json', json_bytes(dict(
                    schema=SCHEMA, completed=False, reason=self.error,
                    retained_records=len(self.records), complete_receipt_issued=False,
                    commit_state=('unaccepted_after_receiver_cleanup_failure' if self.sealed else
                                  'uncertain_io_commit' if self.commit_uncertain else 'partial_uncommitted'),
                    manifest_may_exist_after_io_failure=bool(self.commit_uncertain or self.sealed),
                    authority=dict(AUTHORITY))))
                os.fsync(self.fd)
            except OSError:
                pass

    def receive(self, kind, message):
        if self.error or self.sealed or self.fd is None:
            raise ValueError('Attempt is terminal or closed')
        try:
            if kind not in self.counts:
                raise ValueError('Unknown stream')
            if self.counts[kind] == self.samples:
                return False
            if self.seen[kind] >= MAX_RECORDS_PER_KIND:
                raise ValueError('Per-stream receipt limit exhausted')
            receipt, pre = self._guard()
            payload, metadata = (encode_depth if kind == 'depth' else encode_scan)(
                message, receipt_monotonic_ns=receipt, source_clock_ns=self.source_clock())
            decode_record(kind, payload, metadata)
            copy_checked, post_copy = self._guard()
            stamp = metadata['stamp']['sec'] * 10**9 + metadata['stamp']['nanosec']
            header_relation = relation(stamp, self.previous[kind])
            eligible = (header_relation in ('first_observed_header', 'increasing_observed_header')
                        and 0 <= metadata['source_clock_ns'] - stamp <= 500_000_000)
            index = len(self.records) + 1
            filename = '%02d-%s.bin' % (index, kind)
            _write_at(self.fd, filename, payload)
            write_checked, post_write = self._guard()
            self.records.append(dict(filename=filename, kind=kind, observer_sequence=index,
                topic=TRANSPORT['topics'][kind],
                stream_sequence=self.seen[kind] + 1, metadata=metadata,
                header_relation=header_relation, diagnostic_quota_eligible=eligible,
                guard_times_ns=[receipt, copy_checked, write_checked],
                runtime_pre=pre, runtime_post_copy=post_copy, runtime_post_write=post_write))
            self.seen[kind] += 1
            # High-water header prevents A,B,A,B replay from counting B twice.
            self.previous[kind] = stamp if self.previous[kind] is None else max(stamp, self.previous[kind])
            self.counts[kind] += int(eligible)
            return True
        except Exception as error:
            self.abort(error)
            raise

    def seal(self):
        if self.sealed or self.fd is None:
            raise ValueError('Already terminal or closed archive')
        try:
            if not self.completed:
                raise ValueError('Incomplete archive')
            now, final = self._guard()
            if source_inventory() != self.inventory:
                raise ValueError('Source changed during archive')
            if (_read_at(self.fd, 'attempt.json', MAX_MANIFEST) != self.attempt_bytes or
                    json_bytes(self.attempt) != self.attempt_bytes):
                raise ValueError('Attempt context changed during capture')
            validate_setup(_read_at(self.fd, 'setup.json', 4096), self.attempt['setup_sha256'])
            members = {'setup.json', 'attempt.json'} | {r['filename'] for r in self.records}
            if set(os.listdir(self.fd)) != members:
                raise ValueError('Unexpected pre-commit archive members')
            for record in self.records:
                decode_record(record['kind'], _read_at(self.fd, record['filename'], MAX_PAYLOAD),
                              record['metadata'])
            now, final = self._guard()
            result = dict(schema=SCHEMA, completed=True, attempt=self.attempt,
                attempt_sha256=digest(_read_at(self.fd, 'attempt.json', MAX_MANIFEST)),
                records=self.records, header_plausibility_receipts=self.counts,
                elapsed_monotonic_ns=now - self.start_ns, final_runtime=final,
                authority=dict(AUTHORITY), current_live_evidence=False,
                application_publishers_created=0, device_opened=False, serial_opened=False,
                head_commands_sent=0, wheel_commands_sent=0)
            raw = json_bytes(result)
            if len(raw) > MAX_MANIFEST:
                raise ValueError('Manifest bound')
            os.fsync(self.fd)
            self.commit_uncertain = True
            _write_at(self.fd, 'manifest.json', raw)
            os.fsync(self.fd)
            self._guard()  # Changes during metadata write/flush invalidate commit.
            self.sealed = True
            self.commit_uncertain = False
            return dict(manifest_sha256=digest(raw), records=len(self.records),
                        completed=True, current_live_evidence=False, authority=dict(AUTHORITY))
        except Exception as error:
            self.abort(error)
            raise

    def close(self):
        if getattr(self, 'fd', None) is not None:
            os.close(self.fd)
            self.fd = None


def verify_archive(directory, expected_manifest_sha256, *, require_same_code=False):
    """Strict read-only verification. Returned observations stay historical."""
    path = Path(directory)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError('Archive path is not canonical')
    path, parent = _private_directory(path, path.parent)
    pfd = os.open(str(parent), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        pinfo, pcurrent = os.fstat(pfd), parent.stat()
        if ((pinfo.st_dev, pinfo.st_ino) != (pcurrent.st_dev, pcurrent.st_ino) or
                pinfo.st_uid != os.getuid() or pinfo.st_mode & 0o022):
            raise ValueError('Verification parent changed')
        fd = _open_dir(path.name, dir_fd=pfd)
    finally:
        os.close(pfd)
    try:
        raw = _read_at(fd, 'manifest.json', MAX_MANIFEST)
        if digest(raw) != sha(expected_manifest_sha256):
            raise ValueError('Manifest digest mismatch')
        manifest = strict_json(raw)
        if type(manifest) is not dict or set(manifest) != MANIFEST_KEYS:
            raise ValueError('Manifest schema/unknown fields')
        authority(manifest['authority'])
        if (manifest['schema'] != SCHEMA or manifest['completed'] is not True or
                manifest['current_live_evidence'] is not False):
            raise ValueError('Invalid completed diagnostic manifest')
        for key in ('device_opened', 'serial_opened'):
            if manifest[key] is not False:
                raise ValueError('Forbidden device/serial authority')
        for key in ('application_publishers_created', 'head_commands_sent', 'wheel_commands_sent'):
            if type(manifest[key]) is not int or manifest[key] != 0:
                raise ValueError('Forbidden publisher/actuator action')
        attempt_raw = _read_at(fd, 'attempt.json', MAX_MANIFEST)
        attempt = strict_json(attempt_raw)
        attempt_keys = {'schema', 'evidence_kind', 'expected_boot', 'expected_fault_sha256',
            'setup_sha256', 'source_inventory', 'source_inventory_sha256', 'requested_per_kind',
            'max_receipts_per_kind', 'started_monotonic_ns', 'initial_runtime',
            'initial_checked_monotonic_ns', 'authority', 'source_identity', 'header_time',
            'receipt_time', 'pairing', 'observer_sequence', 'transport_context', 'header_age_assumption'}
        constants = dict(schema=SCHEMA, evidence_kind='diagnostic_offline_bytes',
            source_identity='unverified_ROS_topic',
            header_time='driver_header_clock_not_verified_hardware_exposure',
            receipt_time='local_monotonic_callback_receipt',
            pairing='separate_streams_no_synchronization_claim',
            header_age_assumption='numeric_header_vs_ROS_node_clock_only_not_verified_common_clock_or_freshness',
            observer_sequence='callback_order_not_hardware_acquisition_sequence')
        if (type(attempt) is not dict or set(attempt) != attempt_keys or
                any(attempt[k] != v for k, v in constants.items()) or
                json_bytes(attempt['transport_context']) != json_bytes(TRANSPORT) or
                type(attempt['max_receipts_per_kind']) is not int or
                attempt['max_receipts_per_kind'] != MAX_RECORDS_PER_KIND):
            raise ValueError('Invalid attempt semantics')
        if digest(attempt_raw) != manifest['attempt_sha256'] or attempt != manifest['attempt']:
            raise ValueError('Attempt context mismatch')
        authority(attempt['authority'])
        validate_setup(_read_at(fd, 'setup.json', 4096), attempt['setup_sha256'])
        inventory = attempt['source_inventory']
        if type(inventory) is not dict or set(inventory) != set(SOURCES):
            raise ValueError('Invalid capture source inventory')
        for value in inventory.values():
            sha(value)
        if attempt['source_inventory_sha256'] != digest(json_bytes(inventory)):
            raise ValueError('Capture source inventory digest differs')
        current_inventory = source_inventory()
        same_code = current_inventory == inventory
        if require_same_code and not same_code:
            raise ValueError('Exact software reproduction requires original pinned bundle')
        samples = attempt['requested_per_kind']
        if type(samples) is not int or not 1 <= samples <= 3:
            raise ValueError('Bad requested quota')
        start = attempt['started_monotonic_ns']
        elapsed = manifest['elapsed_monotonic_ns']
        if type(start) is not int or type(elapsed) is not int or not 0 <= elapsed <= MAX_DURATION_NS:
            raise ValueError('Invalid archive duration')
        expected_boot, fault = attempt['expected_boot'], attempt['expected_fault_sha256']
        initial_checked = attempt['initial_checked_monotonic_ns']
        if type(initial_checked) is not int or not start <= initial_checked <= start + elapsed:
            raise ValueError('Invalid initial runtime interval')
        initial_id = validate_runtime(attempt['initial_runtime'], expected_boot, fault, initial_checked)
        validate_runtime(manifest['final_runtime'], expected_boot, fault, start + elapsed)
        records = manifest['records']
        if type(records) is not list or not 2 <= len(records) <= 2 * MAX_RECORDS_PER_KIND:
            raise ValueError('Record count bound')
        files = {'setup.json', 'attempt.json', 'manifest.json'}
        counts, seen, previous = {'depth': 0, 'scan': 0}, {'depth': 0, 'scan': 0}, {'depth': None, 'scan': None}
        reports, last_receipt = [], initial_checked
        counts_saved = manifest['header_plausibility_receipts']
        if (type(counts_saved) is not dict or set(counts_saved) != {'depth', 'scan'} or
                any(type(v) is not int for v in counts_saved.values())):
            raise ValueError('Invalid quota field types')
        for index, record in enumerate(records, 1):
            if type(record) is not dict or set(record) != RECORD_KEYS:
                raise ValueError('Invalid record schema/unknown fields')
            kind = record['kind']
            if kind not in counts:
                raise ValueError('Unexpected stream')
            if record['topic'] != TRANSPORT['topics'][kind]:
                raise ValueError('Unexpected topic for stream')
            name = '%02d-%s.bin' % (index, kind)
            if (record['filename'] != name or type(record['observer_sequence']) is not int or
                    record['observer_sequence'] != index):
                raise ValueError('Record name/order mismatch')
            seen[kind] += 1
            if (type(record['stream_sequence']) is not int or record['stream_sequence'] != seen[kind]
                    or seen[kind] > MAX_RECORDS_PER_KIND or counts[kind] >= samples):
                raise ValueError('Stream count/order mismatch')
            metadata = record['metadata']
            report = decode_record(kind, _read_at(fd, name, MAX_PAYLOAD), metadata)
            receipt = metadata['receipt_monotonic_ns']
            if not last_receipt <= receipt <= start + elapsed:
                raise ValueError('Receipt order/range mismatch')
            guard_times = record['guard_times_ns']
            if (type(guard_times) is not list or len(guard_times) != 3 or
                    any(type(n) is not int for n in guard_times) or
                    guard_times[0] != receipt or
                    not receipt <= guard_times[1] <= guard_times[2] <= start + elapsed):
                raise ValueError('Invalid guard intervals')
            last_receipt = guard_times[-1]
            stamp = metadata['stamp']['sec'] * 10**9 + metadata['stamp']['nanosec']
            expected_relation = relation(stamp, previous[kind])
            eligible = (expected_relation in ('first_observed_header', 'increasing_observed_header')
                        and 0 <= metadata['source_clock_ns'] - stamp <= 500_000_000)
            if (record['header_relation'] != expected_relation or
                    record['diagnostic_quota_eligible'] is not eligible):
                raise ValueError('Header/quota classification mismatch')
            previous[kind] = stamp if previous[kind] is None else max(stamp, previous[kind])
            counts[kind] += int(eligible)
            for label, checked in zip(('runtime_pre', 'runtime_post_copy', 'runtime_post_write'), guard_times):
                observed = record[label]
                # Historical observed sample is checked against saved actual
                # integer guard time, never reconstructed by truncating floats.
                if validate_runtime(observed, expected_boot, fault, checked) != initial_id:
                    raise ValueError('Historical runtime identity changed')
            files.add(name)
            reports.append(dict(observer_sequence=index, stream=kind,
                                header_relation=expected_relation, diagnostic=report))
        if counts != {'depth': samples, 'scan': samples} or manifest['header_plausibility_receipts'] != counts:
            raise ValueError('Incomplete diagnostic stream quotas')
        if set(os.listdir(fd)) != files:
            raise ValueError('Unexpected or partial archive members')
        if digest(_read_at(fd, 'manifest.json', MAX_MANIFEST)) != expected_manifest_sha256:
            raise ValueError('Manifest changed during verification')
        if source_inventory() != current_inventory:
            raise ValueError('Source changed during verification')
        return dict(schema=SCHEMA, verified_offline_integrity=True, current_live_evidence=False,
                    source_identity='unverified_ROS_topic', synchronization_verified=False,
                    capture_source_inventory=inventory, decoder_source_inventory=current_inventory,
                    exact_software_bundle_matches=same_code,
                    authority=dict(AUTHORITY), records=reports)
    finally:
        os.close(fd)
