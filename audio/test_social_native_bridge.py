import json
import tempfile
import threading
import unittest
from pathlib import Path
from social_native_bridge import SocialNativeBridge
from social_stop_receipt import write_stop_receipt


APPEARANCE = dict(status='detected', embedding=[1.] + [0.]*127, model_id='test', frame_token='1', observed_at=1.)

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.gate = threading.Event(); self.seen = None

    def callback(self, args):
        self.seen = args
        d = Path(args[-1]).parent
        p = d / 'auto-mission-1.json'
        p.write_text(json.dumps({'source':'native_navigator','stop_reason':'social_arrived'}))
        write_stop_receipt(args[-1], track_id='social', motion_stopped=True, now=1.)
        return {'nav_rc': 0, 'mission_file': str(p)}

    def test_run_reads_mission_and_appends_cancel_path(self):
        b = SocialNativeBridge(run_existing_nav=self.callback, runs_parent=self.root, clock=lambda: 1.)
        out = b.run(['--x', '--social-track-id', 'social'], appearance=APPEARANCE)
        self.assertEqual(out['mission']['source'], 'native_navigator')
        self.assertEqual(self.seen[-2], '--social-cancel-file')
        self.assertFalse((Path(out['run_dir'])/'appearance.json').exists())

    def test_rejects_missing_or_bad_mission(self):
        def cb(args): return {'nav_rc': 0, 'mission_file': str(self.root / 'bad.json')}
        b = SocialNativeBridge(run_existing_nav=cb, runs_parent=self.root, clock=lambda: 1.)
        with self.assertRaises(ValueError): b.run([], appearance=APPEARANCE)

    def test_single_flight_and_cancel_file(self):
        def cb(args):
            self.seen = args; self.gate.wait(1)
            d=Path(args[-1]).parent; p=d/'auto-mission-2.json'
            p.write_text(json.dumps({'source':'native_navigator'})); return {'nav_rc':0,'mission_file':str(p)}
        b = SocialNativeBridge(run_existing_nav=cb, runs_parent=self.root, clock=lambda: 1.)
        t=threading.Thread(target=lambda: b.run([], appearance=APPEARANCE)); t.start()
        while b.active is None: pass
        self.assertTrue(b.cancel()); self.assertTrue(Path(self.seen[-1]).exists())
        with self.assertRaises(RuntimeError): b.run([], appearance=APPEARANCE)
        self.gate.set(); t.join(1)

    def test_rejects_traversal_and_symlink(self):
        b=SocialNativeBridge(run_existing_nav=lambda args: {'nav_rc':0,'mission_file':'/tmp/x'}, runs_parent=self.root, clock=lambda: 1.)
        with self.assertRaises(ValueError): b.run([], appearance=APPEARANCE)

    def test_cancel_before_submission_never_calls_navigator(self):
        calls=[];cancel=threading.Event();cancel.set()
        b=SocialNativeBridge(run_existing_nav=lambda args:calls.append(args),runs_parent=self.root,clock=lambda:1.)
        out=b.run([],appearance=APPEARANCE,cancel_event=cancel)
        self.assertEqual(calls,[]);self.assertTrue(out['motion_stopped'])
        self.assertFalse((Path(out['run_dir'])/'appearance.json').exists())

    def test_unconfirmed_marker_survives_restart_and_blocks_next_run(self):
        b = SocialNativeBridge(run_existing_nav=lambda args: {'nav_rc': 0}, runs_parent=self.root, clock=lambda: 1.)
        out = b.run([], appearance=APPEARANCE)
        self.assertFalse(out['motion_stopped']); self.assertTrue(b.stop_unconfirmed)
        b2 = SocialNativeBridge(run_existing_nav=lambda args: {'nav_rc': 0}, runs_parent=self.root, clock=lambda: 1.)
        self.assertTrue(b2.stop_unconfirmed)
        with self.assertRaises(RuntimeError): b2.run([], appearance=APPEARANCE)

    def test_confirmed_stop_receipt_clears_marker(self):
        def cb(args):
            write_stop_receipt(args[-1], track_id='social', motion_stopped=True, now=1.)
            return {'nav_rc': 0}
        b = SocialNativeBridge(run_existing_nav=cb, runs_parent=self.root, clock=lambda: 1.)
        out = b.run(['--social-track-id', 'social'], appearance=APPEARANCE)
        self.assertTrue(out['motion_stopped']); self.assertFalse(b.stop_unconfirmed)

