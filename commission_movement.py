"""Supervised fixed-profile movement tests, or a no-motion battery check.

Exactly one detached worker owns and writes the tty. The parent supervises by
IPC/signal only. This software stop path is NOT a hardware watchdog: a whole
Jetson/USB failure can leave the separate Roomba battery powering the motors.
"""
import argparse
import json
import multiprocessing
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import time
import uuid
from multiprocessing.reduction import ForkingPickler

from encoder_settle import wait_for_settle
from movement_snapshot import query_motion
from serial_ownership import Ownership
from stationary_safe import open_port, query, write, ZERO, POWER, SAFE, LowBattery
from usb_identity import validate_fd
from oi_frame_transport import FramePort
from stop_channel import StopServer

PROFILES = {'forward': (50, 50), 'reverse': (-50, -50),
            'left': (-50, 50), 'right': (50, -50)}  # left/right mm/s
IDENTITY = {'ID_VENDOR_ID': '0403', 'ID_MODEL_ID': '6015', 'ID_SERIAL_SHORT': 'DN026B22'}
LATEST = Path('/home/robot/robot-setup/logs/movement-latest.json')
FAULT = Path('/home/robot/robot-data/movement-fault.json')
POWER_CUTOFF = Path('/var/lib/toto-power/power-shutdown-requested.json')
MOTION_CUTOFF = Path('/var/lib/toto-power/movement-inhibited.json')
POWER_HEALTH = Path('/run/toto-power/latest.json')
_INTERRUPTED = False
_STOP_CHANNEL = None
_TRACE_LIMIT = 64
_TRACE_PHASE_LIMITS = {'before': 1, 'active': 32, 'stopping': 2,
                       'settling': 28, 'final': 1}


class Cancelled(RuntimeError):
    pass


def notify_motion(connection, event):
    """One bounded, nonblocking supervisor write while motion may be active.

    Connection.send may wait indefinitely. The spawn Pipe is a duplex Unix
    socket; send its standard small pickle frame once with MSG_DONTWAIT.
    Unknown/partial IPC delivery cancels rather than delaying a motor stop.
    """
    data=ForkingPickler.dumps(event)
    frame=struct.pack('!i',len(data))+data
    if len(frame)>512: raise Cancelled('Oversized active supervisor event')
    with socket.socket(fileno=os.dup(connection.fileno())) as endpoint:
        try: written=endpoint.send(frame,socket.MSG_DONTWAIT|socket.MSG_NOSIGNAL)
        except (OSError,BlockingIOError) as error:
            raise Cancelled('Active supervisor notification unavailable') from error
        if written!=len(frame):
            # No subsequent frame can be safely appended to partial IPC bytes.
            endpoint.shutdown(socket.SHUT_WR)
            raise Cancelled('Partial active supervisor notification')


def validate_profile(direction, duration_ms):
    if type(direction) is not str or direction not in PROFILES or type(duration_ms) is not int or duration_ms not in (300, 500):
        raise ValueError('Only the four fixed 300/500 ms profiles are commissioned')
    left, right = PROFILES[direction]
    return struct.pack('>Bhh', 145, right, left)


def _trace(result, phase, event, **fields):
    """Keep a small diagnostic trace without changing the control path."""
    try:
        trace = result.setdefault('timing_trace', [])
        limit = _TRACE_PHASE_LIMITS.get(phase)
        if limit is None:
            return
        same_phase = [i for i, entry in enumerate(trace) if entry['phase'] == phase]
        if len(same_phase) >= limit:
            # Keep recent samples per phase; never evict ZERO to make room for
            # a fast active loop or a long settling interval.
            trace.pop(same_phase[0])
            dropped = result.setdefault('timing_trace_dropped_by_phase', {})
            dropped[phase] = dropped.get(phase, 0) + 1
        if len(trace) >= _TRACE_LIMIT:
            return
        try: stamp = time.monotonic()
        except Exception: stamp = None
        entry = {'phase': phase, 'event': event, 'at_monotonic_s': stamp}
        entry.update(fields)
        trace.append(entry)
    except Exception:
        # Diagnostics are strictly best effort and must never affect cleanup.
        return


