"""Bounded subprocess runner for the opt-in social navigation bridge.

This module deliberately has no serial, ROS, actuator, or stop-channel
implementation.  Its caller supplies the existing shared stop callback.  A
child exit is *not* evidence that the robot has stopped; callers must validate
the native mission result independently.
"""
from __future__ import annotations

import math
import os
import re
import selectors
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import Callable, Mapping, Sequence


_READY_RE = re.compile(
    rb"^READY_FIFO\s+(\S+)\s+.*`READY\s+([0-9a-fA-F]{8,128})`\s*$"
)
_MISSION_PREFIX = b"MISSION_RESULT:"


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root)
        return True
    except (OSError, ValueError):
        return False


def _write_ready(line: bytes, run_root: Path) -> bool:
    """Write a READY reply only to a FIFO physically below this run's root."""
    match = _READY_RE.match(line)
    if not match:
        return False
    try:
        fifo = Path(match.group(1).decode("utf-8", "strict"))
        if not fifo.is_absolute() or not _inside(fifo, run_root):
            return False
        mode = os.lstat(fifo).st_mode
        if not stat.S_ISFIFO(mode):
            return False
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.write(fd, b"READY " + match.group(2) + b"\n")
        finally:
            os.close(fd)
        return True
    except (OSError, UnicodeError):
        return False


