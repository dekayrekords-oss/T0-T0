"""One-shot source-only install; never start/restart/import a robot service.

Only the fixed production server.py target is exposed by the CLI. The pure
transformer requires the known entire before-image. Atomic file replacement is
not a power-loss transaction; a private before-image and intent remain on error.
Any detected concurrent change aborts. Noncooperating writers cannot be excluded
between the final check and rename; this is not a filesystem compare-and-swap.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

if __package__:
    from .subscriber_startup_patch import build_candidate
else:
    from subscriber_startup_patch import build_candidate

TARGET = Path('/home/robot/robot-setup/dashboard/server.py')
LIMIT = 128 * 1024


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def read_target():
    if TARGET.resolve() != TARGET.absolute():
        raise ValueError('target path alias refused')
    descriptor = os.open(TARGET, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
                info.st_nlink != 1 or info.st_size > LIMIT):
            raise ValueError('owned, bounded, singly linked regular target required')
        raw = stream.read(LIMIT + 1)
        attributes = {name: os.getxattr(stream.fileno(), name)
                      for name in os.listxattr(stream.fileno())}
        if len(raw) > LIMIT or stamp(os.fstat(stream.fileno())) != stamp(info):
            raise ValueError('target changed while reading')
        return raw, info, attributes


def exclusive_file(path, raw):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def install(stage):
    # Bind rename/cleanup to the validated directory inode, not an alias that
    # could resolve to another directory. Only this uid may write its entries.
    parent = os.open(TARGET.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError('owned non-group/world-writable target parent required')
        return _install(stage, parent, info)
    finally:
        os.close(parent)


def _install(stage, parent, parent_info):
    stage = Path(stage)
    info = stage.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or
            info.st_mode & 0o077 or stage.resolve() != stage.absolute()):
        raise ValueError('private owned real stage required')
    before, metadata, attributes = read_target()
    candidate = build_candidate(before)  # Pure; no module execution or imports.
    backup = stage / 'live-before'
    backup.mkdir(mode=0o700)  # One-shot fence; never reuse after a partial attempt.
    exclusive_file(backup / 'server.py', before)
    intent = {'target': str(TARGET), 'before': digest(before), 'after': digest(candidate),
              'uid': metadata.st_uid, 'gid': metadata.st_gid,
              'mode': stat.S_IMODE(metadata.st_mode), 'services_restarted': 0}
    exclusive_file(stage / 'intent.json', (json.dumps(intent, sort_keys=True) + '\n').encode())
    sync_directory(backup)
    sync_directory(stage)
    descriptor, name = tempfile.mkstemp(prefix='.subscriber-startup-', dir=TARGET.parent)
    pending = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(candidate)
            os.fchown(stream.fileno(), -1, metadata.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(metadata.st_mode))
            for key, value in attributes.items():
                os.setxattr(stream.fileno(), key, value)
            stream.flush()
            os.fsync(stream.fileno())
        current, current_info, current_attributes = read_target()
        if current != before or stamp(current_info) != stamp(metadata) or current_attributes != attributes:
            raise ValueError('concurrent target edit; nothing installed')
        directory = TARGET.parent.lstat()
        if (directory.st_dev, directory.st_ino) != (parent_info.st_dev, parent_info.st_ino):
            raise ValueError('target parent changed; nothing installed')
        os.replace(pending.name, TARGET.name, src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)
        actual, actual_info, actual_attributes = read_target()
        if (actual != candidate or actual_info.st_uid != metadata.st_uid or
                actual_info.st_gid != metadata.st_gid or
                stat.S_IMODE(actual_info.st_mode) != stat.S_IMODE(metadata.st_mode) or
                actual_attributes != attributes):
            raise RuntimeError('post-install verification failed; before-image retained; inspect target')
        exclusive_file(stage / 'applied.json', (json.dumps(intent, sort_keys=True) + '\n').encode())
        sync_directory(stage)
        return intent
    finally:
        try:
            os.unlink(pending.name, dir_fd=parent)
        except FileNotFoundError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--apply-source-only', required=True, action='store_true')
    args = parser.parse_args()
    print(json.dumps(install(args.stage), sort_keys=True))


if __name__ == '__main__':
    main()
