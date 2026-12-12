import difflib
import hashlib
import os
import sys
import types
import unittest
from unittest import mock
from pathlib import Path

from dashboard.subscriber_startup_patch import build_candidate


SOURCE = Path(__file__).parents[1] / "output/spoken-readiness-20261017.2LZ8t2HK/live-before/server.py"


class SubscriberStartupPatchTest(unittest.TestCase):
  def test_candidate_is_compilable_narrow_and_preserves_other_bytes(self):
    source = SOURCE.read_bytes()
    candidate = build_candidate(source)
    self.assertNotEqual(candidate, source)
    diff = list(difflib.unified_diff(source.decode().splitlines(), candidate.decode().splitlines()))
    changed = "\n".join(diff)
    self.assertIn("import subprocess", changed)
    self.assertIn("processes = []", changed)
    self.assertIn("server.server_close()", candidate.decode())
    self.assertIn("threading.Thread(target=ros_reader, daemon=True).start()", candidate.decode())
    self.assertIn("server.serve_forever(poll_interval=0.5)", candidate.decode())
    self.assertNotIn("subprocess", candidate.decode())
    self.assertNotIn("/dev/kinect-camera", candidate.decode())
    self.assertNotIn("/dev/ld19", candidate.decode())
    self.assertNotIn("os.killpg", candidate.decode())
    self.assertEqual(hashlib.sha256(source).hexdigest(), "fb84630b797fee59174e6da8f9cb34fba4119d70b124b6376ca54cc549de5dfb")


  def test_drift_fails_closed(self):
    for mutate in (lambda s: s.replace(b"import subprocess\n", b"", 1),
                   lambda s: s.replace(b"import subprocess\n", b"import subprocess\nimport subprocess\n", 1),
                   lambda s: s.replace(b"processes = []", b"processes = []  # drift", 1),
                   lambda s: b"# unrelated concurrent edit\n" + s):
      with self.assertRaises(ValueError):
        build_candidate(mutate(SOURCE.read_bytes()))

  def test_main_lifecycle_with_aliases_present_and_absent(self):
    source = build_candidate(SOURCE.read_bytes())
    events = []
    class Secret:
      def read_text(self): return "secret"
      def __truediv__(self, other): return self
      def __str__(self): return "/fake/secret"
    class TLS:
      minimum_version = None
      def load_cert_chain(self, *args): events.append(("cert", args))
    class Server:
      def __init__(self, *args): events.append(("server", args))
      def serve_forever(self, **kwargs): events.append(("serve", kwargs)); raise KeyboardInterrupt
      def server_close(self): events.append(("close",))
    class Thread:
      def __init__(self, **kwargs): events.append(("thread", kwargs))
      def start(self): events.append(("thread-start",))
    fake_names = ('companion','phone_camera','hardware_context','f3_status','tof_status',
                  'manual_drive','map_contract','kinect_tilt_status','voice_service')
    old = {name: sys.modules.get(name) for name in fake_names}
    try:
      for name in fake_names: sys.modules[name] = types.ModuleType(name)
      sys.modules['kinect_tilt_status'].TiltStatus = lambda *a: None
      sys.modules['kinect_tilt_status'].host_boot_id = lambda: "boot"
      module = types.ModuleType("candidate")
      module.__file__ = "<subscriber-startup-candidate>"
      exec(compile(source, "<subscriber-startup-candidate>", "exec"), module.__dict__)
      module.SECRETS = Secret(); module.Server = Server
      with mock.patch.object(module.ssl, "SSLContext", lambda *_: TLS()), \
           mock.patch.object(module.threading, "Thread", Thread), \
           mock.patch.object(module.signal, "signal", lambda *a: events.append(("signal", a))), \
           mock.patch.object(module.os.path, "exists") as exists, \
           mock.patch("builtins.open", side_effect=AssertionError("startup opened a file")), \
           mock.patch("subprocess.Popen", side_effect=AssertionError("startup spawned a process")) as popen, \
           mock.patch("os.killpg", side_effect=AssertionError("startup signalled a process")) as killpg:
        for aliases, values in ((True, (True, True)), (False, (False, False))):
          events.append(("aliases", aliases)); exists.side_effect = values
          module.main()
        self.assertFalse(popen.called); self.assertFalse(killpg.called)
        self.assertEqual(exists.call_count, 0)
      self.assertEqual([e[0] for e in events].count("thread-start"), 2)
      self.assertEqual([e[0] for e in events].count("close"), 2)
      self.assertEqual([e[0] for e in events].count("serve"), 2)
    finally:
      for name, value in old.items():
        if value is None: sys.modules.pop(name, None)
        else: sys.modules[name] = value

  def test_main_runtime_failure_still_closes_server(self):
    source = build_candidate(SOURCE.read_bytes()); events = []
    class Secret:
      def __truediv__(self, other): return self
      def read_text(self): return "secret"
      def __str__(self): return "/fake"
    class TLS:
      minimum_version = None
      def load_cert_chain(self, *args): pass
    class Server:
      def __init__(self, *args): pass
      def serve_forever(self, **kwargs): raise RuntimeError("boom")
      def server_close(self): events.append("close")
    module = types.ModuleType("candidate_failure"); module.__file__ = "<candidate>"
    fake_names = ('companion','phone_camera','hardware_context','f3_status','tof_status',
                  'manual_drive','map_contract','kinect_tilt_status','voice_service')
    old = {name: sys.modules.get(name) for name in fake_names}
    try:
      for name in fake_names: sys.modules[name] = types.ModuleType(name)
      sys.modules['kinect_tilt_status'].TiltStatus = lambda *a: None
      sys.modules['kinect_tilt_status'].host_boot_id = lambda: "boot"
      exec(compile(source, "<subscriber-startup-candidate>", "exec"), module.__dict__)
      module.SECRETS = Secret(); module.Server = Server
      with mock.patch.object(module.ssl, "SSLContext", lambda *_: TLS()), \
           mock.patch.object(module.threading, "Thread"), \
           mock.patch.object(module.signal, "signal"):
        with self.assertRaisesRegex(RuntimeError, "boom"): module.main()
      self.assertEqual(events, ["close"])
    finally:
      for name, value in old.items():
        if value is None: sys.modules.pop(name, None)
        else: sys.modules[name] = value

if __name__ == '__main__':
  unittest.main()

