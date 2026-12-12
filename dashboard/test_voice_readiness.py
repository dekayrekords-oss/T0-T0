import hashlib
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import voice_service


class VoiceReadinessTests(unittest.TestCase):
    def setUp(self):
        voice_service._READY_CACHE = None
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        path_objects = {
            'python_path': root / 'python',
            'renderer_path': root / 'renderer.py',
            'model_path': root / 'model.onnx',
        }
        for path in path_objects.values():
            path.write_bytes(b'placeholder')
        self.paths = {key: str(path) for key, path in path_objects.items()}
        self.config = Path(self.paths['model_path'] + '.json')
        self.model_bytes = b'model-a'
        self.config_bytes = b'config-a'
        Path(self.paths['model_path']).write_bytes(self.model_bytes)
        self.config.write_bytes(self.config_bytes)
        self.patches = [
            patch.object(voice_service, '_paths', return_value=self.paths),
            patch.object(voice_service, 'MODEL_SHA256', hashlib.sha256(self.model_bytes).hexdigest()),
            patch.object(voice_service, 'CONFIG_SHA256', hashlib.sha256(self.config_bytes).hexdigest()),
        ]
        for active in self.patches:
            active.start()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for active in reversed(self.patches):
            active.stop()
        self.tempdir.cleanup()
        voice_service._READY_CACHE = None

    def test_missing_file_is_not_ready_without_dependency_check(self):
        Path(self.paths['renderer_path']).unlink()
        with patch.object(voice_service.subprocess, 'run') as run:
            self.assertFalse(voice_service.status()['ready'])
        run.assert_not_called()

    def test_hash_mismatch_is_not_ready_without_dependency_check(self):
        Path(self.paths['model_path']).write_bytes(b'wrong-model')
        with patch.object(voice_service.subprocess, 'run') as run:
            self.assertFalse(voice_service.status()['ready'])
        run.assert_not_called()

    def test_correct_pins_dependency_check_and_cache(self):
        with patch.object(voice_service.subprocess, 'run') as run:
            self.assertTrue(voice_service.status()['ready'])
            self.assertTrue(voice_service.status()['ready'])
        run.assert_called_once_with(
            [str(self.paths['python_path']), '-c',
             'from piper import PiperVoice; from piper.config import PiperConfig, SynthesisConfig; import onnxruntime'],
            stdin=voice_service.subprocess.DEVNULL, stdout=voice_service.subprocess.DEVNULL,
            stderr=voice_service.subprocess.DEVNULL, timeout=15, check=True)

    def test_dependency_import_failure_and_timeout_are_not_ready(self):
        for error in (subprocess.CalledProcessError(1, 'python'), subprocess.TimeoutExpired('python', 15)):
            with self.subTest(error=type(error).__name__), patch.object(voice_service.subprocess, 'run', side_effect=error):
                self.assertFalse(voice_service.status()['ready'])
                voice_service._READY_CACHE = None

    def test_fingerprint_change_invalidates_ready_cache(self):
        with patch.object(voice_service.subprocess, 'run') as run:
            self.assertTrue(voice_service.status()['ready'])
            Path(self.paths['model_path']).write_bytes(b'model-b')
            with patch.object(voice_service, 'MODEL_SHA256', hashlib.sha256(b'model-b').hexdigest()):
                self.assertTrue(voice_service.status()['ready'])
        self.assertEqual(run.call_count, 2)

    def test_render_reuses_stale_readiness_without_delayed_import_probe(self):
        with patch.object(voice_service.time, 'monotonic', return_value=1), \
                patch.object(voice_service.subprocess, 'run') as run:
            self.assertTrue(voice_service.status()['ready'])
            run.assert_called_once()
        with patch.object(voice_service.time, 'monotonic', return_value=100), \
                patch.dict('os.environ', {'TOTO_ENGLISH_PROVIDER': 'stock'}), \
                patch.object(voice_service.subprocess, 'run', side_effect=AssertionError('slow import must not run')), \
                patch.object(voice_service, 'render_wav', return_value=b'wav') as render:
            self.assertEqual(voice_service.render({'text': 'Hello', 'request_id': uuid.uuid4().hex}), b'wav')
            self.assertEqual(render.call_args.kwargs['timeout_s'], 30)

    def test_render_requires_prior_matching_readiness_without_runtime_probe(self):
        with patch.object(voice_service.subprocess, 'run') as run, \
                patch.object(voice_service, 'render_wav') as render:
            with self.assertRaises(voice_service.RenderUnavailable):
                voice_service.render({'text': 'Hello', 'request_id': uuid.uuid4().hex})
            run.assert_not_called(); render.assert_not_called()
        with patch.object(voice_service.subprocess, 'run'):
            self.assertTrue(voice_service.status()['ready'])
        Path(self.paths['renderer_path']).write_bytes(b'changed renderer')
        with patch.object(voice_service.subprocess, 'run') as run:
            self.assertFalse(voice_service.status(probe_runtime=False)['ready'])
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