def _traced_query(result, phase, fn, *args):
    try: started = time.monotonic()
    except Exception: started = None
    _trace(result, phase, 'snapshot_query_start')
    state = None
    try:
        state = fn(*args)
        return state
    finally:
        try: ended = time.monotonic()
        except Exception: ended = None
        _trace(result, phase, 'snapshot_query_end',
               query_start_monotonic_s=started,
               query_end_monotonic_s=ended,
               counts=(state.get('counts') if isinstance(state, dict) else None),
               mode=(state.get('mode') if isinstance(state, dict) else None),
               requested=(state.get('requested') if isinstance(state, dict) else None))


def _traced_write(result, phase, port, command, label):
    try: started = time.monotonic()
    except Exception: started = None
    _trace(result, phase, label + '_write_start')
    completed = False
    try:
        value = write(port, command)
        completed = True
        return value
    finally:
        try: ended = time.monotonic()
        except Exception: ended = None
        _trace(result, phase, label + '_write_end',
               write_start_monotonic_s=started,
               write_end_monotonic_s=ended, write_completed=completed)


def cleanup_port(port):
    result = {}
    # FramePort refuses further opcodes if a write made framing ambiguous.
    for name, command in (('zero', ZERO), ('power', POWER)):
        try:
            write(port, command)
            result[name + '_written'] = True
        except Exception as error:
            result[name + '_written'] = False
            result[name + '_error'] = str(error)
    result['physical_power_off_confirmed'] = False
    return result


def fsync_directory(path):
    fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


def atomic_json(path, data):
    temporary = path.with_name(path.name + '.' + str(os.getpid()) + '.tmp')
    with temporary.open('w') as stream:
        json.dump(data, stream, allow_nan=False); stream.flush(); os.fsync(stream.fileno())
    temporary.replace(path)
    fsync_directory(path.parent)


def arm_latch(run_id):
    # Create exclusively while holding the serial lease; even a failed write
    # leaves a refusing interlock rather than allowing another nonzero command.
    fd = os.open(str(FAULT), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, 'w') as stream:
        json.dump({'run_id': run_id, 'event': 'movement_in_progress', 'pid': os.getpid()}, stream)
        stream.flush(); os.fsync(stream.fileno())
    fsync_directory(FAULT.parent)


def clear_owned_latch(run_id):
    if json.loads(FAULT.read_text()).get('run_id') != run_id:
        raise RuntimeError('Movement interlock ownership changed; do not re-arm')
    FAULT.unlink()
    fsync_directory(FAULT.parent)


def persist_reading(result, state, sampled_at, run_id=None):
    event = ('low_battery_shutdown' if result.get('low_battery') else
             'movement_cancelled' if result.get('cancelled') and result.get('stop_verified') else
             'movement_fault' if result.get('error') else
             'movement_complete' if result.get('command_sent') else 'battery_check')
    snapshot = dict(sampled_at=sampled_at, event=event, result=result,
                    battery=({k: state[k] for k in ('voltage_mv', 'charge_mah', 'capacity_mah')}
                             if state is not None else None))
    atomic_json(LATEST, snapshot)
    cleanup_ok = (result.get('cleanup', {}).get('zero_written') and
                  result.get('cleanup', {}).get('power_written'))
    accepted_stop = (result.get('passed') or
                     (result.get('cancelled') and result.get('stop_verification')))
    if run_id and accepted_stop and result.get('stop_verified') and cleanup_ok:
        # Only this completed run's in-progress latch may be cleared. Real
        # faults and old interlocks are never automatically re-armed.
        clear_owned_latch(run_id)
    elif result.get('error') and (run_id or not FAULT.exists()):
        snapshot['run_id'] = run_id
        atomic_json(FAULT, snapshot)


def require_power_healthy():
    health = json.loads(POWER_HEALTH.read_text())
    stamp = health.get('sampled_at'); voltage = health.get('voltage_v')
    if (type(stamp) not in (int, float) or not 0 <= time.time()-stamp <= .5 or
        health.get('valid') is not True or type(voltage) not in (int, float) or
        type(health.get('failures')) is not int or health['failures'] != 0 or
        not 17.3 < voltage <= 23.5 or health.get('movement_inhibited') is not False or
        health.get('shutdown_requested') is not False):
        raise Cancelled('M18 power guard stale, invalid, or motion inhibited (17.3 V cutoff)')


