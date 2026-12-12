import numpy as np
from voice_direction_estimator import estimate_direction


def delayed_signal(theta, n=6400, rate=16000):
    rng = np.random.default_rng(4)
    base = rng.normal(size=n + 1000)
    # Approximate line-array delays using the documented coordinates.
    x = np.array([.113, -.036, -.076, -.113]); s = np.sin(np.deg2rad(theta))
    out = []
    for pos in x:
        d = int(round(pos * s * rate / 343.0))
        out.append(base[500 + d:500 + d + n])
    return np.stack(out, axis=1) * 20000000 + rng.normal(0, 100, (n, 4))


def test_center_and_sides_are_coarse():
    assert estimate_direction(delayed_signal(0))["bearing"] == "center"
    assert estimate_direction(delayed_signal(30))["bearing"] == "left"
    assert estimate_direction(delayed_signal(-30))["bearing"] == "right"


def test_reversed_mount_sign_is_configurable():
    assert estimate_direction(delayed_signal(30), sign=-1)["bearing"] == "right"


def test_rejects_bad_or_ambiguous_input():
    assert estimate_direction(b"x")["reason"] == "malformed_pcm"
    assert estimate_direction(np.zeros((2000, 4)))["reason"] == "low_energy"
    x = delayed_signal(30); x[:, 1] = x[:, 0]
    assert estimate_direction(x)["reason"] == "duplicate_channels"
    x = np.random.default_rng(3).normal(size=(6400, 4)) * 20000000
    assert not estimate_direction(x)["ok"]
