"""Deterministic, source-only preflight for the managed Lion spoken gateway.

This module never creates credentials, contacts Lion, starts systemd, or talks to
Ollama.  It validates a small release tree before a separately reviewed install.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat


ROOT = Path("/usr/local/lib/toto-spoken")
SOURCE = ROOT / "spoken_backend.py"
UNIT = Path("/etc/systemd/system/toto-spoken-gateway.service")
CERT = Path("/etc/toto-spoken/cert.pem")
KEY = Path("/etc/toto-spoken/server.key")
TOKEN = Path("/etc/toto-spoken/token")
BIND = "192.0.2.18"
PORT = 8446
MODEL = "qwen3:8b"
# Historical reviewed candidate, independent of the evolving working backend.
# A new candidate needs its own reviewed release; never auto-update this pin.
FROZEN_BACKEND_SHA256 = "50675d930203919797fe5d6147b88117833cdbeddda5e734e5510fa4457ae650"

UNIT_TEXT = f"""[Unit]
Description=Toto spoken text gateway (Lion-owned, explicit preparation only)
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=meow
Group=meow
WorkingDirectory={ROOT}
ExecStart=/usr/bin/python3 {SOURCE} --serve --bind {BIND} --port {PORT} --cert {CERT} --key {KEY} --token-file {TOKEN}
Restart=on-failure
RestartSec=5s
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadOnlyPaths={ROOT}
ReadWritePaths=
PrivateDevices=yes
RestrictSUIDSGID=yes
LockPersonality=yes
CapabilityBoundingSet=
UMask=0077

[Install]
WantedBy=multi-user.target
"""


def _regular(path: Path, limit: int, *, private: bool = False) -> bytes:
    """Read one bounded regular, non-link file with conservative permissions."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ValueError(f"cannot open required file: {path}") from exc
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or
                before.st_size > limit or before.st_uid not in (0, os.getuid())):
            raise ValueError(f"invalid regular file: {path}")
        mask = 0o077 if private else 0o022
        if stat.S_IMODE(before.st_mode) & mask:
            raise ValueError(f"unsafe permissions: {path}")
        raw = bytearray()
        while len(raw) <= limit:
            chunk = os.read(fd, min(65536, limit + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        after = os.fstat(fd)
        fields = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid",
                  "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
        if any(getattr(before, field) != getattr(after, field) for field in fields):
            raise ValueError(f"file changed while reading: {path}")
        if len(raw) != before.st_size or len(raw) > limit:
            raise ValueError(f"file size changed or exceeds bound: {path}")
        return bytes(raw)
    finally:
        os.close(fd)


def _unit_contract(text: str) -> None:
    if text != UNIT_TEXT:
        raise ValueError("unit bytes drift")
    required = {
        "User=meow", "Group=meow", "NoNewPrivileges=yes", "PrivateTmp=yes",
        "ProtectSystem=strict", "ProtectHome=yes", "PrivateDevices=yes",
        "CapabilityBoundingSet=", "Restart=on-failure",
        f"--serve --bind {BIND} --port {PORT}",
        f"--cert {CERT} --key {KEY} --token-file {TOKEN}",
    }
    lines = text.splitlines()
    if any(line not in lines for line in required - {
            f"--serve --bind {BIND} --port {PORT}",
            f"--cert {CERT} --key {KEY} --token-file {TOKEN}"}):
        raise ValueError("unit hardening or fixed invocation drift")
    if (f"--serve --bind {BIND} --port {PORT}" not in text or
            f"--cert {CERT} --key {KEY} --token-file {TOKEN}" not in text):
        raise ValueError("fixed gateway invocation drift")
    if "--prepare" in text or "--chat" in text or "ollama" in text.lower():
        raise ValueError("unit must not perform model preparation")
    if "ExecStart=" not in text or "--serve" not in text:
        raise ValueError("gateway must be explicitly served")


def preflight_release(tree: Path, *, expected_backend_sha256: str = FROZEN_BACKEND_SHA256):
    """Validate a release tree; return a JSON-serializable manifest.

    ``tree`` contains ``spoken_backend.py`` and ``toto-spoken-gateway.service``.
    Credential files are prerequisites at their fixed absolute paths and are
    checked only when present; this function never creates or copies them.
    """
    tree = Path(tree)
    try:
        tree_info = tree.lstat()
    except FileNotFoundError as exc:
        raise ValueError("release tree missing") from exc
    if tree.is_symlink() or not stat.S_ISDIR(tree_info.st_mode):
        raise ValueError("release tree must be a real directory")
    tree = tree.absolute()
    backend = tree / "spoken_backend.py"
    unit = tree / "toto-spoken-gateway.service"
    raw = _regular(backend, 131072)
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected_backend_sha256:
        raise ValueError("spoken_backend.py hash drift")
    unit_text = _regular(unit, 16384).decode("utf-8")
    _unit_contract(unit_text)
    names = {p.name for p in tree.iterdir()}
    if names != {"spoken_backend.py", "toto-spoken-gateway.service"}:
        raise ValueError("unexpected release files")
    prereqs = {}
    for label, path, limit, private in (
            ("certificate", CERT, 65536, False),
            ("private_key", KEY, 65536, True),
            ("token", TOKEN, 128, True)):
        if path.exists() or path.is_symlink():
            value = _regular(path, limit, private=private)
            if label == "token":
                token = value.decode("ascii").strip()
                if re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token) is None:
                    raise ValueError("token format invalid")
            if not value:
                raise ValueError(f"empty credential prerequisite: {label}")
            prereqs[label] = {"path": str(path), "present": True}
        else:
            prereqs[label] = {"path": str(path), "present": False}
    return {"schema": 1, "source": str(SOURCE), "unit": str(UNIT),
            "bind": BIND, "port": PORT, "model": MODEL,
            "backend_sha256": actual, "auto_prepare": False,
            "credentials": prereqs}


def write_unit(path: Path) -> None:
    """Materialize only the deterministic unit template for a release builder."""
    Path(path).write_text(UNIT_TEXT, encoding="utf-8")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("tree", type=Path)
    args = parser.parse_args()
    print(json.dumps(preflight_release(args.tree), sort_keys=True))
