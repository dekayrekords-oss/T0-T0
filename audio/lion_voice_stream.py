"""Bounded pinned-TLS PCM streaming with cancellable worker and player ownership."""
import base64
import contextlib
import json
import math
import os
from pathlib import Path
import select
import ssl
import subprocess
import sys
import time
import urllib.request

try:
    from .lion_voice_client import _load_config, _NoRedirect
    from .voice_render_client import RenderUnavailable, _stop
    from .original_british_tts import _check_text
except ImportError:
    from lion_voice_client import _load_config, _NoRedirect
    from voice_render_client import RenderUnavailable, _stop
    from original_british_tts import _check_text

HEADER = {'rate': 24000, 'channels': 1, 'format': 's16le', 'voice': 'toto-qwen-20261019'}
MAX_LINE = 131072
MAX_PCM = 24000 * 2 * 30


class BeforePlayback(RenderUnavailable):
    """A full-WAV retry is permitted because no player was started."""


class Decoder:
    def __init__(self):
        self.header = self.done = False
        self.total = 0

    def feed(self, line):
        if self.done or not line.endswith(b'\n') or len(line) > MAX_LINE:
            raise ValueError('invalid stream framing')
        message = json.loads(line)
        if not self.header:
            if (message != HEADER or type(message.get('rate')) is not int or
                    type(message.get('channels')) is not int):
                raise ValueError('unexpected voice format')
            self.header = True
            return None
        if type(message) is dict and set(message) == {'done'} and message['done'] is True:
            if not self.total:
                raise ValueError('empty voice stream')
            self.done = True
            return None
        if type(message) is not dict or set(message) != {'pcm'} or type(message['pcm']) is not str:
            raise ValueError('invalid audio frame')
        pcm = base64.b64decode(message['pcm'], validate=True)
        if not 0 < len(pcm) <= 96000 or len(pcm) % 2:
            raise ValueError('invalid PCM chunk')
        self.total += len(pcm)
        if self.total > MAX_PCM:
            raise ValueError('voice stream too long')
        return pcm


def _worker(text, config, timeout):
    endpoint, certificate, token = _load_config(config)
    context = ssl.create_default_context(cadata=certificate)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(),
                                        urllib.request.HTTPSHandler(context=context))
    request = urllib.request.Request(endpoint + '-stream', json.dumps({'text': text}).encode(),
        {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token})
    decoder = Decoder()
    deadline = time.monotonic() + timeout
    with opener.open(request, timeout=min(timeout, 5)) as response:
        if response.status != 200 or response.headers.get_content_type() != 'application/x-ndjson':
            raise ValueError('stream unavailable')
        while not decoder.done:
            if time.monotonic() >= deadline:
                raise TimeoutError('stream deadline')
            line = response.readline(MAX_LINE + 1)
            decoder.feed(line)
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()


def chunks(text, *, config_path, timeout_s=30, cancel_event=None, first_timeout_s=None):
    """Yield validated PCM chunks; close the iterator to reap its TLS worker."""
    _check_text(text)
    if type(timeout_s) not in (int, float) or not math.isfinite(timeout_s) or not 0 < timeout_s <= 35:
        raise ValueError('invalid streaming timeout')
    if not Path(config_path).is_absolute():
        raise ValueError('absolute voice configuration required')
    if first_timeout_s is None:
        first_timeout_s = timeout_s
    if type(first_timeout_s) not in (int, float) or not 0 < first_timeout_s <= timeout_s:
        raise ValueError('invalid first audio timeout')
    proc = None
    decoder = Decoder()
    pending = bytearray()
    deadline = time.monotonic() + timeout_s
    first_deadline = time.monotonic() + first_timeout_s
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise RenderUnavailable('stream cancelled')
        proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker',
            str(config_path), str(timeout_s)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, start_new_session=True, bufsize=0)
        proc.stdin.write(text.encode())
        proc.stdin.close()
        while not decoder.done:
            if cancel_event is not None and cancel_event.is_set():
                raise RenderUnavailable('stream cancelled')
            remaining = (deadline if decoder.total else first_deadline) - time.monotonic()
            if remaining <= 0:
                raise RenderUnavailable('stream timed out')
            if not select.select([proc.stdout], [], [], min(.05, remaining))[0]:
                continue
            data = os.read(proc.stdout.fileno(), 32768)
            if not data:
                raise RenderUnavailable('incomplete voice stream')
            pending.extend(data)
            while b'\n' in pending:
                line, _, rest = pending.partition(b'\n')
                pending = bytearray(rest)
                pcm = decoder.feed(bytes(line) + b'\n')
                if pcm:
                    yield pcm
            if len(pending) > MAX_LINE:
                raise ValueError('oversized stream line')
        if pending:
            raise ValueError('trailing stream data')
        proc.wait(timeout=min(1, max(.01, deadline - time.monotonic())))
        if proc.returncode:
            raise RenderUnavailable('voice stream failed')
    except (OSError, ValueError, subprocess.SubprocessError):
        raise RenderUnavailable('voice stream unavailable') from None
    finally:
        if proc is not None:
            if proc.poll() is None:
                _stop(proc)
            for stream in (proc.stdin, proc.stdout):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()


