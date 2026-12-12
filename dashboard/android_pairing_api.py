"""Transport-neutral JSON boundary for Android pairing.

The caller supplies authenticated-owner evidence and a trusted monotonic clock;
neither is serialized or inferred from request JSON.
Sensor-enabling requests also require out-of-band owner approval. This is a
transport-neutral adapter, not an installed HTTP endpoint or phone permission
attestation. A future transport must derive owner_authenticated from its own
verified owner session, never copy a packet boolean.
"""
import secrets
import threading
try:
    from .android_pairing import AndroidPairingCoordinator, MAX_NS, MAX_RTT_NS
except ImportError:
    from android_pairing import AndroidPairingCoordinator, MAX_NS, MAX_RTT_NS

MAX_EXCHANGES = 256
_PRESENT_KEYS = frozenset({'challenge'})
_COMPLETE_KEYS = frozenset({'exchange_id', 'challenge', 'client_times', 'camera', 'imu'})

class AndroidPairingAPI:
    def __init__(self, *, coordinator=None, clock_ns=None):
        if not callable(clock_ns):
            raise ValueError('trusted server monotonic_ns clock required')
        self.coordinator = coordinator or AndroidPairingCoordinator()
        self._clock = clock_ns
        self._exchanges = {}
        self._lock = threading.RLock()
        # RAM-only lifecycle serial for separately owner-granted read capabilities.
        self.capability_generation = 0

    def _now(self):
        n = self._clock()
        if type(n) is not int or not 0 <= n <= MAX_NS:
            raise ValueError('trusted server time required')
        return n

    def maintenance(self):
        """Observe trusted time even when a transport rejects a request.

        No packet field is accepted as time. Invalid/unauthorized requests must
        not let a backwards clock disappear between successful requests.
        """
        with self._lock:
            now = self._now()
            self.coordinator.expire(now_ns=now)
            self._exchanges = {k: v for k, v in self._exchanges.items() if now < v[2]}

    @staticmethod
    def _object(request, keys):
        return type(request) is dict and set(request) <= keys

    def invite(self, *, owner_authenticated):
        with self._lock:
            now = self._now(); self.coordinator.expire(now_ns=now)
            if type(owner_authenticated) is not bool or not owner_authenticated:
                raise ValueError('authenticated owner and trusted server time required')
            self._exchanges.clear()
            inv = self.coordinator.invite(now_ns=now, owner_authenticated=True)
            self.capability_generation += 1
            return {'challenge': inv.challenge, 'expires_ns': inv.expires_ns}

    def present(self, request):
        with self._lock:
            now = self._now(); self.coordinator.expire(now_ns=now)
            self._exchanges = {k:v for k,v in self._exchanges.items() if len(v) == 3 and now < v[2]}
            if not self._object(request, _PRESENT_KEYS) or type(request.get('challenge')) is not str:
                return None
            if len(self._exchanges) >= MAX_EXCHANGES:
                return None
            inv = self.coordinator.invitation
            if inv is None or request['challenge'] != inv.challenge or now >= inv.expires_ns:
                return None
            exchange_id = secrets.token_urlsafe(24)
            if exchange_id in self._exchanges:
                return None
            self._exchanges[exchange_id] = (inv.challenge, now, min(inv.expires_ns, now + MAX_RTT_NS))
            return {'exchange_id': exchange_id, 'challenge': inv.challenge,
                    'expires_ns': min(inv.expires_ns, now + MAX_RTT_NS)}

    def complete(self, request, *, owner_authenticated=False):
        with self._lock:
            now = self._now(); self.coordinator.expire(now_ns=now)
            if not self._object(request, _COMPLETE_KEYS): return None
            eid = request.get('exchange_id'); challenge = request.get('challenge')
            if type(eid) is not str or not 8 <= len(eid) <= 128 or type(challenge) is not str: return None
            entry = self._exchanges.get(eid)
            if entry is None or entry[0] != challenge or now >= entry[2]: return None
            client = request.get('client_times')
            camera, imu = request.get('camera', False), request.get('imu', False)
            if (camera or imu) and (type(owner_authenticated) is not bool or not owner_authenticated): return None
            result = self.coordinator.accept(challenge, server_times=(entry[1], now),
                client_times=client, now_ns=now, camera=camera, imu=imu,
                exchange_issued_ns=entry[1])
            if result is None: return None
            self.capability_generation += 1
            self._exchanges.pop(eid, None)
            return {'token': result.token, 'epoch': result.epoch}

    def status(self, token, epoch):
        with self._lock:
            now = self._now(); self.coordinator.expire(now_ns=now); session = self.coordinator.session
            if session is None or not session._auth(token, epoch): return None
            return session.status(now_ns=now)

    def revoke(self, *, owner_authenticated):
        with self._lock:
            now = self._now(); self.coordinator.expire(now_ns=now)
            if type(owner_authenticated) is not bool or not owner_authenticated: return False
            self.coordinator.revoke(now_ns=now); self._exchanges.clear()
            self.capability_generation += 1
            return True

    def disconnect(self, token, epoch):
        """A phone can revoke its own session, not a pending owner invitation."""
        with self._lock:
            now = self._now(); self.coordinator.expire(now_ns=now)
            session = self.coordinator.session
            if session is None or not session._auth(token, epoch):
                return False
            session.revoke()
            self.capability_generation += 1
            self.coordinator.expire(now_ns=now)
            return True

    def consent(self, token, epoch, *, owner_authenticated, camera=None, imu=None):
        with self._lock:
            now = self._now(); self.coordinator.expire(now_ns=now)
            if type(owner_authenticated) is not bool or not owner_authenticated: return None
            s = self.coordinator.session
            if not s or not s.set_consent(token, epoch=epoch, now_ns=now, camera=camera, imu=imu): return None
            self.capability_generation += 1
            return {'epoch': s.epoch}

    def observe(self, kind, *, token, epoch, payload):
        with self._lock:
            now = self._now()
            self.coordinator.expire(now_ns=now); s = self.coordinator.session
            if s is None: return False
            if type(payload) is not dict or set(payload) != {'seq', 'capture_ns', 'payload', 'metadata'}:
                return False
            return bool(s.ingest(kind, token=token, epoch=epoch, received_ns=now, **payload))
