"""One supervised 0.5-second, 50 mm/s SAFE-mode test. Not an independent watchdog."""
import signal
import os
import struct
import sys
import threading
import time
import serial
from encoder_settle import wait_for_settle
from odom_events import Events
from oi_snapshot import REQUEST, SIZE, decode, require_safe
from serial_ownership import Ownership

PORT = '/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'
ZERO = bytes([145, 0, 0, 0, 0])

def run(turn=False, right_only=False, left_only=False, reverse_left=False, reverse_right=False, turn_right=False):
    s = serial.Serial(port=None, baudrate=115200, timeout=0.05, write_timeout=0.05, exclusive=True)
    s.dtr = False
    s.rts = False
    s.port = PORT
    lock = threading.RLock()
    stopped = threading.Event()
    timer = None
    entered_safe = False
    moving = False
    events = Events()
    complete = False
    enc_after = None
    started = None
    first_stop_elapsed = None
    mapping_identity = None
    ownership = Ownership()
    def interrupted(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    def write(data):
        with lock:
            if s.write(data) != len(data):
                raise RuntimeError('Short write')
    def query(packet, length=1, signed=False):
        with lock:
            write(bytes([142, packet]))
            raw = s.read(length)
            if len(raw) != length:
                raise RuntimeError('Sensor timeout for packet {}'.format(packet))
            return int.from_bytes(raw, 'big', signed=signed)
    def safe_sensors(expected):
        with lock:
            write(REQUEST)
            return require_safe(decode(s.read(SIZE)), expected)
    def stop():
        nonlocal first_stop_elapsed
        with lock:
            write(ZERO)
            if started is not None and first_stop_elapsed is None:
                first_stop_elapsed = time.monotonic()-started
            stopped.set()
            if moving:
                events.send('stop')
        print('ZERO wheel command sent', flush=True)
    try:
        if os.environ.get('TOTO_REQUIRE_MAPPING') == '1':
            from mapping_preflight import check
            mapping_identity = check()
        ownership.acquire(timeout=1)
        s.open()
        s.reset_input_buffer()
        write(bytes([128]))
        time.sleep(0.3)
        s.reset_input_buffer()
        initial_state=safe_sensors(1)
        if initial_state['requested'] != (0,0):
            raise RuntimeError('Nonzero speed before test')
        events.prepare(initial_state['counts'])
        for _ in range(14):
            time.sleep(0.15)
            safe_sensors(1)
        if query(34) != 0:
            raise RuntimeError('Charging source detected; remove from dock/charger before testing')
        voltage = query(22, 2)
        if not 12000 <= voltage <= 18000:
            raise RuntimeError('Unexpected battery voltage: {}'.format(voltage))
        write(bytes([131]))
        entered_safe = True
        time.sleep(0.1)
        safe_sensors(2)
        # Reset accumulated distance/angle immediately before this single test.
        print('Discarded prior odometry: distance={}, angle={}'.format(
            query(19, 2, True), query(20, 2, True)), flush=True)
        enc_before = safe_sensors(2)['counts']
        print('Encoder counts before (43 left, 44 right): {}'.format(enc_before), flush=True)
        right, left = (-50, 0) if reverse_right else ((0, -50) if reverse_left else ((0, 50) if left_only else ((50, 0) if right_only else ((50, -50) if turn else (50, 50)))))
        if turn_right:
            right, left = -50, 50
        if mapping_identity is not None:
            check(mapping_identity, preparing=True)
        print('SAFE mode confirmed; sensors clear; right {}, left {} mm/s for 0.5 s nominal'.format(
            right, left), flush=True)
        samples = []
        # Local timer does not depend on SSH remaining connected. It cannot protect
        # against host/power/USB failure and is not an independent safety device.
        with lock:
            write(bytes([145]) + struct.pack('>hh', right, left))
            moving = True
            started = time.monotonic()
            timer = threading.Timer(0.5, stop)
            timer.start()
            events.send('start', counts=enc_before, command=(left,right), mode=2, safety_clear=True)
        while not stopped.is_set():
            remaining = 0.5-(time.monotonic()-started)
            if remaining <= .06:
                # Reserve the deadline window for stopping, not another read.
                stopped.wait(max(0,remaining))
                if not stopped.is_set():
                    stop()
                break
            if not stopped.is_set():
                # Hold command lock through the short snapshot, so stop cannot
                # split its speed/count readings; serial timeouts remain bounded.
                with lock:
                    state=safe_sensors(2)
                    counts,requested=state['counts'],state['requested']
                    samples.append((round(time.monotonic()-started,3),counts,requested))
                    events.send('sample',counts=counts,requested=requested,mode=2,safety_clear=True)
            stopped.wait(0.025)
        print('Timed stop issued; physical movement/stopping requires observer confirmation', flush=True)
        def stopped_counts():
            with lock:
                state=safe_sensors(2)
                if state['requested'] != (0,0):
                    raise RuntimeError('Zero-speed readback not confirmed')
                events.send('sample',counts=state['counts'],requested=(0,0),mode=2,safety_clear=True)
                return state['counts']
        enc_after, settle_history = wait_for_settle(stopped_counts)
        print('Stopped encoder stability samples: {}'.format(settle_history), flush=True)
        print('First zero-speed write completed at {:.4f} s (host timing, not measured physical stop)'.format(first_stop_elapsed), flush=True)
        enc_delta = tuple((a - b + 32768) % 65536 - 32768
                          for a, b in zip(enc_after, enc_before))
        print('Encoder counts after (43 left, 44 right): {}; deltas: {}'.format(
            enc_after, enc_delta), flush=True)
        print('Test odometry raw: distance={}, angle={}'.format(
            query(19, 2, True), query(20, 2, True)), flush=True)
        print('Samples (seconds, (packet43 left, packet44 right), (requested_left, requested_right)): {}'.format(samples), flush=True)
        complete = True
    except BaseException:
        events.send('error')
        raise
    finally:
        if timer:
            timer.cancel()
            timer.join(timeout=1)
        try:
            if s.is_open and entered_safe:
                stop()
                write(bytes([128]))
                time.sleep(0.1)
                if query(35) != 1:
                    raise RuntimeError('Return to passive mode unverified')
                print('PASSIVE mode verified; serial port closing', flush=True)
                if complete:
                    final_state=safe_sensors(1)
                    events.send('finish',counts=final_state['counts'],requested=final_state['requested'],mode=1,safety_clear=True)
        finally:
            s.close()
            ownership.release()
            events.close()

if __name__ == '__main__':
    if sys.argv[1:] not in (['--run-cleared-test'], ['--run-cleared-turn-test'], ['--run-cleared-right-wheel-test'], ['--run-cleared-left-wheel-test'], ['--run-cleared-left-reverse-test'], ['--run-cleared-right-reverse-test'], ['--run-cleared-right-turn-test']):
        raise SystemExit('Requires explicit cleared-test flag after operator clearance')
    run(turn=sys.argv[1] == '--run-cleared-turn-test',
        right_only=sys.argv[1] == '--run-cleared-right-wheel-test',
        left_only=sys.argv[1] == '--run-cleared-left-wheel-test',
        reverse_left=sys.argv[1] == '--run-cleared-left-reverse-test',
        reverse_right=sys.argv[1] == '--run-cleared-right-reverse-test',
        turn_right=sys.argv[1] == '--run-cleared-right-turn-test')
