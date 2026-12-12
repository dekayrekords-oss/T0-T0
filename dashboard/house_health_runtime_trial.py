"""Explicit isolated recurring health trial, never a live service installer.

Reads only allowlisted native service metadata. No HA, Docker discovery,
robot I/O, inference, audio, configuration writes or service restarts.
"""
import argparse
import json
import threading
import time

from house_health_context import health_reply
from house_health_loop import HouseHealthLoop


def run(services, *, timeout_seconds=72, loop_factory=HouseHealthLoop,
        clock=time.monotonic, wait=None):
    if type(timeout_seconds) is not int or not 35 <= timeout_seconds <= 90:
        raise ValueError('invalid trial deadline')
    if type(services) is not dict or not 1 <= len(services) <= 8:
        raise ValueError('explicit bounded services required')
    loop = loop_factory(services, {}, interval_seconds=30, include_ha=False)
    pause = threading.Event().wait if wait is None else wait
    started = clock()
    if type(started) not in (int, float) or not 0 <= started < float('inf'):
        raise RuntimeError('invalid trial clock')
    first = None
    result = None
    previous = started
    try:
        loop.start()
        while True:
            now = clock()
            if (type(now) not in (int, float) or not previous <= now < float('inf')
                    or now-started >= timeout_seconds):
                raise RuntimeError('recurring trial timed out or clock invalid')
            previous = now
            envelope = loop.context.current()
            if loop.terminal or envelope['sampled_ns'] is None:
                raise RuntimeError('health epoch unavailable')
            rows = envelope['targets']
            if (set(rows) == set(services) and
                    all(row['fresh'] and row['status'] == 'up' and
                        row['reason'] == 'running_no_healthcheck' for row in rows.values())):
                observed = {name: row['observed_ns'] for name, row in rows.items()}
                if first is None:
                    first = observed
                elif all(observed[name] > first[name] for name in services):
                    reply = health_reply('Are all services healthy?', envelope)
                    if reply is None or reply['response_source'] != 'house_health':
                        raise RuntimeError('grounded conversation unavailable')
                    result = dict(version=1, read_only=True, native_rounds=2,
                        statuses={name: row['status'] for name, row in rows.items()},
                        observed_ns_advanced=True, response_source=reply['response_source'],
                        reply=reply['reply'], motion_enabled=False)
                    break
            pause(.05)
    finally:
        closed = loop.close()
    if closed is not True or loop.context.current()['sampled_ns'] is not None:
        raise RuntimeError('trial worker did not terminate and revoke')
    result['worker_joined'] = True
    result['context_revoked'] = True
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service', action='append', default=[], metavar='LABEL=UNIT.service')
    args = parser.parse_args(argv)
    services = {}
    for value in args.service:
        name, separator, unit = value.partition('=')
        if not separator or name in services:
            raise SystemExit('Explicit unique service targets required.')
        services[name] = unit
    try:
        report = run(services)
    except Exception:
        raise SystemExit('Isolated recurring health trial did not pass; no service changes performed.') from None
    print(json.dumps(report, allow_nan=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
