"""Reaction-to-animation selection using Claude's unchanged body-eye artwork.

This selects existing animations, not new face geometry or physical commands.
The 300 reaction IDs/sounds/model plans are preserved; they share the original
45-animation visual vocabulary rather than claiming 300 new Claude animations.
"""
import math

from display.eye import STATE_IDS, render_eye
from reactions.catalog import FAMILIES, get_reaction

FAMILY_STATES = {
    "greeting": "hello", "delight": "happy", "curiosity": "curious",
    "thinking": "think", "confusion": "confused", "cheeky": "grumpy",
    "affection": "love", "playfulness": "laugh", "surprise": "surprised",
    "pride": "happy", "gratitude": "happy", "reassurance": "idle",
    "focus": "think", "anticipation": "excited", "agreement": "yes",
    "disagreement": "no", "apology": "sad", "concern": "confused",
    "uncertainty": "huh", "patience": "idle", "sleepy": "sleepy",
    "relief": "happy", "celebration": "excited", "intrigue": "curious",
    "admiration": "love", "encouragement": "yes", "bashful": "shy",
    "skeptical": "grumpy", "determined": "think", "quiet_company": "blink",
}
if set(FAMILY_STATES) != {family[0] for family in FAMILIES} or not set(FAMILY_STATES.values()) <= set(STATE_IDS):
    raise RuntimeError("Claude eye mapping does not match canonical reactions")


def state_for_reaction(reaction_id):
    return FAMILY_STATES[get_reaction(reaction_id)["family"]]


def render_reaction(reaction_id, elapsed_ms):
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, (int, float)) or not math.isfinite(elapsed_ms):
        raise ValueError("finite elapsed milliseconds required")
    reaction = get_reaction(reaction_id)
    elapsed = max(0, min(float(elapsed_ms), reaction["duration_ms"]))
    # Exact original renderer and artwork, without replacement eyes/mouth/accent.
    return render_eye(FAMILY_STATES[reaction["family"]], elapsed / 1000.0)
