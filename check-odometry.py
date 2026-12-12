"""Stationary, passive OI distance/angle response check; no motor commands."""
import json
import time
import serial

PORT = '/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'
s = serial.Serial(port=None, baudrate=115200, timeout=1, write_timeout=1,
                  rtscts=False, dsrdtr=False, exclusive=True)
s.dtr = False
s.rts = False
s.port = PORT

def query(packet, length, signed=False):
    s.write(bytes([142, packet]))
    s.flush()
    data = s.read(length)
    if len(data) != length:
        raise RuntimeError('Incomplete response to packet {}'.format(packet))
    return int.from_bytes(data, 'big', signed=signed)

try:
    s.open()
    s.reset_input_buffer()
    s.write(bytes([128]))
    s.flush()
    time.sleep(0.3)
    s.reset_input_buffer()
    if query(35, 1) != 1:
        raise RuntimeError('Expected passive mode')
    # Reading these incremental packets clears their accumulated values.
    print(json.dumps({'initial_distance_raw': query(19, 2, True),
                      'initial_angle_raw': query(20, 2, True)}), flush=True)
    samples = []
    for _ in range(10):
        time.sleep(0.2)
        samples.append([query(19, 2, True), query(20, 2, True)])
    mode = query(35, 1)
    print(json.dumps({'distance_angle_raw_samples': samples, 'oi_mode': mode,
                      'bumps_wheeldrops': query(7, 1),
                      'voltage_mV': query(22, 2)}), flush=True)
    if mode != 1:
        raise RuntimeError('Mode changed during check')
    print('Passive response check complete; moving odometry not yet validated.')
finally:
    s.close()
