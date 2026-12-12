"""300 authored expression combinations; hardware-independent gesture plans.

Angles are unqualified animation/model coordinates, NOT calibrated actuator
commands. No module in this package can drive wheels, neck, Kinect or a laser.
"""
from __future__ import annotations

from collections import defaultdict
import copy
import math

SCHEMA_VERSION = 1
REACTION_COUNT = 300

# family, title, Binary emotion, eyes, mouth, accent, colour
FAMILIES = (
    ("greeting", "Hello there", "warm", "round", "smile", "spark", "#65f4ef"),
    ("delight", "Oh splendid", "bright", "smile", "open", "spark", "#8cffe0"),
    ("curiosity", "What is that", "curious", "wide", "small_o", "question", "#65f4ef"),
    ("thinking", "Working on it", "thinking", "focus", "flat", "orbit", "#8bcfff"),
    ("confusion", "Hang on a minute", "uncertain", "asymmetric", "wave", "question", "#ffd07d"),
    ("cheeky", "Well obviously", "cheeky", "wink", "smirk", "diamond", "#b8b4ff"),
    ("affection", "Good to see you", "affectionate", "smile", "smile", "heart", "#ffb4cf"),
    ("playfulness", "Your move", "playful", "asymmetric", "smile", "chevron", "#8cffe0"),
    ("surprise", "Oh hello", "surprised", "wide", "open", "spark", "#ffd07d"),
    ("pride", "Rather pleased", "proud", "round", "smirk", "diamond", "#8bcfff"),
    ("gratitude", "Much obliged", "grateful", "smile", "smile", "leaf", "#8cffe0"),
    ("reassurance", "I am here", "reassuring", "round", "smile", "ripple", "#65f4ef"),
    ("focus", "Right then", "focused", "focus", "flat", "chevron", "#8bcfff"),
    ("anticipation", "Any moment now", "bright", "wide", "smile", "orbit", "#b8b4ff"),
    ("agreement", "Quite right", "warm", "smile", "smile", "check", "#8cffe0"),
    ("disagreement", "Not convinced", "cheeky", "squint", "flat", "chevron", "#ffd07d"),
    ("apology", "My mistake", "reassuring", "sleepy", "wave", "leaf", "#8bcfff"),
    ("concern", "Let us check", "alert", "asymmetric", "small_o", "ripple", "#ffd07d"),
    ("uncertainty", "Perhaps", "uncertain", "asymmetric", "flat", "question", "#ffd07d"),
    ("patience", "Take your time", "calm", "sleepy", "smile", "orbit", "#65f4ef"),
    ("sleepy", "Resting my pixels", "calm", "sleepy", "flat", "none", "#8bcfff"),
    ("relief", "There we are", "reassuring", "smile", "open", "ripple", "#8cffe0"),
    ("celebration", "Marvellous", "playful", "wide", "smile", "spark", "#b8b4ff"),
    ("intrigue", "Tell me more", "curious", "focus", "small_o", "orbit", "#65f4ef"),
    ("admiration", "Beautifully done", "grateful", "wide", "small_o", "diamond", "#ffb4cf"),
    ("encouragement", "You have got this", "proud", "round", "smile", "check", "#8cffe0"),
    ("bashful", "Oh stop it", "affectionate", "wink", "smile", "heart", "#ffb4cf"),
    ("skeptical", "Really now", "mischievous", "squint", "smirk", "question", "#b8b4ff"),
    ("determined", "On the case", "focused", "focus", "smirk", "check", "#8bcfff"),
    ("quiet_company", "Just keeping company", "calm", "round", "smile", "leaf", "#65f4ef"),
)

# Authored normalized yaw/pitch poses. Start and finish always neutral. These
# describe expressive choreography only; they are never translated to hardware.
MOTIFS = (
    ("little_nod", "little nod", ((0, -.7), (0, .2), (0, -.3))),
    ("double_take", "double take", ((.8, .1), (-.4, .2), (.5, .1))),
    ("side_peek", "side peek", ((-.6, .2), (-1, .1), (-.5, -.1))),
    ("ponder", "ponder", ((.4, .8), (.7, .4), (.2, .6))),
    ("perk_up", "perk up", ((0, .8), (.2, .5), (0, .3))),
    ("gentle_sway", "gentle sway", ((-.7, .1), (.7, .1), (-.3, .1))),
    ("shy_dip", "shy dip", ((.5, -.5), (.7, -.8), (.2, -.3))),
    ("knowing_turn", "knowing turn", ((.7, .3), (.9, .2), (.4, .1))),
    ("tiny_flourish", "tiny flourish", ((-.5, .6), (.6, .3), (.2, -.2))),
    ("soft_settle", "soft settle", ((-.2, .3), (.2, -.2), (0, -.1))),
)


