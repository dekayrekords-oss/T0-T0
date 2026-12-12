"""Compose and inspect the exact four-file source candidate; never install it.

This preflight is not a deployment transaction or runtime acceptance. A future
installer must revalidate live before-images/metadata and stage all prerequisites
before activating the existing owner. No service, config or model operation here.
"""
import hashlib
import os
from pathlib import Path
import stat

if __package__:
    from .production_spoken_patch import build_candidates
else:
    from production_spoken_patch import build_candidates

EXPECTED = {
    'companion.py': '843995d770ea2663764e2c1b885f75be393aacbec51bafb811d5621b41a8af99',
    'server.py': 'eff520ee541da20e09b2456b13142e01d030b9f9d2738204f5220c447b0a1524',
    'production_spoken.py': '135d840f973cd88a8e6b3181ac6d112b856682f4608e6ee99837c93847dcc22d',
    'spoken_client.py': 'f2cc9c8002f1c9db7dd9a21b21ceb7047a74b6dee50d5119b76329bffaf1b648',
}
LIMIT = 128 * 1024


def _checked(files):
    if type(files) is not dict or set(files) != set(EXPECTED):
        raise ValueError('Exact four-file spoken release required')
    for name, raw in files.items():
        if (type(raw) is not bytes or not 0 < len(raw) <= LIMIT or
                hashlib.sha256(raw).hexdigest() != EXPECTED[name]):
            raise ValueError('Spoken release source drift: ' + name)
        compile(raw, '<spoken-release-' + name + '>', 'exec')
    return dict(files)


def build_release(companion_before, server_before, adapter, client):
    companion, server = build_candidates(companion_before, server_before)
    return _checked({'companion.py': companion, 'server.py': server,
                     'production_spoken.py': adapter, 'spoken_client.py': client})


def preflight_release(directory):
    """Read bounded no-follow files from one private, owned candidate directory."""
    root = Path(directory)
    if not root.is_absolute() or root.resolve() != root:
        raise ValueError('Real absolute candidate directory required')
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Private owned candidate directory required')
        if set(os.listdir(descriptor)) != set(EXPECTED):
            raise ValueError('Missing or extra spoken release source')
        files = {}
        for name in EXPECTED:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=descriptor)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or
                        before.st_nlink != 1 or before.st_mode & 0o022 or
                        not 0 < before.st_size <= LIMIT):
                    raise ValueError('Owned bounded regular release source required')
                raw = stream.read(LIMIT + 1)
                after = os.fstat(stream.fileno())
                if (before.st_dev, before.st_ino, before.st_mode, before.st_uid, before.st_gid,
                    before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_nlink) != (
                        after.st_dev, after.st_ino, after.st_mode, after.st_uid, after.st_gid,
                        after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_nlink):
                    raise ValueError('Release source changed during inspection')
                files[name] = raw
        _checked(files)
        return dict(candidate_only=True, installed_live=False, files=dict(EXPECTED))
    finally:
        os.close(descriptor)