def ensure_parent(connection, check_voltage=False):
    if _STOP_CHANNEL is not None and _STOP_CHANNEL.poll():
        raise Cancelled('Manual STOP requested')
    if _INTERRUPTED:
        raise Cancelled('Supervisor interrupt requested')
    if connection.poll():
        try:
            message = connection.recv()
        except EOFError:
            raise Cancelled('Supervisor connection lost')
        if message != {'action': 'continue'}:
            raise Cancelled('Supervisor requested stop')
    if POWER_CUTOFF.exists():
        raise Cancelled('Nano power cutoff requested')
    if MOTION_CUTOFF.exists():
        raise Cancelled('M18 movement cutoff requested (17.3 V)')
    if check_voltage: require_power_healthy()


def perform_pulse(connection, port, direction, duration_ms, state, result, events=None):
    """Existing bounded pulse on an already leased, verified SAFE port.

    Caller owns a durable in-progress latch and all final cleanup. Optional
    events are the sole owner's private nonblocking telemetry emitter, never
    a drive authority. No serial ownership or power transitions happen here.
    """
    command = validate_profile(direction, duration_ms)
    result['before'] = state
    _trace(result, 'before', 'snapshot_readback', counts=state.get('counts'))
    arm_deadline = time.monotonic() + duration_ms / 1000 + .25
    connection.send({'event': 'armed', 'deadline': arm_deadline})
    if not connection.poll(.15) or connection.recv() != {'action': 'go'}:
        raise Cancelled('No timely supervisor GO')
    if time.monotonic() + duration_ms / 1000 + .05 >= arm_deadline:
        raise Cancelled('GO too late; no nonzero command sent')
    ensure_parent(connection, check_voltage=True)
    started = time.monotonic()
    deadline = started + duration_ms / 1000
    port.timeout = .065
    try:
        result['command_sent'] = True  # A failed write may still transmit bytes.
        write(port, command)
        result['motion_started_at_s'] = time.time()
        _STOP_CHANNEL.commanded_phase = 'motion_command_sent'
        if events is not None:
            events.send('start', counts=state['counts'], command=PROFILES[direction],
                        mode=state['mode'], safety_clear=True)
        notify_motion(connection, {'event':'started','time':started,'deadline':deadline})
        while time.monotonic() < deadline - .05:
            ensure_parent(connection, check_voltage=True)
            remaining = deadline - time.monotonic()
            if remaining > .17:
                state = _traced_query(result, 'active', query_motion,
                                      port, PROFILES[direction])
                result['active_samples'].append(state)
                if events is not None:
                    events.send('sample', counts=state['counts'], mode=state['mode'],
                                requested=state['requested'], safety_clear=True)
            time.sleep(max(0, min(.01, deadline - .05 - time.monotonic())))
    finally:
        _traced_write(result, 'stopping', port, ZERO, 'zero')
        _STOP_CHANNEL.commanded_phase = 'stop_command_sent'
        stopped = time.monotonic()
        result['elapsed_to_stop_ms'] = round((stopped - started) * 1000, 1)
        if events is not None: events.send('stop')
        notify_motion(connection, {'event':'stopped','time':stopped})
    if stopped - deadline > .010:
        raise RuntimeError('Movement stop deadline missed by over 10 ms')
    if not result['active_samples']:
        raise RuntimeError('No in-motion safety readings')
    port.timeout = .2
    def sample_counts():
        nonlocal state
        ensure_parent(connection)
        state = _traced_query(result, 'settling', query, port, 2)
        result['after'] = state
        if events is not None:
            events.send('sample', counts=state['counts'], mode=state['mode'],
                        requested=state['requested'], safety_clear=True)
        return state['counts']
    _, history = wait_for_settle(sample_counts, timeout=1.2)
    result['settled_count_samples'] = history
    result['encoder_delta_unsigned'] = [((b-a) % 65536) for a,b in
                                      zip(result['before']['counts'], state['counts'])]
    if any(v <= 0 or v > 200 for v in result['encoder_delta_unsigned']):
        raise RuntimeError('Unexpected or absent wheel encoder response')
    if max(result['encoder_delta_unsigned']) / min(result['encoder_delta_unsigned']) > 1.35:
        raise RuntimeError('Wheel response imbalance exceeds commissioning limit')
    result['passed'] = True
    result['stop_verified'] = True
    _trace(result, 'final', 'stop_readback_verified', counts=state.get('counts'))
    _STOP_CHANNEL.commanded_phase = 'stop_readback_verified'
    return state


