import json
from pathlib import Path
import subprocess
import time
import voice_direction as vd


def sample(t, angle=-30):
    return dict(ok=True, source='kinect_4mic_tdoa', bearing='left', confidence=.8,
                azimuth_deg=angle, front_back_ambiguous=True,
                observed_monotonic=t, window_start_monotonic=t-.32)


def test_full_windows_consensus_and_freshness():
    cal=dict(sign=1, center_deg=15, calibrated=True)
    frames=[sample(t) for t in [10.4,10.6,10.8,11.,11.2]]
    voiced=dict(voiced_intervals=[[10,11.3]])
    assert vd.summarize(frames,10,11.3,cal,now=11.4,**voiced)['bearing']=='left'
    assert not vd.summarize(frames,10,11.3,cal,now=30,**voiced)['ok']
    assert not vd.summarize(frames,11.,11.3,cal,now=11.4,voiced_intervals=[[11,11.3]])['ok']
    assert not vd.summarize(frames,10,11.3,dict(cal,calibrated=False),now=11.4,**voiced)['ok']
    assert not vd.summarize([sample(10.4+i*.2,(-40 if i%2 else 40)) for i in range(6)],
                            10,12,cal,now=12,voiced_intervals=[[10,12]])['ok']


def test_summary_diagnostics_cover_current_window_and_rejections():
    cal=dict(sign=1, center_deg=15, calibrated=True)
    frames=[sample(t) for t in [10.4,10.6,10.8]]
    frames.append(dict(sample(11.0), ok=False, confidence=.388,
                       reason='ambiguous_direction'))
    diag={}
    result=vd.summarize(frames,10,11.3,cal,now=11.4,
                        voiced_intervals=[[10,11.3]],diagnostics=diag)
    assert result['bearing']=='left'
    assert diag['speechwindow_duration']==1.3
    assert diag['window_sample_count']==4
    assert diag['overlap_count']==4 and diag['qualified_count']==3
    assert diag['rejection_reason_hist']=={'ambiguous_direction':1}
    assert diag['final_reason']=='ok'
    assert diag['maxsample_age_s']==1.0


def test_summary_diagnostics_rejects_missing_voiced_interval_and_stale_samples():
    cal=dict(sign=1, center_deg=15, calibrated=True)
    diag={}
    assert not vd.summarize([sample(10.4)],10,11,cal,now=11,
                            diagnostics=diag)['ok']
    assert diag['final_reason']=='no_voiced_intervals'
    stale={}
    frames=[sample(t) for t in [10.4,10.6,10.8]]
    assert not vd.summarize(frames,10,11,cal,now=30,
                            voiced_intervals=[[10,11]],diagnostics=stale)['ok']
    assert stale['final_reason']=='stale'


def test_summary_diagnostics_expose_mostly_ambiguous_raw_window():
    cal=dict(sign=1, center_deg=15, calibrated=True)
    frames=[dict(sample(10.4+i*.2), ok=False, confidence=.388,
                 bearing='unknown', reason='ambiguous_direction') for i in range(4)]
    frames.append(sample(11.2))
    diag={}
    result=vd.summarize(frames,10,11.5,cal,now=11.6,
                        voiced_intervals=[[10,11.5]],diagnostics=diag)
    assert not result['ok']
    assert diag['final_reason']=='insufficient_direction_evidence'
    assert diag['qualified_count']==1
    assert diag['rejection_reason_hist']=={'ambiguous_direction':4}


def test_summary_diagnostics_distinguish_window_from_voiced_overlap():
    cal=dict(sign=1, center_deg=15, calibrated=True)
    frames=[sample(10.4+i*.2) for i in range(4)]
    diag={}
    result=vd.summarize(frames,10,11.5,cal,now=11.6,
                        voiced_intervals=[[10,10.05],[11.45,11.5]],diagnostics=diag)
    assert not result['ok']
    assert diag['window_sample_count']==4
    assert diag['overlap_count']==0 and diag['qualified_count']==0
    assert diag['rejection_reason_hist']=={'speech_overlap_below_80_percent':4}


