"""Read-only Kinect v1 four-microphone direction estimator.

The Kinect channel coordinates are approximate and front/back ambiguous.  This
module returns a coarse bearing for transient awareness; it has no device I/O
and must never be used as movement authority.
"""
from __future__ import annotations

import math
from functools import lru_cache
import numpy as np

MIC_X = np.array([0.113, -0.036, -0.076, -0.113], dtype=float)
SOUND_SPEED_M_S = 343.0


@lru_cache(maxsize=4)
def _shadow_steering(rate, nfft):
    """Bounded sparse frequency grid for diagnostic spatial comparison only."""
    freqs = np.fft.rfftfreq(nfft, 1.0 / rate)
    indices = np.flatnonzero((freqs >= 180) & (freqs <= min(3800, rate / 2 - 1)))[::8]
    angles = np.arange(-90., 91., 5.)
    phases = []
    for i in range(4):
        for j in range(i + 1, 4):
            delays = (MIC_X[i] - MIC_X[j]) * np.sin(np.deg2rad(angles)) / SOUND_SPEED_M_S
            phases.append(np.exp(2j * np.pi * delays[:, None] * freqs[indices]))
    return indices, angles, phases


def _spatial_shadow(spectra, rate, nfft, sign):
    """Compare all six pairs jointly; never used to admit a direction receipt."""
    indices, angles, phases = _shadow_steering(rate, nfft)
    scores = []
    pair = 0
    for i in range(4):
        for j in range(i + 1, 4):
            cross = spectra[indices, i] * np.conj(spectra[indices, j])
            cross = cross / np.maximum(np.abs(cross), 1e-12)
            scores.append(np.mean((cross[None, :] * phases[pair]).real, axis=1))
            pair += 1
    scores = np.asarray(scores)
    combined = np.mean(scores, axis=0)
    peak = int(np.argmax(combined))
    separate = np.abs(angles - angles[peak]) >= 20
    margin = float(combined[peak] - np.max(combined[separate]))
    return dict(source='spatial_shadow_not_authority', motion_enabled=False,
                azimuth_deg=float(angles[peak] * sign),
                joint_score=round(float(combined[peak]), 6),
                separated_peak_margin=round(margin, 6),
                pair_scores=[round(float(v), 6) for v in scores[:, peak]])


def _bad(reason: str, *, rms: float = 0.0) -> dict:
    return {"ok": False, "reason": reason, "azimuth_deg": 0.0,
            "bearing": "unknown", "confidence": 0.0, "rms": float(rms)}


