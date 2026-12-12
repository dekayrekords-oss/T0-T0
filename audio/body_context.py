"""Bounded, read-only projection of Toto's authenticated local sensor state."""
import base64
import json
import math
import ssl
import time
import urllib.request

BODY = (
    'Your configured body: Jetson Orin Nano brain, Roomba wheeled base, servo neck, '
    'Kinect RGB camera and depth sensor, LD19 scanning lidar (pronounced lie-dar), SPRacing F3 IMU, '
    'three time-of-flight distance grids, EMEET M1A microphone and speaker, and body-eye display. '
    'RGB captures colour images; depth, lidar and ToF measure distances; the IMU senses '
    'acceleration and rotation. Configuration is not proof that a device is working. '
    'The status supplied below is read-only: fresh streams do not identify objects or people. '
    'IMU orientation and ToF directions are not calibrated navigation evidence. '
    'If a transcribed hardware name is ambiguous, ask a short clarification instead of inventing a component. '
    'Main supply voltage and Roomba battery charge are separate; never infer charge percentage '
    'from voltage. You have no action tools, image contents, or verified current motion state.'
)


def number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value < high


def obj(value):
    return value if type(value) is dict else {}


def project(self_state, raw_state):
    hardware = obj(obj(self_state).get('hardware'))
    sensors = obj(hardware.get('sensors'))
    result = {'streams': {key: sensors.get(key) in (
        'fresh_stream', 'fresh_uncalibrated_board_telemetry')
        for key in ('rgb', 'depth', 'scan', 'imu')}}
    # Values are allowlisted; strings from logs, USB identities, and credentials
    # never become prompt text. Invalid or stale values become unavailable.
    for source, target, limit, max_age in (
            ('main_power', 'main_supply_volts', 30, 5),
            ('roomba_battery', 'roomba_battery_volts', 18.001, 75.001)):
        reading = obj(hardware.get(source))
        valid = (reading.get('fresh') is True and
                 number(reading.get('age_s'), 0, max_age))
        result[target] = round(reading['voltage_v'], 2) if (
            valid and number(reading.get('voltage_v'), 0, limit)) else None
        if source == 'roomba_battery':
            result['roomba_charge_percent'] = round(reading['reported_percent']) if (
                valid and number(reading.get('reported_percent'), 0, 100.001)) else None
    raw = obj(raw_state)
    scan = obj(raw.get('scan'))
    ranges = scan.get('ranges')
    if number(scan.get('age_s'), 0, 3) and type(ranges) is list:
        valid_ranges = [r for r in ranges[:4096] if number(r, .05, 12.001)]
        if valid_ranges:
            result['lidar_min_return_m'] = round(min(valid_ranges), 2)
    tof = raw.get('tof')
    result['tof'] = []
    if type(tof) is list:
        for item in tof[:3]:
            item = obj(item)
            fresh = (item.get('fresh') is True and item.get('connected') is True
                     and number(item.get('age_s'), 0, 1))
            label = item.get('observed_mount_label')
            if item.get('location_identified') is not True or label not in (
                    'robot_left', 'robot_right', 'robot_rear'):
                label = 'unverified_mount'
            grid = item.get('grid_mm')
            values = [v for row in grid for v in row if number(v, 20, 3501)] if (
                type(grid) is list and len(grid) == 8 and all(
                    type(row) is list and len(row) == 8 for row in grid)) else []
            result['tof'].append({'mount': label, 'fresh': fresh,
                'min_raw_mm': min(values) if fresh and values else None})
    imu = obj(raw.get('imu'))
    attitude = obj(obj(imu.get('sample')).get('attitude_deg'))
    if (imu.get('fresh') is True and number(imu.get('age_s'), 0, 2)
            and number(imu.get('sample_age_s'), 0, 2)
            and all(number(attitude.get(k), -360, 360.001) for k in ('roll', 'pitch', 'yaw'))):
        result['uncalibrated_imu_degrees'] = {k: round(attitude[k], 1)
            for k in ('roll', 'pitch', 'yaw')}
    return result


class BodyContext:
    def __init__(self, transport=None):
        self.transport = transport or self._http
        self.opener = None
        self.headers = None

    def _http(self, path):
        if path not in ('/api/companion/self', '/api/state'):
            raise ValueError('read-only body endpoint required')
        if self.opener is None:
            try:
                from . import listener_chat
            except ImportError:
                import listener_chat
            password = listener_chat._read_credential(listener_chat.PASSWORD, 512, password=True).strip()
            cert = listener_chat._read_credential(listener_chat.CERT, 65536)
            ctx = ssl.create_default_context(cadata=cert.decode('ascii'))
            ctx.check_hostname = False  # Pinned LAN certificate on loopback.
            self.headers = {'Authorization': 'Basic ' + base64.b64encode(b'robot:' + password).decode()}
            self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ctx), listener_chat._NoRedirect())
        request = urllib.request.Request('https://127.0.0.1:8443' + path, headers=self.headers)
        with self.opener.open(request, timeout=.4) as response:
            data = response.read(262145)
        if len(data) > 262144:
            raise ValueError('body snapshot too large')
        return json.loads(data)

    def context(self, *, detail=True):
        started = time.monotonic()
        try:
            state = self.transport('/api/companion/self')
            raw = self.transport('/api/state') if detail else {}
            # Do not retain old status after a failed request or a slow refresh.
            if time.monotonic() - started > 1:
                raise TimeoutError('stale body snapshot')
            projected = project(state, raw)
            if not detail:
                # Keep fresh health and power even in ordinary conversation.
                # Raw spatial measurements are only useful for body questions.
                projected = {key: projected[key] for key in (
                    'streams', 'main_supply_volts', 'roomba_battery_volts', 'roomba_charge_percent')}
                projected['spatial_details'] = 'not requested; do not reuse earlier distances or angles'
        except Exception:
            projected = {'live_status': 'unavailable; do not reuse earlier readings'}
        return 'Current read-only body status (null or false means unavailable, not powered off): ' + json.dumps(projected, separators=(',', ':'))
