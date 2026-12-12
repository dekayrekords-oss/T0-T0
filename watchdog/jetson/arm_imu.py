"""Passive commissioning monitor: receives IMU telemetry, never sends heartbeats."""
from __future__ import annotations
import argparse
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
if __package__:
    from .heartbeat import Client, Health, open_serial, parse_status
else:
    from heartbeat import Client, Health, open_serial, parse_status

STATES = {'IDLE', 'START', 'READY', 'STALE', 'PAUSED', 'FAULT'}
REASONS = {'NONE', 'NACK', 'WHO', 'READ', 'IO', 'STALE', 'CONFIG'}


def parse_imu(payload: str, host_ms=None):
    f = payload.split(' ')
    if len(f) != 10 or f[0] != 'TSI1' or f[1] not in STATES or f[8] not in REASONS:
        return None
    if not all(re.fullmatch(r'[0-9A-F]{2}', x) for x in f[2:4]):
        return None
    if not all(re.fullmatch(r'[0-9]{1,10}', x) for x in f[4:8]):
        return None
    seq, sample, age, errors = map(int, f[4:8])
    if max(seq, sample, age, errors) > 0xFFFFFFFF or not re.fullmatch(r'[0-9A-F]{24}', f[9]):
        return None
    if f[1] == 'READY' and (f[2] not in {'6A', '6B'} or f[3] != '6C'):
        return None
    raw = bytes.fromhex(f[9])
    values = [int.from_bytes(raw[i:i+2], 'little', signed=True) for i in range(0, 12, 2)]
    return {'state': f[1], 'address': f[2], 'who': f[3], 'sequence': seq, 'sample_ms': sample,
            'age_ms': age, 'errors': errors, 'reason': f[8], 'raw': f[9],
            'raw_gyro': values[:3], 'raw_accel': values[3:],
            'gyro_rad_s': [v*.00875*math.pi/180 for v in values[:3]],
            'accel_m_s2': [v*.000061*9.80665 for v in values[3:]],
            'frame': 'arm sensor axes; robot mounting alignment unverified',
            'calibrated_for_robot': False,
            'healthy': f[1] == 'READY' and age <= 300 and f[8] == 'NONE'}


class Monitor:
    def __init__(self, connection):
        self.client = Client(connection, Health(None))
        self.session = self.status = self.latest = self.last_sequence = None
        self.status_at = self.latest_at = 0.0
        self.new_samples = 0
        self.max_gap = 0.0
        self.last_new_at = None

    def receive(self):
        data = self.client.read_batch()
        if data is None:
            raise RuntimeError('USB input exceeded bounded read budget')
        # Client.handle() would answer heartbeats, so never call it here.
        for payload in self.client.parser.feed(data):
            now = time.monotonic()
            status = parse_status(payload)
            if status is not None:
                if self.session is not None and status.session != self.session:
                    raise RuntimeError('ESP32 restarted during monitoring')
                self.session, self.status, self.status_at = status.session, status, now
                if status.mode != 'OFF' or status.can_arm:
                    raise RuntimeError('monitor requires OFF and ineligible watchdog')
            elif payload.startswith('TSI1 '):
                item = parse_imu(payload)
                if item is None:
                    raise RuntimeError('malformed arm IMU telemetry')
                self.latest, self.latest_at = item, now
                if item['healthy'] and item['sequence'] != self.last_sequence:
                    if self.last_new_at is not None:
                        self.max_gap = max(self.max_gap, now-self.last_new_at)
                    self.last_new_at, self.last_sequence = now, item['sequence']
                    self.new_samples += 1

    def result(self, elapsed):
        now = time.monotonic()
        fresh = (self.status is not None and now-self.status_at <= 2 and
                 self.latest is not None and now-self.latest_at <= .5 and
                 self.last_new_at is not None and now-self.last_new_at <= .5)
        return {'session': self.session, 'relay_command': self.status.mode if self.status else None,
                'can_arm': self.status.can_arm if self.status else None, 'updated_at': time.time(),
                'new_samples': self.new_samples, 'telemetry_rate_hz': self.new_samples/max(elapsed, .001),
                'max_host_sample_gap_s': self.max_gap, 'latest': self.latest,
                'healthy': bool(fresh and self.latest['healthy'])}

    def run(self, seconds):
        started = time.monotonic()
        while time.monotonic()-started < seconds:
            self.receive()
        return self.result(time.monotonic()-started)


def atomic_json(path, result):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=path.name+'.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w') as output:
            json.dump(result, output)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True)
    parser.add_argument('--seconds', type=int, choices=range(1, 61), default=10)
    parser.add_argument('--output')
    args = parser.parse_args(argv)
    connection = open_serial(args.port)
    try:
        result = Monitor(connection).run(args.seconds)
    finally:
        connection.close()
    if args.output:
        atomic_json(args.output, result)
    print(json.dumps(result))
    return 0 if result['healthy'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
