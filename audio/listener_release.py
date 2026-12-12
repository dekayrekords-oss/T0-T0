"""Freeze an explicit listener candidate; no installer or activation authority.

Only the fixed source closure and one caller-selected fixture are read. Failed
builds remain in their fresh private directory for inspection; nothing is
recursively deleted. This is a source snapshot, not a filesystem transaction.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tarfile

RUNTIME = (
    "audio/companion_listener.py", "audio/listener_chat.py", "audio/listener_inputs.py",
    "audio/wake_conversation.py", "audio/conversation_bridge.py", "audio/voice_output.py",
    "audio/voice_render_client.py", "audio/original_british_tts.py", "audio/droid_motifs.py",
    "audio/emotion_palette.py", "audio/playback_lease.py", "audio/whistle_private_worker.py",
    "audio/presentation_client.py",
    "reactions/__init__.py", "reactions/catalog.py", "reactions/events.py",
    "reactions/publication.py", "reactions/sounds.py",
    "audio/toto-companion-listener.service",
)
TESTS = ("audio/test_voice_controls.py", "audio/test_droid_motifs.py",
         "audio/test_listener_chat.py", "audio/test_spoken_service_contract.py")
TRIAL = "synthetic_pipeline_trial.py"
MAX_FILE = 2 * 1024 * 1024
DROPIN = 'toto-listener.service.candidate.txt'


def handover_text(version_root):
    if (not isinstance(version_root, str) or len(version_root) > 240 or
            not re.fullmatch(r'/home/robot/robot-data/(?:[A-Za-z0-9][A-Za-z0-9._-]*/)*[A-Za-z0-9][A-Za-z0-9._-]*', version_root)):
        raise ValueError('explicit safe versioned release root required')
    return ('# INERT CANDIDATE ONLY for EXISTING toto-listener.service.\n'
            '# UNINSTALLED: no automatic activation or rollback.\n'
            '# Review inherited unit settings and stop/verify old child owners first.\n'
            '[Service]\nExecStart=\n'
            'ExecStart=/usr/bin/python3 -B ' + version_root + '/audio/companion_listener.py '
            '--listen --continuous --audible --mode binary --spoken-backend '
            '--playback-lease /run/toto-audio/playback.lock '
            '--microphone-lock /run/toto-audio/microphone.lock\n'
            'WorkingDirectory=' + version_root + '\n'
            'Environment=PYTHONPATH=' + version_root + '\n'
            'Environment=PYTHONDONTWRITEBYTECODE=1\nEnvironment=PYTHONUNBUFFERED=1\n'
            'RuntimeDirectory=toto-audio\nRuntimeDirectoryMode=0700\n'
            'RuntimeDirectoryPreserve=yes\nKillMode=control-group\nRestart=no\n')


def _read_source(path):
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or
                before.st_size > MAX_FILE):
            raise ValueError('source must be a bounded single-link regular file')
        data = stream.read(MAX_FILE + 1)
        after = os.fstat(stream.fileno())
        fields = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
        if (len(data) != before.st_size or len(data) > MAX_FILE or
                any(getattr(before, k) != getattr(after, k) for k in fields)):
            raise ValueError('source changed during snapshot')
        return data


def build_release(repo_root, output_dir, *, fixture_source, version_root):
    dropin = handover_text(version_root).encode('utf-8')
    repo = Path(repo_root).resolve()
    out = Path(output_dir).absolute()
    # mkdir is the exclusive fence, including dangling symlinks. Parent must exist.
    out.mkdir(mode=0o700)
    root = out / 'release'
    root.mkdir(mode=0o700)
    payload = {rel: _read_source(repo / rel) for rel in RUNTIME + TESTS}
    payload[TRIAL] = _read_source(Path(fixture_source))
    payload[DROPIN] = dropin
    manifest = [{'path': rel, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                for rel, data in sorted(payload.items())]
    payload['MANIFEST.json'] = (json.dumps({'schema_version': 1, 'version_root': version_root,
        'installed': False, 'files': manifest}, sort_keys=True, indent=2) + '\n').encode('utf-8')
    for rel, data in sorted(payload.items()):
        target = root / rel
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(data)
        target.chmod(0o600)
    archive = out / 'listener-candidate.tar.gz'
    with archive.open('xb') as raw:
        with gzip.GzipFile(fileobj=raw, filename='', mode='wb', mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode='w', format=tarfile.USTAR_FORMAT) as tar:
                for rel, data in sorted(payload.items()):
                    info = tarfile.TarInfo('release/' + rel)
                    info.size, info.mode, info.mtime = len(data), 0o600, 0
                    info.uid = info.gid = 0
                    info.uname = info.gname = ''
                    tar.addfile(info, io.BytesIO(data))
    archive.chmod(0o600)
    return {'archive': str(archive), 'files': manifest, 'size': archive.stat().st_size,
            'archive_sha256': hashlib.sha256(archive.read_bytes()).hexdigest()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo_root')
    parser.add_argument('output_dir')
    parser.add_argument('--fixture-source', required=True)
    parser.add_argument('--version-root', required=True)
    args = parser.parse_args(argv)
    result = build_release(args.repo_root, args.output_dir, fixture_source=args.fixture_source,
                           version_root=args.version_root)
    print(json.dumps({key: result[key] for key in ('archive', 'size', 'archive_sha256')}, sort_keys=True))


if __name__ == '__main__':
    main()
