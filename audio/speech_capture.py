"""Bounded microphone endpointing; no playback or robot-control dependencies."""
from array import array
from collections import deque
import math
import os
from pathlib import Path
import select
import subprocess
import sys
import time

FRAME_MS = 20


def _append_voiced_interval(intervals, start, end):
    """Record one frame, merging only truly adjacent voiced frames."""
    if start is None or end is None:
        return
    if intervals and start - intervals[-1][1] <= 1e-6:
        intervals[-1][1] = end
    else:
        intervals.append([float(start), float(end)])


class UtteranceEndpoint:
    """Keep a short pre-roll, then wait for silence instead of cutting a sentence."""
    def __init__(self, *, start_timeout=2.0, silence_seconds=.5, max_speech_seconds=15.0,
                 start_votes=5, vote_window=8, pre_roll_frames=15):
        self.start_frames = max(10, math.ceil(start_timeout * 50))
        self.silence_frames = max(15, math.ceil(silence_seconds * 50))
        self.max_frames = max(50, math.ceil(max_speech_seconds * 50))
        self.pre_roll = deque(maxlen=pre_roll_frames)
        if not 1 <= start_votes <= vote_window <= 25:
            raise ValueError('invalid speech onset window')
        self.start_votes = start_votes
        self.vote_window = vote_window
        self.recent = deque(maxlen=vote_window)
        self.frames = []
        self.total = self.voiced = self.silence = 0
        self.started = False
        self.reason = None

    def feed(self, frame, is_speech):
        if self.reason:
            raise RuntimeError('endpoint already complete')
        self.total += 1
        if not self.started:
            self.pre_roll.append(frame)
            self.recent.append(bool(is_speech))
            if sum(self.recent) >= self.start_votes:
                self.started = True
                self.voiced = sum(self.recent)
                self.frames.extend(self.pre_roll)
            elif self.total >= self.start_frames + self.vote_window or (
                    self.total >= self.start_frames and not any(self.recent)):
                self.reason = 'no_speech'
        else:
            self.frames.append(frame)
            self.voiced += bool(is_speech)
            self.silence = 0 if is_speech else self.silence + 1
            if self.silence >= self.silence_frames:
                self.reason = 'silence'
            elif len(self.frames) >= self.max_frames:
                self.reason = 'maximum_duration'
        return self.reason is not None

    def result(self):
        return b''.join(self.frames if self.started else self.pre_roll), {
            'speech_detected': self.started and self.voiced >= 6,
            'endpoint_reason': self.reason,
            'voiced_seconds': round(self.voiced * .02, 2),
            'capture_seconds': round(self.total * .02, 2),
        }


def _vad():
    # Private deployment dependency; never modifies system Python packages.
    vendor = Path(os.environ.get('TOTO_VAD_PATH', str(
        Path.home() / 'robot-data/toto-conversation-20261022/python')))
    if str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    import webrtcvad
    return webrtcvad.Vad(2)


def voiced_frame(frame, vad, rate, rms_floor=16.):
    samples = array('h', frame)
    if sys.byteorder != 'little':
        samples.byteswap()
    rms = math.sqrt(sum(x * x for x in samples) / max(1, len(samples)))
    # The M1A capture level is low. Boost only VAD input, never the saved signal.
    gain = min(8., 12000. / max(1, max(map(abs, samples), default=0)))
    boosted = array('h', (int(x * gain) for x in samples))
    if sys.byteorder != 'little':
        boosted.byteswap()
    return bool(vad.is_speech(boosted.tobytes(), rate) and rms >= rms_floor)


