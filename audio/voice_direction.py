"""Transient Kinect direction, paired with EMEET speech. No motion authority."""
from collections import deque
import atexit
import json
import math
import os
from pathlib import Path
import re
import select
import statistics
import subprocess
import threading
import time

ROOT = Path.home() / 'robot-data/voice-direction'
TTL = 8.0
DEVICE = 'hw:CARD=Audio,DEV=0'


def unknown(reason='unavailable', now=None):
    return dict(source='kinect_4mic_tdoa', speech_source='emeet_m1a', ok=False,
                bearing='unknown', confidence=0.0, calibrated=False,
                front_back_ambiguous=True, reason=reason,
                observed_monotonic=time.monotonic() if now is None else now)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def checked_direction(receipt, now=None):
    now = time.monotonic() if now is None else now
    if not isinstance(receipt, dict):
        return unknown(now=now)
    stamp = receipt.get('observed_monotonic')
    confidence = receipt.get('confidence')
    if not (_finite(stamp) and _finite(now) and 0 <= now - stamp <= TTL):
        return unknown('stale', now)
    if not (receipt.get('ok') is True and receipt.get('calibrated') is True
            and receipt.get('source') == 'kinect_4mic_tdoa'
            and receipt.get('speech_source') == 'emeet_m1a'
            and receipt.get('front_back_ambiguous') is True
            and receipt.get('bearing') in ('left', 'center', 'right')
            and _finite(confidence) and .55 <= confidence <= 1):
        return unknown('uncertain', now)
    checked = dict(source='kinect_4mic_tdoa', speech_source='emeet_m1a', ok=True,
                bearing=receipt['bearing'], confidence=round(confidence, 3),
                calibrated=True, front_back_ambiguous=True,
                observed_monotonic=stamp, reason='ok')
    angle = receipt.get('azimuth_deg')
    if _finite(angle) and -90 <= angle <= 90:
        checked['azimuth_deg'] = round(angle, 1)
    return checked


def direction_context(receipt, now=None):
    d = checked_direction(receipt, now)
    context = ('Acoustic evidence for this utterance only; EMEET heard the speech and '
               'the Kinect microphone array estimated its direction. This is relative '
               'to the front of the Kinect/camera, not a room position or compass bearing. '
               'The linear array cannot distinguish front from behind, identify a person, '
               'or measure distance. It grants no action or movement authority. ')
    if d['ok']:
        context += 'Current coarse voice bearing: ' + d['bearing'] + '. '
    else:
        context += 'Current voice bearing: UNKNOWN. Do not guess a side from earlier turns. '
    return context


_QUESTION = re.compile(
    r'\b(?:locate\s+(?:my\s+)?voice|sound\s+direction|'
    r'where\s+(?:did\s+that\s+sound\s+come\s+from|(?:is|does)\s+my\s+voice\b)|'
    r'(?:which|what)\s+(?:side|direction)\b.*\b(?:voice|speaking|talking|hear)|'
    r'where\s+am\s+i\s+(?:speaking|talking)\s+from|'
    r'(?:can\s+you\s+)?(?:tell|hear)\b.*\bwhere\s+(?:i\s+am|i\'m)\s+(?:speaking|talking))', re.I)
_TURN_REQUEST = re.compile(r'\bturn\s+towards?\s+(?:my\s+)?voice\b', re.I)


def direction_reply(text, receipt, now=None):
    if not isinstance(text, str) or not (_QUESTION.search(text) or _TURN_REQUEST.search(text)):
        return None
    d = checked_direction(receipt, now)
    if not d['ok']:
        return "I can hear you, but I can't confidently tell which direction your voice is coming from yet."
    if d['bearing'] == 'center':
        reply = "Your voice sounds centered relative to my camera; I can't distinguish in front from behind."
    else:
        reply = "Your voice sounds to my camera's " + d['bearing'] + "."
    return reply


