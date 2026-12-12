"""Small cross-process, fail-closed lease for speaker playback.

The lease is deliberately independent of audio devices. It uses an advisory
``flock`` on a caller-selected private file that cooperating owners never unlink.
It does not protect against malicious same-UID/root replacement after admission,
noncooperating players, slow filesystem calls or accidental raw-fork inheritance.
Only the fixed player deliberately inherits the FD, retaining ownership if its
parent crashes until that player exits; ordinary FDs remain close-on-exec.
"""

from __future__ import annotations

import errno
import fcntl
import os
import stat
import time
import math
import threading
from pathlib import Path


class PlaybackLeaseError(RuntimeError):
    """Raised when a lease path is unsafe or cannot be acquired."""


def _parent_fd(path: Path) -> int:
    """Walk directory FDs with NOFOLLOW, not a check-then-follow path open."""
    flags=os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd=os.open(path.anchor,flags)
    try:
        parts=path.parent.parts[1:]
        for index,component in enumerate(parts):
            try:
                next_fd=os.open(component,flags,dir_fd=fd)
            except FileNotFoundError:
                if index==len(parts)-1:
                    try:
                        os.mkdir(component,0o700,dir_fd=fd)
                    except FileExistsError:
                        pass
                    next_fd=os.open(component,flags,dir_fd=fd)
                else:
                    raise
            os.close(fd);fd=next_fd
            st=os.fstat(fd)
            if st.st_uid not in (0,os.geteuid()):
                raise PlaybackLeaseError('lease ancestor ownership is unsafe')
            if index==len(parts)-1:
                if st.st_uid!=os.geteuid() or st.st_mode & 0o077:
                    raise PlaybackLeaseError('lease parent is not private')
            elif st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX:
                raise PlaybackLeaseError('lease ancestor is writable')
        if not parts:
            raise PlaybackLeaseError('private lease parent required')
        return fd
    except Exception:
        os.close(fd)
        raise


class PlaybackLease:
    """An exclusive, process-death-safe playback lease.

    ``path`` must already have a private, non-symlink parent.  ``acquire`` is
    nonblocking per attempt and can be bounded by a cancellation event and/or
    monotonic absolute deadline.  A lease instance owns at most one fd.
    """

    def __init__(self, path: str | os.PathLike[str]):
        if not isinstance(path, (str, os.PathLike)):
            raise PlaybackLeaseError("invalid lease path")
        self.path = Path(path)
        if not self.path.is_absolute() or '..' in self.path.parts or self.path.name in ("", ".", ".."):
            raise PlaybackLeaseError("lease path must be absolute")
        self._fd: int | None = None
        self._inode: tuple[int, int] | None = None
        self._owner_pid: int | None = None
        self._mutex = threading.Lock()

    @property
    def held(self) -> bool:
        return self._fd is not None and self._owner_pid==os.getpid()

    @property
    def pass_fds(self):
        """Only the fixed owned player may explicitly inherit this descriptor.

        It keeps the OS lease held if its parent crashes during playback. This
        is not a generic child-launch interface or a guarantee for other owners.
        """
        with self._mutex:
            if not self.held:
                raise PlaybackLeaseError('lease not owned by this process')
            return (self._fd,)

    def _open_checked(self,parent) -> int:
        flags = os.O_RDWR | os.O_CREAT | os.O_NONBLOCK
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(self.path.name, flags, 0o600,dir_fd=parent)
        except OSError as exc:
            raise PlaybackLeaseError("cannot open lease") from exc
        try:
            st_path = os.stat(self.path.name,dir_fd=parent,follow_symlinks=False)
            st_fd = os.fstat(fd)
            if (not stat.S_ISREG(st_path.st_mode) or stat.S_ISLNK(st_path.st_mode)
                    or not stat.S_ISREG(st_fd.st_mode) or st_fd.st_uid != os.geteuid()
                    or (st_fd.st_mode & 0o077) or st_fd.st_nlink != 1):
                raise PlaybackLeaseError("lease file is unsafe")
            if (st_path.st_dev, st_path.st_ino) != (st_fd.st_dev, st_fd.st_ino):
                raise PlaybackLeaseError("lease file changed during open")
            if not hasattr(os, "O_CLOEXEC"):
                flags_fd = fcntl.fcntl(fd, fcntl.F_GETFD)
                fcntl.fcntl(fd, fcntl.F_SETFD, flags_fd | fcntl.FD_CLOEXEC)
            return fd
        except Exception:
            os.close(fd)
            raise

    def acquire(self, *, cancel_event=None, deadline=None) -> bool:
        if deadline is not None and (not isinstance(deadline, (int, float)) or isinstance(deadline, bool)
                                     or not math.isfinite(deadline) or deadline < 0):
            raise PlaybackLeaseError("invalid deadline")
        if cancel_event is not None and cancel_event.is_set():
            return False
        if not self._mutex.acquire(False):
            return False
        fd=parent=None
        admitted=False
        try:
            if self._fd is not None:
                raise PlaybackLeaseError("lease already held")
            if deadline is not None and time.monotonic() >= deadline:
                return False
            parent=_parent_fd(self.path)
            fd = self._open_checked(parent)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN):
                    return False
                raise PlaybackLeaseError("lease lock failed") from exc
            st = os.fstat(fd)
            st_path = os.stat(self.path.name,dir_fd=parent,follow_symlinks=False)
            if st.st_nlink != 1 or (st.st_dev, st.st_ino) != (st_path.st_dev, st_path.st_ino):
                raise PlaybackLeaseError("lease inode changed")
            # Detect observable path replacement, rather than coordinating on
            # a detached private directory. Same-UID malicious replacement
            # after admission is outside advisory-lock protection.
            current=_parent_fd(self.path)
            try:
                a,b=os.fstat(parent),os.fstat(current)
                if (a.st_dev,a.st_ino)!=(b.st_dev,b.st_ino):
                    raise PlaybackLeaseError('lease parent changed')
            finally:
                os.close(current)
            if cancel_event is not None and cancel_event.is_set():
                fcntl.flock(fd, fcntl.LOCK_UN)
                return False
            if deadline is not None and time.monotonic() >= deadline:
                fcntl.flock(fd, fcntl.LOCK_UN)
                return False
            self._fd, self._inode = fd, (st.st_dev, st.st_ino)
            self._owner_pid=os.getpid()
            admitted=True
            return True
        except OSError as exc:
            raise PlaybackLeaseError('lease unavailable') from exc
        finally:
            if fd is not None and not admitted:
                os.close(fd)
            if parent is not None:
                os.close(parent)
            self._mutex.release()

    def release(self) -> None:
        with self._mutex:
            fd, inode = self._fd, self._inode
            if fd is None:
                return
            if self._owner_pid!=os.getpid():
                raise PlaybackLeaseError('lease belongs to another process')
            try:
                st = os.fstat(fd)
                if inode != (st.st_dev, st.st_ino):
                    raise PlaybackLeaseError("lease inode changed")
            finally:
                # Closing our reference releases the lease only after the fixed
                # inherited player also exits. Explicit LOCK_UN would wrongly
                # unlock that still-running child after an uncertain stop.
                os.close(fd)
                self._fd = self._inode = self._owner_pid = None

    def __enter__(self):
        if not self.acquire():
            raise PlaybackLeaseError("lease unavailable")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False

