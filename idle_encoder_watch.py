"""Passive queries only, with one bounded reopen on a completely missing reply."""
import json
import logging
from logging.handlers import RotatingFileHandler
import time
import serial
from serial_ownership import Ownership
from oi_snapshot import REQUEST,SIZE,decode,require_safe
from odom_events import Events

PORT='/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'

def read_idle():
    lease=Ownership()
    s=None
    try:
        lease.acquire(timeout=0)
        started=time.monotonic()
        for attempt in range(2):
            s=serial.Serial(port=None,baudrate=115200,timeout=.2,write_timeout=.05,exclusive=True)
            s.dtr=False;s.rts=False;s.port=PORT
            s.open();s.reset_input_buffer()
            if s.write(REQUEST)!=len(REQUEST):raise RuntimeError('Short query write')
            raw=s.read(SIZE)
            if not raw and attempt==0:
                s.close();s=None
                continue  # No partial/bad/safety packet is ever retried.
            state=decode(raw)
            try:
                require_safe(state,1)
            except RuntimeError as error:
                # Preserve the exact safety input; do not retry or suppress it.
                raise RuntimeError('{}; raw={} state={}'.format(error,raw.hex(),json.dumps(state,sort_keys=True)))
            if state['requested']!=(0,0):raise RuntimeError('Nonzero idle speed readback')
            if time.monotonic()-started>.55:raise RuntimeError('Idle recovery exceeded freshness budget')
            state['reconnects']=attempt
            state['late_reply']=bool(attempt)  # Compatibility for older probe scripts.
            return state
    finally:
        if s:s.close()
        lease.release()

def main():
    # sg selects an existing group first; then forbid gaining any privileges.
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True)
    libc.prctl.argtypes=[ctypes.c_int]+[ctypes.c_ulong]*4
    libc.prctl.restype=ctypes.c_int
    if libc.prctl(38,1,0,0,0)!=0:
        raise OSError(ctypes.get_errno(),'Cannot set no-new-privileges')
    events=Events()
    logger=logging.getLogger('idle_serial');logger.setLevel(logging.INFO)
    handler=RotatingFileHandler('/home/robot/robot-setup/logs/idle-serial-health.log',maxBytes=200000,backupCount=2)
    logger.addHandler(handler)
    health=dict(reads=0,reconnects=0,errors=0,last_error=None,max_read_s=0.)
    last_log=0.
    try:
        while True:
            started=time.monotonic()
            try:
                state=read_idle()
                health['reads']+=1;health['reconnects']+=state['reconnects']
                health['max_read_s']=round(max(health['max_read_s'],time.monotonic()-started),4)
                if state['reconnects']:
                    logger.warning(json.dumps(dict(time_s=time.time(),event='empty_reply_recovered_by_reopen',health=health)))
                events.send('idle',counts=state['counts'],requested=state['requested'],
                            mode=state['mode'],safety_clear=True,serial_health=health)
            except TimeoutError:
                pass  # Test owns serial; its prepare/start/finish events cover handoff.
            except (OSError,serial.SerialException,RuntimeError) as error:
                health['errors']+=1;health['last_error']=str(error)[:160]
                events.send('idle_fault',reason=health['last_error'],serial_health=health)
                if health['errors']==1 or time.monotonic()-last_log>30:
                    logger.warning(json.dumps(dict(time_s=time.time(),event='query_fault',health=health)));last_log=time.monotonic()
            if time.monotonic()-last_log>60:
                logger.info(json.dumps(dict(time_s=time.time(),event='status',health=health)));last_log=time.monotonic()
            time.sleep(max(.02,.2-(time.monotonic()-started)))
    finally:events.close();handler.close();logger.removeHandler(handler)

if __name__=='__main__':main()
