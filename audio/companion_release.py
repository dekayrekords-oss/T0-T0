"""Offline source snapshot, NOT an installer, owner proof or readiness gate.

Reads named entry points, statically resolvable local imports and fixed web/worker
files. Never imports candidate code, reads credentials, starts processes, contacts
services or extracts archives. Dynamic dependencies are not certified. Observed
bytes are not an atomic checkout or protection from a malicious same-UID writer.
"""
from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile

# Claude's original embedded animation JS is about 2.3 MB; preserve it verbatim.
MAX_FILE, MAX_FILES, MAX_TOTAL = 4 * 1024 * 1024, 256, 16 * 1024 * 1024
ROOTS = ("dashboard/spoken_backend.py", "dashboard/server.py",
         "dashboard/companion.py", "audio/companion_listener.py")
WORKERS = ("audio/original_british_tts.py", "audio/whistle_private_worker.py")
STATIC = tuple("dashboard/" + name for name in (
    "index.html", "test-camera.html", "test-camera.js", "test-camera.css",
    "companion.js", "identity-profiles.js", "curiosity.js", "phone-link.js", "binary_voice.js",
    "companion.css", "character.css", "app.js", "style.css", "mapping.js",
    "manual_drive.js", "manual_drive.css"))
LOCAL_PACKAGES = frozenset(("dashboard", "audio", "reactions"))
ROOT_MODULES = frozenset(("stop_channel",))
# No find_spec/importlib calls: discovery must not import parent packages.
EXTERNAL = frozenset(("cv2", "numpy", "rclpy", "sensor_msgs", "nav_msgs",
                      "std_msgs", "cv_bridge", "PIL", "needle", "piper", "onnxruntime"))
STDLIB = frozenset((
    "__future__", "argparse", "array", "base64", "collections", "contextlib",
    "copy", "dataclasses", "errno", "fcntl", "functools", "hashlib", "hmac", "http",
    "io", "ipaddress", "json", "math", "os", "pathlib", "re", "secrets",
    "select", "selectors", "signal", "socket", "ssl", "stat", "struct", "subprocess",
    "sys", "tempfile", "threading", "time", "types", "typing", "urllib",
    "uuid", "warnings", "wave"))
PREREQS = (
    ("lion", "/etc/toto-spoken/cert.pem"),
    ("lion", "/etc/toto-spoken/server.key"),
    ("lion", "/etc/toto-spoken/token"),
    ("toto", "/home/robot/robot-data/spoken-gateway/client.json"),
    ("toto", "/home/robot/robot-data/dashboard-secrets/cert.pem"),
    ("toto", "/home/robot/robot-data/dashboard-secrets/password"),
    ("toto", "/home/robot/robot-data/llm-bench/speech-venv/bin/python"),
    ("toto", "/home/robot/robot-data/cactus/venv/bin/python"),
    ("toto", "/home/robot/robot-data/cactus/artifacts/whistle.cact"),
    ("toto", "/home/robot/robot-data/cactus/libneedle3.so"),
    ("toto", "/home/robot/robot-data/toto-voice/british-v1/voice/en_GB-northern_english_male-medium.onnx"),
    ("toto", "/home/robot/robot-data/toto-voice/british-v1/voice/en_GB-northern_english_male-medium.onnx.json"),
    ("toto", "/run/toto-audio/playback.lock"),
    ("toto", "/run/toto-audio/microphone.lock"))
RUNTIME_PREREQS = (
    ("lion", "service_endpoint", "http://127.0.0.1:11434"),
    ("lion", "ollama_model", "qwen3:8b"),
    ("toto", "authenticated_tls_endpoint", "https://127.0.0.1:8443"),
    ("toto", "authenticated_tls_endpoint", "https://192.0.2.18:8446"),
    ("toto", "command_in_runtime_PATH", "arecord"),
    ("toto", "command_in_runtime_PATH", "aplay"),
    ("toto", "alsa_capture_and_playback_device", "plughw:CARD=M1A,DEV=0"))
GENERATED = ("gateway.service.candidate.txt", "listener.service.candidate.txt",
             "dashboard-deployment.candidate.json")
GATES = dict.fromkeys(("semantic_quality", "acoustic", "ownership", "rollback",
                      "dashboard_deployment", "physical_acceptance"), "unaccepted")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


def _json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result
    def constant(_):
        raise ValueError("nonfinite JSON")
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except (RecursionError, UnicodeError) as exc:
        raise ValueError("invalid manifest JSON") from exc


