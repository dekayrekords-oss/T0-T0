"""Explicit bounded supervised mapping sequence with one serial/encoder owner.

Uses the existing commissioning pulse, native SAFE protection and dashboard
STOP. Mapping feedback never commands motors. No autonomous or queued driving.
Loss of the owner ends the encoder epoch; Power is final cleanup only.
"""
import argparse
import base64
import json
import math
import multiprocessing
import os
from pathlib import Path
import signal
import ssl
import subprocess
import time
import urllib.request
import uuid

import commission_movement as m
from odom_events import Events
from mapping_preflight import validate


def validate_sequence(directions, duration_ms):
    if not isinstance(directions, (list,tuple)) or not 1 <= len(directions) <= 4:
        raise ValueError('Session requires one to four fixed supervised pulses')
    for direction in directions: m.validate_profile(direction,duration_ms)
    return tuple(directions)


def validate_ack(mapping, after):
    """A new synchronized SLAM scan must belong to the completed stroke."""
    count=mapping.get('scans_incorporated');stamp=mapping.get('last_synchronized_scan_time_s')
    pose=mapping.get('last_synchronized_odom_pose')
    if (type(count) is not int or count<=after['count'] or
        type(stamp) not in (int,float) or not math.isfinite(stamp) or stamp<=after['started'] or
        not isinstance(pose,(list,tuple)) or len(pose)!=3 or
        any(type(v) not in (int,float) or not math.isfinite(v) for v in pose)):
        raise RuntimeError('No synchronized SLAM acknowledgement of this stroke')
    previous=after['pose']
    delta_yaw=math.atan2(math.sin(pose[2]-previous[2]),math.cos(pose[2]-previous[2]))
    if math.hypot(pose[0]-previous[0],pose[1]-previous[1])<.000001 and abs(delta_yaw)<.00001:
        raise RuntimeError('Acknowledged scan has no observed stroke displacement')


def validate_grid(grid, session):
    """Confirm a real experimental grid, not navigation-ready clearance."""
    if not isinstance(grid,dict) or grid.get('session')!=session:
        raise RuntimeError('No occupancy grid for this mapping session')
    age=grid.get('age_s');resolution=grid.get('resolution')
    width=grid.get('width');height=grid.get('height');cells=grid.get('cells')
    if (type(age) not in (int,float) or not math.isfinite(age) or not 0<=age<=3 or
        type(resolution) not in (int,float) or not math.isfinite(resolution) or resolution<=0 or
        type(width) is not int or type(height) is not int or width<=0 or height<=0 or
        width*height>1000000 or not isinstance(cells,list) or len(cells)!=width*height or
        any(type(v) is not int or not -1<=v<=100 for v in cells) or not any(v>=0 for v in cells)):
        raise RuntimeError('Occupancy grid is stale, malformed, or wholly unknown')
    return dict(width=width,height=height,resolution_m=resolution,
                known_cells=sum(v>=0 for v in cells))


def clearance_summary(scan):
    """Bounded diagnostic of the unchanged all-around 0.4-m pulse gate.

    Angles remain in the sensor frame; no unverified body transform or
    intensity-based obstacle suppression is used. Unknown rays are not free.
    """
    rays=scan.get('ranges')
    if not isinstance(rays,(list,tuple)):rays=[]
    usable=[(i,r) for i,r in enumerate(rays)
            if type(r) in (int,float) and math.isfinite(r) and r>0]
    near=[(i,r) for i,r in usable if r<=.4]
    minimum=min((r for _,r in usable),default=None)
    angle_min=scan.get('angle_min');increment=scan.get('angle_increment')
    angles_valid=all(type(v) in (int,float) and math.isfinite(v)
                     for v in (angle_min,increment))
    def sensor_angle(index):
        if not angles_valid:return None
        value=math.degrees(angle_min+index*increment)
        return value if math.isfinite(value) else None
    age=scan.get('age_s')
    age=age if type(age) in (int,float) and math.isfinite(age) else None
    return dict(ray_count=len(rays),usable_count=len(usable),unknown_count=len(rays)-len(usable),
                min_range_m=minimum,blocked_ray_count=len(near),scan_age_s=age,
                passes_clearance=bool(rays) and len(usable)>=len(rays)*.5 and minimum>.4,
                blocked_beams=[dict(index=i,range_m=r,
                    sensor_angle_deg=sensor_angle(i))
                    for i,r in near[:12]])


class LidarClearanceFault(RuntimeError):
    def __init__(self, summary):
        self.summary=summary
        super().__init__('Lidar preflight for tiny supervised pulse failed: '+
                         json.dumps(summary,allow_nan=False,separators=(',',':')))


