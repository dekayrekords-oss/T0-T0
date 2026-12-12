"""Anonymous, temporary conversation-speaker matching; no saved voice profiles.

This rejects a different voice, not all recordings. A recording of the current
speaker or a loud overlapping mixture can still pass. No identity is inferred.
"""
from collections import deque
import hashlib
import math
from pathlib import Path
import re
import sys
import threading
import time
import wave

ROOT = Path.home() / 'robot-data/toto-radio-filter-20261023'
MODEL = 'nemo_en_titanet_small.onnx'
MODEL_SHA = 'ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e'
ADDRESS = re.compile(r'^(?:(?:hey|hi|hello|okay|ok)\s+)?(?:toto|todo|to\s+to|toe\s+toe)\b', re.I)


def directly_addressed(text):
    clean = re.sub(r'[^a-z0-9\s]+', ' ', text.lower()).strip()
    return bool(ADDRESS.match(clean))


def unit(vector):
    values = [float(v) for v in vector]
    if not values or not all(math.isfinite(v) for v in values):
        raise ValueError('invalid speaker vector')
    length = math.sqrt(sum(v * v for v in values))
    if length < 1e-8:
        raise ValueError('empty speaker vector')
    return tuple(v / length for v in values)


def similarity(a, b):
    if len(a) != len(b):
        raise ValueError('speaker vector dimension mismatch')
    return sum(x * y for x, y in zip(a, b))


class LocalEmbedding:
    def __init__(self, root=ROOT):
        path = Path(root) / 'models' / MODEL
        if hashlib.sha256(path.read_bytes()).hexdigest() != MODEL_SHA:
            raise ValueError('speaker model checksum mismatch')
        sys.path.append(str(Path(root) / 'python'))
        import sherpa_onnx
        import numpy as np
        from scipy.signal import resample_poly
        self.np, self.resample = np, resample_poly
        config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(path), num_threads=2, debug=False, provider='cpu')
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
        self.lock = threading.Lock()

    def __call__(self, pcm, rate):
        if rate not in (16000, 48000) or not .35 <= len(pcm) / (2 * rate) <= 3.1:
            raise ValueError('bounded speaker audio required')
        x = self.np.frombuffer(pcm, dtype='<i2').astype(self.np.float32) / 32768.
        if rate == 48000:
            x = self.resample(x, 1, 3).astype(self.np.float32)
        # Gain normalization does not identify distance or infer demographics.
        peak = float(self.np.max(self.np.abs(x)))
        if peak < 1e-5:
            raise ValueError('no usable voice')
        x *= min(20., .8 / peak)
        with self.lock:
            stream = self.extractor.create_stream()
            stream.accept_waveform(16000, x)
            stream.input_finished()
            if not self.extractor.is_ready(stream):
                raise ValueError('insufficient voice')
            return unit(self.extractor.compute(stream))


class VoiceFrames:
    """Check a rolling 600 ms voice window every 300 ms before VAD admission."""
    def __init__(self, embed, reference, *, threshold=.30, clock=time.monotonic,
                 expires=float('inf')):
        self.embed, self.reference = embed, reference
        self.threshold, self.clock, self.expires = threshold, clock, expires
        self.frames, self.voiced = deque(maxlen=30), deque(maxlen=30)
        self.total = self.matches = self.rejected = 0
        self.allowed = False
        self.misses = 0
        self.error = None
        self.best_score = -1.

    @property
    def pending(self):
        return bool(self.reference and sum(self.voiced) >= 6)

    def feed(self, frame, voiced):
        self.total += 1
        self.frames.append(frame)
        self.voiced.append(bool(voiced))
        if self.reference is None or self.clock() >= self.expires:
            self.allowed = False
            return False
        if len(self.frames) == 30 and self.total % 15 == 0:
            previous_match = self.allowed
            matched = False
            if sum(self.voiced) >= 10:
                try:
                    score = similarity(self.reference, self.embed(b''.join(self.frames), 48000))
                    self.best_score = max(self.best_score, score)
                    matched = score >= (self.threshold - .06 if previous_match else self.threshold)
                    self.matches += int(matched)
                    self.rejected += int(not matched)
                except Exception as exc:
                    self.error = type(exc).__name__
                    previous_match = False
            self.misses = 0 if matched else self.misses + 1
            # One short ambiguous phoneme/pause must not cut the person's turn.
            # Two consecutive rejected windows end admission again.
            self.allowed = matched or (previous_match and self.misses < 2)
        return bool(voiced and self.allowed)

    def metadata(self):
        return {'speaker_verified': self.matches > 0, 'speaker_rejected_windows': self.rejected,
                'speaker_best_similarity': round(self.best_score, 3),
                'speaker_filter_error': self.error}