def test_no_direction_claim_from_diagnostic_metadata(tmp_path):
    c=Controller(dict(speech_detected=False, capture_device='hw:CARD=M1A,DEV=0'))
    h=vd.DirectionalHearing(c,root=tmp_path)
    result=h.record()
    metadata=json.loads((tmp_path/'utterance-diagnostics.json').read_text())
    assert result['voice_direction']['bearing']=='unknown'
    assert metadata['final_reason']=='no_qualified_speech'
    assert 'bearing' not in metadata and 'azimuth_deg' not in metadata


def test_radio_in_internal_speech_pause_cannot_supply_direction():
    cal=dict(sign=1,center_deg=15,calibrated=True)
    radio=[sample(t,40) for t in [11,11.2,11.4,11.6]]
    assert not vd.summarize(radio,10,13,cal,now=13,
                           voiced_intervals=[[10,10.5],[12.5,13]])['ok']
    assert not vd.summarize(radio,10,13,cal,now=13)['ok']
    assert not vd.summarize(radio,10,13,cal,now=13,
                           voiced_intervals=[[10,12],[11,13]])['ok']
    # The same utterance can still locate its actual voiced portions.
    person=[sample(t,-40) for t in [10.4,10.6,10.8]]
    result=vd.summarize(person+radio,10,13,cal,now=13,
                        voiced_intervals=[[10,10.85],[12.5,13]])
    assert result['bearing']=='left'


class Controller:
    def __init__(self, stats):
        self.stats=stats
    def record_microphone(self,*args,**kwargs):
        return dict(self.stats)
    def speak_text(self,*args,**kwargs):
        return {'played':True}


def test_record_hook_uses_current_emeet_utterance(tmp_path):
    now=time.monotonic()
    c=Controller(dict(speech_detected=True,capture_device='hw:CARD=M1A,DEV=0',
                      speech_started_monotonic=now-1.5,speech_ended_monotonic=now,
                      speech_voiced_intervals_monotonic=[[now-1.5,now]]))
    h=vd.DirectionalHearing(c,root=tmp_path)
    h.calibration=dict(sign=1,center_deg=15,calibrated=True)
    h.samples.extend(sample(now-offset) for offset in [1.,.8,.6,.4,.2])
    result=h.record()
    assert result['voice_direction']['bearing']=='left'
    c.stats['capture_device']='plughw:CARD=Audio,DEV=0'
    assert not h.record()['voice_direction']['ok']
    c.stats['capture_device']='hw:CARD=M1A,DEV=0'
    c.stats['speech_detected']=False
    assert not h.record()['voice_direction']['ok']


def test_speak_lifecycle_and_close_preserve_owners(tmp_path,monkeypatch):
    c=Controller({})
    h=vd.DirectionalHearing(c,root=tmp_path)
    original=c.record_microphone
    c.record_microphone=h.record;c.speak_text=h.speak
    h.original_speak=lambda *a,**kw: {'guarded':h._speaker_active()}
    assert h.speak('test')['guarded']
    assert h._speaker_active()  # conservative post-speech interval
    h.close()
    assert c.record_microphone==original
    assert json.loads((tmp_path/'utterance.json').read_text())['reason']=='closed'
    assert json.loads((tmp_path/'utterance-diagnostics.json').read_text())['final_reason']=='closed'
    assert (tmp_path/'utterance.json').stat().st_mode & 0o777 == 0o600
    assert (tmp_path/'utterance-diagnostics.json').stat().st_mode & 0o777 == 0o600
    c.record_microphone=lambda: 'new owner'
    h.close()
    assert c.record_microphone()=='new owner'


def test_failed_emeet_preserves_kinect_fallback(tmp_path):
    c=Controller({})
    h=vd.DirectionalHearing(c,root=tmp_path)
    calls=[]
    def record():
        calls.append(1)
        if len(calls)==1:
            raise subprocess.CalledProcessError(1,['arecord','-D','plughw:CARD=Audio,DEV=0'])
        assert h.pause.is_set()
        return dict(speech_detected=True,capture_device='plughw:CARD=Audio,DEV=0')
    h.original_record=record
    assert not h.record()['voice_direction']['ok']
    assert len(calls)==2 and not h.pause.is_set()


