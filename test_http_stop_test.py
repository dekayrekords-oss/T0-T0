import math
import unittest
import http_stop_test as h

def good():
    return ({'http_status':202,'reply':{'stop_request_accepted':True,'physical_stop_confirmed':False},
             'dispatch_after_phase_ms':150.2,'http_roundtrip_ms':35.7},
            {'duration_ms':500,'elapsed_to_stop_ms':184.3,'command_sent':True,'cancelled':True,
             'error':'Manual STOP requested','stop_verified':True,
             'cleanup':{'zero_written':True,'power_written':True}})

class QualificationTests(unittest.TestCase):
    def test_accepts_good_timings(self):
        ack,movement=good(); self.assertTrue(h.qualify_http_stop(None,ack,movement))
    def test_rejects_late_and_malformed_timings(self):
        for field,upper in [('elapsed_to_stop_ms',350),('dispatch_after_phase_ms',250),('http_roundtrip_ms',200)]:
            for value in (None,True,False,math.nan,math.inf,-math.inf,-1,0,'150',upper+.1,450,500,1000):
                with self.subTest(field=field,value=value):
                    ack,movement=good(); (movement if field=='elapsed_to_stop_ms' else ack)[field]=value
                    self.assertFalse(h.qualify_http_stop(None,ack,movement))
            ack,movement=good(); del (movement if field=='elapsed_to_stop_ms' else ack)[field]
            self.assertFalse(h.qualify_http_stop(None,ack,movement))
        for duration in (None, True, False, 499, 501, 500.0, '500'):
            ack,movement=good(); movement['duration_ms']=duration
            self.assertFalse(h.qualify_http_stop(None,ack,movement))
        ack,movement=good(); del movement['duration_ms']; self.assertFalse(h.qualify_http_stop(None,ack,movement))
        for value in (None, [], True, 'invalid'):
            ack,movement=good(); ack['reply']=value; self.assertFalse(h.qualify_http_stop(None,ack,movement))
            ack,movement=good(); movement['cleanup']=value; self.assertFalse(h.qualify_http_stop(None,ack,movement))
    def test_accepts_exact_upper_bounds(self):
        ack,movement=good(); movement['elapsed_to_stop_ms']=350; ack['dispatch_after_phase_ms']=250; ack['http_roundtrip_ms']=200
        self.assertTrue(h.qualify_http_stop(None,ack,movement))
    def test_rejects_ordinary_or_failed_cleanup(self):
        ack,movement=good(); movement['cancelled']=False; self.assertFalse(h.qualify_http_stop(None,ack,movement))
        ack,movement=good(); movement['cleanup']['power_written']=False; self.assertFalse(h.qualify_http_stop(None,ack,movement))
        ack,movement=good(); movement['stop_verified']=False; self.assertFalse(h.qualify_http_stop(None,ack,movement))

if __name__=='__main__': unittest.main(verbosity=2)
