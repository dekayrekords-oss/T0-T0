import struct
import unittest
from oi_snapshot import REQUEST,decode,require_safe

class Tests(unittest.TestCase):
    def raw(self,mode=2,bump=0,cliffs=(0,0,0,0),right=-50,left=50):
        return struct.pack('>6BHHhh',mode,bump,*cliffs,2573,2382,right,left)

    def test_packet_order_and_sign(self):
        self.assertEqual(REQUEST,bytes([149,10,35,7,9,10,11,12,43,44,41,42]))
        s=decode(self.raw());self.assertEqual(s['counts'],(2573,2382));self.assertEqual(s['requested'],(50,-50))
        require_safe(s,2)

    def test_short_or_extra(self):
        for raw in [self.raw()[:-1],self.raw()+b'\0']:
            with self.assertRaises(RuntimeError):decode(raw)

    def test_cliff_abort(self):
        for i in range(4):
            cliffs=[0]*4;cliffs[i]=1
            with self.assertRaises(RuntimeError):require_safe(decode(self.raw(cliffs=cliffs)),2)

    def test_bump_and_mode_abort(self):
        for raw in [self.raw(bump=1),self.raw(mode=1)]:
            with self.assertRaises(RuntimeError):require_safe(decode(raw),2)

    def test_bad_fields(self):
        for raw in [self.raw(mode=5),self.raw(cliffs=(3,0,0,0)),self.raw(right=501)]:
            with self.assertRaises(RuntimeError):decode(raw)

if __name__=='__main__':unittest.main()
