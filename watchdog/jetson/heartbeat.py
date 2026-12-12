#!/usr/bin/env python3
"""Fail-closed host heartbeat client for the Toto ESP32-S3 watchdog.

Without a health file this proves process liveness only, not robot-control health.
It has no arm command and only writes a reply to a valid fresh challenge.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import signal
import stat
import sys
import threading
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

MAX_LINE = 128  # bytes before LF, including CRC and separator
READ_CHUNK = 256
MAX_DRAIN = 4096
APPROVED_USB_VIDS = frozenset((0x303A,))  # Espressif native USB CDC
HEX16 = re.compile(r"^[0-9A-F]{16}$")
HEX8 = re.compile(r"^[0-9A-F]{8}$")
PTY_PATH = re.compile(r"^/dev/(?:pts/[0-9]+|ttys[0-9]+)$")
LOG = logging.getLogger("toto_watchdog")


def frame(payload: str) -> bytes:
    """Build a bounded ASCII frame; never emit an ambiguous line."""
    try:
        raw = payload.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("protocol payload must be ASCII") from exc
    if b"\r" in raw or b"\n" in raw or len(raw) + 9 > MAX_LINE:
        raise ValueError("protocol payload is not a bounded single line")
    return raw + (" %08X\n" % (zlib.crc32(raw) & 0xFFFFFFFF)).encode("ascii")


def parse_frame(line: bytes) -> Optional[str]:
    """Return payload for a valid complete frame, otherwise None."""
    if not line.endswith(b"\n"):
        return None
    body = line[:-1]
    if len(body) > MAX_LINE:
        return None
    if body.endswith(b"\r"):
        body = body[:-1]
    if b"\r" in body or len(body) < 10 or body[-9:-8] != b" ":
        return None
    payload, supplied = body[:-9], body[-8:]
    if any(byte not in b"0123456789ABCDEF" for byte in supplied):
        return None
    if zlib.crc32(payload) & 0xFFFFFFFF != int(supplied, 16):
        return None
    try:
        return payload.decode("ascii")
    except UnicodeDecodeError:
        return None


class LineParser:
    """Incremental bounded parser that discards an overlong line through LF."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._discarding = False

    def feed(self, data: bytes) -> list[str]:
        parsed: list[str] = []
        for byte in data:
            if byte == ord("\n"):
                if not self._discarding:
                    payload = parse_frame(bytes(self._buffer) + b"\n")
                    if payload is not None:
                        parsed.append(payload)
                self._buffer.clear()
                self._discarding = False
            elif not self._discarding:
                self._buffer.append(byte)
                if len(self._buffer) > MAX_LINE:
                    self._buffer.clear()
                    self._discarding = True
        return parsed

    def reset(self) -> None:
        """Discard a partial frame after a bounded-read overflow."""
        self._buffer.clear()
        self._discarding = False


def _newer(sequence: int, previous: int) -> bool:
    return sequence != previous and ((sequence - previous) & 0xFFFFFFFF) < 0x80000000


@dataclass(frozen=True)
class Challenge:
    session: str
    sequence: int
    nonce: str


@dataclass(frozen=True)
class WatchdogStatus:
    session: str
    mode: str
    reason: str
    can_arm: bool


def _tokens(payload: str, expected: int, kind: str) -> Optional[list[str]]:
    fields = payload.split(" ")  # reject repeated / leading / trailing whitespace
    if len(fields) != expected or any(not field for field in fields) or fields[0] != kind:
        return None
    return fields


def parse_challenge(payload: str) -> Optional[Challenge]:
    fields = _tokens(payload, 4, "TWQ1")
    if fields is None or not HEX16.fullmatch(fields[1]) or not HEX8.fullmatch(fields[2]) or not HEX16.fullmatch(fields[3]):
        return None
    return Challenge(fields[1], int(fields[2], 16), fields[3])


