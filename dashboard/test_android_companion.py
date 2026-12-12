from dataclasses import replace
import unittest

try:
    from .android_companion import AndroidCompanionSession, ClockCalibration, MAX_SESSIONS
except ImportError:
    from android_companion import AndroidCompanionSession, ClockCalibration, MAX_SESSIONS

A, B = 'a' * 32, 'b' * 32
JPEG = b'\xff\xd8fake-fixture-not-decoded\xff\xd9'
CAL = ClockCalibration(0, 0, 0, 1_000_000)


class AndroidContractTests(unittest.TestCase):
    def setUp(self):
        self.s = AndroidCompanionSession(ttl_ns=1000)
        self.e = self.s.begin(A, now_ns=10_000, camera=True, imu=True, calibration=CAL)

    def put(self, kind='imu', **changes):
        metadata = {'device_id': 'phone-a', 'frame_id': 'phone/camera' if kind == 'camera' else 'phone/imu',
                    'calibration_id': None}
        metadata.update({'width': 1920, 'height': 1080, 'encoding': 'jpeg'} if kind == 'camera' else {'units': 'SI'})
        args = dict(token=A, epoch=self.e, seq=1, capture_ns=10_000, received_ns=10_000,
                    payload=JPEG if kind == 'camera' else
                        {'accelerometer_m_s2': [0, 0, 9.81], 'gyro_rad_s': [0, 0, 0]},
                    metadata=metadata)
        args.update(changes)
        return self.s.ingest(kind, **args)

    def read(self, kind='imu', **changes):
        args = dict(token=A, epoch=self.e, now_ns=10_000)
        args.update(changes)
        return self.s.read(kind, **args)

    def test_default_consent_denies_both_streams(self):
        s = AndroidCompanionSession()
        s.begin(A, now_ns=10_000, calibration=CAL)
        self.s, self.e = s, s.epoch
        self.assertFalse(self.put())
        self.assertFalse(self.put('camera'))
        self.assertEqual(s.status(now_ns=10_000)['available'], ())

    def test_success_is_immutable_and_not_localization(self):
        self.assertTrue(self.put())
        record = self.read()
        self.assertEqual(record.payload['accelerometer_m_s2'], (0., 0., 9.81))
        self.assertFalse(record.qualified)
        self.assertFalse(self.s.status(now_ns=10_000)['localization_authority'])
        with self.assertRaises(TypeError):
            record.metadata['frame_id'] = 'forged'
        with self.assertRaises(TypeError):
            record.payload['gyro_rad_s'] = (1, 1, 1)

    def test_metadata_and_vectors_copied_not_aliased(self):
        payload = {'accelerometer_m_s2': [1, 2, 3], 'gyro_rad_s': [0, 0, 0]}
        meta = {'device_id': 'a', 'frame_id': 'b', 'calibration_id': None, 'units': 'SI'}
        self.assertTrue(self.put(payload=payload, metadata=meta))
        payload['accelerometer_m_s2'][0] = 999
        meta['frame_id'] = 'changed'
        self.assertEqual(self.read().payload['accelerometer_m_s2'], (1., 2., 3.))
        self.assertEqual(self.read().metadata['frame_id'], 'b')

    def test_camera_envelope_not_decoding_claim(self):
        self.assertTrue(self.put('camera'))
        self.assertEqual(self.read('camera').payload, JPEG)
        self.assertFalse(self.read('camera').qualified)

    def test_camera_payload_bounds_and_mutability(self):
        for payload in (None, b'', b'not-jpeg', bytearray(JPEG), b'\xff\xd8' + b'x'*1_000_000 + b'\xff\xd9'):
            self.assertFalse(self.put('camera', payload=payload))

    def test_bad_tokens_and_epochs_rejected_on_reads_and_ingest(self):
        self.assertTrue(self.put())
        for kwargs in ({'token': B}, {'token': 'x'*10000}, {'epoch': True}, {'epoch': 999}, {'epoch': 1.0}):
            self.assertFalse(self.put(seq=2, **kwargs))
            self.assertIsNone(self.read(**kwargs))
        self.assertIsNotNone(self.read())

    def test_no_token_in_status(self):
        self.assertNotIn(A, repr(self.s.status(now_ns=10_000)))
        self.assertNotIn('digest', repr(self.s.status(now_ns=10_000)))

    def test_disconnect_clears_both_streams_and_old_epoch(self):
        self.assertTrue(self.put())
        self.assertTrue(self.put('camera'))
        self.s.disconnect()
        self.assertIsNone(self.read())
        self.assertEqual(self.s.status(now_ns=10_000)['available'], ())
        self.assertFalse(self.s.status(now_ns=10_000)['active'])

    def test_token_reuse_and_cross_session_replay(self):
        self.assertTrue(self.put())
        self.s.disconnect()
        with self.assertRaises(ValueError):
            self.s.begin(A, now_ns=10_000, imu=True, calibration=CAL)
        self.s.begin(B, now_ns=10_000, imu=True, calibration=CAL)
        self.assertFalse(self.put(token=B))  # Still has OLD epoch.
        self.assertTrue(self.put(token=B, epoch=self.s.epoch))

    def test_pairing_tombstone_capacity_does_not_evict(self):
        s = AndroidCompanionSession()
        for i in range(MAX_SESSIONS):
            s.begin(format(i, '032x'), now_ns=10_000, calibration=CAL)
        with self.assertRaises(ValueError):
            s.begin('z'*32, now_ns=10_000, calibration=CAL)
        with self.assertRaises(ValueError):
            s.begin('0'*32, now_ns=10_000, calibration=CAL)

    def test_consent_is_boolean_not_truthiness(self):
        for value in ('false', 1, 0, [], {}):
            self.assertFalse(self.s.set_consent(A, epoch=self.e, now_ns=10_000, camera=value))
            with self.assertRaises(ValueError):
                AndroidCompanionSession().begin(B, now_ns=10_000, camera=value, calibration=CAL)

    def test_consent_toggle_expires_inflight_and_preserves_highwater(self):
        self.assertTrue(self.put())
        self.assertTrue(self.s.set_consent(A, epoch=self.e, now_ns=10_000, imu=False))
        e2 = self.s.epoch
        self.assertFalse(self.put())
        self.assertEqual(self.s.status(now_ns=10_000)['available'], ())
        self.assertTrue(self.s.set_consent(A, epoch=e2, now_ns=10_000, imu=True))
        self.e = self.s.epoch
        self.assertFalse(self.put())  # Old seq cannot revive after consent returns.
        self.assertTrue(self.put(seq=2, capture_ns=10_001, received_ns=10_001))

    def test_replay_and_capture_regression(self):
        self.assertTrue(self.put())
        for kwargs in ({'seq': 1}, {'seq': True}, {'seq': 2, 'capture_ns': 9999},
                       {'seq': 2, 'capture_ns': 10000}, {'seq': 2**80}, {'seq': '2'}):
            self.assertFalse(self.put(**kwargs))

    def test_receipt_clock_rollback_revokes_entire_session(self):
        self.assertTrue(self.put())
        self.assertFalse(self.put(seq=2, capture_ns=9999, received_ns=9999))
        self.assertFalse(self.s.status(now_ns=10_000)['active'])
        self.assertIsNone(self.read())

    def test_read_and_status_clock_rollback_revoke(self):
        for operation in ('read', 'status'):
            self.setUp()
            self.assertTrue(self.put())
            if operation == 'read':
                self.assertIsNone(self.read(now_ns=9999))
            else:
                self.assertFalse(self.s.status(now_ns=9999)['active'])
            self.assertEqual(self.s.status(now_ns=10_000)['available'], ())

    def test_malformed_timestamps_and_kind(self):
        for kwargs in ({'capture_ns': True}, {'received_ns': True}, {'capture_ns': -1}, {'received_ns': float('nan')}):
            self.assertFalse(self.put(**kwargs))
        self.assertIsNone(self.read(now_ns=True))
        self.assertIsNone(self.read(kind=[]))
        self.assertFalse(self.put(kind=[]))

    def test_future_and_capture_age(self):
        self.assertFalse(self.put(capture_ns=10_001))
        self.assertFalse(self.put(capture_ns=9000))  # Exactly TTL is stale.
        self.assertTrue(self.put(capture_ns=9001))
        self.assertIsNone(self.read(now_ns=10_001))  # Capture age, not just receipt age.

    def test_status_expiry_releases_stale_bytes(self):
        self.assertTrue(self.put('camera'))
        self.assertEqual(self.s.status(now_ns=11_000)['available'], ())
        self.assertEqual(self.s._latest, {})

    def test_expired_calibration_revokes_data(self):
        self.assertTrue(self.put())
        self.assertFalse(self.s.status(now_ns=CAL.expires_ns)['active'])
        self.assertEqual(self.s._latest, {})

    def test_calibration_must_be_strict_current_and_bounded(self):
        bad = (None, {}, replace(CAL, established=1), replace(CAL, established=False),
               replace(CAL, offset_ns=True), replace(CAL, uncertainty_ns=-1),
               replace(CAL, uncertainty_ns=50_000_001), replace(CAL, expires_ns=10_000),
               replace(CAL, established_ns=10_001), replace(CAL, expires_ns=70_000_000_000))
        for cal in bad:
            with self.assertRaises(ValueError):
                AndroidCompanionSession().begin(A, now_ns=10_000, calibration=cal)

    def test_positive_and_negative_offsets_use_server_capture_ttl(self):
        for offset in (-1000, 1000):
            self.s = AndroidCompanionSession(ttl_ns=1000)
            self.e = self.s.begin(A, now_ns=10_000, imu=True, calibration=replace(CAL, offset_ns=offset))
            self.assertTrue(self.put(capture_ns=10_000-offset))
            self.assertEqual(self.read(now_ns=10_020).age_ns, 20)
            self.assertIsNone(self.read(now_ns=11_000))

    def test_uncertainty_is_counted_conservatively(self):
        self.s = AndroidCompanionSession(ttl_ns=1000)
        self.e = self.s.begin(A, now_ns=10_000, imu=True, calibration=replace(CAL, uncertainty_ns=20))
        self.assertFalse(self.put(capture_ns=10_021))
        self.assertTrue(self.put(capture_ns=10_010))
        self.assertEqual(self.read().age_ns, 10)

    def test_metadata_schema_and_labels(self):
        for meta in ({}, {'x': {'nested': 'x'*10000}},
                     {'device_id': 'a\n', 'frame_id': 'b', 'calibration_id': None, 'units': 'SI'},
                     {'device_id': 'a', 'frame_id': 'b', 'calibration_id': [], 'units': 'SI'},
                     {'device_id': 'a', 'frame_id': 'b', 'calibration_id': None, 'units': 'degrees'}):
            self.assertFalse(self.put(metadata=meta))

    def test_device_frame_or_calibration_change_requires_new_session(self):
        self.assertTrue(self.put())
        original = {'device_id': 'phone-a', 'frame_id': 'phone/imu', 'calibration_id': None, 'units': 'SI'}
        for key, value in (('device_id', 'other'), ('frame_id', 'other'), ('calibration_id', 'new')):
            self.assertFalse(self.put(seq=2, capture_ns=10_001, received_ns=10_001,
                                     metadata={**original, key: value}))

    def test_imu_vectors_and_orientation_are_finite_bounded(self):
        for value in (True, float('nan'), float('inf'), 10**500, 201):
            self.assertFalse(self.put(payload={'accelerometer_m_s2': [value, 0, 0], 'gyro_rad_s': [0, 0, 0]}))
        for orientation in ({'x': 1}, [1, 2, 3], [0, 0, 0, 0], [float('nan'), 0, 0, 1]):
            self.assertFalse(self.put(payload={'accelerometer_m_s2': [0, 0, 0],
                'gyro_rad_s': [0, 0, 0], 'orientation': orientation}))
        self.assertTrue(self.put(payload={'accelerometer_m_s2': [0, 0, 0],
            'gyro_rad_s': [0, 0, 0], 'orientation': [0, 0, 0, 1]}))

    def test_constructor_and_token_bounds(self):
        for kwargs in ({'ttl_ns': True}, {'ttl_ns': 0}, {'ttl_ns': 5_000_000_001}, {'max_payload_bytes': 1_000_001}):
            with self.assertRaises(ValueError):
                AndroidCompanionSession(**kwargs)
        for token in ('x', 'x'*129, '\ud800'*32, None):
            with self.assertRaises(ValueError):
                AndroidCompanionSession().begin(token, now_ns=10_000, calibration=CAL)


if __name__ == '__main__':
    unittest.main()
