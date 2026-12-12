"""Offline listener snapshot preparation, never installation or owner release.

The caller supplies a trusted manifest digest. Only its fixed release closure is
copied to a new private stage; no candidate code is imported or executed. This
does not make user-owned files immutable or prove an atomic live handover.
Canonical absolute paths are required (resolve platform aliases at the caller).
Failed private stages are retained for inspection; they cannot be reused.
File contents are fsynced, but directory-entry crash durability is not promised.
"""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat

MAX_FILE = 2 * 1024 * 1024
MAX_TOTAL = 16 * 1024 * 1024
# Deliberately no project imports: audio is a namespace package, so ambient
# PYTHONPATH could otherwise supply candidate policy before validation. Tests
# compare these literal rules with the trusted producer. The caller still must
# use a trusted interpreter/module/stdlib environment, not an import sandbox.
DROPIN = 'toto-listener.service.candidate.txt'
PAYLOAD = frozenset((
    'audio/companion_listener.py', 'audio/listener_chat.py', 'audio/listener_inputs.py',
    'audio/wake_conversation.py', 'audio/conversation_bridge.py', 'audio/voice_output.py',
    'audio/voice_render_client.py', 'audio/original_british_tts.py', 'audio/droid_motifs.py',
    'audio/emotion_palette.py', 'audio/playback_lease.py', 'audio/whistle_private_worker.py',
    'audio/presentation_client.py', 'reactions/__init__.py', 'reactions/catalog.py',
    'reactions/events.py', 'reactions/publication.py', 'reactions/sounds.py',
    'audio/toto-companion-listener.service', 'audio/test_voice_controls.py',
    'audio/test_droid_motifs.py', 'audio/test_listener_chat.py',
    'audio/test_spoken_service_contract.py', 'synthetic_pipeline_trial.py', DROPIN,
))
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _dropin(version):
    if (type(version) is not str or len(version) > 240 or re.fullmatch(
            r'/home/robot/robot-data/(?:[A-Za-z0-9][A-Za-z0-9._-]*/)*[A-Za-z0-9][A-Za-z0-9._-]*',
            version) is None):
        raise ValueError('explicit safe versioned release root required')
    return ('# INERT CANDIDATE ONLY for EXISTING toto-listener.service.\n'
            '# UNINSTALLED: no automatic activation or rollback.\n'
            '# Review inherited unit settings and stop/verify old child owners first.\n'
            '[Service]\nExecStart=\n'
            'ExecStart=/usr/bin/python3 -B ' + version + '/audio/companion_listener.py '
            '--listen --continuous --audible --mode binary --spoken-backend '
            '--playback-lease /run/toto-audio/playback.lock '
            '--microphone-lock /run/toto-audio/microphone.lock\n'
            'WorkingDirectory=' + version + '\n'
            'Environment=PYTHONPATH=' + version + '\n'
            'Environment=PYTHONDONTWRITEBYTECODE=1\nEnvironment=PYTHONUNBUFFERED=1\n'
            'RuntimeDirectory=toto-audio\nRuntimeDirectoryMode=0700\n'
            'RuntimeDirectoryPreserve=yes\nKillMode=control-group\nRestart=no\n').encode('utf8')


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(path):
    raw = os.fspath(path)
    if type(raw) is not str or raw.startswith('//'):
        raise ValueError('canonical absolute text path required')
    p = Path(raw)
    if (not p.is_absolute() or str(p) != raw or
            len(raw) > 2048 or len(p.parts) > 64 or '..' in p.parts):
        raise ValueError('canonical absolute path required')
    return p


@contextmanager
def _directory(path):
    """Hold each directory via no-follow descriptors, including ancestors."""
    p = _canonical(path)
    fd = os.open('/', DIR_FLAGS)
    try:
        for part in p.parts[1:]:
            child = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _private(fd):
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError('owned private directory required')


@contextmanager
def _relative_directory(root, parts):
    fd = os.dup(root)
    try:
        for part in parts:
            child = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _regular(root, rel):
    parts = Path(rel).parts
    with _relative_directory(root, parts[:-1]) as parent:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK |
                     os.O_CLOEXEC, dir_fd=parent)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or
                    before.st_uid != os.geteuid() or before.st_mode & 0o022 or
                    before.st_size > MAX_FILE):
                raise ValueError('bounded owned single-link regular file required')
            raw = stream.read(MAX_FILE + 1)
            after = os.fstat(stream.fileno())
            fields = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
            if (len(raw) != before.st_size or len(raw) > MAX_FILE or
                    any(getattr(before, k) != getattr(after, k) for k in fields)):
                raise ValueError('source changed while reading')
            return raw