def _parts(rel):
    if (type(rel) is not str or not rel or len(rel) > 240 or
            not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", rel) or
            any(p in (".", "..") for p in rel.split("/"))):
        raise ValueError("unsafe relative path")
    return rel.split("/")


def _open_dir(path):
    path = Path(path).absolute()
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            if part in (".", ".."):
                raise ValueError("noncanonical directory path")
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_at(root, rel, *, private=False, optional=False):
    parts, parent, leaf = _parts(rel), os.dup(root), None
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        before = os.fstat(leaf)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or
                not 0 <= before.st_size <= MAX_FILE or before.st_uid not in (0, os.getuid()) or
                (private and (before.st_uid != os.getuid() or stat.S_IMODE(before.st_mode) != 0o600))):
            raise ValueError("bounded owned single-link regular file required")
        chunks, count = [], 0
        while count <= MAX_FILE:
            block = os.read(leaf, min(65536, MAX_FILE + 1 - count))
            if not block:
                break
            chunks.append(block)
            count += len(block)
        after = os.fstat(leaf)
        fields = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid", "st_nlink",
                  "st_size", "st_mtime_ns", "st_ctime_ns")
        if (count != before.st_size or count > MAX_FILE or
                any(getattr(before, k) != getattr(after, k) for k in fields)):
            raise ValueError("source changed during read")
        return b"".join(chunks)
    except FileNotFoundError:
        if optional:
            return None
        raise ValueError("required source missing: " + rel) from None
    except OSError as exc:
        raise ValueError("unsafe or unavailable source: " + rel) from exc
    finally:
        if leaf is not None:
            os.close(leaf)
        os.close(parent)


