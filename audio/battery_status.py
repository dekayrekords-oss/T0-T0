"""Read-only battery answer and a short-lived request for the body-eye display."""
import json
import os
from pathlib import Path
import re
import tempfile
import time

from body_context import BodyContext, project

DISPLAY_SECONDS = 15


def is_battery_request(text):
    text = (text or '').lower()
    return bool(re.search(
        r"\b(?:your battery|battery (?:level|status|percentage|percent|charge)|"
        r"(?:power|charge) level|your voltage|how much (?:battery|charge)|"
        r"how charged|are you charged)\b", text))


def snapshot(transport=None):
    reader = BodyContext(transport)
    started = time.monotonic()
    try:
        state = reader.transport('/api/companion/self')
        if time.monotonic() - started > 1:
            raise TimeoutError('battery refresh took too long')
        values = project(state, {})
    except Exception:
        values = {}
    return {key: values.get(key) for key in (
        'main_supply_volts', 'roomba_charge_percent', 'roomba_battery_volts')}


def reply(reading):
    main, base = reading['main_supply_volts'], reading['roomba_charge_percent']
    parts = []
    if main is not None:
        parts.append(f'My main battery reads {main:.1f} volts.')
    if base is not None:
        parts.append(f'My Roomba base reports {base} percent.')
    if not parts:
        return 'I cannot read my battery levels right now.'
    return ' '.join(parts)


def publish(reading, stage_dir, wall=time.time):
    """Atomic status snapshot, separate from talk/listen expression overrides."""
    path = Path(stage_dir) / 'artifacts' / 'battery-display.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    now = wall()
    payload = dict(version=1, checked_at=now, until=now + DISPLAY_SECONDS, **reading)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
            name = f.name
            json.dump(payload, f, allow_nan=False)
            f.flush()
            os.fchmod(f.fileno(), 0o644)
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)
    return payload


def answer(audio_ctl, stage_dir, *, dry_run=False, transport=None):
    if dry_run:
        return dict(executed='battery', dry_run=True, display_requested=False)
    reading = snapshot(transport)
    message = reply(reading)
    shown = False
    try:
        publish(reading, stage_dir)
        shown = True
    except (OSError, ValueError):
        pass
    # Publish before synthesis/playback so the number appears promptly.
    audio_ctl.speak_text(message, mode='english')
    return dict(executed='battery', **reading, reply=message, display_requested=shown)
