"""Stationary-only SAFE observer: explicit start, battery limit, one-hour cap.

Owns serial for its lifetime. No drive API and no automatic fault recovery.
"""
import argparse
import ctypes
import json
import logging
import os
from logging.handlers import RotatingFileHandler
import signal
import time
from odom_events import Events
from stationary_safe import Session,SessionExpired,LowBattery,LOW_CHARGE_FRACTION,LOW_VOLTAGE_MV

def restrict_privileges():
    libc=ctypes.CDLL(None,use_errno=True)
    libc.prctl.argtypes=[ctypes.c_int]+[ctypes.c_ulong]*4
    libc.prctl.restype=ctypes.c_int
    if libc.prctl(38,1,0,0,0)!=0:raise OSError('Cannot set no-new-privileges')

def main():
    parser=argparse.ArgumentParser()
    # One-shot maintenance override can preserve a running session's end time.
    parser.add_argument('--duration',type=int,default=os.environ.get('TOTO_STATIONARY_DURATION','3600'))
    args=parser.parse_args()
    restrict_privileges()
    def interrupted(*_):raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM,interrupted)
    events=Events();session=Session(args.duration)
    health=dict(reads=0,reconnects=0,errors=0,last_error=None,max_read_s=0.)
    log=logging.getLogger('stationary_safe');log.setLevel(logging.INFO)
    handler=RotatingFileHandler('/home/robot/robot-setup/logs/stationary-safe-health.log',maxBytes=200000,backupCount=2)
    log.addHandler(handler)
    exit_code=0
    def record(event,**values):
        log.info(json.dumps(dict(time_s=time.time(),event=event,health=health,**values)))
    try:
        initial=session.start();record('safe_entered',state=initial,
            battery_policy=dict(cutoff_percent=100*LOW_CHARGE_FRACTION,
                cutoff_voltage_mv=LOW_VOLTAGE_MV,exit_action='power_down'))
        next_log=0
        while True:
            tick=time.monotonic();state=session.sample()
            health['reads']+=1
            health['max_read_s']=round(max(health['max_read_s'],time.monotonic()-tick),4)
            battery={k:state[k]for k in ('voltage_mv','current_ma','temperature_c','charge_mah','capacity_mah','charging_source')}
            events.send('idle',counts=state['counts'],requested=state['requested'],mode=2,
                        safety_clear=True,stationary_only=True,remaining_s=state['remaining_s'],
                        battery=battery,serial_health=health)
            if tick>=next_log:
                record('status',state=state);next_log=tick+60
            time.sleep(max(.01,.2-(time.monotonic()-tick)))
    except KeyboardInterrupt:
        health['last_error']='Stationary session stopped; sending Roomba power-down'
        record('stopped')
    except LowBattery as error:
        health['last_error']=str(error)[:200]
        record('low_battery_shutdown',state=error.state)
    except SessionExpired as error:
        health['last_error']=str(error);record('expired')
    except Exception as error:
        health['errors']+=1;health['last_error']=str(error)[:200];exit_code=1
        record('fault')
    finally:
        try:
            events.send('idle_fault',reason=health['last_error'] or 'Stationary session ended',serial_health=health)
        finally:
            try:
                session.close()
                record('power_down_command_sent' if session.shutdown_sent else 'no_serial_session_opened')
            except Exception as error:
                exit_code=1;record('cleanup_failed',error=str(error))
            finally:events.close();handler.close();log.removeHandler(handler)
    return exit_code

if __name__=='__main__':raise SystemExit(main())