def _atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    with temp.open('w') as stream:
        os.chmod(temp, 0o600)
        json.dump(value, stream, allow_nan=False)
    os.replace(temp, path)


def summarize(samples, start, end, calibration, now=None, voiced_intervals=None, diagnostics=None):
    """Require consistent, contemporaneous frames from the EMEET utterance."""
    now = time.monotonic() if now is None else now
    timed_window = ()
    def finish(receipt, reason, window=(), selected=(), intervals=()):
        if isinstance(diagnostics, dict):
            ages = [now - s.get('observed_monotonic') for s in timed_window
                    if _finite(s.get('observed_monotonic')) and _finite(now)
                    and now >= s.get('observed_monotonic')]
            rejection_hist = {}
            raw_rejection_hist = {}
            if len(timed_window) > len(window):
                rejection_hist['speech_overlap_below_80_percent'] = len(timed_window) - len(window)
            for s in window:
                if s not in selected:
                    label = s.get('reason') if isinstance(s.get('reason'), str) else 'unqualified'
                    if s.get('ok') is True and s.get('confidence', 0) < .55:
                        label = 'below_utterance_confidence'
                    rejection_hist[label] = rejection_hist.get(label, 0) + 1
            for s in timed_window:
                if s.get('ok') is True and s.get('confidence', 0) >= .55:
                    continue
                label = s.get('reason') if isinstance(s.get('reason'), str) else 'unqualified'
                if s.get('ok') is True:
                    label = 'below_utterance_confidence'
                raw_rejection_hist[label] = raw_rejection_hist.get(label, 0) + 1
            diagnostics.update({
                'speechwindow_duration': round(end - start, 3) if _finite(start) and _finite(end) else 0.0,
                'voiced_duration': round(sum(hi - lo for lo, hi in intervals), 3),
                'window_sample_count': len(timed_window),
                'overlap_count': len(window),
                'qualified_count': len(selected),
                'rejection_reason_hist': rejection_hist,
                'raw_rejection_reason_hist': raw_rejection_hist,
                'final_reason': reason,
                'maxsample_age_s': round(max(ages), 3) if ages else None,
            })
            # Keep this strictly diagnostic: all timed frames are represented,
            # including rejected frames and optional estimator shadow details.
            candidates = [s for s in timed_window if s.get('ok') is True]
            diagnostics['candidate_count'] = len(candidates)
            diagnostics['candidate_belowconfidence_count'] = sum(
                1 for s in candidates if not _finite(s.get('confidence')) or s.get('confidence') < .55)
            values = []
            fits = []
            shadows = []
            for s in timed_window:
                sd = s.get('signal_diagnostics')
                if not isinstance(sd, dict):
                    continue
                for key, dest in (('median_coherence', values), ('fit', fits)):
                    if _finite(sd.get(key)):
                        dest.append(float(sd[key]))
                if 'spatial_shadow' in sd:
                    shadows.append(sd['spatial_shadow'])
            for name, vals in (('coherence', values), ('fit', fits)):
                diagnostics[name + '_min'] = round(min(vals), 6) if vals else None
                diagnostics[name + '_median'] = round(statistics.median(vals), 6) if vals else None
                diagnostics[name + '_max'] = round(max(vals), 6) if vals else None
            if shadows:
                diagnostics['spatial_shadow'] = shadows[-1]
            voiced_shadows = [s.get('signal_diagnostics', {}).get('spatial_shadow') for s in window]
            voiced_shadows = [s for s in voiced_shadows if isinstance(s, dict)
                             and _finite(s.get('azimuth_deg')) and _finite(s.get('joint_score'))]
            if voiced_shadows:
                angle = statistics.median(s['azimuth_deg'] for s in voiced_shadows)
                diagnostics['spatial_shadow_summary'] = dict(
                    source='spatial_shadow_not_authority', motion_enabled=False,
                    window_count=len(voiced_shadows), median_azimuth_deg=angle,
                    median_absolute_deviation_deg=statistics.median(
                        abs(s['azimuth_deg'] - angle) for s in voiced_shadows),
                    median_joint_score=statistics.median(s['joint_score'] for s in voiced_shadows))
        return receipt
    if not (_finite(start) and _finite(end) and 0 < end - start <= 25):
        return finish(unknown('no_speech_window', now), 'no_speech_window')
    if not isinstance(voiced_intervals, (list, tuple)) or not 1 <= len(voiced_intervals) <= 1250:
        return finish(unknown('no_voiced_intervals', now), 'no_voiced_intervals')
    intervals = []
    for pair in voiced_intervals:
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2
                and all(_finite(v) for v in pair) and start <= pair[0] < pair[1] <= end
                and (not intervals or pair[0] >= intervals[-1][1])):
            return finish(unknown('invalid_voiced_intervals', now), 'invalid_voiced_intervals', intervals=intervals)
        intervals.append(pair)
    def speech_overlap(s):
        a, b = s.get('window_start_monotonic'), s.get('observed_monotonic')
        if not (_finite(a) and _finite(b) and 0 < b - a <= .5):
            return False
        covered = sum(max(0, min(b, hi) - max(a, lo)) for lo, hi in intervals)
        return covered >= .8 * (b - a)
    timed_window = [s for s in samples if start <= s.get('window_start_monotonic', float('-inf'))
                    and s.get('observed_monotonic', float('inf')) <= end]
    window = [s for s in timed_window if speech_overlap(s)]
    selected = [s for s in window if s.get('ok') is True
                and s.get('confidence', 0) >= .55]
    if len(selected) < 3 or len(selected) < .5 * len(window):
        return finish(unknown('insufficient_direction_evidence', now),
                      'insufficient_direction_evidence', window, selected, intervals)
    angles = [s['azimuth_deg'] for s in selected]
    angle = statistics.median(angles)
    if statistics.median(abs(a - angle) for a in angles) > 12:
        return finish(unknown('multiple_or_moving_sources', now),
                      'multiple_or_moving_sources', window, selected, intervals)
    agreeing = [s for s in selected if abs(s['azimuth_deg'] - angle) <= 18]
    if len(agreeing) < .75 * len(selected):
        return finish(unknown('multiple_or_moving_sources', now),
                      'multiple_or_moving_sources', window, selected, intervals)
    cutoff = calibration.get('center_deg', 15)
    side = 'center' if abs(angle) < cutoff else ('right' if angle > 0 else 'left')
    result = dict(agreeing[-1], bearing=side, azimuth_deg=round(angle, 1),
                  confidence=statistics.median(s['confidence'] for s in agreeing),
                  speech_source='emeet_m1a', calibrated=calibration.get('calibrated') is True,
                  front_back_ambiguous=True, reason='ok')
    checked = checked_direction(result, now)
    return finish(checked, checked.get('reason', 'uncertain'), window, selected, intervals)


