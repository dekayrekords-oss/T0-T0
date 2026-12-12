"""Small, stop-only Unix-domain channel for the commissioning process.

The server is intended to be polled by the process which owns the drive
serial port.  This module never opens a tty, starts a thread, or actuates
anything; a STOP request only sets an in-memory latch.
"""
from __future__ import annotations

import json
import math
import os
import socket
import stat
import struct
import time
from pathlib import Path

DEFAULT_ENDPOINT = "/home/robot/robot-data/control/commission-stop.sock"
_MAX_CLIENTS_PER_POLL = 4
_MAX_REQUEST = 32
_MAX_REPLY = 256
PHASES = frozenset(('preflight','motion_command_sent','stop_command_sent','stop_readback_verified','cleanup'))


def _safe_parent(path: Path) -> None:
    parent = path.parent
    st = os.lstat(parent)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise RuntimeError("stop channel directory must be a real directory")
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise RuntimeError("stop channel directory must be same-uid and mode 0700")


def _endpoint_identity(path: Path):
    st = os.lstat(path)
    if (not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid() or
            stat.S_IMODE(st.st_mode) != 0o600):
        raise RuntimeError("stop endpoint must be a same-uid mode 0600 socket")
    return st.st_dev, st.st_ino


def _same_user(conn: socket.socket) -> bool:
    """Kernel peer UID only, not cryptographic/serial-owner authentication."""
    try:
        if hasattr(socket, "SO_PEERCRED"):
            raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            _pid, uid, _gid = struct.unpack("3i", raw)
            return uid == os.getuid()
        if hasattr(conn, "getpeereid"):
            return conn.getpeereid()[0] == os.getuid()
    except Exception:
        return False
    return False