def _create_private_cancel_once(path: Path) -> bool:
    """Atomically create the native cancel signal; never replace an existing one."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        return False
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, b"cancel\n")
        os.fsync(fd)
    finally:
        os.close(fd)
    return True


def run_social_process(
    cmd: Sequence[str],
    *,
    env: Mapping[str, str] | None,
    run_root: str | os.PathLike[str],
    cancel_file: str | os.PathLike[str],
    timeout_s: float,
    request_stop: Callable[[], object],
    grace_s: float = 3.0,
    kill_grace_s: float = 1.0,
    tail_lines: int = 24,
    max_line_bytes: int = 2048,
    max_output_bytes: int = 256 * 1024,
    poll_s: float = 0.05,
) -> dict:
    """Run one child under a monotonic deadline without claiming physical stop.

    ``request_stop`` is invoked at most once on cancellation, timeout, or an
    output limit.  The caller owns that callback and should route it to the
    established shared stop mechanism.  This function never sends a drive or
    mode command.
    """
    if (not isinstance(cmd, (list, tuple)) or not cmd or
            not all(isinstance(arg, str) and arg for arg in cmd)):
        raise ValueError("cmd must be a non-empty string sequence")
    if not callable(request_stop):
        raise TypeError("request_stop must be callable")
    if any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in
           (timeout_s, grace_s, kill_grace_s, poll_s)):
        raise ValueError("timeouts must be positive")
    if any(type(value) is not int or value <= 0 for value in
           (tail_lines, max_line_bytes, max_output_bytes)):
        raise ValueError("output bounds must be positive integers")

    root = Path(run_root).resolve()
    cancel = Path(cancel_file).resolve(strict=False)
    if not root.is_dir() or not _inside(cancel, root):
        raise ValueError("cancel file must be below an existing run root")
    try:
        root_info = os.lstat(root)
        parent_info = os.lstat(cancel.parent)
    except OSError as exc:
        raise ValueError("run/cancel directory unavailable") from exc
    if (not stat.S_ISDIR(root_info.st_mode) or not stat.S_ISDIR(parent_info.st_mode) or
            root_info.st_uid != os.geteuid() or parent_info.st_uid != os.geteuid() or
            stat.S_IMODE(root_info.st_mode) & 0o077 or stat.S_IMODE(parent_info.st_mode) & 0o077):
        raise ValueError("run and cancel directories must be owner-private")

    # A caller may have cancelled before scheduling this task.  Do not launch
    # a child merely to terminate it, and do not make an actuator claim.
    if os.path.lexists(cancel):
        return {
            "status": "cancelled_before_spawn_unconfirmed",
            "nav_rc": 4,
            "mission_file": None,
            "nav_tail": [],
            "ready_written": False,
            "stop_trigger": "cancelled_before_spawn",
            "stop_requested": False,
            "stop_callback_error": None,
            "cancel_file_created": False,
            "cancel_file_error": None,
            "physical_stop_confirmed": False,
            "elapsed_s": 0.0,
            "output_bytes": 0,
        }

    child_env = dict(os.environ) if env is None else dict(env)
    started = time.monotonic()
    deadline = started + float(timeout_s)
    proc = subprocess.Popen(
        list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, bufsize=0, env=child_env,
    )
    assert proc.stdout is not None
    # A descendant can retain inherited stdout after this direct child exits.
    # Final draining must never wait on that unrelated process.
    os.set_blocking(proc.stdout.fileno(), False)
    selector = selectors.DefaultSelector()
    selector.register(proc.stdout, selectors.EVENT_READ)
    buffer = b""
    tail: list[str] = []
    output_bytes = 0
    mission_file = None
    ready_written = False
    trigger = None
    stop_requested = False
    stop_error = None
    cancel_created = False
    cancel_error = None
    grace_deadline = None
    terminated = False
    killed = False

    def request_once(reason: str) -> None:
        nonlocal trigger, stop_requested, stop_error, grace_deadline, cancel_created, cancel_error
        if trigger is None:
            trigger = reason
            grace_deadline = time.monotonic() + float(grace_s)
            if reason in ("timed_out", "output_limit"):
                try:
                    cancel_created = _create_private_cancel_once(cancel)
                except OSError as exc:
                    cancel_error = type(exc).__name__
        if not stop_requested:
            stop_requested = True
            try:
                request_stop()
            except Exception as exc:  # Surface callback failure, still reap child.
                stop_error = type(exc).__name__

    def consume_line(raw: bytes) -> None:
        nonlocal mission_file, ready_written
        raw = raw[:max_line_bytes]
        # Never acknowledge READY after cancellation was observed.
        if trigger is None and not cancel.exists() and _write_ready(raw, root):
            ready_written = True
        if raw.startswith(_MISSION_PREFIX):
            candidate = raw[len(_MISSION_PREFIX):].strip()
            if candidate and len(candidate) <= 4096:
                try:
                    mission_file = candidate.decode("utf-8", "strict")
                except UnicodeDecodeError:
                    pass
        text = raw.decode("utf-8", "replace")
        tail.append(text)
        if len(tail) > tail_lines:
            del tail[:-tail_lines]

    try:
        while True:
            now = time.monotonic()
            if trigger is None:
                if cancel.exists():
                    request_once("cancelled")
                elif now >= deadline:
                    request_once("timed_out")
            elif proc.poll() is None and now >= grace_deadline:
                if not terminated:
                    proc.terminate()
                    terminated = True
                    grace_deadline = now + float(kill_grace_s)
                elif not killed:
                    proc.kill()
                    killed = True
                    grace_deadline = now + float(kill_grace_s)

            events = selector.select(timeout=float(poll_s))
            for key, _ in events:
                try:
                    chunk = os.read(key.fileobj.fileno(), min(65536, max_output_bytes + 1))
                except BlockingIOError:
                    continue
                if not chunk:
                    try:
                        selector.unregister(key.fileobj)
                    except Exception:
                        pass
                    continue
                output_bytes += len(chunk)
                if output_bytes > max_output_bytes:
                    request_once("output_limit")
                    # Keep only a bounded prefix of this final chunk.
                    chunk = chunk[:max(0, max_output_bytes - (output_bytes - len(chunk)))]
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    consume_line(line)
                if len(buffer) > max_line_bytes:
                    consume_line(buffer[:max_line_bytes])
                    buffer = b""

            if proc.poll() is not None:
                # Drain immediately available tail bytes before returning.
                while True:
                    try:
                        chunk = os.read(proc.stdout.fileno(), 65536)
                    except BlockingIOError:
                        break
                    if not chunk:
                        break
                    output_bytes += len(chunk)
                    if output_bytes <= max_output_bytes:
                        buffer += chunk
                if buffer:
                    consume_line(buffer)
                break
    finally:
        try:
            selector.close()
        finally:
            if proc.poll() is None:
                # Defensive cleanup only.  The result remains explicitly unconfirmed.
                proc.kill()
                killed = True
            try:
                return_code = proc.wait(timeout=float(kill_grace_s))
            except subprocess.TimeoutExpired:
                return_code = None
            try:
                proc.stdout.close()
            except OSError:
                pass

    elapsed = round(time.monotonic() - started, 3)
    if trigger is None:
        status = "completed" if return_code == 0 else "child_failed"
    elif killed:
        status = "killed_unconfirmed"
    elif terminated:
        status = "terminated_unconfirmed"
    else:
        status = "stopped_unconfirmed"
    return {
        "status": status,
        "nav_rc": return_code,
        "mission_file": mission_file,
        "nav_tail": tail,
        "ready_written": ready_written,
        "stop_trigger": trigger,
        "stop_requested": stop_requested,
        "stop_callback_error": stop_error,
        "cancel_file_created": cancel_created,
        "cancel_file_error": cancel_error,
        "physical_stop_confirmed": False,
        "elapsed_s": elapsed,
        "output_bytes": output_bytes,
    }
