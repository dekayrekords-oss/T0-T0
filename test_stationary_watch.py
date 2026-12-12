import unittest
import os
from unittest.mock import Mock,patch
import stationary_watch as w

class Tests(unittest.TestCase):
    def run_case(self,side_effect,close_error=None):
        session=Mock();session.start.return_value={};session.sample.side_effect=side_effect;session.close.side_effect=close_error
        handler=Mock(level=20);handler.handle.return_value=True
        with patch.object(w,'restrict_privileges'),patch.object(w.signal,'signal'),patch.object(w,'Session',return_value=session),patch.object(w,'Events')as events,patch.object(w,'RotatingFileHandler',return_value=handler),patch.object(w,'logging')as log,patch.object(w.time,'sleep'),patch('sys.argv',['stationary_watch.py']):
            rc=w.main()
        return rc,session,events.return_value

    def test_termination_always_cleans_up_and_faults_pose(self):
        rc,session,events=self.run_case(KeyboardInterrupt())
        self.assertEqual(rc,0);session.close.assert_called_once()
        self.assertEqual(events.send.call_args[0],('idle_fault',));events.close.assert_called_once()
    def test_sensor_fault_does_not_rearm(self):
        rc,session,events=self.run_case(RuntimeError('cliff asserted'))
        self.assertEqual(rc,1);session.start.assert_called_once();session.close.assert_called_once()
        self.assertIn('cliff asserted',events.send.call_args[1]['reason'])
    def test_expiry_is_intentional_stop_but_invalidates_pose(self):
        rc,session,events=self.run_case(w.SessionExpired('time limit reached'))
        self.assertEqual(rc,0);session.close.assert_called_once()
        self.assertEqual(events.send.call_args[1]['serial_health']['errors'],0)
        self.assertIn('time limit',events.send.call_args[1]['reason'])
    def test_cleanup_failure_is_failure(self):
        rc,_,_=self.run_case(KeyboardInterrupt(),RuntimeError('passive not verified'))
        self.assertEqual(rc,1)
    def test_low_battery_is_intentional_shutdown_not_serial_error(self):
        rc,session,events=self.run_case(w.LowBattery('Low battery: 20%; power-down required',{}))
        self.assertEqual(rc,0);session.close.assert_called_once()
        self.assertEqual(events.send.call_args[1]['serial_health']['errors'],0)
        self.assertIn('Low battery',events.send.call_args[1]['reason'])
    def test_maintenance_duration_override_keeps_bounded_session(self):
        with patch.dict(os.environ,{'TOTO_STATIONARY_DURATION':'1234'}):
            session=Mock();session.start.return_value={};session.sample.side_effect=KeyboardInterrupt()
            handler=Mock(level=20)
            with patch.object(w,'restrict_privileges'),patch.object(w.signal,'signal'),patch.object(w,'Session',return_value=session) as cls,patch.object(w,'Events'),patch.object(w,'RotatingFileHandler',return_value=handler),patch.object(w,'logging'),patch('sys.argv',['stationary_watch.py']):
                self.assertEqual(w.main(),0);cls.assert_called_once_with(1234)
    def test_telemetry_failure_cannot_skip_power_down(self):
        session=Mock();session.start.return_value={};session.sample.side_effect=KeyboardInterrupt()
        handler=Mock(level=20)
        with patch.object(w,'restrict_privileges'),patch.object(w.signal,'signal'),patch.object(w,'Session',return_value=session),patch.object(w,'Events') as events,patch.object(w,'RotatingFileHandler',return_value=handler),patch.object(w,'logging'),patch('sys.argv',['stationary_watch.py']):
            events.return_value.send.side_effect=RuntimeError('telemetry failed')
            with self.assertRaisesRegex(RuntimeError,'telemetry failed'):w.main()
        session.close.assert_called_once()
    def test_safe_telemetry_has_real_mode_and_stationary_flag(self):
        state=dict(counts=(100,200),requested=(0,0),remaining_s=30,voltage_mv=14500,
                   current_ma=-200,temperature_c=25,charge_mah=2000,capacity_mah=3000,charging_source=0)
        rc,_,events=self.run_case([state,KeyboardInterrupt()])
        self.assertEqual(rc,0)
        first=events.send.call_args_list[0]
        self.assertEqual(first[0],('idle',));self.assertEqual(first[1]['mode'],2)
        self.assertTrue(first[1]['stationary_only']);self.assertEqual(first[1]['remaining_s'],30)

if __name__=='__main__':unittest.main()
