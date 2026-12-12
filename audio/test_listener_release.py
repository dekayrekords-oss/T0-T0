import hashlib
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audio.listener_release import DROPIN, MAX_FILE, RUNTIME, TESTS, _read_source, build_release, handover_text

REPO = Path(__file__).resolve().parents[1]
VERSION = '/home/robot/robot-data/listener-pipeline.test'


class ListenerReleaseTests(unittest.TestCase):
    def test_package_extract_manifest_and_inert_dropin(self):
        with tempfile.TemporaryDirectory() as td:
            trial = Path(td) / 'trial.py'
            trial.write_text('# inert fixture\n')
            result = build_release(REPO, Path(td) / 'out', fixture_source=trial, version_root=VERSION)
            with tarfile.open(result["archive"], "r:gz") as tar:
                names = tar.getnames()
                self.assertEqual(len(names), len(set(names)))
                manifest = json.loads(tar.extractfile('release/MANIFEST.json').read())
                self.assertFalse(manifest['installed'])
                self.assertEqual(set(names), {'release/MANIFEST.json'} |
                                 {'release/' + row['path'] for row in manifest['files']})
                for row in manifest['files']:
                    data = tar.extractfile('release/' + row['path']).read()
                    self.assertEqual(len(data), row['size'])
                    self.assertEqual(hashlib.sha256(data).hexdigest(), row['sha256'])
                text = tar.extractfile('release/' + DROPIN).read().decode()
                self.assertIn("UNINSTALLED", text)
                self.assertIn('ExecStart=\nExecStart=/usr/bin/python3 -B ' + VERSION, text)
                start = next(line.split('=', 1)[1] for line in text.splitlines()
                             if line.startswith('ExecStart=/'))
                argv = shlex.split(start)
                self.assertEqual(argv[argv.index('--playback-lease') + 1], '/run/toto-audio/playback.lock')
                self.assertEqual(argv[argv.index('--microphone-lock') + 1], '/run/toto-audio/microphone.lock')
                self.assertIn('--spoken-backend', argv)
                self.assertIn('RuntimeDirectory=toto-audio\nRuntimeDirectoryMode=0700', text)
                self.assertNotIn('--presentation-bridge', text)
                self.assertNotIn('/home/robot/robot-setup', text)
                self.assertNotIn('[Install]', text)
            self.assertEqual(len(manifest["files"]), len(RUNTIME) + len(TESTS) + 2)
            self.assertNotIn("audio/toto_audio_io.py", [x["path"] for x in manifest["files"]])
            self.assertEqual((Path(td) / 'out').stat().st_mode & 0o777, 0o700)

    def test_fresh_output_fence(self):
        with tempfile.TemporaryDirectory() as td:
            fixture = Path(td) / "synthetic_pipeline_trial.py"; fixture.write_text("x")
            out = Path(td) / "out"; out.mkdir()
            with self.assertRaises(FileExistsError):
                build_release(REPO, out, fixture_source=fixture, version_root=VERSION)
            dangling = Path(td) / 'dangling'
            dangling.symlink_to(Path(td) / 'absent')
            with self.assertRaises(FileExistsError):
                build_release(REPO, dangling, fixture_source=fixture, version_root=VERSION)

    def test_deterministic_archive(self):
        with tempfile.TemporaryDirectory() as td:
            fixture = Path(td) / "synthetic_pipeline_trial.py"; fixture.write_text("x")
            results = [build_release(REPO, Path(td) / name, fixture_source=fixture, version_root=VERSION)
                       for name in ('one', 'two')]
            self.assertEqual(Path(results[0]['archive']).read_bytes(), Path(results[1]['archive']).read_bytes())

    def test_fixture_symlink_oversize_and_nonregular_rejected_retaining_private_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real = root / 'real.py'; real.write_text('x')
            link = root / 'link.py'; link.symlink_to(real)
            large = root / 'large.py'; large.write_bytes(b'x' * (MAX_FILE + 1))
            fifo = root / 'fifo'; os.mkfifo(fifo)
            for i, fixture in enumerate((link, large, fifo)):
                out = root / ('out' + str(i))
                with self.assertRaises((ValueError, OSError)):
                    build_release(REPO, out, fixture_source=fixture, version_root=VERSION)
                self.assertTrue(out.is_dir())
                self.assertEqual(out.stat().st_mode & 0o777, 0o700)
                self.assertFalse((out / 'listener-candidate.tar.gz').exists())

    def test_version_root_injection_and_traversal_rejected_before_writes(self):
        for value in ('/tmp/not-a-release', '/home/robot/robot-data/../escape',
                      '/home/robot/robot-data/release\nExecStart=evil',
                      '/home/robot/robot-data/release name', '/home/robot/robot-data/r%u',
                      '/home/robot/robot-data//r', '/home/robot/robot-data/./r', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                handover_text(value)

    def test_source_growth_is_detected(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / 'source'; source.write_bytes(b'x')
            original = os.fstat
            count = [0]
            def changing(fd):
                value = original(fd)
                count[0] += 1
                if count[0] == 1:
                    with source.open('ab') as stream:
                        stream.write(b'y')
                return value
            with mock.patch('audio.listener_release.os.fstat', side_effect=changing):
                with self.assertRaises(ValueError):
                    _read_source(source)

    def test_isolated_extracted_runtime_closure_imports_without_hardware(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fixture = root / 'trial.py'; fixture.write_text('# inert\n')
            result = build_release(REPO, root / 'bundle', fixture_source=fixture, version_root=VERSION)
            dest = root / 'extract'; dest.mkdir()
            with tarfile.open(result['archive'], 'r:gz') as tar:
                for member in tar.getmembers():
                    self.assertTrue(member.isfile())
                    self.assertNotIn('..', Path(member.name).parts)
                    path = dest / member.name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(tar.extractfile(member).read())
            code = """import importlib,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]).resolve();sys.path.insert(0,str(root))
def denied(*a,**k):raise RuntimeError('unexpected child on import')
subprocess.Popen=denied
for name in ('audio.companion_listener','audio.listener_chat','audio.droid_motifs','audio.voice_output','audio.presentation_client','reactions.sounds','reactions.publication'):
 m=importlib.import_module(name)
 if root not in pathlib.Path(m.__file__).parents:raise RuntimeError('escaped closure')
from audio.companion_listener import voice_runtime_paths
renderer=pathlib.Path(voice_runtime_paths()['renderer_path'])
if renderer != root/'audio'/'original_british_tts.py' or not renderer.is_file():raise RuntimeError('external renderer selected')
if {'toto_audio_io','audio.toto_audio_io','pcm_playback'}&sys.modules.keys():raise RuntimeError('legacy controller imported')
"""
            subprocess.run([sys.executable, '-I', '-B', '-c', code, str(dest / 'release')],
                           cwd=str(dest), check=True, timeout=10,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)


if __name__ == "__main__":
    unittest.main()
