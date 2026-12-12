import hashlib
from contextlib import ExitStack
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

import spoken_gateway_release as rel

FIXTURE_BACKEND = b'"""Inert unit-test fixture, not a runnable gateway."""\n'
FIXTURE_SHA256 = hashlib.sha256(FIXTURE_BACKEND).hexdigest()


class GatewayReleaseTests(unittest.TestCase):
    def setUp(self):
        # Native Lion has real credentials at the production paths. Synthetic
        # tests must never inspect them, and must not depend on the login umask.
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fixture = Path(self.tmp.name)
        paths = {name: self.fixture / name.lower() for name in ('CERT', 'KEY', 'TOKEN')}
        unit = rel.UNIT_TEXT
        for name, path in paths.items():
            unit = unit.replace(str(getattr(rel, name)), str(path))
        stack = ExitStack()
        self.addCleanup(stack.close)
        for name, path in paths.items():
            stack.enter_context(patch.object(rel, name, path))
        stack.enter_context(patch.object(rel, 'UNIT_TEXT', unit))

    def tree(self):
        root = Path(tempfile.mkdtemp(dir=self.fixture))
        (root / "spoken_backend.py").write_bytes(FIXTURE_BACKEND)
        (root / "toto-spoken-gateway.service").write_text(rel.UNIT_TEXT)
        (root / "spoken_backend.py").chmod(0o600)
        (root / "toto-spoken-gateway.service").chmod(0o600)
        return root

    def preflight(self, tree):
        # Exercise the generic contract with a pinned synthetic fixture. Do not
        # silently approve whichever backend happens to be in the worktree.
        return rel.preflight_release(tree, expected_backend_sha256=FIXTURE_SHA256)

    def test_manifest_is_fixed_and_does_not_auto_prepare(self):
        out = self.preflight(self.tree())
        self.assertEqual(out["bind"], "192.0.2.18")
        self.assertEqual(out["port"], 8446)
        self.assertFalse(out["auto_prepare"])
        self.assertEqual(out["backend_sha256"], FIXTURE_SHA256)
        self.assertFalse(out["credentials"]["token"]["present"])

    def test_backend_tamper_rejected(self):
        root = self.tree(); path = root / "spoken_backend.py"
        path.write_bytes(path.read_bytes() + b"\n# drift\n")
        with self.assertRaises(ValueError): self.preflight(root)

    def test_missing_unit_or_extra_file_rejected(self):
        root = self.tree(); (root / "toto-spoken-gateway.service").unlink()
        with self.assertRaises(ValueError): self.preflight(root)

    def test_symlink_tree_and_source_rejected(self):
        real = self.tree(); parent = Path(tempfile.mkdtemp(dir=self.fixture))
        linked = parent / "tree"; linked.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError): self.preflight(linked)
        source = real / "spoken_backend.py"
        source.unlink(); source.symlink_to(Path(__file__).with_name("spoken_backend.py"))
        with self.assertRaises(ValueError): self.preflight(real)
        root = self.tree(); (root / "unexpected").write_text("x")
        with self.assertRaises(ValueError): self.preflight(root)

    def test_wrong_bind_and_prepare_arguments_rejected(self):
        root = self.tree(); unit = root / "toto-spoken-gateway.service"
        unit.write_text(rel.UNIT_TEXT.replace("192.0.2.18", "127.0.0.1"))
        with self.assertRaises(ValueError): self.preflight(root)
        root = self.tree(); unit = root / "toto-spoken-gateway.service"
        unit.write_text(rel.UNIT_TEXT + "\n# --prepare\n")
        with self.assertRaises(ValueError): self.preflight(root)

    def test_unit_template_has_no_model_action_and_hardening(self):
        self.assertIn("--serve --bind 192.0.2.18 --port 8446", rel.UNIT_TEXT)
        self.assertIn("ProtectSystem=strict", rel.UNIT_TEXT)
        self.assertNotIn("--prepare", rel.UNIT_TEXT)
        self.assertNotIn("ollama", rel.UNIT_TEXT.lower())

    def test_credentials_are_bounded_private_and_token_valid(self):
        root = self.tree(); cred = Path(tempfile.mkdtemp(dir=self.fixture))
        cert, key, token = cred / "cert.pem", cred / "server.key", cred / "token"
        cert.write_text("CERT"); key.write_text("KEY"); token.write_text("a" * 32)
        cert.chmod(0o644); key.chmod(0o600); token.chmod(0o600)
        unit = root / "toto-spoken-gateway.service"
        unit_text = rel.UNIT_TEXT.replace(str(rel.CERT), str(cert)).replace(str(rel.KEY), str(key)).replace(str(rel.TOKEN), str(token))
        unit.write_text(unit_text)
        with patch.object(rel, "CERT", cert), patch.object(rel, "KEY", key), patch.object(rel, "TOKEN", token), patch.object(rel, "UNIT_TEXT", unit_text):
            self.assertTrue(self.preflight(root)["credentials"]["token"]["present"])
            token.write_text("bad")
            with self.assertRaises(ValueError): self.preflight(root)
            token.write_text("a" * 32)
            key.write_bytes(b"x" * 65537)
            with self.assertRaises(ValueError): self.preflight(root)

    def test_appended_unit_command_rejected(self):
        root = self.tree(); unit = root / "toto-spoken-gateway.service"
        unit.write_text(rel.UNIT_TEXT + "ExecStartPre=/bin/true\n")
        with self.assertRaises(ValueError): self.preflight(root)

    def test_default_pin_is_historical_not_automatically_updated(self):
        self.assertEqual(rel.FROZEN_BACKEND_SHA256,
                         '50675d930203919797fe5d6147b88117833cdbeddda5e734e5510fa4457ae650')
        with self.assertRaisesRegex(ValueError, 'hash drift'):
            rel.preflight_release(self.tree())

    def test_current_session_candidate_is_not_approved_by_historical_pin(self):
        root = self.tree()
        current = Path(__file__).with_name('spoken_backend.py').read_bytes()
        self.assertNotEqual(hashlib.sha256(current).hexdigest(), rel.FROZEN_BACKEND_SHA256)
        (root / 'spoken_backend.py').write_bytes(current)
        with self.assertRaisesRegex(ValueError, 'hash drift'):
            rel.preflight_release(root)


if __name__ == "__main__":
    unittest.main()
