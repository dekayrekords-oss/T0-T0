"""Same-process health presentation; no collector I/O, model call or delivery."""
import re
import time
from threading import RLock

from house_monitor import HouseholdMonitor, MAX_AGE_NS, MAX_NS, REASONS, KINDS

_FIELDS = {'kind', 'status', 'reason', 'fresh', 'age_ns', 'observed_ns'}
_UNKNOWN = ('I don’t have a current server-health report in this chat. Running containers alone '
            'do not prove health; check their healthchecks and the service’s response.')


def _integer(value):
    return type(value) is int and 0 <= value <= MAX_NS


class HealthContext:
    """Latest bounded RAM in this process's monotonic epoch, never a file inbox."""
    def __init__(self, monitor=None):
        if monitor is not None and type(monitor) is not HouseholdMonitor:
            raise ValueError('trusted local monitor required')
        self._monitor = monitor if monitor is not None else HouseholdMonitor()
        self._lock = RLock()
        self._invalid = False

    @staticmethod
    def _unavailable():
        return {'version': 1, 'read_only': True, 'sampled_ns': None, 'targets': {}}

    def invalidate(self):
        """Permanently discard this RAM epoch; never revive cached health."""
        with self._lock:
            self._invalid = True
            self._monitor = None

    def observe_current(self, value, *, clock=time.monotonic_ns):
        """Trusted same-process ingestion; clock read is INSIDE the shared lock."""
        with self._lock:
            if self._invalid:
                raise RuntimeError('health context revoked')
            try:
                now = clock()
            except Exception:
                self.invalidate()
                raise RuntimeError('health clock unavailable') from None
            if not _integer(now):
                self.invalidate()
                raise RuntimeError('health clock unavailable')
            return self.observe(value, now)

    def current(self, *, clock=time.monotonic_ns):
        """Read clock under lock so concurrent readers cannot fake rollback."""
        with self._lock:
            if self._invalid:
                return self._unavailable()
            try:
                return self.snapshot(clock())
            except Exception:
                self.invalidate()
                return self._unavailable()

    def observe(self, value, now_ns):
        with self._lock:
            if self._invalid:
                raise RuntimeError('health context revoked')
            return dict(self._monitor.observe(value, now_ns))

    def snapshot(self, now_ns):
        with self._lock:
            if self._invalid:
                return self._unavailable()
            try:
                rows = self._monitor.snapshot(now_ns)
            except (ValueError, RuntimeError):
                self.invalidate()
                return self._unavailable()
            targets = {}
            for name, kind in self._monitor.targets.items():
                row = rows.get(name)
                targets[name] = dict(kind=kind, status=row['status'] if row else 'unknown',
                    reason=row['reason'] if row and row['fresh'] else 'unavailable',
                    fresh=row['fresh'] if row else False,
                    age_ns=row['age_ns'] if row else None,
                    observed_ns=row['observed_ns'] if row else None)
            return {'version': 1, 'read_only': True, 'sampled_ns': now_ns, 'targets': targets}


def validate(envelope):
    """Reject the WHOLE malformed envelope. Never insert raw provider text."""
    if (type(envelope) is not dict or
            set(envelope) != {'version', 'read_only', 'sampled_ns', 'targets'} or
            type(envelope['version']) is not int or envelope['version'] != 1 or
            envelope['read_only'] is not True or not _integer(envelope['sampled_ns']) or
            type(envelope['targets']) is not dict or len(envelope['targets']) > 128):
        return None
    for name, row in envelope['targets'].items():
        if (type(name) is not str or
                re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', name) is None or
                type(row) is not dict or set(row) != _FIELDS or
                type(row['kind']) is not str or row['kind'] not in KINDS or
                type(row['status']) is not str or row['status'] not in REASONS or
                type(row['reason']) is not str or row['reason'] not in REASONS[row['status']] or
                type(row['fresh']) is not bool):
            return None
        age, observed = row['age_ns'], row['observed_ns']
        if age is None or observed is None:
            if not (age is None and observed is None and row['status'] == 'unknown' and
                    row['reason'] == 'unavailable' and row['fresh'] is False):
                return None
        elif (not _integer(age) or not _integer(observed) or
                observed > envelope['sampled_ns'] or age != envelope['sampled_ns']-observed or
                row['fresh'] != (age <= MAX_AGE_NS) or
                not row['fresh'] and row['status'] != 'unknown'):
            return None
    return envelope['targets']


