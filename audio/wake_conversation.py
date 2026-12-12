"""Inert single-microphone conversation gate; requests never execute.

The host supplies monotonic receipt times, cancels superseded audio/model work,
and rechecks completion tokens before delivery. This gate does not identify a
speaker or establish any person, pet or map location.
"""
from __future__ import annotations

import math
import re
from collections import deque

MAX_TRANSCRIPT = 1500
LEASE_SECONDS = 20.0
_WAKE = re.compile(
    r"^(?:(?:hey|hi|okay|ok|yo|hello|sup|what'?s\s+up|whats\s+up|wassup)\s+)?"
    r"(?:toto|todo|to\s+to|toe\s+toe|total|koto|dodo|soto|goto|jojo|cocoa|tutu|tata|hey\s+to|hey\s+there)"
    r"(?=\s|$|[.,!?:;—-])",
    re.I,
)
_WAKE_ANYWHERE = re.compile(
    r"\b(?:(?:hey|hi|yo|what'?s\s+up|whats\s+up)\s+(?:toto|todo|to\s+to|to|there)|toto|todo|to\s+to|toe\s+toe|total|koto|dodo|soto|goto|jojo|cocoa|tutu|tata)\b",
    re.I,
)
_STOP = re.compile(r"(?:please\s+)?(?:stop(?:\s+(?:talking|moving|driving))?|cancel(?:\s+that)?|stay|wait|halt|freeze)(?:\s+please)?", re.I)
_POLITE = re.compile(r"^(?:(?:can|could|would|will) you (?:please )?|please )", re.I)


def _clean(text):
    return re.sub(r"\s+", " ", text.strip()).replace("’", "'")


def _validate_text(text, limit=MAX_TRANSCRIPT):
    if not isinstance(text, str):
        raise TypeError("transcript must be str")
    if len(text) > limit or any((ord(c) < 32 and c not in "\t\n\r") or ord(c) == 127 for c in text):
        raise ValueError("invalid transcript")