def feedback(origin=None, preparing=False, incorporated=False, after=None, report=None,
             require_grid=False):
    secrets=Path('/home/robot/robot-data/dashboard-secrets')
    auth='Basic '+base64.b64encode(('robot:'+(secrets/'password').read_text().strip()).encode()).decode()
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(secrets/'cert.pem'))))
    request=urllib.request.Request('https://127.0.0.1:8443/api/state',headers={'Authorization':auth})
    with opener.open(request,timeout=.2) as response: state=json.load(response)
    identity=validate(state,time.time(),origin,preparing)
    clearance=clearance_summary(state.get('scan') or {})
    if not clearance['passes_clearance']:raise LidarClearanceFault(clearance)
    if incorporated and state['mapping']['result'].get('scans_incorporated',0)<1:
        raise RuntimeError('Waiting for initial SLAM scan incorporation')
    if after is not None:validate_ack(state['mapping']['result'],after)
    if require_grid:
        request=urllib.request.Request('https://127.0.0.1:8443/api/map',headers={'Authorization':auth})
        with opener.open(request,timeout=.2) as response:grid=json.load(response)
        summary=validate_grid(grid,identity[0])
        if report is not None:report['grid']=summary
    if report is not None:
        c=state['odometry_preview']['result']['continuous']
        report.update(count=state['mapping']['result']['scans_incorporated'],
                      pose=tuple(c[k] for k in ('x_m','y_m','yaw_rad')))
    return identity


def execute(connection, directions, duration_ms):
    directions=validate_sequence(directions,duration_ms)
    result=dict(directions=directions,duration_ms=duration_ms,pulses=[],
                command_sent=False,autonomy_enabled=False,passed=False,cancelled=False)
    lease=m.Ownership();port=None;leased=verified=False;watcher=stroke=None
    state=None;sampled_at=None;run_id=None;origin=None;current_mode=None
    end=time.monotonic()+30

    def record_clearance(error):
        if isinstance(error,LidarClearanceFault):
            result['clearance_failure_count']=result.get('clearance_failure_count',0)+1
            failures=result.setdefault('recent_clearance_failures',[])
            failures.append(dict(observed_at_s=time.time(),completed_pulses=sum(
                bool(p.get('stop_verified')) for p in result['pulses']),**error.summary))
            del failures[:-6]

    def check():
        m.ensure_parent(connection,check_voltage=True)
        if time.monotonic()>=end: raise m.Cancelled('Bounded session lifetime ended')

    def read(mode,counts=None):
        nonlocal state,sampled_at
        check();state=m.query(port,mode,counts);sampled_at=time.time()
        return state

    def idle(counts):
        current=read(1,counts)
        watcher.send('idle',counts=current['counts'],mode=current['mode'],
                     requested=current['requested'],safety_clear=True)

    def await_idle(counts,timeout=12,after=None,require_grid=False):
        nonlocal origin
        deadline=time.monotonic()+timeout;stable=0
        last_error='Waiting for five healthy stationary observations'
        while time.monotonic()<deadline:
            idle(counts)
            try:
                report={}
                origin=feedback(origin,incorporated=True,after=after,report=report,
                                require_grid=require_grid)
                stable+=1
                if stable>=5:return report
            except (OSError,RuntimeError,ValueError) as error:
                record_clearance(error);last_error=error;stable=0
            time.sleep(.2)
        raise RuntimeError('No healthy mapping baseline: '+str(last_error))

    try:
        if not Path('/etc/toto/no-firmware-writes').is_file():raise RuntimeError('Firmware protection missing')
        if json.loads(Path('/etc/toto/sensors.json').read_text())['motion_enabled'] is not False:
            raise RuntimeError('Autonomy must remain disabled during commissioning')
        if m.FAULT.exists():raise RuntimeError('Movement fault latched; inspect first')
        check()
        subprocess.run(['systemctl','is-active','--quiet','toto-nano-power-guard.service'],check=True,timeout=.5)
        lease.acquire(timeout=1);leased=True
        if m.FAULT.exists():raise RuntimeError('Movement fault latched while acquiring ownership')
        m._STOP_CHANNEL=m.StopServer()
        port=m.FramePort(m.open_port());m.validate_fd(port.fileno(),m.IDENTITY);verified=True
        connection.send({'event':'owner_ready','pid':os.getpid()})
        m.write(port,b'\x80');current_mode=1;time.sleep(1);port.reset_input_buffer()
        baseline=read(1)['counts']
        for _ in range(2):time.sleep(.1);read(1,baseline)
        run_id=uuid.uuid4().hex;m.arm_latch(run_id)
        watcher=Events();result['watcher_session']=watcher.session
        result['initial_map']=await_idle(baseline,require_grid=True)['grid']
        result['mapping_origin']=origin
        for direction in directions:
            check();before_ack=await_idle(state['counts'],timeout=2)
            counts=state['counts'];stroke=Events()
            pulse=dict(direction=direction,duration_ms=duration_ms,command_sent=False,
                       active_samples=[],passed=False,session=stroke.session)
            result['pulses'].append(pulse)
            stroke.prepare(counts)
            # Reservation is confirmed by the real receiver, not fabricated.
            reservation_end=time.monotonic()+1
            while True:
                read(1,counts)
                try:feedback(origin,preparing=True);break
                except (OSError,RuntimeError,ValueError) as error:
                    record_clearance(error)
                    if time.monotonic()>=reservation_end:raise RuntimeError('Mapping reservation not confirmed')
                    time.sleep(.05)
            check();m.write(port,m.SAFE);current_mode=2;time.sleep(.1)
            safe=read(2,counts)
            state=m.perform_pulse(connection,port,direction,duration_ms,safe,pulse,events=stroke)
            sampled_at=time.time();result['command_sent']=result['command_sent'] or pulse['command_sent']
            # Finish is a genuine live Passive handoff, not a synthetic label.
            counts=state['counts'];check();m.write(port,b'\x80');current_mode=1;time.sleep(.1)
            passive=read(1,counts)
            for _ in range(2):time.sleep(.1);passive=read(1,counts)
            stroke.send('finish',counts=passive['counts'],mode=passive['mode'],
                        requested=passive['requested'],safety_clear=True)
            pulse['passive_after']=passive
            stroke.close();stroke=None
            await_idle(counts,timeout=2,after=dict(count=before_ack['count'],
                pose=before_ack['pose'],started=pulse['motion_started_at_s']))
        result.update(passed=True,stop_verified=True)
        return result
    except m.Cancelled as error:
        result.update(cancelled=True,error=str(error))
        # No later pulse may start after ANY cancellation, even if stop is verified.
        if port and verified and any(p['command_sent'] for p in result['pulses']):
            try:
                port.timeout=.2;m.write(port,m.ZERO)
                def stopped():
                    nonlocal state,sampled_at
                    state=m.query(port,current_mode);sampled_at=time.time()
                    return state['counts']
                _,history=m.wait_for_settle(stopped,timeout=1.2)
                result.update(stop_verified=True,stop_verification=state,settled_count_samples=history)
            except Exception as failure:result['stop_verification_error']=str(failure)
        return result
    except m.LowBattery as error:
        state=error.state;sampled_at=time.time();result.update(low_battery=True,error=str(error))
        return result
    except Exception as error:
        result['error']=str(error)
        return result
    finally:
        result['command_sent']=any(p['command_sent'] for p in result['pulses'])
        try:
            if stroke is not None:stroke.send('error',reason=result.get('error','Session ended'));stroke.close()
            if watcher is not None:watcher.send('idle_fault',reason='Owner session ended; encoder monitoring stopped');watcher.close()
        finally:
            try:
                if port and verified:
                    result['cleanup']=m.cleanup_port(port)
                    if not all(result['cleanup'].get(k) for k in ('zero_written','power_written')):
                        result.update(passed=False,error='Cleanup failed; physical intervention required')
                if leased:m.persist_reading(result,state,sampled_at,run_id)
            except Exception as error:
                result.update(passed=False,error='Persistence/cleanup failed; do not re-arm',detail=str(error))
            finally:
                try:
                    if port:port.close()
                finally:
                    try:
                        if m._STOP_CHANNEL is not None:m._STOP_CHANNEL.close()
                    finally:m._STOP_CHANNEL=None;lease.release()


