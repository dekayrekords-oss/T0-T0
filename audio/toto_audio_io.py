#!/usr/bin/env python3
"""Toto Audio & Microphone Controller for EMEET OfficeCore M1A (toto-orin).

Provides:
  - Native 48 kHz mono S16_LE expressive Droid Binary voice synthesis & playback
    over the EMEET OfficeCore M1A USB speakerphone (plughw:CARD=M1A,DEV=0)
  - English speech from Meow Lion's authenticated TLS voice relay
  - Live EMEET M1A microphone capture (48 kHz -> 16 kHz mono), RMS/dBFS & VAD
    diagnostics, and on-device speech-to-text via Cactus Whistle (whistle.cact)
  - Real-time coordination with Toto's 45-state Body-Eye LCD (listen, think,
    talk, curious, happy, drive, obstacle, stuck, hello, yes, no, bye)
"""
import argparse
from array import array
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
import wave

try:
    from .pcm_playback import OwnedPCM, PCMPlaybackError, DEFAULT_PLAYBACK_LEASE
    from .droid_motifs import RATE_HW, MOTIFS, MOTIF_EYE_STATES, render_droid_motif
except ImportError:
    from pcm_playback import OwnedPCM, PCMPlaybackError, DEFAULT_PLAYBACK_LEASE
    from droid_motifs import RATE_HW, MOTIFS, MOTIF_EYE_STATES, render_droid_motif

RATE_ASR = 16000
DEFAULT_ALSA_DEV = 'hw:CARD=M1A,DEV=0'
KINECT_MIC_ALSA_DEV = 'plughw:CARD=Audio,DEV=0'
KINECT_UPLOAD_FW_BIN = '/home/robot/robot-setup/audio/kinect_upload_fw'
KINECT_UAC_FIRMWARE = '/home/robot/robot-setup/audio/UACFirmware'
DEFAULT_EYE_OVERRIDE = '/home/robot/robot-data/auto-drive-stage/artifacts/eye-override.json'


def ensure_kinect_uac_audio():
    """If Kinect audio is in raw 045e:02ad bootloader state, upload UACFirmware so 045e:02bb ALSA card appears."""
    try:
        lsusb_out = subprocess.check_output(['lsusb'], text=True, timeout=3)
    except Exception:
        return False
    if '045e:02bb' in lsusb_out or '045e:02be' in lsusb_out:
        return True
    if '045e:02ad' in lsusb_out and os.path.isfile(KINECT_UPLOAD_FW_BIN) and os.path.isfile(KINECT_UAC_FIRMWARE):
        try:
            subprocess.run(
                [KINECT_UPLOAD_FW_BIN, KINECT_UAC_FIRMWARE],
                capture_output=True,
                timeout=8,
            )
            time.sleep(2.2)
            lsusb_after = subprocess.check_output(['lsusb'], text=True, timeout=3)
            return ('045e:02bb' in lsusb_after) or ('045e:02be' in lsusb_after)
        except Exception:
            return False
    return False

PIPER_PYTHON = '/home/robot/robot-data/llm-bench/speech-venv/bin/python'
BRITISH_VOICE_DIR = '/home/robot/robot-data/toto-voice/british-v1'
BRITISH_VOICE_RENDERER = os.path.join(BRITISH_VOICE_DIR, 'audio', 'original_british_tts.py')
BRITISH_VOICE_MODEL = os.path.join(BRITISH_VOICE_DIR, 'voice', 'en_GB-northern_english_male-medium.onnx')

CACTUS_PYTHON = '/home/robot/robot-data/cactus/venv/bin/python'
WHISTLE_WORKER = '/home/robot/robot-data/llm-bench/speech/whistle_worker.py'
LIVE_MIC_WAV = '/home/robot/robot-data/llm-bench/speech/live-mic-16k.wav'

