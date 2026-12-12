import json, os, socket, stat, struct, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from stop_channel import StopServer, request
import stop_channel


class _OwnedClock:
    def __init__(self, now=10.0):
        self.now = now
        self.reads = []

    def __call__(self):
        self.reads.append(self.now)
        return self.now


class _FakeSocket:
    def __init__(self, clock, reply, consume=None):
        self.clock = clock
        self.reply = reply
        self.consume = consume or {}
        self.timeouts = []
        self.calls = []
        self.peer_uid = os.getuid()

    def getsockopt(self, *_): return struct.pack('3i', os.getpid(), self.peer_uid, os.getgid())
    def getpeereid(self): return self.peer_uid, os.getgid()

    def __enter__(self): return self
    def __exit__(self, *_): self.calls.append('close')

    def settimeout(self, value):
        self.timeouts.append(value)
        self.calls.append('settimeout')

    def connect(self, endpoint):
        self.calls.append(('connect', endpoint))
        self._advance('connect')

    def sendall(self, data):
        self.calls.append(('sendall', data))
        self._advance('send')

    def recv(self, size):
        self.calls.append(('recv', size))
        self._advance('recv')
        return self.reply

    def _advance(self, operation):
        if hasattr(self.clock, 'now'):
            self.clock.now += self.consume.get(operation, 0)


