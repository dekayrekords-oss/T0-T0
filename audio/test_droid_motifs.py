import hashlib
import os
import subprocess
import sys
import unittest

import droid_motifs as motifs


HASHES_48K = {
    'hello': 'cead32221f07c5aa4f22115fae118de58907818a4b186f9796fdf363bfbc03a9',
    'curious': 'b7e359cebd60fb7d88e456d605229eed70b36a7ba50a3d03122a60896c9853b4',
    'happy': 'caa33a466fa1522aeb8c3f40b303130d6ac975c9ea8ae6e31f26a209e9580400',
    'delighted': 'caa33a466fa1522aeb8c3f40b303130d6ac975c9ea8ae6e31f26a209e9580400',
    'drive': '35fe36141293ec6fb347bd10e99f8ee6987385014daf7e558bb1e71460fc5aff',
    'obstacle': '6e97902d63a58e88cdbe3d787a750bac0d81afb6eebda87722699e7d74aaeddd',
    'stuck': '2ddbd6aac51dcee98a5a86cbee10d27a88f68e99d2e43fcf8c4e5ea43131d206',
    'yes': 'c196ff90eab19f171d818795a038516139f8f32e299fd8d55016c083387fc49d',
    'no': '9d1a054df601fae50b8889619a69c42644f11a67fb3bb7f6f63c64d22b34e023',
    'listen': 'a8b939559c16b3275b29cece31cd9e0e242b5fe5fe7c855b39e08dcf805fe1c1',
    'think': 'c70b1c7f05a00419b7da8a7794ed0b02a5cf80ffb5af058fc5d88abbd0b706cc',
    'battery': '536db13e83ac73b4237e01fd75a4fdfee67d04bc1ee0bd9571a163192d9bb522',
    'sleepy': '72b015054e7a4836de8517d3fbaaabe5458036139dd6557a4fcaa8c4285b7088',
    'bye': '74e682d0dd2c4e98f8316f9741937464ce68fd0e310306b59bbb3b2778d3ea50',
}


class DroidMotifTests(unittest.TestCase):
    def test_reference_pcm_hashes(self):
        for name, expected in HASHES_48K.items():
            self.assertEqual(hashlib.sha256(motifs.render_droid_motif(name)).hexdigest(), expected, name)

    def test_representative_22050_hash(self):
        pcm = motifs.render_droid_motif('hello', level=0.08, rate=22050)
        self.assertEqual(hashlib.sha256(pcm).hexdigest(), 'e735bd749ea95c750d99b349ed5ccdb2aac87f4a06d19767ab191c396c4d3f11')

    def test_import_isolation(self):
        root = os.path.dirname(__file__)
        code = "import sys; import droid_motifs, voice_output; raise SystemExit(1 if {'toto_audio_io', 'pcm_playback'} & sys.modules.keys() else 0)"
        env = dict(os.environ, PYTHONPATH=root)
        subprocess.run([sys.executable, '-c', code], env=env, cwd=root, check=True)


if __name__ == '__main__':
    unittest.main()