# Expressive Binary-style droid motifs: tuple of (low_hz, high_hz, duration_s, wobble_hz)
'''MOTIFS = {
    'hello': (
        (620, 760, 0.14, 8),
        (900, 1120, 0.16, 12),
        (750, 980, 0.22, 16),
    ),
    'curious': (
        (440, 560, 0.15, 18),
        (560, 440, 0.13, 24),
        (660, 920, 0.22, 20),
    ),
    'happy': (
        (660, 770, 0.11, 10),
        (770, 990, 0.11, 12),
        (990, 840, 0.11, 15),
        (840, 1180, 0.20, 25),
    ),
    'delighted': (
        (660, 770, 0.11, 10),
        (770, 990, 0.11, 12),
        (990, 840, 0.11, 15),
        (840, 1180, 0.20, 25),
    ),
    'drive': (
        (520, 640, 0.10, 8),
        (640, 780, 0.13, 12),
    ),
    'obstacle': (
        (620, 460, 0.14, 22),
        (460, 580, 0.15, 18),
    ),
    'stuck': (
        (580, 410, 0.16, 30),
        (420, 310, 0.16, 35),
        (340, 250, 0.22, 25),
    ),
    'yes': (
        (540, 720, 0.10, 8),
        (720, 960, 0.14, 10),
    ),
    'no': (
        (520, 380, 0.12, 10),
        (400, 290, 0.16, 12),
    ),
    'listen': (
        (580, 760, 0.09, 6),
    ),
    'think': (
        (460, 510, 0.11, 14),
        (510, 470, 0.11, 14),
    ),
    'battery': (
        (440, 350, 0.16, 10),
        (350, 280, 0.16, 8),
        (280, 210, 0.22, 6),
    ),
    'sleepy': (
        (360, 300, 0.18, 8),
        (300, 240, 0.22, 6),
    ),
    'bye': (
        (520, 420, 0.15, 8),
        (420, 330, 0.15, 8),
        (330, 240, 0.22, 6),
    ),
}'''

'''MOTIF_EYE_STATES = {
    'hello': 'hello',
    'curious': 'curious',
    'happy': 'happy',
    'delighted': 'happy',
    'drive': 'drive',
    'obstacle': 'obstacle',
    'stuck': 'stuck',
    'yes': 'yes',
    'no': 'no',
    'listen': 'listen',
    'think': 'think',
    'battery': 'battery',
    'sleepy': 'sleepy',
    'bye': 'bye',
}'''


'''def render_droid_motif(motif, *, level=0.06, rate=RATE_HW):
    """Render a named Droid Binary motif as 1-channel (mono) S16_LE PCM bytes."""
    notes = MOTIFS.get(motif, MOTIFS['curious'])
    lvl = max(0.005, min(0.25, float(level)))
    pcm = array('h')

    def add_silence(sec):
        pcm.extend([0] * max(0, int(round(sec * rate))))

    add_silence(0.03)
    for low, high, duration, wobble in notes:
        count = max(1, int(round(duration * rate)))
        phase = 0.0
        for i in range(count):
            t = i / float(rate)
            hz = low + (high - low) * (i / float(count))
            hz += wobble * math.sin(2.0 * math.pi * 8.0 * t)
            phase += 2.0 * math.pi * hz / float(rate)
            env = max(0.0, min(1.0, t / 0.010, (count - 1 - i) / float(rate) / 0.022))
            voice = (0.75 * math.sin(phase)
                     + 0.18 * math.sin(2.0 * phase)
                     + 0.07 * math.sin(3.0 * phase))
            sample = int(round(32767.0 * lvl * env * voice))
            pcm.append(max(-32768, min(32767, sample)))
        add_silence(0.045)
    add_silence(0.04)
    if sys.byteorder != 'little':
        pcm.byteswap()
    return pcm.tobytes()'''


