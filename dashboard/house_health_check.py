"""One-shot read-only health check. No watcher, delivery or service changes."""
import argparse
import json
import time

from house_ha import HomeAssistantProbe, configuration
from house_health_context import HealthContext
from house_monitor import HouseholdMonitor, MAX_NS
from house_native import NativeHealthCollector


def collect_once(services, containers, *, include_ha=False, clock=time.monotonic_ns,
                 native_factory=NativeHealthCollector, ha_factory=HomeAssistantProbe,
                 ha_config=configuration):
    """Build one in-process snapshot. Never ingest/retimestamp remote JSON.

    Configured targets beyond the ten-second admission budget remain unknown;
    an admitted native/API probe has its own two-second I/O budget. No battery,
    filesystem-content, Docker environment/mount/log or household control
    access. Native metadata checks cover only the fixed internal empty-Docker-
    config route and its root-owned ancestors, never arbitrary paths.
    """
    if (type(include_ha) is not bool or type(services) is not dict or
            type(containers) is not dict):
        raise ValueError('invalid configuration')
    targets = dict.fromkeys(services, 'service')
    targets.update(dict.fromkeys(containers, 'container'))
    if include_ha:
        if 'HA' in targets:
            raise ValueError('duplicate target')
        targets['HA'] = 'home_assistant'
    if not targets:
        now = clock()
        if type(now) is not int or not 0 <= now <= MAX_NS:
            raise ValueError('invalid clock')
        return {'version':1, 'read_only':True, 'sampled_ns':now, 'targets':{}}
    monitor = HouseholdMonitor(targets)
    context = HealthContext(monitor)
    native = native_factory(services, containers, clock=clock) if services or containers else None
    start = clock()
    # Establish a valid clock before admitting any credential or native I/O.
    monitor.snapshot(start)
    for name in targets:
        now = clock()
        monitor.snapshot(now)
        if now-start >= 10_000_000_000:
            break
        if name == 'HA' and include_ha:
            value = ha_factory(ha_config(), clock=clock).probe()
        else:
            value = native.probe(name)
        context.observe(value, clock())
    return context.snapshot(clock())


def _mapping(values):
    result = {}
    for value in values:
        name, separator, target = value.partition('=')
        if not separator or name in result:
            raise ValueError('invalid target')
        result[name] = target
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service', action='append', default=[], metavar='LABEL=UNIT.service')
    parser.add_argument('--container', action='append', default=[], metavar='LABEL=FULL_CONTAINER_ID')
    parser.add_argument('--home-assistant', action='store_true')
    args = parser.parse_args(argv)
    try:
        value = collect_once(_mapping(args.service), _mapping(args.container), include_ha=args.home_assistant)
    except Exception:
        raise SystemExit('Health check unavailable; no control operation was performed.') from None
    print(json.dumps(value, allow_nan=False, separators=(',', ':')))


if __name__ == '__main__': main()
