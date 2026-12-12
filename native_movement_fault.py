"""Read-only, offline-prepared adapter for the native existence-based latch.

Any movement-fault.json is active, irrespective of contents. Absence is ONLY
absence of this one latch: not readiness, authorization, or consumed-request
clearance. This object never clears/writes anything and is not installed.
Trusted private directories and host clocks are required, not authenticated by
these checks. No atomic cross-process safety transaction is claimed.
"""
import hashlib
import os
from pathlib import Path
import stat
import threading
import time
import uuid

from kinect_depth_evidence import finite, MAX_AGE_S
from kinect_receive_adapter import FAULT_SCHEMA


FAULT_NAME = 'movement-fault.json'
MAX_FAULT_BYTES = 16384
ABSENT_FAULT_SHA256 = hashlib.sha256(
    b'toto-native-movement-fault-v1\x00ABSENT\x00').hexdigest()


def _identity(value):
    return (value.st_dev, value.st_ino, value.st_mode, value.st_uid,
            value.st_nlink, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def _absolute(value):
    if type(value) is not str or not value or '\x00' in value:
        raise ValueError('Explicit absolute path required')
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Explicit absolute non-traversing path required')
    return path


class NativeMovementFaultReader:
    """Bounded snapshots of one native latch; faults/errors latch this instance.

    Both the directory and boot path must be trusted host-local paths. Final
    components cannot be symlinks; ancestor ownership/mount authenticity is an
    external deployment prerequisite. Concurrent mutations fail conservatively.
    An observed fault or uncertainty requires a NEW, separately qualified
    lifecycle, not an automatic reset. A fresh instance still cannot establish
    that a previously deleted fault was legitimately cleared.
    """
    def __init__(self, *, directory, expected_boot, monotonic_domain,
                 boot_path='/proc/sys/kernel/random/boot_id', clock=time.monotonic):
        self._directory, self._boot_path = _absolute(directory), _absolute(boot_path)
        try:
            if type(expected_boot) is not str or str(uuid.UUID(expected_boot)) != expected_boot:
                raise ValueError('Canonical boot UUID required')
        except (ValueError, AttributeError) as error:
            raise ValueError('Canonical boot UUID required') from error
        if (not callable(clock) or type(monotonic_domain) is not str or
                not 1 <= len(monotonic_domain) <= 64 or
                any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-'
                    for c in monotonic_domain)):
            raise ValueError('Explicit trusted monotonic clock/domain required')
        self._boot, self._domain, self._clock = expected_boot, monotonic_domain, clock
        self._failed, self._last_clock = False, None
        self._directory_identity = None
        self._lock = threading.RLock()

    def _now(self):
        now = self._clock()
        if (not finite(now) or not 0 <= now <= 1e15 or
                self._last_clock is not None and now < self._last_clock):
            raise ValueError('Invalid or regressing monotonic clock')
        self._last_clock = now
        return now

    def _read_boot(self):
        fd = os.open(self._boot_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError('Boot identity is not a regular file')
            raw = os.read(fd, 65)
            if len(raw) > 64 or raw.decode('ascii').strip() != self._boot:
                raise ValueError('Boot identity unavailable or changed')
            if _identity(before) != _identity(os.fstat(fd)):
                raise ValueError('Boot identity changed during read')
        finally:
            os.close(fd)

    def _snapshot(self):
        started = self._now()
        self._read_boot()
        directory_fd = os.open(self._directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            before = os.fstat(directory_fd)
            identity = (before.st_dev, before.st_ino)
            if (not stat.S_ISDIR(before.st_mode) or before.st_uid != os.geteuid() or
                    before.st_mode & 0o022 or
                    self._directory_identity is not None and identity != self._directory_identity or
                    _identity(before) != _identity(os.lstat(self._directory))):
                raise ValueError('Untrusted or changed fault directory')
            self._directory_identity = identity
            try:
                entry = os.stat(FAULT_NAME, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                entry = None
            digest, active = ABSENT_FAULT_SHA256, False
            if entry is not None:
                if (not stat.S_ISREG(entry.st_mode) or entry.st_uid != os.geteuid() or
                        entry.st_nlink != 1 or entry.st_mode & 0o022 or
                        not 0 <= entry.st_size <= MAX_FAULT_BYTES):
                    raise ValueError('Unsafe or oversized native fault file')
                fd = os.open(FAULT_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory_fd)
                try:
                    if _identity(entry) != _identity(os.fstat(fd)):
                        raise ValueError('Native fault changed before read')
                    parts, remaining = [], MAX_FAULT_BYTES + 1
                    while remaining:
                        chunk = os.read(fd, remaining)
                        if not chunk:
                            break
                        parts.append(chunk)
                        remaining -= len(chunk)
                    raw = b''.join(parts)
                    if len(raw) > MAX_FAULT_BYTES or len(raw) != entry.st_size:
                        raise ValueError('Native fault size changed or exceeded bound')
                    if _identity(entry) != _identity(os.fstat(fd)):
                        raise ValueError('Native fault changed during read')
                    digest, active = hashlib.sha256(raw).hexdigest(), True
                finally:
                    os.close(fd)
            try:
                after_entry = os.stat(FAULT_NAME, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                after_entry = None
            if ((entry is None) != (after_entry is None) or
                    entry is not None and _identity(entry) != _identity(after_entry) or
                    _identity(before) != _identity(os.fstat(directory_fd)) or
                    _identity(before) != _identity(os.lstat(self._directory))):
                raise ValueError('Native fault state changed during snapshot')
        finally:
            os.close(directory_fd)
        self._read_boot()
        finished = self._now()
        if finished - started > MAX_AGE_S:
            raise ValueError('Native fault snapshot expired while reading')
        return dict(schema=FAULT_SCHEMA, boot=self._boot, fault_file_sha256=digest,
                    fault_active=active, sampled_at_monotonic=started,
                    monotonic_domain=self._domain)

    def __call__(self):
        with self._lock:
            if self._failed:
                raise ValueError('Native fault reader latched; no automatic recovery')
            try:
                result = self._snapshot()
            except Exception:
                self._failed = True
                raise
            if result['fault_active']:
                self._failed = True
            return result