def execute_owner(connection, direction, duration_ms, battery_only=False):
    """Called only in the detached serial-owner worker, never by the UI."""
    global _STOP_CHANNEL
    result = dict(direction=direction, duration_ms=duration_ms, command_sent=False,
                  autonomy_enabled=False, active_samples=[], cancelled=False)
    lease = Ownership(); port = None; verified = False; leased = False; state = None; sampled_at = None; run_id = None
    try:
        if not Path('/etc/toto/no-firmware-writes').is_file():
            raise RuntimeError('Firmware protection missing')
        if json.loads(Path('/etc/toto/sensors.json').read_text())['motion_enabled'] is not False:
            raise RuntimeError('Autonomy must remain disabled during commissioning')
        if not battery_only and FAULT.exists():
            raise RuntimeError('Movement fault latched; inspect before explicit re-arming')
        validate_profile(direction, duration_ms)
        lease.acquire(timeout=1); leased = True
        if not battery_only and FAULT.exists():
            raise RuntimeError('Movement fault latched while waiting for serial ownership')
        if not battery_only:
            _STOP_CHANNEL = StopServer()
        ensure_parent(connection, check_voltage=not battery_only)
        if not battery_only:
            subprocess.run(['systemctl', 'is-active', '--quiet', 'toto-nano-power-guard.service'], check=True, timeout=.5)
        port = FramePort(open_port())
        validate_fd(port.fileno(), IDENTITY); verified = True
        connection.send({'event': 'owner_ready', 'pid': os.getpid()})
        write(port, bytes((128,)))  # Passive only, never cleaning.
        time.sleep(1.0); port.reset_input_buffer()
        ensure_parent(connection, check_voltage=not battery_only)
        state = query(port, 1); sampled_at = time.time()
        for _ in range(2):
            time.sleep(.1); ensure_parent(connection, check_voltage=not battery_only)
            state = query(port, 1, state['counts']); sampled_at = time.time()
        result['before'] = state
        if battery_only:
            result['battery_only'] = True
            return result
        write(port, SAFE); time.sleep(.1)
        state = query(port, 2, state['counts']); sampled_at = time.time()
        run_id = uuid.uuid4().hex
        arm_latch(run_id)
        # Check again after durable storage, which may have taken arbitrarily
        # long. No motion is armed based on a pre-fsync safety sample.
        ensure_parent(connection, check_voltage=True)
        state = query(port, 2, state['counts']); sampled_at = time.time()
        state = perform_pulse(connection, port, direction, duration_ms, state, result)
        sampled_at = time.time()
        return result
    except Cancelled as error:
        result.update(cancelled=True, error=str(error), passed=False)
        if port and verified and result['command_sent']:
            try:
                port.timeout = .2
                write(port, ZERO)
                def verify_stopped():
                    nonlocal state, sampled_at
                    state = query(port, 2); sampled_at = time.time()
                    result['after'] = state
                    return state['counts']
                _, history = wait_for_settle(verify_stopped, timeout=1.2)
                result['settled_count_samples'] = history
                result['stop_verification'] = state
                result['stop_verified'] = True
                _STOP_CHANNEL.commanded_phase = 'stop_readback_verified'
            except Exception as stop_error:
                result['stop_verification_error'] = str(stop_error)
        return result
    except LowBattery as error:
        state = error.state; sampled_at = time.time()
        result.update(low_battery=True, error=str(error), passed=False)
        return result
    except Exception as error:
        result.update(error=str(error), passed=False)
        if isinstance(error, TimeoutError) and not leased:
            result['busy'] = True
        return result
    finally:
        if port and verified:
            if _STOP_CHANNEL is not None: _STOP_CHANNEL.commanded_phase = 'cleanup'
            result['cleanup'] = cleanup_port(port)
            if not (result['cleanup']['zero_written'] and result['cleanup']['power_written']):
                result['passed'] = False
                result['error'] = 'Stop/power cleanup failed; physical intervention required'
        try:
            # Persist the fault before releasing ownership, then check the
            # interlock again inside the lease on the next explicit run.
            try:
                if leased: persist_reading(result, state, sampled_at, run_id)
            except Exception as error:
                result.update(health_snapshot_error=str(error), passed=False,
                              error='Health/interlock persistence failed; do not re-arm')
        finally:
            try:
                if port: port.close()
            finally:
                try:
                    if _STOP_CHANNEL is not None: _STOP_CHANNEL.close()
                finally:
                    _STOP_CHANNEL = None
                    lease.release()


