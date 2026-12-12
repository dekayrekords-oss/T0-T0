"""Install only into private test files; production CLI target is never touched."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from dashboard import subscriber_startup_install as installer

FIXTURE = Path(__file__).resolve().parents[1] / 'output/spoken-readiness-20261017.2LZ8t2HK/live-before/server.py'


class SourceOnlyInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.stage = self.root / 'stage'
        self.stage.mkdir(mode=0o700)
        self.target = self.root / 'server.py'
        self.before = FIXTURE.read_bytes()
        self.target.write_bytes(self.before)
        self.target.chmod(0o640)
        self.addCleanup(patch.stopall)
        patch.object(installer, 'TARGET', self.target).start()
        # Apple's bundled Python omits these Linux deployment APIs. Exercise
        # generic lifecycle locally with explicit empty-attribute stubs; the
        # native suite below also checks a real positive xattr preservation.
        if not hasattr(os, 'listxattr'):
            patch.object(os, 'listxattr', return_value=[], create=True).start()
            patch.object(os, 'getxattr', create=True).start()
            patch.object(os, 'setxattr', create=True).start()

    def test_cli_help_works_as_direct_script_and_package_without_install(self):
        root = Path(__file__).resolve().parents[1]
        for arguments in ([str(Path(installer.__file__).resolve()), '--help'],
                          ['-m', 'dashboard.subscriber_startup_install', '--help']):
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable] + arguments, cwd=root,
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('--apply-source-only', result.stdout)
                self.assertEqual(self.target.read_bytes(), self.before)
                self.assertFalse((self.stage / 'live-before').exists())

    def test_exact_install_retains_backup_mode_group_and_unrelated_file(self):
        other = self.root / 'index.html'
        other.write_bytes(b'Claude artwork unchanged')
        original = self.target.stat()
        result = installer.install(self.stage)
        self.assertEqual(self.target.read_bytes(), installer.build_candidate(self.before))
        self.assertEqual((self.stage / 'live-before/server.py').read_bytes(), self.before)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)
        self.assertEqual(self.target.stat().st_gid, original.st_gid)
        self.assertEqual(result['services_restarted'], 0)
        self.assertTrue((self.stage / 'applied.json').is_file())
        self.assertEqual(other.read_bytes(), b'Claude artwork unchanged')

    def test_source_drift_refuses_without_backup_or_write(self):
        self.target.write_bytes(b'# changed\n' + self.before)
        with self.assertRaises(ValueError):
            installer.install(self.stage)
        self.assertEqual(self.target.read_bytes(), b'# changed\n' + self.before)
        self.assertFalse((self.stage / 'live-before').exists())

    def test_existing_backup_is_a_one_shot_fence(self):
        (self.stage / 'live-before').mkdir()
        with self.assertRaises(FileExistsError):
            installer.install(self.stage)
        self.assertEqual(self.target.read_bytes(), self.before)

    def test_symlink_target_is_refused(self):
        real = self.root / 'real.py'
        self.target.rename(real)
        self.target.symlink_to(real)
        with self.assertRaises(ValueError):
            installer.install(self.stage)
        self.assertEqual(real.read_bytes(), self.before)

    def test_symlink_stage_is_refused(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.stage, target_is_directory=True)
        with self.assertRaises(ValueError):
            installer.install(alias)
        self.assertEqual(self.target.read_bytes(), self.before)

    def test_nonprivate_stage_is_refused(self):
        self.stage.chmod(0o755)
        with self.assertRaises(ValueError):
            installer.install(self.stage)
        self.assertEqual(self.target.read_bytes(), self.before)

    def test_group_or_world_writable_parent_is_refused_before_backup(self):
        for mode in (0o720, 0o702):
            with self.subTest(mode=oct(mode)):
                self.root.chmod(mode)
                try:
                    with self.assertRaisesRegex(ValueError, 'target parent'):
                        installer.install(self.stage)
                    self.assertEqual(self.target.read_bytes(), self.before)
                    self.assertFalse((self.stage / 'live-before').exists())
                finally:
                    self.root.chmod(0o700)

    def test_hardlinked_target_is_refused(self):
        os.link(self.target, self.root / 'alias.py')
        with self.assertRaises(ValueError):
            installer.install(self.stage)
        self.assertEqual(self.target.read_bytes(), self.before)

    def test_failed_prepare_retains_fence_and_never_replaces_target(self):
        with patch.object(installer.tempfile, 'mkstemp', side_effect=OSError('injected')):
            with self.assertRaises(OSError):
                installer.install(self.stage)
        self.assertEqual(self.target.read_bytes(), self.before)
        self.assertEqual((self.stage / 'live-before/server.py').read_bytes(), self.before)
        self.assertFalse((self.stage / 'applied.json').exists())

    def test_concurrent_edit_is_preserved_and_pending_removed(self):
        read = installer.read_target
        calls = []
        def changed():
            if calls:
                self.target.write_bytes(b'# concurrent\n' + self.before)
            calls.append(1)
            return read()
        with patch.object(installer, 'read_target', side_effect=changed):
            with self.assertRaises(ValueError):
                installer.install(self.stage)
        self.assertEqual(self.target.read_bytes(), b'# concurrent\n' + self.before)
        self.assertFalse(list(self.root.glob('.subscriber-startup-*')))

    def test_failed_replace_preserves_target_and_before_image(self):
        with patch.object(installer.os, 'replace', side_effect=OSError('injected')):
            with self.assertRaises(OSError):
                installer.install(self.stage)
        self.assertEqual(self.target.read_bytes(), self.before)
        self.assertFalse(list(self.root.glob('.subscriber-startup-*')))
        self.assertEqual((self.stage / 'live-before/server.py').read_bytes(), self.before)

    @unittest.skipUnless(hasattr(os, 'listxattr'), 'native Linux xattr acceptance')
    def test_real_extended_attribute_is_preserved(self):
        os.setxattr(self.target, 'user.toto-source-test', b'preserve-this-metadata')
        installer.install(self.stage)
        self.assertEqual(os.getxattr(self.target, 'user.toto-source-test'),
                         b'preserve-this-metadata')


if __name__ == '__main__':
    unittest.main()
