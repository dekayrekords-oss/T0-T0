#!/usr/bin/env python3
"""Observe GPIO6 while keeping the watchdog unqualified. Never sends heartbeats."""
import argparse
import json
import time

if __package__:
    from .heartbeat import frame, open_serial
    from .servo_probe import ServoProbe
else:
    from heartbeat import frame, open_serial
    from servo_probe import ServoProbe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True)
    parser.add_argument('--seconds', type=int, choices=range(1, 61), default=40)
    args = parser.parse_args()
    connection = open_serial(args.port)
    probe = ServoProbe(connection)
    try:
        probe.wait_off()
        print(json.dumps({'ready': True, 'relay_command': 'OFF', 'heartbeat_replies': 0}), flush=True)
        finish = time.monotonic() + args.seconds
        previous = None
        while time.monotonic() < finish:
            probe._require_off()
            request = frame('TSP1 INPUTS')
            if connection.write(request) != len(request):
                raise OSError('short input-probe write')
            deadline = time.monotonic() + 1.0
            observed = None
            while time.monotonic() < deadline and observed is None:
                for payload in probe._receive():
                    if payload not in ('TSP1 INPUTS 0', 'TSP1 INPUTS 1'):
                        raise RuntimeError('unexpected input-probe response')
                    observed = payload.endswith('1')
            if observed is None:
                raise TimeoutError('input-probe response timed out')
            probe._require_off()
            if observed != previous:
                print(json.dumps({'at': time.time(), 'gpio': 6, 'pressed': observed,
                                  'level': 'LOW' if observed else 'HIGH'}), flush=True)
                previous = observed
            time.sleep(0.1)
    finally:
        connection.close()


if __name__ == '__main__':
    main()
