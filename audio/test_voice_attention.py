import json
import time
import pytest
import voice_attention as v


def receipt(**kw):
    d=dict(source='kinect_4mic_tdoa',speech_source='emeet_m1a',ok=True,
        calibrated=True,confidence=.8,bearing='left',azimuth_deg=-68.,
        observed_monotonic=100.,front_back_ambiguous=True)
    d.update(kw);return d


def test_sign_cap_and_center():
    assert v.plan_turn(receipt(),addressed=True,now=101.)['turn_deg']==45.
    assert v.plan_turn(receipt(bearing='right',azimuth_deg=25.),addressed=True,now=101.)['turn_deg']==-25.
    assert not v.plan_turn(receipt(bearing='center',azimuth_deg=0),addressed=True,now=101.)['allowed']


@pytest.mark.parametrize('change',[dict(confidence=.6),dict(azimuth_deg=68.),dict(azimuth_deg=float('nan')),
    dict(calibrated=False),dict(observed_monotonic=94.),dict(observed_monotonic=102.),dict(source='client')])
def test_uncertain_stale_or_inconsistent_evidence_cannot_turn(change):
    assert not v.plan_turn(receipt(**change),addressed=True,now=101.)['allowed']


def test_unaddressed_and_physical_commands_do_not_turn():
    assert not v.plan_turn(receipt(),addressed=False,now=101.)['allowed']
    assert not v.plan_turn(receipt(),addressed=True,command='stop',now=101.)['allowed']
    assert not v.plan_turn(receipt(),addressed=True,command='back_up',now=101.)['allowed']


def test_configured_turning_pauses_idle_wandering(tmp_path):
    obj=v.VoiceAttention(root=tmp_path)
    assert obj.allow_idle_roaming()
    (tmp_path/'settings.json').write_text(json.dumps(dict(version=1,enabled=True,head_installed=False)))
    assert obj.configured() and not obj.allow_idle_roaming()
    (tmp_path/'settings.json').write_text('{}')
    assert not obj.configured()


def test_per_capture_cooldown_and_busy_do_not_queue_old_turns(tmp_path,monkeypatch):
    (tmp_path/'settings.json').write_text(json.dumps(dict(version=1,enabled=True,head_installed=False)))
    clock=[101.];obj=v.VoiceAttention(root=tmp_path,clock=lambda:clock[0])
    plans=[];monkeypatch.setattr(obj,'_run',lambda p:plans.append(p))
    assert obj.submit(receipt(),addressed=True)['queued']
    obj.thread.join(1)
    assert not obj.submit(receipt(),addressed=True)['allowed']
    clock[0]=112.
    assert obj.submit(receipt(observed_monotonic=111.),addressed=True)['queued']
    obj.thread.join(1)
    assert len(plans)==2
    obj.close()


@pytest.mark.parametrize('early_cancel',[False,True])
def test_hung_child_is_reaped_then_zeroed_and_fault_latched(tmp_path,monkeypatch,early_cancel):
    (tmp_path/'settings.json').write_text(json.dumps(dict(version=1,enabled=True,head_installed=False)))
    events=[];clock=[0.];killed=[False]
    class Hung:
        pid=12345;returncode=-9
        def __init__(self):self.triggered=False
        def communicate(self,timeout=None):
            if killed[0]:events.append('reaped');return '',''
            if early_cancel and not self.triggered:
                self.triggered=True;obj.cancel()
            clock[0]+=timeout
            raise v.subprocess.TimeoutExpired('fake',timeout)
        def terminate(self):events.append('term')
    obj=v.VoiceAttention(root=tmp_path,popen=lambda *a,**kw:Hung(),clock=lambda:clock[0])
    def kill(pid,sig):killed[0]=True;events.append(('kill',pid))
    monkeypatch.setattr(v.os,'killpg',kill)
    monkeypatch.setattr(v,'engage_wheel_lock',lambda stage:events.append('wheel_lock'))
    monkeypatch.setattr(v,'emergency_zero',lambda: events.append('zero') or dict(zero_sent=True,physical_stop_confirmed=False))
    obj._run(dict(turn_deg=30.,observed_monotonic=100.))
    assert 'term' in events
    assert events.index('wheel_lock') < events.index(('kill',12345)) < events.index('reaped') < events.index('zero')
    assert clock[0] <= (1.5 if early_cancel else 23.5)
    assert obj.proc is None and (tmp_path/'fault.json').exists()
    assert not obj.configured() and not obj.allow_idle_roaming()


def test_emergency_fallback_only_sends_zero_and_passive(monkeypatch):
    import sys
    from types import SimpleNamespace
    packets=[]
    class Serial:
        def __init__(self,*a,**kw):assert kw['exclusive'] is True
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def write(self,p):packets.append(p);return len(p)
    monkeypatch.setitem(sys.modules,'serial',SimpleNamespace(Serial=Serial))
    monkeypatch.setattr(v.time,'sleep',lambda t:None)
    result=v.emergency_zero('fake')
    assert packets==[b'\x91\0\0\0\0',b'\x80']
    assert result['physical_stop_confirmed'] is False