def estimate_direction(pcm, rate: int = 16000, *, sign: float = 1.0,
                       center_deg: float = 12.0, diagnostics: dict | None = None) -> dict:
    """Estimate coarse left/center/right direction from interleaved S32 PCM.

    ``pcm`` may be bytes or an ``(frames, 4)`` numeric array.  Coordinates are
    approximate, so ``azimuth_deg`` is an uncalibrated front-facing estimate;
    callers should use only ``bearing`` until sign and mounting are calibrated.
    Optional diagnostics contain signal-quality numbers only, never audio or
    additional direction authority. They do not change admission thresholds.
    """
    detail = diagnostics if isinstance(diagnostics, dict) else {}
    detail.clear()
    detail.update(version=1, pair_lags_samples=[], pair_coherences=[])
    try:
        if int(rate) != rate or rate < 8000 or rate > 192000:
            return _bad("invalid_rate")
        if not math.isfinite(float(sign)) or float(sign) not in (-1.0, 1.0):
            return _bad("invalid_sign")
        if not math.isfinite(float(center_deg)) or not 0 < float(center_deg) < 45:
            return _bad("invalid_center_threshold")
        if isinstance(pcm, (bytes, bytearray, memoryview)):
            if len(pcm) % 16:
                return _bad("malformed_pcm")
            x = np.frombuffer(pcm, dtype="<i4").reshape(-1, 4).astype(np.float64)
        else:
            x = np.asarray(pcm, dtype=np.float64)
            if x.ndim != 2 or x.shape[1] != 4:
                return _bad("expected_four_channels")
        if x.shape[0] < max(512, int(rate * .12)):
            return _bad("insufficient_frames")
        if not np.isfinite(x).all():
            return _bad("nonfinite_pcm")
        detail["frame_count"] = int(x.shape[0])
        x = x.copy()
        x -= np.mean(x, axis=0, keepdims=True)
        rms_raw = float(np.sqrt(np.mean(x * x)))
        scale_i = 2147483648.0 if np.max(np.abs(x)) > 2.0 else 1.0
        if scale_i == 1.0 and rms_raw < 1e-2:
            # Preserve numerical precision for normalized float PCM.
            x *= 1e6
            rms_raw *= 1e6
            scale_i = 1e6
        rms = rms_raw / scale_i
        dbfs = 20.0 * math.log10(max(rms, 1e-12))
        if not math.isfinite(rms) or dbfs < -65.0:
            return _bad("low_energy", rms=rms)
        channel_std = np.std(x, axis=0) / scale_i
        detail.update(rms=float(rms), dbfs=float(dbfs),
                      channel_rms=[float(v) for v in channel_std])
        if np.any(channel_std < 1e-7):
            return _bad("dead_channel", rms=rms)
        if any(np.array_equal(x[:, i], x[:, j]) for i in range(4) for j in range(i + 1, 4)):
            return _bad("duplicate_channels", rms=rms)
        # Use the loudest short window, which limits reverberant/ambient bias.
        win = min(x.shape[0], max(512, int(rate * .32)))
        step = max(128, win // 2)
        energies = np.array([np.mean(x[i:i + win] ** 2) for i in range(0, x.shape[0] - win + 1, step)])
        if not len(energies):
            return _bad("insufficient_frames", rms=rms)
        start = int(np.argmax(energies)) * step
        detail.update(selected_window_offset_s=float(start / rate),
                      selected_window_duration_s=float(win / rate))
        x = x[start:start + win] * np.hanning(win)[:, None]
        nfft = 1 << int(np.ceil(np.log2(2 * len(x) - 1)))
        spectra = np.fft.rfft(x, n=nfft, axis=0)
        freqs = np.fft.rfftfreq(nfft, 1.0 / rate)
        band = (freqs >= 180.0) & (freqs <= min(3800.0, rate / 2.0 - 1.0))
        if np.count_nonzero(band) < 8:
            return _bad("invalid_band", rms=rms)
        # Remove rumble and reject near-tonal sources; direction needs speech-like bandwidth.
        band_power = np.mean(np.abs(spectra[band]) ** 2, axis=1)
        flatness = float(np.exp(np.mean(np.log(np.maximum(band_power, 1e-20)))) /
                        max(np.mean(band_power), 1e-20))
        detail["spectral_flatness"] = flatness
        if flatness < 0.005:
            return _bad("narrowband_or_tone", rms=rms)
        if isinstance(diagnostics, dict):
            detail['spatial_shadow'] = _spatial_shadow(spectra, int(rate), nfft, sign)
        pairs, delays, coherences = [], [], []
        for i in range(4):
            for j in range(i + 1, 4):
                distance = abs(MIC_X[i] - MIC_X[j])
                max_lag = int(np.ceil(rate * distance / SOUND_SPEED_M_S)) + 2
                cross = spectra[:, i] * np.conj(spectra[:, j])
                # Band-limit before GCC-PHAT so rumble/ultrasound cannot win.
                cross[~band] = 0
                cross_band = cross[band].copy()
                cross /= np.maximum(np.abs(cross), 1e-12)
                corr = np.fft.irfft(cross, n=nfft)
                corr = np.concatenate((corr[-max_lag:], corr[:max_lag + 1]))
                lags = np.arange(-max_lag, max_lag + 1)
                k = int(np.argmax(np.abs(corr)))
                lag = float(lags[k])
                if 0 < k < len(corr) - 1:
                    a, b, c = abs(corr[k - 1]), abs(corr[k]), abs(corr[k + 1])
                    den = a - 2 * b + c
                    if abs(den) > 1e-9:
                        lag += float(np.clip(.5 * (a - c) / den, -.5, .5))
                detail["pair_lags_samples"].append([i, j, float(lag)])
                if abs(lag) > rate * distance / SOUND_SPEED_M_S + .75:
                    return _bad("physically_impossible_pair", rms=rms)
                phase = np.exp(2j * np.pi * freqs[band] * (lag / rate))
                aligned = np.sum(cross_band * phase)
                denom = math.sqrt(float(np.sum(np.abs(spectra[band, i]) ** 2) *
                                        np.sum(np.abs(spectra[band, j]) ** 2)))
                coherence = abs(aligned) / max(denom, 1e-12)
                detail["pair_coherences"].append([i, j, float(np.clip(coherence, 0, 1))])
                # corr lag is channel-j relative to channel-i.
                delays.append(lag / rate)
                coherences.append(float(np.clip(coherence, 0, 1)))
                pairs.append((MIC_X[i] - MIC_X[j]))
        pairs = np.asarray(pairs); delays = np.asarray(delays) * float(sign)
        # Fit tau = dx * sin(theta) / c through the origin, robustly bounded.
        scale = float(np.dot(pairs, delays) / max(np.dot(pairs, pairs), 1e-12))
        sin_raw = scale * SOUND_SPEED_M_S
        if not math.isfinite(sin_raw) or abs(sin_raw) > 1.05:
            return _bad("physically_impossible_delay", rms=rms)
        sin_theta = float(np.clip(sin_raw, -1, 1))
        theta = math.degrees(math.asin(sin_theta))
        residual = float(np.sqrt(np.mean((delays - pairs * scale) ** 2)))
        coherence = float(np.median(coherences))
        fit = max(0.0, 1.0 - residual / max(1.0 / rate, 1e-6))
        confidence = float(np.clip(.8 * coherence + .2 * fit, 0, 1))
        detail.update(median_coherence=coherence, residual_seconds=residual,
                      fit=fit, confidence=confidence)
        if coherence < .45 or confidence < .45 or fit < .35:
            return _bad("ambiguous_direction", rms=rms) | {"confidence": round(confidence, 3)}
        bearing = "center" if abs(theta) < float(center_deg) else ("right" if theta > 0 else "left")
        return {"ok": True, "reason": "ok", "azimuth_deg": round(theta, 1),
                "bearing": bearing, "confidence": round(confidence, 3),
                "coherence": round(coherence, 3), "residual_seconds": residual,
                "rms": round(rms, 6), "dbfs": round(dbfs, 1), "front_back_ambiguous": True,
                "source": "kinect_4mic_tdoa"}
    except (TypeError, ValueError, OverflowError):
        return _bad("malformed_pcm")
