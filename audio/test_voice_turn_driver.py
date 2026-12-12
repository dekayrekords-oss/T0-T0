from pathlib import Path
from types import SimpleNamespace
import threading
import struct
import pytest
import voice_turn_driver as d


class Port:
    def __init__(self): self.writes=[];self.closed=False
    def write(self,packet):self.writes.append(packet);return len(packet)
    def close(self):self.closed=True


class Worker:
    def __init__(self,*a,**kw):self.ready=threading.Event();self.ready.set();self.closed=False
    def read(self):return dict(geometry={'pose_artifact_sha256':'pose'})
    def close(self):self.closed=True


class Server:
    def __init__(self,**kw):self.closed=False
    def poll(self):return False
    def close(self):self.closed=True


class Runner:
    def __init__(self,port,**kwargs):self.port,self.kw=port,kwargs
    def run(self):
        assert self.kw['target_m']==0
        assert self.kw['allow_dark_floor'] is False
        assert self.kw['keep_safe'] is False
        assert self.kw['speed_mm_s']==75
        self.kw['fault_check']('after_safe')
        self.kw['read_m18'](0)
        right=75 if self.kw['turn_deg']>0 else -75
        self.port.write(d.step.drive_direct_bytes(right,-right))
        return dict(estimated_turn_deg=self.kw['turn_deg'],pipeline_cycles=3)


def fixture_data(monkeypatch,tmp_path,turn=30,check_only=False):
    monkeypatch.setattr(d,'ROOT',tmp_path)
    monkeypatch.setattr(d.step,'preflight',lambda **kw:25.)
    monkeypatch.setattr(d.step,'check_tofs',lambda *a: {})
    monkeypatch.setattr(d.step,'make_evidence_policy',lambda *a: object())
    args=SimpleNamespace(turn_deg=turn,observed_monotonic=100.,pose_contract='pose',
        base_contract='base',out=str(tmp_path),cancel_file=str(tmp_path/'cancel'),
        stop_socket=str(tmp_path/'control/stop.sock'),check_only=check_only,port='fake')
    def read(path):
        if str(path)=='pose':return dict(boot='boot')
        if str(path)=='base':return {}
        if str(path)==d.step.POWER_HEALTH:return dict(sampled_at=1000.,voltage_v=25.,
            valid=True,failures=0,movement_inhibited=False,shutdown_requested=False)
        if str(path).endswith('tethered-no-motion.json'):return dict(tethered=False)
        raise AssertionError(path)
    ports=[];workers=[];servers=[]
    def port(path):p=Port();ports.append(p);return p
    def worker(*a,**kw):w=Worker();workers.append(w);return w
    def server(**kw):s=Server();servers.append(s);return s
    kw=dict(open_port=port,worker_factory=worker,server_factory=server,
        runner_factory=Runner,read_json=read,read_tofs=lambda:[],read_boot=lambda:'boot',
        clock=lambda:101.,wall=lambda:1000.,sleep=lambda t:None,update_heading=lambda *a:None)
    return args,kw,ports,workers,servers


@pytest.mark.parametrize('turn',[-45.,30.])
def test_exact_pure_turn_and_zero_passive_cleanup(monkeypatch,tmp_path,turn):
    a,kw,ports,workers,servers=fixture_data(monkeypatch,tmp_path,turn)
    result=d.run_voice_turn(a,**kw)
    assert result['estimated_turn_deg']==turn
    nonzero=[struct.unpack('>hh',p[1:]) for p in ports[0].writes if p[0]==145 and p[1:]!=b'\0'*4]
    assert nonzero==[(75,-75) if turn>0 else (-75,75)]
    assert ports[0].writes[-2:]==[d.step.drive_direct_bytes(0,0),bytes([128])]
    assert ports[0].closed and workers[0].closed and servers[0].closed


def test_check_only_never_opens_port(monkeypatch,tmp_path):
    a,kw,ports,workers,servers=fixture_data(monkeypatch,tmp_path,check_only=True)
    assert d.run_voice_turn(a,**kw)['category']=='check-only'
    assert not ports and workers[0].closed and servers[0].closed