def play(voice, text, *, render_budget, lease=None, cancel_event=None, before_play=None,
         playback_deadline=None, on_playback_start=None, on_playback_end=None):
    """Caller holds the existing voice lock/lease for this entire operation."""
    stream = chunks(text, config_path=voice.lion_config_path, timeout_s=voice.timeout_s,
                    first_timeout_s=min(2., render_budget, voice.timeout_s), cancel_event=cancel_event)
    proc = None
    attempted = succeeded = False
    deadline = time.monotonic() + voice.timeout_s
    if playback_deadline is not None:
        deadline = min(deadline, playback_deadline)

    def eligible():
        if cancel_event is not None and cancel_event.is_set():
            raise RenderUnavailable('playback cancelled')
        if time.monotonic() >= deadline:
            raise RenderUnavailable('playback deadline expired')

    try:
        try:
            first = next(stream)
        except (RenderUnavailable, StopIteration) as exc:
            raise BeforePlayback('stream unavailable before playback') from exc
        eligible()
        if before_play is not None and before_play() is not True:
            raise RenderUnavailable('playback no longer eligible')
        eligible()
        kwargs = dict(stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                      start_new_session=True, bufsize=0)
        if lease is not None:
            kwargs['pass_fds'] = lease.pass_fds
        proc = voice.playback_runner(['aplay', '-q', '-D', 'plughw:CARD=M1A,DEV=0',
            '-t', 'raw', '-f', 'S16_LE', '-c', '1', '-r', '24000',
            '--buffer-time=200000', '--period-time=50000'], **kwargs)
        os.set_blocking(proc.stdin.fileno(), False)
        eligible()
        if proc.poll() is not None:
            raise RenderUnavailable('player exited before playback')
        if on_playback_start is not None:
            attempted = True
            if on_playback_start() is not True:
                raise RenderUnavailable('presentation no longer eligible')

        def write(pcm):
            view = memoryview(pcm)
            while view:
                eligible()
                if proc.poll() is not None:
                    raise RenderUnavailable('player exited during playback')
                if select.select([], [proc.stdin], [], .05)[1]:
                    try:
                        count = os.write(proc.stdin.fileno(), view)
                    except BlockingIOError:
                        continue
                    if count <= 0:
                        raise RenderUnavailable('player pipe closed')
                    view = view[count:]
        write(first)
        for pcm in stream:
            write(pcm)
        proc.stdin.close()
        while proc.poll() is None:
            eligible()
            try:
                proc.wait(timeout=.05)
            except subprocess.TimeoutExpired:
                pass
        eligible()
        if proc.returncode:
            raise RenderUnavailable('stream playback failed')
        succeeded = True
        return True
    finally:
        try:
            stream.close()
        finally:
            try:
                if proc is not None:
                    if proc.poll() is None:
                        _stop(proc)
                    with contextlib.suppress(OSError):
                        proc.stdin.close()
            finally:
                if attempted:
                    with contextlib.suppress(Exception):
                        on_playback_end(succeeded)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 4 or sys.argv[1] != '--worker':
            raise ValueError()
        text = sys.stdin.buffer.read(4097).decode()
        _check_text(text)
        timeout = float(sys.argv[3])
        if not 0 < timeout <= 35:
            raise ValueError()
        _worker(text, sys.argv[2], timeout)
    except Exception:
        raise SystemExit(1)
