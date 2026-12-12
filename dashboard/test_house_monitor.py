import unittest
from house_monitor import HouseholdMonitor, MAX_NS


class HouseMonitorTests(unittest.TestCase):
    def monitor(self, **kwargs):
        return HouseholdMonitor({'Lion': 'host', 'brain': 'container'}, **kwargs)

    def value(self, status='up', observed=10, reason=None, name='Lion'):
        reasons = {'healthy': 'native_healthy', 'unhealthy': 'native_unhealthy',
                   'up': 'running_no_healthcheck', 'unknown': 'probe_timeout', 'offline': 'confirmed_unreachable'}
        return dict(name=name, status=status, observed_ns=observed,
                    reason=reason if reason is not None else reasons.get(status))

    def test_allowlist_bounded_typed_and_immutable(self):
        self.assertIn('Toto', HouseholdMonitor().targets)
        with self.assertRaises(TypeError): self.monitor().targets['new'] = 'host'
        for targets in ({}, {'x': 'motor'}, {'a\u200bb': 'host'}, {'a'*65: 'host'},
                        {str(i): 'host' for i in range(129)}, [], {1: 'host'}):
            with self.subTest(targets=targets), self.assertRaises(ValueError): HouseholdMonitor(targets)

    def test_up_not_healthy_and_initial_good_state_not_news(self):
        m = self.monitor()
        self.assertEqual(m.observe(self.value(), 10)['status'], 'up')
        self.assertIsNone(m.proposed_notice('Lion', 10))
        self.assertEqual(m.observe(self.value('healthy', 11), 11)['status'], 'healthy')
        self.assertIsNone(m.proposed_notice('Lion', 11))

    def test_freshness_boundary_and_stale_unknown_not_offline(self):
        m = self.monitor(max_age_ns=10)
        m.observe(self.value('offline'), 10)
        self.assertTrue(m.snapshot(20)['Lion']['fresh'])
        state = m.snapshot(21)['Lion']
        self.assertFalse(state['fresh']); self.assertEqual(state['status'], 'unknown')
        self.assertEqual(state['native_status'], 'offline')
        self.assertIsNone(m.proposed_notice('Lion', 21))

    def test_offline_requires_typed_confirmation_not_timeout(self):
        m = self.monitor()
        for reason in ('probe_timeout', 'running_no_healthcheck', True, {}, '', 'http://host', 'password=x'):
            with self.subTest(reason=reason), self.assertRaises(ValueError): m.observe(self.value('offline', reason=reason), 10)
        self.assertEqual(m.observe(self.value('offline'), 10)['status'], 'offline')

    def test_evidence_cannot_disguise_up_as_healthy_or_offline(self):
        m = self.monitor()
        for status, reason in (('healthy', 'running_no_healthcheck'), ('up', 'confirmed_unreachable')):
            with self.assertRaises(ValueError): m.observe(self.value(status, reason=reason), 10)

    def test_unknown_cannot_notify_or_imply_battery(self):
        m = self.monitor(); m.observe(self.value('unknown'), 10)
        self.assertIsNone(m.proposed_notice('Lion', 10))
        self.assertNotIn('battery', m.snapshot(10)['Lion'])

    def test_unchanged_failure_never_repeats_after_cooldown(self):
        m = self.monitor(max_age_ns=100, cooldown_ns=10)
        m.observe(self.value('unhealthy'), 10)
        self.assertFalse(m.proposed_notice('Lion', 10)['send'])
        m.observe(self.value('unhealthy', 30), 30)
        self.assertIsNone(m.proposed_notice('Lion', 30))

    def test_recovery_and_fresh_regression_create_edges(self):
        m = self.monitor(cooldown_ns=0)
        for status, timestamp in (('unhealthy', 10), ('up', 11), ('unhealthy', 12)):
            m.observe(self.value(status, timestamp), timestamp)
            self.assertEqual(m.proposed_notice('Lion', timestamp)['status'], status)

    def test_quiet_does_not_consume_latest_edge(self):
        m = self.monitor(cooldown_ns=0); m.observe(self.value('offline'), 10)
        self.assertIsNone(m.proposed_notice('Lion', 10, quiet=True))
        self.assertIsNotNone(m.proposed_notice('Lion', 11))
        self.assertIsNone(m.proposed_notice('Lion', 12))

    def test_cooldown_retains_only_current_edge(self):
        m = self.monitor(cooldown_ns=10); m.observe(self.value('offline'), 10)
        m.proposed_notice('Lion', 10)
        m.observe(self.value('healthy', 11), 11)
        self.assertIsNone(m.proposed_notice('Lion', 11))
        self.assertIsNotNone(m.proposed_notice('Lion', 20))
        m.observe(self.value('offline', 21), 21)
        self.assertIsNone(m.proposed_notice('Lion', 21))
        m.observe(self.value('healthy', 22), 22)
        self.assertIsNone(m.proposed_notice('Lion', 30))

    def test_invalid_quiet_not_truthy_and_does_not_consume_failure(self):
        m = self.monitor(); m.observe(self.value('offline'), 10)
        for quiet in (0, 1, 'false', None):
            with self.assertRaises(ValueError): m.proposed_notice('Lion', 10, quiet=quiet)
        self.assertIsNotNone(m.proposed_notice('Lion', 10))

    def test_replay_rejected_even_after_staleness(self):
        m = self.monitor(max_age_ns=1); m.observe(self.value('healthy'), 10); m.snapshot(20)
        for observed in (9, 10):
            with self.assertRaises(ValueError): m.observe(self.value('offline', observed), 20)
        self.assertEqual(m.snapshot(20)['Lion']['native_status'], 'healthy')

    def test_input_and_output_mutation_cannot_change_stored_state(self):
        m = self.monitor(); value = self.value(); state = m.observe(value, 10); value['status'] = 'healthy'
        with self.assertRaises(TypeError): state['status'] = 'healthy'
        snapshot = m.snapshot(10)
        with self.assertRaises(TypeError): snapshot['Lion'] = {}
        with self.assertRaises(TypeError): snapshot['Lion']['reason'] = 'native_healthy'
        self.assertEqual(m.snapshot(10)['Lion']['status'], 'up')

    def test_latest_only_per_allowlisted_target(self):
        m = self.monitor()
        for timestamp in range(10, 100): m.observe(self.value(observed=timestamp), timestamp)
        m.observe(self.value(observed=100, name='brain'), 100)
        self.assertEqual(len(m.snapshot(100)), 2)
        self.assertEqual(m.snapshot(100)['Lion']['observed_ns'], 99)

    def test_malformed_data_cannot_replace_record(self):
        m = self.monitor(); m.observe(self.value(), 10)
        for value in (None, [], dict(self.value(), detail={}), dict(self.value(), name=[]),
                      dict(self.value(), status=True), dict(self.value(), observed_ns=True),
                      dict(self.value(), observed_ns=MAX_NS+1), dict(self.value(), observed_ns=12),
                      dict(self.value(), reason='native_healthy\x00')):
            with self.subTest(value=value), self.assertRaises(ValueError): m.observe(value, 11)
        self.assertEqual(m.snapshot(11)['Lion']['status'], 'up')

    def test_invalid_times_do_not_mutate_or_poison_state(self):
        m = self.monitor(); m.observe(self.value(), 10)
        for now in (True, -1, None, 2.5, 10**100):
            with self.subTest(now=now), self.assertRaises(ValueError): m.snapshot(now)
        self.assertEqual(m.snapshot(11)['Lion']['status'], 'up')

    def test_rollback_permanently_revokes_epoch(self):
        for entry in ('snapshot', 'observe', 'proposed_notice'):
            m = self.monitor(); m.observe(self.value(), 10)
            with self.assertRaises(RuntimeError):
                if entry == 'observe': m.observe(self.value(observed=9), 9)
                elif entry == 'proposed_notice': m.proposed_notice('Lion', 9)
                else: m.snapshot(9)
            with self.assertRaises(RuntimeError): m.observe(self.value(observed=11), 11)
            with self.assertRaises(RuntimeError): m.snapshot(12)

    def test_malformed_or_future_payload_cannot_hide_clock_rollback(self):
        for payload in (None, self.value(observed=11)):
            m = self.monitor(); m.observe(self.value(), 10)
            with self.assertRaises(RuntimeError): m.observe(payload, 9)
            with self.assertRaises(RuntimeError): m.observe(self.value(observed=12), 12)
        m = self.monitor(); m.observe(self.value(), 10)
        with self.assertRaises(RuntimeError): m.proposed_notice([], 9, quiet='yes')
        with self.assertRaises(RuntimeError): m.snapshot(12)

    def test_invalid_target_and_timing_configuration(self):
        m = self.monitor()
        for name in ([], True, 'unapproved'):
            with self.assertRaises(ValueError): m.proposed_notice(name, 10)
        for kwargs in ({'max_age_ns': 0}, {'max_age_ns': True}, {'cooldown_ns': -1}, {'cooldown_ns': 10**100}):
            with self.assertRaises(ValueError): self.monitor(**kwargs)


if __name__ == '__main__': unittest.main()
