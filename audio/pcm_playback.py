"""Internal legacy PCM adapter: one fixed player, no queue or service takeover.

Only cooperating owners using the same trusted private lease path are covered.
No hardware is opened on import/construction. Cancellation is scheduling-bound,
not a physical stop. An inherited player FD retains the OS lease on parent loss.
"""
import math
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

try:
    from .playback_lease import PlaybackLease, PlaybackLeaseError
    from .voice_render_client import _stop
except ImportError:
    from playback_lease import PlaybackLease, PlaybackLeaseError
    from voice_render_client import _stop

DEFAULT_PLAYBACK_LEASE = '/run/toto-audio/playback.lock'
_BUSY = threading.Lock()


class PCMPlaybackError(RuntimeError):
    pass


class OwnedPCM:
    """Already-rendered bounded mono48k PCM, never a command/model interface.

    ``start`` admits and launches once. Exactly one caller then owns ``wait``;
    other threads may only ``cancel``. Async hosts must retain/reap that waiter.
    """
    def __init__(self, lease_path=DEFAULT_PLAYBACK_LEASE):
        self.lease=PlaybackLease(lease_path)  # Inert validation only.
        self.cancelled=threading.Event()
        self.proc=self.directory=None
        self._gate=False
        self._started=False
        self._deadline=None
        self._wait_owner=threading.Lock()

    def start(self, pcm, *, device, timeout_s=20.0, cancel_event=None):
        if (not isinstance(pcm,bytes) or not pcm or len(pcm)%2 or len(pcm)>48000*2*30):
            raise ValueError('bounded nonempty mono48k PCM required')
        if device not in ('hw:CARD=M1A,DEV=0','plughw:CARD=M1A,DEV=0'):
            raise ValueError('unsupported ALSA device')
        if (type(timeout_s) not in (int,float) or not math.isfinite(timeout_s)
                or not 0 < timeout_s <= 35):
            raise ValueError('invalid playback timeout')
        if self._started:
            raise PCMPlaybackError('job is single use')
        self._started=True
        self.external_cancel=cancel_event
        self._deadline=time.monotonic()+timeout_s
        if self._cancelled():
            raise PCMPlaybackError('playback cancelled')
        if not _BUSY.acquire(False):
            raise PCMPlaybackError('speaker busy')
        self._gate=True
        try:
            if not self.lease.acquire(cancel_event=cancel_event,deadline=self._deadline):
                raise PCMPlaybackError('speaker busy or stale')
            self.directory=tempfile.TemporaryDirectory(prefix='.toto-pcm-')
            path=Path(self.directory.name)/'voice.raw'
            fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'wb') as stream:
                stream.write(pcm)
            if self._cancelled() or time.monotonic()>=self._deadline:
                raise PCMPlaybackError('playback cancelled or stale')
            self.proc=subprocess.Popen(
                ['aplay','-q','-D',device,'--period-size=1024','--buffer-size=4096',
                 '-f','S16_LE','-c','1','-r','48000','-t','raw',str(path)],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                start_new_session=True,pass_fds=self.lease.pass_fds)
            if self._cancelled() or time.monotonic()>=self._deadline:
                raise PCMPlaybackError('playback cancelled or stale after launch')
        except Exception:
            self._cleanup()
            raise
        return self

    def _cancelled(self):
        return self.cancelled.is_set() or (self.external_cancel is not None and self.external_cancel.is_set())

    def cancel(self):
        self.cancelled.set()

    def wait(self):
        if self.proc is None:
            raise PCMPlaybackError('player not started')
        # Single-use ownership remains claimed even after completion. A second
        # waiter must never race child/private-file/lease cleanup.
        if not self._wait_owner.acquire(False):
            raise PCMPlaybackError('player already has a waiter')
        try:
            while self.proc.poll() is None:
                if self._cancelled() or time.monotonic()>=self._deadline:
                    raise PCMPlaybackError('playback cancelled or timed out')
                try:
                    self.proc.wait(timeout=min(.05,max(.001,self._deadline-time.monotonic())))
                except subprocess.TimeoutExpired:
                    pass
            if self._cancelled() or time.monotonic()>=self._deadline or self.proc.returncode!=0:
                raise PCMPlaybackError('playback cancelled or failed')
            return True
        finally:
            self._cleanup()

    def _cleanup(self):
        try:
            if self.proc is not None and self.proc.poll() is None:
                _stop(self.proc)
        finally:
            try:
                if self.directory is not None:
                    self.directory.cleanup()
                    self.directory=None
            finally:
                try:
                    self.lease.release()  # Never LOCK_UN a possibly surviving inherited player.
                finally:
                    if self._gate:
                        self._gate=False
                        _BUSY.release()
