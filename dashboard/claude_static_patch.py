"""Prepare/apply the narrowly scoped, restart-free Claude dashboard artwork patch.

Preparation uses the captured LIVE before-image, never a whole local dashboard.
Application accepts only the three static assets below and refuses drift/symlinks.
No service, control, credential, sensor or audio operations exist in this module.
Stages are single-attempt: a preparation failure retains its before-image/fence.
Recheck unchanged live hashes and create a fresh stage to retry; never delete the
backup fence to force reapplication. Atomic per file, not power-loss transactional.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

NAMES = ("character.css", "companion.js", "index.html")
BEGIN = "/* BEGIN GENERATED CLAUDE EYE */"
END = "/* END GENERATED CLAUDE EYE */"
HTML_EDITS = (
    ('<title>Lumen · Toto companion</title>', '<title>Toto companion · Claude animations</title>'),
    ('aria-label="Lumen companion"', 'aria-label="Toto companion"'),
    ('<div id="lumen-face" class="face" role="img" aria-label="Animated Lumen-inspired face"><div class="eyes"><i></i><i></i></div><div class="mouth"></div></div><h2>Lumen</h2>',
     '<div id="lumen-face" class="face" role="img" aria-label="Claude’s original Toto eye animation"></div><h2>Toto</h2>'),
    ('>Face mode</button>', '>Animation mode</button>'),
    ('Browser face prototype · Meowmba app unchanged', 'Claude’s original body-eye artwork · Expression only'),
    ('Talk to Lumen', 'Talk to Toto'),
    ("Hey Lumen, let's hang out.", "Hey Toto, let's hang out."),
    ('you approve Lumen remembering', 'you approve Toto remembering'),
)
JS_EDITS = (("`Lumen face: ${moodNames[mood]}", "`Toto · Claude’s eye animation: ${moodNames[mood]}"),
            ("active?'Back to dashboard':'Face mode'", "active?'Back to dashboard':'Animation mode'"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def edit_once(text, edits):
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError("before-image does not match exact expected visual fragment")
        text = text.replace(old, new, 1)
    return text


def bundle(core, generated):
    if BEGIN in core or END in core:
        if core.count(BEGIN) != 1 or core.count(END) != 1 or not core.rstrip().endswith(END):
            raise ValueError("invalid generated-block boundary")
        core = core[:core.index(BEGIN)].rstrip() + "\n"
    return core.rstrip() + "\n" + BEGIN + "\n" + generated.rstrip() + "\n" + END + "\n"


def prepare(before: Path, destination: Path, css: Path, generated_js: Path):
    if destination.exists():
        raise ValueError("destination must be new")
    old = {name: (before / name).read_bytes() for name in NAMES}
    new = {"character.css": css.read_bytes(),
           "index.html": edit_once(old['index.html'].decode(), HTML_EDITS).encode(),
           "companion.js": bundle(edit_once(old['companion.js'].decode(), JS_EDITS), generated_js.read_text()).encode()}
    if any(not 0 < len(data) <= 3 * 1024 * 1024 for data in new.values()):
        raise ValueError("static payload size outside bound")
    manifest = {name: {"before": digest(old[name]), "after": digest(new[name])} for name in NAMES}
    destination.mkdir(mode=0o700)
    for name in NAMES:
        (destination / name).write_bytes(new[name])
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def apply(stage: Path, live: Path):
    if stage.is_symlink() or live.is_symlink() or stage.resolve() == live.resolve():
        raise ValueError("separate real stage/live directories required")
    manifest = json.loads((stage / 'manifest.json').read_text())
    if set(manifest) != set(NAMES):
        raise ValueError("unexpected target inventory")
    old, new, metadata = {}, {}, {}
    for name in NAMES:
        target, source = live / name, stage / name
        if target.is_symlink() or source.is_symlink():
            raise ValueError("symlink target/source rejected")
        info = target.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("target must be an owned regular file")
        old[name], new[name] = target.read_bytes(), source.read_bytes()
        # Production target is Linux. Some macOS test runtimes omit xattr APIs.
        attributes = ({key: os.getxattr(target, key) for key in os.listxattr(target)}
                      if hasattr(os, 'listxattr') else {})
        metadata[name] = (stat.S_IMODE(info.st_mode), info.st_gid, attributes)
        if not 0 < len(new[name]) <= 3 * 1024 * 1024:
            raise ValueError("invalid payload size")
        if digest(old[name]) != manifest[name]['before'] or digest(new[name]) != manifest[name]['after']:
            raise ValueError("live drift or stage digest mismatch; nothing applied")
    backup = stage / 'live-before'
    backup.mkdir(mode=0o700)  # Existing backup forbids accidental second apply.
    temporary, installed = {}, []

    def prepared_file(name, data):
        fd, path = tempfile.mkstemp(prefix='.claude-static-', dir=live)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                mode, gid, attributes = metadata[name]
                os.fchown(stream.fileno(), -1, gid)
                os.fchmod(stream.fileno(), mode)
                for key, value in attributes.items():
                    os.setxattr(path, key, value)
                stream.flush(); os.fsync(stream.fileno())
            return Path(path)
        except BaseException:
            Path(path).unlink(missing_ok=True)
            raise

    try:
        for name in NAMES:
            (backup / name).write_bytes(old[name])
            temporary[name] = prepared_file(name, new[name])
        # Recheck the entire before-image after preparation, before the first write.
        for name in NAMES:
            if (live / name).is_symlink() or (live / name).read_bytes() != old[name]:
                raise ValueError("live changed during preparation; nothing applied")
        # Atomic per file, not a multi-file transaction. CSS first hides obsolete
        # geometry; then the bundled installer; HTML last removes old children.
        for name in NAMES:
            if (live / name).is_symlink() or (live / name).read_bytes() != old[name]:
                raise ValueError("concurrent live edit; stopped without overwriting that file")
            os.replace(temporary[name], live / name)
            temporary.pop(name)
            installed.append(name)
        return {name: digest((live / name).read_bytes()) for name in NAMES}
    except BaseException as error:
        if not installed:
            raise
        restored, recovery_blocked = [], []
        for name in reversed(installed):
            path = None
            try:
                # Never undo somebody else's concurrent edit during recovery.
                if (live / name).is_symlink() or digest((live / name).read_bytes()) != manifest[name]['after']:
                    recovery_blocked.append(name); continue
                path = prepared_file(name, old[name])
                os.replace(path, live / name)
                restored.append(name)
            except BaseException:
                recovery_blocked.append(name)
            finally:
                if path is not None: path.unlink(missing_ok=True)
        raise RuntimeError('static patch failed; restored=' + ','.join(restored) +
                           '; recovery_blocked=' + ','.join(recovery_blocked) +
                           '; before-image retained in stage/live-before') from error
    finally:
        for path in temporary.values():
            path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('prepare')
    for name in ('before', 'destination', 'css', 'generated-js'):
        p.add_argument('--' + name, type=Path, required=True)
    p = commands.add_parser('apply')
    p.add_argument('--stage', type=Path, required=True)
    p.add_argument('--live', type=Path, required=True)
    args = vars(parser.parse_args()); command = args.pop('command')
    result = prepare(**args) if command == 'prepare' else apply(**args)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
