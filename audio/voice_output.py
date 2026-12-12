"""Explicit, fail-closed bridge from rendered voice to a named speaker sink."""
import os
import math
from pathlib import Path
import subprocess
import tempfile
import threading
import time

try:
    from .droid_motifs import render_droid_motif, MOTIFS
    from .voice_render_client import render_wav, _stop
    from .lion_voice_client import render_wav as render_lion_wav
except ImportError:
    from droid_motifs import render_droid_motif, MOTIFS
    from voice_render_client import render_wav, _stop
    from lion_voice_client import render_wav as render_lion_wav

_LOCK = threading.Lock()


def split_sentences(text):
    """Return bounded spoken chunks without changing their wording.

    This deliberately handles only ordinary English sentence terminators.  It
    keeps punctuation attached and leaves fragments (including abbreviations)
    together, so the voice renderer never receives a rewritten response.
    """
    if not isinstance(text, str):
        raise ValueError('text must be a string')
    text = text.strip()
    if not text:
        return []
    import re
    abbreviations = {'mr.', 'mrs.', 'ms.', 'dr.', 'prof.', 'sr.', 'jr.', 'st.', 'vs.', 'i.e.', 'e.g.'}
    starters = {'i', 'we', 'you', 'he', 'she', 'they', 'it', 'this', 'that',
                'the', 'next', 'now', 'then', 'however'}
    chunks, start = [], 0
    for boundary in re.finditer(r'''[.!?]+["'\u201d\u2019)\]]*(?=\s|$)''', text):
        prefix = text[:boundary.end()].rstrip('"\'\u201d\u2019)]')
        tail = re.search(r'([A-Za-z.]+)$', prefix)
        word = tail.group(1) if tail else ''
        if word.lower() in abbreviations:
            continue
        if re.fullmatch(r'(?:[A-Za-z]\.)+', word):
            following = re.match(r'\s+["\u201c\']*([A-Za-z]+)', text[boundary.end():])
            # A title/initial stays with its name. A multi-letter acronym can
            # end a sentence before an ordinary sentence starter; ambiguous
            # cases such as "U.S. Navy" stay grouped to preserve pronunciation.
            if not (word.count('.') > 1 and following and
                    following.group(1).lower() in starters):
                continue
        chunks.append(text[start:boundary.end()].strip())
        start = boundary.end()
    if text[start:].strip():
        chunks.append(text[start:].strip())
    return chunks


class VoiceOutputError(RuntimeError):
    pass


