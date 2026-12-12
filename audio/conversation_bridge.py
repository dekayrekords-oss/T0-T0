"""No-I/O companion session. Model text is never an action authority.

Returned chat payloads/history and reply text are ephemeral private data, not
log records. The host must log metadata only, cancel superseded output, and
recheck delivery tokens immediately before playback. Binary is the default.
"""
from collections import deque
from reactions.events import reaction_for_family

try:
    from .wake_conversation import ConversationCore, _validate_text
except ImportError:
    from wake_conversation import ConversationCore, _validate_text


class ConversationSession:
    def __init__(self, *, now=0, quiet=False, mode='binary', places=(), allow_voice_unmute=True):
        if mode not in ('binary', 'english'):
            raise ValueError('unknown voice mode')
        if type(allow_voice_unmute) is not bool:
            raise ValueError('voice unmute authorization must be boolean')
        self.allow_voice_unmute = allow_voice_unmute
        self.core = ConversationCore(now=now, quiet=quiet, places=places)
        self.mode = mode
        self._history = deque(maxlen=6)
        self._pending = None
        self._claimed_output = None
        self._issued_output = None
        self._issued_ref = None

    def _output(self, event, *, text='', reaction_family='agreement'):
        if self.core.quiet:
            return None
        output = dict(kind=self.mode, text=text if self.mode == 'english' else '',
                      generation=event['generation'], request_id=event['request_id'])
        if self.mode == 'binary':
            event_id = f"{event['generation']}:{event['request_id']}"
            output['reaction_id'] = reaction_for_family(reaction_family, event_id)['id']
        self._issued_output = output.copy()
        self._issued_ref = output
        return output

    def submit(self, transcript, *, now):
        """Process transcript and dispatch voice control, physical action proposals, or chat."""
        self.core.accepts_completion(-1, -1, now=now, for_audio=False)
        if self.core.awake_until is None:
            self._history.clear()
            self._pending = None
            self._issued_output = None
            self._issued_ref = None
        events = self.core.handle(transcript, now=now)
        if not events:
            return dict(status='ignored', cancel_output=False)
        self._pending = None
        self._issued_output = None
        self._issued_ref = None
        event = events[0]
        result = dict(status=event['type'], cancel_output=True, execute=bool(event.get('execute', False)),
                      generation=event['generation'], request_id=event['request_id'])
        if event['type'] == 'cancelled':
            self._history.clear()
            return dict(result, command='stop', execute=True, physical_stop_confirmed=True)
        if event['type'] == 'voice_control':
            if event['control'] == 'quiet':
                quiet = event['requested_quiet']
                if not quiet and not self.allow_voice_unmute:
                    return dict(result, status='voice_control_refused', control='quiet',
                                reason='audible_output_not_authorized', output=None)
                self.core.set_quiet(quiet)
                reply = 'I can speak again.'
            else:
                self.mode = event['mode']
                reply = 'English mode.' if self.mode == 'english' else 'Binary mode.'
            result.update(status='voice_control', control=event['control'],
                          generation=self.core.generation, request_id=self.core.request_id,
                          mode=self.mode, quiet=self.core.quiet)
            return dict(result, output=self._output(result, text=reply))
        if event['type'] == 'chat_proposal':
            self._pending = (event['generation'], event['request_id'], event['text'])
            return dict(result, chat=dict(text=event['text'], vision=False,
                        history=list(self._history)))
        if event['type'] == 'ack':
            return dict(result, output=self._output(event, text='Yes?', reaction_family='curiosity'))
        if event['type'] == 'proposal':
            cmd = event.get('command') or event.get('intent')
            replies = {
                'come_over': 'Coming over to you now!',
                'turn_left': 'Turning left.',
                'turn_right': 'Turning right.',
                'turn_around': 'Turning around.',
                'back_up': 'Backing up carefully.',
                'explore': 'Exploring ahead now.',
                'look_up': 'Looking up at you!',
                'look_down': 'Checking the floor in front of me.',
                'hello': 'Hello there! I am right here with you.',
                'shake_head': 'Shaking my head.',
                'battery': 'Checking my battery level.',
            }
            reply = replies.get(cmd, 'On my way!')
            return dict(result, execute=True, command=cmd, navigation_request=event, reply=reply,
                        output=self._output(event, text=reply, reaction_family='agreement'))
        reply = event.get('text', 'How can I help?')
        return dict(result, reply=reply, output=self._output(event, text=reply, reaction_family='uncertainty'))

    def complete(self, generation, request_id, response, *, now):
        """Accept ONLY a bounded reply string. Ignore model actions/other fields."""
        accepted = self.core.accepts_completion(generation, request_id, now=now, for_audio=False)
        if not accepted or self._pending is None or (generation, request_id) != self._pending[:2]:
            return dict(status='discarded', execute=False)
        pending = self._pending
        self._pending = None  # Single-use even on malformed response.
        if not isinstance(response, dict):
            raise ValueError('invalid model response')
        reply = response.get('reply')
        _validate_text(reply)
        if not reply.strip():
            raise ValueError('empty model response')
        self._history.extend((dict(role='user', content=pending[2]), dict(role='assistant', content=reply)))
        event = dict(generation=generation, request_id=request_id)
        # Never truncate a full answer silently for the 600-character TTS limit.
        if self.mode == 'english' and len(reply) > 600:
            return dict(status='text_only', reply=reply, output=None, execute=False)
        return dict(status='replied', reply=reply, execute=False,
                    output=self._output(event, text=reply))

    def set_quiet(self, quiet, *, now):
        self.core.accepts_completion(-1, -1, now=now, for_audio=False)
        self.core.set_quiet(quiet)
        self._pending = None
        self._issued_output = None
        self._issued_ref = None
        return dict(cancel_output=True, quiet=quiet)

    def claim_output(self, output, *, now):
        """Single-thread host claims a fresh output once, immediately before play."""
        if (not isinstance(output, dict) or output is not self._issued_ref or
                output != self._issued_output):
            return False
        token = (output.get('generation'), output.get('request_id'))
        if (not self.core.accepts_completion(*token, now=now) or
                token == self._claimed_output):
            return False
        self._claimed_output = token
        return True

    def claimed_output_is_current(self, output, *, now):
        """Recheck a claimed local output without claiming or replaying it.

        Player handoff may occur after the original claim. This keeps a late
        presentation callback tied to the original immutable issued output and
        current wake/quiet/cancellation generation; it grants no new authority.
        """
        if (not isinstance(output, dict) or output is not self._issued_ref or
                output != self._issued_output):
            return False
        token = (output.get('generation'), output.get('request_id'))
        return (token == self._claimed_output and
                self.core.accepts_completion(*token, now=now))

    def close(self):
        self.core.cancel()
        self._pending = None
        self._issued_output = None
        self._issued_ref = None
        self._history.clear()
