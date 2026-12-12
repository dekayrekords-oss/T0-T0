import struct
import unittest
import multiprocessing
import pickle
import os
from contextlib import ExitStack
from unittest.mock import Mock, patch
import commission_movement as m


class Clock:
    now=0
    def monotonic(self):return self.now
    def sleep(self,n):self.now+=n


class Tests(unittest.TestCase):
    def test_notify_motion_real_pipe_roundtrip(self):
        receiver, sender = multiprocessing.Pipe(duplex=True)
        event = {'event': 'started', 'time': 1.25}
        m.notify_motion(sender, event)
        frame = os.read(receiver.fileno(), 4096)
        size = struct.unpack('!i', frame[:4])[0]
        self.assertEqual(size, len(frame) - 4)
        self.assertEqual(pickle.loads(frame[4:]), event)
        receiver.close(); sender.close()

    def test_notify_motion_eagain_cancels_without_waiting(self):
        class Endpoint:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def send(self, *args): raise BlockingIOError('would block')
        with patch.object(m.os, 'dup', return_value=99), patch.object(m.socket, 'socket', return_value=Endpoint()):
            with self.assertRaises(m.Cancelled): m.notify_motion(Mock(fileno=lambda: 12), {'event': 'started'})

    def test_notify_motion_partial_send_cancels(self):
        class Endpoint:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def send(self, data, flags): return len(data) - 1
            def shutdown(self, how): self.did_shutdown = True
        endpoint = Endpoint()
        with patch.object(m.os, 'dup', return_value=99), patch.object(m.socket, 'socket', return_value=endpoint):
            with self.assertRaises(m.Cancelled): m.notify_motion(Mock(fileno=lambda: 12), {'event': 'stopped'})
        self.assertTrue(endpoint.did_shutdown)
    def setup_owner(self, stack, direction='forward', battery_only=False, fail=None):
        clock=Clock(); p=Mock(); p.write.side_effect=lambda b:len(b)
        p.fileno.return_value=12
        path=Mock();path.is_file.return_value=True
        path.read_text.return_value='{"motion_enabled":false}'
        connection=Mock();connection.poll.side_effect=lambda timeout=0:timeout==.15
        connection.recv.return_value={'action':'go'}
        before={'counts':(100,200),'voltage_mv':15000,'charge_mah':2500,'capacity_mah':2700}
        after=dict(before,counts=(130,230))
        def active(port, requested):
            clock.sleep(.03)
            if fail:raise fail
            return dict(before,requested=requested)
        def settle(fn,**kwargs):
            history=[fn() for _ in range(3)];return tuple(history[-1]),history
        stack.enter_context(patch.object(m,'Path',return_value=path))
        stack.enter_context(patch.object(m,'FAULT',Mock(exists=Mock(return_value=False))))
        stack.enter_context(patch.object(m,'POWER_CUTOFF',Mock(exists=Mock(return_value=False))))
        stack.enter_context(patch.object(m,'MOTION_CUTOFF',Mock(exists=Mock(return_value=False))))
        stack.enter_context(patch.object(m,'require_power_healthy'))
        stack.enter_context(patch.object(m.subprocess,'run'))
        stack.enter_context(patch.object(m,'Ownership'))
        stack.enter_context(patch.object(m,'open_port',return_value=p))
        identity=stack.enter_context(patch.object(m,'validate_fd'))
        stack.enter_context(patch.object(m,'persist_reading'))
        stack.enter_context(patch.object(m,'arm_latch'))
        stack.enter_context(patch.object(m,'_INTERRUPTED',False))
        stack.enter_context(patch.object(m,'_STOP_CHANNEL',None))
        channel=stack.enter_context(patch.object(m,'StopServer'))
        channel.return_value.poll.return_value=False
        stack.enter_context(patch.object(m,'notify_motion'))
        stack.enter_context(patch.object(m.time,'sleep',side_effect=clock.sleep))
        stack.enter_context(patch.object(m.time,'monotonic',side_effect=clock.monotonic))
        stack.enter_context(patch.object(m,'query',side_effect=[before]*5+[after]*3))
        stack.enter_context(patch.object(m,'query_motion',side_effect=active))
        stack.enter_context(patch.object(m,'wait_for_settle',side_effect=settle))
        return p,connection,identity

    def test_signed_commands_and_limits(self):
        for direction, pair in m.PROFILES.items():
            left,right=pair
            self.assertEqual(m.validate_profile(direction,300),struct.pack('>Bhh',145,right,left))
        for direction, duration in (('dock',300),('forward',3000),('forward',True),([],300)):
            with self.assertRaises(ValueError):m.validate_profile(direction,duration)

    def test_success_each_direction_and_duration(self):
        for direction in m.PROFILES:
            for duration in (300,500):
                with self.subTest(direction=direction,duration=duration),ExitStack() as stack:
                    p,conn,_=self.setup_owner(stack)
                    result=m.execute_owner(conn,direction,duration)
                    self.assertTrue(result.get('passed'),result)
                    self.assertEqual(result['encoder_delta_unsigned'],[30,30])
                    self.assertGreater(len(result['active_samples']),1)
                    self.assertAlmostEqual(result['elapsed_to_stop_ms'],duration-50,delta=1)
                    commands=[c.args[0] for c in p.write.call_args_list]
                    self.assertEqual(commands.count(m.validate_profile(direction,duration)),1)
                    self.assertEqual(commands[-2:],[m.ZERO,m.POWER])
                    self.assertTrue(result['cleanup']['power_written'])

    def test_battery_only_never_enters_safe_or_moves(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack)
            result=m.execute_owner(conn,'forward',300,battery_only=True)
        commands=[c.args[0] for c in p.write.call_args_list]
        self.assertNotIn(m.SAFE,commands)
        self.assertFalse(result['command_sent'])
        self.assertTrue(result['battery_only'])

    def test_bad_identity_never_writes(self):
        with ExitStack() as stack:
            p,conn,identity=self.setup_owner(stack)
            identity.side_effect=ValueError('Wrong USB device')
            result=m.execute_owner(conn,'left',300)
        self.assertFalse(result['passed']);p.write.assert_not_called();p.close.assert_called_once()

    def test_active_fault_stops_and_never_rearms(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack,fail=RuntimeError('Bumper asserted'))
            result=m.execute_owner(conn,'forward',500)
        self.assertFalse(result['passed'])
        self.assertIn('Bumper',result['error'])
        commands=[c.args[0] for c in p.write.call_args_list]
        self.assertEqual(commands[-2:],[m.ZERO,m.POWER])
        self.assertEqual(commands.count(m.validate_profile('forward',500)),1)

    def test_cancel_attempts_stop_verification(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack,fail=m.Cancelled('Operator stop'))
            result=m.execute_owner(conn,'reverse',300)
        self.assertTrue(result['cancelled']);self.assertIn('stop_verification',result)
        self.assertTrue(result['cleanup']['zero_written'])

    def test_no_go_never_moves(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack);conn.recv.return_value={'action':'stop'}
            result=m.execute_owner(conn,'right',300)
        self.assertFalse(result['command_sent']);self.assertTrue(result['cancelled'])

    def test_zero_failure_still_attempts_power(self):
        p=Mock();p.write.side_effect=lambda b:0 if b==m.ZERO else len(b)
        result=m.cleanup_port(p)
        self.assertFalse(result['zero_written']);self.assertTrue(result['power_written'])
        self.assertEqual([c.args[0] for c in p.write.call_args_list],[m.ZERO,m.POWER])

    def test_lost_supervisor_or_signal_is_stop(self):
        c=Mock();c.poll.return_value=True;c.recv.side_effect=EOFError
        with self.assertRaises(m.Cancelled):m.ensure_parent(c)
        with patch.object(m,'_INTERRUPTED',True),self.assertRaises(m.Cancelled):m.ensure_parent(Mock())

    def test_interlock_write_failure_sends_no_nonzero(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack)
            stack.enter_context(patch.object(m,'arm_latch',side_effect=OSError('fsync failed')))
            result=m.execute_owner(conn,'forward',300)
        self.assertFalse(result['command_sent']); self.assertFalse(result['passed'])
        self.assertNotIn(m.validate_profile('forward',300),[c.args[0] for c in p.write.call_args_list])

    def test_persistence_failure_cannot_report_pass(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack)
            stack.enter_context(patch.object(m,'persist_reading',side_effect=OSError('disk failed')))
            result=m.execute_owner(conn,'forward',300)
        self.assertFalse(result['passed']); self.assertIn('do not re-arm',result['error'])

    def test_cutoff_marker_prevents_any_nonzero(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack)
            stack.enter_context(patch.object(m,'POWER_CUTOFF',Mock(exists=Mock(return_value=True))))
            result=m.execute_owner(conn,'forward',300)
        self.assertFalse(result['command_sent']); self.assertTrue(result['cancelled'])

    def test_power_health_requires_fresh_valid_voltage_above_cutoff(self):
        import json
        healthy = dict(sampled_at=100.0, voltage_v=20.0, valid=True,
                       failures=0, movement_inhibited=False, shutdown_requested=False)
        cases = [dict(healthy, voltage_v=17.3), dict(healthy, voltage_v=17.2),
                 dict(healthy, voltage_v=float('nan')), dict(healthy, voltage_v=True),
                 dict(healthy, valid=False), dict(healthy, sampled_at=99.4),
                 dict(healthy, sampled_at=100.2), dict(healthy, movement_inhibited=True),
                 dict(healthy, shutdown_requested=True)]
        cases.extend(dict(healthy, failures=value)
                     for value in (1, -1, 0.0, False, True, None, '0'))
        cases.append({key: value for key, value in healthy.items() if key != 'failures'})
        with patch.object(m.time, 'time', return_value=100.1), \
             patch.object(m, 'POWER_HEALTH') as path:
            path.read_text.return_value = json.dumps(healthy)
            m.require_power_healthy()
            for bad in cases:
                with self.subTest(bad=bad):
                    path.read_text.return_value = json.dumps(bad)
                    with self.assertRaises(m.Cancelled): m.require_power_healthy()

    def test_motion_cutoff_marker_prevents_any_nonzero(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack)
            stack.enter_context(patch.object(m,'MOTION_CUTOFF',Mock(exists=Mock(return_value=True))))
            result=m.execute_owner(conn,'forward',300)
        self.assertFalse(result['command_sent']); self.assertTrue(result['cancelled'])

    def test_manual_stop_channel_cancels_before_nonzero(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack)
            channel=stack.enter_context(patch.object(m,'StopServer'))
            channel.return_value.poll.return_value=True
            result=m.execute_owner(conn,'forward',300)
        self.assertFalse(result['command_sent']); self.assertTrue(result['cancelled'])
        self.assertEqual(result['error'],'Manual STOP requested')
        channel.return_value.close.assert_called_once()

    def test_failed_active_notification_still_zeroes_and_verifies_stop(self):
        with ExitStack() as stack:
            p,conn,_=self.setup_owner(stack)
            stack.enter_context(patch.object(m,'notify_motion',side_effect=m.Cancelled('IPC would block')))
            result=m.execute_owner(conn,'forward',300)
        self.assertTrue(result['cancelled']); self.assertTrue(result['stop_verified'])
        self.assertEqual([c.args[0] for c in p.write.call_args_list][-2:],[m.ZERO,m.POWER])
        self.assertTrue(all(c.args[0]['event'] not in ('started','stopped') for c in conn.send.call_args_list))


if __name__=='__main__':unittest.main()
