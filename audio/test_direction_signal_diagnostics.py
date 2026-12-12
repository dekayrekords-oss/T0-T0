"""Signal metadata must not change direction admission or retain audio."""
import json

import numpy as np
import pytest

from voice_direction_estimator import estimate_direction


def signal(theta=30, noise=0):
    rng = np.random.default_rng(17)
    base = rng.normal(size=8000)
    positions = [.113, -.036, -.076, -.113]
    offsets = [int(round(pos * np.sin(np.deg2rad(theta)) * 16000 / 343))
               for pos in positions]
    channels = np.stack([base[500+d:6900+d] for d in offsets], axis=1)
    return (channels * 20000000 + rng.normal(size=channels.shape) * noise).astype('<i4')


@pytest.mark.parametrize('pcm', [signal(), signal(noise=90000000),
                               np.zeros((6400, 4), dtype='<i4'), b'x'])
def test_diagnostics_do_not_change_decision(pcm):
    expected = estimate_direction(pcm)
    details = {'old': 'must disappear'}
    actual = estimate_direction(pcm, diagnostics=details)
    assert actual == expected
    assert 'old' not in details
    assert 'signal_diagnostics' not in actual
    assert 'pcm' not in details
    json.dumps(details, allow_nan=False)


def test_bounded_signal_quality_from_existing_bytes():
    details = {}
    result = estimate_direction(signal().tobytes(), diagnostics=details)
    assert result['ok']
    assert len(details['channel_rms']) == 4
    assert len(details['pair_lags_samples']) == 6
    assert len(details['pair_coherences']) == 6
    assert all(0 <= pair[2] <= 1 for pair in details['pair_coherences'])
    assert 0 <= details['median_coherence'] <= 1
    assert 0 <= details['fit'] <= 1
    assert details['selected_window_duration_s'] == .32
    assert len(json.dumps(details)) < 2400


@pytest.mark.parametrize('angle', [-60, -30, 0, 30, 60])
def test_spatial_shadow_compares_all_pairs_without_direction_authority(angle):
    from test_direction_signals import signal as fractional_signal
    details = {}
    pcm = (fractional_signal(angle) * 2147483647).astype('<i4').tobytes()
    result = estimate_direction(pcm, diagnostics=details)
    assert result == estimate_direction(pcm)
    shadow = details['spatial_shadow']
    assert shadow['source'] == 'spatial_shadow_not_authority'
    assert shadow['motion_enabled'] is False
    assert len(shadow['pair_scores']) == 6
    assert abs(shadow['azimuth_deg'] + angle) <= 8
    assert 'spatial_shadow' not in result


def test_decorrelated_channels_never_gain_authority_from_shadow():
    rng = np.random.default_rng(11)
    pcm = rng.normal(0, 20000000, (6400, 4)).astype('<i4').tobytes()
    details = {}
    result = estimate_direction(pcm, diagnostics=details)
    assert not result['ok']
    assert result == estimate_direction(pcm)
    assert details['spatial_shadow']['joint_score'] < .2
