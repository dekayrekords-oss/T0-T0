import math
import unittest
import numpy as np

from lidar_shadow_mapping import LidarShadowMapper


class FakeClock:
    def __init__(self):
        self.mono = 10.0
        self.wall = 1000.0
    def __call__(self):
        return self.mono
    def source(self):
        return self.wall
    def advance(self, dt):
        self.mono += dt
        self.wall += dt


ROOM = [(-3.0, -2.0), (4.4, -2.0), (4.4, 1.1), (2.0, 2.8),
        (-1.2, 2.8), (-3.0, 1.4)]


def _raycast(pose, count=360):
    """Return a deterministic 360-ray scan against an asymmetric polygon."""
    x, y, yaw = pose
    out = []
    for i in range(count):
        a = -math.pi + 2.0 * math.pi * i / count
        dx, dy = math.cos(a + yaw), math.sin(a + yaw)
        best = float("inf")
        for k, p in enumerate(ROOM):
            q = ROOM[(k + 1) % len(ROOM)]
            ex, ey = q[0] - p[0], q[1] - p[1]
            den = dx * ey - dy * ex
            if abs(den) < 1e-10:
                continue
            rx, ry = p[0] - x, p[1] - y
            t = (rx * ey - ry * ex) / den
            u = (rx * dy - ry * dx) / den
            if t > 0.02 and 0.0 <= u <= 1.0:
                best = min(best, t)
        out.append(None if not math.isfinite(best) else best)
    return out


def scan(clock, pose=(0.0, 0.0, 0.0), stamp=None, ranges=None):
    if stamp is None:
        stamp = clock.wall
    return {
        "source_stamp_s": stamp, "frame_id": "ld19",
        "scan_time": 0.02,
        "angle_min": -math.pi, "angle_increment": 2 * math.pi / 360,
        "range_min": 0.05, "range_max": 20.0,
        "ranges": _raycast(pose) if ranges is None else ranges,
    }