def parse_status(payload: str) -> Optional[WatchdogStatus]:
    fields = _tokens(payload, 5, "TWS1")
    if fields is None or not HEX16.fullmatch(fields[1]):
        return None
    if fields[2] not in ("OFF", "ARMED") or fields[3] not in ("BOOT", "NONE", "USB_LOST", "TIMEOUT", "OVERFLOW", "WDT_ERROR"):
        return None
    if fields[4] not in ("0", "1"):
        return None
    return WatchdogStatus(fields[1], fields[2], fields[3], fields[4] == "1")


class Health:
    """Optional strict JSON health evidence. Any ambiguity is unhealthy."""

    def __init__(self, path: Optional[str], max_age: float = 1.0) -> None:
        self.path = Path(path) if path else None
        self.max_age = max_age

    def ok(self) -> bool:
        if self.path is None:
            return True
        if not math.isfinite(self.max_age) or self.max_age <= 0:
            return False
        fd: Optional[int] = None
        try:
            flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
            fd = os.open(os.fspath(self.path), flags)
            metadata = os.fstat(fd)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 4096:
                return False
            raw = os.read(fd, 4097)
            if len(raw) > 4096:
                return False
            document = json.loads(raw.decode("utf-8"))
            if not isinstance(document, dict) or document.get("healthy") is not True:
                return False
            timestamp = document.get("timestamp")
            if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
                return False
            timestamp = float(timestamp)
            now = time.time()
            return math.isfinite(timestamp) and timestamp <= now and now - timestamp <= self.max_age
        except (OSError, ValueError, TypeError, OverflowError, UnicodeDecodeError, json.JSONDecodeError):
            return False
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def _strict_pty_path(port: str) -> bool:
    real_port = os.path.realpath(port)
    if os.path.abspath(port) != real_port or not PTY_PATH.fullmatch(real_port):
        return False
    try:
        return stat.S_ISCHR(os.stat(real_port).st_mode)
    except OSError:
        return False


def _approved_native_usb_port(port: str, ports: Iterable[object]) -> bool:
    """Metadata is used only to approve this caller-selected path, never scan."""
    requested = os.path.realpath(port)
    for item in ports:
        device = getattr(item, "device", None)
        if isinstance(device, str) and os.path.realpath(device) == requested:
            return getattr(item, "vid", None) in APPROVED_USB_VIDS
    return False


def open_serial(port: str, bench_pty: bool = False, *, serial_module=None, ports: Iterable[object] | None = None):
    """Open only an approved selected port; safe DTR/RTS values precede open."""
    if bench_pty:
        if not _strict_pty_path(port):
            raise ValueError("--bench-pty requires a canonical real PTY path")
    else:
        if ports is None:
            from serial.tools import list_ports
            ports = list_ports.comports()
        if not _approved_native_usb_port(port, ports):
            raise OSError("selected port is not an approved Espressif native USB device")
    if serial_module is None:
        import serial as serial_module
    connection = serial_module.Serial(port=None, baudrate=115200, timeout=0.1, write_timeout=0.1,
                                      dsrdtr=False, rtscts=False, xonxoff=False, exclusive=True)
    try:
        connection.dtr = True
        connection.rts = False
        connection.port = port
        connection.open()
    except Exception:
        try:
            connection.close()
        except Exception:
            pass
        raise
    return connection


