import struct
import unittest
import tempfile
from unittest.mock import Mock,patch
import stationary_safe as s

def raw(mode=2,cliff=0,bump=0,left=100,speed=0,v=14500,temp=25,source=0,charge=2000,capacity=3000):
    return struct.pack('>6BHHhhHhbHHB',mode,bump,cliff,0,0,0,left,200,speed,0,v,-100,temp,charge,capacity,source)

def port(data):
    p=Mock();p.write.side_effect=lambda b:len(b);p.read.return_value=data
    return p

class Tests(unittest.TestCase):
    def test_clear_sample(self):
        p=port(raw());self.assertEqual(s.query(p,2,(100,200))['counts'],(100,200))
        p.write.assert_called_once_with(s.REQUEST)
    def test_faults_not_masked(self):
        for data in (b'',raw(mode=1),raw(cliff=1),raw(bump=1),raw(left=102),raw(speed=50),raw(v=12500),raw(temp=48),raw(source=1),raw(charge=100)):
            with self.subTest(data=data):
                with self.assertRaises(RuntimeError):s.query(port(data),2,(100,200))
    def test_start_then_close(self):
        p=port(raw());p.read.side_effect=[raw(mode=1)]*3+[raw(),b'\x01']
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p),patch.object(s.time,'sleep'):
            session=s.Session();session.start();self.assertTrue(session.entered)
            session.close();self.assertFalse(session.entered)
        commands=[c[0][0]for c in p.write.call_args_list]
        self.assertEqual(commands,[s.REQUEST]*3+[s.SAFE,s.REQUEST,s.ZERO,s.POWER])
        self.assertTrue(session.shutdown_sent);p.flush.assert_called_once()
    def test_serial_lease_held_until_cleanup(self):
        from serial_ownership import Ownership
        p=port(raw());p.read.side_effect=[raw(mode=1)]*3+[raw(),b'\x01']
        with tempfile.NamedTemporaryFile() as lockfile:
            with patch.object(s,'Ownership',side_effect=lambda:Ownership(lockfile.name)),patch.object(s,'open_port',return_value=p),patch.object(s.time,'sleep'):
                session=s.Session();session.start();other=Ownership(lockfile.name)
                with self.assertRaises(TimeoutError):other.acquire(timeout=0)
                session.close();other.acquire(timeout=0);other.release()
    def test_fault_never_reenters_safe(self):
        p=port(raw(cliff=1));session=s.Session();session.entered=True
        session.counts=(100,200);session.deadline=s.time.monotonic()+10
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p):
            with self.assertRaises(RuntimeError):session.sample()
            with self.assertRaises(RuntimeError):session.start()
        self.assertTrue(session.faulted);p.write.assert_called_once_with(s.REQUEST)
    def test_bad_initial_does_not_enable_safe(self):
        p=port(raw(mode=1,cliff=1))
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p):
            with self.assertRaises(RuntimeError):s.Session().start()
        self.assertEqual([c[0][0]for c in p.write.call_args_list],[s.REQUEST,s.ZERO,s.POWER])
    def test_bad_entry_cleans_up(self):
        p=port(raw());p.read.side_effect=[raw(mode=1)]*3+[raw(cliff=1),b'\x01']
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p),patch.object(s.time,'sleep'):
            with self.assertRaises(RuntimeError):s.Session().start()
        self.assertEqual([c[0][0]for c in p.write.call_args_list][-2:],[s.ZERO,s.POWER])
    def test_expired_never_queries_or_rearms(self):
        session=s.Session();session.entered=True;session.deadline=0
        with patch.object(s,'open_port') as opened:
            with self.assertRaises(RuntimeError):session.sample()
            opened.assert_not_called()
        self.assertTrue(session.faulted)
    def test_failed_power_write_is_not_reported_as_success(self):
        p=port(b'');p.write.side_effect=lambda b:0 if b==s.POWER else len(b)
        session=s.Session();session.entered=True
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p),patch.object(s.time,'sleep'):
            with self.assertRaisesRegex(RuntimeError,'Short serial write'):session.close()
        self.assertTrue(session.entered);self.assertIsNone(session.lease)
        self.assertFalse(session.shutdown_sent)
    def test_slow_sample_rejected(self):
        with patch.object(s.time,'monotonic',side_effect=(0,1)):
            with self.assertRaises(RuntimeError):s.query(port(raw()),2)
    def test_cutoff_thresholds_and_valid_battery_above_threshold(self):
        for values in ({'charge':600},{'charge':599},{'v':13000},{'v':12999}):
            with self.subTest(values=values),self.assertRaises(s.LowBattery) as error:
                s.query(port(raw(**values)),2)
            self.assertIn('power-down required',str(error.exception))
            self.assertEqual(error.exception.state['capacity_mah'],3000)
        self.assertEqual(s.query(port(raw(charge=601,v=13001)),2)['charge_mah'],601)
    def test_invalid_battery_is_not_treated_as_a_healthy_sample(self):
        for values in ({'capacity':0},{'charge':4000},{'v':18001},{'source':1}):
            with self.subTest(values=values),self.assertRaises(RuntimeError):
                s.query(port(raw(**values)),2)
    def test_low_battery_at_start_shuts_down_without_entering_safe(self):
        p=port(raw(mode=1,charge=600));session=s.Session()
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p):
            with self.assertRaises(s.LowBattery):session.start()
            session.close()  # Already cleaned up: must not reopen or wake it.
            with self.assertRaises(RuntimeError):session.start()
        self.assertTrue(session.shutdown_sent)
        self.assertEqual([c[0][0]for c in p.write.call_args_list],[s.REQUEST,s.ZERO,s.POWER])
        self.assertEqual(p.read.call_count,1)
    def test_low_battery_during_session_stops_polling_and_powers_down(self):
        p=port(raw());p.read.side_effect=[raw(mode=1)]*3+[raw(),raw(charge=600)]
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p),patch.object(s.time,'sleep'):
            session=s.Session();session.start()
            with self.assertRaises(s.LowBattery):session.sample()
            session.close()
            with self.assertRaises(RuntimeError):session.sample()
        self.assertEqual([c[0][0]for c in p.write.call_args_list],
                         [s.REQUEST]*3+[s.SAFE,s.REQUEST,s.REQUEST,s.ZERO,s.POWER])
        self.assertEqual(p.read.call_count,5)
    def test_failed_zero_stop_still_attempts_power_down(self):
        p=port(b'');p.write.side_effect=lambda b:0 if b==s.ZERO else len(b)
        session=s.Session();session.entered=True
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p):
            with self.assertRaises(RuntimeError):session.close()
        self.assertEqual([c[0][0]for c in p.write.call_args_list],[s.ZERO,s.POWER])
        p.read.assert_not_called()
    def test_shutdown_has_no_start_read_or_wake_and_is_idempotent(self):
        p=port(b'');session=s.Session();session.entered=True
        with patch.object(s,'Ownership'),patch.object(s,'open_port',return_value=p) as opened:
            session.close();session.close()
            opened.assert_called_once()
        self.assertEqual([c[0][0]for c in p.write.call_args_list],[s.ZERO,s.POWER])
        p.read.assert_not_called()
    def test_failed_ownership_never_opens_or_stops_another_owner(self):
        with patch.object(s,'Ownership') as owner,patch.object(s,'open_port') as opened:
            owner.return_value.acquire.side_effect=TimeoutError('reserved')
            session=s.Session()
            with self.assertRaises(TimeoutError):session.start()
            session.close();opened.assert_not_called()

if __name__=='__main__':unittest.main()
