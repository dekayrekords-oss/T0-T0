"""Bounded process-local dialogue, not identity, durable memory or action proof.

Only the dashboard owns this store. A caller must commit the *final guarded*
reply, never raw model output. Session IDs are bearer locators behind existing
HTTP authentication; they neither identify a person nor attest to external facts.
No disk, network, background thread or automatic recovery of expired sessions.
"""
import base64
from dataclasses import dataclass
import math
import re
import secrets
import threading
import time


class SessionConflict(RuntimeError):
    """Unknown/expired session, capacity or overlapping turn; no retry queued."""


class SessionUnavailable(RuntimeError):
    """The RAM ledger cannot safely establish its clock or allocate a token."""


def checked_session_id(value):
    if type(value) is not str or re.fullmatch(r'[A-Za-z0-9_-]{43}', value) is None:
        raise ValueError('Invalid conversation session')
    return value


@dataclass(frozen=True, eq=False, repr=False)
class Lease:
    session_id: str
    _exchanges: tuple
    _implicit: bool = False

    @property
    def history(self):
        return [dict(role=role, content=text)
                for user, assistant in self._exchanges
                for role, text in (('user', user), ('assistant', assistant))]

    def __repr__(self):
        return '<ConversationLease>'


@dataclass(repr=False)
class _Entry:
    last: float
    exchanges: tuple = ()
    lease: object = None


class ConversationLedger:
    def __init__(self, *, clock=time.monotonic, random_bytes=secrets.token_bytes,
                 max_sessions=32, ttl=900.0, max_turns=10, max_chars=16000,
                 max_user=1500, max_assistant=6000):
        bounds = ((max_sessions, 1, 128), (max_turns, 2, 20),
                  (max_chars, 2, 32768), (max_user, 1, 1500),
                  (max_assistant, 1, 6000))
        if any(type(n) is not int or not lo <= n <= hi for n, lo, hi in bounds):
            raise ValueError('Invalid conversation bounds')
        if (max_turns % 2 or type(ttl) not in (int, float) or
                not 0 < ttl <= 3600 or not math.isfinite(ttl) or
                not callable(clock) or not callable(random_bytes)):
            raise ValueError('Invalid conversation configuration')
        self._clock, self._random = clock, random_bytes
        self._capacity, self._ttl = max_sessions, ttl
        self._pairs, self._chars = max_turns // 2, max_chars
        self._user, self._assistant = max_user, max_assistant
        self._sessions = {}
        self._last = None
        self._fault = False
        self._counter = 0
        self._lock = threading.Lock()

    def _now(self):
        if self._fault:
            raise SessionUnavailable('Conversation clock unavailable')
        try:
            now = self._clock()
            if (type(now) not in (int, float) or not math.isfinite(now) or now < 0 or
                    (self._last is not None and now < self._last)):
                raise ValueError()
        except Exception:
            self._fault = True
            self._sessions.clear()
            raise SessionUnavailable('Conversation clock unavailable') from None
        self._last = now
        for sid, entry in list(self._sessions.items()):
            # Stalled inference is not a lease renewal mechanism. Expiration
            # prevents a commit but cannot cancel the model's computation.
            if now - entry.last >= self._ttl:
                del self._sessions[sid]
        return now

    def _create(self, now):
        if len(self._sessions) >= self._capacity:
            raise SessionConflict('Conversation capacity reached')
        if self._counter >= 2 ** 64:
            raise SessionUnavailable('Conversation token unavailable')
        try:
            entropy = self._random(24)
            if type(entropy) is not bytes or len(entropy) != 24:
                raise ValueError()
        except Exception:
            raise SessionUnavailable('Conversation token unavailable') from None
        # 192 random bits plus a bounded counter: no collision loop or
        # unbounded historical-token set, even with repeated injected entropy.
        sid = base64.urlsafe_b64encode(entropy + self._counter.to_bytes(8, 'big')).decode().rstrip('=')
        self._counter += 1
        self._sessions[sid] = _Entry(now)
        return sid

    def create(self):
        """Allocate before dispatch so Clear can revoke even a first live turn."""
        with self._lock:
            return self._create(self._now())

    def begin(self, session_id=None):
        if session_id is not None:
            checked_session_id(session_id)
        with self._lock:
            now = self._now()
            implicit = session_id is None
            sid = self._create(now) if implicit else session_id
            entry = self._sessions.get(sid)
            if entry is None:
                raise SessionConflict('Conversation expired or unavailable; start a new session')
            if entry.lease is not None:
                raise SessionConflict('Conversation turn already active')
            lease = Lease(sid, entry.exchanges, implicit)
            entry.lease, entry.last = lease, now
            return lease

    def _entry(self, lease):
        if type(lease) is not Lease:
            raise ValueError('Invalid conversation lease')
        entry = self._sessions.get(lease.session_id)
        if entry is None or entry.lease is not lease:
            raise SessionConflict('Conversation lease expired or revoked')
        return entry

    @staticmethod
    def _text(value, limit):
        if (type(value) is not str or not value.strip() or len(value) > limit or
                any(ord(c) < 32 and c not in '\n\t' for c in value)):
            raise ValueError('Invalid conversation text')

    def commit(self, lease, user_text, assistant_text):
        self._text(user_text, self._user)
        self._text(assistant_text, self._assistant)
        if len(user_text) + len(assistant_text) > self._chars:
            raise ValueError('Conversation exchange exceeds budget')
        with self._lock:
            now = self._now()
            entry = self._entry(lease)
            history = entry.exchanges + ((user_text, assistant_text),)
            while len(history) > self._pairs or sum(len(u) + len(a) for u, a in history) > self._chars:
                history = history[1:]
            entry.exchanges, entry.last, entry.lease = history, now, None

    def abort(self, lease):
        """Discard a pending turn; repeated/revoked cleanup is harmless."""
        with self._lock:
            self._now()
            if type(lease) is not Lease:
                raise ValueError('Invalid conversation lease')
            entry = self._sessions.get(lease.session_id)
            if entry is None or entry.lease is not lease:
                return False
            if lease._implicit and not entry.exchanges:
                del self._sessions[lease.session_id]
            else:
                entry.lease = None
            return True

    def revoke(self, session_id):
        checked_session_id(session_id)
        with self._lock:
            self._now()
            return self._sessions.pop(session_id, None) is not None
