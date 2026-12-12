"""Private, short-lived evidence that the native navigator observed a stop.

This is deliberately only a receipt format.  It neither requests a stop nor
turns a child-process exit into a physical-stop assertion.
"""
from __future__ import annotations

import json
import math
import os
import stat
import tempfile
import time
from pathlib import Path


_SCHEMA = "toto-social-stop-receipt-v1"
_MAX_BYTES = 4096


def _valid_track(track_id: object) -> bool:
    return isinstance(track_id, str) and 1 <= len(track_id) <= 128 and "\x00" not in track_id


def _finite_time(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _private_dir(path: Path) -> None:
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise ValueError("cancel directory unavailable") from exc
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or
            stat.S_IMODE(info.st_mode) & 0o077):
        raise ValueError("cancel directory must be owner-private")


def _private_regular_if_present(path: Path) -> None:
    """Accept the initially absent cancel request, but never follow a link."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ValueError("cancel file unavailable") from exc
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
            stat.S_IMODE(info.st_mode) & 0o077):
        raise ValueError("cancel file must be owner-private regular file")


def _receipt_path(cancel_file: str | os.PathLike[str]) -> tuple[Path, Path]:
    cancel = Path(cancel_file)
    if not cancel.is_absolute() or not cancel.name or cancel.name in (".", ".."):
        raise ValueError("cancel file must be an absolute file path")
    parent = cancel.parent
    _private_dir(parent)
    _private_regular_if_present(cancel)
    return cancel, Path(str(cancel) + ".stop.json")


def write_stop_receipt(cancel_file: str | os.PathLike[str], *, track_id: str,
                       motion_stopped: bool, now=time.monotonic) -> Path:
    """Atomically write a 0600 native stop observation next to ``cancel_file``.

    ``motion_stopped=False`` is recorded as negative evidence; readers will
    never treat it as confirmation.  ``now`` may be a monotonic numeric value
    or a zero-argument clock, making native capture timing explicit in tests.
    """
    if not _valid_track(track_id) or type(motion_stopped) is not bool:
        raise ValueError("invalid stop receipt fields")
    stamp = now() if callable(now) else now
    if not _finite_time(stamp):
        raise ValueError("invalid stop receipt timestamp")
    _, receipt = _receipt_path(cancel_file)
    payload = {
        "schema": _SCHEMA,
        "track_id": track_id,
        "motion_stopped": motion_stopped,
        "observed_at": float(stamp),
    }
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=receipt.parent,
            prefix="." + receipt.name + ".", suffix=".tmp", delete=False,
        ) as stream:
            temp_name = stream.name
            os.chmod(temp_name, 0o600)
            json.dump(payload, stream, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, receipt)
        temp_name = None
        # Persist the directory entry where supported; receipt validity does not
        # rely on this succeeding on filesystems that reject directory fsync.
        try:
            fd = os.open(receipt.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass
        return receipt
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def read_stop_receipt(cancel_file: str | os.PathLike[str], *, track_id: str,
                      now, max_age: float = 5.0) -> bool:
    """Return true only for fresh, exact-track, native positive evidence."""
    if not _valid_track(track_id) or not _finite_time(now):
        return False
    if type(max_age) not in (int, float) or not math.isfinite(max_age) or max_age <= 0:
        return False
    try:
        _, receipt = _receipt_path(cancel_file)
        info = os.lstat(receipt)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > _MAX_BYTES):
            return False
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(receipt, flags)
        try:
            opened = os.fstat(fd)
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                return False
            raw = os.read(fd, _MAX_BYTES + 1)
        finally:
            os.close(fd)
        if len(raw) > _MAX_BYTES:
            return False
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or set(data) != {
            "schema", "track_id", "motion_stopped", "observed_at"
        }:
            return False
        stamp = data["observed_at"]
        return bool(
            data["schema"] == _SCHEMA and
            data["track_id"] == track_id and
            data["motion_stopped"] is True and
            _finite_time(stamp) and 0 <= float(now) - float(stamp) <= float(max_age)
        )
    except (OSError, ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
        return False
