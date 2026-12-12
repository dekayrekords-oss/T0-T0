import unittest
from pathlib import Path
from unittest.mock import patch

import companion_listener


class SpokenServiceContractTests(unittest.TestCase):
    def test_renderer_follows_the_listener_release_not_the_external_asset_install(self):
        local = companion_listener.voice_runtime_paths()
        self.assertEqual(Path(local['renderer_path']),
                         Path(companion_listener.__file__).resolve().with_name('original_british_tts.py'))
        self.assertTrue(Path(local['renderer_path']).is_file())
        self.assertEqual(local['python_path'], '/home/robot/robot-data/llm-bench/speech-venv/bin/python')
        self.assertEqual(local['model_path'], '/home/robot/robot-data/toto-voice/british-v1/voice/'
                         'en_GB-northern_english_male-medium.onnx')
        with patch.object(companion_listener, '__file__', '/fresh/release/audio/companion_listener.py'):
            # Missing release code is NOT permission to select the old renderer.
            self.assertEqual(companion_listener.voice_runtime_paths()['renderer_path'],
                             '/fresh/release/audio/original_british_tts.py')

    def test_candidate_unit_selects_spoken_backend_and_stable_lock(self):
        unit = (Path(__file__).with_name('toto-companion-listener.service')).read_text()
        self.assertIn('--spoken-backend', unit)
        self.assertIn('--microphone-lock /run/toto-audio/microphone.lock', unit)
        self.assertIn('RuntimeDirectory=toto-audio\n', unit)
        self.assertIn('RuntimeDirectoryMode=0700\n', unit)
        self.assertIn('ReadWritePaths=/run/toto-audio', unit)
        self.assertNotIn('/run/user/1000', unit)


if __name__ == '__main__':
    unittest.main()
