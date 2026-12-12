import hashlib
import json
import subprocess
import shutil
import unittest
from pathlib import Path

from binary_language import lexicon, prosody, render
from binary_language.export_preview import catalog
from personality_features import features

HERE = Path(__file__).resolve().parent


class LexiconTests(unittest.TestCase):
    def test_three_hundred_unique_words(self):
        words = lexicon.all_words()
        self.assertEqual(len(words), lexicon.WORD_COUNT)
        self.assertEqual(len({w["id"] for w in words}), 300)
        self.assertEqual(len({w["sounds"] for w in words}), 300)

    def test_words_open_with_field_root(self):
        roots = {f: r for f, r, _, _ in lexicon.FIELDS}
        for w in lexicon.all_words():
            self.assertTrue(w["sounds"].startswith(roots[w["field"]]), w["id"])

    def test_questions_rise_and_words_stay_short(self):
        for w in lexicon.all_words():
            if w["field"] == "question":
                self.assertTrue(w["sounds"].endswith("chirp:H"), w["id"])
            self.assertLessEqual(w["neutral_duration_ms"], lexicon.MAX_WORD_MS)

    def test_unknown_word_rejected(self):
        with self.assertRaises(ValueError):
            lexicon.get_word("not_a_word")


class ProsodyTests(unittest.TestCase):
    def test_intensity_blends_from_neutral(self):
        self.assertEqual(prosody.params("sad", 0), prosody.EMOTIONS["neutral"])
        self.assertEqual(prosody.params("sad", 1), prosody.EMOTIONS["sad"])
        for bad in (-0.1, 1.1, True, "1"):
            with self.assertRaises(ValueError):
                prosody.params("sad", bad)

    def test_every_emotion_sounds_different(self):
        hashes = {hashlib.sha256(render.render_pcm16("hello", e)).hexdigest()
                  for e in prosody.emotion_names()}
        self.assertEqual(len(hashes), len(prosody.EMOTIONS))

    def test_sad_is_lower_and_slower_than_excited(self):
        sad = render.plan("hello", "sad")
        excited = render.plan("hello", "excited")
        self.assertLess(sad[0]["contour_st"][0], excited[0]["contour_st"][0])
        self.assertGreater(sad[-1]["start_ms"], excited[-1]["start_ms"])

    def test_question_raises_final_pitch(self):
        flat = render.plan("ready", "neutral")
        asked = render.plan("ready", "neutral", question=True)
        self.assertGreater(asked[-1]["contour_st"][-1], flat[-1]["contour_st"][-1])


class RenderTests(unittest.TestCase):
    def test_deterministic_and_bounded(self):
        ceiling = int(render.AMPLITUDE_CEILING * 32767) + 1
        for e in prosody.emotion_names():
            pcm = render.render_pcm16(["alex", "love", "you"], e)
            self.assertEqual(pcm, render.render_pcm16(["alex", "love", "you"], e))
            peak = max(abs(int.from_bytes(pcm[i:i + 2], "little", signed=True))
                       for i in range(0, len(pcm), 2))
            self.assertGreater(peak, 0)
            self.assertLessEqual(peak, ceiling)

    def test_phrase_limits(self):
        with self.assertRaises(ValueError):
            render.plan([])
        with self.assertRaises(ValueError):
            render.plan(["yes"] * 9)
        with self.assertRaises(ValueError):
            render.render_pcm16("yes", rate=44100)

    def test_wav_header(self):
        wav = render.wav_bytes(render.render_pcm16("yes"))
        self.assertEqual(wav[:4], b"RIFF")
        self.assertEqual(wav[8:12], b"WAVE")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_browser_engine_matches_python(self):
        data = json.dumps(catalog())
        script = (
            "const {create}=require(process.argv[1]);let d='';"
            "process.stdin.on('data',c=>d+=c).on('end',()=>{const e=create(JSON.parse(d));"
            "const s=e.render(['hello','alex'],'cheeky',0.7,true);"
            "process.stdout.write(JSON.stringify(Array.from(s,v=>Math.round(v*32767))));});")
        out = subprocess.run(["node", "-e", script, str(HERE / "binary_language.js")],
                             input=data, capture_output=True, text=True, check=True).stdout
        js = json.loads(out)
        pcm = render.render_pcm16(["hello", "alex"], "cheeky", 0.7, True)
        py = [int.from_bytes(pcm[i:i + 2], "little", signed=True) for i in range(0, len(pcm), 2)]
        self.assertEqual(len(js), len(py))
        self.assertLessEqual(max(abs(a - b) for a, b in zip(js, py)), 2)


class FeatureTests(unittest.TestCase):
    def test_three_hundred_unique_features(self):
        rows = features.all_features()
        self.assertEqual(len(rows), features.FEATURE_COUNT)
        self.assertEqual(len({r["id"] for r in rows}), 300)
        self.assertEqual(len({r["name"] for r in rows}), 300)

    def test_nothing_executes(self):
        for r in features.all_features():
            m = r["movement"]
            self.assertIs(m["execute"], False)
            self.assertIs(m["model_space_only"], True)
            self.assertEqual(m["needs_antigravity_acceptance"], m["chassis"] != "none")

    def test_feature_words_and_emotions_exist(self):
        for r in features.all_features():
            for w in r["binary"]["words"]:
                self.assertTrue(lexicon.has_word(w), (r["id"], w))
            self.assertIn(r["binary"]["emotion"], prosody.EMOTIONS)
            if r["binary"]["words"]:
                render.plan(r["binary"]["words"], r["binary"]["emotion"])


if __name__ == "__main__":
    unittest.main()