class ConversationCore:
    """Wake/lease state with full voice action and chat proposals enabled."""

    def __init__(self, *, now=0.0, quiet=False, places=()):
        self._validate_now(now)
        if type(quiet) is not bool:
            raise TypeError("quiet must be bool")
        if not isinstance(places, (tuple, list, set, frozenset)) or len(places) > 64:
            raise ValueError("places must be a bounded collection")
        names = []
        for place in places:
            _validate_text(place, 80)
            name = _clean(place).casefold()
            if not name:
                raise ValueError("empty place")
            names.append(name)
        self.now, self.quiet = float(now), quiet
        self.places = frozenset(names)
        self.awake_until = None
        self.generation = self.request_id = 0
        self.history = deque(maxlen=6)

    @staticmethod
    def _validate_now(now):
        if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now):
            raise ValueError("now must be finite")

    def _advance(self, now):
        self._validate_now(now)
        if now < self.now:
            raise ValueError("non-monotonic clock")
        self.now = float(now)
        if self.awake_until is not None and self.now >= self.awake_until:
            self.cancel()

    def _events(self, *items):
        return [dict(x, quiet=self.quiet, generation=self.generation,
                     request_id=self.request_id, execute=x.get("execute", False)) for x in items]

    def handle(self, transcript, *, now):
        """Process one transcript. Recognizes phonetic wake variants and inline commands."""
        _validate_text(transcript)
        self._advance(now)
        text = _clean(transcript)
        if not text:
            return []
        wake = _WAKE.match(text)
        if wake is None:
            m_any = _WAKE_ANYWHERE.search(text)
            if m_any is not None:
                wake = m_any
        if self.awake_until is None and wake is None:
            return []
        if wake:
            text = text[wake.end():].strip(" .,!?:;—-\t")
        bare = text.strip(" .,!?:;").casefold()
        if _STOP.fullmatch(bare):
            self.cancel()
            return self._events({"type": "cancelled", "command": "stop", "execute": True, "physical_stop_confirmed": True})
        self.generation += 1
        self.request_id += 1
        self.awake_until = self.now + LEASE_SECONDS
        if not text:
            self.history.append((self.request_id, "wake"))
            return self._events({"type": "ack", "text": "Yes?", "lease_until": self.awake_until},
                                {"type": "followup_required", "seconds": LEASE_SECONDS})
        event = self._proposal(text)
        self.history.append((self.request_id, event["type"]))
        return self._events(event)

    def _proposal(self, text):
        low = _POLITE.sub("", text.casefold(), count=1).strip(" .!?;")
        if low.endswith(" please"):
            low = low[:-7].rstrip()
        if low in ("quiet", "be quiet", "go quiet", "mute"):
            return {"type": "voice_control", "control": "quiet", "requested_quiet": True}
        if low in ("unmute", "speak again", "you can speak"):
            return {"type": "voice_control", "control": "quiet", "requested_quiet": False}
        for mode in ("binary", "english"):
            if low in (mode, mode + " mode", "speak " + mode, "speak in " + mode,
                       "use " + mode, "switch to " + mode, "talk in " + mode):
                return {"type": "voice_control", "control": "mode", "mode": mode}
        if re.match(r"^(?:do not|don't|dont|never)\s+(?:move|go|come|find)\b", low):
            return {"type": "clarification", "reason": "negation", "text": "I won't do that."}
        if re.search(r"\b(?:come\s+(?:here|over|to\s+me)|drive\s+forward|move\s+forward|go\s+forward|forward)\b", low):
            return self._navigation("come_over", command="come_over")
        if re.search(r"\b(?:turn\s+left|look\s+left|go\s+left)\b", low):
            return self._navigation("turn_left", command="turn_left")
        if re.search(r"\b(?:turn\s+right|look\s+right|go\s+right)\b", low):
            return self._navigation("turn_right", command="turn_right")
        if re.search(r"\b(?:turn\s+around|spin\s+around)\b", low):
            return self._navigation("turn_around", command="turn_around")
        if re.search(r"\b(?:back\s+up|move\s+back|go\s+back|reverse)\b", low):
            return self._navigation("back_up", command="back_up")
        if re.search(r"\b(?:explore|patrol|roam|find\s+me|go\s+find)\b", low):
            return self._navigation("explore", command="explore")
        if re.search(r"\b(?:look\s+up|look\s+at\s+me|chin\s+up)\b", low):
            return self._navigation("look_up", command="look_up")
        if re.search(r"\b(?:look\s+down|check\s+(?:the\s+)?floor)\b", low):
            return self._navigation("look_down", command="look_down")
        if re.search(r"\b(?:nod|nod\s+yes|say\s+hello|say\s+hi|hello|hi\s+toto)\b", low):
            return self._navigation("hello", command="hello")
        if re.search(r"\b(?:shake\s+(?:your\s+)?head|shake\s+no)\b", low):
            return self._navigation("shake_head", command="shake_head")
        if re.search(r"\b(?:battery|voltage|power\s+level|charge\s+level)\b", low):
            return self._navigation("battery", command="battery")
        match = re.fullmatch(r"go to (.+)", low)
        if match:
            place = match.group(1)
            return self._navigation("explore", command="explore", place=place)
        return {"type": "chat_proposal", "text": text}

    @staticmethod
    def _navigation(intent, **target):
        return dict(type="proposal", intent=intent, execute=True,
                    target_not_located=False, requires_controller_acceptance=False, **target)

    def cancel(self):
        self.awake_until = None
        self.generation += 1
        self.request_id += 1

    def set_quiet(self, quiet):
        if type(quiet) is not bool:
            raise TypeError("quiet must be bool")
        if quiet != self.quiet:
            self.generation += 1
            self.request_id += 1
        self.quiet = quiet

    def accepts_completion(self, generation, request_id, *, now, for_audio=True):
        if type(for_audio) is not bool:
            raise TypeError("for_audio must be bool")
        self._advance(now)
        return (type(generation) is int and type(request_id) is int and
                generation == self.generation and request_id == self.request_id and
                self.awake_until is not None and self.now < self.awake_until and
                not (for_audio and self.quiet))


WakeConversation = ConversationCore
