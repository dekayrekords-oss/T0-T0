"""RAM-only, framework-neutral Android pairing coordination.

This module is deliberately an adapter boundary: server timestamps are supplied
by a trusted authenticated transport, while all Android values are untrusted.
It does not perform networking, identity, localization, camera, or control.
"""
from dataclasses import dataclass
from functools import wraps
import hashlib
import secrets
import threading

try:
    from .android_companion import AndroidCompanionSession, ClockCalibration, MAX_NS
except ImportError:  # direct script/test import
    from android_companion import AndroidCompanionSession, ClockCalibration, MAX_NS

MAX_CHALLENGES = 256
MAX_RTT_NS = 100_000_000
MAX_CLIENT_PROCESSING_NS = 10_000_000
MAX_UNCERTAINTY_NS = 50_000_000
MAX_INVITATION_NS = 30_000_000_000


def _ns(value, low=0):
    return type(value) is int and low <= value <= MAX_NS


def _serialized(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return locked


@dataclass(frozen=True)
class PairingInvitation:
    challenge: str
    issued_ns: int
    expires_ns: int


@dataclass(frozen=True)
class PairingResult:
    token: str
    epoch: int
    calibration: ClockCalibration
    session: AndroidCompanionSession


class AndroidPairingCoordinator:
    """One latest invitation and one active session; atomic lifecycle, no I/O.

    Clock uncertainty assumes a cooperative phone clock. Even a malicious phone
    can lie about sensor times/content: this is never localization authority.
    A transport must serialize observation use too: session objects themselves
    retain the single-thread contract documented in android_companion.py.
    """
    def __init__(self, *, invitation_ttl_ns=MAX_INVITATION_NS,
                 max_rtt_ns=MAX_RTT_NS, session_factory=AndroidCompanionSession):
        if not _ns(invitation_ttl_ns, 1) or invitation_ttl_ns > MAX_INVITATION_NS:
            raise ValueError('invalid invitation lifetime')
        if not _ns(max_rtt_ns, 1) or max_rtt_ns > MAX_RTT_NS:
            raise ValueError('invalid RTT bound')
        self.invitation_ttl_ns = invitation_ttl_ns
        self.max_rtt_ns = max_rtt_ns
        self._factory = session_factory
        self._invitation = None
        self._challenge_digest = None
        self._tombstones = set()
        self._session = None
        self._last_server_ns = None
        self._dead = False
        self._lock = threading.RLock()
        self._token_digests = set()

    @_serialized
    def invite(self, *, now_ns, owner_authenticated):
        if self._dead or type(owner_authenticated) is not bool or not owner_authenticated or not _ns(now_ns):
            raise ValueError('authenticated owner and trusted server time required')
        self.expire(now_ns=now_ns)
        if self._dead or len(self._tombstones) >= MAX_CHALLENGES:
            raise ValueError('coordinator revoked or capacity reached')
        challenge = secrets.token_urlsafe(32)
        if now_ns > MAX_NS - self.invitation_ttl_ns:
            raise ValueError('invitation lifetime overflows server clock')
        digest = hashlib.sha256(challenge.encode('ascii')).digest()
        if digest in self._tombstones or digest == self._challenge_digest:
            raise ValueError('challenge collision')
        self._challenge_digest = digest
        self._invitation = PairingInvitation(challenge, now_ns, now_ns + self.invitation_ttl_ns)
        self._last_server_ns = now_ns
        return self._invitation

    issue_invitation = invite

    @_serialized
    def accept(self, challenge, *, server_times, client_times, now_ns,
               camera=False, imu=False, exchange_issued_ns=None):
        """Complete NTP exchange (t0,t3 server; t1,t2 Android).

        Client timestamps calibrate elapsedRealtimeNanos only; they prove neither
        identity nor location. ``server_times`` must come from the trusted adapter.
        """
        if self._dead or not _ns(now_ns):
            return None
        if self._last_server_ns is not None and now_ns < self._last_server_ns:
            self._dead = True
            self.revoke(now_ns=self._last_server_ns)
            return None
        self._last_server_ns = now_ns
        if self._invitation is not None and now_ns >= self._invitation.expires_ns:
            self._invitation = self._challenge_digest = None
        if self._invitation is None or self._challenge_digest is None:
            return None
        if type(challenge) is not str or len(challenge) != 43:
            return None
        try:
            challenge_digest = hashlib.sha256(challenge.encode('ascii')).digest()
        except UnicodeEncodeError:
            return None
        if not secrets.compare_digest(challenge_digest, self._challenge_digest):
            return None
        if now_ns >= self._invitation.expires_ns or challenge_digest in self._tombstones:
            return None
        if type(server_times) not in (tuple, list) or type(client_times) not in (tuple, list):
            return None
        if len(server_times) != 2 or len(client_times) != 2:
            return None
        t0, t3 = server_times; t1, t2 = client_times
        if not all(_ns(x) for x in (t0, t3, t1, t2)) or t0 > t3 or t2 < t1:
            return None
        # A human may take seconds to present the QR.  The invitation lifetime
        # authenticates possession; the short NTP window starts only when the
        # transport records presentation (exchange_issued_ns).
        exchange_start = self._invitation.issued_ns if exchange_issued_ns is None else exchange_issued_ns
        if (not _ns(exchange_start) or exchange_start < self._invitation.issued_ns
                or exchange_start >= self._invitation.expires_ns
                or t0 != exchange_start or t3 != now_ns):
            return None
        rtt = (t3 - t0) - (t2 - t1)
        processing = t2 - t1
        if (rtt < 0 or t3 - t0 > self.max_rtt_ns or processing > MAX_CLIENT_PROCESSING_NS):
            return None
        # Conservative server-measured bound; never subtract untrusted processing
        # to make a long network exchange appear precise.
        uncertainty = (t3 - t0 + 1) // 2
        if uncertainty > MAX_UNCERTAINTY_NS:
            return None
        offset = ((t0 - t1) + (t3 - t2)) // 2
        if not type(camera) is bool or not type(imu) is bool:
            return None
        if len(self._tombstones) >= MAX_CHALLENGES:
            return None
        calibration = ClockCalibration(offset, uncertainty, now_ns,
                                       min(MAX_NS, now_ns + self.invitation_ttl_ns))
        token = secrets.token_urlsafe(32)
        token_digest = hashlib.sha256(token.encode('ascii')).digest()
        if token_digest in self._token_digests or token_digest == challenge_digest:
            return None
        session = self._factory()
        try:
            epoch = session.begin(token, now_ns=now_ns, camera=camera, imu=imu,
                                  calibration=calibration)
        except (TypeError, ValueError):
            return None
        if self._session is not None:
            self._session.revoke()
        self._tombstones.add(challenge_digest)
        self._token_digests.add(token_digest)
        self._invitation = self._challenge_digest = None
        self._session = session
        self._last_server_ns = now_ns
        return PairingResult(token, epoch, calibration, session)

    complete = accept

    @_serialized
    def expire(self, *, now_ns):
        if not _ns(now_ns):
            raise ValueError('trusted server time required')
        if self._dead:
            return
        if self._last_server_ns is not None and now_ns < self._last_server_ns:
            self._dead = True
            self.revoke(now_ns=self._last_server_ns)
            return
        self._last_server_ns = now_ns
        if self._invitation is not None and now_ns >= self._invitation.expires_ns:
            self._invitation = self._challenge_digest = None
        if self._session is not None:
            status = self._session.status(now_ns=now_ns)
            if not status['active']:
                self._session = None

    @_serialized
    def revoke(self, *, now_ns):
        if not _ns(now_ns):
            raise ValueError('trusted server time required')
        if self._last_server_ns is not None and now_ns < self._last_server_ns:
            self._dead = True
            now_ns = self._last_server_ns
        if self._session is not None:
            self._session.revoke()
        self._session = None
        self._invitation = self._challenge_digest = None
        self._last_server_ns = now_ns

    @property
    @_serialized
    def invitation(self):
        return self._invitation

    @property
    @_serialized
    def session(self):
        return self._session
