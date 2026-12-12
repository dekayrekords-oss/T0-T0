"""Bounded read-only listener metadata; never atomic or device-release proof.

No microphone, lock, service action or process signal is performed here.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
import re
import stat
import subprocess
import time

UNIT = 'toto-listener.service'
CONTROL_GROUP = '/system.slice/' + UNIT
PROPERTIES = ('InvocationID', 'MainPID', 'NRestarts', 'ActiveState', 'ControlGroup')
MAX_GROUPS, MAX_MEMBERS, MAX_FILE, MAX_ENTRIES = 128, 4096, 65536, 256
MAX_DURATION = 8.0
_DEC = re.compile(r'^(0|[1-9][0-9]{0,9})$')
_BOOT = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
_INVOCATION = re.compile(r'^[0-9a-f]{32}$')


@dataclass(frozen=True)
class Member:
    pid: int
    start_ticks: int


@dataclass(frozen=True)
class OwnerState:
    boot_id: str | None
    invocation_id: str | None
    main_pid: int | None
    nrestarts: int | None
    active_state: str | None
    control_group: str | None
    members: tuple[Member, ...]
    populated: bool | None
    cgroup_valid: bool
    uncertain_reason: str | None
    owner_release_proof: bool = False


def _directory(path, parent=None):
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW |
                   os.O_NONBLOCK | getattr(os, 'O_CLOEXEC', 0), dir_fd=parent)


def _root(path):
    """Pin every absolute ancestor, without resolving symlinks."""
    value = os.fspath(path)
    if type(value) is not str or not value.startswith('/') or '..' in value.split('/'):
        raise ValueError('invalid_root')
    fd = _directory('/')
    try:
        for part in value.split('/'):
            if part and part != '.':
                child = _directory(part, fd)
                os.close(fd)
                fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read(root, relative, limit=MAX_FILE):
    parts = relative.split('/')
    if not parts or any(not x or x in ('.', '..') for x in parts):
        raise ValueError('invalid_path')
    directory, fd = os.dup(root), None
    try:
        for part in parts[:-1]:
            child = _directory(part, directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK |
                     getattr(os, 'O_CLOEXEC', 0), dir_fd=directory)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('invalid_file')
        data = bytearray()
        while len(data) <= limit:
            chunk = os.read(fd, min(4096, limit + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > limit:
            raise ValueError('oversize')
        return bytes(data).decode('utf8', errors='strict')
    finally:
        if fd is not None:
            os.close(fd)
        os.close(directory)


def _pid_start(proc, pid):
    value = _read(proc, str(pid) + '/stat', 4096)
    end = value.rfind(')')
    if not value.startswith(str(pid) + ' (') or end < 0:
        raise ValueError('invalid_stat')
    fields = value[end + 1:].split()
    if len(fields) < 20 or re.fullmatch(r'[1-9][0-9]{0,19}', fields[19]) is None:
        raise ValueError('invalid_start_ticks')
    return int(fields[19])


def _unit_show(show):
    if show is None:
        # The ONLY subprocess operation: fixed read-only properties query.
        result = subprocess.run(['systemctl', 'show', UNIT, *(f'-p{x}' for x in PROPERTIES)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
        if len(result.stdout) > 4096:
            raise ValueError('oversize_properties')
        values = {}
        for line in result.stdout.decode('utf8').splitlines():
            key, sep, value = line.partition('=')
            if not sep or key in values or key not in PROPERTIES:
                raise ValueError('invalid_properties')
            values[key] = value
    else:
        values = show(UNIT, PROPERTIES)
    if type(values) is not dict or set(values) != set(PROPERTIES) or any(type(x) is not str for x in values.values()):
        raise ValueError('invalid_properties')
    values = dict(values)
    if (not _INVOCATION.fullmatch(values['InvocationID']) or
            not _DEC.fullmatch(values['MainPID']) or not _DEC.fullmatch(values['NRestarts']) or
            values['ActiveState'] not in ('active', 'inactive', 'failed', 'activating', 'deactivating', 'reloading') or
            values['ControlGroup'] != CONTROL_GROUP):
        raise ValueError('invalid_properties')
    return values


def _boot(proc):
    boot = _read(proc, 'sys/kernel/random/boot_id', 128).strip()
    if _BOOT.fullmatch(boot) is None:
        raise ValueError('invalid_boot')
    lines = _read(proc, '1/cgroup', 4096).splitlines()
    if len(lines) != 1 or re.fullmatch(r'0::/[^\x00-\x1f]*', lines[0]) is None:
        raise ValueError('not_unified_v2')
    return boot, lines[0]


def _members(proc, cg):
    count, all_pids, groups = 0, set(), []
    first = _directory('system.slice', cg)
    try:
        group = _directory(UNIT, first)
    finally:
        os.close(first)

    def walk(fd, relative):
        nonlocal count
        count += 1
        if count > MAX_GROUPS:
            raise ValueError('too_many_groups')
        info, names = os.fstat(fd), []
        with os.scandir(fd) as entries:
            for entry in entries:
                if len(names) >= MAX_ENTRIES:
                    raise ValueError('too_many_entries')
                meta = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(meta.st_mode):
                    raise ValueError('symlink')
                names.append((entry.name, stat.S_ISDIR(meta.st_mode)))
        own = []
        for line in _read(fd, 'cgroup.procs').splitlines():
            if _DEC.fullmatch(line) is None or int(line) == 0 or int(line) in all_pids:
                raise ValueError('invalid_or_duplicate_pid')
            pid = int(line)
            all_pids.add(pid)
            own.append(pid)
            if len(all_pids) > MAX_MEMBERS:
                raise ValueError('too_many_members')
        events = {}
        for line in _read(fd, 'cgroup.events', 4096).splitlines():
            bits = line.split()
            if len(bits) != 2 or bits[0] in events or bits[1] not in ('0', '1'):
                raise ValueError('invalid_events')
            events[bits[0]] = bits[1]
        if 'populated' not in events:
            raise ValueError('missing_populated')
        populated = bool(own)
        for name, is_dir in sorted(names):
            if is_dir:
                child = _directory(name, fd)
                try:
                    populated = walk(child, relative + '/' + name) or populated
                finally:
                    os.close(child)
        if (events['populated'] == '1') != populated:
            raise ValueError('populated_mismatch')
        groups.append((relative, info.st_dev, info.st_ino, tuple(sorted(own)), tuple(sorted(events.items()))))
        return populated

    try:
        populated = walk(group, CONTROL_GROUP)
    finally:
        os.close(group)
    members = tuple(Member(pid, _pid_start(proc, pid)) for pid in sorted(all_pids))
    return members, populated, tuple(sorted(groups))


def observe(*, proc_root='/proc', cgroup_root='/sys/fs/cgroup', show=None, clock=time.monotonic):
    """Compare fresh samples. Equality cannot exclude ABA races or unknown owners."""
    proc = cg = None
    try:
        started = clock()
        if type(started) not in (float, int) or not math.isfinite(started) or started < 0:
            raise ValueError('invalid_clock')
        proc = _root(proc_root)
        cg = _root(cgroup_root)
        before_boot, before = _boot(proc), _unit_show(show)
        first, second = _members(proc, cg), _members(proc, cg)
        after, after_boot = _unit_show(show), _boot(proc)
        finished = clock()
        if (type(finished) not in (float, int) or not math.isfinite(finished) or
                not 0 <= finished - started <= MAX_DURATION):
            raise ValueError('invalid_clock')
        if before_boot != after_boot or before != after or first != second:
            raise ValueError('sample_changed')
        members, populated, _ = second
        main = int(after['MainPID'])
        if main and main not in {member.pid for member in members}:
            raise ValueError('main_pid_missing')
        return OwnerState(after_boot[0], after['InvocationID'], main, int(after['NRestarts']),
            after['ActiveState'], after['ControlGroup'], members, populated, True, None)
    except Exception:
        return OwnerState(None, None, None, None, None, None, (), None, False, 'observation_uncertain')
    finally:
        if proc is not None:
            os.close(proc)
        if cg is not None:
            os.close(cg)


def same_identity(a, b):
    return (type(a) is OwnerState and type(b) is OwnerState and a.cgroup_valid is True and
            b.cgroup_valid is True and a.uncertain_reason is None and b.uncertain_reason is None and a == b)
