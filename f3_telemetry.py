"""Read-only SPRacing F3 telemetry; no CLI, calibration or actuator commands.

Host-side reader: fixed physical USB path, exclusive port ownership, firmware
identity gate, bounded requests, and atomic dashboard snapshots. Python 3.6+.
"""
import argparse
import json
import os
import signal
import struct
import tempfile
import threading
import time
from pathlib import Path
import serial
from probe_flight_controller import query as msp_query

PORT = '/dev/serial/by-path/platform-3530000.xhci-usb-0:2.3:1.0-port0'
ALLOWED = frozenset((1, 2, 3, 4, 101, 102, 106, 108, 109, 151))
STOP = threading.Event()

SENSOR_HEALTH_STATUS = ('NONE', 'OK', 'UNAVAILABLE', 'UNHEALTHY')
SENSOR_HEALTH_NAMES = ('gyroscope', 'accelerometer', 'magnetometer', 'barometer',
                       'gps', 'rangefinder', 'pitot', 'optical_flow')


def read(stream, command, length):
    if command not in ALLOWED:
        raise ValueError('Non-telemetry MSP request blocked')
    value = msp_query(stream, command)
    if value is None or len(value) < length:
        raise ValueError('Unsupported or short MSP reply: {}'.format(command))
    return value


def identify(stream):
    api = read(stream, 1, 3)
    variant = read(stream, 2, 4)
    version = read(stream, 3, 3)
    board = read(stream, 4, 9)
    if (len(api) != 3 or api[0] != 0 or len(variant) != 4 or len(version) != 3 or
            len(board) < 9 or len(board) != 9 + board[8] or board[:4] != b'SRF3' or
            board[9:] != b'SPRACINGF3'):
        raise ValueError('Unexpected board/firmware; F3 telemetry refused')
    if variant == b'BTFL' and version == bytes((3, 5, 5)) and api[1:3] == bytes((1, 40)):
        return dict(board='SPRACINGF3', firmware='Betaflight 3.5.5', api='1.40', profile='betaflight')
    if variant == b'INAV' and version == bytes((2, 5, 2)) and api[1:3] == bytes((2, 4)):
        return dict(board='SPRACINGF3', firmware='iNav 2.5.2', api='2.4', profile='inav')
    raise ValueError('Unexpected board/firmware; F3 telemetry refused')


def decode_gps(raw, gps_sensor=False):
    if len(raw) != 18:
        raise ValueError('Unsupported or short MSP GPS reply')
    fix, satellites, latitude, longitude, altitude, speed, course, hdop = struct.unpack('<BBiiHHHH', raw[:18])
    result = dict(fix_reported=fix, fix_type=fix, satellites=satellites, hdop=hdop,
                  ground_speed_cms=speed, ground_course_deg=course / 10., gps_fresh=False)
    valid_coords = fix in (1, 2) and gps_sensor and -90 <= latitude / 10000000. <= 90 and -180 <= longitude / 10000000. <= 180
    if not valid_coords:
        result.update(latitude_deg=None, longitude_deg=None, altitude_m=None,
                      position_valid=False)
    else:
        result.update(reported_latitude_deg=latitude / 10000000., reported_longitude_deg=longitude / 10000000.,
                      latitude_deg=None, longitude_deg=None, altitude_m=None, position_valid=False)
        if fix == 2:
            result['reported_altitude_m'] = float(altitude)
            result['reported_fix_3d'] = True
        else:
            result['reported_fix_3d'] = False
    return result


def decode_inav_altitude(raw):
    if len(raw) != 10:
        raise ValueError('Unsupported or short iNav MSP altitude reply')
    z_cm, z_vel_cms, baro_cm = struct.unpack('<ihi', raw)
    return dict(estimated_z_m=z_cm/100., estimated_z_velocity_mps=z_vel_cms/100., barometric_altitude_m=baro_cm/100.)


def decode_sensor_health(raw):
    """Decode iNav 2.5.2 MSP_SENSOR_STATUS (exactly nine bytes)."""
    if len(raw) != 9:
        raise ValueError('Unsupported or short iNav MSP sensor status reply')
    if raw[0] not in (0, 1) or any(value not in (0, 1, 2, 3) for value in raw[1:]):
        raise ValueError('Invalid iNav MSP sensor status reply')
    result = dict(raw=list(raw), hardware_healthy=bool(raw[0]))
    for name, value in zip(SENSOR_HEALTH_NAMES, raw[1:]):
        result[name] = dict(raw=value, status=SENSOR_HEALTH_STATUS[value])
    return result


