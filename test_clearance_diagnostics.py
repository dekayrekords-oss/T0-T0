import math
import unittest
from commission_session import clearance_summary, LidarClearanceFault


class Tests(unittest.TestCase):
    def test_unchanged_gate_boundary(self):
        for rays,passed in (([.401],True),([.4],False),([.03,2.],False),
                            ([None,2.],True),([None,None,2.],False),([],False)):
            with self.subTest(rays=rays):
                self.assertEqual(clearance_summary(dict(ranges=rays))['passes_clearance'],passed)

    def test_diagnostic_preserves_near_and_unknown(self):
        s=clearance_summary(dict(ranges=[None,.067,.068,0.,float('nan'),True,2.],
            angle_min=0.,angle_increment=math.pi/180,age_s=.1))
        self.assertEqual((s['ray_count'],s['usable_count'],s['unknown_count']),(7,3,4))
        self.assertEqual(s['blocked_ray_count'],2)
        self.assertAlmostEqual(s['blocked_beams'][0]['sensor_angle_deg'],1.)
        self.assertEqual(s['min_range_m'],.067)
        self.assertFalse(s['passes_clearance'])

    def test_summary_bounded_and_strict_json_safe(self):
        s=clearance_summary(dict(ranges=[.02]*451,angle_min=float('nan'),
            angle_increment=1.,age_s=float('inf')))
        self.assertEqual(s['blocked_ray_count'],451)
        self.assertEqual(len(s['blocked_beams']),12)
        self.assertIsNone(s['blocked_beams'][0]['sensor_angle_deg'])
        self.assertIsNone(s['scan_age_s'])
        self.assertIn('Lidar preflight',str(LidarClearanceFault(s)))
        self.assertIsNone(clearance_summary(dict(ranges=None))['min_range_m'])


if __name__=='__main__':unittest.main()
