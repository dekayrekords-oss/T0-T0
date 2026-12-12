import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import claude_static_patch as patcher


class ClaudeStaticPatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.before = self.root / 'before'; self.before.mkdir()
        self.stage = self.root / 'stage'
        self.css = self.root / 'new.css'; self.css.write_text('/* original art fixture */')
        self.js = self.root / 'sprites.js'; self.js.write_text('/* inert sprite fixture */')
        # An unrelated live-only section must survive preparation byte for byte.
        (self.before / 'index.html').write_text('LIVE-ONLY-SENTINEL\n' + '\n'.join(old for old, _ in patcher.HTML_EDITS))
        (self.before / 'companion.js').write_text('\n'.join(old for old, _ in patcher.JS_EDITS))
        (self.before / 'character.css').write_text('before-css')
        (self.before / 'server.py').write_text('PRESERVE-SERVER')

    def prepare(self):
        return patcher.prepare(self.before, self.stage, self.css, self.js)

    def test_prepare_preserves_unrelated_live_html_and_only_three_assets(self):
        manifest = self.prepare()
        self.assertEqual(set(manifest), set(patcher.NAMES))
        self.assertEqual(set(p.name for p in self.stage.iterdir()), set(patcher.NAMES) | {'manifest.json'})
        self.assertTrue((self.stage / 'index.html').read_text().startswith('LIVE-ONLY-SENTINEL\n'))
        self.assertNotIn('phone-link', (self.stage / 'index.html').read_text())
        self.assertEqual((self.before / 'server.py').read_text(), 'PRESERVE-SERVER')

    def test_prepare_rejects_duplicate_or_changed_fragment(self):
        with (self.before / 'index.html').open('a') as stream:
            stream.write(patcher.HTML_EDITS[0][0])
        with self.assertRaises(ValueError): self.prepare()
        self.assertFalse(self.stage.exists())

    def test_prepare_refuses_existing_destination(self):
        self.stage.mkdir()
        with self.assertRaises(ValueError): self.prepare()

    def test_apply_backup_exact_hashes_modes_and_preserved_server(self):
        manifest = self.prepare()
        original = {n: (self.before / n).read_bytes() for n in patcher.NAMES}
        (self.before / 'index.html').chmod(0o640)
        after = patcher.apply(self.stage, self.before)
        self.assertEqual(after, {n: manifest[n]['after'] for n in patcher.NAMES})
        for name in patcher.NAMES:
            self.assertEqual((self.stage / 'live-before' / name).read_bytes(), original[name])
        self.assertEqual((self.before / 'index.html').stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.before / 'server.py').read_text(), 'PRESERVE-SERVER')
        with self.assertRaises(ValueError): patcher.apply(self.stage, self.before)

    def test_live_drift_refused_before_any_write(self):
        self.prepare()
        (self.before / 'index.html').write_text('CONCURRENT-EDIT')
        original = {n: (self.before / n).read_bytes() for n in patcher.NAMES}
        with self.assertRaises(ValueError): patcher.apply(self.stage, self.before)
        self.assertEqual(original, {n: (self.before / n).read_bytes() for n in patcher.NAMES})
        self.assertFalse((self.stage / 'live-before').exists())

    def test_stage_tamper_refused_before_any_write(self):
        self.prepare(); (self.stage / 'companion.js').write_text('TAMPERED')
        original = {n: (self.before / n).read_bytes() for n in patcher.NAMES}
        with self.assertRaises(ValueError): patcher.apply(self.stage, self.before)
        self.assertEqual(original, {n: (self.before / n).read_bytes() for n in patcher.NAMES})

    def test_symlink_and_unexpected_inventory_refused(self):
        self.prepare()
        target = self.before / 'index.html'; target.rename(self.root / 'linked.html')
        target.symlink_to(self.root / 'linked.html')
        with self.assertRaises(ValueError): patcher.apply(self.stage, self.before)
        self.assertFalse((self.stage / 'live-before').exists())
        manifest = json.loads((self.stage / 'manifest.json').read_text()); manifest['server.py'] = {}
        (self.stage / 'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaises(ValueError): patcher.apply(self.stage, self.before)

    def test_bundle_is_idempotent_and_rejects_corrupt_boundary(self):
        built = patcher.bundle('CORE', 'GENERATED')
        self.assertEqual(patcher.bundle(built, 'GENERATED'), built)
        with self.assertRaises(ValueError): patcher.bundle(built + 'UNRELATED TRAILING WORK', 'NEW')

    def test_partial_replace_failure_restores_prior_files(self):
        self.prepare()
        original = {n: (self.before / n).read_bytes() for n in patcher.NAMES}
        real_replace = patcher.os.replace
        calls = 0
        def fail_second(source, destination):
            nonlocal calls
            calls += 1
            if calls == 2: raise OSError('injected replace failure')
            return real_replace(source, destination)
        with patch.object(patcher.os, 'replace', side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, 'restored=character.css; recovery_blocked='):
                patcher.apply(self.stage, self.before)
        self.assertEqual(original, {n: (self.before / n).read_bytes() for n in patcher.NAMES})
        self.assertFalse(list(self.before.glob('.claude-static-*')))

    def test_rollback_preserves_concurrent_edit_instead_of_overwriting_it(self):
        self.prepare()
        real_replace = patcher.os.replace
        calls = 0
        def concurrent_edit(source, destination):
            nonlocal calls
            calls += 1
            if calls == 2:
                (self.before / 'character.css').write_text('OTHER-WINDOW-EDIT')
                raise OSError('injected replace failure')
            return real_replace(source, destination)
        with patch.object(patcher.os, 'replace', side_effect=concurrent_edit):
            with self.assertRaisesRegex(RuntimeError, 'recovery_blocked=character.css'):
                patcher.apply(self.stage, self.before)
        self.assertEqual((self.before / 'character.css').read_text(), 'OTHER-WINDOW-EDIT')
        self.assertEqual((self.stage / 'live-before' / 'character.css').read_text(), 'before-css')

    def test_preparation_failure_leaves_live_unchanged_and_requires_fresh_stage(self):
        self.prepare()
        original = {n: (self.before / n).read_bytes() for n in patcher.NAMES}
        with patch.object(patcher.os, 'fchown', side_effect=OSError('injected metadata failure')):
            with self.assertRaises(OSError): patcher.apply(self.stage, self.before)
        self.assertEqual(original, {n: (self.before / n).read_bytes() for n in patcher.NAMES})
        self.assertFalse(list(self.before.glob('.claude-static-*')))
        with self.assertRaises(FileExistsError): patcher.apply(self.stage, self.before)
        self.stage = self.root / 'fresh-stage'
        manifest = self.prepare()
        self.assertEqual(patcher.apply(self.stage, self.before), {n: manifest[n]['after'] for n in patcher.NAMES})


if __name__ == '__main__':
    unittest.main()
