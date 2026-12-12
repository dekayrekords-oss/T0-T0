"""Real C++ core + real Python client, using no hardware or robot endpoints."""
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from watchdog.jetson.heartbeat import Client, Health

BINARY = os.environ.get('TOTO_CORE_BRIDGE')
ROOT = Path(__file__).resolve().parents[1]

class Bridge:
    def __init__(self):
        self.proc = subprocess.Popen([BINARY], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, bufsize=1)
    def command(self, text):
        self.proc.stdin.write(text + '\n')
        self.proc.stdin.flush()
        if not select.select([self.proc.stdout], [], [], 3)[0]:
            raise RuntimeError('C++ bridge did not respond')
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError('C++ bridge exited: ' + self.proc.stderr.read())
        return json.loads(line)
    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.proc.returncode:
            error = self.proc.stderr.read()
            raise RuntimeError('C++ bridge failed: ' + error)
        self.proc.stdout.close()
        self.proc.stderr.close()

class Sink:
    def __init__(self): self.writes = []
    def write(self, data): self.writes.append(data); return len(data)
    def close(self): pass

@unittest.skipUnless(BINARY, 'run tests/run_tests.py to compile the C++ bridge')
class Interoperability(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge()
        self.sink = Sink()
        self.client = Client(self.sink, Health(None, 1.0))
        self.last_reply = None
    def tearDown(self): self.bridge.close()
    def step(self, now, reply=True, held=False, usb=True):
        state = self.bridge.command('T %d %d %d' % (now, usb, held))
        if reply and state['line']:
            self.client.handle(state['line'].encode('ascii'))
            while self.sink.writes:
                self.last_reply = self.sink.writes.pop(0).decode('ascii').rstrip('\n')
                state = self.bridge.command('R %d %s' % (now, self.last_reply))
        return state
    def run_good(self, start, end, held=False):
        for now in range(start, end + 1, 20):
            state = self.step(now, held=held)
        return state
    def arm(self):
        self.assertTrue(self.run_good(0, 2200)['can_arm'])
        self.assertFalse(self.step(2300, held=True)['relay'])
        self.assertTrue(self.step(2340, held=True)['relay'])
        return self.run_good(2400, 2600)

    def test_live_protocol_manual_arm_expiry_and_recovery(self):
        self.assertTrue(self.arm()['relay'])
        self.assertTrue(self.step(3599, reply=False)['relay'])
        self.assertFalse(self.step(3600, reply=False)['relay'])
        self.assertFalse(self.run_good(3800, 6200)['relay'])
        self.step(6300, held=True)
        self.assertTrue(self.step(6340, held=True)['relay'])

    def test_captured_response_cannot_extend_lease(self):
        self.arm()
        replay = self.last_reply
        for now in range(2800, 3601, 200):
            self.step(now, reply=False)
            state = self.bridge.command('R %d %s' % (now, replay))
        self.assertFalse(state['relay'])

    def test_usb_loss_cuts_immediately_and_reconnect_stays_off(self):
        self.arm()
        self.assertFalse(self.step(2700, usb=False)['relay'])
        self.assertFalse(self.run_good(2800, 5200)['relay'])

    def test_health_gate_stops_real_client_replies(self):
        self.arm()
        with tempfile.TemporaryDirectory() as folder:
            health = Path(folder) / 'health.json'
            health.write_text(json.dumps({'healthy': False, 'timestamp': time.time()}))
            self.client.health = Health(str(health), 1.0)
            self.assertFalse(self.run_good(2800, 3600)['relay'])

    def test_reboot_with_held_button_cannot_autoarm(self):
        self.arm()
        state = self.bridge.command('B 2700 1 AABBCCDDEEFF0011')
        self.assertFalse(state['relay'])
        self.assertFalse(self.run_good(2700, 5100, held=True)['relay'])
        self.step(5200); self.step(5240)
        self.step(5300, held=True)
        self.assertTrue(self.step(5340, held=True)['relay'])

    @unittest.skipUnless(os.name == 'posix', 'requires a POSIX pseudo-terminal and SIGSTOP')
    def test_real_client_process_freeze_over_pseudo_terminal(self):
        master, slave = os.openpty()
        slave_path = os.ttyname(slave)
        os.set_blocking(master, False)
        buffer = bytearray()
        started = time.monotonic()
        with tempfile.TemporaryFile(mode='w+b') as log:
            process = subprocess.Popen([sys.executable, str(ROOT / 'jetson/heartbeat.py'),
                                        '--port', slave_path, '--bench-pty'],
                                       stdout=log, stderr=log)
            try:
                def pump(held=False):
                    now = int((time.monotonic() - started) * 1000)
                    state = self.bridge.command('T %d 1 %d' % (now, held))
                    if state['line']:
                        os.write(master, state['line'].encode('ascii'))
                    try:
                        buffer.extend(os.read(master, 4096))
                    except BlockingIOError:
                        pass
                    while b'\n' in buffer:
                        packet, _, tail = buffer.partition(b'\n')
                        buffer[:] = tail
                        if packet.startswith(b'TWA1 ') and len(packet) <= 128:
                            state = self.bridge.command('R %d %s' % (now, packet.decode('ascii')))
                    return state
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    self.assertIsNone(process.poll(), 'client exited before the simulated link qualified')
                    state = pump()
                    if state['can_arm']:
                        break
                    time.sleep(.005)
                self.assertTrue(state['can_arm'])
                until = time.monotonic() + .2
                while time.monotonic() < until:
                    state = pump(held=True)
                    time.sleep(.005)
                self.assertTrue(state['relay'])
                process.send_signal(signal.SIGSTOP)
                deadline = time.monotonic() + 1.15
                while time.monotonic() < deadline:
                    state = pump(held=False)
                    if not state['relay']:
                        break
                    time.sleep(.005)
                self.assertFalse(state['relay'], 'SIGSTOP did not expire the simulated ESP lease')
            finally:
                process.send_signal(signal.SIGCONT) if process.poll() is None else None
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill(); process.wait()
                        self.fail('heartbeat client did not stop promptly on SIGTERM')
                os.close(master)
                os.close(slave)
                log.seek(0)
                output = log.read().decode('utf-8', 'replace')
                self.assertEqual(process.returncode, 0, output)

if __name__ == '__main__': unittest.main()