def capture_utterance(device, *, rate=48000, start_timeout=2.0,
                      silence_seconds=.5, max_speech_seconds=15.0,
                      stop_event=None, abort_event=None, on_ready=None,
                      on_speech=None, start_votes=5, vote_window=8, rms_floor=16.,
                      frame_gate=None):
    if frame_gate is not None and rate != 48000:
        raise ValueError('speaker-filtered capture requires 48 kHz input')
    vad = _vad()
    endpoint = UtteranceEndpoint(start_timeout=start_timeout + (.8 if frame_gate else 0),
        silence_seconds=silence_seconds, max_speech_seconds=max_speech_seconds,
        start_votes=1 if frame_gate else start_votes,
        vote_window=1 if frame_gate else vote_window,
        pre_roll_frames=50 if frame_gate else 15)
    # Keep rejected speech only for a direct wake-name retry in normal listening.
    # This adds no microphone handle or capture time and cannot trigger barge-in.
    recovery = (UtteranceEndpoint(start_timeout=start_timeout,
        silence_seconds=silence_seconds, max_speech_seconds=max_speech_seconds,
        start_votes=start_votes, vote_window=vote_window)
        if getattr(frame_gate, 'wake_recovery', False) is True
        and on_speech is None and stop_event is None else None)
    command = ['arecord', '-q', '-D', device, '--period-size=1024',
        '--buffer-size=4096', '-f', 'S16_LE', '-c', '1', '-r', str(rate), '-t', 'raw']
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            bufsize=0)
    frame_bytes = rate * FRAME_MS // 1000 * 2
    pending = bytearray()
    deadline = time.monotonic() + start_timeout + max_speech_seconds + 2
    last_data = time.monotonic()
    finish_grace = None
    speech_first = speech_last = raw_first = raw_last = None
    speech_voiced_intervals = []
    raw_voiced_intervals = []
    sample_frame_end = None
    try:
        if on_ready:
            on_ready()
        while not endpoint.reason:
            stopping = stop_event is not None and stop_event.is_set()
            if stopping and finish_grace is None:
                finish_grace = time.monotonic() + (.8 if frame_gate else .3)
            # Complete an onset that began near the end of playback, preserving
            # its pre-roll instead of losing the first word between mic owners.
            if (abort_event is not None and abort_event.is_set()) or (stopping
                    and not endpoint.started and ((not any(endpoint.recent)
                        and not (frame_gate and frame_gate.pending))
                        or time.monotonic() >= finish_grace)):
                endpoint.reason = 'cancelled'
                break
            now = time.monotonic()
            if now >= deadline or now - last_data > 2:
                raise TimeoutError('microphone stalled')
            if not select.select([proc.stdout], [], [], min(.05, deadline - now))[0]:
                continue
            chunk = os.read(proc.stdout.fileno(), frame_bytes * 4)
            if not chunk:
                raise subprocess.CalledProcessError(proc.wait(timeout=1) or 1, command)
            last_data = time.monotonic()
            pending.extend(chunk)
            while len(pending) >= frame_bytes:
                if sample_frame_end is None:
                    # Anchor once to the captured byte stream.  A single
                    # arecord read may contain many frames; wall-clock
                    # timestamps for each frame must not jitter with read
                    # batching or overlap adjacent direction intervals.
                    sample_frame_end = (last_data - len(pending) / (rate * 2)
                                        + FRAME_MS / 1000.)
                else:
                    sample_frame_end += FRAME_MS / 1000.
                frame = bytes(pending[:frame_bytes])
                del pending[:frame_bytes]
                was_started = endpoint.started
                voiced = voiced_frame(frame, vad, rate, rms_floor)
                # Timestamp only; no audio or transcript is retained for direction.
                frame_time = sample_frame_end
                if voiced:
                    if raw_first is None:
                        raw_first = frame_time - .02
                    raw_last = frame_time
                    _append_voiced_interval(raw_voiced_intervals, frame_time - .02, frame_time)
                if recovery is not None and recovery.reason is None:
                    recovery.feed(frame, voiced)
                if frame_gate is not None:
                    voiced = frame_gate.feed(frame, voiced)
                if voiced:
                    if speech_first is None:
                        speech_first = frame_time - .02
                    speech_last = frame_time
                    _append_voiced_interval(speech_voiced_intervals, frame_time - .02, frame_time)
                finished = endpoint.feed(frame, voiced)
                if (recovery is not None and not endpoint.started
                        and recovery.reason in ('silence', 'maximum_duration')):
                    # A complete rejected utterance is ready for wake-only ASR.
                    # Do not wait out the longer speaker-match onset timeout.
                    endpoint.reason = 'wake_recovery'
                    finished = True
                if endpoint.started and not was_started and on_speech:
                    on_speech()
                if finished:
                    break
        if frame_gate is not None and endpoint.silence > 5:
            # Do not append half a second of rejected radio speech to the ASR.
            endpoint.frames = endpoint.frames[:-(endpoint.silence - 5)]
        pcm, stats = endpoint.result()
        if frame_gate is not None:
            stats.update(frame_gate.metadata())
            stats['speech_detected'] = endpoint.started and stats['speaker_verified']
        if recovery is not None and not stats['speech_detected']:
            raw_pcm, raw_stats = recovery.result()
            if raw_stats['speech_detected']:
                pcm = raw_pcm
                stats.update(speech_detected=True, voiced_seconds=raw_stats['voiced_seconds'], wake_recovery=True,
                             speaker_verified=False, endpoint_reason='wake_recovery')
        if stats.get('speech_detected'):
            first, last = ((raw_first, raw_last) if stats.get('wake_recovery')
                           else (speech_first, speech_last))
            intervals = (raw_voiced_intervals if stats.get('wake_recovery')
                         else speech_voiced_intervals)
            stats['speech_voiced_intervals_monotonic'] = intervals
            if first is not None and last is not None:
                stats.update(speech_started_monotonic=first, speech_ended_monotonic=last)
        else:
            stats['speech_voiced_intervals_monotonic'] = []
        return pcm, stats
    finally:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=1)
        proc.stdout.close()