def _snapshot(root):
    """One byte observation per selected file; no worktree-wide enumeration."""
    payload, external, scanned = {}, set(), set()
    todo, total = list(ROOTS + WORKERS + STATIC), 0

    def remember(rel, raw):
        nonlocal total
        if rel not in payload:
            total += len(raw)
            if len(payload) >= MAX_FILES or total > MAX_TOTAL:
                raise ValueError("source closure exceeds bounds")
            payload[rel] = raw
            if rel.endswith(".py"):
                todo.append(rel)

    def module_path(name, source, *, relative=False, required=True):
        segments = name.split(".") if name else []
        bases = ([""] if relative or (segments and segments[0] in LOCAL_PACKAGES)
                 else [str(PurePosixPath(source).parent), ""])
        for base in bases:
            stem = "/".join(([base] if base and base != "." else []) + segments)
            if not stem:
                continue
            for rel in (stem + ".py", stem + "/__init__.py"):
                if rel.split("/")[0] not in LOCAL_PACKAGES and rel != "stop_channel.py":
                    continue
                raw = payload.get(rel)
                if raw is None:
                    raw = _read_at(root, rel, optional=True)
                if raw is not None:
                    remember(rel, raw)
                    for index in range(1, len(rel.split("/"))):
                        init = "/".join(rel.split("/")[:index]) + "/__init__.py"
                        value = payload.get(init)
                        if value is None:
                            value = _read_at(root, init, optional=True)
                        if value is not None:
                            remember(init, value)
                    return True
        if name in LOCAL_PACKAGES:  # Deliberate namespace packages.
            return True
        if required:
            top = segments[0] if segments else ""
            if relative or top in LOCAL_PACKAGES or top in ROOT_MODULES:
                raise ValueError("unresolved local import: " + name)
            if top not in STDLIB and top not in EXTERNAL:
                raise ValueError("unreviewed external or missing local import: " + name + " (from " + source + ")")
            external.add((source, name))
        return False

    while todo:
        rel = todo.pop()
        if rel not in payload:
            remember(rel, _read_at(root, rel))
        if not rel.endswith(".py") or rel in scanned:
            continue
        scanned.add(rel)
        compile(payload[rel], rel, "exec", dont_inherit=True)
        tree = ast.parse(payload[rel], filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    module_path(alias.name, rel)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parts = list(PurePosixPath(rel).parent.parts)
                    if node.level > len(parts):
                        raise ValueError("relative import escapes package")
                    name = ".".join(parts[:len(parts) - node.level + 1] + ([node.module] if node.module else []))
                    module_path(name, rel, relative=True)
                else:
                    name = node.module or ""
                    module_path(name, rel)
                for alias in node.names:
                    if alias.name != "*":
                        module_path(name + "." + alias.name, rel, required=(name in LOCAL_PACKAGES))
    _audit_assets(payload["dashboard/server.py"])
    return payload, [{"source": p, "module": m} for p, m in sorted(external)]


def _audit_assets(raw):
    """Reject server route drift instead of silently dropping a new web file."""
    names = set()
    for node in ast.walk(ast.parse(raw)):
        if not isinstance(node, ast.Assign):
            continue
        if any(isinstance(t, ast.Name) and t.id == "assets" for t in node.targets):
            try:
                values = ast.literal_eval(node.value).values()
            except (ValueError, AttributeError, TypeError) as exc:
                raise ValueError("asset map needs explicit static review") from exc
        elif any(isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                 and t.value.id == "assets" for t in node.targets):
            values = [ast.literal_eval(node.value)]
        else:
            continue
        for value in values:
            if (type(value) is not tuple or len(value) != 2 or
                    type(value[0]) is not str or "/" in value[0]):
                raise ValueError("invalid static asset mapping")
            names.add("dashboard/" + value[0])
    if names != set(STATIC):
        raise ValueError("fixed static asset inventory needs review")


def _version_root(value, prefix):
    if (type(value) is not str or len(value) > 200 or not value.startswith(prefix) or
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*", value[len(prefix):]) or
            any(p in (".", "..") for p in value.split("/"))):
        raise ValueError("explicit safe versioned root required")
    return value


def _templates(version_root, gateway_root):
    _version_root(version_root, "/home/robot/robot-data/")
    _version_root(gateway_root, "/usr/local/lib/toto-spoken/releases/")
    gateway = ("# INERT, UNINSTALLED composite candidate for Lion; no preparation.\n"
        "[Unit]\nDescription=Toto spoken text gateway candidate\nWants=network-online.target\nAfter=network-online.target\n"
        "[Service]\nType=simple\nUser=meow\nGroup=meow\nWorkingDirectory=" + gateway_root + "\n"
        "ExecStart=/usr/bin/python3 -B " + gateway_root + "/dashboard/spoken_backend.py --serve "
        "--bind 192.0.2.18 --port 8446 --cert /etc/toto-spoken/cert.pem "
        "--key /etc/toto-spoken/server.key --token-file /etc/toto-spoken/token\n"
        "Restart=no\nNoNewPrivileges=yes\nPrivateTmp=yes\nProtectSystem=strict\nProtectHome=yes\n"
        "ReadOnlyPaths=" + gateway_root + "\nReadWritePaths=\nPrivateDevices=yes\nRestrictSUIDSGID=yes\n"
        "LockPersonality=yes\nCapabilityBoundingSet=\nUMask=0077\n")
    listener = ("# INERT, UNINSTALLED drop-in for EXISTING toto-listener.service.\n"
        "# Inherited settings and all old child owners require separate acceptance.\n"
        "[Service]\nExecStart=\nExecStart=/usr/bin/python3 -B " + version_root + "/audio/companion_listener.py "
        "--listen --continuous --audible --mode binary --spoken-backend "
        "--playback-lease /run/toto-audio/playback.lock --microphone-lock /run/toto-audio/microphone.lock\n"
        "WorkingDirectory=" + version_root + "\nEnvironment=PYTHONPATH=" + version_root + "\n"
        "Environment=PYTHONDONTWRITEBYTECODE=1\nEnvironment=PYTHONUNBUFFERED=1\n"
        "RuntimeDirectory=toto-audio\nRuntimeDirectoryMode=0700\nRuntimeDirectoryPreserve=yes\n"
        "KillMode=control-group\nRestart=no\n")
    descriptor = {"service": "toto-dashboard.service", "source": "dashboard/server.py",
                  "activation_implemented": False, "installed": False,
                  "container_mounts_environment_credentials": "unknown",
                  "existing_control_owners": "unknown", "restart_authorized_by_snapshot": False}
    return dict(zip(GENERATED, (gateway.encode(), listener.encode(), _canonical(descriptor) + b"\n")))


def _manifest(payload, external, version_root, gateway_root):
    value = {"schema_version": 1, "kind": "toto-companion-source-snapshot",
        "installed": False, "install_ready": False, "version_root": version_root,
        "gateway_root": gateway_root, "entry_points": list(ROOTS),
        "files": [{"path": p, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                  for p, data in sorted(payload.items())], "imports_not_bundled": external,
        "prerequisites": [{"host": h, "path": p, "status": "unknown", "accepted": False}
                          for h, p in PREREQS],
        "runtime_prerequisites": [{"host": h, "kind": k, "target": t,
                                   "status": "unknown", "accepted": False}
                                  for h, k, t in RUNTIME_PREREQS],
        "prerequisite_inventory_complete": False, "gates": dict(GATES),
        "dynamic_dependency_completeness": False, "atomic_source_snapshot": False,
        "signed_or_authenticated_release": False}
    value["release_id"] = hashlib.sha256(_canonical(value)).hexdigest()
    return value


def _write_at(root, rel, raw):
    parts, parent, leaf = _parts(rel), os.dup(root), None
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, 0o700, dir_fd=parent)
            except FileExistsError:
                pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        leaf = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        with os.fdopen(leaf, "wb") as stream:
            leaf = None
            stream.write(raw)
    finally:
        if leaf is not None:
            os.close(leaf)
        os.close(parent)


def build_release(repo_root, output_dir, *, version_root, gateway_root):
    templates = _templates(version_root, gateway_root)
    source = _open_dir(repo_root)
    try:
        payload, external = _snapshot(source)
        for rel, raw in payload.items():
            if _read_at(source, rel) != raw:
                raise ValueError("source drift after snapshot")
    finally:
        os.close(source)
    payload.update(templates)
    manifest = _manifest(payload, external, version_root, gateway_root)
    payload["MANIFEST.json"] = _canonical(manifest) + b"\n"
    out, target, tree = Path(output_dir).absolute(), None, None
    parent = _open_dir(out.parent)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("output parent must be owned private directory")
        _parts(out.name)
        os.mkdir(out.name, 0o700, dir_fd=parent)
        target = os.open(out.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        os.mkdir("release", 0o700, dir_fd=target)
        tree = os.open("release", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=target)
        for rel, raw in sorted(payload.items()):
            _write_at(tree, rel, raw)
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, filename="", mode="wb", mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                for rel, raw in sorted(payload.items()):
                    entry = tarfile.TarInfo("release/" + rel)
                    entry.size, entry.mode, entry.mtime = len(raw), 0o600, 0
                    entry.uid = entry.gid = 0
                    entry.uname = entry.gname = ""
                    tar.addfile(entry, io.BytesIO(raw))
        archive = buf.getvalue()
        _write_at(target, "toto-companion-candidate.tar.gz", archive)
    finally:
        if tree is not None:
            os.close(tree)
        if target is not None:
            os.close(target)
        os.close(parent)
    return {"release_id": manifest["release_id"], "files": manifest["files"],
            "archive": str(out / "toto-companion-candidate.tar.gz"),
            "archive_sha256": hashlib.sha256(archive).hexdigest(), "installed": False, "install_ready": False}


def _inventory(root):
    files, dirs = set(), set()
    def walk(fd, prefix=""):
        names = os.listdir(fd)
        if len(names) > MAX_FILES or len(files) + len(dirs) + len(names) > MAX_FILES * 2:
            raise ValueError("release inventory exceeds bound")
        for name in names:
            rel = prefix + name
            _parts(rel)
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if info.st_uid != os.getuid():
                raise ValueError("release entries must be same-uid")
            if stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700:
                dirs.add(rel)
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    walk(child, rel + "/")
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1:
                files.add(rel)
            else:
                raise ValueError("unsafe release entry")
    walk(root)
    return files, dirs


def preflight_release(tree):
    root = _open_dir(tree)
    try:
        info = os.fstat(root)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("private owned release tree required")
        manifest = _json(_read_at(root, "MANIFEST.json", private=True))
        if type(manifest) is not dict:
            raise ValueError("manifest object required")
        templates = _templates(manifest.get("version_root"), manifest.get("gateway_root"))
        payload, external = _snapshot(root)
        payload.update(templates)
        expected = _manifest(payload, external, manifest["version_root"], manifest["gateway_root"])
        if _canonical(manifest) != _canonical(expected):
            raise ValueError("manifest schema, inventory, gates or identity drift")
        files, dirs = _inventory(root)
        expected_dirs = {str(parent) for rel in payload for parent in PurePosixPath(rel).parents if str(parent) != "."}
        if files != set(payload) | {"MANIFEST.json"} or dirs != expected_dirs:
            raise ValueError("extra or missing release entries")
        for rel, raw in payload.items():
            if _read_at(root, rel, private=True) != raw:
                raise ValueError("payload or inert template drift")
        return expected
    finally:
        os.close(root)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("repo_root")
    build.add_argument("output_dir")
    build.add_argument("--version-root", required=True)
    build.add_argument("--gateway-root", required=True)
    check = sub.add_parser("preflight")
    check.add_argument("tree")
    args = parser.parse_args(argv)
    value = (preflight_release(args.tree) if args.command == "preflight" else
             build_release(args.repo_root, args.output_dir, version_root=args.version_root,
                           gateway_root=args.gateway_root))
    print(json.dumps(value, sort_keys=True))


if __name__ == "__main__":
    main()
