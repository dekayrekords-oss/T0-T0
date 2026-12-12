import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import install_british_voice as installer


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.assets = root / 'assets'; self.assets.mkdir()
        self.renderer = root / 'renderer.py'; self.renderer.write_bytes(b'X = 1\n')
        self.model = b'model'; self.config = b'config'; self.card = b'upstream card\n'
        (self.assets / installer.MODEL_FILE).write_bytes(self.model)
        (self.assets / (installer.MODEL_FILE + '.json')).write_bytes(self.config)
        (self.assets / installer.MODEL_CARD).write_bytes(self.card)
        self.destination = root / 'british-v1'
        self.pins = patch.object(installer, 'MODEL_SHA256', hashlib.sha256(self.model).hexdigest()), patch.object(installer, 'CONFIG_SHA256', hashlib.sha256(self.config).hexdigest())
        for p in self.pins: p.start()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for p in reversed(self.pins): p.stop()
        self.tmp.cleanup()

    def test_success_hashes_modes_and_manifest(self):
        installer.install(self.assets, self.renderer, self.destination)
        self.assertEqual((self.destination.stat().st_mode & 0o777), 0o700)
        for path in self.destination.rglob('*'):
            if path.is_file(): self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        manifest = json.loads((self.destination / 'release-manifest.json').read_text())
        self.assertTrue(manifest['asset_only'])
        self.assertEqual(manifest['default_mode'], 'binary')
        self.assertEqual(manifest['version'], 1)
        for name, digest in manifest['files'].items():
            self.assertEqual(hashlib.sha256((self.destination/name).read_bytes()).hexdigest(), digest)

    def test_bad_asset_fails_before_destination_creation(self):
        (self.assets / installer.MODEL_FILE).write_bytes(b'bad')
        with self.assertRaises(ValueError): installer.install(self.assets, self.renderer, self.destination)
        self.assertFalse(self.destination.exists())

    def test_existing_destination_is_preserved(self):
        self.destination.mkdir(); marker = self.destination / 'keep'; marker.write_bytes(b'x')
        with self.assertRaises(FileExistsError): installer.install(self.assets, self.renderer, self.destination)
        self.assertEqual(marker.read_bytes(), b'x')

    def test_relative_paths_rejected(self):
        with self.assertRaises(ValueError): installer.install('assets', self.renderer, self.destination)

    def test_bad_renderer_and_wrong_destination_rejected_before_creation(self):
        self.renderer.write_bytes(b'def broken(:')
        with self.assertRaises(SyntaxError): installer.install(self.assets, self.renderer, self.destination)
        self.assertFalse(self.destination.exists())
        with self.assertRaises(ValueError): installer.install(self.assets, self.renderer, self.destination.parent/'not-british-v1')

    def test_failed_write_preserves_incomplete_directory_without_manifest(self):
        with patch.object(installer, '_write_private', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(RuntimeError, 'Incomplete asset-only installation retained'):
                installer.install(self.assets, self.renderer, self.destination)
        self.assertTrue(self.destination.is_dir())
        self.assertFalse((self.destination/'release-manifest.json').exists())

    def test_dangling_symlink_destination_is_preserved(self):
        self.destination.symlink_to(self.destination.parent/'absent')
        with self.assertRaises(FileExistsError): installer.install(self.assets, self.renderer, self.destination)
        self.assertTrue(self.destination.is_symlink())

    def test_oversized_or_missing_card_rejected_before_destination(self):
        (self.assets / installer.MODEL_CARD).unlink()
        with self.assertRaises(ValueError): installer.install(self.assets, self.renderer, self.destination)
        self.assertFalse(self.destination.exists())
        (self.assets / installer.MODEL_CARD).write_bytes(b'x' * (installer._SMALL_LIMIT + 1))
        with self.assertRaises(ValueError): installer.install(self.assets, self.renderer, self.destination)
        self.assertFalse(self.destination.exists())


if __name__ == '__main__': unittest.main()
