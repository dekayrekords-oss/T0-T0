import struct
import unittest
from array import array
from unittest.mock import patch
from types import SimpleNamespace

from kinect_depth_probe import DepthProbe
from kinect_depth_evidence import WIDTH, HEIGHT, FRAME

BOOT = '12345678-1234-5678-1234-567812345678'

def msg(value=1000, *, stamp=100.0, endian=False, encoding='16UC1', data=None):
    raw = data if data is not None else struct.pack('>H' if endian else '<H', value) * WIDTH * HEIGHT
    return SimpleNamespace(width=WIDTH, height=HEIGHT, encoding=encoding,
        step=WIDTH*2, is_bigendian=endian, data=raw,
        header=SimpleNamespace(frame_id=FRAME,
            stamp=SimpleNamespace(sec=int(stamp), nanosec=int((stamp-int(stamp))*1e9))))

def runtime(**kw):
    out = {'host':'toto-orin','boot':BOOT,'motion_enabled':False,'firmware_block':True}; out.update(kw); return out

class ProbeTests(unittest.TestCase):
    def test_valid_and_never_authorized(self):
        p = DepthProbe(BOOT, clock=lambda: 1.0, node_clock=lambda: 100.1)
        self.assertTrue(p.callback(msg(), runtime(), runtime()))
        self.assertFalse(p.records[0]['motion_authorized'])

    def test_old_stamp_fresh_receipt_rejected(self):
        p = DepthProbe(BOOT, clock=lambda: 1.0, node_clock=lambda: 100.6)
        self.assertIsNone(p.callback(msg(stamp=99), runtime(), runtime()))

    def test_bootchange_and_malformed_rejected(self):
        p = DepthProbe(BOOT, clock=lambda: 1.0, node_clock=lambda: 100.1)
        self.assertIsNone(p.callback(msg(), runtime(boot='old'), runtime()))
        bad = bytearray(msg().data); struct.pack_into('<H', bad, 0, 10001)
        self.assertIsNone(p.callback(msg(data=bytes(bad)), runtime(), runtime()))

    def test_endian_and_bounds(self):
        p = DepthProbe(BOOT, clock=lambda: 1.0, node_clock=lambda: 100.1)
        self.assertIsNotNone(p.callback(msg(1200, endian=True), runtime(), runtime()))
        self.assertIsNone(p.callback(msg(encoding='32FC1'), runtime(), runtime()))

    def test_timeout_clock_backward(self):
        ticks = iter((2.0, 2.0, 2.0, 1.0))
        p = DepthProbe(BOOT, clock=lambda: next(ticks), node_clock=lambda: 100.1)
        self.assertIsNotNone(p.callback(msg(), runtime(), runtime()))
        self.assertIsNone(p.callback(msg(), runtime(), runtime()))

    def test_actual_ros_array_buffer_and_processing_age(self):
        ticks = iter((1., 1., 1.2))
        p = DepthProbe(BOOT, clock=lambda: next(ticks), node_clock=lambda: 100.1)
        raw = array('B', msg().data)
        image = msg(data=raw)
        image.is_bigendian = 0
        out = p.callback(image, runtime_reader=runtime)
        self.assertIsNotNone(out)
        self.assertAlmostEqual(out['receipt_age_s'], .2)
        self.assertAlmostEqual(out['source_age_s'], .3)

    def test_processing_makes_source_stale_and_terminal(self):
        ticks = iter((1., 1., 1.45, 1.46, 1.47))
        p = DepthProbe(BOOT, clock=lambda: next(ticks), node_clock=lambda: 100.1)
        self.assertIsNone(p.callback(msg(), runtime_reader=runtime))
        self.assertIsNotNone(p.error)
        self.assertIsNone(p.callback(msg(), runtime_reader=runtime))
        self.assertEqual(p.records, [])

    def test_runtime_reader_rechecks_after_analysis(self):
        policies = iter((runtime(), runtime(boot='new')))
        p = DepthProbe(BOOT, clock=lambda: 1., node_clock=lambda: 100.1)
        self.assertIsNone(p.callback(msg(), runtime_reader=lambda: next(policies)))
        self.assertEqual(p.records, [])

    def test_deadline_future_clock_and_sample_limits(self):
        for values in ((1., 16.), (1., 15.9, 16.0)):
            ticks = iter(values)
            p = DepthProbe(BOOT, clock=lambda: next(ticks), node_clock=lambda: 100.1)
            self.assertIsNone(p.callback(msg(), runtime_reader=runtime))
        p = DepthProbe(BOOT, clock=lambda: 1., node_clock=lambda: 99.)
        self.assertIsNone(p.callback(msg(), runtime_reader=runtime))
        for samples in (True, 0, 6):
            with self.assertRaises(ValueError): DepthProbe(BOOT, samples=samples)
        for boot in ('old', '', None):
            with self.assertRaises((ValueError, TypeError)): DepthProbe(boot)

    def test_invalid_policy_fails_before_buffer_conversion(self):
        p = DepthProbe(BOOT, clock=lambda: 1., node_clock=lambda: 100.1)
        with patch('kinect_depth_probe.assess_depth', side_effect=AssertionError):
            self.assertIsNone(p.callback(msg(), runtime_reader=lambda: runtime(motion_enabled=True)))

    def test_conversion_is_bounded_and_error_cannot_be_hidden(self):
        from kinect_depth_probe import summary
        class Endless:
            def __bytes__(self): raise AssertionError('must not convert')
        p = DepthProbe(BOOT, clock=lambda: 1., node_clock=lambda: 100.1)
        self.assertIsNone(p.callback(msg(data=Endless()), runtime_reader=runtime))
        self.assertFalse(summary(p, samples=1, expected_boot=BOOT, completed=True)['completed'])

    def test_backend_selection_is_explicit_and_recorded(self):
        from kinect_depth_probe import summary
        p = DepthProbe(BOOT, clock=lambda: 1., node_clock=lambda: 100.1)
        self.assertEqual(summary(p, samples=3, expected_boot=BOOT)['analysis_backend'], 'python')
        with self.assertRaises(ValueError): DepthProbe(BOOT, backend='auto')
        with patch('kinect_depth_probe.assess_depth', side_effect=RuntimeError('backend failure')):
            self.assertIsNone(p.callback(msg(), runtime_reader=runtime))
            self.assertIsNotNone(p.error)

if __name__ == '__main__': unittest.main()
