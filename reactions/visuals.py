"""Deterministic, hardware-independent reaction face renderer."""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from PIL import Image, ImageDraw

_EYES = {"round", "wide", "squint", "smile", "sleepy", "wink", "asymmetric", "focus"}
_MOUTHS = {"smile", "flat", "open", "smirk", "small_o", "wave"}
_ACCENTS = {"none", "spark", "heart", "question", "orbit", "check", "chevron", "diamond", "leaf", "ripple"}
_BG = "#050b16"


def _reaction_check(r: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(r, dict):
        raise ValueError("reaction must be a dictionary")
    d = r.get("display")
    if not isinstance(d, dict):
        raise ValueError("display is required")
    if not isinstance(r.get("id"), str) or not isinstance(r.get("family"), str):
        raise ValueError("id and family must be strings")
    v, duration = r.get("variant"), r.get("duration_ms")
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 9:
        raise ValueError("variant out of range")
    if isinstance(duration, bool) or not isinstance(duration, int) or not 1200 <= duration <= 2400:
        raise ValueError("duration_ms out of range")
    for key, allowed in (("eye_shape", _EYES), ("mouth", _MOUTHS), ("accent", _ACCENTS)):
        try:
            valid = d.get(key) in allowed
        except TypeError:
            valid = False
        if not valid:
            raise ValueError("invalid " + key)
    for key, lo, hi in (("gaze_x", -12, 12), ("gaze_y", -8, 8), ("brow", -8, 8), ("amplitude", 1, 6), ("phase", 0, 9)):
        x = d.get(key)
        if isinstance(x, bool) or not isinstance(x, int) or not lo <= x <= hi:
            raise ValueError("invalid " + key)
    color = d.get("color")
    if not isinstance(color, str) or len(color) != 7 or color[0] != "#":
        raise ValueError("color must be #RRGGBB")
    try:
        int(color[1:], 16)
    except ValueError as exc:
        raise ValueError("color must be #RRGGBB") from exc
    return d


def visual_signature(reaction: dict[str, Any]) -> str:
    """Hash visible geometry inputs, deliberately ignoring identity labels."""
    d = _reaction_check(reaction)
    payload = {"variant": reaction["variant"], "duration_ms": reaction["duration_ms"], "display": d}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def render_frame(reaction: dict[str, Any], elapsed_ms: int | float, *, size: int = 240) -> Image.Image:
    d = _reaction_check(reaction)
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, (int, float)) or not math.isfinite(elapsed_ms):
        raise ValueError("elapsed_ms must be finite")
    if isinstance(size, bool) or not isinstance(size, int) or size < 16 or size > 2048:
        raise ValueError("size out of range")
    t = max(0.0, min(float(elapsed_ms), reaction["duration_ms"])) / reaction["duration_ms"]
    s = size / 240.0
    im = Image.new("RGB", (size, size), _BG)
    q = ImageDraw.Draw(im)
    c = d["color"]
    cx, cy = 120.0, 120.0
    q.ellipse((8*s, 8*s, 232*s, 232*s), outline="#183b48", width=max(1, round(2*s)))
    drift = math.sin((t * 2 + d["phase"] / 5) * math.pi) * d["amplitude"]
    blink = 1.0
    # A single gentle blink, with no abrupt flashing.
    if .42 < t < .52:
        blink = abs(t - .47) / .05
    eye = d["eye_shape"]
    for i, ex in enumerate((75, 165)):
        h = {"round": 34, "wide": 49, "squint": 10, "smile": 7, "sleepy": 16, "wink": 34, "asymmetric": 30, "focus": 40}[eye]
        if eye == "wink" and i == 1: h = 6
        if eye == "asymmetric" and i == 1: h = 14
        if eye == "focus": h -= i * 8
        h = max(3, h * blink)
        x = ex + d["gaze_x"] + drift * (i * 2 - 1) / 2
        y = 105 + d["gaze_y"] + drift / 3
        if eye == "wink" and i == 0:
            q.rounded_rectangle(((x-17)*s, (y-h/2)*s, (x+17)*s, (y+h/2)*s), radius=max(2, round(min(14, h/2)*s)), fill=c)
        elif eye in {"smile", "squint", "sleepy", "wink"}:
            if eye == "sleepy":
                q.line(((x-18)*s, (y+3)*s, (x+18)*s, (y+3)*s), fill=c, width=max(2, round(3*s)))
            elif eye == "squint":
                q.arc(((x-18)*s, (y-5)*s, (x+18)*s, (y+7)*s), 190, 350, fill=c, width=max(2, round(3*s)))
            else:
                q.arc(((x-18)*s, (y-10)*s, (x+18)*s, (y+10)*s), 190, 350, fill=c, width=max(2, round(3*s)))
        else:
            q.rounded_rectangle(((x-17)*s, (y-h/2)*s, (x+17)*s, (y+h/2)*s), radius=max(2, round(min(14, h/2)*s)), fill=c)
    brow_y = 65 - d["brow"]
    q.line((53*s, (brow_y+drift/5)*s, 91*s, (brow_y-d["brow"]/3+drift/5)*s), fill=c, width=max(1, round(3*s)))
    q.line((149*s, (brow_y-d["brow"]/3+drift/5)*s, 187*s, (brow_y+drift/5)*s), fill=c, width=max(1, round(3*s)))
    mx, my = (cx + drift/2) * s, 157 * s
    mouth = d["mouth"]
    if mouth == "smile": q.arc((mx-22*s, my-10*s, mx+22*s, my+14*s), 5, 175, fill=c, width=max(2, round(3*s)))
    elif mouth == "flat": q.line((mx-15*s, my, mx+15*s, my), fill=c, width=max(2, round(3*s)))
    elif mouth == "open": q.ellipse((mx-15*s, my-9*s, mx+15*s, my+10*s), fill=c)
    elif mouth == "small_o": q.ellipse((mx-8*s, my-8*s, mx+8*s, my+8*s), outline=c, width=max(2, round(3*s)))
    elif mouth == "smirk": q.arc((mx-18*s, my-7*s, mx+20*s, my+12*s), 330, 165, fill=c, width=max(2, round(3*s)))
    else: q.line((mx-18*s, my, mx-5*s, my-5*s, mx+5*s, my+5*s, mx+18*s, my), fill=c, width=max(2, round(3*s)))
    _accent(q, d["accent"], cx, cy, c, s, t)
    return im


