"""Real Android TLS -> production HTTP handlers, using authored data only.

Requires the debug app/test APK on a dedicated emulator. Opens one ephemeral
loopback server and one owned adb reverse mapping, then removes both. No camera,
microphone, physical phone, robot, live service, or production credential use.
The original clock/freshness/session limits remain in force.
"""
import argparse
import base64
from contextlib import ExitStack
import hashlib
import http.client as http_client
import io
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / 'audio', ROOT / 'dashboard', ROOT / 'display'):
    sys.path.insert(0, str(directory))
from PIL import Image
import server
from android_pairing_http import AndroidPairingHTTP
from android_observation_http import AndroidObservationHTTP
from android_expression_http import AndroidExpressionHTTP
from presentation_http import PresentationHTTP
from reactions.catalog import get_reaction


def require(value, message):
    if not value:
        raise RuntimeError(message)


def run(adb, serial, scenario='happy'):
    require(re.fullmatch(r'emulator-[0-9]{4,5}', serial), 'dedicated emulator required')
    expression = scenario in ('expression_happy', 'expression_revoke')
    require(scenario in ('happy', 'owner_revoke', 'communication_loss', 'expression_happy', 'expression_revoke'), 'unknown scenario')

    def command(*args, timeout=10):
        return subprocess.run([str(adb), '-s', serial, *args], check=True,
                              capture_output=True, text=True, timeout=timeout).stdout

    require(command('shell', 'getprop', 'ro.kernel.qemu').strip() == '1',
            'not an emulator')
    permissions = command('shell', 'dumpsys', 'package', 'com.toto.companion')
    require(re.search(r'android\.permission\.CAMERA: granted=false(?:,|\s|$)', permissions),
            'camera permission must be explicitly denied')
    require('android.permission.RECORD_AUDIO' not in permissions or
            re.search(r'android\.permission\.RECORD_AUDIO: granted=false(?:,|\s|$)', permissions),
            'microphone permission must be absent or explicitly denied')
    with tempfile.TemporaryDirectory(prefix='toto-android-tls-') as directory, ExitStack() as cleanup:
        path = Path(directory)
        cert, key = path / 'cert.pem', path / 'key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                        '-keyout', str(key), '-out', str(cert), '-days', '1',
                        '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        key.chmod(0o600)
        pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
        context = ssl.create_default_context(cafile=str(cert))
        owner = 'Basic ' + base64.b64encode(('synthetic:' + secrets.token_urlsafe(24)).encode()).decode()
        state = {'verified': set(), 'failures': [], 'statuses': [], 'fault_injected': False}
        lock = threading.Lock()
        http = None

        def owner_request(name, payload):
            body = json.dumps(payload, separators=(',', ':')).encode()
            connection = http_client.HTTPSConnection(*http.server_address, context=context, timeout=2)
            try:
                connection.request('POST', name if name.startswith('/api/') else '/api/android/' + name, body=body,
                                   headers={'Authorization': owner, 'Content-Type': 'application/json',
                                            'X-Toto-Request': '1'})
                response = connection.getresponse()
                return response.status, json.loads(response.read(400001))
            finally:
                connection.close()

        class Handler(server.Handler):
            def reply(self, status, data, content_type):
                route = self.path.rsplit('/', 1)[-1]
                with lock:
                    state['statuses'].append((route, status))
                if expression and status == 200 and route in ('observation-begin', 'expression-begin', 'expression-latest'):
                    try:
                        packet = json.loads(data)
                        if route == 'observation-begin':
                            code, status_packet = owner_request('expression-status', {})
                            require(code == 200 and status_packet['epoch'] == packet['epoch'], 'owner expression status failed')
                            code, _ = owner_request('expression-grant', {'epoch': packet['epoch'],
                                'approval_revision': status_packet['approval_revision']})
                            require(code == 200, 'actual expression owner approval failed')
                        elif route == 'expression-begin':
                            code, ticket = owner_request('/api/companion/presentation/begin',
                                {'schema': 1, 'source_id': 'a'*32, 'sequence': 1})
                            require(code == 200, 'presentation begin failed')
                            code, _ = owner_request('/api/companion/presentation/commit',
                                {'schema': 1, 'ticket': ticket['ticket'], 'reaction': {
                                    'schema': 1, 'catalog_revision': 'toto-reactions-v1', 'event_token': 'b'*32+':1',
                                    'reaction_id': 'greeting-01', 'age_ms': 0,
                                    'remaining_ms': get_reaction('greeting-01')['duration_ms'],
                                    'expression_only': True, 'motion_enabled': False}})
                            require(code == 200, 'presentation commit failed')
                        else:
                            current = packet['reaction'] is not None
                            with lock:
                                state['verified'].add('expression' if current else 'blank')
                                inject = scenario == 'expression_revoke' and current and not state['fault_injected']
                            if inject:
                                code, _ = owner_request('expression-revoke', {})
                                require(code == 200, 'actual expression revoke failed')
                                with lock:
                                    state['fault_injected'] = True
                    except Exception:
                        with lock:
                            state['failures'].append('expression-wire-setup')
                        status, data = 500, b'{"error":"Synthetic expression check failed."}'
                if status == 200 and route in ('observation-camera', 'observation-imu'):
                    kind = route.removeprefix('observation-')
                    try:
                        # A separate owner-authenticated HTTPS request exercises
                        # real readback before the Android upload ACK is sent.
                        code, record = owner_request('observation-latest', {'kind': kind})
                        require(code == 200 and record.get('available') is True, 'owner readback unavailable')
                        require(record['localization_authority'] is False, 'unexpected authority')
                        require(record['seq'] == 1 and record['age_ns'] >= 0, 'bad sequence or time')
                        if kind == 'camera':
                            require(int(self.headers['Content-Length']) > 8192, 'camera framing did not exceed small-body bound')
                            raw = base64.b64decode(record['payload'], validate=True)
                            with Image.open(io.BytesIO(raw)) as image:
                                image.load()
                                require(image.format == 'JPEG' and image.size == (320, 240), 'bad authored JPEG')
                                require(not image.getexif(), 'unexpected image metadata')
                        else:
                            require(record['metadata']['units'] == 'SI', 'bad raw IMU units')
                            values = record['payload']
                            require(len(values['accelerometer_m_s2']) == len(values['gyro_rad_s']) == 3
                                    and all(abs(a - b) < 0.0001 for a, b in zip(values['accelerometer_m_s2'], (1, 2, 9.8)))
                                    and all(abs(a - b) < 0.0001 for a, b in zip(values['gyro_rad_s'], (.1, .2, .3))),
                                    'bad synthetic IMU')
                        with lock:
                            state['verified'].add(kind)
                        if scenario == 'owner_revoke' and kind == 'camera':
                            code, _ = owner_request('revoke', {})
                            require(code == 200, 'actual owner revoke failed')
                            with lock:
                                state['fault_injected'] = True
                        if scenario == 'communication_loss' and kind == 'imu':
                            with lock:
                                state['fault_injected'] = True
                            # Real wire loss AFTER the server accepted the
                            # authored observation, BEFORE its ACK is written.
                            self.close_connection = True
                            self.connection.shutdown(socket.SHUT_RDWR)
                            self.connection.close()
                            return
                    except Exception:
                        with lock:
                            state['failures'].append('owner-readback-' + kind)
                        status, data = 500, b'{"error":"Synthetic readback failed."}'
                super().reply(status, data, content_type)

        # Deliberately use the production TLS server and production route logic,
        # without invoking its main()/ROS readers/service setup.
        http = server.Server(('127.0.0.1', 0), Handler)
        cleanup.callback(http.server_close)
        http.authorization = owner.encode()
        http.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        http.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        http.tls.load_cert_chain(cert, key)
        pair = AndroidPairingHTTP(owner_authorization=owner.encode())
        obs = AndroidObservationHTTP(owner_authorization=owner.encode(), pairing_api=pair.api)
        pair._observation_bind, pair._observation_clear = obs.bind_pairing, obs.clear
        http.android_pairing_http, http.android_observation_http = pair, obs
        if expression:
            presentation = PresentationHTTP(owner_authorization=owner.encode())
            http.presentation_bridge_http = presentation
            http.android_expression_http = AndroidExpressionHTTP(owner_authorization=owner.encode(),
                pairing_api=pair.api, bridge=presentation.bridge)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        cleanup.callback(thread.join, timeout=3)
        cleanup.callback(http.shutdown)
        port = http.server_address[1]
        reverse = False
        try:
            mapping = 'tcp:' + str(port)
            require(not any(mapping in line.split()[1:2] for line in command('reverse', '--list').splitlines()),
                    'existing reverse mapping must be preserved')
            command('reverse', mapping, mapping)
            reverse = True
            code, invite = owner_request('observation-invite', {'camera': True, 'imu': True})
            require(code == 200, 'owner invitation failed')
            result = command('shell', 'am', 'instrument', '-w', '-e', 'transport_tls', '1',
                             '-e', 'tls_origin', 'https://127.0.0.1:' + str(port),
                             '-e', 'tls_pin', pin, '-e', 'tls_challenge', invite['challenge'],
                             '-e', 'tls_mode', scenario,
                             'com.toto.companion.test/com.toto.companion.RenderChecks', timeout=45)
            # Instrumentation exit status alone does not establish success.
            marker = 'PASS tls expression ' + scenario if expression else ('PASS tls pair/status/observations/disconnect' if scenario == 'happy' else 'PASS tls fault ' + scenario)
            passed = marker in result and 'FAIL ' not in result
            with lock:
                verified, failures, statuses = sorted(state['verified']), list(state['failures']), list(state['statuses'])
            require(passed, 'native instrumentation failed: ' + next((line.strip() for line in result.splitlines() if 'FAIL ' in line), 'no PASS marker'))
            expected = (['blank', 'expression', 'imu'] if scenario == 'expression_happy' else
                        ['expression', 'imu'] if expression else
                        ['camera'] if scenario == 'owner_revoke' else ['camera', 'imu'])
            require(verified == expected and not failures, 'actual owner readbacks failed')
            if expression:
                require(('expression-grant', 200) in statuses and ('expression-begin', 200) in statuses,
                        'separate owner and phone approval not observed')
                require(('disconnect', 200) in statuses and ('observation-imu', 200) in statuses,
                        'expression stop did not preserve paired observation grant')
                if scenario == 'expression_revoke':
                    require(state['fault_injected'] and ('expression-latest', 401) in statuses,
                            'actual screen-only revoke was not enforced')
            elif scenario == 'happy':
                require(('disconnect', 200) in statuses, 'server disconnect not observed')
            else:
                require(state['fault_injected'], 'actual fault not injected')
                require(sum(route == 'status' for route, _ in statuses) == 1,
                        'fault retained credentials for a status request')
                if scenario == 'owner_revoke':
                    require(('observation-imu', 401) in statuses, 'revoked upload was not denied')
                else:
                    # A lost ACK is not an immediate server revoke. Existing
                    # latest-only RAM data must expire at its original2s bound.
                    time.sleep(2.05)
            for kind in ('camera', 'imu'):
                code, latest = owner_request('observation-latest', {'kind': kind})
                require(code == 200 and latest.get('available') is False, 'disconnect retained observation')
            return {'passed': True, 'scenario': scenario, 'actual_android_tls': True, 'verified_owner_readback': verified,
                    'latest_unavailable_after': 'disconnect' if expression or scenario == 'happy' else scenario,
                    'synthetic_only': True,
                    'physical_sensors_opened': 0, 'deployed': False}
        finally:
            if reverse:
                command('reverse', '--remove', 'tcp:' + str(port))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', default='emulator-5590')
    parser.add_argument('--scenario', choices=('happy', 'owner_revoke', 'communication_loss', 'expression_happy', 'expression_revoke'), default='happy')
    parser.add_argument('--adb', type=Path, default=Path(os.environ.get('ANDROID_HOME', str(Path.home() / 'Library/Android/sdk'))) / 'platform-tools/adb')
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.adb, args.serial, args.scenario), sort_keys=True))
    except Exception as error:
        # Never print TLS/session credentials, media, or arbitrary adb output.
        message = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        print(json.dumps({'passed': False, 'reason': message, 'deployed': False}), flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
