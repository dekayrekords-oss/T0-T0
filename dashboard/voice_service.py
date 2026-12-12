"""Render-only British voice endpoint; no playback, graphics, mic or movement.

Configuration is host-owned, never accepted from the HTTP caller. Importing
this module neither loads Piper nor reads assets/credentials or starts a child.
"""
import os
import hashlib
from pathlib import Path
import re
import sys
import subprocess
import threading
import time
from collections import OrderedDict

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from audio.voice_render_client import RenderBusy, RenderUnavailable, render_wav
from audio.original_british_tts import VOICE_ID, MODEL_SHA256, CONFIG_SHA256, _check_text

INSTALL = '/home/robot/robot-data/toto-voice/british-v1'
_LOCK = threading.Lock()
_REQUESTS = OrderedDict()
_READY_LOCK = threading.Lock()
_READY_CACHE = None


def _paths():
    return dict(python_path=os.environ.get('TOTO_VOICE_PYTHON',
            '/home/robot/robot-data/llm-bench/speech-venv/bin/python'),
        renderer_path=os.environ.get('TOTO_VOICE_RENDERER', INSTALL + '/audio/original_british_tts.py'),
        model_path=os.environ.get('TOTO_VOICE_MODEL', INSTALL + '/voice/en_GB-northern_english_male-medium.onnx'))


def status(*, probe_runtime=True):
    """Read-only, cached pre-enable check. Never synthesizes or plays anything."""
    global _READY_CACHE
    result = {'ready': False, 'voice_id': VOICE_ID, 'default_mode': 'binary'}
    paths = _paths()
    try:
        files = [Path(paths[key]) for key in ('python_path', 'renderer_path', 'model_path')]
        files.append(Path(paths['model_path'] + '.json'))
        if not all(path.is_absolute() and path.is_file() for path in files): return result
        fingerprint = tuple((str(path), path.stat().st_size, path.stat().st_mtime_ns,
                             path.stat().st_ino) for path in files)
        with _READY_LOCK:
            if (_READY_CACHE and _READY_CACHE[0] == fingerprint and
                    (not probe_runtime or time.monotonic()-_READY_CACHE[1] < 60)):
                return dict(result, ready=_READY_CACHE[2])
            # Only the explicit readiness GET performs a dependency probe.
            # Rendering reuses its unchanged-file result; the actual renderer
            # imports dependencies within its own bounded 30-second deadline.
            if not probe_runtime:
                return result
            for path, expected in ((files[2], MODEL_SHA256), (files[3], CONFIG_SHA256)):
                with path.open('rb') as stream: data = stream.read(70*1024*1024+1)
                if len(data)>70*1024*1024 or hashlib.sha256(data).hexdigest()!=expected:
                    _READY_CACHE = (fingerprint, time.monotonic(), False); return result
            subprocess.run([paths['python_path'], '-c',
                'from piper import PiperVoice; from piper.config import PiperConfig, SynthesisConfig; import onnxruntime'],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=15, check=True)
            _READY_CACHE = (fingerprint, time.monotonic(), True)
            return dict(result, ready=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return result


def _request_id(data):
    value = data.get('request_id')
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{32}', value):
        raise ValueError('Invalid voice request id')
    return value


def _expire(now):
    # Deliberately fail closed at capacity rather than evicting an unexpired
    # cancellation: eviction could revive a delayed, already-cancelled request.
    # This is a 256-ID/60-second admission limit, not an unbounded work queue.
    for key, (event, at, running) in list(_REQUESTS.items()):
        if not running and now - at >= 60:
            del _REQUESTS[key]


def cancel(data):
    if not isinstance(data, dict) or set(data) != {'request_id'}:
        raise ValueError('Voice cancel accepts request id only')
    key = _request_id(data)
    with _LOCK:
        now = time.monotonic(); _expire(now)
        if key not in _REQUESTS:
            if len(_REQUESTS) >= 256:
                raise RenderBusy('voice request capacity reached')
            _REQUESTS[key] = (threading.Event(), now, False)
        _REQUESTS[key][0].set()  # Includes cancel-before-render tombstones.
    return {'cancel_requested': True}


def render(data):
    if not isinstance(data, dict) or set(data) != {'text', 'request_id'}:
        raise ValueError('Voice accepts text and request id only')
    key = _request_id(data)
    _check_text(data['text'])
    if not status(probe_runtime=False)['ready']:
        raise RenderUnavailable('British voice is not installed or ready')
    event = threading.Event()
    with _LOCK:
        _expire(time.monotonic())
        if key in _REQUESTS:
            raise RenderUnavailable('Voice request expired or consumed')
        if len(_REQUESTS) >= 256:
            raise RenderBusy('voice request capacity reached')
        _REQUESTS[key] = (event, time.monotonic(), True)
    try:
        return render_wav(data['text'], **_paths(), timeout_s=30.0, cancel_event=event)
    finally:
        with _LOCK:
            _REQUESTS[key] = (event, time.monotonic(), False)
