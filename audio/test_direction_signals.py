import numpy as np
import pytest
from voice_direction_estimator import estimate_direction, MIC_X


def signal(angle, n=6400):
    rng=np.random.default_rng(17)
    f=np.fft.rfftfreq(n,1/16000)
    spectrum=np.fft.rfft(rng.normal(size=n))
    spectrum[(f<220)|(f>3300)]=0
    channels=[]
    for pos in MIC_X:
        delay=pos*np.sin(np.deg2rad(angle))/343
        channels.append(np.fft.irfft(spectrum*np.exp(2j*np.pi*f*delay),n=n))
    x=np.stack(channels,axis=1)*.025+rng.normal(0,.00001,(n,4))
    return x


@pytest.mark.parametrize('angle',[-60,-45,-30,-15,0,15,30,45,60])
def test_fractional_speech_band_bearings(angle):
    x=signal(angle);copy=x.copy()
    d=estimate_direction(x)
    assert d['ok'],d
    assert abs(d['azimuth_deg']+angle)<4,d
    assert d['front_back_ambiguous'] is True
    assert np.array_equal(copy,x)
    raw=(x*2147483647).astype('<i4').tobytes()
    assert abs(estimate_direction(raw)['azimuth_deg']-d['azimuth_deg'])<1


def test_band_filter_rejects_rumble_and_ultrasonic_steering():
    x=signal(40);t=np.arange(len(x))/16000
    for i in range(4):
        x[:,i]+=.2*np.sin(2*np.pi*70*t+i)+.2*np.sin(2*np.pi*6000*t-i)
    d=estimate_direction(x)
    assert d['ok'] and abs(d['azimuth_deg']+40)<4,d


def test_bad_channels_tones_and_invalid_options():
    x=signal(30)
    assert not estimate_direction(x*.0001)['ok']
    assert not estimate_direction(b'bad')['ok']
    assert not estimate_direction(x,sign=2)['ok']
    assert not estimate_direction(x,center_deg=float('nan'))['ok']
    x[0,0]=np.nan;assert not estimate_direction(x)['ok']
    x=signal(30);x[:,0]=0;assert not estimate_direction(x)['ok']
    x=signal(30);x[:,1]=x[:,0];assert not estimate_direction(x)['ok']
    assert not estimate_direction(np.random.default_rng(9).normal(0,.02,(6400,4)))['ok']
    t=np.arange(6400)/16000
    tone=np.stack([np.sin(2*np.pi*800*t+i) for i in range(4)],axis=1)*.02
    assert not estimate_direction(tone)['ok']


def test_impossible_pair_delays_are_not_clipped_to_a_bearing():
    x=signal(0)
    x[:,0]=np.roll(x[:,0],24)
    assert not estimate_direction(x)['ok']
