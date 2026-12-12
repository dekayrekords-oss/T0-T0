"""Bounded pinned-TLS Lion speech; importing never connects or reads secrets.

A short-lived stdlib worker isolates blocking TLS I/O from listener threads.
Cancelling reaps that local worker; it does not attest remote GPU cancellation.
"""
import contextlib
import json
import math
import os
from pathlib import Path
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    from .voice_render_client import RenderBusy, RenderUnavailable, _validate_wav, _stop
    from .original_british_tts import _check_text
except ImportError:
    from voice_render_client import RenderBusy, RenderUnavailable, _validate_wav, _stop
    from original_british_tts import _check_text

MAX_TIMEOUT = 45.0
MAX_RESPONSE = 2 * 1024 * 1024
_BUSY = threading.Lock()


def _private_file(value, limit, *, private=True):
    if not isinstance(value, (str, os.PathLike)) or not Path(value).is_absolute():
        raise RenderUnavailable('voice configuration unavailable')
    fd = None
    try:
        fd = os.open(value, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or
                st.st_uid not in (0, os.geteuid()) or not 0 < st.st_size <= limit or
                st.st_mode & (0o077 if private else 0o022)):
            raise ValueError()
        data = os.read(fd, limit + 1)
        if len(data) != st.st_size or len(data) > limit:
            raise ValueError()
        return data
    except (OSError, ValueError, TypeError):
        raise RenderUnavailable('voice configuration unavailable') from None
    finally:
        if fd is not None:
            os.close(fd)


def _load_config(path):
    try:
        cfg = json.loads(_private_file(path, 4096))
        if type(cfg) is not dict or set(cfg) != {'base_url', 'certificate', 'token_file'}:
            raise ValueError()
        base = cfg['base_url']
        if (type(base) is not str or len(base) > 2048 or
                any(ord(c) < 33 or ord(c) > 126 for c in base)):
            raise ValueError()
        url = urllib.parse.urlsplit(base)
        if (url.scheme != 'https' or not url.hostname or url.username is not None or
                url.password is not None or url.query or url.fragment or
                url.path not in ('', '/')):
            raise ValueError()
        _ = url.port  # Reject malformed/out-of-range ports before connecting.
        certificate = _private_file(cfg['certificate'], 65536, private=False).decode('ascii')
        token = _private_file(cfg['token_file'], 4096).decode('ascii').strip()
        if not token or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise ValueError()
        return base.rstrip('/') + '/speak', certificate, token
    except (OSError, ValueError, TypeError, KeyError, UnicodeError):
        raise RenderUnavailable('voice configuration unavailable') from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _request_wav(text, config_path, timeout_s):
    endpoint, certificate, token = _load_config(config_path)
    context = ssl.create_default_context(cadata=certificate)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(),
                                        urllib.request.HTTPSHandler(context=context))
    request = urllib.request.Request(endpoint, data=json.dumps({'text': text}).encode('utf-8'),
        headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token})
    try:
        with opener.open(request, timeout=timeout_s) as response:
            if response.status != 200 or response.headers.get_content_type() != 'audio/wav':
                raise RenderUnavailable('voice response unavailable')
            declared = response.headers.get('Content-Length')
            if declared is not None and not 0 < int(declared) <= MAX_RESPONSE:
                raise RenderUnavailable('voice response unavailable')
            data = response.read(MAX_RESPONSE + 1)
            if declared is not None and len(data) != int(declared):
                raise RenderUnavailable('voice response unavailable')
        return _validate_wav(data)
    except urllib.error.HTTPError as error:
        if error.code == 429:
            raise RenderBusy('voice renderer is busy') from None
        raise RenderUnavailable('voice response unavailable') from None


def render_wav(text, *, config_path, timeout_s=30.0, cancel_event=None):
    _check_text(text)
    if (type(timeout_s) not in (int, float) or not math.isfinite(timeout_s) or
            not 0 < timeout_s <= MAX_TIMEOUT):
        raise ValueError('timeout_s must be finite and between 0 and 45 seconds')
    if (not isinstance(config_path, (str, os.PathLike)) or
            not Path(config_path).is_absolute()):
        raise ValueError('config_path must be absolute')
    if not _BUSY.acquire(False):
        raise RenderBusy('voice renderer is busy')
    proc = None
    deadline = time.monotonic() + timeout_s
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise RenderUnavailable('render cancelled')
        with tempfile.TemporaryDirectory(prefix='.lion-voice-') as directory:
            output = Path(directory) / 'speech.wav'
            proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker',
                str(config_path), str(output), str(timeout_s)], stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                proc.stdin.write(text.encode('utf-8'))
                proc.stdin.close()
                proc.stdin = None
            except (OSError, BrokenPipeError):
                raise RenderUnavailable('voice renderer unavailable') from None
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    raise RenderUnavailable('render cancelled')
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RenderUnavailable('render timed out')
                try:
                    proc.wait(timeout=min(0.05, remaining))
                except subprocess.TimeoutExpired:
                    pass
            if cancel_event is not None and cancel_event.is_set():
                raise RenderUnavailable('render cancelled')
            if time.monotonic() >= deadline:
                raise RenderUnavailable('render timed out')
            if proc.returncode == 3:
                raise RenderBusy('voice renderer is busy')
            if proc.returncode != 0:
                raise RenderUnavailable('voice response unavailable')
            with output.open('rb') as stream:
                data = stream.read(MAX_RESPONSE + 1)
            return _validate_wav(data)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise RenderUnavailable('voice renderer unavailable') from None
    finally:
        try:
            if proc is not None:
                if proc.poll() is None:
                    _stop(proc)
                if proc.stdin is not None:
                    with contextlib.suppress(OSError, ValueError):
                        proc.stdin.close()
        finally:
            _BUSY.release()


def _main():
    try:
        if len(sys.argv) != 5 or sys.argv[1] != '--worker':
            return 1
        text = sys.stdin.buffer.read(4097).decode('utf-8')
        _check_text(text)
        timeout_s = float(sys.argv[4])
        if not 0 < timeout_s <= MAX_TIMEOUT:
            return 1
        data = _request_wav(text, sys.argv[2], timeout_s)
        fd = os.open(sys.argv[3], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        return 0
    except RenderBusy:
        return 3
    except Exception:
        return 1


if __name__ == '__main__':
    raise SystemExit(_main())
