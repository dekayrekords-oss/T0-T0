"""Explicit supervised test of authenticated HTTP cancellation of one tiny move.

This harness never opens the drive port. The bounded commissioning owner is
the only actuator writer. No retries, autonomous driving, or physical-stop
claims are made from an HTTP acknowledgement.
"""
import argparse
import base64
import json
from pathlib import Path
import signal
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

from stop_channel import request as owner_request

def qualify_http_stop(error, ack, movement):
    """Pure acceptance gate for the fixed 500 ms authenticated cancel test."""
    if error or not isinstance(ack, dict) or not isinstance(movement, dict) or type(movement.get('duration_ms')) is not int or movement.get('duration_ms') != 500:
        return False
    def timing(name, upper):
        value = movement.get('elapsed_to_stop_ms') if name == 'owner_elapsed_to_stop_ms' else ack.get(name)
        return (type(value) in (int, float) and value == value and value not in (float('inf'), float('-inf'))
                and value > 0 and value <= upper)
    if not (timing('owner_elapsed_to_stop_ms', 350) and
            timing('dispatch_after_phase_ms', 250) and timing('http_roundtrip_ms', 200)):
        return False
    reply=ack.get('reply'); cleanup=movement.get('cleanup')
    return bool(isinstance(reply, dict) and isinstance(cleanup, dict) and ack.get('http_status') == 202 and
        reply.get('stop_request_accepted') is True and
        reply.get('physical_stop_confirmed') is False and
        movement.get('command_sent') is True and movement.get('cancelled') is True and
        movement.get('error') == 'Manual STOP requested' and movement.get('stop_verified') is True and
        cleanup.get('zero_written') is True and cleanup.get('power_written') is True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--supervised-http-stop-test', action='store_true')
    args = parser.parse_args()
    if not args.supervised_http_stop_test:
        parser.error('Explicit supervised test flag required')
    secrets = Path('/home/robot/robot-data/dashboard-secrets')
    auth = 'Basic ' + base64.b64encode(
        ('robot:' + (secrets/'password').read_text().strip()).encode()).decode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context(
            cafile=str(secrets/'cert.pem'))))

    def http(path, payload=None, marker=True):
        headers = {'Authorization': auth}
        body = None if payload is None else json.dumps(payload).encode()
        if body is not None:
            headers['Content-Type'] = 'application/json'
            if marker: headers['X-Toto-Request'] = '1'
        req = urllib.request.Request('https://127.0.0.1:8443'+path,
                                     data=body, headers=headers)
        try: response = opener.open(req, timeout=1)
        except urllib.error.HTTPError as error: response = error
        with response: return response.code, response.read()

    status_code, raw = http('/api/manual/status')
    status = json.loads(raw)
    if status_code != 200 or status['physical_output_enabled'] is not False:
        raise RuntimeError('Dashboard must remain drive-locked')
    if http('/api/manual/press', {'direction':'forward'})[0] != 423:
        raise RuntimeError('Dashboard directional route is not locked')
    if http('/api/manual/stop', {}, marker=False)[0] != 403:
        raise RuntimeError('Dashboard request marker protection failed')
    code, raw = http('/api/state')
    state = json.loads(raw)
    if code != 200 or any((state.get(k) or {}).get('age_s',999) > .5
                          for k in ('scan','depth')):
        raise RuntimeError('Fresh lidar and depth required')
    ranges = state['scan']['ranges']
    usable = [r for r in ranges if type(r) in (float,int) and r > 0]
    if len(usable) < len(ranges)*.5 or min(usable) <= .4:
        raise RuntimeError('Tiny supervised test lidar preflight failed')
    preflight = {'scan_age_s':state['scan']['age_s'],
                 'depth_age_s':state['depth']['age_s'],
                 'lidar_min_m':min(usable), 'usable_rays':len(usable),
                 'note':'Not proof of low-obstacle coverage or autonomy'}
    process = subprocess.Popen([sys.executable, 'commission_movement.py',
        '--supervised-movement-test','--direction','forward','--duration-ms','500'],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    observed_motion = None; ack = None; error = None
    try:
        end = time.monotonic()+4
        while process.poll() is None and time.monotonic() < end:
            try: owner = owner_request('STATUS')
            except (OSError,RuntimeError,ValueError):
                time.sleep(.01); continue
            if owner['commanded_phase'] == 'motion_command_sent':
                observed_motion = time.monotonic()
                # Permit in-motion native telemetry before the stop request.
                time.sleep(.15)
                dispatched = time.monotonic()
                code, raw = http('/api/manual/stop', {})
                ack = {'http_status':code, 'reply':json.loads(raw),
                       'dispatch_after_phase_ms':round((dispatched-observed_motion)*1000,1),
                       'http_roundtrip_ms':round((time.monotonic()-dispatched)*1000,1)}
                break
    except Exception as failure:
        error = str(failure)
    finally:
        if observed_motion is None or error:
            # Signal only the supervisor; never contend for the serial port.
            if process.poll() is None: process.send_signal(signal.SIGINT)
        out, err = process.communicate(timeout=10)
    try: movement = json.loads(out)
    except ValueError:
        raise RuntimeError('No complete owner result; do not re-arm: '+err[-400:])
    passed = qualify_http_stop(error, ack, movement)
    print(json.dumps({'passed':passed,'preflight':preflight,'ack':ack,
                      'harness_error':error,'movement':movement},allow_nan=False))
    return 0 if passed else 1


if __name__ == '__main__': sys.exit(main())
