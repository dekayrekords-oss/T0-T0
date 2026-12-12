import hashlib, json, os, shutil, stat, tempfile, subprocess, sys, unittest
from pathlib import Path
from unittest import TestCase, mock

from dashboard import production_spoken_install as ins
from dashboard import subscriber_startup_patch

ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / 'output/spoken-readiness-20261017.2LZ8t2HK/live-before'
CAND = (ROOT/'candidate' if (ROOT/'candidate').exists() else
        ROOT/'output/spoken-production-merge-20261017.CvG0evaH/candidate')

class SpokenInstallTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / 'dashboard'; self.root.mkdir(mode=0o700)
        self.stage = Path(self.tmp.name).resolve() / 'stage'; self.stage.mkdir(mode=0o700)
        server = subscriber_startup_patch.build_candidate((OLD/'server.py').read_bytes())
        (self.root/'server.py').write_bytes(server); (self.root/'server.py').chmod(0o640)
        (self.root/'companion.py').write_bytes((OLD/'companion.py').read_bytes()); (self.root/'companion.py').chmod(0o640)
        self.cand = Path(self.tmp.name).resolve() / 'candidate'
        self.cand.mkdir(mode=0o700)
        for name in ins.EXPECTED:
            shutil.copyfile(CAND/name, self.cand/name)
        self.empty_xattr = not all(hasattr(os, n) for n in ('listxattr','getxattr','setxattr'))
        self.patches=[]
        if self.empty_xattr:
            self.patches = [mock.patch.object(ins.os,'listxattr',return_value=[],create=True),
                            mock.patch.object(ins.os,'getxattr',return_value=b'',create=True),
                            mock.patch.object(ins.os,'setxattr',create=True)]
            for p in self.patches: p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def run_install(self):
        return ins.install(self.cand, self.stage, target_root=self.root)

    def test_success_preserves_core_metadata_and_unrelated_file(self):
        (self.root/'index.html').write_text('Claude animation remains')
        before = (self.root/'server.py').stat()
        result = self.run_install()
        self.assertTrue(result['installed_source'])
        self.assertFalse(result['runtime_activated'])
        self.assertEqual(result['services_restarted'], 0)
        self.assertEqual((self.root/'server.py').stat().st_gid, before.st_gid)
        self.assertEqual(stat.S_IMODE((self.root/'server.py').stat().st_mode), 0o640)
        self.assertEqual((self.root/'index.html').read_text(), 'Claude animation remains')
        self.assertTrue((self.stage/'live-before/server.py').exists())
        self.assertTrue((self.stage/'applied.json').exists())
        for name, expected in ins.EXPECTED.items():
            self.assertEqual(hashlib.sha256((self.root/name).read_bytes()).hexdigest(), expected)
            self.assertEqual((self.root/name).stat().st_nlink, 1)
        intent = json.loads((self.stage/'intent.json').read_text())
        self.assertTrue(intent['before']['spoken_client.py']['absent'])
        self.assertEqual(intent['before']['server.py']['mode'], 0o640)
        self.assertEqual(stat.S_IMODE((self.stage/'live-before/server.py').stat().st_mode), 0o600)
        self.assertFalse(list(self.root.glob('.spoken-pending-*')))

    def test_existing_helper_refused_without_fence(self):
        (self.root/'spoken_client.py').write_bytes(b'keep')
        with self.assertRaises(ValueError): self.run_install()
        self.assertFalse((self.stage/'live-before').exists())

    def test_core_drift_refused(self):
        (self.root/'server.py').write_bytes(b'drift')
        with self.assertRaises(ValueError): self.run_install()
        self.assertEqual((self.root/'server.py').read_bytes(), b'drift')
        self.assertFalse((self.stage/'live-before').exists())

    def test_stage_is_one_shot_fence(self):
        (self.stage/'live-before').mkdir()
        with self.assertRaises(FileExistsError): self.run_install()

    def test_failed_publish_retains_fence_and_no_applied(self):
        with mock.patch.object(ins.os, 'link', side_effect=OSError('injected')):
            with self.assertRaises(OSError): self.run_install()
        self.assertTrue((self.stage/'live-before').exists())
        self.assertFalse((self.stage/'applied.json').exists())
        self.assertEqual((self.root/'server.py').read_bytes(), subscriber_startup_patch.build_candidate((OLD/'server.py').read_bytes()))

    def test_concurrent_core_edit_is_detected(self):
        original = ins._read
        calls = {'n': 0}
        def read(fd, name, *args, **kwargs):
            value = original(fd, name, *args, **kwargs)
            if name == 'server.py' and calls['n'] == 0:
                calls['n'] += 1
                (self.root/'server.py').write_bytes(b'concurrent')
            return value
        with mock.patch.object(ins, '_read', side_effect=read):
            with self.assertRaises(ValueError): self.run_install()
        self.assertEqual((self.root/'server.py').read_bytes(), b'concurrent')

    def test_cli_help_has_no_mutation(self):
        for arguments in (['-m', 'dashboard.production_spoken_install', '--help'],
                          [ins.__file__, '--help']):
            result = subprocess.run([sys.executable] + arguments, cwd=ROOT,
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--apply-source-only', result.stdout)
        self.assertFalse((self.stage/'live-before').exists())

    def test_missing_extra_and_wrong_candidate_refused_before_fence(self):
        path = self.cand/'spoken_client.py'
        original = path.read_bytes()
        path.unlink()
        with self.assertRaises(ValueError): self.run_install()
        path.write_bytes(original)
        (self.cand/'extra.py').write_bytes(b'# extra')
        with self.assertRaises(ValueError): self.run_install()
        (self.cand/'extra.py').unlink()
        path.write_bytes(original+b'\n')
        with self.assertRaises(ValueError): self.run_install()
        self.assertFalse((self.stage/'live-before').exists())

    def test_candidate_alias_hardlink_and_writable_file_refused(self):
        path = self.cand/'spoken_client.py'
        raw = path.read_bytes()
        path.unlink()
        path.symlink_to(CAND/'spoken_client.py')
        with self.assertRaises(OSError): self.run_install()
        path.unlink()
        other = self.stage/'hardlink-source.py'
        other.write_bytes(raw)
        os.link(other, path)
        try:
            with self.assertRaises(ValueError): self.run_install()
        finally:
            path.unlink()
        path.write_bytes(raw)
        path.chmod(0o666)
        with self.assertRaises(ValueError): self.run_install()
        self.assertFalse((self.stage/'live-before').exists())

    def test_symlink_and_hardlinked_target_refused(self):
        path = self.root/'server.py'
        real = self.root/'saved.py'
        path.rename(real)
        path.symlink_to(real)
        with self.assertRaises(OSError): self.run_install()
        path.unlink()
        os.link(real, path)
        with self.assertRaises(ValueError): self.run_install()
        self.assertFalse((self.stage/'live-before').exists())

    def test_stage_alias_or_nonprivate_directory_refused(self):
        alias = self.stage.parent/'alias'
        alias.symlink_to(self.stage, target_is_directory=True)
        with self.assertRaises(ValueError):
            ins.install(self.cand, alias, target_root=self.root)
        self.stage.chmod(0o755)
        with self.assertRaises(ValueError): self.run_install()
        self.assertFalse((self.stage/'live-before').exists())

    def test_unsafe_or_aliased_target_parent_refused(self):
        alias = self.root.parent/'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            ins.install(self.cand, self.stage, target_root=alias)
        self.root.chmod(0o722)
        with self.assertRaises(ValueError): self.run_install()
        self.assertFalse((self.stage/'live-before').exists())

    def test_core_mode_change_during_preparation_preserved(self):
        original = ins._prepared
        def prepare(*args):
            result = original(*args)
            if args[1] == 'spoken_client.py':
                (self.root/'server.py').chmod(0o600)
            return result
        with mock.patch.object(ins, '_prepared', side_effect=prepare):
            with self.assertRaises(ValueError): self.run_install()
        self.assertEqual(stat.S_IMODE((self.root/'server.py').stat().st_mode), 0o600)
        self.assertFalse((self.root/'spoken_client.py').exists())
        self.assertFalse(list(self.root.glob('.spoken-pending-*')))

    def test_new_helper_race_never_overwrites_the_new_owner(self):
        original = ins.os.link
        def publish(source, destination, **kwargs):
            if destination == 'production_spoken.py':
                (self.root/destination).write_bytes(b'new owner')
            return original(source, destination, **kwargs)
        with mock.patch.object(ins.os, 'link', side_effect=publish):
            with self.assertRaises(FileExistsError): self.run_install()
        self.assertEqual((self.root/'production_spoken.py').read_bytes(), b'new owner')
        self.assertFalse((self.root/'spoken_client.py').exists())
        self.assertFalse((self.stage/'applied.json').exists())

    def test_partial_helper_publication_retains_exact_prefix(self):
        original = ins.os.link
        def publish(source, destination, **kwargs):
            if destination == 'spoken_client.py': raise OSError('second helper fault')
            return original(source, destination, **kwargs)
        with mock.patch.object(ins.os, 'link', side_effect=publish):
            with self.assertRaises(OSError): self.run_install()
        self.assertEqual((self.root/'production_spoken.py').read_bytes(), (self.cand/'production_spoken.py').read_bytes())
        self.assertFalse((self.root/'spoken_client.py').exists())
        self.assertEqual((self.root/'companion.py').read_bytes(), (OLD/'companion.py').read_bytes())
        self.assertFalse((self.stage/'applied.json').exists())
        self.assertTrue((self.stage/'intent.json').exists())
        self.assertFalse(list(self.root.glob('.spoken-pending-*')))

    def test_partial_core_publication_retains_helpers_and_first_core(self):
        original = ins.os.replace
        def publish(source, destination, **kwargs):
            if destination == 'server.py': raise OSError('server publication fault')
            return original(source, destination, **kwargs)
        with mock.patch.object(ins.os, 'replace', side_effect=publish):
            with self.assertRaises(OSError): self.run_install()
        for name in ('companion.py',) + ins.HELPERS:
            self.assertEqual((self.root/name).read_bytes(), (self.cand/name).read_bytes())
        self.assertEqual((self.root/'server.py').read_bytes(), subscriber_startup_patch.build_candidate((OLD/'server.py').read_bytes()))
        self.assertFalse((self.stage/'applied.json').exists())
        self.assertTrue((self.stage/'intent.json').exists())
        self.assertFalse(list(self.root.glob('.spoken-pending-*')))

    def test_final_metadata_drift_refuses_success_receipt(self):
        original = ins.os.replace
        def publish(source, destination, **kwargs):
            result = original(source, destination, **kwargs)
            if destination == 'server.py':
                (self.root/'production_spoken.py').chmod(0o600)
            return result
        with mock.patch.object(ins.os, 'replace', side_effect=publish):
            with self.assertRaisesRegex(RuntimeError, 'Composition metadata drift'):
                self.run_install()
        self.assertFalse((self.stage/'applied.json').exists())
        self.assertTrue((self.stage/'intent.json').exists())

    def test_parent_replacement_never_publishes_into_new_directory(self):
        original = ins._prepared
        moved = self.root.parent/'displaced'
        def prepare(*args):
            result = original(*args)
            if args[1] == 'spoken_client.py':
                self.root.rename(moved)
                self.root.mkdir(mode=0o700)
            return result
        with mock.patch.object(ins, '_prepared', side_effect=prepare):
            with self.assertRaises(ValueError): self.run_install()
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse(list(moved.glob('.spoken-pending-*')))
        self.assertEqual((moved/'companion.py').read_bytes(), (OLD/'companion.py').read_bytes())

    def test_preparation_failure_retains_beforeimages_without_publication(self):
        with mock.patch.object(ins, '_prepared', side_effect=OSError('injected')):
            with self.assertRaises(OSError): self.run_install()
        self.assertTrue((self.stage/'intent.json').exists())
        self.assertEqual((self.stage/'live-before/companion.py').read_bytes(), (OLD/'companion.py').read_bytes())
        self.assertFalse((self.root/'production_spoken.py').exists())
        self.assertFalse((self.stage/'applied.json').exists())

    @unittest.skipUnless(hasattr(os, 'listxattr'), 'native Linux xattr acceptance')
    def test_real_xattrs_are_preserved_and_recorded(self):
        for name in ins.CORE:
            os.setxattr(self.root/name, 'user.toto-spoken-test', b'keep-this')
        self.run_install()
        for name in ins.CORE:
            self.assertEqual(os.getxattr(self.root/name, 'user.toto-spoken-test'), b'keep-this')
        receipt = json.loads((self.stage/'applied.json').read_text())
        self.assertIn('user.toto-spoken-test', receipt['before']['server.py']['xattrs_base64'])

if __name__ == '__main__':
    import unittest; unittest.main()