def owner(connection,directions,duration_ms):
    m._INTERRUPTED=False;os.setsid()
    def interrupt(*_):m._INTERRUPTED=True
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGUSR1):signal.signal(sig,interrupt)
    try:
        answer=execute(connection,directions,duration_ms)
        try:connection.send({'event':'result','result':answer})
        except (BrokenPipeError,EOFError):pass
    finally:connection.close()


def run(directions=('forward','reverse'),duration_ms=500):
    directions=validate_sequence(directions,duration_ms)
    context=multiprocessing.get_context('spawn');connection,child_conn=context.Pipe()
    child=context.Process(target=owner,args=(child_conn,directions,duration_ms))
    child.start();child_conn.close();deadline=time.monotonic()+35;motor_guard=None;cancelled=False
    try:
        while time.monotonic()<deadline:
            if connection.poll(.01):
                try:message=connection.recv()
                except EOFError:break
                if message['event']=='result':return message['result']
                if message['event']=='armed':
                    motor_guard=message['deadline']
                    connection.send({'action':'stop' if cancelled else 'go'})
                elif message['event']=='started':motor_guard=message['deadline']
                elif message['event']=='stopped':motor_guard=None
            if motor_guard is not None and time.monotonic()>=motor_guard and not cancelled:
                cancelled=True;connection.send({'action':'stop'});os.kill(child.pid,signal.SIGUSR1)
        raise RuntimeError('No complete session result; do not re-arm')
    finally:
        child.join(.2)
        if child.is_alive():
            try:connection.send({'action':'stop'});os.kill(child.pid,signal.SIGUSR1)
            except (BrokenPipeError,ProcessLookupError):pass
        child.join(2);connection.close()
        if child.is_alive():raise RuntimeError('Session owner did not finish; physical stop required')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--supervised-mapping-sequence',action='store_true')
    parser.add_argument('--directions',nargs='+',choices=tuple(m.PROFILES),default=['forward','reverse'])
    parser.add_argument('--duration-ms',type=int,choices=(300,500),default=500)
    args=parser.parse_args()
    if not args.supervised_mapping_sequence:parser.error('Explicit supervised sequence flag required')
    answer=run(args.directions,args.duration_ms);print(json.dumps(answer,allow_nan=False))
    if not answer['passed']:raise SystemExit(1)
