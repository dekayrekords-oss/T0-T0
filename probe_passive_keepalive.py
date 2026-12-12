"""Stationary six-minute passive-Start keepalive experiment. NO drive opcodes."""
import json
import time
import serial
from serial_ownership import Ownership
from oi_snapshot import REQUEST,SIZE,decode,require_safe
from idle_encoder_watch import PORT

result=dict(started_s=time.time(),duration_s=370,reads=0,keepalives=0,errors=[],count_changes=[],max_read_s=0.)
lease=Ownership();s=None
try:
    lease.acquire()
    s=serial.Serial(port=None,baudrate=115200,timeout=.2,write_timeout=.05,exclusive=True)
    s.dtr=False;s.rts=False;s.port=PORT;s.open();s.reset_input_buffer()
    s.write(REQUEST);initial=require_safe(decode(s.read(SIZE)),1)
    if initial['requested']!=(0,0):raise RuntimeError('Not stationary')
    previous=initial['counts'];next_keepalive=0.;end=time.monotonic()+result['duration_s']
    while time.monotonic()<end:
        started=time.monotonic()
        try:
            if started>=next_keepalive:
                # Start enters passive, never SAFE/FULL. Verify its effect below.
                if s.write(bytes([128]))!=1:raise RuntimeError('Short Start write')
                result['keepalives']+=1;next_keepalive=started+60
                time.sleep(.05)
            if s.write(REQUEST)!=len(REQUEST):raise RuntimeError('Short query write')
            state=require_safe(decode(s.read(SIZE)),1)
            if state['requested']!=(0,0):raise RuntimeError('Nonzero speed')
            result['reads']+=1
            if previous!=state['counts']:result['count_changes'].append([previous,state['counts']])
            previous=state['counts']
        except Exception as error:
            result['errors'].append(dict(elapsed_s=round(result['duration_s']-(end-time.monotonic()),2),reason=str(error)))
            s.reset_input_buffer()
        result['max_read_s']=max(result['max_read_s'],time.monotonic()-started)
        time.sleep(max(.02,.2-(time.monotonic()-started)))
finally:
    if s:s.close()
    lease.release()
print(json.dumps(result))
