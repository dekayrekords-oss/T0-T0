import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from audio import listener_handover as h
from audio.listener_release import build_release, DROPIN, RUNTIME, TESTS, TRIAL, handover_text

REPO = Path(__file__).resolve().parents[1]
VERSION = '/home/robot/robot-data/listener-preparation.test'


class HandoverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        fixture = self.base / 'fixture.py'
        fixture.write_text('# inert synthetic fixture\n')
        build_release(REPO, self.base / 'built', fixture_source=fixture, version_root=VERSION)
        self.root = self.base / 'built/release'
        self.manifest_path = self.root / 'MANIFEST.json'
        self.manifest = json.loads(self.manifest_path.read_bytes())
        self.number = 0

    def tearDown(self):
        self.tmp.cleanup()

    def pin(self):
        return hashlib.sha256(self.manifest_path.read_bytes()).hexdigest()

    def save_manifest(self):
        self.manifest_path.write_text(json.dumps(self.manifest))

    def prepare(self, **kwargs):
        self.number += 1
        args = dict(candidate_root=self.root, stage=self.base / ('stage' + str(self.number)),
                    expected_manifest_sha256=self.pin())
        args.update(kwargs)
        return h.prepare_handover(**args)

    def reject(self, **kwargs):
        with self.assertRaises((ValueError, OSError)):
            self.prepare(**kwargs)

    def test_actual_producer_snapshot_and_permissions(self):
        intent = self.prepare()
        self.assertFalse(intent['installed'])
        self.assertFalse(intent['owner_release_proof'])
        self.assertFalse(intent['same_uid_mutation_prevented'])
        self.assertFalse(intent['crash_durability_guaranteed'])
        self.assertEqual(intent['live_service_actions'], 0)
        stage = self.base / 'stage1'
        for original in self.root.rglob('*'):
            copied = stage / 'payload' / original.relative_to(self.root)
            if original.is_file():
                self.assertEqual(copied.read_bytes(), original.read_bytes())
                self.assertEqual(stat.S_IMODE(copied.stat().st_mode), 0o600)
            else:
                self.assertEqual(stat.S_IMODE(copied.stat().st_mode), 0o700)
        saved = (stage / 'payload' / DROPIN).read_bytes()
        (self.root / DROPIN).write_text('changed after snapshot')
        self.assertEqual((stage / 'payload' / DROPIN).read_bytes(), saved)

    def test_literal_trusted_policy_matches_producer(self):
        self.assertEqual(h.PAYLOAD, set(RUNTIME + TESTS + (TRIAL, DROPIN)))
        for version in (VERSION, '/home/robot/robot-data/parent/release-1.2'):
            self.assertEqual(h._dropin(version), handover_text(version).encode())

    def test_candidate_namespace_policy_is_never_imported(self):
        marker = self.base / 'candidate-executed'
        (self.root / 'audio/listener_release.py').write_text(
            'from pathlib import Path\nPath(' + repr(str(marker)) + ').touch()\n'
            'raise RuntimeError("candidate policy executed")\n')
        code = ('import sys; import audio.listener_handover as h; '
                '\nif h.__file__ != sys.argv[4]: raise RuntimeError("unexpected tool module")'
                '\ntry: h.prepare_handover(sys.argv[1],sys.argv[2],expected_manifest_sha256=sys.argv[3])'
                '\nexcept ValueError: sys.exit(0)\nelse: sys.exit(2)')
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=str(self.root) + os.pathsep + str(REPO))
        prefix = [sys.executable] + (['-O'] if sys.flags.optimize else [])
        result = subprocess.run(prefix + ['-B', '-c', code, str(self.root),
            str(self.base / 'namespace-stage'), self.pin(), str(Path(h.__file__))],
            cwd=self.base, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertFalse(marker.exists())

    def test_wrong_digest_retains_private_failure_without_intent(self):
        self.reject(expected_manifest_sha256='0' * 64)
        stage = self.base / 'stage1'
        self.assertTrue(stage.is_dir())
        self.assertEqual(stat.S_IMODE(stage.stat().st_mode), 0o700)
        self.assertFalse((stage / 'intent.json').exists())

    def test_invalid_digest_rejected_before_stage(self):
        for value in (None, '', 'A' * 64, 'z' * 64, '1' * 63):
            with self.subTest(value=value):
                self.reject(expected_manifest_sha256=value)
                self.assertFalse((self.base / ('stage' + str(self.number))).exists())

    def test_duplicate_manifest_path(self):
        self.manifest['files'][1] = self.manifest['files'][0]
        self.save_manifest()
        self.reject()

    def test_incomplete_manifest(self):
        self.manifest['files'].pop()
        self.save_manifest()
        self.reject()

    def test_missing_payload(self):
        (self.root / self.manifest['files'][0]['path']).unlink()
        self.reject()

    def test_unexpected_file_and_empty_directory(self):
        for name, directory in (('extra.py', False), ('empty', True)):
            p = self.root / name
            p.mkdir() if directory else p.write_text('extra')
            self.reject()
            p.rmdir() if directory else p.unlink()

    def test_path_aliases_and_traversal(self):
        for value in ('../outside', '/tmp/outside', 'audio/./companion_listener.py',
                      'audio//companion_listener.py', 'audio\\companion_listener.py', None, []):
            with self.subTest(value=value):
                self.manifest['files'][0]['path'] = value
                self.save_manifest()
                self.reject()

    def test_noncanonical_absolute_paths_rejected_before_stage(self):
        for value in ('/' + str(self.root), str(self.root) + '/',
                      str(self.root) + '/.', str(self.root).encode(), 'relative'):
            with self.subTest(value=value):
                self.reject(candidate_root=value)
                self.assertFalse((self.base / ('stage' + str(self.number))).exists())

    def test_strict_schema_and_entry_types(self):
        original = json.loads(self.manifest_path.read_bytes())
        for mutate in (lambda m: m.update(schema_version=True),
                       lambda m: m.update(installed=0), lambda m: m.update(extra=True),
                       lambda m: m['files'][0].update(size=True),
                       lambda m: m['files'][0].update(extra='ignored'),
                       lambda m: m['files'][0].update(sha256='Z' * 64)):
            self.manifest = json.loads(json.dumps(original))
            mutate(self.manifest)
            self.save_manifest()
            self.reject()

    def test_duplicate_keys_malformed_and_nonfinite_json(self):
        raw = self.manifest_path.read_text()
        for value in ('[]', '{broken', raw.replace('"schema_version": 1',
                      '"schema_version": 1, "schema_version": 1'),
                      raw.replace('"schema_version": 1', '"schema_version": NaN')):
            self.manifest_path.write_text(value)
            self.reject()

    def test_changed_payload_hash_and_size(self):
        path = self.root / self.manifest['files'][0]['path']
        path.write_bytes(path.read_bytes() + b'change')
        self.reject()

    def test_changed_dropin_with_matching_hash_is_rejected(self):
        path = self.root / DROPIN
        raw = path.read_bytes() + b'Environment=EXTRA=1\n'
        path.write_bytes(raw)
        row = next(row for row in self.manifest['files'] if row['path'] == DROPIN)
        row.update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        self.save_manifest()
        self.reject()

    def test_version_root_unit_injection(self):
        self.manifest['version_root'] = VERSION + '\nExecStart=anything'
        self.save_manifest()
        self.reject()

    def test_fifo_manifest_does_not_block(self):
        pin = self.pin()
        self.manifest_path.unlink()
        os.mkfifo(self.manifest_path)
        code = ('import sys; from audio.listener_handover import prepare_handover; '
                '\ntry: prepare_handover(sys.argv[1], sys.argv[2], expected_manifest_sha256=sys.argv[3])'
                '\nexcept (ValueError,OSError): sys.exit(0)\nelse: sys.exit(2)')
        prefix = [sys.executable] + (['-O'] if sys.flags.optimize else [])
        result = subprocess.run(prefix + ['-B', '-c', code, str(self.root),
                                 str(self.base / 'fifo-stage'), pin], cwd=REPO,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_symlinked_file_and_directory(self):
        file = self.root / 'synthetic_pipeline_trial.py'
        outside = self.base / 'outside'
        file.rename(outside)
        file.symlink_to(outside)
        self.reject()
        file.unlink()
        outside.rename(file)
        directory = self.root / 'audio'
        directory.rename(self.base / 'elsewhere')
        directory.symlink_to(self.base / 'elsewhere', target_is_directory=True)
        self.reject()

    def test_symlink_ancestor_candidate_and_stage(self):
        alias = self.base / 'alias'
        alias.symlink_to(self.base / 'built', target_is_directory=True)
        self.reject(candidate_root=alias / 'release')
        self.reject(stage=alias / 'stage')

    def test_hardlink_payload(self):
        file = self.root / 'synthetic_pipeline_trial.py'
        os.link(file, self.base / 'hardlink')
        self.reject()

    def test_reused_and_dangling_stages(self):
        target = self.base / 'fixed-stage'
        self.prepare(stage=target)
        self.reject(stage=target)
        dangling = self.base / 'dangling'
        dangling.symlink_to(self.base / 'absent')
        self.reject(stage=dangling)

    def test_stage_inside_candidate_never_mutates_source(self):
        before = sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*'))
        for stage in (self.root, self.root / 'new-stage', self.root / 'audio/new-stage'):
            self.reject(stage=stage)
        self.assertEqual(before, sorted(str(p.relative_to(self.root))
                                        for p in self.root.rglob('*')))

    def test_unowned_or_public_source_and_stage_parent(self):
        self.root.chmod(0o755)
        self.reject()
        self.root.chmod(0o700)
        public = self.base / 'public'
        public.mkdir(mode=0o755)
        self.reject(stage=public / 'stage')
        original = os.fstat
        def foreign(fd):
            info = original(fd)
            if info.st_ino == self.root.stat().st_ino:
                return SimpleNamespace(st_uid=os.geteuid() + 1, st_mode=info.st_mode)
            return info
        with mock.patch.object(h.os, 'fstat', side_effect=foreign):
            self.reject()

    def test_payload_permissions_and_size_limit(self):
        file = self.root / 'synthetic_pipeline_trial.py'
        file.chmod(0o666)
        self.reject()
        file.chmod(0o600)
        file.write_bytes(b'x' * (h.MAX_FILE + 1))
        self.reject()

    def test_total_snapshot_bound(self):
        with mock.patch.object(h, 'MAX_TOTAL', 1):
            self.reject()

    def test_file_metadata_change_is_rejected(self):
        original = os.fstat
        calls = [0]
        with h._directory(self.root) as root:
            def changing(fd):
                info = original(fd)
                if stat.S_ISREG(info.st_mode):
                    calls[0] += 1
                    if calls[0] == 2:
                        return SimpleNamespace(**{key: getattr(info, key) +
                            (1 if key == 'st_mtime_ns' else 0) for key in
                            ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')})
                return info
            with mock.patch.object(h.os, 'fstat', side_effect=changing), self.assertRaises(ValueError):
                h._regular(root, 'synthetic_pipeline_trial.py')

    def test_mutation_apis_never_inspect_arguments_or_touch_files(self):
        class NeverResolve:
            def __fspath__(self):
                raise AssertionError('argument inspected')
        before = self.pin()
        for action in (h.apply_handover, h.rollback_handover):
            with self.assertRaises(RuntimeError):
                action(NeverResolve(), NeverResolve(), object())
        self.assertEqual(self.pin(), before)
        self.assertFalse((self.base / 'stage1').exists())


if __name__ == '__main__':
    unittest.main()
