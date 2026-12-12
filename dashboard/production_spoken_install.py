"""One-shot source-only install of four pinned files; never activate a service.

Private fsynced before-images and intent survive a partial publication. Helpers
are published no-clobber before the core source. No automatic rollback or retry.
Directory descriptors bind reads/publication/cleanup. This is not filesystem
compare-and-swap against same-UID writers or a power-loss transaction.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat

if __package__:
    from .production_spoken_release import EXPECTED, LIMIT, _checked, build_release
else:
    from production_spoken_release import EXPECTED, LIMIT, _checked, build_release

TARGET_DIR = Path('/home/robot/robot-setup/dashboard')
CORE = {'server.py': '46b0625f1ec45a268b71ddda463785934510e4d8a8097b729a73ee28f1238a24',
        'companion.py': 'd5ee82f31895f02ab07c8c925ddfdd68995e286e547b34c2496e360ef8d4ea70'}
HELPERS = ('production_spoken.py', 'spoken_client.py')
ORDER = HELPERS + ('companion.py', 'server.py')


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _attrs(fd):
    if not all(hasattr(os, name) for name in ('listxattr', 'getxattr', 'setxattr')):
        raise RuntimeError('Native xattr APIs required; source install refused')
    return {name: os.getxattr(fd, name) for name in os.listxattr(fd)}


def _directory(path, *, private):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError('Real absolute directory required')
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or
                info.st_mode & (0o077 if private else 0o022)):
            raise ValueError('Owned safe directory required')
        return fd, info
    except BaseException:
        os.close(fd)
        raise


def _same_directory(path, fd, before):
    current, via_path = os.fstat(fd), Path(path).lstat()
    # Ignore directory timestamps: preparing pending entries changes these.
    def identity(info):
        return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid)
    if (Path(path).resolve() != Path(path) or identity(current) != identity(before) or
            identity(via_path) != identity(before)):
        raise ValueError('Directory changed during installation')


def _read(fd, name, expected=None, *, allow_absent=False):
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        if allow_absent:
            return None
        raise ValueError('Required source missing: ' + name) from None
    with os.fdopen(handle, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
                info.st_nlink != 1 or info.st_mode & 0o022 or not 0 < info.st_size <= LIMIT):
            raise ValueError('Unsafe source: ' + name)
        raw = stream.read(LIMIT + 1)
        attrs = _attrs(stream.fileno())
        if len(raw) != info.st_size or _stamp(os.fstat(stream.fileno())) != _stamp(info):
            raise ValueError('Source changed while reading: ' + name)
    if expected is not None and _sha(raw) != expected:
        raise ValueError('Source hash drift: ' + name)
    return raw, info, attrs


def _write(fd, name, raw):
    handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=fd)
    with os.fdopen(handle, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _json(fd, name, value):
    _write(fd, name, (json.dumps(value, sort_keys=True) + '\n').encode())


def _record(value):
    if value is None:
        return {'absent': True}
    raw, info, attrs = value
    return {'sha256': _sha(raw), 'stamp': list(_stamp(info)), 'uid': info.st_uid,
            'gid': info.st_gid, 'mode': stat.S_IMODE(info.st_mode),
            'xattrs_base64': {k: base64.b64encode(v).decode('ascii') for k, v in attrs.items()}}


def _unchanged(fd, before):
    for name, prior in before.items():
        current = _read(fd, name, allow_absent=prior is None)
        if prior is None:
            if current is not None:
                raise ValueError('Helper appeared during preparation: ' + name)
        elif (current[0] != prior[0] or _stamp(current[1]) != _stamp(prior[1]) or
              current[2] != prior[2]):
            raise ValueError('Live source or metadata changed: ' + name)


def _prepared(fd, name, raw, prior, parent):
    pending = '.spoken-pending-' + secrets.token_hex(16)
    handle = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(raw)
            group = prior[1].st_gid if prior else parent.st_gid
            mode = stat.S_IMODE(prior[1].st_mode) if prior else 0o644
            os.fchown(stream.fileno(), -1, group)
            os.fchmod(stream.fileno(), mode)
            # Do not silently add inherited attributes to the new inode.
            attributes = prior[2] if prior else {}
            if set(_attrs(stream.fileno())) - set(attributes):
                raise ValueError('Unexpected inherited pending metadata')
            for key, value in attributes.items():
                os.setxattr(stream.fileno(), key, value)
            stream.flush()
            os.fsync(stream.fileno())
        value = _read(fd, pending, EXPECTED[name])
        if (value[1].st_gid != group or stat.S_IMODE(value[1].st_mode) != mode or
                value[2] != attributes):
            raise ValueError('Prepared metadata differs')
        return pending, value
    except BaseException:
        os.unlink(pending, dir_fd=fd)
        raise


def install(candidate, stage, *, target_root=None):
    """The CLI uses a fixed live root; target_root is only for isolated tests."""
    root = Path(target_root) if target_root is not None else TARGET_DIR
    stage = Path(stage)
    candidate = Path(candidate)
    cfd, _ = _directory(candidate, private=True)
    try:
        if set(os.listdir(cfd)) != set(EXPECTED):
            raise ValueError('Exact four-file candidate required')
        incoming = {name: _read(cfd, name, EXPECTED[name])[0] for name in EXPECTED}
        _checked(incoming)
    finally:
        os.close(cfd)
    sfd, stage_info = _directory(stage, private=True)
    try:
        pfd, parent = _directory(root, private=False)
        try:
            if len({(stage_info.st_dev, stage_info.st_ino),
                    (parent.st_dev, parent.st_ino)}) != 2:
                raise ValueError('Separate receipt and target directories required')
            before = {name: _read(pfd, name, CORE.get(name),
                                 allow_absent=name in HELPERS) for name in EXPECTED}
            if any(before[name] is not None for name in HELPERS):
                raise ValueError('Refusing to overwrite an existing helper')
            files = build_release(before['companion.py'][0], before['server.py'][0],
                                  incoming['production_spoken.py'], incoming['spoken_client.py'])
            # mkdir is the one-shot fence. It is deliberately never removed.
            os.mkdir('live-before', 0o700, dir_fd=sfd)
            bfd = os.open('live-before', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=sfd)
            try:
                for name in CORE:
                    _write(bfd, name, before[name][0])
                _json(bfd, 'absent.json', list(HELPERS))
                os.fsync(bfd)
            finally:
                os.close(bfd)
            intent = {'schema': 1, 'target': str(root), 'files': dict(EXPECTED),
                      'before': {n: _record(v) for n, v in before.items()},
                      'publication_order': list(ORDER), 'services_restarted': 0}
            _json(sfd, 'intent.json', intent)
            os.fsync(sfd)
            pending = {}
            expected_metadata = {}
            try:
                for name in EXPECTED:
                    pending[name] = _prepared(pfd, name, files[name], before[name], parent)
                    expected_metadata[name] = pending[name][1]
                _unchanged(pfd, before)
                _same_directory(root, pfd, parent)
                _same_directory(stage, sfd, stage_info)
                for name in ORDER:
                    source, prepared = pending[name]
                    # Recheck each target just before its own publication too.
                    _unchanged(pfd, {name: before[name]})
                    _same_directory(root, pfd, parent)
                    value = _read(pfd, source, EXPECTED[name])
                    if _stamp(value[1]) != _stamp(prepared[1]) or value[2] != prepared[2]:
                        raise ValueError('Pending source changed')
                    if name in HELPERS:
                        os.link(source, name, src_dir_fd=pfd, dst_dir_fd=pfd, follow_symlinks=False)
                        os.unlink(source, dir_fd=pfd)
                    else:
                        os.replace(source, name, src_dir_fd=pfd, dst_dir_fd=pfd)
                    del pending[name]
                    os.fsync(pfd)
                    installed = _read(pfd, name, EXPECTED[name])
                    if (installed[1].st_uid != prepared[1].st_uid or
                            installed[1].st_gid != prepared[1].st_gid or
                            stat.S_IMODE(installed[1].st_mode) != stat.S_IMODE(prepared[1].st_mode) or
                            installed[2] != prepared[2]):
                        raise RuntimeError('Installed metadata differs; inspect retained intent')
                # Whole-composition verification precedes the applied receipt.
                for name in EXPECTED:
                    actual = _read(pfd, name, EXPECTED[name])
                    prepared = expected_metadata[name]
                    if (actual[1].st_uid != prepared[1].st_uid or
                            actual[1].st_gid != prepared[1].st_gid or
                            stat.S_IMODE(actual[1].st_mode) != stat.S_IMODE(prepared[1].st_mode) or
                            actual[2] != prepared[2]):
                        raise RuntimeError('Composition metadata drift; inspect retained intent')
                _same_directory(root, pfd, parent)
                _same_directory(stage, sfd, stage_info)
                _json(sfd, 'applied.json', dict(intent, installed_source=True, runtime_activated=False))
                os.fsync(sfd)
                return {'files': dict(EXPECTED), 'installed_source': True,
                        'runtime_activated': False, 'services_restarted': 0}
            finally:
                for source, _ in pending.values():
                    try:
                        os.unlink(source, dir_fd=pfd)
                    except FileNotFoundError:
                        pass
        finally:
            os.close(pfd)
    finally:
        os.close(sfd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', required=True, type=Path)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--apply-source-only', required=True, action='store_true')
    args = parser.parse_args()
    print(json.dumps(install(args.candidate, args.stage), sort_keys=True))


if __name__ == '__main__':
    main()
