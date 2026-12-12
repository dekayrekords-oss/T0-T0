"""Exercise actual dashboard map callback/route without starting ROS or HTTP.

Only the selected definitions are loaded from the source AST; companion
initialization, ROS subscriptions and all server/device startup are excluded.
"""
import ast
import hmac
import json
from pathlib import Path
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock
from http.server import BaseHTTPRequestHandler
from dashboard import map_contract
import test_dashboard_map_contract as fixtures


SOURCE = Path(__file__).with_name('dashboard')/'server.py'


class Tests(unittest.TestCase):
    def setUp(self):
        fixture=fixtures.Tests();fixture.setUp()
        self.msg,self.status=fixture.msg,fixture.status
        self.clock=NS(wall=100.2,mono=20.)
        self.ns=dict(LOCK=threading.Lock(),MAP=None,
                     STATE={'mapping':dict(received=20.,result=self.status)},
                     map_contract=map_contract,BaseHTTPRequestHandler=BaseHTTPRequestHandler,
                     hmac=hmac,json=json,time=NS(time=lambda:self.clock.wall,monotonic=lambda:self.clock.mono))
        source=ast.parse(SOURCE.read_text())
        reader=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='ros_reader')
        callback=next(n for n in reader.body if isinstance(n,ast.FunctionDef) and n.name=='occupancy')
        handler=next(n for n in source.body if isinstance(n,ast.ClassDef) and n.name=='Handler')
        exec(compile(ast.Module(body=[callback,handler],type_ignores=[]),str(SOURCE),'exec'),self.ns)

    def read_api(self):
        reply=Mock()
        request=NS(path='/api/map',headers={'Authorization':'test'},
                   server=NS(authorization=b'test'),reply=reply)
        self.ns['Handler'].do_GET(request)
        code,data,mime=reply.call_args.args
        self.assertEqual((code,mime),(200,'application/json'))
        return json.loads(data)

    def test_real_callback_and_api_preserve_full_contract(self):
        self.ns['occupancy'](self.msg)
        self.clock.wall=100.4;self.clock.mono=20.2
        data=self.read_api()
        self.assertEqual(data['frame_id'],'toto_map')
        self.assertEqual(data['origin_yaw'],0.)
        self.assertEqual(data['session_started_at_s'],99.)
        self.assertEqual(data['observation_time_s'],100.)
        self.assertAlmostEqual(data['age_s'],.4)
        self.assertNotIn('received',data)

    def test_old_map_is_not_assigned_to_new_session(self):
        self.ns['STATE']['mapping']['result']={**self.status,'session':'new','session_started_at_s':100.1}
        self.ns['occupancy'](self.msg)
        self.assertIsNone(self.read_api())

    def test_invalid_map_clears_prior_map(self):
        self.ns['occupancy'](self.msg)
        self.assertIsNotNone(self.read_api())
        self.msg.info.origin.orientation.w=0.
        self.ns['occupancy'](self.msg)
        self.assertIsNone(self.ns['MAP']);self.assertIsNone(self.read_api())

    def test_paused_changed_or_stale_mapping_cannot_return_grid(self):
        self.ns['occupancy'](self.msg)
        for change in (dict(phase='paused'),dict(phase='halted'),dict(session='new')):
            self.ns['STATE']['mapping']['result']={**self.status,**change}
            with self.subTest(change=change):self.assertIsNone(self.read_api())
        self.ns['STATE']['mapping']['result']=self.status
        self.clock.mono=21.01;self.assertIsNone(self.read_api())
        self.clock.mono=19.99;self.assertIsNone(self.read_api())

    def test_receipt_cannot_refresh_stale_source_map(self):
        self.ns['occupancy'](self.msg)
        self.clock.wall=104.;self.clock.mono=20.1
        self.assertIsNone(self.read_api())
        self.ns['occupancy'](self.msg);self.assertIsNone(self.ns['MAP'])


if __name__=='__main__':unittest.main()