class LidarShadowMappingTests(unittest.TestCase):
    def setUp(self):
        self.c = FakeClock()
        self.m = LidarShadowMapper(clock=self.c, source_clock=self.c.source,
                                   expected_frame="ld19", session="test")

    def test_origin_is_unqualified_then_shift_rotation_has_robot_sign(self):
        first = self.m.ingest(scan(self.c))
        self.assertEqual(first["pose_status"], "ORIGIN_ONLY")
        self.assertIsNone(first["diagnostic_pose"])
        self.c.advance(.1)
        second = self.m.ingest(scan(self.c, (0.12, -0.06, .03)))
        self.assertIn(second["pose_status"], ("MATCHED_UNQUALIFIED", "MATCHED"))
        p = second["diagnostic_pose"]
        self.assertIsNotNone(p)
        vals = (p.get("x"), p.get("y"), p.get("yaw")) if isinstance(p, dict) else p
        self.assertAlmostEqual(vals[0], .12, delta=.04)
        self.assertAlmostEqual(vals[1], -.06, delta=.04)
        self.assertAlmostEqual(vals[2], .03, delta=.03)

    def test_stationary_fit_is_zero_and_stale_expiry_hides_pose(self):
        self.m.ingest(scan(self.c))
        self.c.advance(.1)
        s = self.m.ingest(scan(self.c))
        p = s["diagnostic_pose"]
        vals = (p.get("x"), p.get("y"), p.get("yaw")) if isinstance(p, dict) else p
        self.assertTrue(np.allclose(vals, (0, 0, 0), atol=.03))
        self.c.advance(.6)
        stale = self.m.snapshot()
        self.assertIsNone(stale["diagnostic_pose"])
        self.assertIn(stale["pose_status"], ("STALE", "UNKNOWN"))

    def test_replay_does_not_mutate(self):
        self.m.ingest(scan(self.c))
        before = self.m.snapshot()
        bad = scan(self.c, stamp=self.c.wall - 1)
        self.m.ingest(bad)
        self.assertEqual(self.m.accepted, before["accepted"])

    def test_wrong_frame_is_rejected(self):
        self.m.ingest(scan(self.c))
        wrong = scan(self.c); wrong["frame_id"] = "other"
        self.m.ingest(wrong)
        self.assertEqual(self.m.accepted, 1)

    def test_unknown_and_pure_wall_are_rejected(self):
        self.m.ingest(scan(self.c))
        unknown = scan(self.c); unknown["ranges"] = [None] * 360
        self.m.ingest(unknown)
        wall = scan(self.c)
        wall["ranges"] = [2.0 / math.cos(-math.pi + 2 * math.pi * i / 360)
                           if abs((-math.pi + 2 * math.pi * i / 360)) < math.pi / 2 else None
                           for i in range(360)]
        self.m.ingest(wall)
        self.assertEqual(self.m.accepted, 1)

    def test_circle_is_rejected_as_symmetric(self):
        self.m.ingest(scan(self.c))
        self.c.advance(.1)
        circle = scan(self.c, ranges=[2.0] * 360)
        self.m.ingest(circle)
        self.assertEqual(self.m.accepted, 1)

    def test_corridor_parallel_walls_is_rejected(self):
        self.m.ingest(scan(self.c))
        self.c.advance(.1)
        ranges = []
        for i in range(360):
            a = -math.pi + 2 * math.pi * i / 360
            ranges.append(1.0 / abs(math.sin(a)) if abs(math.sin(a)) > .05 else None)
        self.m.ingest(scan(self.c, ranges=ranges))
        self.assertEqual(self.m.accepted, 1)

    def test_nan_inf_are_unknown_and_outliers_do_not_create_jump(self):
        self.m.ingest(scan(self.c))
        self.c.advance(.1)
        rs = _raycast((.1, .0, .02))
        rs[10] = float("nan"); rs[20] = float("inf"); rs[30] = None
        for i in range(80, 100): rs[i] = 19.0
        got = self.m.ingest(scan(self.c, ranges=rs))
        self.assertIsNotNone(got["diagnostic_pose"])
        p = got["diagnostic_pose"]
        vals = (p.get("x"), p.get("y"), p.get("yaw")) if isinstance(p, dict) else p
        self.assertLess(math.hypot(vals[0] - .1, vals[1]), .08)

    def test_grid_is_occupied_only_and_bounded(self):
        self.m.ingest(scan(self.c))
        g = self.m.snapshot(include_grid=True)["diagnostic_grid"]
        self.assertEqual(set(g["cells"]) - {-1, 100}, set())
        self.assertEqual(len(g["cells"]), g["width"] * g["height"])

    def test_clock_regression_fault_and_session_scan_bound(self):
        self.m.ingest(scan(self.c))
        for i in range(121):
            self.c.advance(.001)
            self.m.ingest(scan(self.c, stamp=self.c.wall))
        self.assertLessEqual(len(self.m.scans), 120)
        self.c.mono -= 1.0
        self.m.snapshot()
        self.assertTrue(self.m.fault)

    def test_rejection_preserves_map_and_expiry_clears_diagnostic_pose(self):
        self.m.ingest(scan(self.c))
        before = self.m.snapshot(include_grid=True)["diagnostic_grid"]["cells"][:]
        self.c.advance(.1)
        bad = scan(self.c); bad["ranges"] = [None] * 360
        self.m.ingest(bad)
        after = self.m.snapshot(include_grid=True)["diagnostic_grid"]["cells"]
        self.assertEqual(before, after)
        self.c.advance(.6)
        self.assertIsNone(self.m.snapshot()["diagnostic_pose"])

    def test_scan_time_required_and_bounded(self):
        bad = scan(self.c)
        del bad["scan_time"]
        self.m.ingest(bad)
        self.assertEqual(self.m.accepted, 0)

    def test_source_stamp_future_rejected(self):
        self.m.ingest(scan(self.c, stamp=self.c.wall + .1))
        self.assertEqual(self.m.accepted, 0)


if __name__ == "__main__":
    unittest.main()
