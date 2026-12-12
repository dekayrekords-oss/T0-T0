"""Pure filesystem fixtures only; no candidate imports or native services."""
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audio import companion_release as cr

REPO = Path(__file__).resolve().parents[1]
VERSION = "/home/robot/robot-data/companion-releases/source-v1"
GATEWAY = "/usr/local/lib/toto-spoken/releases/source-v1"


class CompositeReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd = cr._open_dir(REPO)
        try:
            cls.source, cls.external = cr._snapshot(fd)
        finally:
            os.close(fd)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir(mode=0o700)
        for rel, raw in self.source.items():
            self.put(rel, raw)

    def put(self, rel, raw):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(raw)
        path.chmod(0o600)

    def build(self, name="candidate", **kwargs):
        return cr.build_release(self.repo, self.base / name, version_root=kwargs.get("version_root", VERSION),
                                gateway_root=kwargs.get("gateway_root", GATEWAY))

    def tree(self):
        self.build()
        return self.base / "candidate" / "release"

    def manifest_change(self, tree, mutate):
        path = tree / "MANIFEST.json"
        obj = json.loads(path.read_bytes())
        mutate(obj)
        path.write_bytes(cr._canonical(obj) + b"\n")

    def test_deterministic_ids_archives_and_preflight(self):
        first, second = self.build("first"), self.build("second")
        self.assertEqual(first["release_id"], second["release_id"])
        self.assertEqual(first["archive_sha256"], second["archive_sha256"])
        manifest = cr.preflight_release(self.base / "first" / "release")
        self.assertEqual(first["files"], manifest["files"])
        self.assertFalse(manifest["installed"])
        self.assertFalse(manifest["install_ready"])

    def test_source_closure_contains_runtime_seams_original_artwork(self):
        names = set(self.source)
        self.assertTrue(set(cr.ROOTS + cr.STATIC + cr.WORKERS).issubset(names))
        self.assertTrue({"dashboard/action_claims.py", "dashboard/spoken_client.py",
                         "dashboard/conversation_context.py", "dashboard/companion_facts.py",
                         "audio/listener_chat.py", "audio/voice_output.py", "stop_channel.py",
                         "reactions/__init__.py", "reactions/publication.py"}.issubset(names))
        tree = self.tree()
        for rel in ("dashboard/index.html", "dashboard/character.css", "dashboard/companion.js"):
            self.assertEqual((tree / rel).read_bytes(), (REPO / rel).read_bytes())

    def test_all_fixed_server_asset_routes_are_bundled(self):
        # This is a static inventory audit, not executing the dashboard module.
        import ast
        tree = ast.parse(self.source["dashboard/server.py"])
        paths = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "assets" for t in node.targets):
                    paths.update(v.elts[0].value for v in node.value.values)
                if any(isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                       and t.value.id == "assets" for t in node.targets):
                    paths.add(node.value.elts[0].value)
        self.assertEqual(paths, {p.split("/", 1)[1] for p in cr.STATIC})

    def test_from_absolute_relative_dotted_and_namespace_imports(self):
        self.put("dashboard/release_fixture.py", b"from audio import release_audio\nx = 1\n")
        self.put("audio/release_audio.py", b"import reactions.catalog\n")
        self.put("dashboard/companion.py", self.source["dashboard/companion.py"] +
                 b"\nfrom . import release_fixture\nfrom .release_fixture import x\nimport dashboard.release_fixture\n")
        result = self.build()
        names = {r["path"] for r in result["files"]}
        self.assertIn("dashboard/release_fixture.py", names)
        self.assertIn("audio/release_audio.py", names)
        cr.preflight_release(self.base / "candidate" / "release")

    def test_candidate_top_level_not_executed(self):
        self.put("dashboard/server.py", self.source["dashboard/server.py"] + b"\nraise RuntimeError('MUST NOT EXECUTE')\n")
        self.build()
        cr.preflight_release(self.base / "candidate" / "release")

    def test_server_asset_map_drift_requires_review(self):
        for source in (b"\nassets['/new'] = ('new.js', 'text/javascript')\n",
                       b"\nassets = unknown_dynamic_map()\n"):
            self.put("dashboard/server.py", self.source["dashboard/server.py"] + source)
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.build()

    def test_unreviewed_import_and_missing_local_fail_before_output(self):
        for line in (b"\nimport unreviewed_library\n", b"\nfrom audio.no_such_module import X\n",
                     b"\nfrom .no_such_module import X\n", b"\nfrom ...escape import X\n"):
            with self.subTest(line=line):
                self.put("dashboard/companion.py", self.source["dashboard/companion.py"] + line)
                with self.assertRaises(ValueError):
                    self.build()
                self.assertFalse((self.base / "candidate").exists())

    def test_source_change_changes_identity_and_archive(self):
        first = self.build("first")
        self.put("dashboard/action_claims.py", self.source["dashboard/action_claims.py"] + b"\n")
        second = self.build("second")
        self.assertNotEqual(first["release_id"], second["release_id"])
        self.assertNotEqual(first["archive_sha256"], second["archive_sha256"])

    def test_roots_bound_in_identity_and_valid_inert_templates(self):
        first = self.build("first")
        second = self.build("second", version_root=VERSION + "-other")
        third = self.build("third", gateway_root=GATEWAY + "-other")
        self.assertNotEqual(first["release_id"], second["release_id"])
        self.assertNotEqual(first["release_id"], third["release_id"])
        root = self.base / "first" / "release"
        listener = (root / cr.GENERATED[1]).read_text()
        self.assertIn("[Service]\nExecStart=\nExecStart=", listener)
        for text in ("--listen --continuous --audible --mode binary --spoken-backend",
                     "--microphone-lock /run/toto-audio/microphone.lock", "KillMode=control-group", "Restart=no"):
            self.assertIn(text, listener)
        gateway = (root / cr.GENERATED[0]).read_text()
        for text in (GATEWAY + "/dashboard/spoken_backend.py --serve", "--bind 192.0.2.18 --port 8446",
                     "--cert /etc/toto-spoken/cert.pem --key /etc/toto-spoken/server.key --token-file /etc/toto-spoken/token",
                     "PrivateDevices=yes", "ProtectHome=yes"):
            self.assertIn(text, gateway)

    def test_roots_reject_injection_traversal_and_invalid_types(self):
        bad = [None, 1, True, "", "/tmp/v1", VERSION + "/..", VERSION + "/../elsewhere",
               VERSION + "/.", VERSION + "//v", VERSION + "\nExecStart=bad", VERSION + " x",
               VERSION + "%n", VERSION + ";bad", VERSION + "/" + "a" * 240]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                cr._templates(value, GATEWAY)
        with self.assertRaises(ValueError):
            cr._templates(VERSION, "/home/server/v1")

    def test_prerequisites_and_gates_remain_unknown_unaccepted(self):
        manifest = cr.preflight_release(self.tree())
        self.assertEqual(manifest["gates"], cr.GATES)
        for value in manifest["prerequisites"]:
            self.assertEqual(value["status"], "unknown")
            self.assertIs(value["accepted"], False)
        for value in manifest["runtime_prerequisites"]:
            self.assertEqual(value["status"], "unknown")
            self.assertIs(value["accepted"], False)
        self.assertFalse(manifest["prerequisite_inventory_complete"])
        self.assertIn(("toto", "/home/robot/robot-data/cactus/libneedle3.so"), cr.PREREQS)
        self.assertIn(("toto", "/home/robot/robot-data/dashboard-secrets/password"), cr.PREREQS)
        self.assertFalse(manifest["dynamic_dependency_completeness"])
        self.assertFalse(manifest["atomic_source_snapshot"])
        self.assertFalse(manifest["signed_or_authenticated_release"])

    def test_no_broad_copy_credentials_or_unrelated_files(self):
        self.put("unrelated-private-key", b"not a credential fixture to include")
        self.put("dashboard/unused.py", b"raise AssertionError('not in closure')")
        manifest = self.build()
        names = {r["path"] for r in manifest["files"]}
        self.assertNotIn("unrelated-private-key", names)
        self.assertNotIn("dashboard/unused.py", names)

    def test_archive_exact_inventory_content_and_fixed_metadata(self):
        result = self.build()
        root = self.base / "candidate" / "release"
        raw = Path(result["archive"]).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), result["archive_sha256"])
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
            members = tar.getmembers()
            expected = {"release/" + r["path"] for r in result["files"]} | {"release/MANIFEST.json"}
            self.assertEqual([m.name for m in members], sorted(expected))
            for member in members:
                self.assertTrue(member.isfile())
                self.assertEqual((member.mode, member.mtime, member.uid, member.gid), (0o600, 0, 0, 0))
                self.assertEqual(tar.extractfile(member).read(), (root / member.name.removeprefix("release/")).read_bytes())
        self.assertEqual(stat.S_IMODE(Path(result["archive"]).stat().st_mode), 0o600)

    def test_exclusive_output_no_overwrite(self):
        first = self.build()
        original = Path(first["archive"]).read_bytes()
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(Path(first["archive"]).read_bytes(), original)

    def test_output_parent_must_be_private(self):
        self.base.chmod(0o755)
        with self.assertRaises(ValueError):
            self.build()
        self.base.chmod(0o700)

    def test_source_leaf_symlink_hardlink_fifo_and_oversize_rejected(self):
        target = self.repo / "dashboard" / "action_claims.py"
        original = target.read_bytes()
        target.unlink()
        outside = self.base / "outside.py"
        outside.write_bytes(original)
        for kind in ("symlink", "hardlink", "fifo", "oversize"):
            with self.subTest(kind=kind):
                if kind == "symlink":
                    target.symlink_to(outside)
                elif kind == "hardlink":
                    os.link(outside, target)
                elif kind == "fifo":
                    os.mkfifo(target)
                else:
                    with target.open("wb") as stream:
                        stream.truncate(cr.MAX_FILE + 1)
                with self.assertRaises(ValueError):
                    self.build()
                target.unlink()

    def test_symlink_directory_and_root_ancestors_rejected(self):
        real = self.repo / "audio-real"
        (self.repo / "audio").rename(real)
        (self.repo / "audio").symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.build()
        link = self.base / "repo-link"
        link.symlink_to(self.repo, target_is_directory=True)
        with self.assertRaises(OSError):
            cr.build_release(link, self.base / "out", version_root=VERSION, gateway_root=GATEWAY)

    def test_source_syntax_invalid_and_observed_drift_fail(self):
        self.put("dashboard/action_claims.py", b"this is invalid Python!\n")
        with self.assertRaises(SyntaxError):
            self.build()
        self.put("dashboard/action_claims.py", self.source["dashboard/action_claims.py"])
        original = cr._read_at
        def drifting(fd, rel, **kwargs):
            value = original(fd, rel, **kwargs)
            return value + b"\n" if rel == "dashboard/action_claims.py" and not kwargs.get("optional") else value
        with patch.object(cr, "_read_at", side_effect=drifting), self.assertRaises(ValueError):
            self.build()

    def test_manifest_rejects_changed_id_gates_types_rows_and_claims(self):
        mutations = [lambda m: m.update(release_id="0" * 64), lambda m: m.update(installed=True),
                     lambda m: m.update(schema_version=True), lambda m: m.update(install_ready=True),
                     lambda m: m["gates"].update(ownership="accepted"),
                     lambda m: m["files"].append(dict(m["files"][0])),
                     lambda m: m["files"][0].update(path="../../outside"),
                     lambda m: m["files"][0].update(size=True),
                     lambda m: m["files"].reverse(), lambda m: m.update(extra="injected"),
                     lambda m: m["prerequisites"][0].update(status="present", accepted=True)]
        tree = self.tree()
        path = tree / "MANIFEST.json"
        original = path.read_bytes()
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                self.manifest_change(tree, mutate)
                with self.assertRaises(ValueError):
                    cr.preflight_release(tree)
                path.write_bytes(original)

    def test_duplicate_json_keys_and_nonfinite_rejected(self):
        tree = self.tree()
        path = tree / "MANIFEST.json"
        original = path.read_bytes()
        for bad in (b'{"installed":true,"installed":false}', b'{"value":NaN}', b'[]'):
            path.write_bytes(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cr.preflight_release(tree)
        path.write_bytes(original)

    def test_hash_template_missing_and_extra_entries_rejected(self):
        tree = self.tree()
        for rel in ("dashboard/action_claims.py", cr.GENERATED[0]):
            target = tree / rel
            original = target.read_bytes()
            target.write_bytes(original + b"\n")
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                cr.preflight_release(tree)
            target.write_bytes(original)
        missing = tree / "dashboard/action_claims.py"
        raw = missing.read_bytes()
        missing.unlink()
        with self.assertRaises(ValueError):
            cr.preflight_release(tree)
        missing.write_bytes(raw)
        missing.chmod(0o600)
        for kind in ("file", "directory", "fifo", "symlink"):
            extra = tree / "extra"
            if kind == "directory":
                extra.mkdir(mode=0o700)
            elif kind == "fifo":
                os.mkfifo(extra)
            elif kind == "symlink":
                extra.symlink_to(self.repo / "dashboard/action_claims.py")
            else:
                extra.write_bytes(b"extra")
                extra.chmod(0o600)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                cr.preflight_release(tree)
            extra.rmdir() if kind == "directory" else extra.unlink()

    def test_preflight_modes_links_and_symlink_root_rejected(self):
        tree = self.tree()
        target = tree / "dashboard/action_claims.py"
        target.chmod(0o644)
        with self.assertRaises(ValueError):
            cr.preflight_release(tree)
        target.chmod(0o600)
        os.link(target, self.base / "linked.py")
        with self.assertRaises(ValueError):
            cr.preflight_release(tree)
        link = self.base / "tree-link"
        link.symlink_to(tree, target_is_directory=True)
        with self.assertRaises(OSError):
            cr.preflight_release(link)

    def test_private_reads_do_not_open_prerequisite_paths(self):
        opened = []
        real = os.open
        def record(path, *args, **kwargs):
            opened.append(str(path))
            return real(path, *args, **kwargs)
        with patch.object(cr.os, "open", side_effect=record):
            tree = self.tree()
            cr.preflight_release(tree)
        self.assertFalse(any(p in opened for _, p in cr.PREREQS))
        self.assertFalse(any("token" == p or "server.key" == p for p in opened))


if __name__ == "__main__":
    unittest.main()