def decode(raw, status, attitude, altitude, profile='betaflight'):
    values = struct.unpack('<9h', raw[:18])
    cycle, errors, sensors, modes = struct.unpack('<HHHI', status[:10])
    roll, pitch, yaw = struct.unpack('<3h', attitude[:6])
    height, vario = struct.unpack('<ih', altitude[:6])
    if profile == 'inav':
        names = ('accelerometer', 'barometer', 'magnetometer', 'gps', 'rangefinder', 'optical_flow', 'pitot', 'temperature')
        sensor_values = {name: bool(sensors & (1 << bit)) for bit, name in enumerate(names)}
        sensor_values['hardware_failure'] = bool(sensors & (1 << 15))
        altitude_values = decode_inav_altitude(altitude)
        if not (sensors & 2):
            altitude_values['barometric_altitude_m'] = None
    else:
        sensor_values = {name: bool(sensors & (1 << bit)) for bit, name in enumerate(('accelerometer', 'barometer', 'magnetometer', 'gps', 'rangefinder', 'gyroscope'))}
        altitude_values = dict(barometric_altitude_m=height/100. if sensors & 2 else None, vertical_speed_raw=vario if sensors & 2 else None)
    return dict(accelerometer_raw=list(values[:3]),
        gyro_raw=list(values[3:6]), magnetometer_raw=list(values[6:]),
        attitude_deg=dict(roll=roll/10., pitch=pitch/10., yaw=yaw),
        **altitude_values, sensors=sensor_values,
        i2c_errors=errors, cycle_us=cycle, mode_flags=modes,
        frame='flight-controller configured axes; robot alignment unverified',
        calibrated_for_robot=False, navigation_enabled=False,
        temperature_c=None)


def atomic_write(path, value):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix='.f3-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w') as output:
            json.dump(value, output, allow_nan=False)
            output.flush()
        os.replace(temporary, str(path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def run(port, output, validate_stream=None):
    errors = samples = connections = 0
    last = None
    identity = None

    def emit(connected, reason):
        atomic_write(output, dict(updated_at=time.time(), connected=connected,
            reason=reason, samples=samples, communication_errors=errors,
            connections=connections, identity=identity, sample=last))

    while not STOP.is_set():
        try:
            stream = serial.Serial(port=None, baudrate=115200, timeout=.1,
                                   write_timeout=.3, exclusive=True)
            stream.dtr = False
            stream.rts = False
            stream.port = port
            with stream:
                if validate_stream is not None:
                    validate_stream(stream)
                identity = identify(stream)
                connections += 1
                emit(True, 'Waiting for first complete sample')
                profile = identity.get('profile', 'betaflight')
                while not STOP.is_set():
                    started = time.monotonic()
                    raw = read(stream, 102, 18)
                    status = read(stream, 101, 10)
                    attitude = read(stream, 108, 6)
                    altitude = read(stream, 109, 10 if profile == 'inav' else 6)
                    # Publish only complete sample sets; never invent missing data.
                    last = decode(raw, status, attitude, altitude, profile)
                    if profile == 'inav':
                        gps_sensor = bool(struct.unpack('<HHHI', status[:10])[2] & (1 << 3))
                        last['gps'] = decode_gps(read(stream, 106, 18), gps_sensor)
                        last['sensor_health'] = decode_sensor_health(read(stream, 151, 9))
                        # iNav's sensor mask has no gyro bit; MSP 151 proves presence.
                        last['sensors']['gyroscope'] = last['sensor_health']['gyroscope']['raw'] == 1
                    last['sampled_at'] = time.time()
                    samples += 1
                    emit(True, 'Read-only telemetry; calibration unverified')
                    STOP.wait(max(0, .2-(time.monotonic()-started)))
        except (OSError, serial.SerialException, TimeoutError, ValueError, struct.error) as error:
            errors += 1
            emit(False, str(error)[:180])
            STOP.wait(2)
    emit(False, 'Telemetry reader stopped')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', choices=(PORT,), default=PORT)
    parser.add_argument('--output', default='/home/robot/robot-setup/logs/f3-telemetry.json')
    args = parser.parse_args()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: STOP.set())
    run(args.port, args.output)


if __name__ == '__main__':
    main()
