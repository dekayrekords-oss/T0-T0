import math
from types import SimpleNamespace
import unittest
from lidar_normalize import normalize

def scan(n):
    return SimpleNamespace(header=SimpleNamespace(frame_id='ld19',stamp=123),
        angle_min=0.,angle_max=2*math.pi,angle_increment=2*math.pi/(n-1),
        time_increment=.1/(n-1),scan_time=.1,range_min=.02,range_max=25.,
        ranges=[float(i) for i in range(n)],intensities=[float(i+10) for i in range(n)])

class Tests(unittest.TestCase):
    def test_variable_input_fixed_output(self):
        for n in range(440,461):
            s=scan(n);out=normalize(s)
            self.assertEqual(len(out.ranges),451);self.assertEqual(len(out.intensities),451)
            self.assertEqual(out.angle_increment,2*math.pi/450)
            self.assertAlmostEqual(out.time_increment*450,s.time_increment*(n-1))
            self.assertEqual(out.header.stamp,123);self.assertEqual(len(s.ranges),n)
    def test_angles_preserved_within_half_input_step(self):
        for n in (452,453,454,455,456):
            out=normalize(scan(n))
            for i,source_index in enumerate(out.ranges):
                self.assertLessEqual(abs(i*out.angle_increment-source_index*2*math.pi/(n-1)),math.pi/(n-1)+1e-9)
    def test_invalid_reading_not_replaced_with_free_space(self):
        s=scan(451);s.ranges[20]=float('nan');s.ranges[21]=float('inf')
        out=normalize(s);self.assertTrue(math.isnan(out.ranges[20]));self.assertTrue(math.isinf(out.ranges[21]))
    def test_endpoints_and_intensities(self):
        s=scan(453);out=normalize(s)
        self.assertEqual((out.ranges[0],out.ranges[-1]),(0.,452.))
        self.assertEqual((out.intensities[0],out.intensities[-1]),(10.,462.))
    def test_reject_partial_circle(self):
        s=scan(453);s.angle_max=math.pi
        with self.assertRaises(ValueError):normalize(s)
    def test_reject_bad_increment(self):
        s=scan(453);s.angle_increment*=1.1
        with self.assertRaises(ValueError):normalize(s)
    def test_reject_bad_timing(self):
        s=scan(453);s.time_increment=1.
        with self.assertRaises(ValueError):normalize(s)
    def test_reject_undersampled_scan(self):
        with self.assertRaises(ValueError):normalize(scan(100))
    def test_empty_intensities(self):
        s=scan(453);s.intensities=[];self.assertEqual(normalize(s).intensities,[])
if __name__=='__main__':unittest.main()
