import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

from house_health_check import collect_once, _mapping
from house_health_context import health_reply, validate


class CheckTests(unittest.TestCase):
    def test_no_targets_no_native_or_credentials(self):
        def fail(*args,**kwargs):self.fail('unexpected I/O')
        result=collect_once({}, {}, clock=lambda:10,native_factory=fail,ha_config=fail)
        self.assertEqual(result['targets'],{});self.assertIsNotNone(validate(result))

    def test_native_result_to_monitor_to_grounded_reply(self):
        class Fake:
            def __init__(self,*args,**kw):pass
            def probe(self,name):
                return dict(name=name,status='up',reason='running_no_healthcheck',observed_ns=10)
        value=collect_once({'brain':'brain.service'},{},clock=lambda:10,native_factory=Fake)
        self.assertIn('health is not established',health_reply('Is brain healthy?',value)['reply'])

    def test_ha_config_only_with_explicit_flag_and_no_native(self):
        calls=[]
        class Fake:
            def __init__(self,config,**kw):calls.append(config)
            def probe(self):
                return dict(name='HA',status='up',reason='reachable_no_healthcheck',observed_ns=10)
        value=collect_once({}, {}, include_ha=True, clock=lambda:10,
                           ha_config=lambda:'synthetic-private-config',ha_factory=Fake,
                           native_factory=lambda *a,**k:self.fail('native'))
        self.assertEqual(calls,['synthetic-private-config'])
        self.assertIn('integration health is not established',health_reply('Is Home Assistant healthy?',value)['reply'])

    def test_budget_does_not_poll_remaining_or_invent_samples(self):
        ticks=iter([0,0,1,11_000_000_000,11_000_000_001])
        called=[]
        class Fake:
            def __init__(self,*a,**kw):pass
            def probe(self,name):
                called.append(name)
                return dict(name=name,status='up',reason='running_no_healthcheck',observed_ns=0)
        value=collect_once({'first':'first.service','second':'second.service'},{},
                           clock=ticks.__next__,native_factory=Fake)
        self.assertEqual(called,['first'])
        self.assertIsNone(value['targets']['second']['observed_ns'])
        self.assertEqual(value['targets']['second']['status'],'unknown')

    def test_replayed_or_remote_future_sample_is_not_retimestamped(self):
        class Fake:
            def __init__(self,*a,**kw):pass
            def probe(self,name):
                return dict(name=name,status='healthy',reason='native_healthy',observed_ns=100)
        with self.assertRaises(ValueError):
            collect_once({'brain':'brain.service'},{},clock=lambda:10,native_factory=Fake)

    def test_duplicate_labels_and_invalid_flag_rejected(self):
        with self.assertRaises(ValueError):_mapping(['x=x.service','x=y.service'])
        with self.assertRaises(ValueError):collect_once({'HA':'x.service'},{},include_ha=True)
        with self.assertRaises(ValueError):collect_once({}, {},include_ha=1)

    def test_empty_snapshot_still_requires_valid_clock(self):
        for now in (True, None, -1, 2**63):
            with self.subTest(now=now), self.assertRaises(ValueError):
                collect_once({}, {},clock=lambda:now)

    def test_mapping_types_rejected_before_any_probe(self):
        for services,containers in (([],{}),({},[]),(['x'],{})):
            with self.subTest(services=services), self.assertRaises(ValueError):
                collect_once(services,containers,native_factory=lambda *a,**k:self.fail('I/O'))

    def test_cli_no_arguments_does_not_probe(self):
        result=subprocess.run([sys.executable,str(Path(__file__).with_name('house_health_check.py'))],
                              capture_output=True,timeout=3,check=True)
        self.assertEqual(json.loads(result.stdout)['targets'],{})
        self.assertNotIn(b'token',result.stdout);self.assertEqual(result.stderr,b'')


if __name__=='__main__':unittest.main()
