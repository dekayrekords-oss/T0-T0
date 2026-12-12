"""Explicit, time-bounded stationary SAFE session. No nonzero drive command.

SAFE prevents the passive sleep transition without disabling cliff/wheel-drop
protection. Any fault ends the session with power-down; it never re-arms
automatically. This is a software shutdown, not battery isolation.
"""
import struct
import time
import serial
from serial_ownership import Ownership
from oi_snapshot import PACKETS,decode,require_safe

PORT='/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'
REQUEST=bytes((149,len(PACKETS)+6)+PACKETS+(22,23,24,25,26,34))
SIZE=24
SAFE=bytes((131,));ZERO=bytes((145,0,0,0,0))
POWER=bytes((133,))
LOW_CHARGE_FRACTION=.20
LOW_VOLTAGE_MV=13000

class SessionExpired(RuntimeError):
    pass

class LowBattery(RuntimeError):
    def __init__(self,message,state):
        super().__init__(message)
        self.state=dict(state)

def write(port,data):
    if port.write(data)!=len(data):raise RuntimeError('Short serial write')

def query(port,mode,counts=None):
    started=time.monotonic();write(port,REQUEST);raw=port.read(SIZE)
    if len(raw)!=SIZE:raise RuntimeError('Incomplete stationary snapshot: {} of {} bytes'.format(len(raw),SIZE))
    try:
        state=require_safe(decode(raw[:14]),mode)
        if state['requested']!=(0,0):raise RuntimeError('Nonzero stationary speed readback')
        if counts is not None and state['counts']!=counts:raise RuntimeError('Uncommanded encoder change')
        v,current,temp,charge,capacity,source=struct.unpack('>HhbHHB',raw[14:])
        state.update(voltage_mv=v,current_ma=current,temperature_c=temp,
                     charge_mah=charge,capacity_mah=capacity,charging_source=source)
        if source:raise RuntimeError('Charging source present; stationary SAFE session refused')
        # Conservative test-session limits, not a calibrated state-of-charge estimate.
        if v>18000:raise RuntimeError('Battery voltage outside stationary session limits')
        if not 0<=temp<=45:raise RuntimeError('Battery temperature outside stationary session limits')
        if capacity<=0 or charge>capacity*1.2:
            raise RuntimeError('Invalid battery charge estimate')
        if time.monotonic()-started>.55:raise RuntimeError('Stationary snapshot too slow')
        if v<=LOW_VOLTAGE_MV or charge<=capacity*LOW_CHARGE_FRACTION:
            raise LowBattery('Low battery: {:.1f}% reported, {:.2f} V; power-down required'.format(
                100.*charge/capacity,v/1000.),state)
        return state
    except LowBattery as error:
        raise LowBattery('{}; raw={}'.format(error,raw.hex()),error.state)
    except RuntimeError as error:
        raise RuntimeError('{}; raw={}'.format(error,raw.hex()))

def open_port():
    p=serial.Serial(port=None,baudrate=115200,timeout=.2,write_timeout=.05,
                    exclusive=True,rtscts=False,dsrdtr=False,xonxoff=False)
    p.dtr=False;p.rts=False;p.port=PORT
    try:p.open();p.reset_input_buffer();return p
    except BaseException:p.close();raise

class Session:
    def __init__(self,duration_s=3600):
        if not 10<=duration_s<=3600:raise ValueError('Session must be bounded to 10–3600 seconds')
        self.duration=duration_s;self.deadline=None;self.counts=None;self.entered=False
        self.faulted=False;self.last=None;self.lease=None
        self.needs_shutdown=False;self.shutdown_sent=False

    def start(self):
        if self.entered or self.faulted:raise RuntimeError('Session cannot be re-armed')
        lease=Ownership();p=None
        try:
            lease.acquire(timeout=1);self.lease=lease;p=open_port();self.needs_shutdown=True
            initial=None
            for _ in range(3):
                initial=query(p,1,None if initial is None else initial['counts']);time.sleep(.1)
            self.counts=initial['counts']
            # Mark ownership before the write, so partial/failed entry also cleans up.
            self.entered=True;write(p,SAFE);time.sleep(.1)
            self.last=query(p,2,self.counts);self.deadline=time.monotonic()+self.duration
            return self.last
        except BaseException:
            self.faulted=True
            try:
                if p and self.needs_shutdown:
                    self._power_down(p);self.entered=False;self.needs_shutdown=False
                    self.shutdown_sent=True
            finally:
                lease.release();self.lease=None
            raise
        finally:
            if p:p.close()

    def sample(self):
        if not self.entered or self.faulted:raise RuntimeError('Stationary session inactive')
        if time.monotonic()>=self.deadline:
            self.faulted=True;raise SessionExpired('Stationary session time limit reached')
        p=None
        try:
            p=open_port()
            self.last=query(p,2,self.counts)
            self.last['remaining_s']=max(0,round(self.deadline-time.monotonic(),1))
            return self.last
        except BaseException:
            self.faulted=True;raise
        finally:
            if p:p.close()

    def _power_down(self,p):
        # A zero-only stop is permitted for cleanup; there are no motion APIs here.
        # Try power-down even if the preliminary stop write fails. Power (133)
        # is documented for Roomba 500, and never starts cleaning or docking.
        try:write(p,ZERO)
        finally:
            write(p,POWER)
            p.flush()
        # No Start, SAFE, BRC pulses, or readback after power-down. The OI has
        # no power-off acknowledgement; a successful write is not proof of
        # physical power isolation. Stop-post retries a failed serial cleanup.

    def close(self):
        if not self.entered and not self.needs_shutdown:return
        lease=self.lease or Ownership();p=None
        try:
            if self.lease is None:lease.acquire(timeout=1)
            p=open_port();self._power_down(p)
            self.entered=False;self.needs_shutdown=False;self.shutdown_sent=True
        finally:
            if p:p.close()
            lease.release();self.lease=None