class RequestContractTests(unittest.TestCase):
    def setUp(self):
        self.parent = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=os.getuid(), st_dev=1, st_ino=1)
        self.endpoint = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=os.getuid(), st_dev=1, st_ino=2)
        self.enterContext(patch.object(stop_channel.os, 'lstat', side_effect=lambda path:
            self.parent if str(path) == '/fake' else self.endpoint))

    def run_request(self, reply, *, clock=None, consume=None, action='STATUS', timeout=.2, peer_uid=None):
        clock = clock or _OwnedClock()
        fake = _FakeSocket(clock, reply, consume)
        if peer_uid is not None: fake.peer_uid = peer_uid
        with patch.object(stop_channel.socket, 'socket', return_value=fake), \
             patch.object(stop_channel.time, 'monotonic', side_effect=clock):
            result = request(action, '/fake/stop.sock', timeout)
        return result, fake, clock

    def valid_reply(self, **updates):
        reply = {'active': True, 'stop_requested': False,
                 'physical_stop_confirmed': False,
                 'commanded_phase': 'preflight'}
        reply.update(updates)
        return json.dumps(reply, separators=(',', ':')).encode()

    def test_valid_stop_and_status_actions(self):
        for action in ('STOP', 'STATUS'):
            result, fake, _ = self.run_request(self.valid_reply(stop_requested=action == 'STOP'), action=action)
            self.assertEqual(result['commanded_phase'], 'preflight')
            self.assertEqual(fake.calls[1], ('connect', '/fake/stop.sock'))
            self.assertEqual(fake.calls[3], ('sendall', action.encode()))

    def test_action_and_timeout_contract(self):
        for action in ('STOPNOW', '', None):
            with self.assertRaises(ValueError):
                self.run_request(self.valid_reply(), action=action)
        for timeout in (0, -1, .2000001, float('nan'), float('inf'), True, False, 10 ** 10000):
            with self.assertRaises(ValueError):
                self.run_request(self.valid_reply(), timeout=timeout)

    def test_one_total_deadline_shrinks_each_operation(self):
        result, fake, _ = self.run_request(self.valid_reply(), consume={'connect': .04, 'send': .03, 'recv': .02})
        self.assertTrue(result['active'])
        self.assertEqual(len(fake.timeouts), 3)
        self.assertEqual(fake.timeouts, sorted(fake.timeouts, reverse=True))
        self.assertLess(fake.timeouts[-1], .2)

    def test_deadline_consumed_by_operation_stops_followup(self):
        clock = _OwnedClock()
        fake = _FakeSocket(clock, self.valid_reply(), consume={'connect': .21})
        with patch.object(stop_channel.socket, 'socket', return_value=fake), \
             patch.object(stop_channel.time, 'monotonic', side_effect=clock):
            with self.assertRaises((TimeoutError, OSError)):
                request('STOP', '/fake/stop.sock')
        self.assertNotIn(('sendall', b'STOP'), fake.calls)

    def test_late_reply_is_rejected(self):
        clock = _OwnedClock()
        fake = _FakeSocket(clock, self.valid_reply(), consume={'recv': .21})
        with patch.object(stop_channel.socket, 'socket', return_value=fake), \
             patch.object(stop_channel.time, 'monotonic', side_effect=clock):
            with self.assertRaises((TimeoutError, OSError)):
                request('STATUS', '/fake/stop.sock')

    def test_each_step_under_limit_cannot_exceed_total_deadline(self):
        with self.assertRaises(TimeoutError):
            self.run_request(self.valid_reply(), consume={'connect': .09, 'send': .09, 'recv': .09})

    def test_reply_validation_also_counts_against_deadline(self):
        clock = _OwnedClock()
        real_loads = json.loads
        def slow_validation(*args, **kwargs):
            result = real_loads(*args, **kwargs)
            clock.now += .21
            return result
        with patch.object(stop_channel.json, 'loads', side_effect=slow_validation):
            with self.assertRaises(TimeoutError):
                self.run_request(self.valid_reply(), clock=clock)

    def test_inactive_or_unlatched_stop_reply_is_not_acknowledgement(self):
        with self.assertRaises(ValueError):
            self.run_request(self.valid_reply(active=False))
        with self.assertRaises(ValueError):
            self.run_request(self.valid_reply(stop_requested=False), action='STOP')

    def test_wrong_peer_uid_rejects_before_sending_stop(self):
        fake = _FakeSocket(_OwnedClock(), self.valid_reply(stop_requested=True))
        fake.peer_uid += 1
        with patch.object(stop_channel.socket, 'socket', return_value=fake):
            with self.assertRaises(RuntimeError): request('STOP', '/fake/stop.sock')
        self.assertFalse(any(isinstance(call, tuple) and call[0] == 'sendall' for call in fake.calls))

    def test_unsafe_parent_or_endpoint_rejects(self):
        for target, key, value in ((self.parent, 'st_mode', stat.S_IFLNK | 0o700),
                                   (self.parent, 'st_mode', stat.S_IFDIR | 0o755),
                                   (self.parent, 'st_uid', os.getuid() + 1),
                                   (self.endpoint, 'st_mode', stat.S_IFLNK | 0o600),
                                   (self.endpoint, 'st_mode', stat.S_IFREG | 0o600),
                                   (self.endpoint, 'st_mode', stat.S_IFSOCK | 0o666),
                                   (self.endpoint, 'st_uid', os.getuid() + 1)):
            old = getattr(target, key)
            try:
                setattr(target, key, value)
                with self.assertRaises(RuntimeError): self.run_request(self.valid_reply())
            finally: setattr(target, key, old)

    def test_replaced_endpoint_cannot_acknowledge(self):
        for operation in ('connect', 'recv'):
            with self.subTest(operation=operation):
                fake = _FakeSocket(_OwnedClock(), self.valid_reply(stop_requested=True))
                original = getattr(fake, operation)
                def replace(*args):
                    result = original(*args)
                    self.endpoint.st_ino += 1
                    return result
                setattr(fake, operation, replace)
                with patch.object(stop_channel.socket, 'socket', return_value=fake):
                    with self.assertRaises(RuntimeError): request('STOP', '/fake/stop.sock')

    def test_owned_clock_rejects_bad_progress(self):
        for values in ((10.0, 9.9), (10.0, float('nan')), (10.0, float('inf')), (10.0, 1e100)):
            clock = iter(values)
            last = [values[-1]]
            def fake_clock():
                try: last[0] = next(clock)
                except StopIteration: pass
                return last[0]
            fake = _FakeSocket(fake_clock, self.valid_reply())
            with patch.object(stop_channel.socket, 'socket', return_value=fake), \
                 patch.object(stop_channel.time, 'monotonic', side_effect=fake_clock):
                with self.assertRaises((TimeoutError, OSError, ValueError, RuntimeError)):
                    request('STATUS', '/fake/stop.sock')

    def test_invalid_reply_shapes_are_rejected(self):
        invalid = [
            b'{"active":true,"active":false,"stop_requested":false,"physical_stop_confirmed":false,"commanded_phase":"preflight"}',
            b'{"active":true,"stop_requested":false,"physical_stop_confirmed":false,"commanded_phase":"preflight","padding":"' + b'x' * 230 + b'"}',
            self.valid_reply(active=1), self.valid_reply(flags=False),
            self.valid_reply(commanded_phase='unknown'), self.valid_reply(physical_stop_confirmed=True),
            b'{', b'[]', b'null', b'\xff',
        ]
        for reply in invalid:
            with self.subTest(reply=reply[:40]):
                with self.assertRaises((ValueError, OSError, TimeoutError)):
                    self.run_request(reply)

    def test_reply_over_256_bytes_is_rejected(self):
        reply = self.valid_reply(commanded_phase='stop_readback_verified') + b' ' * 220
        with self.assertRaises((ValueError, OSError, TimeoutError)):
            self.run_request(reply)