def test_power_time_follows_receipt_read(monkeypatch,tmp_path):
    a,kw,ports,*_=fixture_data(monkeypatch,tmp_path,check_only=True)
    now=[1000.];read=kw['read_json'];compared=[];receipts=[]
    def delayed_read(path):
        if str(path)==d.step.POWER_HEALTH:
            now[0]+=.12
            receipts.append(dict(read(path),sampled_at=now[0]-.02))
            return receipts[-1]
        return read(path)
    def preflight(**opts):
        health=opts['read_json'](d.step.POWER_HEALTH)
        assert health is receipts[-1]
        compared.append(opts['now']-health['sampled_at'])
        return d.step.check_power_health(health,opts['now'])
    kw.update(read_json=delayed_read,wall=lambda:now[0])
    monkeypatch.setattr(d.step,'preflight',preflight)
    assert d.run_voice_turn(a,**kw)['category']=='check-only'
    assert compared and all(x==pytest.approx(.02) for x in compared)
    assert len(receipts)==len(compared)
    assert not ports


def test_power_snapshot_expiring_during_preflight_is_refused(monkeypatch,tmp_path):
    a,kw,ports,*_=fixture_data(monkeypatch,tmp_path,check_only=True)
    now=[1000.];kw['wall']=lambda:now[0]
    def delayed_preflight(**opts):now[0]+=.6;return 25.
    monkeypatch.setattr(d.step,'preflight',delayed_preflight)
    with pytest.raises(d.step.Refused):d.run_voice_turn(a,**kw)
    assert not ports


def test_stop_during_motion_stops_and_cleans_every_owner(monkeypatch,tmp_path):
    a,kw,ports,workers,servers=fixture_data(monkeypatch,tmp_path)
    class Stops(Runner):
        def run(self):
            self.port.write(d.step.drive_direct_bytes(75,-75))
            Path(a.cancel_file).touch()
            self.port.write(d.step.drive_direct_bytes(75,-75))
    kw['runner_factory']=Stops
    with pytest.raises((d.step.Stopped,d.step.Refused)):d.run_voice_turn(a,**kw)
    assert len([p for p in ports[0].writes if p==d.step.drive_direct_bytes(75,-75)])==1
    assert ports[0].closed and workers[0].closed and servers[0].closed
    assert ports[0].writes[-2:]==[d.step.drive_direct_bytes(0,0),bytes([128])]


def test_freshness_rechecked_at_first_nonzero(monkeypatch,tmp_path):
    a,kw,ports,workers,servers=fixture_data(monkeypatch,tmp_path)
    now=[101.];kw['clock']=lambda:now[0]
    class Slow(Runner):
        def run(self):
            now[0]=110.
            self.port.write(d.step.drive_direct_bytes(75,-75))
    kw['runner_factory']=Slow
    with pytest.raises(d.step.Refused):d.run_voice_turn(a,**kw)
    assert d.step.drive_direct_bytes(75,-75) not in ports[0].writes
    assert ports[0].closed


def test_stale_or_invalid_voice_rejected_before_port(monkeypatch,tmp_path):
    a,kw,ports,*_=fixture_data(monkeypatch,tmp_path)
    for stamp in [90.,102.,float('nan')]:
        a.observed_monotonic=stamp
        with pytest.raises(d.step.Refused):d.run_voice_turn(a,**kw)
    assert not ports


def test_missing_or_stale_sensor_evidence_cannot_move(monkeypatch,tmp_path):
    a,kw,ports,workers,servers=fixture_data(monkeypatch,tmp_path)
    class Bad(Worker):
        def read(self):raise d.step.Refused('stale')
    kw['worker_factory']=Bad
    with pytest.raises(d.step.Refused):d.run_voice_turn(a,**kw)
    assert not ports


def test_output_boundary_blocks_forward_full_clean_and_speed():
    raw=Port();p=d._TurnPort(raw,lambda:None,100.,lambda:101.,30.)
    for packet in [bytes([135]),bytes([132]),bytes([143]),
                   d.step.drive_direct_bytes(50,50),d.step.drive_direct_bytes(80,-80),
                   d.step.drive_direct_bytes(-50,50),
                   b'\x80'+d.step.drive_direct_bytes(50,50),
                   b'\x83'+d.step.drive_direct_bytes(50,50),d.step.QUERY+b'\x80']:
        with pytest.raises(d.step.Refused):p.write(packet)
    assert not raw.writes


