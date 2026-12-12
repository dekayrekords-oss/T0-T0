"""Install an approved seed atomically only if the target is absent.

Existing identities are never merged, reset or overwritten by deployment.
"""
import argparse
import fcntl
import os
from pathlib import Path
import tempfile

from identity_memory import IdentityMemory


def install(source, target):
    source, target = Path(source), Path(target)
    expected = IdentityMemory(source).snapshot()
    if not source.is_file() or not expected['profiles']:
        raise ValueError('Approved nonempty source store required')
    # Serialize the validated value, not bytes that could change after validation.
    import json
    raw = json.dumps(expected, ensure_ascii=False, allow_nan=False).encode('utf8')
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = os.open(str(target) + '.lock', os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(lock_fd, 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _install_locked(target, expected, raw)


def _install_locked(target, expected, raw):
    if target.exists():
        if IdentityMemory(target).snapshot() != expected:
            raise FileExistsError('Existing identity store differs; preserved')
        return 'already_present'
    temp = None
    try:
        with tempfile.NamedTemporaryFile('wb', dir=target.parent,
                prefix=target.name + '.', suffix='.seed', delete=False) as stream:
            temp = stream.name
            os.chmod(temp, 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Atomic no-clobber publication, including a concurrently created target.
        os.link(temp, target)
        return 'installed'
    finally:
        if temp is not None:
            os.unlink(temp)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--target', required=True)
    args = parser.parse_args()
    print(install(args.source, args.target))
