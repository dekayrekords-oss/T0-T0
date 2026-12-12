"""Pure, hardware-independent eye-ring accent compositor.

Only the annulus outside the face artwork is touched.  The compositor never
creates a background and never changes the supplied image in place.
"""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

from PIL import Image, ImageChops, ImageDraw

from .visuals import _reaction_check


def _smooth(u: float) -> float:
    return u * u * (3.0 - 2.0 * u)


@lru_cache(maxsize=8)
def _annulus_mask(size: int) -> Image.Image:
    """Exact pixel-center annulus mask, built once per output size."""
    cx = cy = size / 2.0
    inner, outer = 101.0 * size / 240.0, 113.0 * size / 240.0
    mask = Image.new("L", (size, size), 0)
    p = mask.load()
    # This bounded construction is amortized and never runs in the frame path.
    for y in range(size):
        for x in range(size):
            rr = math.hypot(x + 0.5 - cx, y + 0.5 - cy)
            if inner <= rr <= outer:
                p[x, y] = 255
    return mask


def composite(base_image: Image.Image, reaction: dict[str, Any], elapsed_ms: int | float) -> Image.Image:
    """Overlay a deterministic animated accent ring, returning a new RGB image.

    The protected face radius is 96/240 of the image width; accents occupy the
    scaled 101..113 annulus.  Times outside the reaction are clamped.
    """
    if not isinstance(base_image, Image.Image) or base_image.width != base_image.height:
        raise ValueError("base_image must be a square Pillow image")
    size = base_image.width
    if size < 16 or size > 2048:
        raise ValueError("image size out of range")
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, (int, float)) or not math.isfinite(elapsed_ms):
        raise ValueError("elapsed_ms must be finite")
    d = _reaction_check(reaction)
    duration = reaction["duration_ms"]
    t_ms = max(0.0, min(float(elapsed_ms), float(duration)))
    # Copy first, including mode conversion, so neither input nor endpoint is shared.
    base = base_image.convert("RGB")
    if t_ms <= 0.0 or t_ms >= duration:
        return base.copy()
    u = t_ms / duration
    envelope = _smooth(min(u, 1.0 - u) * 2.0)
    s = size / 240.0
    cx = cy = size / 2.0
    inner, outer = 101.0 * s, 113.0 * s
    # Build transparent geometry, then hard-mask it to the annulus. This also
    # prevents Pillow's line caps/anti-aliasing from entering the face radius.
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    color = d["color"]
    phase = (d["phase"] * 0.61 + reaction["variant"] * 0.17 + len(reaction["family"]) * 0.031)
    drift = math.sin((u * 2.0 * math.pi) + phase) * (d["amplitude"] * 0.75)
    kind = d["accent"]
    width = max(1, round(1.6 * s))
    # Every accent kind has a different arc cadence; display fields further
    # perturb radius, sweep, and phase, giving all 300 catalog rows geometry.
    codes = {"none": 0, "spark": 1, "heart": 2, "question": 3, "orbit": 4,
             "check": 5, "chevron": 6, "diamond": 7, "leaf": 8, "ripple": 9}
    code = codes[kind]
    radius = (inner + outer) / 2.0 + ((reaction["variant"] % 5) - 2) * 0.55 * s + drift * s
    box = (cx - radius, cy - radius, cx + radius, cy + radius)
    start = (phase * 57.0 + d["gaze_x"] * 2.0) % 360.0
    span = 35.0 + code * 11.0 + d["brow"] * 0.7
    # A broken orbit is intentionally used even for "none": it remains a
    # subtle ring accent, while never filling the image or replacing artwork.
    count = 1 + (reaction["variant"] + d["amplitude"] + code) % 3
    for i in range(count):
        a = start + i * (360.0 / count) + u * (25.0 + code * 3.0)
        r = radius + (i - (count - 1) / 2.0) * 2.0 * s
        b = (cx - r, cy - r, cx + r, cy + r)
        draw.arc(b, a, a + span + i * 3.0, fill=color + "ff", width=width)
    # A second, phase-shifted hairline encodes gaze and keeps low-amplitude
    # catalog variants visibly distinct without touching the protected radius.
    r2 = min(outer - 0.8 * s, radius + (d["gaze_y"] * 0.12) * s)
    draw.arc((cx-r2, cy-r2, cx+r2, cy+r2), start + 150.0 + d["gaze_x"],
             start + 150.0 + d["gaze_x"] + 12.0 + d["amplitude"] * 2.0,
             fill=color + "cc", width=max(1, width - 1))
    # Pillow performs both operations in C: mask the geometry to the exact
    # annulus, then apply the smooth scalar fade to its alpha channel.
    alpha = ImageChops.multiply(layer.getchannel("A"), _annulus_mask(size))
    alpha = alpha.point(lambda a: round(a * envelope))
    layer.putalpha(alpha)
    return Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")