def _build() -> tuple[dict, ...]:
    rows = []
    sound_indices: defaultdict[str, int] = defaultdict(int)
    for f, (family, title, emotion, eyes, mouth, accent, color) in enumerate(FAMILIES):
        for variant, (motif, label, poses) in enumerate(MOTIFS):
            duration = 1400 + variant * 80 + (f % 3) * 60
            yaw = 5 + f * .18
            pitch = 2 + f * .08
            frames = [{"at_ms": 0, "head_yaw_deg": 0.0, "head_pitch_deg": 0.0}]
            for step, (y, p) in enumerate(poses, 1):
                frames.append({"at_ms": duration * step // 4,
                               "head_yaw_deg": round(y * yaw, 3),
                               "head_pitch_deg": round(p * pitch, 3)})
            frames.append({"at_ms": duration, "head_yaw_deg": 0.0, "head_pitch_deg": 0.0})
            rows.append({
                "schema_version": SCHEMA_VERSION, "id": f"{family}-{variant + 1:02}",
                "family": family, "variant": variant, "label": f"{title} — {label}",
                "duration_ms": duration,
                "display": {"eye_shape": eyes, "mouth": mouth, "accent": accent,
                            "color": color, "gaze_x": (variant * 2 + f) % 25 - 12,
                            "gaze_y": f % 17 - 8, "brow": (f * 3 + variant) % 17 - 8,
                            "amplitude": 1 + variant % 6, "phase": variant},
                "sound": {"emotion": emotion, "variant": sound_indices[emotion],
                          "start_ms": variant * 20},
                "body_gesture": {
                    "motif": motif, "model_space_only": True, "execute": False,
                    "motion_enabled": False, "actuator_commands": [],
                    "requires_supervised_acceptance": True,
                    "required_capabilities": ["calibrated_expression_neck", "bounded_neck_controller",
                                               "collision_clearance", "stop_watchdog_acceptance"],
                    "coordinate_frame": "unqualified_expression_model",
                    "interpolation": "smoothstep", "keyframes": frames,
                    "wheel_velocity_mps": 0.0, "chassis_translation_m": 0.0,
                    "chassis_yaw_deg": 0.0, "kinect_tilt_command": None, "laser_enabled": False,
                },
            })
            sound_indices[emotion] += 1
    return tuple(rows)


_ROWS = _build()
_BY_ID = {r["id"]: r for r in _ROWS}


def all_reactions() -> list[dict]:
    """Return fresh descriptors. A caller cannot mutate the canonical catalog."""
    return copy.deepcopy(list(_ROWS))


def get_reaction(reaction_id: str) -> dict:
    if not isinstance(reaction_id, str) or reaction_id not in _BY_ID:
        raise ValueError("unknown reaction")
    return copy.deepcopy(_BY_ID[reaction_id])


def model_pose(reaction_id: str, elapsed_ms: float) -> dict:
    """Interpolate a preview pose; never an actuator command or readiness signal."""
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, (int, float)) or not math.isfinite(elapsed_ms):
        raise ValueError("elapsed_ms must be finite")
    reaction = get_reaction(reaction_id)
    frames = reaction["body_gesture"]["keyframes"]
    t = max(0, min(elapsed_ms, reaction["duration_ms"]))
    for left, right in zip(frames, frames[1:]):
        if t <= right["at_ms"]:
            u = (t - left["at_ms"]) / (right["at_ms"] - left["at_ms"])
            u = u * u * (3 - 2 * u)
            return {"model_space_only": True, "motion_enabled": False,
                    **{key: round(left[key] + (right[key] - left[key]) * u, 5)
                       for key in ("head_yaw_deg", "head_pitch_deg")}}
    raise RuntimeError("missing terminal model keyframe")
