"""Bounded, passive companion awareness for Toto's reply runtime.

Observations are short-lived data. This module never dispatches motion, audio,
or network actions. A caller may use the returned suggestion to shape a reply
or a UI hint, while the reflex signal stays deterministic and cheap.
"""
from collections import deque
import json
import math
import time
from pathlib import Path


class CompanionAwareness:
    def __init__(self, *, clock=None, ttl_seconds=8.0, max_observations=32,
                 summary_path=None):
        self.clock = clock or time.monotonic
        self.ttl_seconds = float(ttl_seconds)
        if not 0 < self.ttl_seconds <= 60 or not 1 <= int(max_observations) <= 32:
            raise ValueError('Invalid observation bounds')
        self.observations = deque(maxlen=int(max_observations))
        self.summary_path = Path(summary_path) if summary_path else None

    def observe(self, kind, value, *, now=None, confidence=1.0):
        if not isinstance(kind, str) or not 1 <= len(kind) <= 40:
            raise ValueError('Invalid observation kind')
        if type(value) not in (bool, int, float) or not math.isfinite(value):
            raise ValueError('Observation must be scalar')
        confidence = float(confidence)
        if not 0.0 <= confidence <= 1.0:
            raise ValueError('Invalid observation confidence')
        stamp = self.clock() if now is None else float(now)
        if not math.isfinite(stamp) or (self.observations and stamp < self.observations[-1]['at']):
            raise ValueError('Invalid observation time')
        self.observations.append({'kind': kind, 'value': value,
                                  'confidence': confidence, 'at': stamp})

    def _fresh(self, now=None):
        now = self.clock() if now is None else float(now)
        if not math.isfinite(now) or (self.observations and self.observations[-1]['at'] > now):
            self.observations.clear()
        while self.observations and now - self.observations[0]['at'] >= self.ttl_seconds:
            self.observations.popleft()
        return list(self.observations), now

    def snapshot(self, *, now=None):
        observations, now = self._fresh(now)
        return {'fresh': observations, 'count': len(observations),
                'expires_in': min((self.ttl_seconds - (now - x['at']) for x in observations),
                                  default=0.0)}

    def suggestion(self, *, state='idle', battery_percent=None, quiet=False, now=None):
        fresh, _ = self._fresh(now)
        if quiet or state in {'sleep', 'quiet'}:
            action, reason = 'quiet_company', 'quiet mode is active'
        elif type(battery_percent) in (int, float) and 0 <= battery_percent <= 25:
            action, reason = 'recharge', 'battery is low'
        elif state in {'busy', 'working', 'speaking'}:
            action, reason = 'stay_present', 'the companion is busy'
        elif any(x['value'] is True and x['confidence'] >= .7 for x in
                 {x['kind']: x for x in fresh if x['kind'] in {'person_near', 'voice_detected', 'recent_exchange'}}.values()):
            action, reason = 'social', 'a recent high-confidence interaction cue is present'
        else:
            action, reason = 'observe', 'no actionable cue is fresh'
        return {'action': action, 'reason': reason, 'fresh_count': len(fresh),
                'motion_enabled': False, 'audio_enabled': False}

    def save_summary(self, *, state='idle', battery_percent=None, quiet=False, now=None):
        """Persist only a coarse approved summary when explicitly configured."""
        if self.summary_path is None:
            return False
        summary = {'action': self.suggestion(state=state, battery_percent=battery_percent,
                                             quiet=quiet, now=now)['action'],
                   'saved_at': time.time()}
        self.summary_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.summary_path.with_suffix('.tmp')
        temp.write_text(json.dumps(summary) + '\n', encoding='utf-8')
        temp.replace(self.summary_path)
        return True


def turn_cue(context, character):
    """Use only already-approved state. The prediction is for simulated character
    energy given no further events, using Character's existing decay law."""
    context = context if isinstance(context, dict) else {}
    body = context.get('body')
    battery = body.get('battery') if isinstance(body, dict) else None
    percent = None
    if isinstance(battery, dict) and battery.get('fresh') is True:
        value = battery.get('reported_percent')
        if type(value) in (int, float) and 0 <= value <= 100:
            percent = value
    awareness = CompanionAwareness()
    for key in ('person_near', 'voice_detected'):
        if context.get(key) is True:
            awareness.observe(key, True)
    last = character.get('last_shared') or {}
    age = last.get('age_s')
    kind = last.get('kind')
    if type(age) in (float, int) and 0 <= age < awareness.ttl_seconds and kind in ('greeting','replied','look','appreciation'):
        awareness.observe('recent_exchange', True)
    quiet = context.get('quiet') is True or context.get('sleeping') is True or kind == 'settle'
    cue = awareness.suggestion(quiet=quiet, battery_percent=percent,
                              state='busy' if context.get('busy') is True else 'idle')
    dims = character.get('dimensions') or {}
    energy = dims.get('energy')
    if type(energy) in (int, float) and 0 <= energy <= 1:
        from character import BASE, decay_value
        future = decay_value(energy, BASE['energy'], 60.)
        cue['simulated_energy_in_60s_if_idle'] = round(future, 3)
        if cue['action'] == 'observe' and future < .18:
            cue.update(action='quiet_company', reason='simulated energy is settling')
    return cue
