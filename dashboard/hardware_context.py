"""Read-only, freshness-bounded facts for conversation. No hardware commands."""
import json
import math
import os
import time
import copy
from pathlib import Path

HEALTH_LOG = Path(os.environ.get('TOTO_LOG_DIR', '/logs')) / 'stationary-safe-health.log'

def finite(value):
    return type(value) in (int, float) and math.isfinite(value)

def body_status(path=HEALTH_LOG, now=None):
    now = time.time() if now is None else now
    result = dict(controller='unknown', battery=None, power_off_confirmed=False)
    try:
        with open(path, 'rb') as stream:
            stream.seek(0, 2)
            size = stream.tell(); stream.seek(max(0, size-65536))
            data = stream.read(65536)
        lines = data.splitlines()
        if size > 65536: lines = lines[1:]
        rows = []
        for line in lines:
            try:
                row = json.loads(line)
                if isinstance(row, dict) and finite(row.get('time_s')): rows.append(row)
            except (ValueError, UnicodeError): pass  # Ignore a partial log write.
        if not rows: return result
        last = rows[-1]; age = now-last['time_s']
        event = last.get('event')
        if event == 'power_down_command_sent': result['controller'] = 'power_down_requested'
        elif event in ('fault', 'cleanup_failed'): result['controller'] = 'faulted'
        elif event in ('expired', 'stopped', 'low_battery_shutdown'): result['controller'] = 'stopping'
        elif event in ('status', 'safe_entered') and 0 <= age <= 75:
            result['controller'] = 'stationary_session'
        result['last_event_age_s'] = round(age, 1) if age >= 0 else None
        readings = [row for row in rows if isinstance(row.get('state'), dict)]
        if not readings: return result
        reading = readings[-1]; state = reading['state']; battery_age = now-reading['time_s']
        charge, capacity, voltage = (state.get(k) for k in ('charge_mah','capacity_mah','voltage_mv'))
        if (all(finite(v) for v in (charge,capacity,voltage)) and capacity > 0 and
                0 <= charge <= capacity*1.2 and 0 <= voltage <= 18000):
            result['battery'] = dict(reported_percent=round(100*charge/capacity,1),
                voltage_v=round(voltage/1000,3), age_s=round(battery_age,1) if battery_age >= 0 else None,
                fresh=result['controller']=='stationary_session' and 0 <= battery_age <= 75)
        return result
    except (OSError, ValueError, TypeError): return result

def build(state, path=HEALTH_LOG, now=None):
    sensors = {}
    for key in ('rgb','depth','scan'):
        item = state.get(key)
        fresh=isinstance(item,dict) and finite(item.get('age_s')) and 0 <= item['age_s'] < 3
        sensors[key] = 'fresh_stream' if fresh else 'no_fresh_status_power_unknown'
    mapping = state.get('mapping') or {}
    imu = state.get('imu') if isinstance(state.get('imu'), dict) else {}
    # Expose only conservative, read-only facts to the companion.  The raw UI can
    # show a sample, but the model must not mistake it for a calibrated robot
    # heading, a floor-height sensor, or a navigation source.
    sample = imu.get('sample') if isinstance(imu.get('sample'), dict) else {}
    present = sample.get('sensors') if isinstance(sample.get('sensors'), dict) else {}
    # f3_status already combines connection and sample age into ``fresh``. Keep
    # an additional defensive check here when callers provide age fields (tests,
    # replayed snapshots, and future transports), so a malformed/future sample
    # cannot reach the language model as live telemetry.
    age_values = [imu.get(key) for key in ('age_s', 'sample_age_s') if key in imu]
    age_valid = all(finite(age) and 0 <= age < 2 for age in age_values)
    fresh = imu.get('fresh') is True and age_valid and bool(sample)
    sensors['imu'] = 'fresh_uncalibrated_board_telemetry' if fresh else 'no_fresh_status_power_unknown'
    def valid_number(value):
        return fresh and finite(value)
    def valid_vector(value):
        return fresh and isinstance(value, list) and len(value) == 3 and all(finite(v) for v in value)
    attitude = sample.get('attitude_deg') if isinstance(sample.get('attitude_deg'), dict) else {}
    sensor_facts = dict(
        source='SPRacing F3 read-only MSP telemetry',
        fresh=fresh,
        orientation_calibrated=False,
        navigation_enabled=False,
        heading='unavailable_as_calibrated_robot_heading',
        barometer='unavailable_as_floor_clearance_or_pickup_proof',
        accelerometer_available=bool(fresh and present.get('accelerometer') is True),
        gyroscope_available=bool(fresh and present.get('gyroscope') is True),
        magnetometer_available=bool(fresh and present.get('magnetometer') is True),
        barometer_available=bool(fresh and present.get('barometer') is True),
    )
    if sensor_facts['magnetometer_available'] and valid_vector(sample.get('magnetometer_raw')):
        sensor_facts['magnetometer_raw'] = sample['magnetometer_raw']
    if sensor_facts['accelerometer_available'] and valid_vector(sample.get('accelerometer_raw')):
        sensor_facts['accelerometer_raw'] = sample['accelerometer_raw']
    if sensor_facts['gyroscope_available'] and valid_vector(sample.get('gyro_raw')):
        sensor_facts['gyro_raw'] = sample['gyro_raw']
    if (sensor_facts['accelerometer_available'] and sensor_facts['gyroscope_available'] and
            all(valid_number(attitude.get(k)) for k in ('roll', 'pitch', 'yaw'))):
        sensor_facts['attitude_deg'] = {k: attitude[k] for k in ('roll', 'pitch', 'yaw')}
    if sensor_facts['barometer_available'] and valid_number(sample.get('barometric_altitude_m')):
        sensor_facts['barometric_altitude_m'] = sample['barometric_altitude_m']
    phase = (mapping.get('result') or {}).get('phase')
    map_state = phase if (finite(mapping.get('age_s')) and 0 <= mapping['age_s'] < 3 and
                         phase in ('mapping','halted','waiting','starting')) else 'unknown'
    result = dict(sensors=sensors, sensor_facts=sensor_facts, body=body_status(path,now), mapping=map_state,
        motion_enabled=False, navigation_enabled=False,
        chat_capabilities=['conversation','approved_memories','browser_face','optional_local_voice',
                           'kinect_snapshot_only_when_requested'],
        unavailable_actions=['drive','follow','dock','tilt','arm','alexa','phone_camera_vision'])
    from house_health_context import validate
    health = state.get('house_health')
    if validate(health) is not None:
        result['house_health'] = copy.deepcopy(health)
    return result
