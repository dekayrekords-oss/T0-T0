import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

from PIL import Image

from reactions.catalog import get_reaction
from reactions.export import export_bundle
from reactions.claude_eye import render_reaction


class ExportTests(unittest.TestCase):
    def test_export_real_assets_manifest_and_html(self):
        with tempfile.TemporaryDirectory() as root:
            dest = Path(root) / "preview"
            with patch("reactions.export.all_reactions", return_value=[get_reaction("greeting-01")]):
                result = export_bundle(dest)
            self.assertTrue(result["complete"])
            self.assertFalse(result["motion_enabled"])
            self.assertEqual(result["physical_gestures_executed"], 0)
            self.assertFalse(result["deployed"])
            self.assertEqual(result["wav_count"], 1)
            self.assertEqual(result["display_renderer"], "claude_body_eye")
            self.assertEqual(result["original_animation_count"], 45)
            self.assertEqual(json.loads((dest / "catalog.json").read_text())["reaction_count"], 1)
            for name, digest in result["sha256"].items():
                self.assertEqual(hashlib.sha256((dest / name).read_bytes()).hexdigest(), digest)
            sums = {name: digest for digest, name in (line.split("  ", 1)
                    for line in (dest / "SHA256SUMS").read_text().splitlines())}
            self.assertEqual(set(sums), {str(p.relative_to(dest)) for p in dest.rglob("*")
                                       if p.is_file() and p.name != "SHA256SUMS"})
            for name, digest in sums.items():
                self.assertEqual(hashlib.sha256((dest / name).read_bytes()).hexdigest(), digest)
            self.assertEqual(set(result["sha256"]), set(sums) - {"manifest.json"})
            with Image.open(dest / "assets/greeting-01.png") as im:
                self.assertGreater(im.n_frames, 1)
                self.assertEqual(im.info["loop"], 1)
                self.assertEqual(im.size, (240, 240))
                self.assertEqual(im.convert("RGB").tobytes(), render_reaction("greeting-01", 0).tobytes())
            with wave.open(str(dest / "assets/greeting-01.wav")) as wav:
                self.assertEqual(wav.getframerate(), 48000)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
            self.assertIn("catalog.js", (dest / "index.html").read_text())

    def test_refuses_existing_directory_file_and_symlink(self):
        with tempfile.TemporaryDirectory() as root:
            existing = Path(root) / "existing"
            existing.mkdir()
            sentinel = existing / "user-data"
            sentinel.write_bytes(b"untouched")
            link = Path(root) / "link"
            link.symlink_to(existing, target_is_directory=True)
            for target in (existing, sentinel, link):
                with self.assertRaises(FileExistsError):
                    export_bundle(target)
            self.assertEqual(sentinel.read_bytes(), b"untouched")
            self.assertEqual(list(existing.iterdir()), [sentinel])


if __name__ == "__main__":
    unittest.main()