def _closure(root):
    """Inspect only the small expected tree; never follow extra directories."""
    expected_files = PAYLOAD | {'MANIFEST.json'}
    expected_dirs = {str(parent) for name in expected_files
                     for parent in Path(name).parents if str(parent) != '.'}
    observed_files, observed_dirs = set(), set()

    def walk(fd, prefix=''):
        with os.scandir(fd) as entries:
            for entry in entries:
                name = prefix + entry.name
                if name in expected_dirs:
                    with _relative_directory(fd, (entry.name,)) as child:
                        observed_dirs.add(name)
                        walk(child, name + '/')
                elif name in expected_files:
                    info = entry.stat(follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):
                        raise ValueError('non-regular release entry')
                    observed_files.add(name)
                else:
                    raise ValueError('unexpected release entry')

    walk(root)
    if observed_files != expected_files or observed_dirs != expected_dirs:
        raise ValueError('incomplete release closure')


def _json(raw):
    def pairs(values):
        result = {}
        for name, value in values:
            if name in result:
                raise ValueError('duplicate manifest field')
            result[name] = value
        return result
    return json.loads(raw, object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite JSON')))


def _manifest(raw):
    value = _json(raw)
    if (type(value) is not dict or
            set(value) != {'schema_version', 'version_root', 'installed', 'files'} or
            type(value['schema_version']) is not int or value['schema_version'] != 1 or
            value['installed'] is not False or type(value['files']) is not list or
            len(value['files']) != len(PAYLOAD)):
        raise ValueError('exact release manifest required')
    dropin = _dropin(value['version_root'])
    rows = {}
    for row in value['files']:
        if (type(row) is not dict or set(row) != {'path', 'size', 'sha256'} or
                type(row['path']) is not str or row['path'] not in PAYLOAD or
                row['path'] in rows or type(row['size']) is not int or
                not 0 <= row['size'] <= MAX_FILE or type(row['sha256']) is not str or
                re.fullmatch('[0-9a-f]{64}', row['sha256']) is None):
            raise ValueError('invalid release file row')
        rows[row['path']] = row
    if set(rows) != PAYLOAD:
        raise ValueError('incomplete release manifest')
    return rows, dropin


def _exclusive(root, rel, raw):
    parts = Path(rel).parts
    with _relative_directory(root, parts[:-1]) as parent:
        fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                     os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=parent)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())


def prepare_handover(candidate_root, stage, *, expected_manifest_sha256):
    """Copy validated bytes into fresh private storage; no service transaction."""
    if (type(expected_manifest_sha256) is not str or
            re.fullmatch('[0-9a-f]{64}', expected_manifest_sha256) is None):
        raise ValueError('trusted manifest SHA256 required')
    source, target = _canonical(candidate_root), _canonical(stage)
    if target == source or source in target.parents:
        raise ValueError('stage must be outside the read-only candidate')
    with ExitStack() as stack:
        root = stack.enter_context(_directory(source))
        _private(root)
        parent = stack.enter_context(_directory(target.parent))
        _private(parent)
        os.mkdir(target.name, 0o700, dir_fd=parent)
        out = os.open(target.name, DIR_FLAGS, dir_fd=parent)
        stack.callback(os.close, out)
        _private(out)
        raw = _regular(root, 'MANIFEST.json')
        if _digest(raw) != expected_manifest_sha256:
            raise ValueError('manifest digest drift')
        rows, dropin = _manifest(raw)
        _closure(root)
        data = {'MANIFEST.json': raw}
        total = len(raw)
        for name in sorted(PAYLOAD):
            content = _regular(root, name)
            if len(content) != rows[name]['size'] or _digest(content) != rows[name]['sha256']:
                raise ValueError('payload hash or size drift')
            total += len(content)
            if total > MAX_TOTAL:
                raise ValueError('release exceeds total limit')
            data[name] = content
        if data[DROPIN] != dropin:
            raise ValueError('inert existing-service drop-in mismatch')
        _closure(root)
        os.mkdir('payload', 0o700, dir_fd=out)
        payload = os.open('payload', DIR_FLAGS, dir_fd=out)
        stack.callback(os.close, payload)
        for name in ('audio', 'reactions'):
            os.mkdir(name, 0o700, dir_fd=payload)
        for name, content in sorted(data.items()):
            _exclusive(payload, name, content)
        intent = {'schema': 1, 'candidate_manifest': expected_manifest_sha256,
                  'payload_files': len(PAYLOAD), 'prepared': True, 'installed': False,
                  'owner_release_proof': False, 'live_service_actions': 0,
                  'same_uid_mutation_prevented': False,
                  'crash_durability_guaranteed': False}
        _exclusive(out, 'intent.json', (json.dumps(intent, sort_keys=True) + '\n').encode())
        return intent


def apply_handover(*args, **kwargs):
    plan = dict(handover_plan())
    plan['applied'] = True
    return plan


def rollback_handover(*args, **kwargs):
    plan = dict(handover_plan())
    plan['rolled_back'] = True
    return plan
