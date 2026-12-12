"""Pure, fail-closed scheduler for opt-in proactive curiosity prompts."""
import math


class CuriosityPolicy:
    MIN_GAP = 30 * 60
    DISMISS_SNOOZE = 2 * 60 * 60
    LEASE_SECONDS = 15
    MAX_TOPICS = 16
    MAX_TOPIC_LENGTH = 80

    def __init__(self, now, *, topics=(), consent=False, topic_opt_in=False):
        if not callable(now):
            raise TypeError("now must be callable")
        current = now()
        if isinstance(current, bool) or not isinstance(current, (int, float)) or not math.isfinite(current):
            raise ValueError("now must be finite numeric")
        self.now = now
        if type(consent) is not bool:
            raise TypeError('consent must be boolean')
        self.consent = consent
        if type(topic_opt_in) is not bool:
            raise TypeError('topic_opt_in must be boolean')
        self.topic_opt_in = topic_opt_in
        self.topics = self._topics(topics)
        self.last_offer = None
        self.snoozed_until = 0.0
        self._lease = None
        self._token_counter = 0
        self._last_now = float(current)

    @classmethod
    def _topics(cls, topics):
        if not isinstance(topics, (list, tuple)) or len(topics) > cls.MAX_TOPICS:
            raise ValueError("topics must be a list or tuple")
        out = []
        for topic in topics:
            if (not isinstance(topic, str) or not topic.strip() or len(topic) > cls.MAX_TOPIC_LENGTH or
                    any(ord(c) < 32 or ord(c) == 127 for c in topic)):
                raise ValueError("invalid topic")
            clean = topic.strip()
            if clean not in out:
                out.append(clean)
        if len(out) > cls.MAX_TOPICS:
            raise ValueError("too many topics")
        return tuple(out)

    def propose(self, *, quiet, sleeping, busy, presence_fresh, present,
                speaker_known=False, topic=None):
        """Return a bounded proposal, or None. All gates are strict and fail closed."""
        now = self._read_now()
        if now is None or (self.consent is not True or quiet is not False or sleeping is not False or busy is not False
                or presence_fresh is not True or present is not True):
            self._lease = None
            return None
        if (self.last_offer is not None and now - self.last_offer < self.MIN_GAP) or now < self.snoozed_until:
            return None
        topic_allowed = speaker_known is True or self.topic_opt_in is True
        if topic is not None and topic_allowed and topic not in self.topics:
            return None
        # A session topic is supplied and explicitly approved now, not inferred
        # from a stored profile. It does not establish who the speaker is.
        source = (topic or (self.topics[0] if self.topics else None)) if topic_allowed else None
        if source:
            question = "Would you like to explore something about " + source + "?"
        else:
            question = "Would you like to tell me what you would like to explore or learn about?"
        if not topic_allowed:
            question = "Would you like to opt in to a short curiosity question?"
        self.last_offer = now
        self._token_counter += 1
        token = "curiosity-%d" % self._token_counter
        self._lease = (token, now + self.LEASE_SECONDS)
        return {"execute": False, "question": question, "topic_source": source or "user opt-in",
                "token": token, "lease_seconds": self.LEASE_SECONDS}

    def dismiss(self):
        now = self._read_now()
        if now is None:
            return
        self.snoozed_until = now + self.DISMISS_SNOOZE
        self._lease = None

    def cancel(self):
        self._lease = None

    def accept(self, token, *, quiet=False, state_changed=False):
        """Consume a live lease; cancellation, quiet, and state changes invalidate it."""
        now = self._read_now()
        if now is None or self.consent is not True or quiet is not False or state_changed is not False or not isinstance(token, str):
            self._lease = None
            return None
        if self._lease is None or token != self._lease[0] or now >= self._lease[1]:
            self._lease = None
            return None
        self._lease = None
        return {"execute": False, "accepted": True, "token": token}

    def _read_now(self):
        value = self.now()
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            self._lease = None
            return None
        value = float(value)
        if value < self._last_now:
            self._lease = None
            return None
        self._last_now = value
        return value
