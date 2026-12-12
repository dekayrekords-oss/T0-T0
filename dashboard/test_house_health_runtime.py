"""No physical I/O: process-owned startup, publication and shutdown seam."""
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import server
import companion
from character import Character
from companion_facts import fact_reply
from house_health_context import HealthContext
from house_monitor import HouseholdMonitor


class FakeLoop:
    def __init__(self, services, containers, **options):
        targets = dict.fromkeys(services, 'service')
        targets.update(dict.fromkeys(containers, 'container'))
        self.context = HealthContext(HouseholdMonitor(targets))
        self.options = options; self.started = 0; self.closed = 0
    def start(self): self.started += 1
    def close(self): self.closed += 1; self.context.invalidate(); return True


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.previous = server.HOUSE_HEALTH
        server.set_house_health(None)
        self.addCleanup(server.set_house_health, self.previous)
        self.host = SimpleNamespace()
        self.addCleanup(server.stop_house_health, self.host)
        self.config = dict(services={'Brain':'toto-strata.service'},containers={},include_ha=False,interval_seconds=60)

    def env(self, **changes):
        values = dict(TOTO_HOUSE_HEALTH_MONITOR='1',TOTO_HOUSE_HEALTH_TARGETS=json.dumps(self.config))
        values.update(changes); return values

    def test_default_off_does_not_import_construct_or_read_config(self):
        def forbidden(*a,**k): raise AssertionError('factory called')
        for flag in (None,'0','true',True,1):
            self.assertIsNone(server.configure_house_health(self.host,
                environ=self.env(TOTO_HOUSE_HEALTH_MONITOR=flag,TOTO_HOUSE_HEALTH_TARGETS=object()),
                loop_factory=forbidden))
        self.assertIsNone(server.HOUSE_HEALTH)
        self.assertFalse(hasattr(self.host,'house_health_loop'))

    def test_strict_configuration_rejects_before_factory(self):
        from unittest.mock import Mock
        factory = Mock(side_effect=AssertionError('constructed'))
        cases = [None,'','x'*32769,'[]','null','{}',
            '{"services":{},"services":{},"containers":{},"include_ha":false,"interval_seconds":60}',
            json.dumps(dict(self.config,extra='secret')), json.dumps(dict(self.config,interval_seconds=True)),
            json.dumps(dict(self.config,interval_seconds=29)),json.dumps(dict(self.config,interval_seconds=301)),
            json.dumps(dict(self.config,include_ha=1)),json.dumps(dict(self.config,services=[])),
            json.dumps(dict(self.config,interval_seconds=float('nan')))]
        for raw in cases:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                server.configure_house_health(self.host,environ=self.env(TOTO_HOUSE_HEALTH_TARGETS=raw),loop_factory=factory)
        factory.assert_not_called(); self.assertIsNone(server.HOUSE_HEALTH)

    def test_ha_requires_separate_optin(self):
        self.config['include_ha'] = True
        with self.assertRaises(ValueError):
            server.configure_house_health(self.host,environ=self.env(),loop_factory=FakeLoop)
        loop = server.configure_house_health(self.host,environ=self.env(TOTO_HOUSE_HEALTH='1'),loop_factory=FakeLoop)
        self.assertTrue(loop.options['include_ha'])

    def test_start_publishes_same_process_context_to_state_and_grounded_reply(self):
        loop = server.configure_house_health(self.host,environ=self.env(),loop_factory=FakeLoop)
        self.assertIs(server.HOUSE_HEALTH,loop.context); self.assertEqual(loop.started,1)
        now = time.monotonic_ns()
        loop.context.observe_current(dict(name='Brain',status='unhealthy',reason='service_failed',observed_ns=now))
        envelope = server.snapshot()['house_health']
        reply = fact_reply('Is Brain healthy?',False,{'house_health':envelope},{},{},'calm')
        self.assertIn('failure',reply['reply'])
        self.assertEqual(reply['response_source'],'house_health')
        self.assertFalse(server.companion_context()['motion_enabled'])

    def test_duplicate_and_replacement_owners_refused(self):
        first = server.configure_house_health(self.host,environ=self.env(),loop_factory=FakeLoop)
        with self.assertRaises(RuntimeError):
            server.configure_house_health(self.host,environ=self.env(),loop_factory=FakeLoop)
        with self.assertRaises(RuntimeError):
            server.configure_house_health(SimpleNamespace(),environ=self.env(),loop_factory=FakeLoop)
        self.assertIs(server.HOUSE_HEALTH,first.context)

    def test_start_failure_detaches_and_closes_without_retry(self):
        class Broken(FakeLoop):
            def start(self): raise RuntimeError('start failed')
        with self.assertRaises(RuntimeError):
            server.configure_house_health(self.host,environ=self.env(),loop_factory=Broken)
        self.assertIsNone(server.HOUSE_HEALTH); self.assertEqual(self.host.house_health_loop.closed,1)
        with self.assertRaises(RuntimeError):
            server.configure_house_health(self.host,environ=self.env(),loop_factory=FakeLoop)

    def test_shutdown_does_not_remove_other_context_and_invalidates_old_one(self):
        loop = server.configure_house_health(self.host,environ=self.env(),loop_factory=FakeLoop)
        other = HealthContext(HouseholdMonitor({'Other':'service'}))
        server.set_house_health(other)
        self.assertTrue(server.stop_house_health(self.host))
        self.assertIs(server.HOUSE_HEALTH,other)
        self.assertIsNone(loop.context.current()['sampled_ns'])

    def test_untrusted_context_factory_cannot_be_installed(self):
        def invalid(*a,**k): return SimpleNamespace(context={})
        with self.assertRaises(ValueError):
            server.configure_house_health(self.host,environ=self.env(),loop_factory=invalid)
        self.assertIsNone(server.HOUSE_HEALTH)

    def test_shutdown_error_cannot_keep_cached_health_or_abort_other_cleanup(self):
        class BrokenClose(FakeLoop):
            def close(self): raise RuntimeError('join failed')
        loop = server.configure_house_health(self.host,environ=self.env(),loop_factory=BrokenClose)
        self.assertFalse(server.stop_house_health(self.host))
        self.assertIsNone(server.HOUSE_HEALTH)
        self.assertIsNone(loop.context.current()['sampled_ns'])

    def test_real_loop_publication_reaches_spoken_response_without_model_or_action(self):
        from house_health_loop import HouseHealthLoop
        import spoken_client
        probes = []
        class Native:
            def __init__(self,*a,clock,**kw): self.clock = clock
            def probe(self,name):
                probes.append(name)
                return dict(name=name,status='up',reason='running_no_healthcheck',observed_ns=self.clock())
        # Startup/publishing and real worker scheduling are exercised here;
        # only the external native command boundary uses an authored fixture.
        def factory(*a,**kw): return HouseHealthLoop(*a,**kw,native_factory=Native)
        with tempfile.TemporaryDirectory() as folder:
            actor = Character(Path(folder)/'character.json')
            loop = server.configure_house_health(self.host,environ=self.env(),loop_factory=factory)
            deadline = time.monotonic()+2
            while time.monotonic() < deadline:
                envelope = server.snapshot().get('house_health',{})
                if envelope.get('targets',{}).get('Brain',{}).get('fresh'): break
                # Interruptible test wait, not a second collector or probe.
                threading.Event().wait(.005)
            else: self.fail('owned worker did not publish')
            with patch.object(companion,'CHARACTER',actor), \
                 patch.object(companion,'REACTIONS',None), \
                 patch.object(companion,'settings',return_value=dict(companion.DEFAULTS)), \
                 patch.object(spoken_client,'ask_model',side_effect=AssertionError('model called')):
                before = actor.memories()
                response = companion.spoken_chat(dict(text='Is Brain healthy?',vision=False),server.companion_context)
                self.assertEqual(response['response_source'],'house_health')
                self.assertIn('running, but health is not established',response['reply'])
                self.assertFalse(response['motion_enabled'])
                self.assertEqual(actor.memories(),before)
            self.assertEqual(probes,['Brain'])
            self.assertTrue(server.stop_house_health(self.host))
            self.assertIsNone(server.HOUSE_HEALTH)

    def test_slow_or_many_targets_age_to_unknown_until_their_next_admitted_turn(self):
        from house_health_loop import HouseHealthLoop
        class Clock:
            value = 1_000_000_000
            step = 1
            def __call__(self): return self.value
        clock = Clock()
        class Native:
            def __init__(self,*a,**kw): pass
            def probe(self,name):
                clock.value += clock.step
                return dict(name=name,status='up',reason='running_no_healthcheck',observed_ns=clock())
        loop = HouseHealthLoop({'a':'a.service','b':'b.service'},{},clock=clock,native_factory=Native)
        try:
            self.assertTrue(all(row['fresh'] for row in loop.cycle()['targets'].values()))
            clock.value += 301_000_000_000; clock.step = 10_000_000_000
            rows = loop.cycle()['targets']
            self.assertEqual(rows['a']['status'],'up')
            self.assertEqual(rows['b']['status'],'unknown'); self.assertFalse(rows['b']['fresh'])
            rows = loop.cycle()['targets']
            self.assertEqual(rows['b']['status'],'up'); self.assertTrue(rows['b']['fresh'])
        finally: self.assertTrue(loop.close())