def _accent(q, kind, cx, cy, c, s, t):
    if kind == "none": return
    x, y = cx, 47 + math.sin(t * math.pi) * 3
    w = max(1, round(3*s))
    if kind == "spark": q.line((x*s, (y-12)*s, x*s, (y+12)*s, (x-8)*s, y*s, (x+8)*s, y*s), fill=c, width=w)
    elif kind == "heart": q.polygon([(x*s,(y+8)*s),((x-10)*s,y*s),((x-7)*s,(y-8)*s),(x*s,(y-3)*s),((x+7)*s,(y-8)*s),((x+10)*s,y*s)], outline=c)
    elif kind == "question": q.arc(((x-7)*s,(y-11)*s,(x+7)*s,(y+4)*s), 190, 500, fill=c, width=w); q.ellipse(((x-2)*s,(y+9)*s,(x+2)*s,(y+13)*s), fill=c)
    elif kind == "orbit": q.ellipse(((x-18)*s,(y-7)*s,(x+18)*s,(y+7)*s), outline=c, width=w)
    elif kind == "check": q.line(((x-10)*s,y*s,x*s,(y+9)*s,(x+14)*s,(y-10)*s), fill=c, width=w)
    elif kind == "chevron": q.line(((x-12)*s,(y-5)*s,x*s,(y+7)*s,(x+12)*s,(y-5)*s), fill=c, width=w)
    elif kind == "diamond": q.polygon([(x*s,(y-12)*s),((x+10)*s,y*s),(x*s,(y+12)*s),((x-10)*s,y*s)], outline=c, width=w)
    elif kind == "leaf": q.ellipse(((x-10)*s,(y-5)*s,(x+10)*s,(y+7)*s), outline=c, width=w)
    elif kind == "ripple":
        q.arc(((x-18)*s,(y-8)*s,(x+18)*s,(y+8)*s), 180, 360, fill=c, width=w)
        q.arc(((x-10)*s,(y-3)*s,(x+10)*s,(y+5)*s), 180, 360, fill=c, width=w)
