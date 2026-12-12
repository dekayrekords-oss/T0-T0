import math
import unittest
from mapping_scan_gate import ScanGate,interpolate,correction

class Tests(unittest.TestCase):
    def test_correction_composition(self):
        mapped=(1.,2.,.3);odom=(.2,-.1,-.4);x,y,a=correction(mapped,odom)
        self.assertAlmostEqual(x+math.cos(a)*odom[0]-math.sin(a)*odom[1],mapped[0])
        self.assertAlmostEqual(y+math.sin(a)*odom[0]+math.cos(a)*odom[1],mapped[1])
        self.assertAlmostEqual(a+odom[2],mapped[2])
    def test_idle_suppressed(self):
        g=ScanGate();self.assertTrue(g.allow((0,0,0),1.));g.acknowledge((0,0,0));self.assertFalse(g.allow((0,0,0),2.))
    def test_rotation_allowed(self):
        g=ScanGate();g.allow((0,0,0),1.);self.assertTrue(g.allow((0,0,.17),2.))
    def test_throttled_then_final_pose(self):
        g=ScanGate();g.allow((0,0,0),1.);self.assertFalse(g.allow((0,0,.17),1.1))
        self.assertTrue(g.allow((0,0,.17),1.3));g.acknowledge((0,0,.17));self.assertFalse(g.allow((0,0,.17),2.))
    def test_retries_until_acknowledged(self):
        g=ScanGate();g.acknowledge((0,0,0));self.assertTrue(g.allow((0,0,.17),1.))
        self.assertTrue(g.allow((0,0,.17),2.));g.acknowledge((0,0,.17))
        self.assertFalse(g.allow((0,0,.17),3.))
    def test_initial_retries(self):
        g=ScanGate();g.allow((0,0,0),1.);self.assertTrue(g.allow((0,0,0),2.,True))
    def test_interpolation(self):
        self.assertEqual(interpolate([(1.,(0,0,0)),(2.,(2,4,1))],1.5),(1,2,.5))
    def test_no_extrapolation(self):
        self.assertIsNone(interpolate([(1.,(0,0,0)),(2.,(2,4,1))],3.))
    def test_wrap(self):
        p=interpolate([(1.,(0,0,math.pi-.1)),(2.,(0,0,-math.pi+.1))],1.5)
        self.assertAlmostEqual(p[2],math.pi)
if __name__=='__main__':unittest.main()
