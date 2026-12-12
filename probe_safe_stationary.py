"""Bounded SAFE comparison; sends power-down on exit. No motion."""
import json
import signal
import time
from stationary_safe import Session

def main():
    def interrupted(*_):raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM,interrupted)
    def emit(**v):print(json.dumps(dict(time_s=time.time(),**v)),flush=True)
    session=Session(660);reads=0;started=time.monotonic();next_report=started
    try:
        state=session.start();emit(event='safe_entered',state=state)
        # Exit before session deadline to exercise clean shutdown, not expiry.
        end=time.monotonic()+650
        while time.monotonic()<end:
            tick=time.monotonic();state=session.sample();reads+=1
            if tick>=next_report:
                emit(event='progress',reads=reads,elapsed_s=round(tick-started,1),state=state)
                next_report=tick+60
            time.sleep(max(.01,.2-(time.monotonic()-tick)))
        emit(event='observations_passed',reads=reads,duration_s=round(time.monotonic()-started,1))
    except BaseException as error:
        emit(event='failed',reads=reads,error=str(error));raise
    finally:
        session.close();emit(event='power_down_command_sent')

if __name__=='__main__':main()