class Client:
    """Session-aware bounded serial heartbeat client."""

    def __init__(self, ser, health: Health, logger: logging.Logger | None = None) -> None:
        self.ser = ser
        self.health = health
        self.parser = LineParser()
        self.logger = logger or LOG
        self.session: Optional[str] = None
        self.last_sequence: Optional[int] = None
        self.retired_sessions: list[str] = []
        self.replied: list[tuple[str, int, str]] = []
        self.last_status: Optional[WatchdogStatus] = None
        self.stop = False

    def _retire(self, session: Optional[str]) -> None:
        if session is not None and session not in self.retired_sessions:
            self.retired_sessions = (self.retired_sessions + [session])[-8:]

    def _select_session(self, session: str) -> bool:
        if session == self.session:
            return True
        if session in self.retired_sessions:
            return False
        self._retire(self.session)
        self.session, self.last_sequence = session, None
        return True

    def _log_status(self, status: WatchdogStatus) -> None:
        if status != self.last_status:
            self.logger.info("watchdog status session=%s mode=%s reason=%s can_arm=%d",
                             status.session, status.mode, status.reason, status.can_arm)
            self.last_status = status

    def handle(self, data: bytes) -> None:
        """Process a batch and reply once, only to its newest acceptable challenge."""
        latest: Optional[Challenge] = None
        for payload in self.parser.feed(data):
            reported = parse_status(payload)
            if reported is not None:
                self._log_status(reported)
                previous_session = self.session
                if self._select_session(reported.session) and self.session != previous_session:
                    # A later firmware status establishes a new epoch.  Never
                    # answer an earlier challenge from the same serial batch.
                    latest = None
                continue  # Status telemetry can never cause a write.
            item = parse_challenge(payload)
            if item is None or not self._select_session(item.session):
                continue
            if self.last_sequence is not None and not _newer(item.sequence, self.last_sequence):
                continue
            self.last_sequence = item.sequence
            latest = item
        if latest is None or not self.health.ok():
            return
        reply_id = (latest.session, latest.sequence, latest.nonce)
        if reply_id in self.replied:
            return
        response = frame(f"TWA1 {latest.session} {latest.sequence:08X} {latest.nonce}")
        if self.ser.write(response) != len(response):
            raise OSError("short serial write")
        self.replied = (self.replied + [reply_id])[-64:]

    def read_batch(self) -> Optional[bytes]:
        """One blocking 256-byte read then bounded nonblocking backlog drain."""
        chunks = [self.ser.read(READ_CHUNK)]
        size = len(chunks[0])
        while size < MAX_DRAIN:
            waiting = getattr(self.ser, "in_waiting", 0)
            if not isinstance(waiting, int) or waiting <= 0:
                break
            chunk = self.ser.read(min(READ_CHUNK, waiting, MAX_DRAIN - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size == MAX_DRAIN and getattr(self.ser, "in_waiting", 0) > 0:
            # The bounded sample is stale by definition.  Do not reply to it;
            # discard it and require a fully observed subsequent batch.
            self.parser.reset()
            return None
        return b"".join(chunks)

    def run(self) -> None:
        while not self.stop:
            data = self.read_batch()
            if data:
                self.handle(data)

    def close(self) -> None:
        self.stop = True
        try:
            self.ser.close()
        except Exception:
            pass


def _parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="explicit approved native USB path")
    parser.add_argument("--health-file", "--health-json", dest="health_file", help="optional strict JSON health evidence")
    parser.add_argument("--health-max-age", type=float, default=1.0, help="maximum health evidence age in seconds")
    parser.add_argument("--bench-pty", action="store_true", help="permit only a canonical real PTY for local tests")
    args = parser.parse_args(argv)
    if not math.isfinite(args.health_max_age) or args.health_max_age <= 0:
        parser.error("--health-max-age must be finite and > 0")
    return args


def main(argv: Optional[list[str]] = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stopped = threading.Event()
    current: Optional[Client] = None

    def halt(*_ignored: object) -> None:
        stopped.set()
        if current is not None:
            current.close()  # closes serial and wakes a pending read

    signal.signal(signal.SIGTERM, halt)
    signal.signal(signal.SIGINT, halt)
    delay = 1.0
    while not stopped.is_set():
        client: Optional[Client] = None
        try:
            client = Client(open_serial(args.port, args.bench_pty), Health(args.health_file, args.health_max_age))
            current = client
            if not stopped.is_set():
                delay = 1.0
                client.run()
        except ImportError as exc:
            LOG.error("watchdog dependency error: %s", exc)
            return 2
        except Exception as exc:
            LOG.warning("watchdog serial failure; retrying in %.0fs: %s", delay, exc)
        finally:
            current = None
            if client is not None:
                client.close()
        if not stopped.is_set():
            stopped.wait(delay)  # interruptible, bounded exponential reconnect backoff
            delay = min(delay * 2.0, 30.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