class StopServer:
    """Nonblocking singleton stop endpoint; call :meth:`poll` in a safety loop."""

    def __init__(self, endpoint: str = DEFAULT_ENDPOINT):
        self.endpoint = Path(endpoint)
        _safe_parent(self.endpoint)
        try:
            os.lstat(self.endpoint)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(str(self.endpoint))
        if not hasattr(socket, "SOCK_SEQPACKET"):
            raise RuntimeError("SOCK_SEQPACKET is required")
        kind = socket.SOCK_SEQPACKET
        self._sock = socket.socket(socket.AF_UNIX, kind)
        self._sock.setblocking(False)
        self._identity = None
        try:
            self._sock.bind(str(self.endpoint))
            self._identity = os.stat(self.endpoint, follow_symlinks=False)
            os.chmod(self.endpoint, 0o600)
            self._sock.listen(_MAX_CLIENTS_PER_POLL)
        except Exception:
            self._sock.close()
            self._unlink_owned_endpoint()
            raise
        self.stop_requested = False
        self.commanded_phase = 'preflight'
        self._pending = {}

    @property
    def physical_stop_confirmed(self) -> bool:
        return False

    def _same_uid(self, conn: socket.socket) -> bool:
        return _same_user(conn)

    def poll(self) -> bool:
        """Process at most four pending clients without waiting for any peer."""
        now = time.monotonic()
        for _ in range(max(0, _MAX_CLIENTS_PER_POLL - len(self._pending))):
            try:
                conn, _ = self._sock.accept()
            except BlockingIOError:
                break
            conn.setblocking(False)
            self._pending[conn] = now + 0.2
        for conn, deadline in list(self._pending.items()):
            if time.monotonic() > deadline:
                self._pending.pop(conn, None); conn.close(); continue
            try:
                if not self._same_uid(conn): raise OSError("peer uid rejected")
                data = conn.recv(_MAX_REQUEST + 1)
                if data == b"STOP":
                    self.stop_requested = True
                elif data == b"STATUS":
                    pass
                else: raise OSError("malformed request")
                reply = {"active": True, "stop_requested": self.stop_requested,
                         "physical_stop_confirmed": False, "commanded_phase": self.commanded_phase}
                conn.send(json.dumps(reply, separators=(",", ":")).encode())
            except (BlockingIOError, InterruptedError):
                continue
            except (OSError, ValueError):
                self._pending.pop(conn, None); conn.close()
            else:
                self._pending.pop(conn, None); conn.close()
        return self.stop_requested

    def close(self) -> None:
        for conn in self._pending: conn.close()
        self._pending.clear()
        self._sock.close()
        self._unlink_owned_endpoint()

    def _unlink_owned_endpoint(self) -> None:
        if self._identity is None:
            return
        try:
            st = os.stat(self.endpoint, follow_symlinks=False)
            if (st.st_dev, st.st_ino) == (self._identity.st_dev, self._identity.st_ino) and stat.S_ISSOCK(st.st_mode):
                self.endpoint.unlink()
        except FileNotFoundError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def request(action: str, endpoint: str = DEFAULT_ENDPOINT, timeout: float = 0.2) -> dict:
    """Send STOP/STATUS within one total owner-clock exchange budget.

    This bounds normal socket waits and rejects late acknowledgements. It is
    not a hard-real-time scheduler/kernel guarantee or a physical stop. A
    timeout does not establish whether the owner received a STOP request.
    Private endpoint and kernel peer-UID checks reject unrelated users and
    endpoint replacement. Same UID is NOT proof of sole serial ownership; an
    already trusted commissioning launch must establish that binding. This
    acknowledgement must never clear a safety fault or authorize movement.
    """
    if type(action) is not str or action not in ("STOP", "STATUS"):
        raise ValueError("action must be STOP or STATUS")
    try:
        valid_timeout = type(timeout) in (int, float) and math.isfinite(timeout) and 0 < timeout <= 0.2
    except (ValueError, OverflowError):
        valid_timeout = False
    if not valid_timeout:
        raise ValueError("timeout must be > 0 and <= 0.2 seconds")
    if not hasattr(socket, "SOCK_SEQPACKET"):
        raise RuntimeError("SOCK_SEQPACKET is required")
    kind = socket.SOCK_SEQPACKET
    last_clock = None

    def clock():
        nonlocal last_clock
        try:
            now = time.monotonic()
            if (type(now) not in (int, float) or not math.isfinite(now) or now < 0 or
                    math.ulp(float(now)) > .001 or
                    (last_clock is not None and now < last_clock)):
                raise ValueError("invalid or backward clock")
        except Exception as error:
            raise RuntimeError("Invalid or backward STOP exchange clock") from error
        last_clock = now
        return now

    deadline = clock() + timeout
    endpoint = Path(endpoint)
    _safe_parent(endpoint)
    identity = _endpoint_identity(endpoint)

    def remaining():
        budget = deadline - clock()
        if budget <= 0:
            raise TimeoutError("STOP exchange deadline expired; acknowledgement unknown")
        return budget

    with socket.socket(socket.AF_UNIX, kind) as sock:
        sock.settimeout(remaining())
        sock.connect(str(endpoint))
        if not _same_user(sock):
            raise RuntimeError("STOP server peer UID unavailable or mismatched")
        if _endpoint_identity(endpoint) != identity:
            raise RuntimeError("STOP endpoint changed during connection")
        sock.settimeout(remaining())
        sock.sendall(action.encode())
        sock.settimeout(remaining())
        raw = sock.recv(_MAX_REPLY + 1)
        remaining()
    if type(raw) is not bytes or len(raw) > _MAX_REPLY:
        raise ValueError("invalid stop-channel response size")

    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate stop-channel response field")
            result[key] = value
        return result

    result = json.loads(raw, object_pairs_hook=unique_fields)
    expected = {"active", "stop_requested", "physical_stop_confirmed", "commanded_phase"}
    if (not isinstance(result,dict) or set(result) != expected or
        any(type(result[k]) is not bool for k in expected - {'commanded_phase'}) or
        result['active'] is not True or
        (action == 'STOP' and result['stop_requested'] is not True) or
        type(result['commanded_phase']) is not str or result['commanded_phase'] not in PHASES or
        result['physical_stop_confirmed'] is not False):
        raise ValueError("invalid stop-channel response")
    _safe_parent(endpoint)
    if _endpoint_identity(endpoint) != identity:
        raise RuntimeError("STOP endpoint changed during exchange")
    remaining()
    return result
