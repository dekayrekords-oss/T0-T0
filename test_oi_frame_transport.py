import unittest
from unittest.mock import Mock
from oi_frame_transport import FramePort, FramingUnknown


class Tests(unittest.TestCase):
    def test_partial_known_suffix_completed(self):
        p = Mock(); p.write.side_effect = [1, 2, 2]
        self.assertEqual(FramePort(p).write(b'\x91\0\0\0\0'), 5)
        self.assertEqual([c.args[0] for c in p.write.call_args_list],
                         [b'\x91\0\0\0\0', b'\0\0\0\0', b'\0\0'])

    def test_unknown_exception_prevents_next_opcode(self):
        p = Mock(); p.write.side_effect = OSError('USB failed')
        framed = FramePort(p)
        with self.assertRaises(FramingUnknown): framed.write(b'\x91\0\0\0\0')
        with self.assertRaises(FramingUnknown): framed.write(b'\x85')
        self.assertEqual(p.write.call_count, 1)

    def test_keyboard_interrupt_from_raw_write_latches_unknown(self):
        p = Mock(); p.write.side_effect = KeyboardInterrupt
        framed = FramePort(p)
        with self.assertRaises(FramingUnknown): framed.write(b'\x91\0\0\0\0')
        self.assertTrue(framed.framing_unknown)
        with self.assertRaises(FramingUnknown): framed.write(b'\x85')
        self.assertEqual(p.write.call_count, 1)

    def test_keyboard_interrupt_after_partial_write_latches_unknown(self):
        p = Mock(); p.write.side_effect = [1]
        clock = Mock(side_effect=[0, KeyboardInterrupt])
        framed = FramePort(p, clock=clock)
        with self.assertRaises(FramingUnknown): framed.write(b'\x91\0\0\0\0')
        self.assertTrue(framed.framing_unknown)
        with self.assertRaises(FramingUnknown): framed.write(b'\x85')
        self.assertEqual(p.write.call_count, 1)

    def test_partial_then_zero_latches(self):
        p = Mock(); p.write.side_effect = [1, 0]
        framed = FramePort(p)
        with self.assertRaises(FramingUnknown): framed.write(b'\x91\0\0\0\0')
        with self.assertRaises(FramingUnknown): framed.write(b'\x85')
        self.assertEqual(p.write.call_count, 2)

    def test_no_bytes_can_try_next_opcode(self):
        p = Mock(); p.write.side_effect = [0, 1]
        framed = FramePort(p)
        with self.assertRaises(RuntimeError): framed.write(b'\x91\0\0\0\0')
        self.assertEqual(framed.write(b'\x85'), 1)
