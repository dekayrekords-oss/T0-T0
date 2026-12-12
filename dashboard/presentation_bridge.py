"""RAM-only, expression-only receiver with independent source/event ledgers.

Source IDs belong to the relay process; event epochs belong to its publisher.
They are deliberately NOT compared. No external monotonic timestamp is accepted.
"""
from __future__ import annotations

import copy
import math
import re
import secrets
import threading
import time

from reactions.catalog import get_reaction

TICKET_TTL_MS = 1000
FRESHNESS_MS = 500
CATALOG_REVISION = 'toto-reactions-v1'
MAX_SEQ = (1 << 63)-1
_TOKEN = re.compile(r'([0-9a-f]{32}):([1-9][0-9]{0,18})\Z')
_KEYS = {'schema','catalog_revision','event_token','reaction_id','age_ms',
         'remaining_ms','expression_only','motion_enabled'}


class PresentationBridge:
    def __init__(self,clock=time.monotonic,token_factory=secrets.token_hex,
                 history_capacity=4096,source_capacity=64):
        if not callable(clock) or not callable(token_factory):raise ValueError('callables required')
        if type(history_capacity) is not int or history_capacity < 1:raise ValueError('event capacity')
        if type(source_capacity) is not int or source_capacity < 1:raise ValueError('source capacity')
        self._clock,self._factory = clock,token_factory
        self._history_capacity,self._source_capacity = history_capacity,source_capacity
        self._lock = threading.RLock()
        self._last_clock = None
        self._fault = False
        self._owns = False
        self._source = None
        self._source_sequence = 0
        self._sources = set()
        self._source_deadline = 0.
        self._pending = None
        self._last_ticket = None
        self._events = {}
        self._epochs = {}
        self._epoch = None
        self._active = None  # (token, earliest local expiry)

    def _fail(self):
        self._fault = self._owns = True
        self._pending = None
        self._consume()

    def _now(self):
        if self._fault:raise ValueError('bridge unavailable')
        try:
            now = self._clock()
            if (type(now) not in (int,float) or not math.isfinite(now) or now < 0 or
                    (self._last_clock is not None and now < self._last_clock)):
                raise ValueError('clock unavailable')
            self._last_clock = now
            return now
        except Exception:
            self._fail()
            raise ValueError('bridge unavailable')

    @staticmethod
    def _hex(value):
        return type(value) is str and re.fullmatch('[0-9a-f]{32}',value) is not None

    @staticmethod
    def _sequence(value):
        return type(value) is int and 1 <= value <= MAX_SEQ

    def _consume(self):
        if self._active is not None:
            self._events[self._active[0]]['consumed'] = True
            self._active = None

    def _maintain(self,now):
        if self._pending is not None and now >= self._pending[1]+TICKET_TTL_MS/1000:
            self._pending = None
        if self._active is not None and (now >= self._active[1] or now >= self._source_deadline):
            self._consume()

    def begin(self,data):
        with self._lock:
            now = self._now()
            self._maintain(now)
            if (type(data) is not dict or set(data) != {'schema','source_id','sequence'} or
                    type(data['schema']) is not int or data['schema'] != 1 or
                    not self._hex(data['source_id']) or not self._sequence(data['sequence'])):
                raise ValueError('invalid begin')
            source,sequence = data['source_id'],data['sequence']
            if self._source != source:
                if source in self._sources or self._pending is not None or now < self._source_deadline:
                    raise ValueError('source not admitted')
                if len(self._sources) >= self._source_capacity:
                    self._fail()
                    raise ValueError('source capacity')
                self._consume()
                self._source = source
                self._sources.add(source)
                self._source_sequence = 0
            if sequence <= self._source_sequence:raise ValueError('stale update')
            ticket = self._factory(16)
            if not self._hex(ticket) or ticket == self._last_ticket:
                self._fail()
                raise ValueError('ticket unavailable')
            # Only the current ticket can commit. No unbounded ticket history.
            self._source_sequence = sequence
            self._last_ticket = ticket
            self._pending = (ticket,now)
            return dict(schema=1,ticket=ticket,ttl_ms=TICKET_TTL_MS,
                        expression_only=True,motion_enabled=False)

    @staticmethod
    def _validate(value):
        if (type(value) is not dict or set(value) != _KEYS or type(value['schema']) is not int or
                value['schema'] != 1 or value['catalog_revision'] != CATALOG_REVISION or
                value['expression_only'] is not True or value['motion_enabled'] is not False):
            raise ValueError('invalid reaction')
        token = value['event_token']
        match = _TOKEN.fullmatch(token) if type(token) is str else None
        if match is None or int(match[2]) > MAX_SEQ:raise ValueError('invalid event')
        if type(value['reaction_id']) is not str:raise ValueError('invalid id')
        duration = get_reaction(value['reaction_id'])['duration_ms']
        age,left = value['age_ms'],value['remaining_ms']
        if type(age) is not int or type(left) is not int or age < 0 or left <= 0 or age+left != duration:
            raise ValueError('invalid timing')
        return match[1],int(match[2]),duration

    def _accept(self,value,now,transit):
        epoch,sequence,duration = self._validate(value)
        token = value['event_token']
        previous = self._events.get(token)
        if previous is not None:
            old = previous['value']
            if (previous['consumed'] or self._active is None or self._active[0] != token or
                    old['reaction_id'] != value['reaction_id'] or
                    value['age_ms'] < old['age_ms'] or value['remaining_ms'] > old['remaining_ms']):
                raise ValueError('event not current')
        else:
            if (epoch in self._epochs and epoch != self._epoch) or sequence <= self._epochs.get(epoch,0):
                raise ValueError('event not current')
            if len(self._events) >= self._history_capacity:
                self._fail()
                raise ValueError('event capacity')
        left = value['remaining_ms']-transit
        expiry = now+max(0,left)/1000
        if previous is not None:expiry = min(expiry,self._active[1])
        else:
            self._consume()
            self._epochs[epoch] = sequence
            self._epoch = epoch
            self._events[token] = {'value':None,'duration':duration,'consumed':False}
        self._events[token]['value'] = copy.deepcopy(value)
        self._active = (token,expiry)
        if left <= 0 or expiry <= now:self._consume()

    def commit(self,data):
        with self._lock:
            now = self._now()
            self._maintain(now)
            if (type(data) is not dict or set(data) != {'schema','ticket','reaction'} or
                    type(data['schema']) is not int or data['schema'] != 1 or not self._hex(data['ticket'])):
                raise ValueError('invalid commit')
            if self._pending is None or data['ticket'] != self._pending[0]:raise ValueError('stale ticket')
            pending = self._pending
            self._pending = None  # A malformed envelope cannot reuse this ticket.
            transit = math.ceil((now-pending[1])*1000)
            if data['reaction'] is None:self._consume()
            else:self._accept(data['reaction'],now,transit)
            self._owns = True
            self._source_deadline = now+FRESHNESS_MS/1000
            return dict(schema=1,accepted=True,expression_only=True,motion_enabled=False)

    def snapshot(self):
        with self._lock:
            try:now = self._now()
            except ValueError:return True,None
            self._maintain(now)
            if self._active is not None:
                token,expiry = self._active
                remaining = math.floor((expiry-now)*1000)
                if remaining <= 0:self._consume()
                else:
                    item = self._events[token]
                    result = copy.deepcopy(item['value'])
                    result.update(age_ms=item['duration']-remaining,remaining_ms=remaining)
                    return self._owns,result
            return self._owns,None

    def snapshot_for_phone(self):
        """Atomic read used by the phone expression transport.

        Unlike ``snapshot`` this also reports the source freshness budget; the
        read never renews that budget or creates an event; expired events are
        consumed exactly as they are by ``snapshot``.
        """
        with self._lock:
            try: now = self._now()
            except ValueError: return True, None, 0
            self._maintain(now)
            remaining_source = max(0, min(FRESHNESS_MS, math.floor((self._source_deadline-now)*1000)))
            if self._active is None or remaining_source <= 0:
                return self._owns, None, 0
            token, expiry = self._active
            remaining = math.floor((expiry-now)*1000)
            if remaining <= 0:
                self._consume(); return self._owns, None, 0
            item = self._events[token]
            result = copy.deepcopy(item['value'])
            result.update(age_ms=item['duration']-remaining, remaining_ms=remaining)
            return self._owns, result, remaining_source
