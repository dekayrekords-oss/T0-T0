"""Bounded passive wheel-drop observation; no actuator commands."""
import json
import signal
import time
import serial

signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
port = '/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'
s = serial.Serial(port=None, baudrate=115200, timeout=1, write_timeout=1, exclusive=True)
s.dtr = False
s.rts = False
s.port = port
seen = {'right': False, 'left': False}
returned = {'right': False, 'left': False}
try:
    s.open()
    s.reset_input_buffer()
    s.write(bytes([128]))
    s.flush()
    time.sleep(0.3)
    s.reset_input_buffer()
    def query(packet):
        s.write(bytes([142, packet]))
        s.flush()
        data = s.read(1)
        if len(data) != 1:
            raise RuntimeError('Sensor timeout; stopping')
        return data[0]
    if query(35) != 1:
        raise RuntimeError('Passive mode not confirmed')
    initial = query(7)
    if initial & 12:
        raise RuntimeError('Drive-wheel drop already asserted. Put both wheels on the floor first.')
    print('LISTENING: both drive-wheel drop flags clear; passive mode, 150-second limit', flush=True)
    start = time.monotonic()
    previous = None
    while time.monotonic()-start < 150:
        if query(35) != 1:
            raise RuntimeError('Mode changed; stopping')
        bits = query(7)
        state = {'right': bool(bits & 4), 'left': bool(bits & 8)}
        for side, dropped in state.items():
            if dropped:
                seen[side] = True
            elif seen[side]:
                returned[side] = True
        if bits != previous:
            print(json.dumps({'seconds': round(time.monotonic()-start, 1), 'raw_bits': bits,
                              'right_wheel_dropped': state['right'], 'left_wheel_dropped': state['left']}), flush=True)
            previous = bits
        if all(returned.values()) and not bits & 12:
            break
        time.sleep(0.1)
    print(json.dumps({'drop_and_return_observed': returned, 'no_motion_commands_sent': True}), flush=True)
except KeyboardInterrupt:
    print('Monitor stopped by operator', flush=True)
finally:
    s.close()
    print('Serial port closed', flush=True)
