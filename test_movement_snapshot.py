import struct
import unittest
from unittest.mock import Mock, patch
import movement_snapshot as m


def raw(left=50, right=50, mode=2, bump=0, cliff=0, voltage=15000, charge=2500, capacity=2700):
    return struct.pack('>6BHHhhHhbHHB', mode, bump, cliff, 0, 0, 0, 100, 200,
                       right, left, voltage, -150, 25, charge, capacity, 0)


class Tests(unittest.TestCase):
    def port(self, data):
        p=Mock(); p.write.side_effect=lambda b:len(b); p.read.return_value=data; return p

    def test_all_signed_profiles(self):
        for left, right in ((50,50),(-50,-50),(-50,50),(50,-50)):
            with self.subTest(left=left,right=right):
                p=self.port(raw(left,right))
                self.assertEqual(m.query_motion(p,(left,right))['requested'],(left,right))
                p.write.assert_called_once_with(m.REQUEST)

    def test_faults_fail_closed(self):
        for data in (b'',raw(left=0),raw(mode=1),raw(bump=1),raw(cliff=1),
                     raw(voltage=18001),raw(capacity=0),raw(charge=4000)):
            with self.subTest(data=data),self.assertRaises(RuntimeError):
                m.query_motion(self.port(data),(50,50))

    def test_low_battery(self):
        for data in (raw(voltage=13000),raw(charge=540)):
            with self.assertRaises(m.LowBattery):m.query_motion(self.port(data),(50,50))

    def test_late_snapshot_and_invalid_request(self):
        with patch.object(m.time,'monotonic',side_effect=[0,.101]):
            with self.assertRaisesRegex(RuntimeError,'100 ms'):
                m.query_motion(self.port(raw()),(50,50))
        for request in ((500,500),(True,50),[50,50],(50,)):
            p=self.port(raw())
            with self.assertRaises(ValueError):m.query_motion(p,request)
            p.write.assert_not_called()


if __name__=='__main__':unittest.main()
