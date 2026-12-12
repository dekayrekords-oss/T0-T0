import array
import hashlib
import json
import math
import unittest
from collections import Counter

from reactions.catalog import all_reactions, get_reaction, model_pose, REACTION_COUNT
from reactions.sounds import render_pcm16, sound_spec, RATE
from reactions.visuals import render_frame, visual_signature


class CatalogTests(unittest.TestCase):
    def test_exact_300_ids_and_30_families_of_ten(self):
        rows = all_reactions()
        self.assertEqual(len(rows), REACTION_COUNT)
        self.assertEqual(len({r["id"] for r in rows}), 300)
        counts = Counter(r["family"] for r in rows)
        self.assertEqual(len(counts), 30)
        self.assertEqual(set(counts.values()), {10})
        self.assertEqual(len({r["label"] for r in rows}), 300)
        self.assertEqual(rows, all_reactions())

    def test_all_300_have_distinct_real_pixels_and_pcm(self):
        pixels, audio, specs, gestures, audible = set(), set(), set(), set(), set()
        for r in all_reactions():
            with self.subTest(id=r["id"]):
                self.assertLessEqual(sound_spec(r)["amplitude_ceiling"], .08)
                audible.add(json.dumps(sound_spec(r)["notes"], sort_keys=True))
                pcm = render_pcm16(r)
                self.assertGreater(len(pcm), 0)
                self.assertLessEqual(len(pcm) / (RATE * 2), r["duration_ms"] / 1000)
                samples = array.array("h", pcm)
                self.assertLessEqual(max(abs(s) for s in samples), math.ceil(.08 * 32767))
                audio.add(hashlib.sha256(pcm).hexdigest())
                h = hashlib.sha256()
                for fraction in (0, .25, .6, 1):
                    h.update(render_frame(r, fraction * r["duration_ms"]).tobytes())
                pixels.add(h.hexdigest())
                specs.add(visual_signature(r))
                gestures.add(json.dumps(r["body_gesture"]["keyframes"], sort_keys=True))
        self.assertEqual(len(pixels), 300, "identity labels do not count as distinct graphics")
        self.assertEqual(len(audio), 300, "identity labels do not count as distinct sounds")
        self.assertEqual(len(audible), 300, "cue silence or metadata is not an audible difference")
        self.assertEqual(len(specs), 300)
        self.assertEqual(len(gestures), 300)

    def test_body_contract_is_always_no_motion_and_bounded_model_only(self):
        for r in all_reactions():
            body = r["body_gesture"]
            self.assertTrue(body["model_space_only"])
            self.assertFalse(body["execute"])
            self.assertFalse(body["motion_enabled"])
            self.assertEqual(body["actuator_commands"], [])
            self.assertTrue(body["requires_supervised_acceptance"])
            self.assertEqual(body["coordinate_frame"], "unqualified_expression_model")
            self.assertEqual(body["wheel_velocity_mps"], 0)
            self.assertEqual(body["chassis_translation_m"], 0)
            self.assertEqual(body["chassis_yaw_deg"], 0)
            self.assertIsNone(body["kinect_tilt_command"])
            self.assertFalse(body["laser_enabled"])
            times = [f["at_ms"] for f in body["keyframes"]]
            self.assertEqual(times, sorted(set(times)))
            self.assertEqual(times[0], 0)
            self.assertEqual(times[-1], r["duration_ms"])
            for t in range(0, r["duration_ms"] + 1, 19):
                pose = model_pose(r["id"], t)
                self.assertLessEqual(abs(pose["head_yaw_deg"]), 12)
                self.assertLessEqual(abs(pose["head_pitch_deg"]), 6)
            for t in (-100, 0, r["duration_ms"], 10000):
                self.assertEqual(model_pose(r["id"], t)["head_yaw_deg"], 0)
                self.assertEqual(model_pose(r["id"], t)["head_pitch_deg"], 0)

    def test_no_shared_mutable_catalog(self):
        r = get_reaction("greeting-01")
        r["body_gesture"]["execute"] = True
        r["body_gesture"]["keyframes"][0]["head_pitch_deg"] = 500
        all_reactions()[0]["sound"]["variant"] = 255
        self.assertFalse(get_reaction("greeting-01")["body_gesture"]["execute"])
        self.assertEqual(model_pose("greeting-01", 0)["head_pitch_deg"], 0)
        self.assertEqual(get_reaction("greeting-01")["sound"]["variant"], 0)

    def test_invalid_identity_and_time(self):
        for key in (None, [], True, "greeting-00", "../../etc/passwd"):
            with self.assertRaises(ValueError):
                get_reaction(key)
        for bad in (math.nan, math.inf, -math.inf, True, "0"):
            with self.assertRaises(ValueError):
                model_pose("greeting-01", bad)


if __name__ == "__main__":
    unittest.main()
