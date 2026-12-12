"""Query-only persistent-port comparison. Run with idle service stopped."""
import json
import time
import serial
from serial_ownership import Ownership
from oi_snapshot import REQUEST,SIZE,decode,require_safe
from idle_encoder_watch import PORT

lease=Ownership();s=None
result=dict(reads=0,errors=[],late_replies=0,count_changes=[],max_read_s=0.,duration_s=180)
try:
    lease.acquire()
    s=serial.Serial(port=None,baudrate=115200,timeout=.2,write_timeout=.05,exclusive=True)
    s.dtr=False;s.rts=False;s.port=PORT;s.open();s.reset_input_buffer()
    previous=None;end=time.monotonic()+result['duration_s']
    while time.monotonic()<end:
        started=time.monotonic()
        try:
            if s.write(REQUEST)!=len(REQUEST):raise RuntimeError('Short query write')
            raw=s.read(SIZE)
            if not raw:result['late_replies']+=1;raw=s.read(SIZE)
            state=require_safe(decode(raw),1)
            if state['requested']!=(0,0):raise RuntimeError('Nonzero speed')
            result['reads']+=1
            if previous is not None and previous!=state['counts']:result['count_changes'].append([previous,state['counts']])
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