class DirectionalHearing:
    """One extra Kinect handle; no PCM saved. In-memory frames expire after 32 s.

    Bounded, timestamped metadata files support calibration/diagnosis; they
    are not model evidence and are overwritten with unavailable state on close.
    """
    def __init__(self, controller, *, enabled=True, root=ROOT):
        self.controller, self.enabled, self.root = controller, enabled, Path(root)
        self.original_record = controller.record_microphone
        self.original_speak = controller.speak_text
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.samples = deque(maxlen=200)
        self.utterance_history = deque(maxlen=16)
        self.thread = None
        self.proc = None
        self.pause = threading.Event()
        self.released = threading.Event()
        self.released.set()
        self.speaking = 0
        self.speech_ended = float('-inf')
        self.error = 'starting' if enabled else 'disabled'
        self.calibration = dict(sign=1, center_deg=15, calibrated=False)

    def _load_calibration(self):
        calibration = dict(sign=1, center_deg=15, calibrated=False)
        try:
            raw = (self.root / 'calibration.json').read_bytes()
            if len(raw) > 2048:
                raise ValueError('oversized calibration')
            d = json.loads(raw)
            if (type(d) is dict and d.get('version') == 1 and d.get('sign') in (-1, 1)
                    and type(d.get('sign')) is int and _finite(d.get('center_deg'))
                    and 5 <= d['center_deg'] <= 30 and type(d.get('calibrated')) is bool):
                calibration = {k: d[k] for k in ('sign', 'center_deg', 'calibrated')}
        except (OSError, ValueError, TypeError):
            pass
        self.calibration = calibration

    def attach(self):
        if not self.enabled:
            return
        self.controller.record_microphone = self.record
        self.controller.speak_text = self.speak
        self.thread = threading.Thread(target=self._run, name='kinect-bearing', daemon=True)
        self.thread.start()
        atexit.register(self.close)

    def close(self):
        self.stop.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(2)
        if self.controller.record_microphone == self.record:
            self.controller.record_microphone = self.original_record
        if self.controller.speak_text == self.speak:
            self.controller.speak_text = self.original_speak
        if self.enabled:
            try:
                for name in ('diagnostics.json', 'utterance.json'):
                    _atomic_json(self.root / name, dict(unknown('closed'), sampled_at=time.time(), motion_enabled=False))
                _atomic_json(self.root / 'utterance-diagnostics.json', dict(
                    final_reason='closed', window_sample_count=0, overlap_count=0,
                    qualified_count=0, rejection_reason_hist={}, raw_rejection_reason_hist={}, maxsample_age_s=None,
                    speechwindow_duration=0.0, voiced_duration=0.0,
                    sampled_at=time.time(), motion_enabled=False))
                _atomic_json(self.root / 'utterance-diagnostics-history.json',
                             dict(version=1, entries=[], last_reason='closed'))
            except OSError:
                pass

    def speak(self, *args, **kwargs):
        with self.lock:
            self.speaking += 1
        try:
            return self.original_speak(*args, **kwargs)
        finally:
            with self.lock:
                self.speaking -= 1
                self.speech_ended = time.monotonic()

    def _speaker_active(self):
        with self.lock:
            if self.speaking or time.monotonic() - self.speech_ended < .8:
                return True
        # Read the actual hardware playback state, including dashboard speech/motifs.
        try:
            state = Path('/proc/asound/M1A/pcm0p/sub0/status').read_text()
            return 'RUNNING' in state or 'DRAINING' in state
        except OSError:
            return True  # Unknown echo state cannot establish a person's bearing.

    def _run(self):
        try:
            from voice_direction_estimator import estimate_direction
        except ImportError:
            self.error = 'estimator_unavailable'
            return
        frame_bytes, hop_bytes = 5120 * 16, 2560 * 16
        last_playback, last_status = float('-inf'), float('-inf')
        while not self.stop.is_set():
            if self.pause.is_set() or not Path('/proc/asound/M1A').exists():
                self.error = 'emeet_unavailable'
                self.stop.wait(1)
                continue
            pending = bytearray()
            try:
                self.released.clear()
                self.proc = subprocess.Popen(
                    ['arecord', '-q', '-D', DEVICE, '--period-size=256', '--buffer-size=2048',
                     '-f', 'S32_LE', '-c', '4', '-r', '16000', '-t', 'raw'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0)
                last_data = time.monotonic()
                while not self.stop.is_set() and not self.pause.is_set() and Path('/proc/asound/M1A').exists():
                    if time.monotonic() - last_data > 2:
                        raise TimeoutError('capture stalled')
                    if not select.select([self.proc.stdout], [], [], .1)[0]:
                        continue
                    chunk = os.read(self.proc.stdout.fileno(), 65536)
                    if not chunk:
                        raise RuntimeError('capture unavailable')
                    last_data = time.monotonic()
                    pending.extend(chunk)
                    if self._speaker_active():
                        last_playback = last_data
                    while len(pending) >= frame_bytes:
                        stamp = last_data - (len(pending) - frame_bytes) / (16000 * 16)
                        self._load_calibration()
                        if stamp - .32 - last_playback < .8:
                            sample = unknown('toto_playback', stamp)
                        else:
                            signal_diagnostics = {}
                            sample = estimate_direction(bytes(pending[:frame_bytes]),
                                sign=self.calibration['sign'], center_deg=self.calibration['center_deg'],
                                diagnostics=signal_diagnostics)
                            if signal_diagnostics:
                                sample['signal_diagnostics'] = signal_diagnostics
                            sample['observed_monotonic'] = stamp
                        sample['window_start_monotonic'] = stamp - .32
                        del pending[:hop_bytes]
                        with self.lock:
                            self.samples.append(sample)
                        self.error = ''
                        if stamp - last_status >= 1:
                            last_status = stamp
                            try:
                                _atomic_json(self.root / 'diagnostics.json', dict(
                                    sample, sampled_at=time.time(), calibrated=self.calibration['calibrated'],
                                    speech_source='emeet_m1a', motion_enabled=False))
                            except OSError:
                                pass
            except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                self.error = type(exc).__name__
            finally:
                proc, self.proc = self.proc, None
                if proc is not None:
                    if proc.poll() is None:
                        proc.terminate()
                    try:
                        proc.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        proc.kill(); proc.wait(timeout=.5)
                self.released.set()
            self.stop.wait(.5)

    def record(self, *args, **kwargs):
        try:
            stats = self.original_record(*args, **kwargs)
        except subprocess.CalledProcessError as exc:
            # Preserve the controller's existing Kinect fallback after an EMEET
            # failure. Release only our own handle before one bounded retry.
            if not self.enabled or 'CARD=Audio' not in str(exc.cmd):
                raise
            self.pause.set()
            try:
                if not self.released.wait(1.5):
                    raise
                stats = self.original_record(*args, **kwargs)
            finally:
                self.pause.clear()
        receipt = unknown('no_qualified_speech')
        direction_diagnostics = {}
        if (stats.get('speech_detected') is True and
                stats.get('capture_device') in ('hw:CARD=M1A,DEV=0', 'plughw:CARD=M1A,DEV=0')):
            with self.lock:
                samples = list(self.samples)
            receipt = summarize(samples, stats.get('speech_started_monotonic'),
                                stats.get('speech_ended_monotonic'), self.calibration,
                                voiced_intervals=stats.get('speech_voiced_intervals_monotonic'),
                                diagnostics=direction_diagnostics)
        else:
            direction_diagnostics.update({
                'speechwindow_duration': 0.0, 'voiced_duration': 0.0,
                'window_sample_count': 0, 'overlap_count': 0, 'qualified_count': 0,
                'rejection_reason_hist': {}, 'final_reason': 'no_qualified_speech',
                'raw_rejection_reason_hist': {},
                'maxsample_age_s': None,
            })
        stats['voice_direction'] = receipt
        entry = dict(
            speech_started_monotonic=stats.get('speech_started_monotonic'),
            speech_ended_monotonic=stats.get('speech_ended_monotonic'),
            capture_device=stats.get('capture_device'), sampled_at=time.time(),
            diagnostics=dict(direction_diagnostics))
        with self.lock:
            self.utterance_history.append(entry)
            history = list(self.utterance_history)
        try:
            _atomic_json(self.root / 'utterance.json', dict(receipt, sampled_at=time.time(), motion_enabled=False))
        except OSError:
            pass
        try:
            _atomic_json(self.root / 'utterance-diagnostics.json', dict(
                direction_diagnostics, sampled_at=time.time(), motion_enabled=False))
            _atomic_json(self.root / 'utterance-diagnostics-history.json', dict(
                version=1, entries=history, last_reason=direction_diagnostics.get('final_reason')))
        except OSError:
            pass
        return stats