def test_strict_sample_rejects_native_before_legacy_wake(monkeypatch):
    obj=d._StrictRun.__new__(d._StrictRun);obj.reverse=False;obj.allow_dark_floor=False
    monkeypatch.setattr(d.step.AutonomousStepRun,'_sample',lambda self:({'native':{'cliff_left':True}},1.))
    with pytest.raises(RuntimeError):obj._sample()


def test_zero_write_failure_still_closes_all_resources(monkeypatch,tmp_path):
    a,kw,ports,workers,servers=fixture_data(monkeypatch,tmp_path)
    class Faulty(Port):
        def write(self,p):
            if p==d.step.drive_direct_bytes(0,0):raise OSError('USB disappeared')
            return super().write(p)
    raw=Faulty();kw['open_port']=lambda path:raw
    with pytest.raises(d.step.Refused):d.run_voice_turn(a,**kw)
    assert raw.closed and workers[0].closed and servers[0].closed
    assert (tmp_path/'fault.json').exists()


def test_sensor_worker_rejects_expired_or_failed_snapshot():
    w=d._SensorWorker.__new__(d._SensorWorker)
    w.lock=threading.Lock();w.clock=lambda:2.;w.error=None;w.latest=dict(monotonic=1.)
    with pytest.raises(d.step.Refused):w.read()
    w.latest=dict(monotonic=2.);assert w.read()['monotonic']==2.
    w.error=RuntimeError('bad scan')
    with pytest.raises(d.step.Refused):w.read()


def test_heading_update_preserves_map_geometry_and_places(tmp_path):
    import json,math
    p=tmp_path/'map.json'
    before=dict(boot_id='boot',x_m=1.,y_m=2.,yaw_rad=0.,grid=[[1,2]],named_places={'room':{'x_m':1}},poses=[])
    p.write_text(json.dumps(before))
    d.record_heading(p,'boot',30.)
    after=json.loads(p.read_text())
    assert after['yaw_rad']==pytest.approx(math.pi/6)
    for key in ['x_m','y_m','grid','named_places']:assert after[key]==before[key]
    assert after['poses'][-1]['mode']=='VOICE_TURN'


def test_global_fault_cannot_use_dock_turn_exception():
    import ast,os
    path=Path(__file__).parent.parent/'stage/toto_autonomous_navigator.py'
    tree=ast.parse(path.read_text())
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='check_tether_inhibit')
    scope=dict(os=os,Refused=d.step.Refused,_is_within_dock_tether_radius=lambda *a,**kw:True)
    exec(compile(ast.Module(body=[node],type_ignores=[]),'<navigator fault gate>','exec'),scope)
    with pytest.raises(d.step.Refused):
        scope['check_tether_inhibit'](exists=lambda p:str(p).endswith('/voice-attention/fault.json'),allow_dock_turn=True)


def test_interrupted_partial_turn_updates_heading_before_release(monkeypatch,tmp_path):
    import math
    a,kw,ports,workers,servers=fixture_data(monkeypatch,tmp_path)
    headings=[];kw['update_heading']=lambda path,boot,turn:headings.append(turn)
    class Partial(Runner):
        _initial_sample=dict(enc_left=1000,enc_right=1000)
        mm_per_tick=1.;sep_m=1.
        def run(self):
            self.port.write(d.step.drive_direct_bytes(75,-75))
            Path(a.cancel_file).touch()
            self.port.write(d.step.drive_direct_bytes(75,-75))
    kw['runner_factory']=Partial
    class ReadPort(Port):
        def read(self,n):return b'\0'*n
    raw=ReadPort();kw['open_port']=lambda path:raw
    monkeypatch.setattr(d.step,'parse_sensor_frame',lambda buf:dict(enc_left=900,enc_right=1100))
    with pytest.raises(d.step.Stopped):d.run_voice_turn(a,**kw)
    assert headings==[pytest.approx(math.degrees(.2))]
    assert not (tmp_path/'fault.json').exists()
    assert raw.closed and raw.writes[-1]==bytes([128])
