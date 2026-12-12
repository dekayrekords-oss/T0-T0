"""Bounded read-only sensor-to-navigation preview; never a drive controller.

Live access is a GET to Toto's certificate-verified localhost dashboard plus
small local health files. No serial, ROS, service, configuration or motor writes.
The snapshot has no calibrated metric-depth/extrinsic contract, so every result
retains motion_authorized=False. A finished preview is not a passed roam test.
"""
import argparse
import base64
import copy
import json
import math
import os
from pathlib import Path
import socket
import ssl
import stat
import time
import urllib.request
import uuid

from obstacle_evidence import assess_sensor_payloads

URL = 'https://127.0.0.1:8443/api/state'
MAX_BYTES = 1024 * 1024
IDENTITIES = {'robot_right': 'E66554A14B174023',
              'robot_left': 'E66554A14B623A23'}
ROOT = Path('/home/robot/robot-data')


def finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (ValueError, OverflowError):
        return False


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field')
        result[key] = value
    return result


def decode_json(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError('Snapshot exceeds size bound')
    return json.loads(raw, object_pairs_hook=unique_fields,
                      parse_constant=lambda _: (_ for _ in ()).throw(
                          ValueError('Nonfinite JSON value')))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Dashboard redirect refused')


def local_password(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError('Regular local credential file required')
        raw = source.read(4097)
    if len(raw) > 4096:
        raise ValueError('Local credential exceeds size bound')
    password = raw.decode('utf-8').strip()
    if not password:
        raise ValueError('Empty local credential')
    return password


def dashboard_getter():
    secrets = ROOT / 'dashboard-secrets'
    context = ssl.create_default_context(cafile=str(secrets / 'cert.pem'))
    password = local_password(secrets / 'password')
    authorization = 'Basic ' + base64.b64encode(('robot:' + password).encode()).decode()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), NoRedirect(),
        urllib.request.HTTPSHandler(context=context))

    def get():
        request = urllib.request.Request(URL, headers={'Authorization': authorization},
                                         method='GET')
        with opener.open(request, timeout=2) as response:
            if response.geturl() != URL or response.status != 200:
                raise ValueError('Unexpected dashboard response')
            return decode_json(response.read(MAX_BYTES + 1))
    return get


def runtime_snapshot():
    def small_json(path):
        with path.open('rb') as source:
            raw = source.read(16385)
        if len(raw) > 16384:
            raise ValueError('Health file exceeds size bound')
        result = decode_json(raw)
        if type(result) is not dict:
            raise ValueError('Health object required')
        return result
    config = small_json(Path('/etc/toto/sensors.json'))
    power = small_json(Path('/run/toto-power/latest.json'))
    return dict(host=socket.gethostname(),
                boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                observed_at=time.time(), power=power,
                motion_enabled=config.get('motion_enabled'),
                firmware_block=Path('/etc/toto/no-firmware-writes').is_file(),
                movement_fault_present=(ROOT / 'movement-fault.json').exists())


def power_evidence(runtime):
    if type(runtime) is not dict:
        return dict(fresh_valid=False, reason='No power sample', battery='M18 electronics')
    power = runtime.get('power')
    if not isinstance(power, dict):
        return dict(fresh_valid=False, reason='No power sample', battery='M18 electronics')
    stamp, now, voltage = power.get('sampled_at'), runtime.get('observed_at'), power.get('voltage_v')
    age = now-stamp if finite(now) and finite(stamp) else None
    valid = (finite(age) and 0 <= age <= .5
             and finite(voltage) and 17.3 < voltage <= 23.5
             and power.get('valid') is True and type(power.get('failures')) is int
             and power['failures'] == 0 and power.get('movement_inhibited') is False
             and power.get('shutdown_requested') is False)
    return dict(battery='M18 electronics', fresh_valid=bool(valid),
                voltage_v=voltage if finite(voltage) else None,
                age_s=age if finite(age) else None,
                reason='Fresh valid M18 sample' if valid else 'Missing, stale, inhibited or out-of-bounds M18 sample')


