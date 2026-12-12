import unittest
import threading
from unittest.mock import patch

try:
    from .android_pairing import AndroidPairingCoordinator, MAX_NS
except ImportError:
    from android_pairing import AndroidPairingCoordinator, MAX_NS


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.c = AndroidPairingCoordinator(invitation_ttl_ns=1_000, max_rtt_ns=100)

    def test_authenticated_owner_and_ntp_success(self):
        inv = self.c.invite(now_ns=10_000, owner_authenticated=True)
        result = self.c.accept(inv.challenge, server_times=(10_000, 10_040),
                               client_times=(10_010, 10_020), now_ns=10_040)
        self.assertIsNotNone(result)
        self.assertEqual(result.calibration.offset_ns, 5)
        self.assertEqual(result.calibration.uncertainty_ns, 20)
        self.assertFalse(result.session.status(now_ns=10_040)['camera_consent'])

    def test_owner_bool_challenge_one_use_and_expiry(self):
        with self.assertRaises(ValueError):
            self.c.invite(now_ns=1, owner_authenticated=1)
        inv = self.c.invite(now_ns=1, owner_authenticated=True)
        self.assertIsNone(self.c.accept('wrong', server_times=(1, 2), client_times=(1, 1), now_ns=2))
        self.assertIsNone(self.c.accept(inv.challenge, server_times=(1, 2), client_times=(1, 1), now_ns=1_001))
        self.assertIsNone(self.c.accept(inv.challenge, server_times=(1, 2), client_times=(1, 1), now_ns=2))
        self.assertIsNone(self.c.accept(inv.challenge, server_times=(1, 2), client_times=(1, 1), now_ns=3))

    def test_untrusted_or_bad_server_times_cannot_advance_clock(self):
        inv = self.c.invite(now_ns=100, owner_authenticated=True)
        for times, clients in (((99, 120), (105, 110)), ((100, 99), (105, 110)),
                               ((100, 119), (105, 110))):
            self.assertIsNone(self.c.accept(inv.challenge, server_times=times,
                                             client_times=clients, now_ns=120))
        self.assertEqual(self.c.invitation.challenge, inv.challenge)
        self.assertIsNone(self.c.accept(inv.challenge, server_times=(100, 1_000),
                                         client_times=(105, 110), now_ns=1_000))

    def test_rtt_bounds_clock_rollback_and_consent_strictness(self):
        inv = self.c.invite(now_ns=100, owner_authenticated=True)
        self.assertIsNone(self.c.accept(inv.challenge, server_times=(100, 202),
                                        client_times=(101, 102), now_ns=201))
        self.c.revoke(now_ns=201)
        self.assertIsNone(self.c.invitation)
        inv = self.c.invite(now_ns=300, owner_authenticated=True)
        self.assertIsNone(self.c.accept(inv.challenge, server_times=(300, 310),
                                        client_times=(301, 305), now_ns=310, camera=1))

    def _pair(self, now=10_000, **kw):
        i = self.c.invite(now_ns=now, owner_authenticated=True)
        return self.c.accept(i.challenge, server_times=(now, now + 20),
                              client_times=(now + 5, now + 5), now_ns=now + 20, **kw)

    def test_old_returned_session_rejects_ingest_after_replacement(self):
        first = self._pair()
        old = first.session
        second = self._pair(now=20_000)
        meta = {'device_id':'d','frame_id':'f','calibration_id':None,'units':'SI'}
        payload = {'accelerometer_m_s2':[0,0,0], 'gyro_rad_s':[0,0,0]}
        self.assertFalse(old.ingest('imu', token=first.token, epoch=first.epoch, seq=1,
                                    capture_ns=10_000, received_ns=10_020, payload=payload, metadata=meta))
        self.assertFalse(old.status(now_ns=10_020)['active'])
        self.assertTrue(second.session.status(now_ns=20_020)['active'])

    def test_rollback_is_permanent_for_all_lifecycle_methods(self):
        self._pair(now=100)
        self.assertIsNone(self.c.accept('x'*43, server_times=(100,101), client_times=(100,100), now_ns=99))
        with self.assertRaises(ValueError): self.c.invite(now_ns=100, owner_authenticated=True)
        self.c.expire(now_ns=100)
        with self.assertRaises(ValueError): self.c.invite(now_ns=100, owner_authenticated=True)

    def test_expired_accept_cannot_rewind(self):
        i = self.c.invite(now_ns=100, owner_authenticated=True)
        self.assertIsNone(self.c.accept(i.challenge, server_times=(100,1100), client_times=(100,100), now_ns=1100))
        self.assertIsNone(self.c.invitation)
        self.assertIsNone(self.c.accept(i.challenge, server_times=(100,101), client_times=(100,100), now_ns=101))

    def test_challenge_type_length_and_unicode_rejected(self):
        i = self.c.invite(now_ns=1, owner_authenticated=True)
        for value in (None, 1, '', 'x'*42, 'x'*44, '\N{SNOWMAN}'*43):
            self.assertIsNone(self.c.accept(value, server_times=(1,2), client_times=(1,1), now_ns=2))
        self.assertIsNotNone(self.c.invitation)

    def test_timestamp_shapes_and_types_rejected(self):
        i = self.c.invite(now_ns=1, owner_authenticated=True)
        for st, ct in (((1,), (1,1)), ((1,2,3), (1,1)), ((1,2), (1,)),
                       ((True,2), (1,1)), ((1,2), (1.0,1))):
            self.assertIsNone(self.c.accept(i.challenge, server_times=st, client_times=ct, now_ns=2))

    def test_timestamp_bounds_offset_and_max_ns(self):
        i = self.c.invite(now_ns=100, owner_authenticated=True)
        for st, ct in (((-1,2), (1,1)), ((100,2), (1,1))):
            self.assertIsNone(self.c.accept(i.challenge, server_times=st, client_times=ct, now_ns=101))

    def test_rtt_100ms_boundary_accepts_and_over_rejects(self):
        c = AndroidPairingCoordinator()
        i = c.invite(now_ns=1_000_000_000, owner_authenticated=True)
        result = c.accept(i.challenge, server_times=(i.issued_ns, i.issued_ns+100_000_000),
                          client_times=(1_000_000,1_000_000), now_ns=i.issued_ns+100_000_000)
        self.assertIsNotNone(result)
        self.assertEqual(result.calibration.uncertainty_ns,50_000_000)
        i = c.invite(now_ns=2_000_000_000, owner_authenticated=True)
        self.assertIsNone(c.accept(i.challenge,server_times=(i.issued_ns,i.issued_ns+100_000_001),
                          client_times=(1_000_000,1_000_000),now_ns=i.issued_ns+100_000_001))

    def test_client_processing_10ms_boundary_and_over_reject(self):
        c = AndroidPairingCoordinator()
        for index,(processing, accepted) in enumerate(((10_000_000, True),(10_000_001,False))):
            i = c.invite(now_ns=100_000_000+index*100_000_000, owner_authenticated=True)
            result=c.accept(i.challenge,server_times=(i.issued_ns,i.issued_ns+20_000_000),
                            client_times=(1_000_000,1_000_000+processing),now_ns=i.issued_ns+20_000_000)
            self.assertEqual(result is not None,accepted)

    def test_consent_false_is_independent_and_strict(self):
        for bad in (1, 0, 'false', None):
            self.c = AndroidPairingCoordinator(invitation_ttl_ns=1_000, max_rtt_ns=100)
            i = self.c.invite(now_ns=1, owner_authenticated=True)
            self.assertIsNone(self.c.accept(i.challenge, server_times=(1,2), client_times=(1,1), now_ns=2, camera=bad))
        result = self._pair(camera=False, imu=False)
        self.assertFalse(result.session.status(now_ns=10_020)['camera_consent'])
        self.assertFalse(result.session.status(now_ns=10_020)['imu_consent'])

    def test_latest_invitation_invalidates_previous(self):
        old = self.c.invite(now_ns=1, owner_authenticated=True)
        new = self.c.invite(now_ns=2, owner_authenticated=True)
        self.assertIsNone(self.c.accept(old.challenge, server_times=(1,2), client_times=(1,1), now_ns=2))
        self.assertIsNotNone(self.c.accept(new.challenge, server_times=(2,3), client_times=(2,2), now_ns=3))

    def test_token_is_unique_and_not_challenge(self):
        a = self._pair(now=100)
        self.c.revoke(now_ns=200)
        b = self._pair(now=300)
        self.assertNotEqual(a.token, b.token)
        self.assertTrue(all(type(x) is bytes and len(x)==32 for x in self.c._tombstones))

    def test_invitation_overflow_is_rejected(self):
        c = AndroidPairingCoordinator(invitation_ttl_ns=1)
        with self.assertRaises(ValueError): c.invite(now_ns=MAX_NS, owner_authenticated=True)

    def test_replay_tombstone_rejects_same_challenge(self):
        i = self.c.invite(now_ns=1, owner_authenticated=True)
        result = self.c.accept(i.challenge, server_times=(1,2), client_times=(1,1), now_ns=2)
        self.assertIsNotNone(result)
        self.assertIsNone(self.c.accept(i.challenge, server_times=(1,2), client_times=(1,1), now_ns=3))

    def test_invite_rollback_does_not_issue_replacement(self):
        self.c.invite(now_ns=100,owner_authenticated=True)
        with self.assertRaises(ValueError): self.c.invite(now_ns=99,owner_authenticated=True)
        self.assertIsNone(self.c.invitation)
        with self.assertRaises(ValueError): self.c.invite(now_ns=101,owner_authenticated=True)

    def test_packet_server_time_cannot_replace_trusted_adapter_clock(self):
        i=self.c.invite(now_ns=100,owner_authenticated=True)
        self.assertIsNone(self.c.accept(i.challenge,server_times=(100,MAX_NS),client_times=(0,0),now_ns=101))
        self.assertIsNotNone(self.c.accept(i.challenge,server_times=(100,101),client_times=(100,100),now_ns=101))

    def test_two_concurrent_accepts_have_only_one_winner(self):
        i=self.c.invite(now_ns=100,owner_authenticated=True)
        barrier=threading.Barrier(3); results=[]
        def run():
            barrier.wait()
            results.append(self.c.accept(i.challenge,server_times=(100,120),client_times=(100,100),now_ns=120))
        threads=[threading.Thread(target=run) for _ in range(2)]
        for t in threads:t.start()
        barrier.wait()
        for t in threads:t.join(1);self.assertFalse(t.is_alive())
        self.assertEqual(sum(r is not None for r in results),1)

    def test_spoofed_processing_cannot_hide_long_exchange(self):
        c=AndroidPairingCoordinator()
        i=c.invite(now_ns=1_000_000_000,owner_authenticated=True)
        self.assertIsNone(c.accept(i.challenge,server_times=(i.issued_ns,i.issued_ns+105_000_000),
                         client_times=(1_000_000,11_000_000),now_ns=i.issued_ns+105_000_000))

    def test_capacity_and_generated_collision_rejected(self):
        self._pair()
        self.c._tombstones={bytes([i])*32 for i in range(256)}
        with self.assertRaises(ValueError):self.c.invite(now_ns=20_000,owner_authenticated=True)
        c=AndroidPairingCoordinator()
        i=c.invite(now_ns=100,owner_authenticated=True)
        with patch('android_pairing.secrets.token_urlsafe',return_value=i.challenge):
            with self.assertRaises(ValueError):c.invite(now_ns=101,owner_authenticated=True)


if __name__ == '__main__':
    unittest.main()