def health_reply(text, envelope):
    """Narrow direct health questions only. Endpoint facts never become control."""
    if type(text) is not str:
        return None
    lower = text.lower().replace('’', "'").strip()
    if (re.search(r'\b(?:if|code|html|function|story|fiction|syntax|example)\b', lower) or
            re.match(r'(?:is|are|what is|what\x27s|how is|how\x27s|check|report|show|status)\b', lower) is None or
            re.search(r'\b(?:health|healthy|unhealthy|online|offline|working|up)\b', lower) is None):
        return None
    targets = validate(envelope)
    known_names = targets or {}
    named = [name for name, row in known_names.items()
             if re.search(r'\b'+re.escape(name.lower())+r'\b', lower) or
             row['kind'] == 'home_assistant' and re.search(r'\bhome assistant\b', lower)]
    if (not named and re.search(
            r'\b(?:servers?|services?|containers?|home assistant|hosts?|lion|toto|ha)\b', lower) is None):
        return None
    if targets is None or not targets:
        return dict(reply=_UNKNOWN, response_source='grounded_status')
    if not named and re.search(r'\b(?:toto|lion|home assistant|ha)\b', lower):
        # Unrelated healthy services must not answer a named unobserved host/API.
        return dict(reply=_UNKNOWN, response_source='grounded_status')
    wants_all = re.search(r'\b(?:all|every|any)\b', lower) is not None
    if named and not wants_all:
        parts = []
        for name in named[:8]:
            row = targets[name]
            status = row['status']
            if status == 'unknown' or not row['fresh']:
                parts.append(name+': current health unknown.')
            elif row['kind'] == 'home_assistant':
                parts.append(name+(': API responding; integration health is not established.'
                                   if status in ('up', 'healthy') else
                                   ': API reported an error; integration and host health are not established.'))
            elif status == 'up':
                parts.append(name+': running, but health is not established.')
            elif status == 'healthy':
                parts.append(name+': its healthcheck reports healthy.')
            elif status == 'unhealthy':
                parts.append(name+': the monitored service or native check reports a failure.')
            else:
                parts.append(name+': explicitly confirmed offline; this is not a timeout inference.')
        if len(named) > 8:
            parts.append('Additional named targets are omitted from this bounded reply.')
        return dict(reply='Monitored targets only. '+' '.join(parts)+
                    ' Unmonitored targets remain unknown.', response_source='house_health')
    if re.search(r'\bcontainers?\b', lower):
        selected = [row for row in targets.values() if row['kind'] == 'container']
    elif re.search(r'\bhome assistant\b', lower):
        selected = [row for row in targets.values() if row['kind'] == 'home_assistant']
    else:
        selected = list(targets.values())
    statuses = [('up' if row['kind'] == 'home_assistant' and row['status'] == 'healthy'
                 else row['status']) for row in selected]
    counts = {status: statuses.count(status)
              for status in ('healthy', 'up', 'unhealthy', 'offline', 'unknown')}
    return dict(reply=('Monitored targets only: '+str(len(selected))+' configured; '+
                str(counts['healthy'])+' check-reported healthy, '+str(counts['up'])+
                ' running without established health, '+str(counts['unhealthy'])+
                ' reporting failure, '+str(counts['offline'])+' explicitly offline, '+
                str(counts['unknown'])+' unknown. Unmonitored targets and whole-home health remain unknown.'),
                response_source='house_health')
