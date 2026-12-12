"""Narrow text-only adapter for the production companion's existing owner.

No configuration, network, preparation or model operation on import. The caller
passes its actual companion module so all chat and explicit preparation share
that owner's existing non-queued gate. This is not an exclusive Ollama lease.
Legacy web chat/vision do not use this adapter or change their model transport.
"""
import json

import spoken_client


class Unavailable(Exception):
    """Transport failure, not the existing owner's busy/admission response."""


def _ask_model(value):
    try:
        return spoken_client.ask_model(value)
    except RuntimeError:
        raise Unavailable('Spoken conversation unavailable; no chat action performed.') from None


def _text(value, limit, *, empty=False):
    if (type(value) is not str or len(value) > limit or
            (not empty and not value.strip()) or
            any(ord(c) < 32 and c not in '\n\t' for c in value)):
        raise ValueError('Invalid spoken text')
    return value


def payload(saved, current, turn, message):
    """Send selected approved data and earlier user text, never web policy.

    The existing owner selects notes; the backend owns system policy. Only
    oldest temporary history can be dropped to fit both bounded wire formats.
    Neither this projection nor chat approves or writes durable memories.
    """
    if type(message) is not dict or set(message) != {'role', 'content'} or message['role'] != 'user':
        raise ValueError('Text-only spoken message required')
    message = dict(role='user', content=_text(message['content'], 1500))
    notes = turn['memories']
    if type(notes) is not list or len(notes) > 5:
        raise ValueError('Invalid selected spoken notes')
    notes = [_text(note['text'], 300) for note in notes]
    earlier = turn['user_context']['history']
    if type(earlier) is not list or len(earlier) > 10:
        raise ValueError('Invalid spoken history')
    history = []
    for item in earlier:
        if type(item) is not dict or item.get('role') != 'user':
            raise ValueError('Only earlier user statements are spoken context')
        value = _text(item['content'], 1500, empty=True)
        if value.strip():
            history.append(value)
    context = dict(approved_notes=notes,
                   owner_saved_note=_text(saved['memory'], 1500, empty=True),
                   prior_user_turns=history)
    result = dict(messages=[message], context=context)

    def fits():
        return (len(json.dumps(result, allow_nan=False).encode('utf8')) <= 65536 and
                len(json.dumps(context, ensure_ascii=False)) + len(message['content']) <= 15744)

    while history and not fits():
        history.pop(0)
    if not fits():
        raise ValueError('Spoken input exceeds the wire limit')
    return result


def readiness(companion):
    """Readiness never prepares, infers, changes character or queues work."""
    if companion.GATE.locked():
        return dict(ready=False, motion_enabled=False)
    return spoken_client.readiness()


def prepare(companion, data):
    """Explicit preparation shares the existing owner's chat admission gate."""
    if type(data) is not dict or data:
        raise ValueError('Empty spoken preparation object required')
    if not companion.GATE.acquire(blocking=False):
        raise RuntimeError('Toto is answering another request; try again shortly.')
    try:
        try:
            return spoken_client.prepare()
        except RuntimeError:
            raise Unavailable('Spoken preparation unavailable; no chat action performed.') from None
    finally:
        companion.GATE.release()


def chat(companion, data, context_fn=None):
    """No fallback, implicit prepare, image access, audio or action dispatch."""
    if (type(data) is not dict or set(data) - {'text', 'vision', 'history'} or
            data.get('vision') is not False):
        raise ValueError('Explicit text-only spoken request required')
    _text(data.get('text'), 1500)
    result = companion.chat(data, None, context_fn,
                            model_fn=_ask_model, payload_fn=payload)
    if result['response_source'] == 'memory_controls':
        result = dict(result, reply=(
            'Chat hasn’t changed your saved memories. Use Approved memories '
            'in the web dashboard to review, save, edit or delete them.'))
    elif result['response_source'] == 'physical_claim_guard':
        # The captured legacy guard calls the whole body stationary. This
        # interface cannot attest to a separately owned movement controller.
        result = dict(result, reply=(
            'This chat cannot issue movement commands. No movement or docking '
            'command was sent by this chat; its reply does not confirm the robot’s physical state.'))
    elif result['response_source'] == 'grounded_status':
        # Replace only the known deterministic legacy sentence, not arbitrary
        # generated prose or battery evidence from the original fact route.
        result = dict(result, reply=result['reply'].replace(
            'My wheels are locked out—no driving, following or docking, even with a snapshot.',
            'This chat cannot issue movement commands, even with a snapshot. '
            'The movement controller is separate; no movement command was sent by this chat.'))
    return result
