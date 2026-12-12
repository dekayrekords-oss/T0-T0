"""Two-minute stationary passive sensor test. Never commands actuators."""
import json
import time
import serial

port = '/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'
s = serial.Serial(port=None, baudrate=115200, timeout=1, write_timeout=1, exclusive=True)
s.dtr = False
s.rts = False
s.port = port
events = []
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
            raise RuntimeError('Sensor timeout; stopping test')
        return data[0]
    if query(35) != 1:
        raise RuntimeError('Passive mode not confirmed; stopping')
    start = time.monotonic()
    previous = None
    print('LISTENING for 120 seconds; passive mode; no motion commands', flush=True)
    while time.monotonic() - start < 120:
        if query(35) != 1:
            raise RuntimeError('Mode changed; stopping test')
        bits = query(7)
        if bits != previous:
            event = {'seconds': round(time.monotonic()-start, 1), 'raw_bits': bits,
                     'right_bumper': bool(bits & 1), 'left_bumper': bool(bits & 2),
                     'wheel_drop_bits': bits & 28}
            events.append(event)
            print(json.dumps(event), flush=True)
            previous = bits
        time.sleep(0.1)
    for name in ('left_bumper', 'right_bumper'):
        pressed = False
        released_after = False
        for event in events:
            if event[name]:
                pressed = True
            elif pressed:
                released_after = True
        print('{}: {}'.format(name, 'PRESS AND RELEASE OBSERVED' if released_after else 'NOT FULLY VERIFIED'), flush=True)
    print('TEST COMPLETE; serial port closed; no motion commands sent', flush=True)
finally:
    s.close()
