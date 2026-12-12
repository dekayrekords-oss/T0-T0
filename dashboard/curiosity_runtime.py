"""In-process, RAM-only runtime for strictly opt-in curiosity prompts."""
import math
import secrets
import threading
import time

try:
    from .curiosity_policy import CuriosityPolicy
except ImportError:  # direct execution from dashboard/
    from curiosity_policy import CuriosityPolicy


class CuriosityConflict(Exception):
    pass


class CuriosityRuntime:
    MAX_LIFETIME = 2 * 60 * 60
    PRESENCE_TTL = 60

    def __init__(self, *, clock=time.monotonic, busy=lambda: False,
                 token_factory=secrets.token_urlsafe):
        if not callable(clock) or not callable(busy) or not callable(token_factory):
            raise TypeError("clock, busy, and token_factory must be callable")
        self._clock = clock; self._busy = busy; self._token_factory = token_factory
        self._lock = threading.RLock(); self._disabled = False; self._last_clock = None
        self._session = self._started = self._presence = self._proposal = None
        self._seq = 0; self._quiet = True; self._sleeping = True
        self._read_clock()
        self._policy = CuriosityPolicy(lambda: self._last_clock, consent=False)
        self._last_policy_gate = None

    def _read_clock(self):
        if self._disabled: raise CuriosityConflict("runtime disabled")
        try: value = self._clock()
        except Exception as exc:
            self._disabled = True; self._revoke(); raise CuriosityConflict("clock fault") from exc
        try:
            numeric = type(value) in (int, float) and math.isfinite(value)
            value = float(value) if numeric else None
        except (TypeError, ValueError, OverflowError):
            numeric = False
        if not numeric:
            self._disabled = True; self._revoke(); raise CuriosityConflict("clock fault")
        if self._last_clock is not None and value < self._last_clock:
            self._disabled = True; self._revoke(); raise CuriosityConflict("clock rollback")
        self._last_clock = value; return value

    def _revoke(self):
        self._session = self._started = self._presence = self._proposal = None
        if hasattr(self, "_policy"):
            self._policy.cancel(); self._policy.consent = False
            self._policy.topics = (); self._policy.topic_opt_in = False

    def _status(self, **extra):
        proposal = dict(self._proposal) if self._proposal else None
        if proposal is not None:
            proposal["lease_seconds"] = max(0.0, proposal.pop("expires") - self._last_clock)
        out = {"session": self._session, "seq": self._seq, "proposal": proposal,
               "execute": False, "motion_enabled": False,
               "presence_fresh": self._presence is not None and self._last_clock-self._presence < self.PRESENCE_TTL}
        if self._started is not None:
            out["session_remaining"] = max(0.0, self.MAX_LIFETIME - ((self._last_clock or 0.0) - self._started))
        if self._presence is not None:
            out["presence_remaining"] = max(0.0, self.PRESENCE_TTL - ((self._last_clock or 0.0) - self._presence))
        out.update(extra); return out

    def start(self, *, quiet, sleeping, topics):
        with self._lock:
            now = self._read_clock()
            if self._session is not None and now - self._started < self.MAX_LIFETIME:
                raise CuriosityConflict("session already active")
            if self._session is not None: self._revoke()
            if not isinstance(quiet, bool) or not isinstance(sleeping, bool): raise TypeError("gates must be boolean")
            clean = CuriosityPolicy._topics(topics)
            try: candidate = self._token_factory()
            except Exception as exc: raise CuriosityConflict("session token fault") from exc
            if (not isinstance(candidate, str) or not candidate or len(candidate) > 128 or
                    any(ord(c) < 33 or ord(c) > 126 for c in candidate)):
                raise CuriosityConflict("invalid session token")
            self._session = candidate
            self._started = now; self._presence = now; self._seq = 0; self._proposal = None
            self._quiet, self._sleeping = quiet, sleeping
            self._policy.topics = clean; self._policy.topic_opt_in = bool(clean); self._policy.consent = True
            try: busy_now = self._busy()
            except Exception as exc: self._disabled = True; self._revoke(); raise CuriosityConflict("busy provider fault") from exc
            if type(busy_now) is not bool: self._disabled = True; self._revoke(); raise CuriosityConflict("busy provider fault")
            self._last_policy_gate = (quiet, sleeping, busy_now)
            self._read_clock()  # Include any provider time in freshness/expiry.
            return self._status()

    def revoke(self):
        """Owner-directed global stop; preserves policy cadence and snooze history."""
        with self._lock:
            self._read_clock()
            self._revoke()
            self._seq = 0
            self._last_policy_gate = None
            return self._status()

    def transact(self, action, *, session, seq, quiet, sleeping, token=None):
        with self._lock:
            now = self._read_clock()
            if self._session is not None and now - self._started >= self.MAX_LIFETIME:
                self._revoke(); raise CuriosityConflict('session expired')
            if (type(session) is not str or not 0 < len(session) <= 128 or self._session is None
                    or session != self._session or type(seq) is not int or not 1 <= seq <= 1000000
                    or seq != self._seq + 1):
                raise CuriosityConflict("invalid session or sequence")
            if action not in ("pulse", "poll", "accept", "dismiss", "stop", "cancel"): raise ValueError("unknown action")
            if action in ('accept', 'dismiss') and (type(token) is not str or not 0 < len(token) <= 128):
                raise ValueError('bounded offer token required')
            if now - self._started >= self.MAX_LIFETIME:
                self._revoke(); raise CuriosityConflict("session expired")
            if not isinstance(quiet, bool) or not isinstance(sleeping, bool): raise TypeError("gates must be boolean")
            self._seq = seq; self._quiet, self._sleeping = quiet, sleeping
            if action == "stop": self._revoke(); self._last_policy_gate = None; return self._status()
            if action == "pulse": self._presence = now
            try: busy = self._busy()
            except Exception as exc: self._disabled = True; self._revoke(); raise CuriosityConflict("busy provider fault") from exc
            if type(busy) is not bool: self._disabled = True; self._revoke(); raise CuriosityConflict("busy provider fault")
            now = self._read_clock()
            if now - self._started >= self.MAX_LIFETIME:
                self._revoke(); raise CuriosityConflict('session expired')
            fresh = self._presence is not None and now - self._presence < self.PRESENCE_TTL
            gates = quiet is False and sleeping is False and busy is False and fresh
            gate_state = (quiet, sleeping, busy)
            if self._last_policy_gate is not None and gate_state != self._last_policy_gate:
                self._proposal = None; self._policy.cancel()
            self._last_policy_gate = gate_state
            if self._proposal is not None and now >= self._proposal['expires']:
                self._proposal = None; self._policy.cancel()
            if action == 'cancel':
                self._proposal = None; self._policy.cancel()
            if not gates: self._proposal = None; self._policy.cancel()
            elif action == "poll":
                if self._proposal is not None and now >= self._proposal["expires"]: self._proposal = None; self._policy.cancel()
                if self._proposal is None:
                    p = self._policy.propose(quiet=quiet, sleeping=sleeping, busy=busy, presence_fresh=fresh, present=True, speaker_known=False)
                    if p: self._proposal = {"question": p["question"], "token": p["token"], "expires": now + 15}
            elif action == "accept":
                if not gates or self._proposal is None or token != self._proposal["token"] or now >= self._proposal["expires"]:
                    self._proposal = None; self._policy.cancel()
                else:
                    question = self._proposal["question"]; self._proposal = None
                    accepted = self._policy.accept(token)
                    if accepted is not None:
                        return self._status(accepted_question=question)
            elif action == "dismiss":
                if self._proposal is not None and token == self._proposal["token"]:
                    self._proposal = None; self._policy.dismiss()
                else:
                    self._proposal = None; self._policy.cancel()
            return self._status()
