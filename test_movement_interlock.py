import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from contextlib import ExitStack

import commission_movement as movement
from oi_frame_transport import FramePort, FramingUnknown


class InterlockTests(unittest.TestCase):
    def paths(self):
        directory = tempfile.TemporaryDirectory()
        root = Path(directory.name)
        return directory, root / 'fault.json', root / 'latest.json'

    def test_exclusive_arm_blocks_second_run(self):
        temp, fault, latest = self.paths()
        try:
            with patch.object(movement, 'FAULT', fault), patch.object(movement, 'LATEST', latest):
                movement.arm_latch('one')
                with self.assertRaises(FileExistsError): movement.arm_latch('two')
        finally: temp.cleanup()

    def test_wrong_owner_cannot_clear(self):
        temp, fault, latest = self.paths()
        try:
            with patch.object(movement, 'FAULT', fault), patch.object(movement, 'LATEST', latest):
                movement.arm_latch('one')
                with self.assertRaises(RuntimeError): movement.clear_owned_latch('two')
                self.assertTrue(fault.exists())
        finally: temp.cleanup()

    def test_persist_clears_only_verified_settled_cleanup(self):
        temp, fault, latest = self.paths()
        try:
            with patch.object(movement, 'FAULT', fault), patch.object(movement, 'LATEST', latest):
                movement.arm_latch('one')
                base = {'passed': True, 'stop_verified': True,
                        'cleanup': {'zero_written': True, 'power_written': True}}
                movement.persist_reading(base, None, 1.0, 'one')
                self.assertFalse(fault.exists()); self.assertTrue(latest.exists())
        finally: temp.cleanup()

    def test_failure_keeps_latch(self):
        temp, fault, latest = self.paths()
        try:
            with patch.object(movement, 'FAULT', fault), patch.object(movement, 'LATEST', latest):
                movement.arm_latch('one')
                movement.persist_reading({'error': 'late', 'passed': False,
                                          'cleanup': {'zero_written': True, 'power_written': True}}, None, 1.0, 'one')
                self.assertTrue(fault.exists())
        finally: temp.cleanup()

    def test_frame_port_partial_write_latches_and_blocks_power(self):
        raw = Mock(); raw.write.side_effect = [1, RuntimeError('tty fault')]
        port = FramePort(raw)
        result = movement.cleanup_port(port)
        self.assertFalse(result['zero_written']); self.assertFalse(result['power_written'])
        self.assertTrue(port.framing_unknown)
        self.assertEqual(raw.write.call_count, 2)

    def test_known_suffix_writes_complete(self):
        raw = Mock(); raw.write.side_effect = lambda data: len(data)
        port = FramePort(raw)
        self.assertEqual(port.write(b'\x80'), 1)
        self.assertFalse(port.framing_unknown)

    def test_execute_unknown_command_or_zero_retains_real_latch(self):
        from test_commission_movement import Tests
        real_arm = movement.arm_latch; real_persist = movement.persist_reading
        for fail_frame in (movement.validate_profile('forward', 300), movement.ZERO):
            with self.subTest(frame=fail_frame), tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
                raw, connection, _ = Tests().setup_owner(stack)
                fault = Path(directory) / 'fault.json'; latest = Path(directory) / 'latest.json'
                stack.enter_context(patch.object(movement, 'FAULT', fault))
                stack.enter_context(patch.object(movement, 'LATEST', latest))
                stack.enter_context(patch.object(movement, 'arm_latch', real_arm))
                stack.enter_context(patch.object(movement, 'persist_reading', real_persist))
                partial = [False]
                def transport(frame):
                    if partial[0]: raise OSError('position unknown')
                    if frame == fail_frame: partial[0] = True; return 1
                    return len(frame)
                raw.write.side_effect = transport
                result = movement.execute_owner(connection, 'forward', 300)
                self.assertFalse(result['passed']); self.assertTrue(fault.exists())
                self.assertNotIn(movement.POWER, [c.args[0] for c in raw.write.call_args_list])
                self.assertFalse(result['cleanup']['power_written'])

    def test_execute_known_command_suffix_clears_real_latch(self):
        from test_commission_movement import Tests
        real_arm = movement.arm_latch; real_persist = movement.persist_reading
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            raw, connection, _ = Tests().setup_owner(stack)
            fault = Path(directory) / 'fault.json'; latest = Path(directory) / 'latest.json'
            stack.enter_context(patch.object(movement, 'FAULT', fault))
            stack.enter_context(patch.object(movement, 'LATEST', latest))
            stack.enter_context(patch.object(movement, 'arm_latch', real_arm))
            stack.enter_context(patch.object(movement, 'persist_reading', real_persist))
            raw.write.side_effect = lambda frame: 1 if frame == movement.validate_profile('forward', 300) else len(frame)
            result = movement.execute_owner(connection, 'forward', 300)
            self.assertTrue(result['passed'], result); self.assertFalse(fault.exists())


if __name__ == '__main__':
    unittest.main()
