"""Bounded, read-only native health probes for HouseholdMonitor."""
import json
import os
import re
import selectors
import signal
import stat
import subprocess
import time
from dataclasses import dataclass
from typing import Optional
from types import MappingProxyType

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
_MAX = 4096
_DEADLINE = 2.0
_DOCKER_CONFIG = '/var/empty/toto-house-health'
_DOCKER_TEMPLATE = '{"status":{{json .State.Status}},"running":{{json .State.Running}},"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}}}'


@dataclass(frozen=True)
class RunnerResult:
    returncode: Optional[int]
    stdout: bytes
    timed_out: bool = False


def _safe_docker_config():
    """Use no user credential store; reject symlink/writable ancestors.

    A missing child below root-owned, non-writable directories is safe: Docker
    treats a missing config.json as empty and does not fall back to ~/.docker.
    Existing config files are refused without opening them. No provisioning.
    """
    for path in ('/', '/var', '/var/empty', _DOCKER_CONFIG):
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('unsafe native configuration location')
    try:
        os.lstat(_DOCKER_CONFIG + '/config.json')
    except FileNotFoundError:
        return
    raise ValueError('native configuration must be empty')


def _run(argv):
    deadline = time.monotonic() + _DEADLINE
    if argv[0] == '/usr/bin/docker':
        _safe_docker_config()
        if time.monotonic() >= deadline:
            return RunnerResult(None, b'', True)
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C"}
    # Establish the deadline before spawning so every child we own is subject
    # to one deadline, including an executable which exits immediately.
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env,
                         start_new_session=True, bufsize=0)
    out = bytearray()
    stdout = p.stdout
    sel = None
    overflow = False
    timed = False
    try:
        sel = selectors.DefaultSelector()
        sel.register(stdout, selectors.EVENT_READ)
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                timed = True
                break
            events = sel.select(left)
            if not events or time.monotonic() >= deadline:
                timed = True
                break
            chunk = os.read(stdout.fileno(), _MAX + 1)
            if chunk:
                if len(out) + len(chunk) > _MAX:
                    overflow = True
                    break
                out.extend(chunk)
                continue

            # An EOF is not process completion: a child can deliberately
            # close stdout and remain alive.  Wait only for the remaining
            # deadline, then kill its whole private process group.
            sel.unregister(stdout)
            stdout.close()
            left = deadline - time.monotonic()
            if left <= 0:
                timed = True
                break
            try:
                p.wait(timeout=left)
            except subprocess.TimeoutExpired:
                timed = True
            break
        if timed or overflow:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            rc = p.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            # A SIGKILL sent to the owned session is normally synchronous;
            # still wait for the direct child so it cannot become a zombie.
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            rc = p.wait()
        return RunnerResult(rc, bytes(out), timed or overflow)
    finally:
        if sel is not None:
            sel.close()
        if not stdout.closed:
            stdout.close()
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()


class NativeHealthCollector:
    def __init__(self, services, containers, *, runner=None, clock=time.monotonic_ns):
        if type(services) is not dict or type(containers) is not dict:
            raise ValueError("invalid target allowlist")
        if not 1 <= len(set(services) | set(containers)) <= 128:
            raise ValueError("invalid target allowlist")
        if set(services) & set(containers):
            raise ValueError("duplicate target")
        for name in set(services) | set(containers):
            if type(name) is not str or _NAME.fullmatch(name) is None:
                raise ValueError("invalid target allowlist")
        for unit in services.values():
            if type(unit) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,119}\.service", unit) is None:
                raise ValueError("invalid service")
        for cid in containers.values():
            if type(cid) is not str or re.fullmatch(r"[0-9a-fA-F]{64}", cid) is None:
                raise ValueError("invalid container id")
        self.services, self.containers = MappingProxyType(dict(services)), MappingProxyType(dict(containers))
        self.runner = _run if runner is None else runner
        self.clock = clock; self._last = None; self._poisoned = False

    def _clock(self):
        if self._poisoned: raise RuntimeError("collector epoch revoked")
        try: now = self.clock()
        except Exception:
            self._poisoned = True; raise RuntimeError("clock failure")
        if type(now) is not int or now < 0 or now >= 2**63 or self._last is not None and now < self._last:
            self._poisoned = True; raise RuntimeError("clock rollback")
        self._last = now
        return now

    def probe(self, name):
        if self._poisoned: raise RuntimeError("collector epoch revoked")
        if type(name) is not str or name not in self.services and name not in self.containers:
            raise ValueError("target not allowlisted")
        if name in self.services:
            argv = ["/usr/bin/systemctl", "--no-ask-password", "--no-pager", "show",
                    "--property=LoadState,ActiveState,SubState", "--", self.services[name]]
            kind = "service"
        else:
            argv = ["/usr/bin/docker", "--config", _DOCKER_CONFIG,
                    "--host", "unix:///var/run/docker.sock", "container", "inspect",
                    "--format", _DOCKER_TEMPLATE, self.containers[name]]
            kind = "container"
        started = self._clock()
        try:
            result = self.runner(argv)
        except Exception:
            result = None
        ended = self._clock()
        valid_result = (type(result) is RunnerResult and
                        (type(result.returncode) is int or result.timed_out and result.returncode is None) and
                        type(result.stdout) is bytes and type(result.timed_out) is bool and
                        ended - started <= 2_000_000_000)
        status, reason = "unknown", "probe_timeout" if valid_result and result.timed_out else "unavailable"
        if valid_result and not result.timed_out and result.returncode == 0 and len(result.stdout) <= _MAX:
            try:
                if kind == "service":
                    lines = result.stdout.decode("ascii").splitlines()
                    pairs = [line.split("=", 1) for line in lines]
                    vals = dict(pairs)
                    if len(lines) == 3 and all(len(p)==2 for p in pairs) and len(vals)==3 and set(vals) == {"LoadState", "ActiveState", "SubState"} and vals["LoadState"] == "loaded":
                        if vals["ActiveState"] == "active" and vals["SubState"] == "running": status, reason = "up", "running_no_healthcheck"
                        elif vals["ActiveState"] == "failed": status, reason = "unhealthy", "service_failed"
                else:
                    obj = json.loads(result.stdout.decode("ascii"), object_pairs_hook=lambda pairs: dict(pairs) if len({k for k, _ in pairs}) == len(pairs) else (_ for _ in ()).throw(ValueError()))
                    if type(obj) is dict and set(obj) == {"status", "running", "health"} and type(obj["status"]) is str and type(obj["running"]) is bool and (obj["health"] is None or type(obj["health"]) is str) and obj["status"] == "running" and obj["running"]:
                        if obj["health"] == "healthy": status, reason = "healthy", "native_healthy"
                        elif obj["health"] == "unhealthy": status, reason = "unhealthy", "native_unhealthy"
                        elif obj["health"] is None: status, reason = "up", "running_no_healthcheck"
            except Exception: pass
        return {"name": name, "status": status, "observed_ns": ended, "reason": reason}
