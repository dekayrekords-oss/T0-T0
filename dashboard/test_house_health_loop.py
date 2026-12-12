import threading
import time
import unittest
from unittest import mock

from house_health_loop import HouseHealthLoop


class FakeClock:
    def __init__(self):
        self.value = 1_000_000_000
        self.calls = 0
        self.rollback = False

    def __call__(self):
        self.calls += 1
        if self.rollback:
            return self.value - 1
        self.value += 1_000_000
        return self.value


class Native:
    made = 0
    probes = []

    def __init__(self, services, containers, *, clock):
        type(self).made += 1
        self.clock = clock

    def probe(self, name):
        type(self).probes.append(name)
        return {'name': name, 'status': 'up', 'observed_ns': self.clock(),
                'reason': 'running_no_healthcheck'}


class HA:
    def __init__(self, config, *, clock):
        self.clock = clock

    def probe(self):
        return {'name': 'HA', 'status': 'up', 'observed_ns': self.clock(),
                'reason': 'reachable_no_healthcheck'}


class HouseHealthLoopTests(unittest.TestCase):
    def setUp(self):
        Native.made = 0
        Native.probes = []

    def test_constructor_has_no_collector_or_io_and_rejects_unsafe_interval(self):
        clock = FakeClock()
        loop = HouseHealthLoop({'a': 'a.service'}, {}, clock=clock,
                               native_factory=Native)
        self.assertEqual(Native.made, 0)
        self.assertEqual(clock.calls, 0)
        with self.assertRaises(ValueError):
            HouseHealthLoop({'a': 'a.service'}, {}, interval_seconds=True)
        with self.assertRaises(ValueError):
            HouseHealthLoop({'a': 'a.service'}, {}, interval_seconds=29)
        with self.assertRaises(ValueError):
            HouseHealthLoop({'a': 'a.service'}, {}, interval_seconds=301)

    def test_lazy_cycle_and_round_robin(self):
        clock = FakeClock()
        loop = HouseHealthLoop({'a': 'a.service', 'b': 'b.service'}, {}, clock=clock,
                               native_factory=Native)
        loop.cycle()
        self.assertEqual(Native.made, 1)
        self.assertEqual(Native.probes, ['a', 'b'])
        loop.cycle()
        self.assertEqual(Native.probes, ['a', 'b', 'a', 'b'])
        loop.close()

    def test_include_ha_and_malformed_probe_are_not_published(self):
        class Bad(Native):
            def probe(self, name):
                return {'name': name, 'status': 'bogus'}
        clock = FakeClock()
        loop = HouseHealthLoop({'a': 'a.service'}, {}, include_ha=True,
                               clock=clock, native_factory=Bad, ha_factory=HA,
                               ha_config=lambda: None)
        with self.assertRaises(RuntimeError):
            loop.cycle()
        snapshot = loop.context.current(clock=clock)
        self.assertEqual(snapshot['targets'], {})
        loop.close()

    def test_provider_failure_after_success_revokes_cache_and_stops_later_probes(self):
        class Flaky(Native):
            def __init__(self, services, containers, *, clock):
                super().__init__(services, containers, clock=clock)
                self.calls = 0

            def probe(self, name):
                self.calls += 1
                type(self).probes.append(name)
                if self.calls == 1:
                    return {'name': name, 'status': 'up',
                            'observed_ns': self.clock(),
                            'reason': 'running_no_healthcheck'}
                return {'name': name, 'status': 'bogus'}

        clock = FakeClock()
        loop = HouseHealthLoop({'a': 'a.service'}, {}, clock=clock, native_factory=Flaky)
        self.assertIsNotNone(loop.cycle())
        with self.assertRaises(RuntimeError):
            loop.cycle()
        self.assertTrue(loop.terminal)
        self.assertEqual(Native.probes, ['a', 'a'])
        self.assertEqual(loop.context.current(clock=clock)['sampled_ns'], None)
        with self.assertRaises(RuntimeError):
            loop.cycle()
        self.assertEqual(Native.probes, ['a', 'a'])
        self.assertTrue(loop.close())

    def test_ha_only_configuration_does_not_create_native_collector(self):
        class NoNative:
            def __init__(self, *args, **kwargs):
                raise AssertionError('native collector must not be created for HA-only loop')

        clock = FakeClock()
        loop = HouseHealthLoop({}, {}, include_ha=True, clock=clock,
                               native_factory=NoNative, ha_factory=HA,
                               ha_config=lambda: None)
        self.assertEqual(loop.cycle()['targets']['HA']['status'], 'up')
        self.assertIsNone(loop._native)
        self.assertTrue(loop.close())

    def test_prior_health_discarded_for_replay_future_exception_or_wrong_target(self):
        for fault in ('replay','future','exception','wrong_target','not_dict'):
            with self.subTest(fault=fault):
                calls = []
                class Faulting:
                    def __init__(self,*a,clock,**kw):
                        self.clock = clock; self.saved = None
                    def probe(self,name):
                        calls.append(name)
                        if len(calls) <= 2:
                            value = dict(name=name,status='healthy',reason='native_healthy',observed_ns=self.clock())
                            if name == 'a': self.saved = value
                            return value
                        if fault == 'exception': raise OSError('provider failed')
                        if fault == 'not_dict': return None
                        value = dict(self.saved)
                        if fault == 'future': value['observed_ns'] = 2**63-1
                        if fault == 'wrong_target':
                            value.update(name='b',observed_ns=self.clock())
                        return value
                clock = FakeClock()
                loop = HouseHealthLoop({'a':'a.service','b':'b.service'},{},
                    clock=clock,native_factory=Faulting)
                try:
                    self.assertEqual(loop.cycle()['targets']['a']['status'],'healthy')
                    with self.assertRaises(RuntimeError): loop.cycle()
                    self.assertTrue(loop.terminal)
                    self.assertIsNone(loop.context.current(clock=clock)['sampled_ns'])
                    with self.assertRaises(RuntimeError): loop.cycle()
                    self.assertEqual(calls,['a','b','a'])
                finally: self.assertTrue(loop.close())

    def test_owned_worker_incomplete_join_and_late_publication_fenced(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        class Blocking(Native):
            def probe(self,name):
                calls.append(name); entered.set()
                if not release.wait(2): raise RuntimeError('test release timed out')
                return super().probe(name)
        loop = HouseHealthLoop({'a':'a.service','b':'b.service'},{},
            clock=FakeClock(),native_factory=Blocking)
        try:
            loop.start()
            self.assertTrue(entered.wait(1))
            with mock.patch('house_health_loop._JOIN_SECONDS',.01):
                self.assertFalse(loop.close()); self.assertFalse(loop.close())
            self.assertEqual(calls,['a'])
            self.assertIsNone(loop.context.current()['sampled_ns'])
            release.set()
            self.assertTrue(loop.close())
            self.assertEqual(calls,['a'])
            self.assertIsNone(loop.context.current()['sampled_ns'])
        finally:
            release.set(); self.assertTrue(loop.close())

    def test_constructor_rejects_exact_service_container_labels_and_factories(self):
        invalid = [
            ({'a': 'a'}, {}, {}),
            ({'a': 'a.service'}, {'a': '0' * 64}, {}),
            ({'a': 'a.service'}, {'b': 'g' * 64}, {}),
            ({'a': 'a.service'}, {'b': '0' * 63}, {}),
            ({'a': 'a.service'}, {'b': '0' * 65}, {}),
            ({'a' * 65: 'a.service'}, {}, {}),
        ]
        for services, containers, extra in invalid:
            with self.subTest(services=services, containers=containers, extra=extra):
                with self.assertRaises(ValueError):
                    HouseHealthLoop(services, containers, **extra)
        with self.assertRaises(ValueError):
            HouseHealthLoop({'a': 'a.service'}, {}, clock=None)
        with self.assertRaises(ValueError):
            HouseHealthLoop({'a': 'a.service'}, {}, native_factory=None)
        with self.assertRaises(ValueError):
            HouseHealthLoop({'a': 'a.service'}, {}, ha_factory=None)
        with self.assertRaises(ValueError):
            HouseHealthLoop({'a': 'a.service'}, {}, ha_config=None)

    def test_admission_budget_advances_to_unprobed_target_next_cycle(self):
        values = iter([0, 1, 2, 3, 10_000_000_000,
                       20_000_000_000, 20_000_000_001, 20_000_000_002,
                       20_000_000_003, 30_000_000_000,
                       40_000_000_000, 50_000_000_000])

        def clock():
            return next(values)

        loop = HouseHealthLoop({'a': 'a.service', 'b': 'b.service'}, {},
                               clock=clock, native_factory=Native)
        loop.cycle()
        self.assertEqual(Native.probes, ['a'])
        self.assertEqual(loop._cursor, 1)
        loop.cycle()
        self.assertEqual(Native.probes, ['a', 'b'])
        self.assertEqual(loop._cursor, 0)
        self.assertTrue(loop.close())

    def test_clock_rollback_latches_terminal_and_close_is_idempotent(self):
        clock = FakeClock()
        loop = HouseHealthLoop({'a': 'a.service'}, {}, clock=clock, native_factory=Native)
        loop.cycle()
        clock.value = 0
        clock.rollback = True
        with self.assertRaises(RuntimeError):
            loop.cycle()
        self.assertTrue(loop.terminal)
        self.assertTrue(loop.close())
        with self.assertRaises(RuntimeError):
            loop.start()

    def test_worker_is_single_and_close_wakes_without_backlog(self):
        clock = FakeClock()
        loop = HouseHealthLoop({'a': 'a.service'}, {}, interval_seconds=30,
                               clock=clock, native_factory=Native)
        self.assertIs(loop.start(), loop)
        with self.assertRaises(RuntimeError):
            loop.start()
        self.assertTrue(loop.close())
        self.assertTrue(loop.close())

    def test_admission_budget_does_not_consume_cursor(self):
        values = iter([0, 10_000_000_000])
        last = [0]
        def clock():
            try:
                last[0] = next(values)
            except StopIteration:
                pass
            return last[0]
        loop = HouseHealthLoop({'a': 'a.service', 'b': 'b.service'}, {},
                               clock=clock, native_factory=Native)
        loop.cycle()
        self.assertEqual(loop._cursor, 0)
        loop.close()

    def test_close_reports_inflight_cycle_until_blocked_probe_releases(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        class Blocking(Native):
            def probe(self, name):
                calls.append(name)
                entered.set()
                release.wait(2)
                return super().probe(name)
        clock = FakeClock()
        loop = HouseHealthLoop({'a': 'a.service', 'b': 'b.service'}, {},
                               clock=clock, native_factory=Blocking)
        def run_cycle():
            try:
                loop.cycle()
            except BaseException as exc:
                errors.append(exc)
        errors = []
        worker = threading.Thread(target=run_cycle)
        try:
            worker.start()
            self.assertTrue(entered.wait(1))
            self.assertFalse(loop.close())
            self.assertFalse(loop.close())
            self.assertEqual(calls, ['a'])
            release.set()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(calls, ['a'])
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], RuntimeError)
            self.assertTrue(loop.close())
            self.assertEqual(loop.context.current(clock=clock)['sampled_ns'], None)
        finally:
            release.set()
            worker.join(2)

    def test_thread_start_failure_is_terminal_and_not_restartable(self):
        clock = FakeClock()
        loop = HouseHealthLoop({'a': 'a.service'}, {}, clock=clock, native_factory=Native)
        class BrokenThread:
            def __init__(self, *args, **kwargs): pass
            def start(self): raise OSError('start')
            def is_alive(self): return False
        with mock.patch('house_health_loop.threading.Thread', BrokenThread):
            with self.assertRaises(RuntimeError):
                loop.start()
        self.assertTrue(loop.terminal)
        with self.assertRaises(RuntimeError):
            loop.start()
        self.assertTrue(loop.close())

    def test_invalid_final_context_clock_is_terminal(self):
        values = iter([0, 1, 2, 3, -1])

        def clock():
            return next(values)

        loop = HouseHealthLoop({'a': 'a.service'}, {}, clock=clock, native_factory=Native)
        with self.assertRaises(RuntimeError):
            loop.cycle()
        self.assertTrue(loop.terminal)
        self.assertEqual(Native.probes, ['a'])
        with self.assertRaises(RuntimeError):
            loop.cycle()
        self.assertEqual(Native.probes, ['a'])
        self.assertTrue(loop.close())


if __name__ == '__main__':
    unittest.main()
