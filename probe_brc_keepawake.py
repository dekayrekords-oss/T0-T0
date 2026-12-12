"""Bounded stationary RTS/BRC experiment; never sends actuator/mode opcodes.

Only for the identified official later-revision iRobot cable. RTS asserted
drives the FTDI active-low RTS# / BRC line low; hardware flow control stays off.
The normal watcher must be stopped, and the existing map must stay halted.
"""
import argparse
import json
import signal
import time
import serial
from idle_encoder_watch import PORT
from oi_snapshot import REQUEST,SIZE,decode,require_safe
from serial_ownership import Ownership


class WakePulse:
    def __init__(self,now):
        self.next_due=now;self.release_at=None;self.count=0

    def update(self,port,now):
        if self.release_at is not None:
            if now>=self.release_at:
                port.rts=False;self.release_at=None
                return 'released'
        elif now>=self.next_due:
            port.rts=True;self.release_at=now+1.05;self.next_due=now+60.
            self.count+=1
            return 'asserted'


def checked_query(port,baseline=None):
    if port.write(REQUEST)!=len(REQUEST):raise RuntimeError('Short query write')
    raw=port.read(SIZE)
    try:
        state=require_safe(decode(raw),1)
        if state['requested']!=(0,0):raise RuntimeError('Nonzero requested speed')
        if baseline is not None and state['counts']!=baseline:
            raise RuntimeError('Encoder counts changed from {} to {}'.format(baseline,state['counts']))
        return state
    except RuntimeError as error:
        raise RuntimeError('{}; raw={}'.format(error,raw.hex()))


def run(port,duration,emit):
    baseline=None
    for _ in range(3):
        state=checked_query(port,baseline);baseline=state['counts'];time.sleep(.2)
    started=time.monotonic();pulse=WakePulse(started);reads=0;next_progress=started
    emit(dict(event='baseline',time_s=time.time(),counts=baseline,mode=state['mode']))
    try:
        while time.monotonic()-started<duration:
            now=time.monotonic()
            edge=pulse.update(port,now)
            if edge:emit(dict(event='brc_'+edge,time_s=time.time(),pulse=pulse.count))
            state=checked_query(port,baseline);reads+=1
            if time.monotonic()-now>.55:raise RuntimeError('Query exceeded freshness budget')
            if now>=next_progress:
                emit(dict(event='progress',elapsed_s=round(now-started,2),reads=reads,
                          pulses=pulse.count,counts=state['counts'],mode=state['mode']))
                next_progress=now+60
            time.sleep(max(.01,.2-(time.monotonic()-now)))
        result=dict(event='complete',passed=True,duration_s=round(time.monotonic()-started,2),
                    reads=reads,pulses=pulse.count,counts=baseline)
        emit(result)
        return result
    except Exception as error:
        emit(dict(event='failed',time_s=time.time(),elapsed_s=round(time.monotonic()-started,2),
                  reads=reads,pulses=pulse.count,error=str(error)))
        raise
    finally:
        port.rts=False


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--duration',type=int,choices=(20,420),required=True)
    args=parser.parse_args()
    def interrupted(signum,frame):raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM,interrupted)
    lease=Ownership();port=None
    try:
        lease.acquire()
        port=serial.Serial(port=None,baudrate=115200,timeout=.2,write_timeout=.05,
                           exclusive=True,rtscts=False,dsrdtr=False,xonxoff=False)
        port.dtr=False;port.rts=False;port.port=PORT;port.open();port.reset_input_buffer()
        run(port,args.duration,lambda v:print(json.dumps(v),flush=True))
    finally:
        if port:
            try:port.rts=False
            finally:port.close()
        lease.release()


if __name__=='__main__':main()
