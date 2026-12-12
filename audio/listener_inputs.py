"""Explicit bounded microphone/ASR adapters; no device activity on import.

Energy gating is a conservative signal heuristic, not speech/speaker detection.
No mixer, service, eye, ROS, motor or neck dependencies. Transient PCM/WAV and
transcripts must never be logged by the caller.
"""
from __future__ import annotations

from array import array
import json
import math
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import wave

RATE_HW, RATE_ASR = 48000, 16000
MAX_SECONDS = 3
MAX_PCM = RATE_HW * 2 * MAX_SECONDS
DEVICE = "plughw:CARD=M1A,DEV=0"
MAX_LINE = 16384


class InputError(RuntimeError):
    pass


def strict_json(raw):
    """Reject ambiguous duplicate keys and non-JSON numeric constants."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON field')
            result[key] = value
        return result
    def constant(_):
        raise ValueError('nonfinite JSON constant')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def _samples(pcm):
    if type(pcm) is not bytes or len(pcm) % 2 or not 9600 <= len(pcm) <= MAX_PCM:
        raise ValueError("invalid bounded PCM")
    samples = array('h')
    samples.frombytes(pcm)
    if sys.byteorder != 'little':
        samples.byteswap()
    return samples


def energy_gate(pcm, *, rate=RATE_HW, sample_width=2, channels=1):
    """Require 100 ms consecutive AC energy; rejects silence/DC/single spikes."""
    if (type(rate) is not int or rate != RATE_HW or type(sample_width) is not int or
            sample_width != 2 or type(channels) is not int or channels != 1):
        raise ValueError("expected mono S16_LE at 48000 Hz")
    samples = _samples(pcm)
    consecutive = 0
    frame = RATE_HW // 50
    for at in range(0, len(samples) - frame + 1, frame):
        part = samples[at:at + frame]
        mean = sum(part) / frame
        variance = sum((x - mean) ** 2 for x in part) / frame
        peak = max(abs(x) for x in part)
        consecutive = consecutive + 1 if peak >= 120 and variance >= 35 ** 2 else 0
        if consecutive >= 2:
            return True
    return False


def _terminate(proc):
    """Kill/reap only the child process group created by this adapter."""
    if proc is None:
        return
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, 9)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        raise InputError("owned child did not terminate") from None


def _read_line(proc, timeout):
    deadline = time.monotonic() + timeout
    out = bytearray()
    fd = proc.stdout.fileno()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise InputError("worker response timeout")
        try:
            chunk = os.read(fd, min(4096, MAX_LINE + 1 - len(out)))
        except BlockingIOError:
            continue
        if not chunk:
            raise InputError("worker response ended")
        out.extend(chunk)
        if len(out) > MAX_LINE:
            raise InputError("worker response too large")
        if b'\n' in out:
            line, extra = bytes(out).split(b'\n', 1)
            if extra.strip():
                raise InputError("unsolicited worker output")
            try:
                obj = strict_json(line.decode('utf8'))
            except (UnicodeError, ValueError):
                raise InputError("malformed worker response") from None
            if not isinstance(obj, dict):
                raise InputError("invalid worker response")
            return obj


class M1ACapture:
    def __init__(self, device=DEVICE, seconds=3):
        if type(seconds) is not int or seconds not in (1, 2, 3):
            raise ValueError("seconds must be 1..3")
        if device != DEVICE:
            raise ValueError("only the explicit M1A device is allowed")
        self.device, self.seconds = device, seconds

    def capture(self):
        limit = self.seconds * RATE_HW * 2
        args = ['arecord', '-q', '-D', self.device, '-f', 'S16_LE', '-c', '1',
                '-r', str(RATE_HW), '-t', 'raw', '-d', str(self.seconds)]
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            deadline = time.monotonic() + 5
            data = bytearray()
            fd = proc.stdout.fileno()
            os.set_blocking(fd, False)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                    raise InputError("capture timeout")
                try:
                    chunk = os.read(fd, min(8192, limit + 1 - len(data)))
                except BlockingIOError:
                    continue
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > limit:
                    raise InputError("capture too large")
            if proc.wait(timeout=max(0.01, deadline - time.monotonic())) != 0 or len(data) != limit:
                raise InputError("capture incomplete")
            return bytes(data)
        finally:
            try:
                _terminate(proc)
            finally:
                proc.stdout.close()


def _wav16k(pcm, root):
    """Caller owns private root. No overwrite; little-endian triplet averaging."""
    samples = _samples(pcm)
    path = Path(root) / 'input.wav'
    reduced = array('h', (sum(samples[i:i + 3]) // 3 for i in range(0, len(samples) - 2, 3)))
    if sys.byteorder != 'little':
        reduced.byteswap()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        with wave.open(stream, 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(RATE_ASR)
            wav.writeframes(reduced.tobytes())
    return path


def _timeout(value, maximum):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= maximum:
        raise ValueError("invalid bounded timeout")
    return float(value)


class WhistlePrivateWorker:
    def __init__(self, python='/home/robot/robot-data/cactus/venv/bin/python',
                 worker=None, model='/home/robot/robot-data/cactus/artifacts/whistle.cact',
                 startup_timeout=30, response_timeout=8):
        self.python, self.worker = python, worker or str(Path(__file__).with_name('whistle_private_worker.py'))
        self.model = model
        self.startup_timeout = _timeout(startup_timeout, 30)
        self.response_timeout = _timeout(response_timeout, 8)
        self.proc = self.temp = self._temporary = None
        self._next = 0

    def start(self, *, deadline=None):
        """Explicit warmup has no PCM; a transcription shares its turn deadline."""
        if self.proc is not None and self.proc.poll() is None:
            return
        self.close()
        try:
            self._temporary = tempfile.TemporaryDirectory(prefix='toto-whistle-')
            self.temp = Path(self._temporary.name)
            os.chmod(self.temp, 0o700)
            self.proc = subprocess.Popen(
                [self.python, self.worker, '--model', self.model, '--input-dir', str(self.temp)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True, bufsize=0)
            os.set_blocking(self.proc.stdout.fileno(), False)
            os.set_blocking(self.proc.stdin.fileno(), False)
            remaining = self.startup_timeout if deadline is None else min(
                self.startup_timeout, deadline - time.monotonic())
            if remaining <= 0 or _read_line(self.proc, remaining).get('ready') is not True:
                raise InputError("worker not ready")
        except BaseException:
            self.close()
            raise

    def _request(self, path, deadline):
        self._next += 1
        ident = self._next
        data = (json.dumps(dict(id=ident, wav=str(path))) + '\n').encode()
        if len(data) > 4096:
            raise InputError("private path too long")
        fd = self.proc.stdin.fileno()
        remaining = min(1, deadline - time.monotonic())
        if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
            raise InputError("worker input timeout")
        try:
            count = os.write(fd, data)
        except (BlockingIOError, BrokenPipeError):
            raise InputError("worker input unavailable") from None
        if count != len(data):
            raise InputError("partial worker request")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InputError("worker response timeout")
        obj = _read_line(self.proc, remaining)
        if type(obj.get('id')) is not int or obj['id'] != ident:
            raise InputError("wrong worker response id")
        text = obj.get('text')
        if (not isinstance(text, str) or len(text) > 1500 or
                any((ord(c) < 32 and c not in '\r\n\t') or ord(c) == 127 for c in text)):
            raise InputError("invalid worker text")
        return text.strip()

    def transcribe(self, pcm):
        # Must not create a temp directory or load ASR for silence/noise.
        if not energy_gate(pcm):
            return ''
        deadline = time.monotonic() + self.response_timeout
        path = None
        try:
            self.start(deadline=deadline)
            path = _wav16k(pcm, self.temp)
            return self._request(path, deadline)
        except BaseException:
            self.close()
            raise
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def close(self):
        proc, temporary = self.proc, self._temporary
        self.proc = self.temp = self._temporary = None
        try:
            _terminate(proc)
        finally:
            if proc is not None:
                for stream in (proc.stdin, proc.stdout):
                    if stream is not None:
                        stream.close()
            if temporary is not None:
                temporary.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
