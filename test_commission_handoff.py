import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch
import commission_handoff as h


class Tests(unittest.TestCase):
    def fixture(self,stack):
        path=Mock(); path.is_file.return_value=True
        path.read_text.return_value='{"motion_enabled":false}'
        stack.enter_context(patch.object(h,'Path',return_value=path))
        stack.enter_context(patch.object(h.m,'FAULT',Mock(exists=Mock(return_value=False))))
        stack.enter_context(patch.object(h.m,'ensure_parent'))
        stack.enter_context(patch.object(h.subprocess,'run'))
        stack.enter_context(patch.object(h.time,'sleep'))
        stack.enter_context(patch.object(h.m,'Ownership'))
        port=Mock(); port.write.side_effect=lambda b:len(b)
        stack.enter_context(patch.object(h.m,'open_port',return_value=port))
        stack.enter_context(patch.object(h.m,'validate_fd'))
        stack.enter_context(patch.object(h.m,'persist_reading'))
        query=stack.enter_context(patch.object(h.m,'query',side_effect=lambda p,mode,counts=None:dict(mode=mode,counts=(100,200),requested=(0,0))))
        return port,query

    def test_two_same_epoch_handoffs_never_drive_nonzero(self):
        with ExitStack() as stack:
            port,query=self.fixture(stack); result=h.run()
        self.assertTrue(result['passed'],result)
        self.assertEqual(len(result['transitions']),2)
        commands=[c.args[0] for c in port.write.call_args_list]
        self.assertTrue(all(c in (b'\x80',h.m.SAFE,h.m.ZERO,h.m.POWER) for c in commands))
        self.assertEqual(commands.count(h.m.POWER),1)
        for pair in result['transitions']:
            self.assertEqual(pair['safe']['mode'],2); self.assertEqual(pair['passive']['mode'],1)
        self.assertEqual(commands[-2:],[h.m.ZERO,h.m.POWER])

    def test_count_change_fails_and_still_cleans_up(self):
        with ExitStack() as stack:
            port,query=self.fixture(stack)
            query.side_effect=RuntimeError('Uncommanded encoder change')
            result=h.run()
        self.assertFalse(result['passed']); self.assertFalse(result['command_sent'])
        self.assertEqual([c.args[0] for c in port.write.call_args_list][-2:],[h.m.ZERO,h.m.POWER])

if __name__=='__main__': unittest.main()
