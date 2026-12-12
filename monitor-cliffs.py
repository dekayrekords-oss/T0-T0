"""Stationary passive cliff-sensor transitions; no actuator commands."""
import json
import signal
import time
import serial

def stop(*_):
    raise KeyboardInterrupt

signal.signal(signal.SIGTERM, stop)
names = ('left', 'front_left', 'front_right', 'right')
seen = dict.fromkeys(names, False)
returned = dict.fromkeys(names, False)
s = serial.Serial(port=None, baudrate=115200, timeout=1, write_timeout=1, exclusive=True)
s.dtr = False
s.rts = False
s.port = '/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'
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
        raw = s.read(1)
        if len(raw) != 1:
            raise RuntimeError('Sensor timeout; stopping')
        return raw[0]

    def read_cliffs():
        if query(35) != 1:
            raise RuntimeError('Passive mode not confirmed; stopping')
        values = dict(zip(names, [query(p) for p in (9, 10, 11, 12)]))
        if any(v not in (0, 1) for v in values.values()):
            raise RuntimeError('Invalid cliff response; stopping')
        return values

    initial = read_cliffs()
    print(json.dumps({'baseline': initial}), flush=True)
    if any(initial.values()):
        raise RuntimeError('Floor baseline not clear. Leave robot supported and inspect floor/sensors.')
    print('LISTENING for 150 seconds; all four cliff flags clear; passive mode', flush=True)
    start = time.monotonic()
    previous = None
    while time.monotonic()-start < 150:
        values = read_cliffs()
        for name, active in values.items():
            if active:
                seen[name] = True
            elif seen[name]:
                returned[name] = True
        if values != previous:
            print(json.dumps({'seconds': round(time.monotonic()-start, 1), 'cliff_detected': values}), flush=True)
            previous = values
        if all(returned.values()) and not any(values.values()):
            break
        time.sleep(0.15)
    print(json.dumps({'cliff_and_floor_return_observed': returned,
                      'no_motion_commands_sent': True}), flush=True)
except KeyboardInterrupt:
    print('Monitor stopped by operator', flush=True)
finally:
    s.close()
    print('Serial port closed', flush=True)