class SpeakerFocus:
    def __init__(self, embed=None, *, clock=time.monotonic, threshold=.30, enabled=True):
        self.enabled = enabled
        self.clock, self.threshold = clock, threshold
        self.reference = None
        self.expires = 0.
        self.error = None
        try:
            self.embed = (embed or LocalEmbedding()) if enabled else None
        except Exception as exc:
            self.embed = None
            self.error = type(exc).__name__

    @property
    def active(self):
        if self.clock() >= self.expires:
            self.reference = None
        return self.reference is not None

    def renew(self, seconds=60):
        if self.reference is not None:
            self.expires = self.clock() + seconds

    def clear(self):
        self.reference, self.expires = None, 0.

    def stream(self, *, required=False):
        active = self.active
        if not active and not required:
            return None
        gate = VoiceFrames(self.embed, self.reference if active else None,
            threshold=self.threshold, clock=self.clock, expires=self.expires)
        # Normal listening retains a bounded raw utterance for direct wake-name
        # recovery. Playback interruption still requires the matched voice.
        gate.wake_recovery = not required
        return gate

    def _wav_vector(self, path):
        with wave.open(str(path), 'rb') as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
                raise ValueError('speaker WAV format mismatch')
            pcm = wav.readframes(48000)
        return unit(self.embed(pcm, 16000))

    def admit(self, text, parsed, mic, wav_path, *, conversation_active,
              camera_visible=False):
        out = dict(parsed)
        if not self.enabled:
            return out
        explicit = directly_addressed(text) and parsed.get('wake_word_matched') is True
        if parsed.get('wake_word_matched') and not explicit:
            out.update(wake_word_matched=False, wake_detected=conversation_active,
                       query_text=text if conversation_active else '', command=None,
                       normalized_text=out.get('normalized_text', '') if conversation_active else '')
        if explicit:
            # Only explicit direct address can replace the anchor. Never adapt
            # it toward an accepted radio voice over repeated follow-up turns.
            self.clear()
            if self.embed is not None and mic.get('speech_detected'):
                try:
                    self.reference = self._wav_vector(wav_path)
                    self.renew()
                except Exception as exc:
                    self.error = type(exc).__name__
            out['speaker_focus'] = 'enrolled' if self.active else 'unavailable'
            return out
        if mic.get('wake_recovery') is True:
            # Recovery audio must never open ambient chat, enroll a camera voice,
            # or execute ordinary commands. Only the direct address above (or
            # the existing bare emergency stop) may escape a mismatched anchor.
            if (out.get('command') in ('stop', 'halt') and
                    out.get('normalized_text') in ('stop', 'halt', 'stop moving')):
                return out
            out.update(wake_detected=False, wake_word_matched=False, command=None,
                       query_text='', normalized_text='', speaker_focus='ignored_non_wake_recovery')
            return out
        if (camera_visible and conversation_active and not self.active
                and self.embed is not None and mic.get('speech_detected')
                and re.search(r'[a-z0-9]', text, re.I)):
            # Presence opens chat. The first utterance establishes the voice;
            # the camera alone cannot prove which sound belongs to that face.
            try:
                self.reference = self._wav_vector(wav_path)
                self.renew()
                out['speaker_focus'] = 'camera_enrolled'
                return out
            except Exception as exc:
                self.error = type(exc).__name__
        if not conversation_active:
            return out
        # Preserve a direct emergency movement stop even without a match.
        if (out.get('command') in ('stop', 'halt') and
                out.get('normalized_text') in ('stop', 'halt', 'stop moving')):
            return out
        if self.active and mic.get('speaker_verified') is True:
            self.renew()
            out['speaker_focus'] = 'matched'
            return out
        score = None
        if self.active and self.embed is not None and mic.get('speech_detected'):
            try:
                score = similarity(self.reference, self._wav_vector(wav_path))
            except Exception as exc:
                self.error = type(exc).__name__
        if score is not None and score >= self.threshold:
            self.renew()
            out['speaker_focus'] = 'matched'
            return out
        out.update(wake_detected=False, wake_word_matched=False, command=None,
                   query_text='', normalized_text='', speaker_focus='ignored_other_or_uncertain_voice')
        return out
