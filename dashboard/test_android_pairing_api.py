import threading
import unittest

from android_pairing_api import AndroidPairingAPI
from android_pairing import AndroidPairingCoordinator, MAX_NS


class API(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000_000
        self.api = AndroidPairingAPI(
            coordinator=AndroidPairingCoordinator(invitation_ttl_ns=30_000_000_000),
            clock_ns=lambda: self.now)

    def invite(self):
        return self.api.invite(owner_authenticated=True)

    def exchange(self, *, challenge=None):
        i = self.invite() if challenge is None else {'challenge': challenge}
        p = self.api.present({'challenge': i['challenge']})
        return i, p

    def complete(self, p, **kw):
        self.now += 20_000_000
        return self.api.complete({'exchange_id': p['exchange_id'],
            'challenge': p['challenge'], 'client_times': (10, 10), **kw})

    def test_human_qr_delay_then_fast_exchange(self):
        i = self.invite(); self.now += 15_000_000_000
        p = self.api.present({'challenge': i['challenge']})
        self.now += 20_000_000
        self.assertIsNotNone(self.api.complete({'exchange_id': p['exchange_id'],
            'challenge': p['challenge'], 'client_times': (10, 10)}))

    def test_wrong_challenge_foreign_exchange_and_replay(self):
        _, p = self.exchange()
        self.assertIsNone(self.api.complete({'exchange_id': p['exchange_id'],
            'challenge': 'x' * 43, 'client_times': (1, 1)}))
        self.assertIsNone(self.api.complete({'exchange_id': 'foreign',
            'challenge': p['challenge'], 'client_times': (1, 1)}))
        self.assertIsNotNone(self.complete(p))
        self.assertIsNone(self.complete(p))

    def test_expired_invitation_and_exchange(self):
        i = self.invite(); self.now += 30_000_000_000
        self.assertIsNone(self.api.present({'challenge': i['challenge']}))
        i, p = self.exchange(); self.now += 100_000_001
        self.assertIsNone(self.api.complete({'exchange_id': p['exchange_id'],
            'challenge': p['challenge'], 'client_times': (1, 1)}))

    def test_concurrent_completion_has_one_winner(self):
        _, p = self.exchange(); out = []; barrier = threading.Barrier(3)
        def run():
            barrier.wait(); out.append(self.complete(p))
        ts = [threading.Thread(target=run) for _ in range(2)]
        for t in ts: t.start()
        barrier.wait()
        for t in ts: t.join()
        self.assertEqual(sum(x is not None for x in out), 1)

    def test_packet_times_cannot_forge_clock(self):
        _, p = self.exchange()
        self.assertIsNone(self.api.complete({'exchange_id': p['exchange_id'],
            'challenge': p['challenge'], 'client_times': (0, MAX_NS),
            'now_ns': MAX_NS, 't0': 0, 't3': MAX_NS}))
        self.assertEqual(self.now, 1_000_000_000)

    def test_token_hidden_until_complete_and_authenticated_status(self):
        _, p = self.exchange(); self.assertNotIn('token', p)
        self.assertIsNone(self.api.status('not-a-token', 0))
        r = self.complete(p); self.assertEqual(set(r), {'token', 'epoch'})
        self.assertIsNotNone(self.api.status(r['token'], r['epoch']))
        self.assertIsNone(self.api.status(r['token'], r['epoch'] + 1))

    def test_false_consents_are_independent(self):
        _, p = self.exchange(); r = self.complete(p, camera=False, imu=False)
        s = self.api.status(r['token'], r['epoch'])
        self.assertFalse(s['camera_consent']); self.assertFalse(s['imu_consent'])
        self.assertEqual(self.api.consent(r['token'], r['epoch'], owner_authenticated=True, camera=True)['epoch'], r['epoch'] + 1)
        self.assertIsNone(self.api.status(r['token'], r['epoch']))  # consent rotates epoch

    def test_consent_and_observation_are_session_authenticated(self):
        _, p = self.exchange(); self.now += 20_000_000; r = self.api.complete({'exchange_id':p['exchange_id'],'challenge':p['challenge'],'client_times':(1,1),'imu':True}, owner_authenticated=True)
        payload = {'seq': 1, 'capture_ns': 10, 'payload':
            {'accelerometer_m_s2': [0, 0, 0], 'gyro_rad_s': [0, 0, 0]},
            'metadata': {'device_id': 'd', 'frame_id': 'f', 'calibration_id': None, 'units': 'SI'}}
        self.assertTrue(self.api.observe('imu', token=r['token'], epoch=r['epoch'], payload=payload))
        self.assertFalse(self.api.observe('imu', token='bad', epoch=r['epoch'], payload=payload))

    def test_revoke_invalidates_returned_session(self):
        _, p = self.exchange(); r = self.complete(p); self.api.revoke(owner_authenticated=True)
        self.assertIsNone(self.api.status(r['token'], r['epoch']))
        self.assertIsNone(self.api.consent(r['token'], r['epoch'], owner_authenticated=True, imu=True))

    def test_rollback_is_permanent(self):
        _, p = self.exchange(); r = self.complete(p); self.now -= 1
        self.assertIsNone(self.api.status(r['token'], r['epoch']))
        with self.assertRaises(ValueError): self.api.invite(owner_authenticated=True)

    def test_strict_request_types_and_fields(self):
        bad = AndroidPairingAPI(clock_ns=lambda: True)
        with self.assertRaises(ValueError): bad.invite(owner_authenticated=True)
        self.assertIsNone(self.api.present({'challenge': 1}))
        self.assertIsNone(self.api.present({'challenge': 'x', 'extra': 1}))
        _, p = self.exchange()
        self.assertIsNone(self.api.complete({'exchange_id': p['exchange_id'],
            'challenge': p['challenge'], 'client_times': [1]}))

    def test_capacity_and_bounds_fail_closed(self):
        self.api._exchanges = {str(i): ('x', self.now) for i in range(256)}
        self.assertIsNone(self.api.present({'challenge': 'x' * 43}))
        with self.assertRaises(ValueError): AndroidPairingCoordinator(invitation_ttl_ns=30_000_000_001)

    def test_invite_requires_authenticated_owner(self):
        for value in (False, 1, None, 'yes'):
            with self.assertRaises(ValueError): self.api.invite(owner_authenticated=value)

    def test_complete_defaults_consents_false_and_rejects_bad_consent_types(self):
        _, p = self.exchange(); self.assertIsNone(self.complete(p, camera=1))
        _, p = self.exchange(); r = self.complete(p)
        s = self.api.status(r['token'], r['epoch'])
        self.assertFalse(s['camera_consent'] or s['imu_consent'])

    def test_observation_rejects_bad_payload_envelope(self):
        _, p = self.exchange(); self.now += 20_000_000; r = self.api.complete({'exchange_id':p['exchange_id'],'challenge':p['challenge'],'client_times':(1,1),'imu':True}, owner_authenticated=True)
        for payload in ({}, {'seq': 1}, {'seq': 1, 'capture_ns': 1, 'payload': [], 'metadata': {}}):
            self.assertFalse(self.api.observe('imu', token=r['token'], epoch=r['epoch'], payload=payload))

    def test_non_string_exchange_ids_never_crash(self):
        for eid in ([], {}, None, 1):
            self.assertIsNone(self.api.complete({'exchange_id': eid, 'challenge': 'x', 'client_times': (1, 1)}))

    def test_expired_capacity_recovers_after_new_invitation(self):
        i = self.invite(); p = self.api.present({'challenge': i['challenge']})
        self.api._exchanges.update({str(n): ('x', self.now, self.now + 1) for n in range(255)})
        self.now += 2; self.assertIsNotNone(self.api.present({'challenge': i['challenge']}))
        i = self.invite(); self.assertIsNotNone(self.api.present({'challenge': i['challenge']}))

    def test_denied_invite_preserves_exchange(self):
        i = self.invite(); p = self.api.present({'challenge': i['challenge']})
        with self.assertRaises(ValueError): self.api.invite(owner_authenticated=False)
        self.assertIsNotNone(self.complete(p))

    def test_rollback_latches_all_api_paths(self):
        # A fresh coordinator for EACH path: the first path must not mask a
        # missing rollback check in another operation.
        for operation in ('status', 'present', 'consent', 'revoke', 'observe', 'complete', 'invite'):
            with self.subTest(operation=operation):
                self.setUp()
                _, p = self.exchange(); r = self.complete(p)
                old_session = self.api.coordinator.session
                self.now -= 1
                calls = {
                    'status': lambda: self.api.status(r['token'], r['epoch']),
                    'present': lambda: self.api.present({'challenge': p['challenge']}),
                    'consent': lambda: self.api.consent(r['token'], r['epoch'], owner_authenticated=False),
                    'revoke': lambda: self.api.revoke(owner_authenticated=False),
                    'observe': lambda: self.api.observe('imu', token=r['token'], epoch=r['epoch'], payload={}),
                    'complete': lambda: self.api.complete({}),
                    'invite': lambda: self.api.invite(owner_authenticated=False),
                }
                try: calls[operation]()
                except ValueError: pass
                self.now += 10
                self.assertFalse(old_session.status(now_ns=self.now)['active'])
                with self.assertRaises(ValueError): self.api.invite(owner_authenticated=True)

    def test_observation_uses_one_trusted_time_snapshot(self):
        _, p = self.exchange(); r = self.complete(p)
        from unittest.mock import Mock
        clock = Mock(return_value=self.now)
        self.api._clock = clock
        payload = {'seq': 1, 'capture_ns': 10, 'payload': {}, 'metadata': {}}
        self.assertFalse(self.api.observe('imu', token=r['token'], epoch=r['epoch'], payload=payload))
        clock.assert_called_once_with()

    def test_real_capacity_recovers_after_short_exchange_window(self):
        i = self.invite()
        for _ in range(256):
            self.assertIsNotNone(self.api.present({'challenge': i['challenge']}))
        self.assertIsNone(self.api.present({'challenge': i['challenge']}))
        self.now += 100_000_001
        self.assertIsNotNone(self.api.present({'challenge': i['challenge']}))
        self.assertEqual(len(self.api._exchanges), 1)

    def test_consent_out_of_band_proof_for_both_sensors(self):
        for kind in ('camera', 'imu'):
            for bad_auth in (False, 1, 'yes', None):
                with self.subTest(kind=kind, bad_auth=bad_auth):
                    self.setUp(); _, p = self.exchange(); self.now += 20_000_000
                    payload = dict(exchange_id=p['exchange_id'], challenge=p['challenge'],
                                   client_times=(1,1), **{kind: True})
                    self.assertIsNone(self.api.complete(payload, owner_authenticated=bad_auth))
                    r = self.api.complete(payload, owner_authenticated=True)
                    self.assertIsNotNone(r)
                    self.assertIsNone(self.api.consent(r['token'], r['epoch'],
                        owner_authenticated=bad_auth, **{kind: False}))
                    self.assertFalse(self.api.revoke(owner_authenticated=bad_auth))
                    self.assertIsNotNone(self.api.status(r['token'], r['epoch']))

    def test_json_cannot_enable_sensor_without_owner_proof(self):
        _, p = self.exchange(); self.now += 20_000_000
        self.assertIsNone(self.api.complete({'exchange_id':p['exchange_id'],'challenge':p['challenge'],'client_times':(1,1),'imu':True}))

    def test_owner_authentication_requires_actual_bool(self):
        with self.assertRaises(ValueError): self.api.invite(owner_authenticated=1)

    def test_consent_new_epoch_replaces_old_epoch(self):
        _, p = self.exchange(); r = self.complete(p)
        changed = self.api.consent(r['token'], r['epoch'], owner_authenticated=True, imu=True)
        self.assertEqual(changed['epoch'], r['epoch'] + 1)
        self.assertIsNone(self.api.status(r['token'], r['epoch']))
        self.assertIsNotNone(self.api.status(r['token'], changed['epoch']))

    def test_exchange_id_collision_is_rejected(self):
        import unittest.mock as mock
        i = self.invite()
        with mock.patch('android_pairing_api.secrets.token_urlsafe', return_value='collision'):
            self.assertIsNotNone(self.api.present({'challenge': i['challenge']}))
            self.assertIsNone(self.api.present({'challenge': i['challenge']}))


if __name__ == '__main__':
    unittest.main()
