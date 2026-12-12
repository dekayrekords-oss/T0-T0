"""M1A full-duplex speech interruption, owned by the listener's main thread.

No speech recognition or robot commands run here. The retained utterance goes
through the listener's existing recognizer and command authorization gate.
"""
from collections import deque
import re
import threading
import time
import wave

try:
    from .speech_capture import capture_utterance
except ImportError:
    from speech_capture import capture_utterance


def interruption_followup(text):
    """Keep a conversational correction after 'wait', while retaining the stop."""
    match = re.match(r'^(?:wait|hang on|hold on)[\s,!.:;-]+(.+)$', text.strip(), re.I)
    if match and re.match(r"^(?:actually|no\b|you\b|what\b|why\b|how\b|tell\b|i\b|"
                          r"that\b|do\b|can\b|which\b|who\b|when\b|where\b)",
                          match.group(1), re.I):
        return match.group(1)
    return ''


class EitherEvent:
    def __init__(self, *events):
        self.events = [event for event in events if event is not None]

    def is_set(self):
        return any(event.is_set() for event in self.events)


class DuplexSpeech:
    def __init__(self, controller, *, capture=capture_utterance, enabled=True, speaker_focus=None):
        self.controller = controller
        self.capture = capture
        self.enabled = enabled
        self.speaker_focus = speaker_focus
        self.owner = threading.get_ident()
        self.pending = deque(maxlen=1)
        self.original_speak = controller.speak_text
        self.original_record = controller.record_microphone

    def attach(self):
        self.controller.speak_text = self.speak
        self.controller.record_microphone = self.record

    def speak(self, text, **kwargs):
        # Background dashboard speech may overlap normal capture; it cannot open
        # another ALSA capture handle. Only the main loop owns this microphone.
        qualified = self.controller.alsa_device in (
            'hw:CARD=M1A,DEV=0', 'plughw:CARD=M1A,DEV=0')
        if (not self.enabled or not qualified or threading.get_ident() != self.owner
                or kwargs.get('mode', self.controller.voice_mode) != 'english'):
            return self.original_speak(text, **kwargs)
        if self.pending:
            return dict(spoken_text=text, mode='english', played=False, interrupted=True)
        interrupted, finished, abort, ready = (threading.Event() for _ in range(4))
        result, errors = [], []
        started = time.monotonic()
        detected = []

        def on_speech():
            detected.append(time.monotonic() - started)
            interrupted.set()

        def worker():
            try:
                # M1A acoustic cancellation was measured with the actual voice.
                # Require 240 ms of speech in 300 ms, above residual echo/noise.
                pcm, stats = self.capture(self.controller.alsa_device,
                    start_timeout=35, max_speech_seconds=15, silence_seconds=.5,
                    stop_event=finished, abort_event=abort, on_ready=ready.set,
                    on_speech=on_speech, start_votes=12, vote_window=15, rms_floor=64.,
                    frame_gate=self.speaker_focus.stream(required=True) if self.speaker_focus else None)
                if interrupted.is_set() and stats.get('speech_detected'):
                    result.append((pcm, dict(stats, barge_in=True,
                        capture_device=self.controller.alsa_device)))
            except Exception as exc:
                errors.append(type(exc).__name__)
            finally:
                ready.set()

        thread = threading.Thread(target=worker, name='toto-barge-in', daemon=True)
        thread.start()
        ready.wait(.3)
        kwargs['cancel_event'] = EitherEvent(kwargs.get('cancel_event'), interrupted)
        try:
            speech = self.original_speak(text, **kwargs)
        except BaseException:
            abort.set()
            raise
        finally:
            finished.set()
            # If interrupted, finish hearing the person before yielding the mic.
            thread.join(17)
            if thread.is_alive():
                abort.set()
                thread.join(2)
                if thread.is_alive():
                    raise RuntimeError('microphone worker did not release capture')
        if result:
            self.pending.append(result[0])
        speech = dict(speech, interrupted=interrupted.is_set(),
                      duplex_capture=not errors)
        if detected:
            speech['interrupt_detected_seconds'] = round(detected[0], 3)
        if errors:
            speech['duplex_error'] = errors[0]
        return speech

    def record(self, *args, **kwargs):
        if not self.pending or threading.get_ident() != self.owner:
            if (self.speaker_focus is not None and threading.get_ident() == self.owner
                    and kwargs.get('endpoint')):
                kwargs['voice_gate'] = self.speaker_focus.stream()
            return self.original_record(*args, **kwargs)
        try:
            from .toto_audio_io import (analyze_pcm16_mono, resample_pcm16_mono,
                normalize_mic_pcm16, trim_pcm16_silence, LIVE_MIC_WAV)
        except ImportError:
            from toto_audio_io import (analyze_pcm16_mono, resample_pcm16_mono,
                normalize_mic_pcm16, trim_pcm16_silence, LIVE_MIC_WAV)
        pcm, endpoint_stats = self.pending.popleft()
        stats = analyze_pcm16_mono(pcm, rate=48000)
        stats.update(endpoint_stats)
        raw = resample_pcm16_mono(pcm, 48000, 16000)
        processed = normalize_mic_pcm16(trim_pcm16_silence(raw, rate=16000))
        path = kwargs.get('wav_16k_out', args[1] if len(args) > 1 else LIVE_MIC_WAV)
        if path:
            with wave.open(str(path), 'wb') as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(processed)
        stats['wav_16k'] = str(path) if path else None
        return stats