def analyze_pcm16_mono(pcm_bytes, rate=RATE_HW, vad_rms_threshold=8.0):
    """Compute RMS, peak dBFS, and active-speech frame ratio for S16_LE mono PCM."""
    n_samples = len(pcm_bytes) // 2
    if n_samples == 0:
        return dict(samples=0, duration_s=0.0, rms=0.0, rms_dbfs=-96.0,
                    peak=0, peak_dbfs=-96.0, vad_ratio=0.0, speech_detected=False)
    samples = array('h')
    samples.frombytes(pcm_bytes[:n_samples * 2])
    if sys.byteorder != 'little':
        samples.byteswap()

    sum_sq = 0.0
    peak = 0
    for s in samples:
        a = abs(s)
        if a > peak:
            peak = a
        sum_sq += float(s) * float(s)
    rms = math.sqrt(sum_sq / n_samples)
    rms_dbfs = round(20.0 * math.log10(max(1.0, rms) / 32768.0), 2)
    peak_dbfs = round(20.0 * math.log10(max(1.0, float(peak)) / 32768.0), 2)

    frame_len = max(1, int(rate * 0.02))  # 20 ms frames
    n_frames = max(1, n_samples // frame_len)
    active_frames = 0
    for f_idx in range(n_frames):
        chunk = samples[f_idx * frame_len:(f_idx + 1) * frame_len]
        if chunk:
            f_rms = math.sqrt(sum(float(x) * float(x) for x in chunk) / len(chunk))
            if f_rms >= vad_rms_threshold:
                active_frames += 1
    vad_ratio = round(active_frames / float(n_frames), 3)
    return dict(
        samples=n_samples,
        duration_s=round(n_samples / float(rate), 3),
        rms=round(rms, 1),
        rms_dbfs=rms_dbfs,
        peak=peak,
        peak_dbfs=peak_dbfs,
        vad_ratio=vad_ratio,
        speech_detected=(vad_ratio >= 0.06 and peak >= 260 and rms >= 16.0),
    )


def estimate_kinect_4mic_tdoa_azimuth(pcm_4ch_bytes, rate=RATE_ASR, baseline_m=0.220):
    """Estimate acoustic direction-of-arrival azimuth (-60..+60 deg) from 4-channel S16_LE Kinect mic PCM."""
    n_shorts = len(pcm_4ch_bytes) // 2
    n_frames = n_shorts // 4
    if n_frames < 256:
        return dict(ok=False, reason='insufficient_frames', azimuth_deg=0.0, confidence=0.0)
    raw = array('h')
    raw.frombytes(pcm_4ch_bytes[:n_frames * 8])
    if sys.byteorder != 'little':
        raw.byteswap()
    ch0 = raw[0::4]
    ch3 = raw[3::4]

    # Find highest-energy 100 ms window so cross-correlation locks onto the vocal transient
    win = max(128, min(n_frames, int(rate * 0.12)))
    step = max(64, win // 2)
    best_i = 0
    best_e = -1.0
    for i in range(0, max(1, n_frames - win), step):
        seg = ch0[i:i + win]
        e = sum(float(x) * float(x) for x in seg)
        if e > best_e:
            best_e = e
            best_i = i
    rms = math.sqrt(max(0.0, best_e) / float(win))
    if rms < 18.0:
        return dict(ok=False, reason='low_energy', azimuth_deg=0.0, confidence=0.0, rms=round(rms, 1))

    s0 = [float(x) for x in ch0[best_i:best_i + win]]
    s3 = [float(x) for x in ch3[best_i:best_i + win]]
    m0 = sum(s0) / len(s0)
    m3 = sum(s3) / len(s3)
    s0 = [x - m0 for x in s0]
    s3 = [x - m3 for x in s3]
    norm = math.sqrt(sum(x * x for x in s0) * sum(y * y for y in s3)) + 1e-9

    max_lag = max(2, int(math.ceil((baseline_m / 343.0) * float(rate))) + 2)
    corrs = {}
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            a = s0[lag:]
            b = s3[:len(s0) - lag]
        else:
            a = s0[:len(s0) + lag]
            b = s3[-lag:]
        corrs[lag] = sum(x * y for x, y in zip(a, b)) / norm

    best_lag = max(corrs, key=lambda k: corrs[k])
    peak_c = corrs[best_lag]
    # Parabolic sub-sample refinement
    frac = 0.0
    if -max_lag < best_lag < max_lag:
        c_prev = corrs[best_lag - 1]
        c_next = corrs[best_lag + 1]
        denom = (c_prev - 2.0 * peak_c + c_next)
        if abs(denom) > 1e-6:
            frac = max(-0.5, min(0.5, 0.5 * (c_prev - c_next) / denom))
    refined_lag = float(best_lag) + frac
    tau_s = refined_lag / float(rate)
    sin_theta = max(-1.0, min(1.0, (tau_s * 343.0) / float(baseline_m)))
    azimuth_deg = round(max(-60.0, min(60.0, math.degrees(math.asin(sin_theta)))), 1)
    return dict(
        ok=True,
        azimuth_deg=azimuth_deg,
        confidence=round(max(0.0, min(1.0, peak_c)), 3),
        lag_samples=round(refined_lag, 2),
        rms=round(rms, 1),
    )


def probe_kinect_tdoa_direction(duration_s=0.65, rate=RATE_ASR):
    """Capture a short 4-channel window from the Kinect 4-Mic Array (if available) and return TDOA azimuth."""
    ensure_kinect_uac_audio()
    dur = max(1, int(math.ceil(float(duration_s))))
    cmd = [
        'arecord', '-q',
        '-D', KINECT_MIC_ALSA_DEV,
        '-f', 'S16_LE',
        '-c', '4',
        '-r', str(rate),
        '-d', str(dur),
        '-t', 'raw',
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, check=True, timeout=dur + 3)
        return estimate_kinect_4mic_tdoa_azimuth(res.stdout, rate=rate)
    except Exception as exc:
        return dict(ok=False, reason=type(exc).__name__, azimuth_deg=0.0, confidence=0.0)


def normalize_mic_pcm16(pcm_bytes, target_peak=16000, target_rms=2800, max_gain=45.0):
    """Apply bounded DC-removal and RMS-aware automatic gain control (AGC) for far-field mic speech."""
    n_samples = len(pcm_bytes) // 2
    if n_samples == 0:
        return pcm_bytes
    samples = array('h')
    samples.frombytes(pcm_bytes[:n_samples * 2])
    if sys.byteorder != 'little':
        samples.byteswap()
    mean_val = sum(samples) / float(n_samples)
    centered = [float(s) - mean_val for s in samples]
    peak = max((abs(x) for x in centered), default=0.0)
    if peak < 240.0:
        return pcm_bytes
    rms = math.sqrt(sum(x * x for x in centered) / float(n_samples))
    gain_peak = float(target_peak) / peak
    gain_rms = (float(target_rms) / rms) if rms >= 12.0 else gain_peak
    gain = min(float(max_gain), max(gain_peak, min(gain_rms, float( 28000.0 / max(peak, 1.0) * 1.35 ))))
    if gain <= 1.05:
        return pcm_bytes
    out = array('h', (max(-30000, min(30000, int(round(x * gain)))) for x in centered))
    if sys.byteorder != 'little':
        out.byteswap()
    return out.tobytes()


def trim_pcm16_silence(pcm_bytes, rate=RATE_ASR, pad_s=0.28, min_duration_s=0.9):
    """Trim leading and trailing silence around active speech so short wake words decode cleanly."""
    n_samples = len(pcm_bytes) // 2
    if n_samples == 0:
        return pcm_bytes
    samples = array('h')
    samples.frombytes(pcm_bytes[:n_samples * 2])
    if sys.byteorder != 'little':
        samples.byteswap()
    frame_len = max(1, int(rate * 0.02))  # 20 ms frames
    n_frames = n_samples // frame_len
    if n_frames <= 4:
        return pcm_bytes
    frame_rms = []
    for i in range(n_frames):
        chunk = samples[i * frame_len:(i + 1) * frame_len]
        rms = math.sqrt(sum(float(x) * float(x) for x in chunk) / len(chunk))
        frame_rms.append(rms)
    max_rms = max(frame_rms, default=0.0)
    if max_rms < 25.0:
        return pcm_bytes
    thresh = max(20.0, min(140.0, max_rms * 0.14))
    active = [i for i, r in enumerate(frame_rms) if r >= thresh]
    if not active:
        return pcm_bytes
    pad_frames = int(round(pad_s / 0.02))
    start_f = max(0, active[0] - pad_frames)
    end_f = min(n_frames, active[-1] + 1 + pad_frames)
    min_frames = int(round(min_duration_s / 0.02))
    if (end_f - start_f) < min_frames:
        extra = min_frames - (end_f - start_f)
        start_f = max(0, start_f - extra // 2)
        end_f = min(n_frames, start_f + min_frames)
    sliced = samples[start_f * frame_len:end_f * frame_len]
    if sys.byteorder != 'little':
        sliced.byteswap()
    return sliced.tobytes()


def resample_pcm16_mono(pcm_bytes, src_rate, dst_rate):
    """Linearly resample S16_LE mono PCM from src_rate to dst_rate."""
    if src_rate == dst_rate or not pcm_bytes:
        return pcm_bytes
    src = array('h')
    src.frombytes(pcm_bytes[:(len(pcm_bytes) // 2) * 2])
    if sys.byteorder != 'little':
        src.byteswap()
    n_in = len(src)
    if n_in == 0:
        return b''
    if src_rate == 48000 and dst_rate == 16000:
        # Exact 3:1 boxcar decimation anti-aliased filter
        out = array('h', (int((src[i] + src[i + 1] + src[i + 2]) // 3) for i in range(0, n_in - 2, 3)))
    else:
        n_out = max(1, int(round(n_in * float(dst_rate) / float(src_rate))))
        ratio = (n_in - 1) / float(max(1, n_out - 1))
        out = array('h')
        for i in range(n_out):
            pos = i * ratio
            idx = int(pos)
            frac = pos - idx
            s0 = src[idx]
            s1 = src[min(n_in - 1, idx + 1)]
            out.append(int(round(s0 + (s1 - s0) * frac)))
    if sys.byteorder != 'little':
        out.byteswap()
    return out.tobytes()


class TotoAudioController:
    """Controls EMEET playback, microphone capture, Whistle ASR, and Lion speech."""
    def __init__(
        self,
        alsa_device=DEFAULT_ALSA_DEV,
        eye_override_path=DEFAULT_EYE_OVERRIDE,
        wall=time.time,
        voice_mode='binary',
        playback_lease_path=DEFAULT_PLAYBACK_LEASE,
    ):
        if voice_mode not in ('binary', 'english'):
            raise ValueError('unknown voice mode')
        if alsa_device not in (DEFAULT_ALSA_DEV, 'plughw:CARD=M1A,DEV=0', KINECT_MIC_ALSA_DEV):
            raise ValueError('unsupported ALSA device')
        OwnedPCM(playback_lease_path)  # Inert path validation; never allow unleased speech.
        self.alsa_device = alsa_device
        self.eye_override_path = eye_override_path
        self.wall = wall
        self.voice_mode = voice_mode
        # Candidate defaults are fail-closed if the qualified private runtime
        # directory has not been provisioned. No constructor filesystem I/O.
        self.playback_lease_path=playback_lease_path
        self._jobs=set()
        self._jobs_lock=threading.Lock()
        self._closing=False

    def _set_eye(self, state, duration_s=3.0):
        if not self.eye_override_path or not state:
            return
        try:
            os.makedirs(os.path.dirname(self.eye_override_path), exist_ok=True)
            with open(self.eye_override_path, 'w') as f:
                json.dump({'state': state, 'until': self.wall() + float(duration_s)}, f)
        except Exception:
            pass

    def _start_pcm(self,pcm_bytes,rate,timeout_s,cancel_event=None):
        if type(rate) is not int or not 8000<=rate<=48000:
            raise ValueError('invalid PCM rate')
        if not isinstance(pcm_bytes,bytes) or not pcm_bytes or len(pcm_bytes)%2 or len(pcm_bytes)>rate*2*30:
            raise ValueError('bounded mono PCM required')
        pcm_48k = resample_pcm16_mono(pcm_bytes, rate, RATE_HW) if rate != RATE_HW else pcm_bytes
        wait_until = time.monotonic() + min(3.5, float(timeout_s))
        while True:
            try:
                job=OwnedPCM(self.playback_lease_path).start(pcm_48k,device=self.alsa_device,
                        timeout_s=timeout_s,cancel_event=cancel_event)
                break
            except Exception:
                if time.monotonic() >= wait_until or (cancel_event is not None and cancel_event.is_set()):
                    raise
                time.sleep(0.05)
        return job,len(pcm_48k)//2

    def play_pcm_mono(self, pcm_bytes, rate=RATE_HW, timeout_s=20.0, *, cancel_event=None):
        job,samples=self._start_pcm(pcm_bytes,rate,timeout_s,cancel_event)
        job.wait()
        return samples

    def play_motif(self, motif, *, level=0.06, update_eye=True):
        pcm = render_droid_motif(motif, level=level, rate=RATE_HW)
        dur = max(1.8, len(pcm) / (2.0 * RATE_HW) + 0.8)
        if update_eye and motif in MOTIF_EYE_STATES:
            self._set_eye(MOTIF_EYE_STATES[motif], duration_s=dur)
        try:
            job,samples=self._start_pcm(pcm,RATE_HW,20.0)
        except Exception:
            return dict(motif=motif, eye_state=MOTIF_EYE_STATES.get(motif), samples=0,
                        duration_s=0.0, dropped=True)
        job.wait()
        return dict(motif=motif, eye_state=MOTIF_EYE_STATES.get(motif), samples=samples,
                    duration_s=round(samples / float(RATE_HW), 3))

    def play_motif_async(self, motif, *, level=0.05):
        """Start one owned cue without queueing; True means launched, not heard.

        The retained waiter owns timeout/cancel/reap/lease/private-file cleanup.
        A busy speaker drops this optional navigation cue without blocking drive.
        """
        try:
            pcm = render_droid_motif(motif, level=level, rate=RATE_HW)
            # Launch, registration and failure cleanup share the close barrier.
            # close may wait for an in-progress launch; it never reports success
            # while an admitted but unregistered child can still start playing.
            with self._jobs_lock:
                if self._closing:
                    return False
                job=None
                thread=None
                try:
                    job,_=self._start_pcm(pcm,RATE_HW,5.0)
                    def reap():
                        try:
                            job.wait()
                        except Exception:
                            pass  # Optional cue failure never changes navigation state.
                        finally:
                            with self._jobs_lock:
                                self._jobs.discard((job,thread))
                    thread=threading.Thread(target=reap,name='toto-audio-cue',daemon=True)
                    self._jobs.add((job,thread))
                    thread.start()
                except Exception:
                    self._jobs.discard((job,thread))
                    if job is not None:
                        job.cancel()
                        try:
                            job.wait()
                        except Exception:
                            pass
                    raise
            return True
        except Exception:
            return False

    def close_playback(self):
        """Permanently close async cue admission and cancel/reap owned cues.

        Not a barrier for synchronous PCM/speech, filesystem timing or physical
        audio stop. No service/mixer action; an in-progress launch is serialized.
        """
        with self._jobs_lock:
            self._closing=True
            jobs=tuple(self._jobs)
        for job,_ in jobs:
            job.cancel()
        deadline=time.monotonic()+5.0
        for _,thread in jobs:
            thread.join(timeout=max(0,deadline-time.monotonic()))
        return all(not thread.is_alive() for _,thread in jobs)

    def speak_text(self, text, *, intro_motif='hello', level_scale=0.65,
                   mode=None, cancel_event=None):
        """Speak using the configured Binary or English renderer.

        ``level_scale`` remains for API compatibility; stock English output is
        rendered at its fixed 0.65 volume.  This method deliberately does not
        touch the eye, mixer, or audio services.
        """
        if not isinstance(text, str):
            raise ValueError('Text must be a string')
        if any(ord(c) < 32 or ord(c) == 127 for c in text):
            raise ValueError('Text contains control characters')
        clean_text = text.strip()
        if not clean_text:
            raise ValueError('Text must be non-empty')
        if len(clean_text) > 600:
            raise ValueError('Text must be at most 600 characters')
        if not isinstance(level_scale, (int, float)) or isinstance(level_scale, bool) or not 0.05 <= level_scale < 0.99:
            raise ValueError('level_scale must be between 0.05 and 0.99')
        selected_mode = self.voice_mode if mode is None else mode
        if selected_mode not in ('binary', 'english'):
            raise ValueError('unknown voice mode')
        if intro_motif is None:
            intro_motif = 'curious'
        if intro_motif not in MOTIFS:
            raise ValueError('unknown motif')
        if cancel_event is not None and cancel_event.is_set():
            return dict(spoken_text=clean_text, mode=selected_mode, played=False)

        try:
            from .voice_output import VoiceOutput, VoiceOutputError
        except ImportError:
            from voice_output import VoiceOutput, VoiceOutputError
        voice = VoiceOutput(python_path=PIPER_PYTHON, renderer_path=BRITISH_VOICE_RENDERER,
                            model_path=BRITISH_VOICE_MODEL, sink='alsa:plughw:CARD=M1A,DEV=0',
                            playback_lease_path=self.playback_lease_path,
                            english_provider=os.environ.get('TOTO_ENGLISH_PROVIDER', 'lion'),
                            lion_config_path=os.environ.get('TOTO_LION_VOICE_CONFIG',
                                '/home/robot/robot-data/dashboard-secrets/lion-voice.json'))
        started = time.monotonic()
        timing = {}
        def playback_started():
            # Player handoff, not measured acoustic onset at the speaker.
            timing.setdefault('ready_seconds', round(time.monotonic() - started, 3))
            return True
        def playback_ended(success):
            if 'ready_seconds' in timing:
                timing['playback_seconds'] = round(time.monotonic() - started - timing['ready_seconds'], 3)
        error = None
        speaker_wait_until = started + 1.5
        while True:
            if cancel_event is not None and cancel_event.is_set():
                played = False
                break
            try:
                played = voice.respond(clean_text, mode=selected_mode, motif=intro_motif, quiet=False,
                                       cancel_event=cancel_event, on_playback_start=playback_started,
                                       on_playback_end=playback_ended)
                break
            except VoiceOutputError as exc:
                # A short reaction cue can own the speaker just as an answer
                # becomes ready. Retry only refusals before any playback.
                busy = str(exc) in ('voice output busy', 'speaker busy or output no longer eligible')
                if busy and not timing and time.monotonic() < speaker_wait_until:
                    time.sleep(.025)
                    continue
                error = 'speaker_busy' if busy else type(exc).__name__
                played = False
                break
            except Exception as exc:
                error = type(exc).__name__
                played = False
                break
        result = dict(spoken_text=clean_text, mode=selected_mode, played=bool(played), **timing)
        if error is not None:
            result['speech_error'] = error
        return result

    def record_microphone(self, seconds=4.0, wav_16k_out=LIVE_MIC_WAV, update_eye=True, *, endpoint=False, voice_gate=None):
        """Capture mono 48 kHz audio from EMEET M1A microphone (or Kinect 4-Mic Array fallback) and save 16 kHz WAV."""
        dur = max(1, min(15, int(math.ceil(float(seconds)))))
        if update_eye:
            self._set_eye('listen', duration_s=dur + 1.0)
        used_device = self.alsa_device

        def _build_arecord_cmd(dev):
            return [
                'arecord', '-q',
                '-D', dev,
                '--period-size=1024',
                '--buffer-size=4096',
                '-f', 'S16_LE',
                '-c', '1',
                '-r', str(RATE_HW),
                '-d', str(dur),
                '-t', 'raw',
            ]

        endpoint_stats = {}
        def capture(dev):
            nonlocal endpoint_stats
            if endpoint:
                try:
                    from speech_capture import capture_utterance
                    pcm, endpoint_stats = capture_utterance(dev, rate=RATE_HW,
                        start_timeout=float(seconds), frame_gate=voice_gate)
                    return pcm
                except ImportError:
                    endpoint_stats = {'endpoint_error': 'vad_unavailable'}
            return subprocess.run(_build_arecord_cmd(dev), capture_output=True,
                                  check=True, timeout=dur + 5).stdout

        try:
            pcm_48k = capture(used_device)
        except subprocess.CalledProcessError:
            if used_device != KINECT_MIC_ALSA_DEV:
                ensure_kinect_uac_audio()
                used_device = KINECT_MIC_ALSA_DEV
                pcm_48k = capture(used_device)
            else:
                raise
        stats = analyze_pcm16_mono(pcm_48k, rate=RATE_HW)
        stats.update(endpoint_stats)
        stats['capture_device'] = used_device
        raw_16k = resample_pcm16_mono(pcm_48k, RATE_HW, RATE_ASR)
        pcm_16k = normalize_mic_pcm16(trim_pcm16_silence(raw_16k, rate=RATE_ASR))
        if wav_16k_out:
            os.makedirs(os.path.dirname(wav_16k_out), exist_ok=True)
            with wave.open(str(wav_16k_out), 'wb') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(RATE_ASR)
                wf.writeframes(pcm_16k)
        stats['wav_16k'] = str(wav_16k_out) if wav_16k_out else None
        return stats

    @staticmethod
    def transcribe_wav_16k(wav_path):
        """Transcribe a 16 kHz mono WAV on-device using Cactus Whistle (whistle.cact)."""
        payload = json.dumps({'id': 1, 'wav': str(Path(wav_path).resolve())}) + '\n'
        proc = subprocess.run(
            [CACTUS_PYTHON, WHISTLE_WORKER],
            input=payload,
            capture_output=True,
            text=True,
            check=True,
            timeout=45,
        )
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        reply = lines[-1] if lines else {}
        return dict(
            text=(reply.get('text') or '').strip(),
            load_s=lines[0].get('load_s') if lines else None,
        )

    def listen_and_transcribe(self, seconds=4.0, chime=True):
        """Play listen chime, capture EMEET M1A mic, and transcribe on-device with Whistle."""
        if chime:
            self.play_motif('listen', level=0.04, update_eye=True)
        mic_stats = self.record_microphone(seconds=seconds, wav_16k_out=LIVE_MIC_WAV)
        self._set_eye('think', duration_s=3.5)
        asr = self.transcribe_wav_16k(LIVE_MIC_WAV)
        return dict(microphone=mic_stats, transcription=asr)


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--device', default=DEFAULT_ALSA_DEV)
    ap.add_argument('--eye-override', default=DEFAULT_EYE_OVERRIDE)
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument('--motif', choices=sorted(MOTIFS), help='play an expressive Droid Binary motif')
    grp.add_argument('--say', help='speak English text on-device via Piper TTS + EMEET M1A speaker')
    grp.add_argument('--record-seconds', type=float, help='record EMEET M1A microphone and compute levels/VAD')
    grp.add_argument('--listen-seconds', type=float, help='record EMEET M1A mic and transcribe via Cactus Whistle')
    grp.add_argument('--transcribe-wav', help='transcribe an existing 16 kHz WAV under /home/robot/robot-data/llm-bench/speech')
    ap.add_argument('--level', type=float, default=0.06, help='motif amplitude level (0.01..0.25)')
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    ctl = TotoAudioController(alsa_device=args.device, eye_override_path=args.eye_override)
    if args.motif:
        res = ctl.play_motif(args.motif, level=args.level)
    elif args.say:
        res = ctl.speak_text(args.say, mode='english')
    elif args.record_seconds:
        res = ctl.record_microphone(seconds=args.record_seconds)
    elif args.listen_seconds:
        res = ctl.listen_and_transcribe(seconds=args.listen_seconds)
    else:
        res = ctl.transcribe_wav_16k(args.transcribe_wav)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