class VoiceOutput:
    def __init__(self, *, python_path, renderer_path, model_path, sink,
                 playback_runner=None, timeout_s=35.0, playback_lease_path=None,
                 english_provider=None, lion_config_path=None):
        if not isinstance(sink, str) or not sink or len(sink) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in sink):
            raise ValueError('invalid sink')
        if not (sink.startswith('alsa_output.usb-') or sink == 'alsa:plughw:CARD=M1A,DEV=0'):
            raise ValueError('unsupported sink')
        if not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or not 0 < timeout_s <= 35:
            raise ValueError('invalid timeout')
        if english_provider is None:
            english_provider = os.environ.get('TOTO_ENGLISH_PROVIDER', 'stock')
        if english_provider not in ('stock', 'lion'):
            raise ValueError('invalid English voice provider')
        if lion_config_path is None:
            lion_config_path = os.environ.get('TOTO_LION_VOICE_CONFIG')
        if english_provider == 'lion' and (
                not isinstance(lion_config_path, (str, os.PathLike)) or
                not str(lion_config_path) or len(str(lion_config_path)) > 4096 or
                any(ord(c) < 32 or ord(c) == 127 for c in str(lion_config_path)) or
                not Path(lion_config_path).is_absolute()):
            raise ValueError('absolute Lion voice configuration path required')
        self.english_provider = english_provider
        self.lion_config_path = lion_config_path
        self.python_path, self.renderer_path, self.model_path = python_path, renderer_path, model_path
        self.sink, self.playback_runner, self.timeout_s = sink, playback_runner or self._play, float(timeout_s)
        self.playback_lease_path=playback_lease_path

    def respond_sentences(self, text='', *, mode='english', **kwargs):
        """Compatibility entry point; Lion English responses split automatically."""
        if mode != 'english':
            raise ValueError('sentence playback is English only')
        return self.respond(text, mode=mode, **kwargs)

    @staticmethod
    def _play(argv, **kwargs):
        return subprocess.Popen(argv, **kwargs)

    def respond(self, text='', *, mode='binary', motif='curious', quiet=True, cancel_event=None,
                emotion=None, variant=0, before_play=None, render_deadline=None,
                reaction_id=None, playback_deadline=None, on_playback_start=None,
                on_playback_end=None, playback_eligible=None):
        # before_play is a one-shot output claim; playback_eligible only rechecks
        # that claim. Presentation and speaker ownership cover the whole reply.
        if ((on_playback_start is None) != (on_playback_end is None) or
                (on_playback_start is not None and
                 (not callable(on_playback_start) or not callable(on_playback_end)))):
            raise ValueError('playback callbacks must be a callable pair')
        if type(quiet) is not bool:
            raise ValueError('quiet must be boolean')
        if before_play is not None and not callable(before_play):
            raise ValueError('before_play must be callable')
        if playback_eligible is not None and not callable(playback_eligible):
            raise ValueError('playback_eligible must be callable')
        if render_deadline is not None and (type(render_deadline) not in (int, float) or
                not math.isfinite(render_deadline) or render_deadline < 0):
            raise ValueError('invalid render deadline')
        if playback_deadline is not None and (type(playback_deadline) not in (int, float) or
                not math.isfinite(playback_deadline) or playback_deadline < 0):
            raise ValueError('invalid playback deadline')
        if mode not in ('binary', 'english'):
            raise ValueError('unknown mode')
        if motif not in MOTIFS and mode == 'binary':
            raise ValueError('unknown motif')
        reaction = None
        if reaction_id is not None:
            if mode != 'binary':
                raise ValueError('reaction palette is Binary only')
            if emotion is not None:
                raise ValueError('reaction_id and emotion are mutually exclusive')
            from reactions.catalog import get_reaction
            reaction = get_reaction(reaction_id)
        if emotion is not None:
            if mode != 'binary':
                raise ValueError('emotion palette is Binary only')
            try:
                from .emotion_palette import descriptor
            except ImportError:
                from emotion_palette import descriptor
            descriptor(emotion, variant)
        if quiet or (cancel_event is not None and cancel_event.is_set()):
            return None
        if playback_deadline is not None and time.monotonic() >= playback_deadline:
            return None
        parts = [text]
        if mode == 'english' and self.english_provider == 'lion':
            # Validate the entire reply before splitting, retaining the existing
            # 600-character and control-character limits across all chunks.
            try:
                from .original_british_tts import _check_text
            except ImportError:
                from original_british_tts import _check_text
            _check_text(text)
            parts = split_sentences(text)
            if len(parts) > 20:
                raise ValueError('too many sentences')
        if not _LOCK.acquire(False):
            raise VoiceOutputError('voice output busy')
        proc = lease = executor = future = None
        presentation_attempted = playback_succeeded = False
        local_cancel = threading.Event()
        utterance_deadline = time.monotonic() + self.timeout_s * 2 if len(parts) > 1 else None

        def expired():
            return ((cancel_event is not None and cancel_event.is_set()) or
                    (playback_deadline is not None and time.monotonic() >= playback_deadline) or
                    (utterance_deadline is not None and time.monotonic() >= utterance_deadline))

        class RenderCancellation:
            def is_set(inner_self):
                return local_cancel.is_set() or expired()

        render_cancel = RenderCancellation() if len(parts) > 1 else cancel_event

        def render_chunk(chunk):
            budget = min(30.0, self.timeout_s)
            for deadline in (render_deadline, utterance_deadline):
                if deadline is not None:
                    budget = min(budget, deadline - time.monotonic())
            if budget <= 0 or expired():
                return None
            if mode == 'binary':
                if reaction is not None:
                    from reactions.sounds import render_pcm16 as render_reaction_pcm16
                    pcm = render_reaction_pcm16(reaction)
                elif emotion is None:
                    pcm = render_droid_motif(motif, rate=48000)
                else:
                    try:
                        from .emotion_palette import render_pcm16
                    except ImportError:
                        from emotion_palette import render_pcm16
                    pcm = render_pcm16(emotion, variant)
                import wave
                data = __import__('io').BytesIO()
                with wave.open(data, 'wb') as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000); w.writeframes(pcm)
                return data.getvalue()
            if self.english_provider == 'lion':
                return render_lion_wav(chunk, config_path=self.lion_config_path,
                                       timeout_s=budget, cancel_event=render_cancel)
            return render_wav(chunk, python_path=self.python_path, renderer_path=self.renderer_path,
                              model_path=self.model_path, timeout_s=budget, cancel_event=cancel_event)

        def current():
            return not expired() and (playback_eligible is None or playback_eligible() is True)

        try:
            if self.playback_lease_path is not None:
                try:
                    if __package__:
                        from .playback_lease import PlaybackLease, PlaybackLeaseError
                    else:
                        from playback_lease import PlaybackLease, PlaybackLeaseError
                    lease = PlaybackLease(self.playback_lease_path)
                    if not lease.acquire(cancel_event=cancel_event, deadline=playback_deadline):
                        raise VoiceOutputError('speaker busy or output no longer eligible')
                except (PlaybackLeaseError, OSError):
                    raise VoiceOutputError('speaker ownership unavailable') from None
            # Stream the whole response once, inside the speaker lease, outside WAV rendering.
            if (mode == 'english' and self.english_provider == 'lion' and
                    self.sink == 'alsa:plughw:CARD=M1A,DEV=0' and
                    os.environ.get('TOTO_STREAM_VOICE', '1') == '1'):
                try:
                    from .lion_voice_stream import play as play_stream, BeforePlayback
                except ImportError:
                    from lion_voice_stream import play as play_stream, BeforePlayback
                render_budget = min(30., self.timeout_s)
                if render_deadline is not None:
                    render_budget = min(render_budget, render_deadline - time.monotonic())
                if render_budget <= 0 or expired():
                    return None
                def claim_stream():
                    if expired() or (render_deadline is not None and time.monotonic() >= render_deadline):
                        return False
                    if before_play is not None and before_play() is not True:
                        return False
                    return current()
                try:
                    return play_stream(self, text, render_budget=render_budget, lease=lease,
                        cancel_event=cancel_event, before_play=claim_stream,
                        playback_deadline=playback_deadline, on_playback_start=on_playback_start,
                        on_playback_end=on_playback_end)
                except BeforePlayback:
                    if expired():
                        return None
                    # Only a failure before the first PCM buffer may try the original WAV path.
            wav = render_chunk(parts[0])
            for index, part in enumerate(parts):
                if index:
                    from concurrent.futures import TimeoutError as FutureTimeout
                    while True:
                        if not current():
                            return None
                        try:
                            wav = future.result(timeout=.05)
                            future = None
                            break
                        except FutureTimeout:
                            if future.done():
                                raise
                            continue
                if wav is None or expired():
                    return None
                with tempfile.TemporaryDirectory(prefix='.voice-output-') as d:
                    path = Path(d) / 'voice.wav'
                    path.write_bytes(wav); os.chmod(path, 0o600)
                    argv = (['aplay', '-q', '-D', 'plughw:CARD=M1A,DEV=0', str(path)]
                            if self.sink == 'alsa:plughw:CARD=M1A,DEV=0' else
                            ['paplay', '--device=' + self.sink, str(path)])
                    if expired():
                        return None
                    if index == 0 and before_play is not None and before_play() is not True:
                        return None
                    if not current():
                        return None
                    try:
                        kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, start_new_session=(os.name == 'posix'))
                        if lease is not None:
                            kwargs['pass_fds'] = lease.pass_fds
                        proc = self.playback_runner(argv, **kwargs)
                    except OSError:
                        raise VoiceOutputError('speaker unavailable') from None
                    if index == 0 and on_playback_start is not None:
                        if not current():
                            raise VoiceOutputError('playback no longer eligible')
                        if proc.poll() is not None and proc.returncode != 0:
                            raise VoiceOutputError('playback failed')
                        presentation_attempted = True
                        if on_playback_start() is not True:
                            raise VoiceOutputError('presentation no longer eligible')
                    # Only one next render exists; GPU synthesis overlaps the
                    # current player, never another render or another speaker.
                    if index + 1 < len(parts) and current():
                        if executor is None:
                            from concurrent.futures import ThreadPoolExecutor
                            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='laszlo-next')
                        future = executor.submit(render_chunk, parts[index + 1])
                    deadline = time.monotonic() + self.timeout_s
                    while proc.poll() is None:
                        if cancel_event is not None and cancel_event.is_set():
                            _stop(proc); raise VoiceOutputError('playback cancelled')
                        if time.monotonic() >= deadline:
                            _stop(proc); raise VoiceOutputError('playback timed out')
                        if not current():
                            _stop(proc); raise VoiceOutputError('playback deadline expired or revoked')
                        remaining = min(.05, deadline - time.monotonic())
                        for limit in (playback_deadline, utterance_deadline):
                            if limit is not None:
                                remaining = min(remaining, limit - time.monotonic())
                        if remaining <= 0:
                            _stop(proc); raise VoiceOutputError('playback deadline expired')
                        try:
                            proc.wait(timeout=remaining)
                        except subprocess.TimeoutExpired:
                            pass
                    if cancel_event is not None and cancel_event.is_set():
                        raise VoiceOutputError('playback cancelled')
                    if not current():
                        raise VoiceOutputError('playback deadline expired or revoked')
                    if proc.returncode != 0:
                        raise VoiceOutputError('playback failed')
                    proc = None
            playback_succeeded = True
            return True
        finally:
            try:
                if proc is not None and proc.poll() is None:
                    _stop(proc)
            finally:
                # Cancel and reap the render worker before releasing either
                # speaker lock. render_lion_wav owns/reaps its TLS subprocess.
                local_cancel.set()
                try:
                    if future is not None:
                        future.cancel()
                    if executor is not None:
                        executor.shutdown(wait=True, cancel_futures=True)
                finally:
                    try:
                        if presentation_attempted:
                            try:
                                on_playback_end(playback_succeeded)
                            except Exception:
                                pass
                    finally:
                        try:
                            if lease is not None:
                                lease.release()
                        finally:
                            _LOCK.release()
