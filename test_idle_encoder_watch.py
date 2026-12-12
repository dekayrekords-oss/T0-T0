"""Run on TX2 host (pyserial installed); all serial and locking are mocked."""
import struct
import unittest
from unittest.mock import patch
import idle_encoder_watch as watch

class FakeSerial:
    def __init__(self,raw):self.raw=raw;self.writes=[];self.closed=False
    def open(self):pass
    def reset_input_buffer(self):pass
    def write(self,data):self.writes.append(data);return len(data)
    def read(self,n):return self.raw
    def close(self):self.closed=True

class Tests(unittest.TestCase):
    def test_empty_reply_recovers_once_by_reopen(self):
        empty=FakeSerial(b'');good=FakeSerial(struct.pack('>6BHHhh',1,0,0,0,0,0,100,200,0,0))
        with patch.object(watch,'Ownership'),patch.object(watch.serial,'Serial',side_effect=[empty,good]):
            result=watch.read_idle();self.assertEqual(result['reconnects'],1)
            self.assertEqual(empty.writes,[watch.REQUEST]);self.assertEqual(good.writes,[watch.REQUEST])
            self.assertTrue(empty.closed and good.closed)
    def test_recovery_still_checks_safety(self):
        empty=FakeSerial(b'');bad=FakeSerial(struct.pack('>6BHHhh',1,1,0,0,0,0,100,200,0,0))
        with patch.object(watch,'Ownership'),patch.object(watch.serial,'Serial',side_effect=[empty,bad]):
            with self.assertRaises(RuntimeError):watch.read_idle()
    def test_recovery_has_total_time_bound(self):
        fake=FakeSerial(struct.pack('>6BHHhh',1,0,0,0,0,0,100,200,0,0))
        with patch.object(watch,'Ownership'),patch.object(watch.serial,'Serial',return_value=fake),patch.object(watch.time,'monotonic',side_effect=[0.,.6]):
            with self.assertRaises(RuntimeError):watch.read_idle()
    def test_cliff_fault_records_raw_packet_without_retry(self):
        raw=struct.pack('>6BHHhh',1,0,0,1,0,0,100,200,0,0)
        fake=FakeSerial(raw)
        with patch.object(watch,'Ownership'),patch.object(watch.serial,'Serial',return_value=fake):
            with self.assertRaises(RuntimeError) as error:watch.read_idle()
            self.assertIn('Cliff sensor asserted',str(error.exception))
            self.assertIn(raw.hex(),str(error.exception))
            self.assertIn('"cliffs": [0, 1, 0, 0]',str(error.exception))
            self.assertEqual(fake.writes,[watch.REQUEST]);self.assertTrue(fake.closed)
    def test_partial_reply_fails_without_retry(self):
        fake=FakeSerial(b'123')
        with patch.object(watch,'Ownership'),patch.object(watch.serial,'Serial',return_value=fake):
            with self.assertRaises(RuntimeError):watch.read_idle()
            self.assertEqual(fake.writes,[watch.REQUEST])
    def test_missing_reply_still_fails(self):
        fake=FakeSerial(b'')
        with patch.object(watch,'Ownership'),patch.object(watch.serial,'Serial',return_value=fake):
            with self.assertRaises(RuntimeError):watch.read_idle()
            self.assertEqual(fake.writes,[watch.REQUEST,watch.REQUEST])
    def test_query_only_and_cleanup(self):
        fake=FakeSerial(struct.pack('>6BHHhh',1,0,0,0,0,0,100,200,0,0))
        with patch.object(watch,'Ownership') as owner,patch.object(watch.serial,'Serial',return_value=fake):
            result=watch.read_idle()
            self.assertEqual(result['counts'],(100,200))
            self.assertEqual(fake.writes,[watch.REQUEST]);self.assertTrue(fake.closed)
            owner.return_value.release.assert_called_once()
    def test_active_mode_rejected_no_stop_command(self):
        fake=FakeSerial(struct.pack('>6BHHhh',2,0,0,0,0,0,100,200,50,0))
        with patch.object(watch,'Ownership'),patch.object(watch.serial,'Serial',return_value=fake):
            with self.assertRaises(RuntimeError):watch.read_idle()
            self.assertEqual(fake.writes,[watch.REQUEST]);self.assertTrue(fake.closed)
    def test_busy_never_opens_serial(self):
        with patch.object(watch,'Ownership') as owner,patch.object(watch.serial,'Serial') as serial:
            owner.return_value.acquire.side_effect=TimeoutError()
            with self.assertRaises(TimeoutError):watch.read_idle()
            serial.assert_not_called()

if __name__=='__main__':unittest.main()
