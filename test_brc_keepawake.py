import struct
import unittest
from unittest.mock import Mock,patch
from probe_brc_keepawake import WakePulse,checked_query,run,REQUEST

def packet(mode=1,bump=0,cliff=0,left=100,right=200,speed=0):
    return struct.pack('>6BHHhh',mode,bump,cliff,0,0,0,left,right,speed,0)

def port(raw):
    p=Mock();p.write.return_value=len(REQUEST);p.read.return_value=raw
    return p

class Tests(unittest.TestCase):
    def test_pulse_is_long_and_minute_spaced(self):
        p=Mock();w=WakePulse(10)
        self.assertEqual(w.update(p,10),'asserted');self.assertTrue(p.rts)
        self.assertIsNone(w.update(p,10.99));self.assertTrue(p.rts)
        self.assertEqual(w.update(p,11.05),'released');self.assertFalse(p.rts)
        self.assertIsNone(w.update(p,69.99))
        self.assertEqual(w.update(p,70),'asserted');self.assertEqual(w.count,2)
    def test_query_only(self):
        p=port(packet());self.assertEqual(checked_query(p)['counts'],(100,200))
        p.write.assert_called_once_with(REQUEST)
    def test_bad_inputs_fail_without_retry(self):
        for raw in (b'',b'abc',packet(mode=2),packet(bump=1),packet(cliff=1),packet(speed=20)):
            with self.subTest(raw=raw):
                p=port(raw)
                with self.assertRaises(RuntimeError):checked_query(p)
                p.write.assert_called_once_with(REQUEST)
    def test_uncommanded_counts_fail(self):
        p=port(packet(left=102,right=202))
        with self.assertRaisesRegex(RuntimeError,'Encoder counts changed'):checked_query(p,(100,200))
    def test_fault_releases_rts_and_does_not_send_drive(self):
        p=port(packet());p.read.side_effect=[packet()]*3+[packet(cliff=1)]
        with patch('probe_brc_keepawake.time.sleep'):
            with self.assertRaises(RuntimeError):run(p,20,lambda _:None)
        self.assertFalse(p.rts)
        self.assertTrue(all(c[0]==(REQUEST,) for c in p.write.call_args_list))
    def test_no_pulse_if_baseline_invalid(self):
        p=port(packet(cliff=1))
        with self.assertRaises(RuntimeError):run(p,20,lambda _:None)
        self.assertEqual(p.write.call_count,1)

if __name__=='__main__':unittest.main()