def age_snapshot(snapshot, delay):
    """Only increase source ages; include full fetch time and rounding margin."""
    if not finite(delay) or not 0 <= delay <= 2.5:
        raise ValueError('Fetch clock/latency invalid')
    if not isinstance(snapshot, dict):
        raise ValueError('Dashboard snapshot must be an object')
    result = copy.deepcopy(snapshot)
    sources = [result.get(k) for k in ('scan', 'rgb', 'depth')]
    tof = result.get('tof')
    if isinstance(tof, list):
        sources.extend(tof)
    for source in sources:
        if isinstance(source, dict):
            age = source.get('age_s')
            # Invalid source ages stay invalid for adapter rejection; never
            # substitute a new observation time or refresh old evidence.
            if finite(age) and age >= 0:
                source['age_s'] = age + delay + .01
    return result


def run_preview(get_snapshot, get_runtime, *, expected_boot, samples=6,
                interval_s=.5, clock=time.monotonic, sleep=time.sleep):
    if (type(samples) is not int or not 1 <= samples <= 20 or
            not finite(interval_s) or not .1 <= interval_s <= 1):
        raise ValueError('Preview sample/time budget invalid')
    if str(uuid.UUID(expected_boot)) != expected_boot:
        raise ValueError('Canonical expected boot UUID required')
    report = dict(mode='READ_ONLY_NAVIGATION_PREVIEW', completed=False,
                  motion_authorized=False, navigation_valid=False,
                  motor_commands_sent=0, serial_opened=False,
                  services_started=False, expected_boot=expected_boot, records=[])
    started = last = clock()
    if not finite(started) or started < 0:
        raise ValueError('Invalid monotonic clock')
    try:
        for index in range(samples):
            before = clock()
            if not finite(before) or before < last or before-started > 30:
                raise ValueError('Preview clock/time budget exceeded')
            runtime_before = get_runtime()
            snapshot = get_snapshot()
            runtime = get_runtime()
            after = clock()
            if not finite(after) or after < before or after-started > 30:
                raise ValueError('Preview clock/time budget exceeded')
            for observed in (runtime_before, runtime):
                if (not isinstance(observed, dict) or observed.get('host') != 'toto-orin'
                        or observed.get('boot') != expected_boot
                        or observed.get('motion_enabled') is not False
                        or observed.get('firmware_block') is not True):
                    raise ValueError('Host/boot or disabled-motion/firmware policy changed')
            evidence = assess_sensor_payloads(
                age_snapshot(snapshot, after-before), expected_boot=expected_boot,
                expected_tof_identities=IDENTITIES)
            if (evidence.get('motion_authorized') is not False
                    or evidence.get('navigation_valid') is not False
                    or evidence.get('geometry_usable') is not False):
                raise ValueError('Evidence-only boundary violated')
            report['records'].append(dict(index=index+1, fetch_seconds=after-before,
                power=power_evidence(runtime),
                historical_fault_present=runtime.get('movement_fault_present') is True,
                map_present=isinstance(snapshot.get('mapping'), dict),
                odometry_present=isinstance(snapshot.get('odometry_preview'), dict),
                evidence=evidence))
            last = after
            if index+1 < samples:
                sleep(interval_s)
        report['completed'] = True
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        # Do not include exception bodies: network errors may contain headers,
        # and filesystem/JSON errors are diagnostic, not authority to drive.
        report['error'] = 'Preview source, identity, timing or policy check failed'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live-read-only', action='store_true', required=True)
    parser.add_argument('--expected-boot', required=True)
    parser.add_argument('--samples', type=int, default=6)
    args = parser.parse_args()
    report = run_preview(dashboard_getter(), runtime_snapshot,
                         expected_boot=args.expected_boot, samples=args.samples)
    print(json.dumps(report, allow_nan=False))
    return 0 if report['completed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
