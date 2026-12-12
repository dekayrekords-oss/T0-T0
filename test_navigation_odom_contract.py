"""Device-free contract tests for the qualified navigation odometry gate."""

import unittest
import math
from dataclasses import FrozenInstanceError

from navigation_odom_contract import Qualification, QualifiedOdometryGate


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def qualification(**changes):
    fields = dict(source_id="encoder-a", calibration_id="cal-2026",
                  direction_verified=True, pose_covariance_verified=True,
                  twist_verified=True, navigation_valid=True, provisional=False)
    fields.update(changes)
    return Qualification(**fields)


def record(**changes):
    fields = dict(schema=1, source_id="encoder-a", calibration_id="cal-2026",
                  epoch="epoch-1", seq=0, stamp_s=100.0,
                  navigation_valid=True, provisional=False,
                  direction_source="independent", pose=[1.0, 2.0, .1],
                  twist=[.1, 0.0, .2], pose_covariance=[0.0] * 36,
                  twist_covariance=[0.0] * 36)
    # Positive diagonal makes both matrices valid SPD while retaining compact fixtures.
    for i in (0, 7, 14, 21, 28, 35):
        fields["pose_covariance"][i] = 1.0
        fields["twist_covariance"][i] = 1.0
    fields.update(changes)
    return fields


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.mono = FakeClock(10.0)
        self.ros = FakeClock(100.0)

    def gate(self, q=None):
        return QualifiedOdometryGate(q or qualification(),
                                     monotonic_clock=self.mono,
                                     ros_clock=self.ros)

    def test_qualification_is_frozen_and_constructor_rejects_unapproved(self):
        with self.assertRaises(FrozenInstanceError):
            q = qualification()
            q.provisional = True
        for changes in (dict(navigation_valid=False), dict(provisional=True),
                        dict(source_id=""), dict(calibration_id="x" * 65),
                        dict(source_id="not ascii é")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.gate(qualification(**changes))

    def test_provisional_toto_fixture_rejects(self):
        with self.assertRaises(ValueError):
            QualifiedOdometryGate(Qualification("encoder-a", "cal-2026", True,
                True, True, True, True), monotonic_clock=self.mono,
                ros_clock=self.ros)

    def test_valid_moving_sample_is_immutable_and_preserved(self):
        sample = self.gate().accept(record())
        self.assertIsNotNone(sample)
        self.assertEqual(sample.source_id, "encoder-a")
        self.assertEqual(sample.sequence, 0)
        self.assertEqual(sample.pose, (1.0, 2.0, .1))
        self.assertEqual(sample.twist, (.1, 0.0, .2))
        self.assertIsInstance(sample.pose_covariance, tuple)
        with self.assertRaises((AttributeError, FrozenInstanceError)):
            sample.pose = ()
        self.assertEqual(self.gate().tick()["state"], "WAITING")

    def test_state_latches_active_then_fault_and_never_resumes(self):
        gate = self.gate()
        self.assertEqual(gate.accept(record()).sequence, 0)
        self.assertEqual(gate.tick()["state"], "ACTIVE")
        self.mono.value = 10.1
        self.assertIsNone(gate.accept(record(seq=1, stamp_s=100.1)))
        self.assertEqual(gate.tick()["state"], "FAULT")
        self.mono.value = 10.11
        self.assertIsNone(gate.accept(record(seq=2, stamp_s=100.2)))
        self.assertEqual(gate.tick()["state"], "FAULT")

    def test_fresh_receipt_does_not_hide_old_source_and_exact_expiry_faults(self):
        gate = self.gate()
        self.assertIsNotNone(gate.accept(record()))
        self.mono.value = 10.101
        self.assertEqual(gate.tick()["state"], "FAULT")
        gate = self.gate()
        self.assertIsNotNone(gate.accept(record()))
        self.ros.value = 100.101
        self.assertEqual(gate.tick()["state"], "FAULT")

    def test_epoch_and_sequence_replay_are_faults(self):
        for change in (dict(seq=0, stamp_s=100.01), dict(epoch="epoch-2", seq=1, stamp_s=100.01)):
            with self.subTest(change=change):
                self.mono.value, self.ros.value = 10., 100.
                gate = self.gate()
                self.assertIsNotNone(gate.accept(record()))
                self.mono.value, self.ros.value = 10.02, 100.02
                self.assertIsNone(gate.accept(record(**change)))
                self.assertEqual(gate.tick()["state"], "FAULT")

    def test_bad_covariance_flags_and_exact_fields_reject(self):
        bad = [dict(pose_covariance=[0.0] * 35),
               dict(pose_covariance=[float("nan")] + [0.0] * 35),
               dict(pose_covariance=(lambda c: c)([0.0] * 36)),
               dict(navigation_valid=False), dict(provisional=True),
               dict(direction_source="wheel")]
        bad[2]["pose_covariance"][1] = 2.0
        for change in bad:
            with self.subTest(change=change):
                gate = self.gate(); self.assertIsNone(gate.accept(record(**change)))
                self.assertEqual(gate.tick()["state"], "FAULT")
        missing = record(); del missing["schema"]
        self.assertIsNone(self.gate().accept(missing))

    def test_source_ros_and_monotonic_clock_faults_latch(self):
        for mutate in (lambda: self.ros.__setattr__("value", float("nan")),
                       lambda: self.ros.__setattr__("value", 99.0),
                       lambda: self.mono.__setattr__("value", 9.0)):
            with self.subTest():
                self.mono.value, self.ros.value = 10., 100.
                gate = self.gate()
                self.assertIsNotNone(gate.accept(record()))
                mutate()
                status = gate.tick()
                self.assertEqual(status["state"], "FAULT")
                self.assertEqual(status["reason"], "Invalid or backward owner clock")

    def test_unexpected_now_keywords_are_rejected(self):
        gate = self.gate()
        with self.assertRaises(TypeError): gate.accept(record(), now=100.0)
        with self.assertRaises(TypeError): gate.tick(now=100.0)

    def test_exact_deadlines_use_independent_clocks(self):
        for clock_name in ("mono", "ros"):
            with self.subTest(clock_name=clock_name):
                mono, ros = FakeClock(10.0), FakeClock(100.0)
                gate = QualifiedOdometryGate(qualification(), monotonic_clock=mono, ros_clock=ros)
                self.assertIsNotNone(gate.accept(record()))
                if clock_name == "mono": mono.value = 10.1
                else: ros.value = 100.1
                self.assertEqual(gate.tick()["state"], "FAULT")

    def test_stale_arrival_and_delayed_fresh_record_cannot_revive_active(self):
        for stamp, mono, ros in ((99.8, 10.0, 100.0),):
            with self.subTest(stamp=stamp, mono=mono):
                m, r = FakeClock(mono), FakeClock(ros)
                gate = QualifiedOdometryGate(qualification(), monotonic_clock=m, ros_clock=r)
                self.assertIsNone(gate.accept(record(stamp_s=stamp)))
        m, r = FakeClock(10.0), FakeClock(100.0)
        gate = QualifiedOdometryGate(qualification(), monotonic_clock=m, ros_clock=r)
        gate.accept(record())
        m.value = 10.1
        self.assertIsNone(gate.accept(record(seq=1, stamp_s=100.1)))
        self.assertEqual(gate.tick()["state"], "FAULT")

    def test_stamp_must_strictly_increase(self):
        gate = self.gate(); gate.accept(record())
        self.assertIsNone(gate.accept(record(seq=1, stamp_s=100.0)))
        self.assertEqual(gate.tick()["state"], "FAULT")

    def test_qualification_requires_exact_boolean_flags(self):
        for field in ("direction_verified", "pose_covariance_verified", "twist_verified",
                      "navigation_valid", "provisional"):
            with self.subTest(field=field):
                changes = {field: 1 if field != "provisional" else 0}
                with self.assertRaises(ValueError): self.gate(qualification(**changes))
        with self.assertRaises(ValueError):
            self.gate(Qualification("encoder-a", "cal-2026", True, True, True, True))

    def test_identity_sequence_version_and_unknown_fields(self):
        cases = [dict(schema=True), dict(source_id="encoder/a"), dict(calibration_id=""),
                 dict(epoch="x" * 65), dict(seq=True), dict(seq=-1), dict(seq=2**63),
                 dict(foo=1)]
        for change in cases:
            with self.subTest(change=change):
                value = record(); value.update(change)
                self.assertIsNone(self.gate().accept(value))

    def test_pose_twist_bounds_and_finiteness(self):
        cases = [dict(pose=[10001., 0., 0.]), dict(pose=[0., 0., math.pi + .01]),
                 dict(pose=[float("nan"), 0., 0.]), dict(twist=[.501, 0., 0.]),
                 dict(twist=[0., 0., 3.01]), dict(twist=[float("inf"), 0., 0.])]
        for change in cases:
            with self.subTest(change=change): self.assertIsNone(self.gate().accept(record(**change)))

    def test_covariance_rejects_each_non_spd_form_for_both_fields(self):
        for field in ("pose_covariance", "twist_covariance"):
            cases = [[0.0] * 36, [-1.0] + [0.0] * 35,
                     [1.0] + [0.0] * 35, [float("nan")] + [0.0] * 35,
                     [1e6 + 1] + [0.0] * 35]
            cases[2][7] = 1.0  # singular: only two diagonal entries
            cases[3][0] = float("nan")
            asymmetric = [0.0] * 36; asymmetric[0] = asymmetric[7] = 1.; asymmetric[1] = 2.
            cases.append(asymmetric)
            indefinite = [0.0] * 36
            for i in range(6): indefinite[i * 6 + i] = 1.
            indefinite[1] = indefinite[6] = 2.
            cases.append(indefinite)
            for values in cases:
                with self.subTest(field=field, values=values[:2]):
                    change = {field: values}
                    self.assertIsNone(self.gate().accept(record(**change)))

    def test_correlated_spd_covariance_is_copied_to_immutable_sample(self):
        cov = [0.0] * 36
        for i in range(6): cov[i * 6 + i] = 2.0
        cov[1] = cov[6] = .5
        raw = record(pose_covariance=cov, twist_covariance=cov)
        sample = self.gate().accept(raw)
        self.assertEqual(sample.pose_covariance[1], .5)
        cov[1] = cov[6] = 99.
        raw["pose"][0] = 999.
        self.assertEqual(sample.pose_covariance[1], .5)
        self.assertEqual(sample.pose[0], 1.0)

    def test_clock_bad_reasons_and_exception_latch_first_reason(self):
        for bad in (float("nan"), 9.0, float("inf")):
            with self.subTest(bad=bad):
                m, r = FakeClock(10.0), FakeClock(100.0)
                gate = QualifiedOdometryGate(qualification(), monotonic_clock=m, ros_clock=r)
                gate.accept(record()); first = gate.fail("first reason"); m.value = bad
                self.assertEqual(gate.tick()["reason"], "first reason")
                self.assertEqual(first["state"], "FAULT")
        m, r = FakeClock(10.0), FakeClock(100.0)
        def boom(): raise RuntimeError("clock boom")
        gate = QualifiedOdometryGate(qualification(), monotonic_clock=boom, ros_clock=r)
        self.assertEqual(gate.tick()["reason"], "Invalid or backward owner clock")

    def test_fault_never_resumes_after_healthy_tick(self):
        gate = self.gate(); gate.fail("latched")
        self.assertEqual(gate.tick()["state"], "FAULT")
        self.assertIsNone(gate.accept(record()))
        self.assertEqual(gate.tick()["reason"], "latched")

    def test_tiny_variance_and_near_singular_normalized_covariance_reject(self):
        for field in ('pose_covariance', 'twist_covariance'):
            for tiny in (True, False):
                values = record()[field]
                if tiny:
                    values[0] = 1e-300
                else:
                    values[1] = values[6] = 1.-1e-14
                with self.subTest(field=field, tiny=tiny):
                    self.assertIsNone(self.gate().accept(record(**{field: values})))

    def test_publication_margin_uses_both_owned_clocks_and_latches(self):
        for clock_name in ('mono', 'ros'):
            with self.subTest(clock_name=clock_name):
                self.mono.value, self.ros.value = 10., 100.
                gate = self.gate()
                self.assertIsNotNone(gate.accept(record()))
                self.assertTrue(gate.publication_ready())
                if clock_name == 'mono':
                    self.mono.value = 10.096
                else:
                    self.ros.value = 100.096
                self.assertFalse(gate.publication_ready())
                self.assertEqual(gate.tick()['reason'], 'Insufficient publication time margin')
                self.assertIsNone(gate.accept(record(seq=10)))

    def test_publication_refuses_waiting_fault_and_caller_clock(self):
        gate = self.gate()
        self.assertFalse(gate.publication_ready())
        with self.assertRaises(TypeError):
            gate.publication_ready(now=100.)
        self.assertIsNotNone(gate.accept(record()))
        gate.fail('test latch')
        self.assertFalse(gate.publication_ready())


if __name__ == "__main__":
    unittest.main()