class IsolatedTrialTests(unittest.TestCase):
    def setUp(self):
        from house_health_runtime_trial import run
        self.run_trial = run
        self.closed = False
        self.calls = 0
        self.status = 'up'
        self.terminal = False
        self.joined = True
        self.current_time = 0
        self.progress = True

    def factory(self,*a,**kw):
        owner = self
        self.assertEqual(a,({'Brain':'brain.service'},{}))
        self.assertEqual(kw,dict(interval_seconds=30,include_ha=False))
        def current():
            if owner.closed: return HealthContext._unavailable()
            owner.calls += 1
            observed = owner.calls if owner.progress else 1
            return dict(version=1,read_only=True,sampled_ns=observed,targets={
                'Brain':dict(kind='service',status=owner.status,reason='running_no_healthcheck',
                    observed_ns=observed,age_ns=0,fresh=True)})
        def close(): owner.closed = True; return owner.joined
        return SimpleNamespace(start=lambda:None,terminal=self.terminal,
            context=SimpleNamespace(current=current),close=close)

    def clock(self):
        self.current_time += 1
        return self.current_time

    def run_authored(self,**kw):
        return self.run_trial({'Brain':'brain.service'},loop_factory=self.factory,
            clock=self.clock,wait=lambda _:None,**kw)

    def test_trial_requires_two_distinct_native_observation_rounds_and_joins(self):
        report = self.run_authored()
        self.assertEqual(report['native_rounds'],2)
        self.assertTrue(report['worker_joined']); self.assertTrue(report['context_revoked'])
        self.assertEqual(report['statuses'],{'Brain':'up'})
        self.assertIn('running without established health',report['reply'])
        self.assertFalse(report['motion_enabled']); self.assertEqual(self.calls,2)

    def test_identical_cached_round_cannot_pass_trial(self):
        self.progress = False
        with self.assertRaises(RuntimeError): self.run_authored(timeout_seconds=35)
        self.assertTrue(self.closed)

    def test_terminal_collector_and_failed_join_do_not_pass(self):
        self.terminal = True
        with self.assertRaises(RuntimeError): self.run_authored()
        self.assertTrue(self.closed)
        self.closed = False; self.terminal = False; self.joined = False
        with self.assertRaises(RuntimeError): self.run_authored()
        self.assertTrue(self.closed)

    def test_invalid_targets_deadlines_rejected_without_factory(self):
        def forbidden(*a,**kw): self.fail('factory must not run')
        for targets in ({},[],{'a':'a.service'}):
            with self.assertRaises(ValueError):
                self.run_trial(targets,timeout_seconds=True,loop_factory=forbidden)
        for deadline in (34,91,-1,float('inf')):
            with self.assertRaises(ValueError):
                self.run_trial({'a':'a.service'},timeout_seconds=deadline,loop_factory=forbidden)


if __name__ == '__main__': unittest.main()
