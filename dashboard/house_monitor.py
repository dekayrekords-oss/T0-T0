"""Inert health observation/change policy; no collectors, I/O or sends.

Trusted collectors supply same-epoch monotonic timestamps and typed evidence.
An offline reason is a caller assertion, NOT network verification by this module.
No free text, URLs, logs, credentials, battery data or control is accepted.
"""
import re
from types import MappingProxyType

DEFAULT_TARGETS = {'Lion': 'host', 'Toto': 'robot', 'HA': 'home_assistant'}
KINDS = frozenset({'host', 'robot', 'home_assistant', 'service', 'container'})
REASONS = {
    'healthy': frozenset({'native_healthy', 'http_healthy'}),
    'unhealthy': frozenset({'native_unhealthy', 'http_unhealthy', 'service_failed'}),
    'up': frozenset({'running_no_healthcheck', 'reachable_no_healthcheck'}),
    'unknown': frozenset({'unavailable', 'probe_timeout', 'no_healthcheck'}),
    'offline': frozenset({'confirmed_unreachable', 'operator_confirmed_offline'}),
}
MAX_NS = 2**63 - 1
MAX_AGE_NS = 300_000_000_000
COOLDOWN_NS = 900_000_000_000


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= MAX_NS:
        raise ValueError('invalid monotonic time')
    return value


class HouseholdMonitor:
    """Bounded latest-only RAM, single trusted coordinator, no background work.

    Fresh failures can propose a notice; recovery only after a failure proposal.
    Quiet/cooldown retain the current edge; unchanged state never repeats. A
    proposal is not delivery evidence. Rollback permanently revokes this epoch;
    the coordinator must create a new instance, not replay old observations.
    """
    def __init__(self, targets=None, *, max_age_ns=MAX_AGE_NS, cooldown_ns=COOLDOWN_NS):
        targets = DEFAULT_TARGETS if targets is None else targets
        if type(targets) is not dict or not 1 <= len(targets) <= 128:
            raise ValueError('invalid target allowlist')
        for name, kind in targets.items():
            if (type(name) is not str or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', name) is None
                    or type(kind) is not str or kind not in KINDS):
                raise ValueError('invalid target allowlist')
        self.targets = MappingProxyType(dict(targets))
        self.max_age_ns = _integer(max_age_ns, 1)
        self.cooldown_ns = _integer(cooldown_ns)
        self._latest, self._announced, self._last_notice_ns = {}, {}, {}
        self._last_now = None
        self._revoked = False

    def _tick(self, now_ns):
        _integer(now_ns)
        if self._revoked:
            raise RuntimeError('monitor epoch revoked')
        if self._last_now is not None and now_ns < self._last_now:
            self._latest.clear(); self._announced.clear(); self._last_notice_ns.clear()
            self._revoked = True
            raise RuntimeError('clock rollback; monitor epoch revoked')
        self._last_now = now_ns

    def _name(self, name):
        if type(name) is not str or name not in self.targets:
            raise ValueError('target not allowlisted')

    def observe(self, value, now_ns):
        self._tick(now_ns)
        if type(value) is not dict or set(value) != {'name', 'status', 'observed_ns', 'reason'}:
            raise ValueError('invalid observation schema')
        name, status, observed, reason = (value[k] for k in ('name', 'status', 'observed_ns', 'reason'))
        self._name(name)
        if (type(status) is not str or status not in REASONS or
                type(reason) is not str or reason not in REASONS[status]):
            raise ValueError('invalid status evidence')
        _integer(observed)
        if observed > now_ns:
            raise ValueError('future observation')
        prior = self._latest.get(name)
        if prior is not None and observed <= prior['observed_ns']:
            raise ValueError('replayed observation')
        record = dict(name=name, kind=self.targets[name], native_status=status,
                      observed_ns=observed, reason=reason)
        self._latest[name] = record
        return self._result(record, now_ns)

    def _result(self, record, now_ns):
        age = now_ns - record['observed_ns']
        fresh = age <= self.max_age_ns
        return MappingProxyType(dict(record, fresh=fresh, age_ns=age,
                                     status=record['native_status'] if fresh else 'unknown'))

    def snapshot(self, now_ns):
        self._tick(now_ns)
        return MappingProxyType({name: self._result(record, now_ns) for name, record in self._latest.items()})

    def proposed_notice(self, name, now_ns, *, quiet=False):
        self._tick(now_ns)
        self._name(name)
        if type(quiet) is not bool:
            raise ValueError('quiet must be boolean')
        result = self.snapshot(now_ns).get(name)
        if result is None or not result['fresh'] or result['status'] == 'unknown':
            return None
        status = result['status']
        previous = self._announced.get(name)
        if status == previous or previous is None and status in {'healthy', 'up'}:
            return None
        last = self._last_notice_ns.get(name)
        if quiet or last is not None and now_ns - last < self.cooldown_ns:
            return None
        self._announced[name], self._last_notice_ns[name] = status, now_ns
        return MappingProxyType(dict(kind='proposed_notice', name=name, status=status,
            previous_status=previous, reason=result['reason'], observed_ns=result['observed_ns'],
            proposed_ns=now_ns, send=False))