def _seqpacket_supported():
    try: socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET).close(); return True
    except OSError: return False

@unittest.skipUnless(_seqpacket_supported(), 'AF_UNIX SOCK_SEQPACKET unsupported')
class StopChannelTests(unittest.TestCase):
    def setUp(self):
        self.root=tempfile.TemporaryDirectory(); self.control=os.path.join(self.root.name,'control'); os.mkdir(self.control); os.chmod(self.control,0o700); self.endpoint=os.path.join(self.control,'stop.sock')
    def tearDown(self): self.root.cleanup()
    def roundtrip(self,s,action):
        out=[]; t=threading.Thread(target=lambda: out.append(request(action,self.endpoint)),daemon=True); t.start(); end=time.monotonic()+.2
        while t.is_alive() and time.monotonic()<end: s.poll()
        t.join(.2); self.assertFalse(t.is_alive()); return out[0]
    def test_stop_status(self):
        with StopServer(self.endpoint) as s:
            self.assertFalse(self.roundtrip(s,'STATUS')['stop_requested']); self.assertTrue(self.roundtrip(s,'STOP')['stop_requested'])
    def test_malformed(self):
        with StopServer(self.endpoint) as s:
            c=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET); c.connect(self.endpoint); c.send(b'STOPNOW'); c.close(); s.poll(); self.assertFalse(s.stop_requested)
    def test_existing_cleanup_identity(self):
        Path(self.endpoint).write_text('keep')
        with self.assertRaises(FileExistsError): StopServer(self.endpoint)
        os.unlink(self.endpoint); s=StopServer(self.endpoint); s._sock.close(); os.unlink(self.endpoint); Path(self.endpoint).write_text('replacement'); s.close(); self.assertEqual(Path(self.endpoint).read_text(),'replacement')
    def test_listen_failure_cleans_only_owned_socket(self):
        with patch.object(socket.socket,'listen',side_effect=OSError('listen failed')):
            with self.assertRaises(OSError): StopServer(self.endpoint)
        self.assertFalse(os.path.lexists(self.endpoint))
    def test_listen_failure_preserves_replacement(self):
        def fail(*_):
            os.unlink(self.endpoint)
            Path(self.endpoint).write_text('replacement')
            raise OSError('listen failed')
        with patch.object(socket.socket,'listen',side_effect=fail):
            with self.assertRaises(OSError): StopServer(self.endpoint)
        self.assertEqual(Path(self.endpoint).read_text(),'replacement')
    def test_bad_uid(self):
        with StopServer(self.endpoint) as s:
            s._same_uid=lambda _:False; c=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET); c.connect(self.endpoint); c.send(b'STOP'); c.close(); self.assertFalse(s.poll())
if __name__=='__main__': unittest.main()