def owner_main(connection, direction, duration_ms, battery_only):
    global _INTERRUPTED
    _INTERRUPTED = False
    os.setsid()  # Escape a supervisor shell timeout group; not a systemd cgroup.
    def interrupted(signum, frame):
        global _INTERRUPTED
        # Do not throw through cleanup or a partial serial write. The owner
        # notices this latch between its bounded reads and performs cleanup.
        _INTERRUPTED = True
    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGUSR1):
        signal.signal(signum, interrupted)
    try:
        result = execute_owner(connection, direction, duration_ms, battery_only)
        try: connection.send({'event': 'result', 'result': result})
        except (BrokenPipeError, EOFError): pass
    finally:
        connection.close()


def run(direction='forward', duration_ms=300, battery_only=False, cancel_after_ms=None):
    validate_profile(direction, duration_ms)
    if cancel_after_ms is not None and cancel_after_ms not in (80, 150):
        raise ValueError('Only bounded stop-test timings are allowed')
    context = multiprocessing.get_context('spawn')
    connection, child_connection = context.Pipe()
    child = context.Process(target=owner_main, args=(child_connection, direction, duration_ms, battery_only))
    child.start(); child_connection.close()
    events = []; end = time.monotonic() + 8; motor_guard = None; cancel_at = None; sent_cancel = False
    result = None
    try:
        while time.monotonic() < end:
            if connection.poll(.01):
                try: message = connection.recv()
                except EOFError: break
                events.append({k:v for k,v in message.items() if k != 'result'})
                if message['event'] == 'armed':
                    motor_guard = message['deadline']
                    if POWER_CUTOFF.exists():
                        connection.send({'action': 'stop'})
                        sent_cancel = True
                    else:
                        connection.send({'action': 'go'})
                elif message['event'] == 'started':
                    motor_guard = message['deadline']
                    if cancel_after_ms is not None:
                        cancel_at = message['time'] + cancel_after_ms / 1000
                elif message['event'] == 'stopped':
                    motor_guard = None
                elif message['event'] == 'result':
                    result = message['result']; break
            now = time.monotonic()
            if not sent_cancel and ((motor_guard is not None and now >= motor_guard) or
                                    (cancel_at is not None and now >= cancel_at)):
                connection.send({'action': 'stop'})
                try: os.kill(child.pid, signal.SIGUSR1)
                except ProcessLookupError: pass
                sent_cancel = True
        if result is None:
            raise RuntimeError('No complete owner result; movement must not be re-armed')
        result['supervisor_events'] = events
        result['stop_test_requested_ms'] = cancel_after_ms
        return result
    finally:
        child.join(timeout=.2)
        if child.is_alive():
            try: connection.send({'action': 'stop'}); os.kill(child.pid, signal.SIGUSR1)
            except (BrokenPipeError, ProcessLookupError): pass
        child.join(timeout=2)
        connection.close()
        if child.is_alive():
            raise RuntimeError('Serial owner did not finish cleanup; physical stop required')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--supervised-movement-test', action='store_true')
    parser.add_argument('--battery-only', action='store_true')
    parser.add_argument('--direction', choices=tuple(PROFILES), default='forward')
    parser.add_argument('--duration-ms', type=int, choices=(300, 500), default=300)
    parser.add_argument('--cancel-after-ms', type=int, choices=(80, 150))
    args = parser.parse_args()
    if args.supervised_movement_test == args.battery_only:
        parser.error('Choose exactly one explicit supervised movement or no-motion battery check')
    if args.battery_only and args.cancel_after_ms is not None:
        parser.error('Stop tests require an explicit supervised movement session')
    answer = run(args.direction, args.duration_ms, args.battery_only, args.cancel_after_ms)
    print(json.dumps(answer, allow_nan=False))
    if not args.battery_only and not answer.get('passed'):
        raise SystemExit(1)
    if args.battery_only and answer.get('error'):
        raise SystemExit(1)
