"""Read-only APK asset identity check, not installation or runtime acceptance.

Compare all packaged Claude strips with the repository's approved export
manifest and pinned, unchanged display renderer. Never extract or execute an APK.
This proves packaged byte identity, not what arbitrary DEX code will display.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reactions.catalog import all_reactions

RENDERER_SHA256 = '65e0845b41eaac459a8896fd1dd4270956652b504962a32a51bdf9b9f4759cd0'
PREFIX = 'assets/claude-eye/'
MAX_APK = 128 * 1024 * 1024
MAX_MANIFEST = 65536
MAX_SPRITE = 1024 * 1024


def _read_regular(path, limit):
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('bounded regular file required')
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('file exceeds limit')
        return raw


def _json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate manifest field')
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite JSON')))


def _reference(root):
    renderer = _read_regular(root / 'display/eye.py', 1024 * 1024)
    if hashlib.sha256(renderer).hexdigest() != RENDERER_SHA256:
        raise ValueError('approved renderer identity changed')
    manifest_raw = _read_regular(
        root / 'android-companion/app/src/main/assets/claude-eye/manifest.json', MAX_MANIFEST)
    manifest = _json(manifest_raw)
    fixed = dict(schema_version=1, renderer='display/eye.py', source_sha256=RENDERER_SHA256,
                 original_animation_count=45, reaction_count=300, frame_count=13,
                 frame_width=240, frame_height=240, actuator_authority=False)
    if (type(manifest) is not dict or set(manifest) != set(fixed) | {'files'} or
            any(type(manifest[key]) is not type(value) or manifest[key] != value
                for key, value in fixed.items())):
        raise ValueError('invalid approved artwork provenance')
    files = manifest['files']
    expected = {row['id'] + '.png' for row in all_reactions()}
    if (len(expected) != 300 or type(files) is not dict or set(files) != expected or
            any(type(digest) is not str or not re.fullmatch('[0-9a-f]{64}', digest)
                for digest in files.values())):
        raise ValueError('invalid approved sprite inventory')
    return manifest, manifest_raw


def verify(apk, *, reference_root=ROOT):
    """Read a bounded archive once; never use its manifest as its own trust root."""
    reference, reference_raw = _reference(Path(reference_root))
    raw = _read_regular(apk, MAX_APK)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        # ZipInfo.filename is already NUL-truncated (and on some hosts path-
        # normalized). orig_filename preserves the decoded central-directory
        # name. Never let that lossy view certify an Android asset path.
        if any(entry.orig_filename != entry.filename for entry in entries):
            raise ValueError('normalized or truncated APK member name')
        names = [entry.filename for entry in entries]
        if (len(entries) > 10000 or len(names) != len(set(names)) or
                sum(entry.file_size for entry in entries) > 256 * 1024 * 1024):
            raise ValueError('invalid or unbounded APK inventory')
        expected = {PREFIX + name for name in reference['files']} | {PREFIX + 'manifest.json'}
        actual = {name for name in names if name == PREFIX[:-1] or name.startswith(PREFIX)}
        if actual != expected:
            raise ValueError('APK Claude sprite inventory differs')
        for entry in entries:
            name = entry.filename
            parts = PurePosixPath(name).parts
            if (not name or '\\' in name or name.startswith('/') or
                    '..' in parts or '.' in name.split('/') or
                    any(ord(char) < 32 for char in name)):
                raise ValueError('unsafe APK member name')
            if not name.startswith(PREFIX):
                continue
            mode = (entry.external_attr >> 16) & 0xffff
            limit = MAX_MANIFEST if name == PREFIX + 'manifest.json' else MAX_SPRITE
            if (entry.is_dir() or stat.S_ISLNK(mode) or entry.flag_bits & 1 or
                    entry.file_size > limit or entry.compress_type not in
                    (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError('invalid bounded artwork member')
            # ZipFile also compares each local-header name to orig_filename;
            # a central/local disagreement must fail before bytes are trusted.
            with archive.open(entry) as stream:
                content = stream.read(limit + 1)
            if len(content) != entry.file_size or len(content) > limit:
                raise ValueError('artwork member size mismatch')
            if name == PREFIX + 'manifest.json':
                candidate = _json(content)
                # Exact bytes also distinguish True from 1 and do not silently
                # approve a reformatted/reordered manifest as byte-identical.
                if content != reference_raw or candidate != reference:
                    raise ValueError('APK artwork provenance differs')
            elif hashlib.sha256(content).hexdigest() != reference['files'][name[len(PREFIX):]]:
                raise ValueError('APK sprite bytes differ from approved Claude artwork')
    return dict(artwork_verified=True, verified_sprites=300, original_animation_states=45,
                renderer_sha256=RENDERER_SHA256, apk_sha256=hashlib.sha256(raw).hexdigest(),
                reference_manifest_sha256=hashlib.sha256(reference_raw).hexdigest(),
                installation_performed=False, runtime_or_physical_acceptance=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('apk', type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.apk)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, RuntimeError):
        parser.exit(1, 'APK artwork verification failed; no installation performed.\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
