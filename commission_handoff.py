"""Explicit stationary encoder-epoch diagnostic; never sends nonzero drive."""
import argparse
import json
from pathlib import Path
import signal
import subprocess
import time
from types import SimpleNamespace

import commission_movement as m


def run():
    result = dict(handoff_test=True, command_sent=False, autonomy_enabled=False,
                  transitions=[], passed=False)
    lease = m.Ownership(); port = None; leased = verified = False
    state = None; sampled_at = None
    connection = SimpleNamespace(poll=lambda: False)
    def check(): m.ensure_parent(connection, check_voltage=True)
    def read(mode, counts=None):
        nonlocal state, sampled_at
        check(); state = m.query(port, mode, counts); sampled_at = time.time()
        return state
    try:
        if not Path('/etc/toto/no-firmware-writes').is_file():
            raise RuntimeError('Firmware protection missing')
        if json.loads(Path('/etc/toto/sensors.json').read_text())['motion_enabled'] is not False:
            raise RuntimeError('Autonomy must remain disabled')
        if m.FAULT.exists(): raise RuntimeError('Movement fault latched; inspect first')
        check()
        subprocess.run(['systemctl','is-active','--quiet','toto-nano-power-guard.service'],check=True,timeout=.5)
        lease.acquire(timeout=1); leased=True
        if m.FAULT.exists(): raise RuntimeError('Movement fault latched while acquiring ownership')
        port=m.FramePort(m.open_port()); m.validate_fd(port.fileno(),m.IDENTITY); verified=True
        m.write(port,b'\x80'); time.sleep(1); port.reset_input_buffer()
        baseline=read(1)['counts']
        for _ in range(2): time.sleep(.1); read(1,baseline)
        result['baseline_counts']=baseline
        for _ in range(2):
            check(); m.write(port,m.SAFE); time.sleep(.1)
            safe=read(2,baseline)
            check(); m.write(port,m.ZERO); m.write(port,b'\x80'); time.sleep(.1)
            passive=read(1,baseline)
            for _ in range(2): time.sleep(.1); passive=read(1,baseline)
            result['transitions'].append(dict(safe=safe,passive=passive))
        result['passed']=True
    except Exception as error:
        result['error']=str(error)
    finally:
        try:
            if port and verified:
                result['cleanup']=m.cleanup_port(port)
                if not all(result['cleanup'].get(k) for k in ('zero_written','power_written')):
                    result.update(passed=False,error='Cleanup failed; physical intervention required')
            if leased: m.persist_reading(result,state,sampled_at)
        finally:
            try:
                if port: port.close()
            finally: lease.release()
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stationary-handoff-test',action='store_true')
    args=parser.parse_args()
    if not args.stationary_handoff_test: parser.error('Explicit stationary test flag required')
    def interrupt(*_): m._INTERRUPTED=True
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(sig,interrupt)
    result=run(); print(json.dumps(result,allow_nan=False))
    if not result['passed']: raise SystemExit(1)
