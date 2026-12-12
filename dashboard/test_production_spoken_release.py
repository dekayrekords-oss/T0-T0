import os
from pathlib import Path
import tempfile
import unittest

from dashboard.production_spoken_release import build_release, preflight_release, EXPECTED
from dashboard.subscriber_startup_patch import build_candidate

ROOT = Path(__file__).resolve().parents[1]
BEFORE = ROOT / 'output/spoken-readiness-20261017.2LZ8t2HK/live-before'
FROZEN = ROOT / 'output/spoken-production-merge-20261017.CvG0evaH/candidate'


class ReleaseTests(unittest.TestCase):
    def files(self):
        return build_release((BEFORE / 'companion.py').read_bytes(),
            build_candidate((BEFORE / 'server.py').read_bytes()),
            (ROOT / 'dashboard/production_spoken.py').read_bytes(),
            (FROZEN / 'spoken_client.py').read_bytes())

    def test_new_diagnostics_client_cannot_silently_change_frozen_production_release(self):
        # The deployed release is immutable. A newer workspace candidate needs
        # its own reviewed release; do not relax EXPECTED to make this pass.
        with self.assertRaises(ValueError):
            build_release((BEFORE / 'companion.py').read_bytes(),
                build_candidate((BEFORE / 'server.py').read_bytes()),
                (ROOT / 'dashboard/production_spoken.py').read_bytes(),
                (ROOT / 'dashboard/spoken_client.py').read_bytes())

    def populate(self, directory):
        root = Path(directory).resolve() / 'candidate'
        root.mkdir(mode=0o700)
        for name, raw in self.files().items():
            (root / name).write_bytes(raw)
        return root

    def test_complete_composition_and_preflight(self):
        self.assertEqual(set(self.files()), set(EXPECTED))
        with tempfile.TemporaryDirectory() as d:
            result = preflight_release(self.populate(d))
        self.assertTrue(result['candidate_only'])
        self.assertFalse(result['installed_live'])
        self.assertEqual(result['files'], EXPECTED)

    def test_wrong_helper_or_client_aborts_composition(self):
        for adapter, client in ((b'', (ROOT / 'dashboard/spoken_client.py').read_bytes()),
                                ((ROOT / 'dashboard/production_spoken.py').read_bytes(), b'# drift')):
            with self.assertRaises(ValueError):
                build_release((BEFORE / 'companion.py').read_bytes(),
                    build_candidate((BEFORE / 'server.py').read_bytes()), adapter, client)

    def test_missing_helper_extra_file_or_source_drift_refused(self):
        for change in ('missing', 'extra', 'drift'):
            with tempfile.TemporaryDirectory() as d:
                root = self.populate(d)
                if change == 'missing': (root / 'production_spoken.py').unlink()
                elif change == 'extra': (root / 'unexpected.py').write_bytes(b'# not approved')
                else: (root / 'spoken_client.py').write_bytes(b'# drift')
                with self.assertRaises(ValueError): preflight_release(root)

    def test_symlink_hardlink_and_writable_payload_refused(self):
        for change in ('symlink', 'hardlink', 'writable'):
            with tempfile.TemporaryDirectory() as d:
                root = self.populate(d)
                target = root / 'production_spoken.py'
                if change == 'writable': target.chmod(0o666)
                else:
                    other = root.parent / 'other.py'
                    target.rename(other)
                    if change == 'symlink': target.symlink_to(other)
                    else: os.link(other, target)
                with self.assertRaises((OSError, ValueError)): preflight_release(root)

    def test_nonprivate_directory_and_alias_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = self.populate(d)
            root.chmod(0o755)
            with self.assertRaises(ValueError): preflight_release(root)
            root.chmod(0o700)
            alias = root.parent / 'alias'
            alias.symlink_to(root, target_is_directory=True)
            with self.assertRaises(ValueError): preflight_release(alias)


if __name__ == '__main__':
    unittest.main()
