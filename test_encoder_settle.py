import unittest
from encoder_settle import wait_for_settle

class Tests(unittest.TestCase):
    def run_values(self, values, timeout=1.5):
        now=[0.]
        iterator=iter(values)
        def sleep(dt):now[0]+=dt
        return wait_for_settle(lambda:next(iterator),timeout=timeout,
                               clock=lambda:now[0],sleep=sleep)

    def test_stopped(self):
        self.assertEqual(self.run_values([(1,2)]*3)[0],(1,2))

    def test_coast_count_included(self):
        counts,history=self.run_values([(1,2),(2,3),(3,4),(3,4),(3,4)])
        self.assertEqual(counts,(3,4));self.assertEqual(len(history),5)

    def test_motion_resets_stable_count(self):
        counts,history=self.run_values([(1,2),(1,2),(2,3),(2,3),(2,3)])
        self.assertEqual(len(history),5)

    def test_bounded_timeout(self):
        with self.assertRaises(RuntimeError):self.run_values([(i,i) for i in range(50)],timeout=.3)

    def test_invalid(self):
        with self.assertRaises(ValueError):self.run_values([(-1,0)])

if __name__=='__main__':unittest.main()
