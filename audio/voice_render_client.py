"""Fail-closed, inert subprocess client for the local British TTS renderer."""
import contextlib
import io
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time
import wave

try:
    from .original_british_tts import _check_text
except ImportError:  # direct execution from the audio directory
    from original_british_tts import _check_text

MAX_WAV_BYTES = 2 * 1024 * 1024
MAX_TIMEOUT = 45.0
_BUSY = threading.Lock()


class RenderUnavailable(RuntimeError):
    """The renderer could not produce a valid WAV."""


class RenderBusy(RuntimeError):
    """Another render is currently in progress."""


def _stop(proc):
    try:
        if os.name == 'posix':
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        try:
            if os.name == 'posix':
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except (OSError, ProcessLookupError):
            pass
        with contextlib.suppress(Exception):
            proc.wait(timeout=2.0)


def _validate_wav(data):
    if not isinstance(data, bytes) or len(data) > MAX_WAV_BYTES:
        raise RenderUnavailable('renderer output unavailable')
    try:
        with wave.open(io.BytesIO(data), 'rb') as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(),
                    wav.getcomptype()) != (1, 2, 22050, 'NONE'):
                raise RenderUnavailable('renderer output unavailable')
            frames = wav.getnframes()
            if frames <= 0 or frames > 22050 * 30:
                raise RenderUnavailable('renderer output unavailable')
            if len(wav.readframes(frames)) != frames * 2:
                raise RenderUnavailable('renderer output unavailable')
    except (wave.Error, EOFError, OSError):
        raise RenderUnavailable('renderer output unavailable')
    return data


def render_wav(text, *, python_path, renderer_path, model_path,
               timeout_s=30.0, cancel_event=None):
    _check_text(text)
    for value in (python_path, renderer_path, model_path):
        if (not isinstance(value, (str, os.PathLike)) or not str(value)
                or len(str(value)) > 4096 or not Path(value).is_absolute()):
            raise ValueError('renderer paths must be absolute')
        if any(ord(c) < 32 or ord(c) == 127 for c in str(value)):
            raise ValueError('renderer paths contain control characters')
    if (not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool)
            or not math.isfinite(timeout_s) or timeout_s <= 0 or timeout_s > MAX_TIMEOUT):
        raise ValueError('timeout_s must be finite and between 0 and 45 seconds')
    if not _BUSY.acquire(blocking=False):
        raise RenderBusy('voice renderer is busy')
    proc = None
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise RenderUnavailable('render cancelled')
        with tempfile.TemporaryDirectory(prefix='.voice-render-') as tmp:
            out = Path(tmp) / 'result.wav'
            argv = [str(python_path), str(renderer_path), '--model', str(model_path),
                    '--out', str(out), '--text-stdin']
            try:
                proc = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=(os.name == 'posix'))
            except (OSError, ValueError):
                raise RenderUnavailable('renderer unavailable')
            try:
                proc.stdin.write(text.encode('utf-8'))
                proc.stdin.close()
                proc.stdin = None
            except (BrokenPipeError, OSError):
                _stop(proc)
                raise RenderUnavailable('renderer unavailable')
            deadline = time.monotonic() + float(timeout_s)
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    _stop(proc)
                    raise RenderUnavailable('render cancelled')
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _stop(proc)
                    raise RenderUnavailable('render timed out')
                try:
                    proc.wait(timeout=min(0.05, remaining))
                except subprocess.TimeoutExpired:
                    pass
            if cancel_event is not None and cancel_event.is_set():
                raise RenderUnavailable('render cancelled')
            if proc.returncode != 0 or not out.is_file():
                raise RenderUnavailable('renderer failed')
            try:
                if out.stat().st_size > MAX_WAV_BYTES:
                    raise RenderUnavailable('renderer output unavailable')
                with out.open('rb') as stream:
                    data = stream.read(MAX_WAV_BYTES + 1)
            except (OSError, ValueError):
                raise RenderUnavailable('renderer output unavailable')
            return _validate_wav(data)
    finally:
        if proc is not None and proc.poll() is None:
            _stop(proc)
        _BUSY.release()