def test_calibration_invalidated_when_removed(tmp_path):
    h=vd.DirectionalHearing(Controller({}),root=tmp_path)
    f=tmp_path/'calibration.json'
    f.write_text(json.dumps(dict(version=1,sign=-1,center_deg=15,calibrated=True)))
    h._load_calibration();assert h.calibration['calibrated']
    f.unlink();h._load_calibration();assert not h.calibration['calibrated']


def test_raw_rejection_histogram_covers_every_timed_frame():
    frames = [sample(10.4), dict(sample(10.6), ok=False, reason='ambiguous_direction'),
              dict(sample(10.8), ok=True, confidence=.2), sample(10.95)]
    diag = {}
    vd.summarize(frames, 10, 11, dict(sign=1, center_deg=15, calibrated=True), now=11,
                 voiced_intervals=[[10, 11]], diagnostics=diag)
    assert sum(diag['raw_rejection_reason_hist'].values()) == 2
    assert diag['raw_rejection_reason_hist']['ambiguous_direction'] == 1
    assert diag['raw_rejection_reason_hist']['below_utterance_confidence'] == 1
    # Raw acoustic failure must remain visible even outside the VAD mask.
    vd.summarize(frames,10,11,dict(sign=1,center_deg=15,calibrated=True),now=11,
                 voiced_intervals=[[10,10.02],[10.98,11]],diagnostics=diag)
    assert diag['overlap_count']==0
    assert diag['raw_rejection_reason_hist']['ambiguous_direction']==1
    assert diag['raw_rejection_reason_hist']=={
        'ambiguous_direction':1,'below_utterance_confidence':1}


def test_shadow_utterance_summary_cannot_admit_a_direction():
    frames=[dict(sample(10.4+i*.16),ok=False,reason='ambiguous_direction',
                 signal_diagnostics={'spatial_shadow':dict(azimuth_deg=-30,joint_score=.6)})
            for i in range(4)]
    diag={}
    result=vd.summarize(frames,10,11,dict(sign=1,center_deg=15,calibrated=True),now=11,
                        voiced_intervals=[[10,11]],diagnostics=diag)
    assert not result['ok']
    assert 'spatial_shadow_summary' not in result
    assert diag['spatial_shadow_summary']['median_azimuth_deg']==-30
    assert diag['spatial_shadow_summary']['window_count']==4
    assert diag['spatial_shadow_summary']['motion_enabled'] is False


def test_private_diagnostics_history_is_bounded_and_linked(tmp_path):
    c = Controller(dict(speech_detected=False, capture_device='hw:CARD=M1A,DEV=0'))
    h = vd.DirectionalHearing(c, root=tmp_path)
    for i in range(17):
        c.stats.update(speech_started_monotonic=float(i), speech_ended_monotonic=float(i) + .5)
        result=h.record()
        assert 'voice_direction_diagnostics' not in result
    path = tmp_path / 'utterance-diagnostics-history.json'
    saved = json.loads(path.read_text())
    assert saved['version'] == 1 and len(saved['entries']) == 16
    assert saved['entries'][0]['speech_started_monotonic'] == 1.0
    assert saved['entries'][-1]['speech_ended_monotonic'] == 16.5
    assert path.stat().st_mode & 0o777 == 0o600
    raw = path.read_text()
    assert 'pcm' not in raw.lower() and 'transcript' not in raw.lower()
    assert 'voice_direction' not in saved
    assert json.loads((tmp_path / 'utterance.json').read_text())['reason'] == 'no_qualified_speech'


def test_close_clears_private_diagnostics_history(tmp_path):
    c = Controller(dict(speech_detected=False, capture_device='hw:CARD=M1A,DEV=0'))
    h = vd.DirectionalHearing(c, root=tmp_path)
    h.record(); h.close()
    saved = json.loads((tmp_path / 'utterance-diagnostics-history.json').read_text())
    assert saved == {'version': 1, 'entries': [], 'last_reason': 'closed'}
    assert 'voice_direction' not in saved
