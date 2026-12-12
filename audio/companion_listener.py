"""Voice-only companion host; no motor, neck, gaze, eye or battery API.

Not started by import/default CLI. --listen explicitly enables microphone/ASR
and directed text forwarding to the existing local dashboard. --audible enables
speaker responses separately. Quiet here means muted output, NOT microphone off.
The loop is half-duplex: no capture during playback; voice barge-in/physical STOP
are not provided. Existing controller stop facilities remain independent.
--presentation-bridge explicitly adds metadata-only reaction delivery to the
existing dashboard/LCD owner; it is OFF unless separately selected.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import threading
import time

_relay_start_lock = threading.Lock()

try:
    from .listener_inputs import M1ACapture, WhistlePrivateWorker
    from .listener_chat import DashboardChat
    from .voice_output import VoiceOutput
    from .playback_lease import PlaybackLease, PlaybackLeaseError
except ImportError:
    from listener_inputs import M1ACapture, WhistlePrivateWorker
    from listener_chat import DashboardChat
    from voice_output import VoiceOutput
    from playback_lease import PlaybackLease, PlaybackLeaseError


def voice_runtime_paths():
    """Use this release's renderer; external storage supplies voice assets only.

    The release verifier covers the sibling source before handover/testing. This
    does not make user-owned release files immutable against the same UID.
    Missing local code must fail, never fall back to a different installed copy.
    """
    return dict(
        python_path='/home/robot/robot-data/llm-bench/speech-venv/bin/python',
        renderer_path=str(Path(__file__).resolve().with_name('original_british_tts.py')),
        model_path='/home/robot/robot-data/toto-voice/british-v1/voice/'
                   'en_GB-northern_english_male-medium.onnx')


def existing_input_owners(root=Path('/proc'), *, own_pid=None):
    """Conservative preflight; ALSA still must enforce exclusive device access."""
    own_pid = os.getpid() if own_pid is None else own_pid
    owners = []
    for entry in root.iterdir():
        if not entry.name.isdigit() or int(entry.name) == own_pid:
            continue
        try:
            with (entry / 'cmdline').open('rb') as stream:
                args = stream.read(8192).split(b'\0')
        except OSError:
            continue
        programs = [Path(a.decode(errors='replace')).name for a in args if a]
        if (any(p in ('toto_attention_listener.py', 'companion_listener.py', 'whistle_worker.py',
                      'whistle_private_worker.py') for p in programs) or
                ('arecord' in programs and any(b'M1A' in a for a in args))):
            owners.append(int(entry.name))
            if len(owners) >= 16:
                break
    return owners


class PresentationRelay:
    """One explicitly started, owned metadata worker; no hardware authority."""
    def __init__(self, listener, client):
        self.listener, self.client = listener, client
        self._thread = threading.Thread(target=self._run, name='toto-presentation', daemon=True)

    def _run(self):
        try:
            self.client.run(self.listener.reaction_snapshot, self.listener.stopped)
        except Exception:
            # Transport failure is silent; the receiver expires its override.
            pass
        finally:
            self.client.close()

    def start(self):
        self._thread.start()

    def close(self):
        self.listener.stopped.set()
        # Normal shutdown permits the client's single fresh null transaction.
        # A stuck transport is canceled, never joined without a bound.
        self._thread.join(timeout=2)
        self.client.close()
        if self._thread.is_alive():
            self._thread.join(timeout=1)
        return not self._thread.is_alive()


def start_presentation(listener, *, enabled=False, client=None):
    """Default-OFF seam; disabled calls import/construct/start nothing."""
    if type(enabled) is not bool:
        raise ValueError('presentation bridge must be boolean')
    if not enabled:
        return None
    with _relay_start_lock:
        if (listener._reactions is None or listener.stopped.is_set() or
                getattr(listener, '_presentation_relay', None) is not None):
            raise ValueError('reaction feedback unavailable or already owned')
        if client is None:
            if __package__:
                from .presentation_client import PresentationClient
            else:
                from presentation_client import PresentationClient
            client = PresentationClient()
        relay = PresentationRelay(listener, client)
        listener._presentation_relay = relay
        try:
            relay.start()
        except Exception:
            listener.stopped.set()
            client.close()
            raise
        return relay


class NoMotionListener:
    """Single-thread dispatcher. All I/O is injected; no action dispatcher exists."""
    def __init__(self, capture, transcriber, chat, voice, *, clock=time.monotonic,
                 quiet=True, mode='binary', places=(), stopped=None, reaction_feedback=False,
                 allow_voice_unmute=False):
        # Default CLI and existing-owner refusal stay inert even before the
        # candidate's shared reaction package has been installed.
        if __package__:
            from .conversation_bridge import ConversationSession
        else:
            from conversation_bridge import ConversationSession
        self.capture, self.transcriber, self.chat, self.voice = capture, transcriber, chat, voice
        self.clock = clock
        self.stopped = stopped if stopped is not None else threading.Event()
        self.session = ConversationSession(now=clock(), quiet=quiet, mode=mode, places=places,
                                           allow_voice_unmute=allow_voice_unmute)
        if type(reaction_feedback) is not bool:
            raise ValueError('reaction_feedback must be boolean')
        self._presentation_lock = threading.RLock()
        self._presentation_sequence = 0
        self._presentation_event = self._presentation_output = None
        self._reactions = None
        self._dialogue_lock = threading.RLock()
        self._dialogue_generation = 0
        self._dialogue_session_id = None
        self._dialogue_session_attempted = False
        if reaction_feedback:
            from reactions.publication import ReactionPublication
            # Dedicated publisher and the SAME host monotonic clock. Delivery
            # still requires a separately started, default-OFF metadata worker.
            self._reactions = ReactionPublication(clock)

    def _cancel_reaction(self):
        with self._presentation_lock:
            if self._reactions is not None and self._presentation_event is not None:
                self._reactions.cancel(self._presentation_event)
            self._presentation_event = self._presentation_output = None

    def reaction_snapshot(self):
        """Metadata-only local seam for an existing display owner; default OFF."""
        with self._presentation_lock:
            if self._reactions is None:
                return None
            try:
                current = (not self.stopped.is_set() and self._presentation_output is not None and
                           self.session.claimed_output_is_current(self._presentation_output, now=self.clock()))
            except Exception:
                current = False
            if not current:
                self._cancel_reaction()
            return self._reactions.snapshot()

    def _deliver(self, output, *, deadline, captured_at):
        if not output or self.stopped.is_set():
            self._cancel_reaction()
            return False
        kwargs = dict(mode=output['kind'], quiet=False, cancel_event=self.stopped,
                      render_deadline=deadline, playback_deadline=deadline,
                      before_play=lambda: not self.stopped.is_set() and captured_at <= self.clock() < deadline and
                          self.session.claim_output(output, now=self.clock()))
        if output['kind'] == 'english':
            kwargs['playback_eligible'] = lambda: (
                not self.stopped.is_set() and captured_at <= self.clock() < deadline and
                self.session.claimed_output_is_current(output, now=self.clock()))
        if output['kind'] == 'binary':
            kwargs['reaction_id'] = output['reaction_id']
            if self._reactions is not None:
                issued = output.copy()
                event = [None]

                def start():
                    with self._presentation_lock:
                        now = self.clock()
                        if (self.stopped.is_set() or not captured_at <= now < deadline or
                                output != issued or not self.session.claimed_output_is_current(output, now=now)):
                            return False
                        self._cancel_reaction()
                        self._presentation_sequence += 1
                        event[0] = self._presentation_sequence
                        if not self._reactions.publish_reaction(issued['reaction_id'], event[0]):
                            return False
                        self._presentation_event, self._presentation_output = event[0], output
                        # Close/quiet/cancellation during a callback must not
                        # leave a late expression active.
                        if (self.stopped.is_set() or not self.session.claimed_output_is_current(output, now=self.clock())):
                            self._cancel_reaction()
                            return False
                        return True

                def end(success):
                    if success is not True:
                        with self._presentation_lock:
                            if self._presentation_event == event[0]:
                                self._cancel_reaction()

                kwargs.update(on_playback_start=start, on_playback_end=end)
        try:
            return bool(self.voice.respond(output['text'], **kwargs))
        except Exception:
            self._cancel_reaction()
            raise

    def step(self):
        if self.stopped.is_set():
            return dict(state='stopped', played=False)
        pcm = self.capture.capture()
        captured_at = self.clock()
        deadline = captured_at + 8
        text = self.transcriber.transcribe(pcm)
        del pcm  # No raw PCM retained during model, synthesis or playback.
        now = self.clock()
        if self.stopped.is_set() or not captured_at <= now < deadline:
            self.session.close()
            self._end_dialogue_session()
            self._cancel_reaction()
            return dict(state='stopped' if self.stopped.is_set() else 'stale_transcript', played=False)
        with self._dialogue_lock:
            until = self.session.core.awake_until
            new_episode = until is None or now >= until
        if new_episode:
            self._end_dialogue_session()
        with self._dialogue_lock:
            if self.stopped.is_set():
                return dict(state='stopped', played=False)
            event = self.session.submit(text, now=now)
        if event.get('cancel_output'):
            if (event.get('status') == 'cancelled' or
                    (event.get('status') == 'voice_control' and event.get('quiet') is True)):
                self._end_dialogue_session()
            self._cancel_reaction()
        if 'chat' in event:
            with self._dialogue_lock:
                epoch = self._dialogue_generation
                allocate = self._dialogue_session_id is None and not self._dialogue_session_attempted
                if allocate:
                    self._dialogue_session_attempted = True
            if allocate:
                try:
                    started = self.chat.session_start()
                    sid = started['session_id']
                    if not isinstance(sid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', sid):
                        raise ValueError('Invalid dialogue session')
                except Exception:
                    return dict(state='session_unavailable', played=False)
                with self._dialogue_lock:
                    current = (epoch == self._dialogue_generation and not self.stopped.is_set() and
                        self.session.core.accepts_completion(event['generation'], event['request_id'],
                            now=self.clock(), for_audio=False))
                    if current:
                        self._dialogue_session_id = sid
                if not current:
                    self._revoke_dialogue_id(sid)
                    return dict(state='stopped' if self.stopped.is_set() else 'discarded', played=False)
            with self._dialogue_lock:
                sid = self._dialogue_session_id
                current = epoch == self._dialogue_generation and sid is not None and not self.stopped.is_set()
            if not current:
                return dict(state='session_unavailable', played=False)
            request = dict(event['chat'], session_id=sid, history=[])
            try:
                response = self.chat(request, timeout=max(5.0, deadline-self.clock()))
            except Exception:
                self._end_dialogue_session(expected_epoch=epoch)
                with self._dialogue_lock:
                    self.session.close()
                self._cancel_reaction()
                return dict(state='session_unavailable', played=False)
            try:
                with self._dialogue_lock:
                    current = (epoch == self._dialogue_generation and sid == self._dialogue_session_id
                               and not self.stopped.is_set())
                    if current:
                        event = self.session.complete(event['generation'], event['request_id'], response,
                                                      now=self.clock())
            except Exception:
                self._end_dialogue_session(expected_epoch=epoch)
                with self._dialogue_lock:
                    self.session.close()
                self._cancel_reaction()
                return dict(state='session_unavailable', played=False)
            if not current or event.get('status') == 'discarded':
                self._end_dialogue_session(expected_epoch=epoch)
                self._cancel_reaction()
                return dict(state='stopped' if self.stopped.is_set() else 'discarded', played=False)
        played = self._deliver(event.get('output'),deadline=max(deadline, self.clock() + 15.0),captured_at=captured_at)
        executed_action = None
        if event.get('execute') and event.get('command'):
            try:
                from toto_attention_listener import execute_voice_command
                from toto_audio_io import TotoAudioController
                executed_action = execute_voice_command(event['command'], audio_ctl=TotoAudioController())
            except Exception as exc:
                executed_action = dict(error=type(exc).__name__)
        return dict(state=event.get('status', 'unknown'), played=played, executed=executed_action)

    def close(self):
        self.stopped.set()
        with self._dialogue_lock:
            self.session.close()
        self._end_dialogue_session()
        with self._presentation_lock:
            self._cancel_reaction()
        self.transcriber.close()

    def _revoke_dialogue_id(self, sid):
        if sid is not None:
            try:
                self.chat.session_end(sid)
            except Exception:
                pass

    def _end_dialogue_session(self, *, expected_epoch=None):
        with self._dialogue_lock:
            if expected_epoch is not None and expected_epoch != self._dialogue_generation:
                return
            self._dialogue_generation += 1
            sid, self._dialogue_session_id = self._dialogue_session_id, None
            self._dialogue_session_attempted = False
        # Network work must not hold the lifecycle/display locks. A late start
        # sees the changed generation and revokes its own captured ID instead.
        self._revoke_dialogue_id(sid)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--listen', action='store_true')
    parser.add_argument('--audible', action='store_true')
    parser.add_argument('--presentation-bridge', action='store_true',
                        help='explicit metadata-only face relay; requires --listen --audible')
    parser.add_argument('--playback-lease', help='private shared lock path; required for audible candidate')
    parser.add_argument('--microphone-lock', default='/run/toto-audio/microphone.lock',
                        help='private shared microphone lock path')
    parser.add_argument('--spoken-backend', action='store_true',
                        help='explicitly prepare/maintain separately configured spoken chat; never falls back')
    parser.add_argument('--mode', choices=('binary', 'english'), default='binary')
    parser.add_argument('--continuous', action='store_true')
    parser.add_argument('--cycles', type=int, default=1)
    args = parser.parse_args(argv)
    if args.presentation_bridge and not (args.listen and args.audible):
        parser.error('--presentation-bridge requires --listen --audible; no device opened')
    if not args.listen:
        print(json.dumps(dict(state='not_started', reason='explicit_listen_required')))
        return 0
    if not 1 <= args.cycles <= 10000:
        parser.error('cycles must be 1..10000')
    if args.audible and not args.playback_lease:
        parser.error('--audible requires --playback-lease; no device opened')
    # Never stop an existing owner, change its service, or contend for its mic.
    if existing_input_owners():
        print(json.dumps(dict(state='not_started', reason='existing_input_owner')))
        return 2
    if args.audible:
        # Validate the cooperating path before device I/O; do not hold the
        # speaker while listening. Each response must acquire it again.
        lease = None
        try:
            lease = PlaybackLease(args.playback_lease)
            if not lease.acquire(deadline=time.monotonic()+1):
                raise PlaybackLeaseError('speaker busy')
        except (PlaybackLeaseError, OSError):
            print(json.dumps(dict(state='not_started', reason='playback_lease_unavailable')))
            return 2
        finally:
            if lease is not None:
                lease.release()
    lock = Path(args.microphone_lock)
    if (not lock.is_absolute() or len(str(lock)) > 4096 or
            any(ord(c) < 32 or ord(c) == 127 for c in str(lock))):
        print(json.dumps(dict(state='not_started', reason='invalid_microphone_lock')))
        return 2
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Recheck after lock, before loading ASR or touching ALSA.
        if existing_input_owners():
            return 2
        stopped = threading.Event()
        for signum in (signal.SIGINT, signal.SIGTERM):
            signal.signal(signum, lambda *_: stopped.set())
        chat = DashboardChat(spoken=args.spoken_backend)
        if not chat.ensure_ready():
            print(json.dumps(dict(state='not_started', reason='spoken_backend_not_prepared', played=False)))
            return 2  # Do not open ALSA or load ASR while the chat backend is cold.
        voice = VoiceOutput(**voice_runtime_paths(),
                    sink='alsa:plughw:CARD=M1A,DEV=0',playback_lease_path=args.playback_lease)
        listener = NoMotionListener(M1ACapture(), WhistlePrivateWorker(), chat, voice,
                                    quiet=not args.audible, mode=args.mode, stopped=stopped,
                                    reaction_feedback=args.presentation_bridge,
                                    allow_voice_unmute=args.audible)
        last, count = None, 0
        relay = None
        try:
            relay = start_presentation(listener, enabled=args.presentation_bridge)
            # Model load is bounded separately BEFORE capture, never while holding
            # raw microphone PCM. Recognition/model/render/playback share the
            # same 8s eligibility bound; playback also has its own timeout.
            print(json.dumps(dict(state='warming_asr', played=False)), flush=True)
            while not stopped.is_set() and (args.continuous or count < args.cycles):
                count += 1
                try:
                    # Recover idle chat/ASR before capture, including after a
                    # failed turn. No PCM exists during model preparation.
                    if not chat.ensure_ready():
                        raise RuntimeError('spoken backend unavailable')
                    listener.transcriber.start()
                    if stopped.is_set():
                        break
                    status = listener.step()
                except Exception as error:
                    listener.session.close()
                    listener.transcriber.close()
                    status = dict(state='unavailable', error_type=type(error).__name__)
                if status != last:
                    print(json.dumps(status), flush=True)
                    last = status
                # Half-duplex tail suppression; failures get bounded backoff.
                stopped.wait(30 if status['state'] == 'unavailable' else .35)
        finally:
            try:
                listener.close()
            finally:
                if relay is not None:
                    relay.close()
    finally:
        os.close(fd)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
