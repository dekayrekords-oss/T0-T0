import math
import unittest
from nominal_tof_envelope import FRAME, evaluate_assumed_point


KW = dict(origin=[0, 0, 0], yaw_degrees=0, horizontal_fov_degrees=90,
          vertical_fov_degrees=90, frame_id=FRAME)


class NominalEnvelopeTests(unittest.TestCase):
    def test_inside_and_outside(self):
        self.assertTrue(evaluate_assumed_point([1, 0, 0], **KW)["within_assumed_envelope"])
        self.assertFalse(evaluate_assumed_point([1, 2, 0], **KW)["within_assumed_envelope"])

    def test_mirrored_yaw_signs(self):
        self.assertTrue(evaluate_assumed_point([1, 1, 0], **{**KW, "yaw_degrees": 45})["within_assumed_envelope"])
        self.assertTrue(evaluate_assumed_point([1, -1, 0], **{**KW, "yaw_degrees": -45})["within_assumed_envelope"])

    def test_horizontal_and_vertical_boundaries(self):
        self.assertTrue(evaluate_assumed_point([1, 1, 0], **KW)["within_assumed_envelope"])
        self.assertTrue(evaluate_assumed_point([1, 0, 1], **KW)["within_assumed_envelope"])
        self.assertTrue(evaluate_assumed_point([1, .999999999, 0], **KW)["within_assumed_envelope"])
        self.assertTrue(evaluate_assumed_point([1, 0, .999999999], **KW)["within_assumed_envelope"])
        # Do not require platform-specific one-ULP atan2 discrimination.
        self.assertFalse(evaluate_assumed_point([1, 1 + 1e-12, 0], **KW)["within_assumed_envelope"])
        self.assertFalse(evaluate_assumed_point([1, 0, 1 + 1e-12], **KW)["within_assumed_envelope"])

    def test_behind_and_apex(self):
        self.assertFalse(evaluate_assumed_point([-1, 0, 0], **KW)["within_assumed_envelope"])
        self.assertFalse(evaluate_assumed_point([0, 0, 0], **KW)["within_assumed_envelope"])

    def test_validation(self):
        for key, value in (("frame_id", "wrong"), ("horizontal_fov_degrees", 0), ("vertical_fov_degrees", 180), ("yaw_degrees", 181)):
            with self.assertRaises(ValueError): evaluate_assumed_point([1, 0, 0], **{**KW, key: value})
        for bad in ([1, 2], [1, 2, 3, 4], [1, "x", 0], [1, True, 0], [1, math.nan, 0], [1, math.inf, 0], [10001, 0, 0]):
            with self.assertRaises(ValueError): evaluate_assumed_point(bad, **KW)

    def test_authority_and_aliasing(self):
        point = [1, 0, 0]; origin = [0, 0, 0]
        result = evaluate_assumed_point(point, origin=origin, yaw_degrees=0, horizontal_fov_degrees=90, vertical_fov_degrees=90, frame_id=FRAME)
        point[0] = 99; origin[0] = 99
        self.assertEqual(result["point"], [1.0, 0.0, 0.0]); self.assertEqual(result["origin"], [0.0, 0.0, 0.0])
        self.assertTrue(result["model_only"]); self.assertTrue(result["assumed_only"])
        for key in ("motion_authorized", "geometry_usable", "coverage_qualified", "navigation_qualified", "localization_qualified", "source_binding_verified", "physical_reference_verified", "runtime_changed"):
            self.assertFalse(result[key])
        self.assertEqual(result["decision"], "STOP"); self.assertTrue(result["stop"])
        self.assertEqual(result["actuator_command"], {"left_m_s": 0.0, "right_m_s": 0.0})
        result["actuator_command"]["left_m_s"] = 9
        self.assertEqual(result["actuator_command"]["right_m_s"], 0.0)
        self.assertFalse(result["hardware_actuator_connected"]); self.assertIsNone(result["common_metric_grid"])
        self.assertEqual(result["assumed_pitch_degrees"], 0.0); self.assertEqual(result["assumed_roll_degrees"], 0.0)

    def test_strict_types_and_huge_values(self):
        for bad in ([10.1, 0, 0], (10**10000, 0, 0), [1, 0, 0, 0], [1, True, 0], [1, "0", 0]):
            with self.assertRaises(ValueError): evaluate_assumed_point(bad, **KW)
        for key, value in (("yaw_degrees", 10**10000), ("horizontal_fov_degrees", 10**10000), ("vertical_fov_degrees", 10**10000), ("frame_id", FRAME + "x")):
            with self.assertRaises(ValueError): evaluate_assumed_point([1, 0, 0], **{**KW, key: value})

    def test_nonfinite_and_boolean_scalar_rejection(self):
        for key in ("yaw_degrees", "horizontal_fov_degrees", "vertical_fov_degrees"):
            for bad in (True, False, math.nan, math.inf, -math.inf, "20", None):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    evaluate_assumed_point([1, 0, 0], **{**KW, key: bad})

    def test_exact_types_not_user_defined_subclasses(self):
        class Number(float):
            pass
        class Vector(list):
            pass
        class Text(str):
            pass
        for point in (Vector([1, 0, 0]), [Number(1), 0, 0], iter([1, 0, 0]), "100"):
            with self.assertRaises(ValueError):
                evaluate_assumed_point(point, **KW)
        with self.assertRaises(ValueError):
            evaluate_assumed_point([1, 0, 0], **{**KW, "frame_id": Text(FRAME)})
        with self.assertRaises(ValueError):
            evaluate_assumed_point([1, 0, 0], **{**KW, "yaw_degrees": Number(20)})

    def test_origin_boundaries_and_invalid_origin(self):
        result = evaluate_assumed_point([10, 0, 0], **{**KW, "origin": [-10, 0, 0]})
        self.assertEqual(result["local_forward"], 20)
        for origin in ([10.0001, 0, 0], [10**10000, 0, 0], [0, math.nan, 0], [True, 0, 0], [0, 0]):
            with self.assertRaises(ValueError):
                evaluate_assumed_point([1, 0, 0], **{**KW, "origin": origin})

    def test_vertical_angular_boundary_and_clearly_outside_points(self):
        kw = {**KW, "vertical_fov_degrees": 60}
        limit = math.tan(math.radians(60) / 2)
        self.assertTrue(evaluate_assumed_point([1, 0, limit], **kw)["within_assumed_envelope"])
        self.assertTrue(evaluate_assumed_point([1, 0, -limit], **kw)["within_assumed_envelope"])
        # Adjacent slopes can round to the same atan2 angle at 60 degrees.
        # Exercise clearly outside points, not an unsupported exact-real ULP claim.
        outside = limit + 1e-12
        self.assertFalse(evaluate_assumed_point([1, 0, outside], **kw)["within_assumed_envelope"])
        self.assertFalse(evaluate_assumed_point([1, 0, -outside], **kw)["within_assumed_envelope"])

    def test_actuator_and_output_lists_are_independent_per_call(self):
        first = evaluate_assumed_point([1, 0, 0], **KW)
        second = evaluate_assumed_point([1, 0, 0], **KW)
        first["actuator_command"]["left_m_s"] = 9
        first["origin"][0] = 9
        self.assertEqual(second["actuator_command"], {"left_m_s": 0., "right_m_s": 0.})
        self.assertEqual(second["origin"], [0., 0., 0.])

    def test_reported_origins_and_cad_yaw_mirror(self):
        shared = dict(horizontal_fov_degrees=60, vertical_fov_degrees=60, frame_id=FRAME)
        right = evaluate_assumed_point([.5, -.1, 0], origin=[-.01905, -.0508, .15875], yaw_degrees=-20, **shared)
        left = evaluate_assumed_point([.5, .1, 0], origin=[-.01905, .0508, .15875], yaw_degrees=20, **shared)
        self.assertAlmostEqual(right["local_forward"], left["local_forward"])
        self.assertAlmostEqual(right["local_lateral"], -left["local_lateral"])
        self.assertEqual(right["within_assumed_envelope"], left["within_assumed_envelope"])
        with self.assertRaises(ValueError):
            evaluate_assumed_point([.5, 0, 0], **{**KW, "frame_id": "base_footprint"})

    def test_hypothetical_floor_centreline_onset(self):
        # Algebraic floor onset for this ONE assumed rectangular pinhole model,
        # not a claim about measured sensor optics or actual floor visibility.
        angle = math.radians(20)
        half = math.radians(30)
        horizontal_dx = .0508 / math.tan(half - angle)
        vertical_dx = (.15875 / math.tan(half) + math.sin(angle) * .0508) / math.cos(angle)
        onset_x = max(horizontal_dx, vertical_dx) - .01905
        self.assertGreater(onset_x, .29)
        self.assertLess(onset_x, .30)
        shared = dict(origin=[-.01905, -.0508, .15875], yaw_degrees=-20,
                      horizontal_fov_degrees=60, vertical_fov_degrees=60, frame_id=FRAME)
        self.assertFalse(evaluate_assumed_point([onset_x - 1e-6, 0, 0], **shared)["within_assumed_envelope"])
        self.assertTrue(evaluate_assumed_point([onset_x + 1e-6, 0, 0], **shared)["within_assumed_envelope"])

    def test_assumed_membership_never_becomes_physical_coverage(self):
        result = evaluate_assumed_point([1, 0, 0], **KW)
        self.assertTrue(result["within_assumed_envelope"])
        self.assertIs(result["coverage_qualified"], False)
        self.assertIs(result["physical_reference_verified"], False)
        self.assertIsNone(result["common_metric_grid"])
        self.assertNotIn("visible", result)
        self.assertNotIn("free_cells", result)
        self.assertEqual(result["interpretation"], "hypothetical_geometric_membership_only")
        self.assertIn("not an observation, visibility, coverage, or free-space result", result["caveat"])


if __name__ == "__main__":
    unittest.main()
