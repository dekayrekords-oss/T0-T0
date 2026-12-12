"""Query-only cliff flags/signals. No mode changes or actuator commands."""
import json
import argparse
import struct
import time
import serial
from serial_ownership import Ownership
from oi_snapshot import PACKETS,decode
from idle_encoder_watch import PORT

packets=PACKETS+(28,29,30,31,22,23,21)
request=bytes((149,len(packets))+packets)
parser=argparse.ArgumentParser()
parser.add_argument('--samples',type=int,default=60)
parser.add_argument('--interval',type=float,default=.5)
args=parser.parse_args()
if not 1<=args.samples<=3000 or not .2<=args.interval<=5:raise ValueError('Invalid diagnostic bounds')
for _ in range(args.samples):
    lease=Ownership();s=None
    try:
        lease.acquire(timeout=.1)
        s=serial.Serial(port=None,baudrate=115200,timeout=.2,write_timeout=.05,exclusive=True)
        s.dtr=False;s.rts=False;s.port=PORT;s.open();s.reset_input_buffer()
        assert s.write(request)==len(request)
        raw=s.read(27)
        if len(raw)!=27:raise RuntimeError('Expected 27 bytes, received {}'.format(len(raw)))
        state=decode(raw[:14]);v=struct.unpack('>5HhB',raw[14:])
        state.update(cliff_signals=v[:4],voltage_mv=v[4],current_ma=v[5],charging_state=v[6])
        print(json.dumps(dict(time_s=time.time(),raw=raw.hex(),state=state)),flush=True)
    except Exception as error:
        print(json.dumps(dict(time_s=time.time(),error=str(error))),flush=True)
    finally:
        if s:s.close()
        lease.release()
    time.sleep(args.interval)
