import copy
import hashlib
import json
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

import verify_claude_apk as verifier


class ApkArtworkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        renderer = self.root / 'display/eye.py'
        renderer.parent.mkdir()
        shutil.copyfile(verifier.ROOT / 'display/eye.py', renderer)
        self.manifest_path = self.root / 'android-companion/app/src/main/assets/claude-eye/manifest.json'
        self.manifest_path.parent.mkdir(parents=True)
        self.manifest = json.loads((verifier.ROOT / self.manifest_path.relative_to(self.root)).read_text())
        # Authored fixture bytes are deliberately not images. This gate proves
        # byte identity against a trusted manifest, not image decode/rendering.
        self.sprite = b'authored fixture artwork'
        self.manifest['files'] = dict.fromkeys(self.manifest['files'], hashlib.sha256(self.sprite).hexdigest())
        self.save_reference()
        self.apk = self.root / 'fixture.apk'

    def save_reference(self):
        self.manifest_path.write_text(json.dumps(self.manifest))

    def build(self, *, change=None, skip=None, extra=None, manifest=None, symlink=None,
              nul_name=None, manifest_raw=None):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(self.apk, 'w', zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(verifier.PREFIX + 'manifest.json', manifest_raw if manifest_raw is not None
                                 else json.dumps(self.manifest if manifest is None else manifest))
                for name in self.manifest['files']:
                    if name == skip:
                        continue
                    if name == nul_name:
                        info = zipfile.ZipInfo(verifier.PREFIX + name)
                        # Assign AFTER construction, otherwise the writer
                        # itself truncates the filename before it reaches ZIP.
                        info.filename += '\x00suffix'
                        archive.writestr(info, self.sprite)
                    elif name == symlink:
                        info = zipfile.ZipInfo(verifier.PREFIX + name)
                        info.create_system = 3
                        info.external_attr = (stat.S_IFLNK | 0o777) << 16
                        archive.writestr(info, self.sprite)
                    else:
                        archive.writestr(verifier.PREFIX + name,
                                         b'changed' if name == change else self.sprite)
                if extra:
                    archive.writestr(extra, self.sprite)

    def check(self):
        return verifier.verify(self.apk, reference_root=self.root)

    def test_exact_inventory_is_verified_without_extraction_or_installation(self):
        self.build()
        before = sorted(str(path.relative_to(self.root)) for path in self.root.rglob('*'))
        result = self.check()
        self.assertEqual(result['verified_sprites'], 300)
        self.assertEqual(result['original_animation_states'], 45)
        self.assertFalse(result['installation_performed'])
        self.assertFalse(result['runtime_or_physical_acceptance'])
        self.assertEqual(result['apk_sha256'], hashlib.sha256(self.apk.read_bytes()).hexdigest())
        self.assertEqual(before, sorted(str(path.relative_to(self.root)) for path in self.root.rglob('*')))

    def test_modified_sprite_rejected_even_with_self_consistent_apk_manifest(self):
        name = next(iter(self.manifest['files']))
        forged = copy.deepcopy(self.manifest)
        forged['files'][name] = hashlib.sha256(b'changed').hexdigest()
        self.build(change=name, manifest=forged)
        with self.assertRaises(ValueError): self.check()
        self.build(change=name)
        with self.assertRaises(ValueError): self.check()

    def test_missing_extra_and_duplicate_members_rejected(self):
        name = next(iter(self.manifest['files']))
        for kwargs in (dict(skip=name), dict(extra=verifier.PREFIX + 'replacement.png'),
                       dict(extra=verifier.PREFIX + name), dict(extra=verifier.PREFIX[:-1])):
            with self.subTest(kwargs=kwargs):
                self.build(**kwargs)
                with self.assertRaises(ValueError): self.check()

    def test_nul_truncation_cannot_alias_an_approved_asset(self):
        name = next(iter(self.manifest['files']))
        self.build(nul_name=name)
        with zipfile.ZipFile(self.apk) as archive:
            entry = archive.getinfo(verifier.PREFIX + name)
            self.assertEqual(entry.filename, verifier.PREFIX + name)
            self.assertEqual(entry.orig_filename, entry.filename + '\x00suffix')
            self.assertEqual(archive.read(entry), self.sprite)
        with self.assertRaisesRegex(ValueError, 'truncated'): self.check()

    def test_semantically_equal_but_reformatted_manifest_is_not_byte_identical(self):
        changed = json.dumps(self.manifest, indent=2)
        self.assertEqual(json.loads(changed), self.manifest)
        self.assertNotEqual(changed.encode(), self.manifest_path.read_bytes())
        self.build(manifest_raw=changed)
        with self.assertRaisesRegex(ValueError, 'provenance'): self.check()

    def test_local_header_name_must_match_central_directory(self):
        self.build()
        name = verifier.PREFIX + next(iter(self.manifest['files']))
        with zipfile.ZipFile(self.apk) as archive:
            offset = archive.getinfo(name).header_offset + 30
        raw = bytearray(self.apk.read_bytes())
        self.assertEqual(raw[offset:offset + len(name)], name.encode())
        raw[offset + len(name) - 1] = 0
        self.apk.write_bytes(raw)
        with self.assertRaises(zipfile.BadZipFile): self.check()

    def test_unsafe_member_and_artwork_symlink_rejected(self):
        for extra in ('../escape', '/absolute', 'assets\\face.png', 'assets/./face.png'):
            self.build(extra=extra)
            with self.subTest(extra=extra), self.assertRaises(ValueError): self.check()
        self.build(symlink=next(iter(self.manifest['files'])))
        with self.assertRaises(ValueError): self.check()

    def test_provenance_types_counts_and_authority_rejected(self):
        for key, value in (('schema_version', True), ('reaction_count', 299),
                           ('actuator_authority', True), ('renderer', 'replacement.py')):
            forged = copy.deepcopy(self.manifest); forged[key] = value
            self.build(manifest=forged)
            with self.subTest(key=key), self.assertRaises(ValueError): self.check()

    def test_duplicate_json_keys_are_not_accepted(self):
        with self.assertRaises(ValueError): verifier._json(b'{"files":{},"files":{}}')

    def test_renderer_and_reference_inventory_drift_rejected(self):
        self.build()
        self.manifest['files']['replacement.png'] = '0' * 64
        self.save_reference()
        with self.assertRaises(ValueError): self.check()
        (self.root / 'display/eye.py').write_text('changed renderer')
        with self.assertRaises(ValueError): self.check()

    def test_bounded_file_and_member_limits(self):
        self.build()
        with patch.object(verifier, 'MAX_APK', 4), self.assertRaises(ValueError): self.check()
        with patch.object(verifier, 'MAX_SPRITE', 4), self.assertRaises(ValueError): self.check()
        with patch.object(verifier, 'MAX_MANIFEST', 4), self.assertRaises(ValueError): self.check()

    def test_apk_symlink_and_directory_rejected(self):
        self.build()
        link = self.root / 'link.apk'; link.symlink_to(self.apk)
        with self.assertRaises(OSError): verifier.verify(link, reference_root=self.root)
        with self.assertRaises((OSError, ValueError)):
            verifier.verify(self.root, reference_root=self.root)


if __name__ == '__main__':
    unittest.main()
