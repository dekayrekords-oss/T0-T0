"""Toto body-eye animations for the round GC9A01 LCD: expression only, no body control.

Python/Pillow port of the 45 "Toto body eye" browser mock-ups. render_eye(state, t)
returns a 240x240 RGB frame, where t is seconds since that state started. Frames are
drawn at 2x and downsampled so the thin rings stay smooth on the panel.
"""
import colorsys
import math
from contextlib import contextmanager
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SIZE, K = 240, 2                      # panel pixels, supersampling factor
CX = CY = R = SIZE / 2
W = SIZE * 0.035                      # base ring width, as in the mock-ups
TAU, PI = 2 * math.pi, math.pi

# (id, name) in the same order and numbering as the mock-up page (#1..#45).
STATES = (
    ('idle', 'Idle'), ('seen', "Someone's here"), ('listen', 'Listening'),
    ('think', 'Thinking'), ('talk', 'Talking'), ('happy', 'Happy'),
    ('battery', 'Low battery'), ('bump', 'Bump / error'), ('sleep', 'Sleeping'),
    ('blink', 'Blink'), ('curious', 'Curious'), ('surprised', 'Surprised'),
    ('excited', 'Excited'), ('sad', 'Sad'), ('love', 'Love'), ('laugh', 'Laughing'),
    ('confused', 'Confused'), ('grumpy', 'Grumpy'), ('shy', 'Shy'), ('bored', 'Bored'),
    ('sleepy', 'Getting sleepy'),
    ('wake', 'Wake word heard'), ('hello', 'Hello wave'), ('bye', 'Goodbye'),
    ('yes', 'Yes / nod'), ('no', 'No / shake'), ('gotit', 'Got it'),
    ('huh', "Didn't catch that"), ('mute', 'Mic off'), ('timer', 'Timer'),
    ('photo', 'Taking a photo'),
    ('boot', 'Booting up'), ('charging', 'Charging'), ('charged', 'Fully charged'),
    ('home', 'Heading home'), ('drive', 'Driving'), ('clean', 'Cleaning'),
    ('obstacle', 'Something ahead'), ('stuck', 'Stuck'), ('wifi', 'Connecting'),
    ('offline', 'Offline'), ('update', 'Updating'),
    ('music', 'Music'), ('hypno', 'Hypno spiral'), ('lockon', 'Target lock'),
)
STATE_IDS = tuple(state for state, _ in STATES)

# Companion moods (the only expression fields the LCD is allowed to read).
MOOD_STATES = {'calm': 'blink', 'curious': 'curious', 'content': 'idle',
               'delighted': 'happy', 'uncertain': 'confused', 'sleepy': 'sleepy'}


def state_for(mood, thinking):
    if thinking:
        return 'think'
    return MOOD_STATES.get(mood, 'confused')


BLUE, AMBER, RED, GREEN = '#3fa9ff', '#ffb23f', '#ff4a3d', '#45e09a'
WHITE, PINK, PURPLE, GREY = '#e9f4ff', '#ff5fa2', '#b57bff', '#8b97a6'


# ---------------------------------------------------------------- primitives
def rgb(color):
    n = int(color[1:], 16)
    return (n >> 16 & 255, n >> 8 & 255, n & 255)


def rgba(color, alpha):
    return rgb(color) + (max(0, min(255, round(alpha * 255))),)


def px(v):
    return v * K


def mod(a, b):
    return a % b


def clamp01(x):
    return max(0.0, min(1.0, x))


def ease(x):
    return 1 - (1 - clamp01(x)) ** 3


def bump(x, c, w):
    z = (x - c) / w
    return math.exp(-z * z)


def voice(t):
    return max(0.0, 0.55 * math.sin(t * 7.1) * math.sin(t * 2.3)
               + 0.35 * math.sin(t * 13.7 + 1) * math.sin(t * 1.1) + 0.25)


def blink_open(t, period, duration):
    p = t % period
    return abs(math.cos(p / duration * PI)) if p < duration else 1.0


# Eyelid blinks: close, stay shut, reopen (seconds). Slower than a human blink so the
# 1MHz screen, which needs ~0.3 s of pixels for a whole blink, can show every stage.
BLINK = (0.14, 0.07, 0.2)
BLINKS = {'blink': ((3.6, 0.0), (7.2, 0.5))}   # state: (period, offset) of each blink
PACE_STEP = 0.045                               # longest animation step during a blink


def blink_lid(t, period, offset=0.0):
    """Eyelid openness, 1 open to 0 shut: closes smoothly, holds, then eases open."""
    close, shut, reopen = BLINK
    p = (t - offset) % period
    if p < close:
        return 0.5 + 0.5 * math.cos(p / close * PI)
    if p < close + shut:
        return 0.0
    if p < close + shut + reopen:
        return math.sin((p - close - shut) / reopen * PI / 2)
    return 1.0


def advance(state_id, t, dt):
    """Animation time after a frame that took dt seconds.

    Normally just t + dt. During a blink, time moves in steps of at most PACE_STEP, so a
    slow frame can't jump over the shut eye: the blink stretches a little instead.
    """
    new = t + max(0.0, dt)
    for period, offset in BLINKS.get(state_id, ()):
        start = t - (t - offset) % period
        if t < start + sum(BLINK):
            new = min(new, t + PACE_STEP)
        elif new > start + period:
            new = min(new, start + period + PACE_STEP)
    return new


def polar(a, r, cx=CX, cy=CY):
    return (cx + math.cos(a) * r, cy + math.sin(a) * r)


@lru_cache(maxsize=1)
def _background():
    image = Image.new('RGB', (SIZE * K, SIZE * K), '#000000')
    falloff = Image.radial_gradient('L').resize(image.size, Image.BILINEAR)
    edge = 181  # radial_gradient value at the inscribed circle
    tint = falloff.point(lambda v: round(255 * max(0.0, 1 - v / edge)))
    image.paste(rgb('#04070b'), (0, 0), tint)
    return image


@lru_cache(maxsize=1)
def _radial():
    return Image.radial_gradient('L')


@lru_cache(maxsize=512)
def _soft(width, height, profile):
    """Soft disc mask (0-255) of the given pixel size; profile picks the falloff."""
    edge = 181
    def halo(v):  # matches the mock-up dot: 1 at centre, 0.6 at 35%, 0 at the edge
        f = v / edge
        return 1 - 0.4 * f / 0.35 if f < 0.35 else max(0.0, 0.6 * (1 - f) / 0.65)
    def linear(v):
        return max(0.0, 1 - v / edge)
    fn = halo if profile == 'halo' else linear
    return _radial().resize((width, height), Image.BILINEAR).point(lambda v: round(255 * fn(v)))


class Canvas:
    def __init__(self):
        self.im = _background().copy()
        self.d = ImageDraw.Draw(self.im, 'RGBA')

    @contextmanager
    def clip(self, mask):
        """Draw into a copy, then keep only the part inside mask (an L image)."""
        base, draw = self.im, self.d
        self.im = base.copy()
        self.d = ImageDraw.Draw(self.im, 'RGBA')
        try:
            yield
        finally:
            base.paste(self.im, (0, 0), mask)
            self.im, self.d = base, draw

    def mask(self):
        m = Image.new('L', self.im.size, 0)
        return m, ImageDraw.Draw(m)

    def paint(self, color, alpha, mask, box):
        if alpha <= 0:
            return
        if alpha < 1:
            mask = mask.point(lambda v: round(v * alpha))
        self.im.paste(rgb(color), box, mask)

    def frame(self):
        return self.im.resize((SIZE, SIZE), Image.LANCZOS)


def _width(w):
    return max(1, round(px(w)))


def arc(c, r, a0, a1, color, w, alpha, cx=CX, cy=CY, caps=False):
    if alpha <= 0 or w <= 0 or r <= 0:
        return
    outer = r + w / 2
    width = min(_width(w), max(1, round(px(outer))))
    box = [px(cx - outer), px(cy - outer), px(cx + outer), px(cy + outer)]
    fill = rgba(color, alpha)
    if a1 - a0 >= TAU - 1e-6:
        c.d.ellipse(box, outline=fill, width=width)
        return
    c.d.arc(box, math.degrees(a0), math.degrees(a1), fill=fill, width=width)
    if caps:
        for a in (a0, a1):
            x, y = polar(a, r, cx, cy)
            disc(c, x, y, w / 2, color, alpha)


def glow_arc(c, r, a0, a1, color, w, alpha, cx=CX, cy=CY):
    arc(c, r, a0, a1, color, w * 3.2, alpha * 0.25, cx, cy)
    arc(c, r, a0, a1, color, w, alpha, cx, cy, caps=True)


def disc(c, x, y, r, color, alpha):
    if alpha > 0 and r > 0:
        c.d.ellipse([px(x - r), px(y - r), px(x + r), px(y + r)], fill=rgba(color, alpha))


def dot(c, x, y, r, color, alpha, squash=1.0):
    """Glowing pupil: soft halo out to 2.6r plus a white core."""
    if alpha <= 0 or r <= 0:
        return
    hw = max(1, round(px(r * 2.6)))
    hh = max(1, round(hw * squash))
    box = (round(px(x)) - hw, round(px(y)) - hh)
    c.paint(color, alpha, _soft(2 * hw, 2 * hh, 'halo'), box)
    core = r * 0.45
    c.d.ellipse([px(x - core), px(y - core * squash), px(x + core), px(y + core * squash)],
                fill=rgba('#ffffff', alpha * 0.9))


def soft_ellipse(c, x, y, rx, ry, color, alpha):
    w, h = max(1, round(px(rx))), max(1, round(px(ry)))
    c.paint(color, alpha, _soft(2 * w, 2 * h, 'linear'), (round(px(x)) - w, round(px(y)) - h))


def line(c, pts, color, w, alpha, closed=False):
    if alpha <= 0 or len(pts) < 2:
        return
    pts = [(px(x), px(y)) for x, y in pts]
    if closed:
        pts.append(pts[0])
    width = _width(w)
    if len(pts) == 2:
        c.d.line(pts, fill=rgba(color, alpha), width=width)
        return
    # Translucent polylines go through a mask so overlapping joints don't double up.
    pad = width + 2
    left, top = int(min(x for x, _ in pts)) - pad, int(min(y for _, y in pts)) - pad
    right, bottom = int(max(x for x, _ in pts)) + pad, int(max(y for _, y in pts)) + pad
    mask = Image.new('L', (right - left, bottom - top), 0)
    ImageDraw.Draw(mask).line([(x - left, y - top) for x, y in pts], fill=255, width=width, joint='curve')
    c.paint(color, alpha, mask, (left, top))


def stroke(c, pts, color, w, alpha, closed=False):
    """Glowing polyline with round ends, like the mock-up's stroke()."""
    if alpha <= 0 or len(pts) < 2:
        return
    line(c, pts, color, w * 3.2, alpha * 0.25, closed)
    line(c, pts, color, w, alpha, closed)
    if not closed:
        for x, y in (pts[0], pts[-1]):
            disc(c, x, y, w / 2, color, alpha)


def fill(c, pts, color, alpha, glow=0.0):
    if alpha <= 0:
        return
    if glow > 0:
        line(c, pts, color, glow * 0.9, alpha * 0.3, closed=True)
    c.d.polygon([(px(x), px(y)) for x, y in pts], fill=rgba(color, alpha))


def ticks(c, color, alpha, lit=48, bright=None):
    if alpha <= 0:
        return
    for i in range(lit):
        a = i / 48 * TAU if bright is None else i / 48 * TAU - PI / 2
        length = 0.03 if i % 4 else 0.06
        level = 0.95 if bright is not None and i > lit - 4 and bright else alpha
        line(c, [polar(a, R * (0.93 - length)), polar(a, R * 0.93)], color, R * 0.012, level)


def ring_path(fn, n):
    return [polar(i / n * TAU, fn(i / n * TAU)) for i in range(n)]


def partial(pts, f):
    """The first fraction f (by length) of a polyline."""
    lengths = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    remaining, out = sum(lengths) * clamp01(f), [pts[0]]
    for (a, b), d in zip(zip(pts, pts[1:]), lengths):
        if remaining <= 0:
            break
        k = min(1.0, remaining / d)
        out.append((a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k))
        remaining -= d
    return out


FONTS = ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
         '/usr/share/fonts/truetype/freefont/FreeSansBold.ttf',
         '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
         '/System/Library/Fonts/Supplemental/Arial Bold.ttf')


@lru_cache(maxsize=32)
def font(size):
    for path in FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def label(c, text, x, y, size, color, alpha, rot=0.0):
    if alpha <= 0:
        return
    f = font(max(6, round(px(size))))
    left, top, right, bottom = ImageDraw.Draw(Image.new('L', (1, 1))).textbbox((0, 0), text, font=f)
    pad = round(px(size) * 0.6)
    w, h = right - left + 2 * pad, bottom - top + 2 * pad
    mask = Image.new('L', (w, h), 0)
    ImageDraw.Draw(mask).text((pad - left, pad - top), text, fill=255, font=f)
    if rot:
        mask = mask.rotate(-math.degrees(rot), resample=Image.BICUBIC, expand=True)
    glow = mask.filter(ImageFilter.GaussianBlur(px(size) * 0.15))
    box = (round(px(x) - mask.width / 2), round(px(y) - mask.height / 2))
    c.paint(color, alpha * 0.8, glow, box)
    c.paint(color, alpha, mask, box)


def heart(x, y, s, n=18):
    def bez(p0, p1, p2, p3):
        return [tuple((1 - u) ** 3 * a + 3 * (1 - u) ** 2 * u * b + 3 * (1 - u) * u * u * cc + u ** 3 * d
                      for a, b, cc, d in zip(p0, p1, p2, p3)) for u in (i / n for i in range(n + 1))]
    left = bez((x, y + s * 0.35), (x - s * 1.1, y - s * 0.35), (x - s * 0.45, y - s * 1.05), (x, y - s * 0.45))
    right = bez((x, y - s * 0.45), (x + s * 0.45, y - s * 1.05), (x + s * 1.1, y - s * 0.35), (x, y + s * 0.35))
    return left + right[1:]


def battery_icon(c, cx, cy, level, color, alpha):
    bw, bh, t = R * 0.36, R * 0.2, R * 0.03
    c.d.rectangle([px(cx - bw / 2), px(cy - bh / 2), px(cx + bw / 2), px(cy + bh / 2)],
                  outline=rgba(color, alpha), width=_width(t))
    c.d.rectangle([px(cx + bw / 2), px(cy - bh * 0.22), px(cx + bw / 2 + R * 0.04), px(cy + bh * 0.22)],
                  fill=rgba(color, alpha))
    if level > 0:
        c.d.rectangle([px(cx - bw / 2 + t), px(cy - bh / 2 + t),
                       px(cx - bw / 2 + t + (bw - 2 * t) * level), px(cy + bh / 2 - t)], fill=rgba(color, alpha))


def wifi_icon(c, x, y, lit, color, alpha):
    for k in range(3):
        glow_arc(c, R * (0.12 + 0.11 * k), -PI * 0.75, -PI * 0.25, color, R * 0.035,
                 alpha if k < lit else alpha * 0.18, x, y)
    dot(c, x, y, R * 0.03, color, alpha)


def mic_icon(c, x, y, color, alpha):
    w = R * 0.035
    for width, a in ((w * 3.2, alpha * 0.25), (w, alpha)):
        c.d.rounded_rectangle([px(x - R * 0.08), px(y - R * 0.26), px(x + R * 0.08), px(y + R * 0.04)],
                              radius=px(R * 0.08), outline=rgba(color, a), width=_width(width))
    glow_arc(c, R * 0.15, 0.1 * PI, 0.9 * PI, color, w, alpha, x, y - R * 0.06)
    stroke(c, [(x, y + R * 0.09), (x, y + R * 0.2)], color, w, alpha)
    stroke(c, [(x - R * 0.08, y + R * 0.2), (x + R * 0.08, y + R * 0.2)], color, w, alpha)


def eye(c, color=BLUE, open_=1.0, lid_y=0.0, rr=0.62, rw=1.0, ring=0.85, look=(0.0, 0.0),
        pr=0.1, pupil=WHITE, pa=0.95, tick=0.15):
    """The standard eye: ticks, ring and pupil, with an optional eyelid."""
    ly = lid_y * R
    ticks(c, color, tick)
    def body():
        glow_arc(c, R * rr, 0, TAU, color, W * rw, ring)
        dot(c, CX + look[0] * R, CY + look[1] * R, R * pr, pupil, pa)
    if open_ < 1:
        m, md = c.mask()
        h = max(0.5, R * open_)
        md.ellipse([0, px(CY + ly - h), px(SIZE), px(CY + ly + h)], fill=255)
        with c.clip(m):
            body()
    else:
        body()
    if open_ < 0.2:
        stroke(c, [(CX - R * 0.6, CY + ly), (CX + R * 0.6, CY + ly)], color, W * 0.8,
               (1 - open_ / 0.2) * ring)


# ------------------------------------------------------------------- states
DRAW = {}


def state(fn):
    DRAW[fn.__name__.rstrip('_')] = fn
    return fn


# The first 9
@state
def idle(c, t, look):
    b = 0.35 + 0.3 * (0.5 + 0.5 * math.sin(t * 1.3))
    ticks(c, BLUE, 0.12)
    glow_arc(c, R * 0.62, 0, TAU, BLUE, W, b)
    dot(c, CX, CY, R * 0.07, BLUE, b * 0.8)


@state
def seen(c, t, look):
    ez = 1 - (1 - min(1.0, t / 0.8)) ** 3   # the iris opens once, then keeps tracking
    ticks(c, BLUE, 0.2)
    gap = 0.22 + 0.25 * ez
    for i in range(8):
        a = i / 8 * TAU + t * 0.15
        glow_arc(c, R * (0.66 - 0.04 * (1 - ez)), a + gap / 2, a + TAU / 8 - gap / 2, BLUE, W * 0.8, 0.85)
    tx = CX + look[0] * R * 0.32 * ez
    ty = CY + look[1] * R * 0.24 * ez + math.sin(t * 0.9) * R * 0.02
    disc(c, tx, ty, R * 0.3 * ez + 1, BLUE, 0.08)
    dot(c, tx, ty, R * 0.1 * (0.6 + 0.4 * ez), WHITE, 0.95)


@state
def listen(c, t, look):
    v = voice(t)
    ticks(c, BLUE, 0.15)
    for k in range(3):
        ph = (t * 0.9 + k / 3) % 1
        glow_arc(c, R * (0.5 + ph * 0.38), 0, TAU, BLUE, W * 0.5, (1 - ph) * 0.35 * (0.4 + v))
    stroke(c, ring_path(lambda a: R * (0.56 + 0.05 * v * math.sin(a * 6 + t * 8) + 0.04 * v), 96),
           BLUE, W, 0.95, closed=True)
    dot(c, CX, CY, R * (0.06 + 0.05 * v), BLUE, 0.9)


@state
def think(c, t, look):
    ticks(c, BLUE, 0.15)
    glow_arc(c, R * 0.62, 0, TAU, BLUE, W * 0.6, 0.15)
    for k in range(3):
        a = t * 2.6 + k * TAU / 3 + 0.4 * math.sin(t * 1.7 + k)
        glow_arc(c, R * 0.62, a, a + 0.55, BLUE, W, 0.95)
    for k in range(3):
        a = -t * 1.4 + k * TAU / 3
        glow_arc(c, R * 0.44, a, a + 0.25, BLUE, W * 0.6, 0.6)
    dot(c, CX, CY, R * 0.05, BLUE, 0.6 + 0.3 * math.sin(t * 4))


@state
def talk(c, t, look):
    glow_arc(c, R * 0.7, 0, TAU, BLUE, W * 0.6, 0.45)
    bars, bw = 17, R * 0.05
    for i in range(bars):
        off = i - (bars - 1) / 2
        x = CX + off * bw * 1.55
        env = math.cos(off / (bars / 2) * PI / 2)
        h = R * (0.04 + 0.42 * env * voice(t * 1.3 + i * 0.37))
        c.d.rectangle([px(x - bw * 0.9), px(CY - h - bw * 0.4), px(x + bw * 0.9), px(CY + h + bw * 0.4)],
                      fill=rgba(BLUE, 0.25))
        c.d.rounded_rectangle([px(x - bw / 2), px(CY - h), px(x + bw / 2), px(CY + h)],
                              radius=px(bw / 2), fill=rgba(WHITE, 0.92))


@state
def happy(c, t, look):
    p = (t % 3) / 3
    ticks(c, BLUE, 0.25)
    spin = (p / 0.4) ** 0.5 * TAU * 1.5 if p < 0.4 else TAU * 1.5
    for k in range(4):
        a = spin + k * TAU / 4
        glow_arc(c, R * 0.62, a, a + TAU / 4 - 0.35, BLUE, W, 0.95)
    s = 0 if p < 0.4 else min(1.0, (p - 0.4) / 0.2)
    fade = s * (1 - max(0.0, (p - 0.7) / 0.3))
    for k in range(6):
        x, y = polar(k / 6 * TAU + 0.3, R * (0.62 + 0.18 * s))
        dot(c, x, y, R * 0.03, WHITE, fade)
    arc(c, R * 0.22, 0.2 * PI, 0.8 * PI, WHITE, W * 0.9, 0.95, cy=CY - R * 0.04, caps=True)


@state
def battery(c, t, look):
    level, pulse = 0.18, 0.55 + 0.35 * (0.5 + 0.5 * math.sin(t * 2))
    for i in range(12):
        a0 = -PI / 2 + i / 12 * TAU + 0.06
        on = i / 12 < level
        glow_arc(c, R * 0.62, a0, a0 + TAU / 12 - 0.12, AMBER if on else '#5a4420', W, pulse if on else 0.35)
    battery_icon(c, CX, CY, level, AMBER, pulse)


@state
def bump_(c, t, look):
    p = t % 3
    flash = (1 if math.sin(p / 0.6 * PI * 2) > 0 else 0.25) if p < 0.6 else max(0.15, 1 - (p - 0.6) * 0.6)
    ticks(c, RED, 0.2 * flash)
    pts = [polar(i / 40 * TAU, R * 0.6 + (1 if i % 2 else -1) * R * 0.05 * flash) for i in range(40)]
    line(c, pts, RED, W * 3, 0.3 * flash, closed=True)
    line(c, pts, RED, W * 0.9, 0.95 * flash + 0.05, closed=True)
    a = 0.95 * flash + 0.05
    c.d.rectangle([px(CX - R * 0.035), px(CY - R * 0.25), px(CX + R * 0.035), px(CY + R * 0.05)], fill=rgba(RED, a))
    disc(c, CX, CY + R * 0.17, R * 0.045, RED, a)


@state
def sleep(c, t, look):
    x, y = CX + math.sin(t * 0.4) * R * 0.18, CY + math.sin(t * 0.27) * R * 0.08
    dot(c, x, y, R * 0.04, BLUE, 0.35 + 0.15 * math.sin(t * 0.8))
    glow_arc(c, R * 0.62, 0, TAU, BLUE, W * 0.4, 0.06)


# Feelings
@state
def blink(c, t, look):
    o = 1.0
    for period, offset in BLINKS['blink']:
        o *= blink_lid(t, period, offset)
    eye(c, open_=o, look=(0.06 * math.sin(t * 0.45), 0), ring=0.8)


@state
def curious(c, t, look):
    spots = [(0, 0), (0.24, -0.1), (0.24, -0.1), (-0.22, 0.04), (0.08, 0.16), (0, -0.02)]
    seg = 1.1
    k, f = int(t // seg) % len(spots), ease((t % seg) / 0.22)
    a, b = spots[k], spots[(k + 1) % len(spots)]
    eye(c, look=(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f), pr=0.11)
    lift = 0.02 + 0.03 * (0.5 + 0.5 * math.sin(t * 1.7))
    glow_arc(c, R * 0.78, -0.66 * PI, -0.3 * PI, BLUE, W * 0.7, 0.6, cy=CY - R * lift)


@state
def surprised(c, t, look):
    p = t % 3
    pop = p / 0.12 if p < 0.12 else clamp01(1 - (p - 1.3) / 0.7)
    eye(c, rr=0.6 + 0.17 * pop, pr=0.1 - 0.045 * pop, ring=0.7 + 0.3 * pop, tick=0.12 + 0.3 * pop)
    if p < 0.7:
        f = p / 0.7
        for i in range(12):
            a = i / 12 * TAU + 0.13
            stroke(c, [polar(a, R * (0.84 + 0.06 * f)), polar(a, R * (0.91 + 0.06 * f))], WHITE, W * 0.5, 1 - f)


@state
def excited(c, t, look):
    b = abs(math.sin(t * 5))
    ticks(c, BLUE, 0.25)
    for k in range(8):
        a = t * 3 + k * TAU / 8
        glow_arc(c, R * (0.6 + 0.03 * b), a, a + TAU / 8 - 0.25, WHITE if k % 2 else BLUE, W, 0.95)
    dot(c, CX, CY - R * 0.07 * b, R * 0.12, WHITE, 0.95)
    for i in range(8):
        x, y = polar(i / 8 * TAU - t * 0.8 + 0.2, R * 0.84)
        dot(c, x, y, R * 0.022, WHITE, 0.5 + 0.5 * math.sin(t * 9 + i * 1.7))


@state
def sad(c, t, look):
    br = 0.5 + 0.1 * math.sin(t * 0.9)
    eye(c, open_=0.72, lid_y=0.28, look=(-0.03, 0.16 + 0.01 * math.sin(t * 0.9)), ring=br, pa=0.7, tick=0.08)
    lid = [(CX + R * math.cos(a), CY + R * 0.28 + R * 0.72 * math.sin(a))
           for a in (PI * (1.3 + 0.4 * i / 24) for i in range(25))]
    stroke(c, lid, BLUE, W * 0.6, br * 0.7)
    p = t % 3.4
    if p < 2:
        x, y, r = CX + R * 0.3, CY + R * 0.3 + R * 0.4 * (p / 2) ** 2, R * 0.035
        a = p / 0.3 if p < 0.3 else 1 - (p - 0.3) / 1.7
        drop = [polar(i / 12 * PI, r, x, y) for i in range(13)] + [(x, y - r * 2.4)]
        fill(c, drop, BLUE, a * 0.9, glow=r * 2)


@state
def love(c, t, look):
    p = t % 1.2
    b = bump(p, 0.1, 0.06) + 0.7 * bump(p, 0.32, 0.06)
    glow_arc(c, R * 0.7, 0, TAU, PINK, W * 0.5, 0.2 + 0.25 * b)
    for i in range(5):
        ph = (t * 0.35 + i / 5) % 1
        fill(c, heart(CX + math.sin(i * 2.1 + ph * 3) * R * 0.42, CY + R * 0.55 - ph * R, R * 0.07),
             PINK, math.sin(ph * PI) * 0.55, glow=R * 0.04)
    s = R * 0.5 * (1 + 0.12 * b)
    fill(c, heart(CX, CY + s * 0.16, s), PINK, 0.92, glow=R * 0.12 * (0.6 + b))


@state
def laugh(c, t, look):
    p = t % 2.2
    on = p < 1.4
    hop = abs(math.sin(p * PI * 4.3)) if on else 0
    ticks(c, BLUE, 0.2)
    for k in range(6):
        a = k * TAU / 6 - PI / 2 + 0.25
        j = 0.025 * abs(math.sin(p * PI * 4.3 + k)) if on else 0
        glow_arc(c, R * (0.62 + j), a, a + TAU / 6 - 0.5, BLUE, W * 0.8, 0.8)
    glow_arc(c, R * 0.26, PI * 1.12, PI * 1.88, WHITE, W * 1.1, 0.95, cy=CY + R * 0.14 - R * 0.07 * hop)


@state
def confused(c, t, look):
    ticks(c, BLUE, 0.1)
    stroke(c, ring_path(lambda a: R * (0.6 + 0.03 * math.sin(a * 3 + t * 2) + 0.02 * math.sin(a * 5 - t * 3.1)), 120),
           BLUE, W, 0.8, closed=True)
    dot(c, CX + math.cos(t * 1.4) * R * 0.12, CY + math.sin(t * 1.4) * R * 0.08, R * 0.09, WHITE, 0.9)
    label(c, '?', CX + R * 0.55, CY - R * 0.55, R * 0.24, WHITE, 0.55 + 0.4 * abs(math.sin(t * 1.5)),
          0.3 * math.sin(t * 1.2))


@state
def grumpy(c, t, look):
    p = t % 2.5
    shake = math.sin(p * 60) * 0.014 * (1 - p / 0.45) if p < 0.45 else 0
    d = 0.02 * math.sin(t * 1.1)
    def lid(x):
        return -(0.62 + d) + ((0.62 + d) - (0.2 - d)) * (1 - abs(x))
    ticks(c, RED, 0.15)
    m, md = c.mask()
    md.polygon([(0, px(CY + lid(-1) * R)), (px(CX), px(CY + lid(0) * R)), (px(SIZE), px(CY + lid(1) * R)),
                (px(SIZE), px(SIZE)), (0, px(SIZE))], fill=255)
    with c.clip(m):
        glow_arc(c, R * 0.6, 0, TAU, RED, W, 0.9, cx=CX + shake * R)
        dot(c, CX + shake * R, CY + R * 0.1, R * 0.08, WHITE, 0.9)
    stroke(c, [(CX - R * 0.62, CY + lid(-0.62) * R), (CX, CY + lid(0) * R), (CX + R * 0.62, CY + lid(0.62) * R)],
           RED, W * 0.9, 0.95)


@state
def shy(c, t, look):
    p = t % 4.5
    peek = ease((p - 2.6) / 0.2) * (1 - ease((p - 3.2) / 0.2)) if 2.6 < p < 3.4 else 0
    for sx in (-1, 1):
        soft_ellipse(c, CX + sx * R * 0.36, CY + R * 0.36, R * 0.16, R * 0.09, PINK, 0.8)
    eye(c, open_=0.8, lid_y=0.14, look=(-0.16 + 0.2 * peek, 0.16 - 0.16 * peek), pr=0.09, ring=0.65, tick=0.1)


@state
def bored(c, t, look):
    ly = -0.12 + 0.03 * math.sin(t * 0.6)
    ticks(c, BLUE, 0.08)
    m, md = c.mask()
    md.rectangle([0, px(CY + ly * R), px(SIZE), px(SIZE)], fill=255)
    with c.clip(m):
        glow_arc(c, R * 0.62, 0, TAU, BLUE, W, 0.55)
        dot(c, CX + R * 0.22 * math.sin(t * 0.35), CY + R * 0.08, R * 0.09, WHITE, 0.75)
    stroke(c, [(CX - R * 0.6, CY + ly * R), (CX + R * 0.6, CY + ly * R)], BLUE, W * 0.8, 0.55)


@state
def sleepy(c, t, look):
    p = t % 4.2
    if p < 3:
        o = 1 - 0.88 * (p / 3) ** 1.5
    elif p < 3.4:
        o = 0.12
    else:
        o = 0.12 + 0.88 * ease((p - 3.4) / 0.15)
    eye(c, open_=o, look=(0, 0.04), ring=0.75, tick=0.1)
    if 2 < p < 3.4:
        f = (p - 2) / 1.4
        label(c, 'z', CX + R * 0.38, CY - R * 0.25 - f * R * 0.25, R * 0.18, WHITE, math.sin(f * PI) * 0.8, -0.2)


# Talking with people
@state
def wake(c, t, look):
    p = t % 3.2
    on, f = p >= 0.5, clamp01((p - 0.5) / 0.7)
    eye(c, ring=0.95 if on else 0.25, pr=0.1 + 0.04 * (1 - ease(f)) if on else 0.05,
        pa=0.95 if on else 0.4, tick=0.3 if on else 0.08, look=(0, -0.03 if on else 0))
    if on:
        for k in range(2):
            ff = clamp01(f * 1.3 - k * 0.3)
            if 0 < ff < 1:
                glow_arc(c, R * (0.62 + 0.32 * ease(ff)), 0, TAU, BLUE, W * 0.5, (1 - ff) * 0.8)


@state
def hello(c, t, look):
    eye(c, pr=0.11, look=(0, -0.02))
    for k in (2, 1, 0):
        a = -PI / 2 + math.sin(t * 7 - k * 0.5) * 0.45
        glow_arc(c, R * 0.8, a - 0.22, a + 0.22, BLUE if k else WHITE, W * (0.6 if k else 0.9), 0.3 / k if k else 0.95)


@state
def bye(c, t, look):
    p = t % 3.6
    if p < 1.8:
        e = ease(p / 1.8)
        a0 = -PI / 2 + e * TAU
        ticks(c, BLUE, 0.15 * (1 - e))
        glow_arc(c, R * 0.62 * (1 - e * 0.92), a0, a0 + TAU * (1 - e * 0.85), BLUE, W * (1 - e * 0.5), 0.9)
        dot(c, CX, CY, R * 0.1 * (1 - e * 0.5), WHITE, 0.95)
    elif p < 2.6:
        dot(c, CX, CY, R * 0.05, WHITE, 1 - (p - 1.8) / 0.8)


@state
def yes(c, t, look):
    p = t % 2
    eye(c, color=GREEN, look=(0, 0.1 * math.sin(p * TAU * 2) if p < 1 else 0), pr=0.11, ring=0.9, tick=0.2)


@state
def no(c, t, look):
    p = t % 2
    eye(c, color=AMBER, look=(0.13 * math.sin(p * TAU * 3) * (1 - p / 1.1) if p < 1.1 else 0, 0))


@state
def gotit(c, t, look):
    p = t % 2.8
    fade = 1 - clamp01((p - 2.2) / 0.5)
    ticks(c, GREEN, 0.15 * fade)
    glow_arc(c, R * 0.62, -PI / 2, -PI / 2 + TAU * ease(p / 0.6) + 1e-4, GREEN, W, 0.9 * fade)
    check = [(CX - R * 0.22, CY + R * 0.02), (CX - R * 0.06, CY + R * 0.19), (CX + R * 0.26, CY - R * 0.15)]
    f = ease((p - 0.4) / 0.45)
    if f > 0:
        stroke(c, partial(check, f), GREEN, W * 1.2, fade)


@state
def huh(c, t, look):
    ticks(c, AMBER, 0.12)
    for k in range(6):
        a = t * 0.6 + k * TAU / 6
        glow_arc(c, R * 0.62, a, a + TAU / 6 - 0.45, AMBER, W * 0.7, 0.55)
    label(c, '?', CX, CY + R * 0.02 + R * 0.03 * math.sin(t * 3), R * 0.5, AMBER, 0.9, 0.18 * math.sin(t * 2))


@state
def mute(c, t, look):
    glow_arc(c, R * 0.62, 0, TAU, GREY, W * 0.6, 0.25)
    mic_icon(c, CX, CY, GREY, 0.8)
    stroke(c, [(CX - R * 0.26, CY - R * 0.3), (CX + R * 0.26, CY + R * 0.26)], RED, W * 0.9,
           0.65 + 0.3 * math.sin(t * 2.2))


@state
def timer(c, t, look):
    remaining = 10 - t % 10
    warn = remaining < 3
    color = AMBER if warn else BLUE
    pulse = 0.7 + 0.3 * math.sin(t * 10) if warn else 0.95
    ticks(c, color, 0.2)
    glow_arc(c, R * 0.62, 0, TAU, color, W * 0.6, 0.12)
    glow_arc(c, R * 0.62, -PI / 2, -PI / 2 + TAU * remaining / 10, color, W, pulse)
    label(c, str(math.ceil(remaining)), CX, CY + R * 0.02, R * 0.42, WHITE, 0.95)


@state
def photo(c, t, look):
    p = t % 3
    if p < 0.9:
        aperture = 1.0
    elif p < 1.15:
        aperture = 1 - ease((p - 0.9) / 0.25)
    elif p < 1.5:
        aperture = 0.0
    else:
        aperture = ease((p - 1.5) / 0.5)
    ra, r, rot = R * 0.58, R * 0.5 * aperture + R * 0.002, (1 - aperture) * 0.9
    m, md = c.mask()
    md.ellipse([px(CX - ra), px(CY - ra), px(CX + ra), px(CY + ra)], fill=255)
    with c.clip(m):
        disc(c, CX, CY, ra, '#1a2330', 1)
        hexagon = [polar(rot + i * TAU / 6, r) for i in range(6)]
        fill(c, hexagon, '#03060a', 1)
        for i in range(6):
            a, b = hexagon[i], hexagon[(i + 1) % 6]
            dx, dy = b[0] - a[0], b[1] - a[1]
            n = math.hypot(dx, dy) or 1
            line(c, [b, (b[0] + dx / n * R * 1.2, b[1] + dy / n * R * 1.2)], BLUE, R * 0.012, 0.55)
    glow_arc(c, R * 0.62, 0, TAU, WHITE, W * 0.7, 0.8)
    dot(c, CX + R * 0.52, CY - R * 0.52, R * 0.03, RED, 0.9)
    if 1.15 < p < 1.6:
        c.d.rectangle([0, 0, px(SIZE), px(SIZE)], fill=rgba('#ffffff', 0.9 * (1 - (p - 1.15) / 0.45)))


# Robot status
@state
def boot(c, t, look):
    p = t % 4.2
    ticks(c, BLUE, 0.35, lit=min(48, int(48 * p / 1.1)), bright=p < 1.1)
    if p < 1.1:
        y = CY - R + 2 * R * (p / 1.1)
        stroke(c, [(CX - R, y), (CX + R, y)], BLUE, R * 0.008, 0.5)
    if p > 1.0:
        glow_arc(c, R * 0.62, -PI / 2, -PI / 2 + TAU * ease((p - 1.0) / 0.8) + 1e-4, BLUE, W, 0.85)
    if p > 1.9:
        f = clamp01((p - 1.9) / 0.4)
        dot(c, CX, CY, R * 0.1 * (0.5 + 0.5 * f), WHITE, 0.95 * f,
            squash=max(0.05, blink_open(p - 2.7, 10, 0.26)))


@state
def charging(c, t, look):
    level = 0.25 + 0.75 * (t % 6) / 6
    glow_arc(c, R * 0.62, 0, TAU, GREEN, W * 0.6, 0.12)
    glow_arc(c, R * 0.62, -PI / 2, -PI / 2 + TAU * level, GREEN, W, 0.9)
    x, y = polar(-PI / 2 + TAU * level * ((t * 0.7) % 1), R * 0.62)
    dot(c, x, y, R * 0.035, WHITE, 0.9)
    s = R * 0.22
    bolt = [(0.1, -1), (-0.45, 0.12), (-0.05, 0.12), (-0.15, 1), (0.45, -0.15), (0.05, -0.15)]
    fill(c, [(CX + x * s, CY - R * 0.04 + y * s) for x, y in bolt], GREEN, 0.8 + 0.2 * math.sin(t * 3), glow=R * 0.08)
    label(c, f'{round(level * 100)}%', CX, CY + R * 0.38, R * 0.13, WHITE, 0.8)


@state
def charged(c, t, look):
    b = 0.7 + 0.25 * (0.5 + 0.5 * math.sin(t * 1.2))
    for i in range(12):
        a0 = -PI / 2 + i / 12 * TAU + 0.06
        glow_arc(c, R * 0.62, a0, a0 + TAU / 12 - 0.12, GREEN, W, b)
    battery_icon(c, CX, CY - R * 0.04, 1, GREEN, b)
    label(c, 'FULL', CX, CY + R * 0.24, R * 0.11, GREEN, b * 0.9)


@state
def home(c, t, look):
    ticks(c, BLUE, 0.12)
    glow_arc(c, R * 0.62, 0, TAU, BLUE, W * 0.4, 0.15)
    for k in range(8):
        ph = (t * 0.45 + k / 8) % 1
        for side in (-1, 1):
            x, y = polar(-PI / 2 + side * ph * PI, R * 0.62)
            dot(c, x, y, R * 0.03, BLUE, math.sin(ph * PI))
    s = R * 0.22
    house = [(-1, 0.1), (0, -0.85), (1, 0.1), (0.75, 0.1), (0.75, 0.95), (-0.75, 0.95), (-0.75, 0.1)]
    stroke(c, [(CX + x * s, CY - R * 0.05 + y * s) for x, y in house], WHITE, W * 0.55,
           0.8 + 0.15 * math.sin(t * 2), closed=True)


@state
def drive(c, t, look):
    ticks(c, BLUE, 0.12)
    for k in range(10):
        a = t * 1.8 + k * TAU / 10
        glow_arc(c, R * 0.62, a, a + 0.3, BLUE, W * 0.7, 0.6)
    m, md = c.mask()
    md.ellipse([px(CX - R * 0.52), px(CY - R * 0.52), px(CX + R * 0.52), px(CY + R * 0.52)], fill=255)
    with c.clip(m):
        for k in range(4):
            ph = (t * 0.8 + k / 4) % 1
            y = CY + R * (0.5 - ph)
            stroke(c, [(CX - R * 0.18, y + R * 0.09), (CX, y - R * 0.05), (CX + R * 0.18, y + R * 0.09)],
                   WHITE, W * 0.8, math.sin(ph * PI))


@state
def clean(c, t, look):
    ticks(c, GREEN, 0.12)
    glow_arc(c, R * 0.62, 0, TAU, GREEN, W * 0.6, 0.35)
    for i in range(16):
        ph = (t * 0.3 + i / 16) % 1
        x, y = polar(i * 2.4 + ph * 5, R * 0.58 * (1 - ph))
        dot(c, x, y, R * 0.018, WHITE, min(1, (1 - ph) * 3) * min(1, ph * 4) * 0.8)
    for k in range(3):
        stroke(c, [polar(-t * 5 + k * TAU / 3 + u * 1.1, R * (0.06 + 0.36 * u)) for u in (j / 20 for j in range(21))],
               GREEN, W * 0.45, 0.85)
    dot(c, CX, CY, R * 0.05, GREEN, 0.9)


@state
def obstacle(c, t, look):
    flash = 1 if t % 0.8 < 0.4 else 0.35
    ticks(c, AMBER, 0.12)
    glow_arc(c, R * 0.62, 0, TAU, AMBER, W * 0.5, 0.18)
    glow_arc(c, R * 0.62, -PI / 2 - 0.55, -PI / 2 + 0.55, AMBER, W * 1.1, flash)
    s, yc = R * 0.3, CY + R * 0.04
    stroke(c, [(CX, yc - s), (CX + s * 1.05, yc + s * 0.75), (CX - s * 1.05, yc + s * 0.75)], AMBER, W * 0.7, 0.9,
           closed=True)
    c.d.rectangle([px(CX - R * 0.025), px(yc - s * 0.45), px(CX + R * 0.025), px(yc + s * 0.25)], fill=rgba(AMBER, 0.95))
    disc(c, CX, yc + s * 0.48, R * 0.03, AMBER, 0.95)


@state
def stuck(c, t, look):
    active = int(t * 2.5) % 4
    ticks(c, AMBER, 0.12)
    stroke(c, ring_path(lambda a: R * (0.62 + 0.012 * math.sin(a * 14 + t * 30)), 96), AMBER, W * 0.7, 0.6, closed=True)
    for i in range(4):
        a, r = -PI / 2 + i * PI / 2, R * 0.36
        ca, sa = math.cos(a), math.sin(a)
        tip = (CX + ca * (r + R * 0.08), CY + sa * (r + R * 0.08))
        base = (CX + ca * (r - R * 0.04), CY + sa * (r - R * 0.04))
        wing = (-sa * R * 0.08, ca * R * 0.08)
        fill(c, [tip, (base[0] + wing[0], base[1] + wing[1]), (base[0] - wing[0], base[1] - wing[1])], AMBER,
             0.95 if i == active else 0.2, glow=R * 0.06 if i == active else 0)
    dot(c, CX + math.sin(t * 14) * R * 0.02, CY, R * 0.07, WHITE, 0.85)


@state
def wifi(c, t, look):
    step = int(t * 2.5) % 5
    for k in range(12):
        a = t * 1.2 + k * TAU / 12
        glow_arc(c, R * 0.62, a, a + 0.18, BLUE, W * 0.6, 0.15 + 0.5 * (k / 12))
    wifi_icon(c, CX, CY + R * 0.2, min(3, step), BLUE, 0.95)


@state
def offline(c, t, look):
    for k in range(6):
        a = k * TAU / 6 + 0.1 * math.sin(t * 0.7 + k)
        glow_arc(c, R * (0.62 + 0.015 * math.sin(t * 1.1 + k * 2)), a + 0.18, a + TAU / 6 - 0.18, GREY, W * 0.6, 0.35)
    wifi_icon(c, CX, CY + R * 0.2, 3, GREY, 0.6)
    stroke(c, [(CX - R * 0.24, CY - R * 0.24), (CX + R * 0.24, CY + R * 0.26)], RED, W * 0.8,
           0.6 + 0.3 * math.sin(t * 2))


@state
def update(c, t, look):
    progress = (t % 6) / 6
    ticks(c, BLUE, 0.15)
    glow_arc(c, R * 0.62, 0, TAU, BLUE, W * 0.6, 0.12)
    glow_arc(c, R * 0.62, -PI / 2, -PI / 2 + TAU * progress + 1e-4, BLUE, W, 0.9)
    by = CY - R * 0.16 + R * 0.04 * abs(math.sin(t * 4))
    stroke(c, [(CX, by - R * 0.16), (CX, by + R * 0.08)], WHITE, W * 0.7, 0.9)
    stroke(c, [(CX - R * 0.1, by - R * 0.02), (CX, by + R * 0.08), (CX + R * 0.1, by - R * 0.02)], WHITE, W * 0.7, 0.9)
    stroke(c, [(CX - R * 0.16, CY + R * 0.06), (CX + R * 0.16, CY + R * 0.06)], WHITE, W * 0.5, 0.6)
    label(c, f'{int(progress * 100)}%', CX, CY + R * 0.3, R * 0.14, WHITE, 0.85)


# Just for fun
@state
def music(c, t, look):
    beat = bump(t % 0.5, 0.04, 0.06)
    for i in range(40):
        a = i / 40 * TAU - PI / 2
        h = R * (0.04 + 0.2 * abs(math.sin(i * 0.9 + t * 4) * math.sin(i * 0.37 - t * 2.3)) + 0.08 * beat)
        hue = (210 + 50 * math.sin(i / 40 * TAU * 2 + t)) / 360
        r, g, b = colorsys.hls_to_rgb(hue, 0.65, 0.95)
        c.d.line([tuple(map(px, polar(a, R * 0.5))), tuple(map(px, polar(a, R * 0.5 + h)))],
                 fill=(round(r * 255), round(g * 255), round(b * 255), 230), width=_width(R * 0.035))
    dot(c, CX, CY, R * (0.08 + 0.05 * beat), PURPLE, 0.9)


@state
def hypno(c, t, look):
    for s in range(2):
        pts = [polar(u * TAU * 3.2 + t * 2.2 + s * PI, R * (0.03 + 0.66 * u)) for u in (i / 160 for i in range(161))]
        stroke(c, pts, PURPLE if s else BLUE, W * 0.6, 0.85)
    dot(c, CX, CY, R * 0.05, WHITE, 0.7 + 0.3 * math.sin(t * 4))


@state
def lockon(c, t, look):
    p = t % 3.2
    locked = p > 1.6
    u = clamp01(p / 1.6)
    f = u * u * (3 - 2 * u)
    tx, ty = CX + R * 0.22 * math.sin(t * 0.9), CY + R * 0.16 * math.sin(t * 1.3 + 1)
    color = RED if locked else AMBER
    flash = (1 if p % 0.3 < 0.15 else 0.55) if locked else 0.9
    stroke(c, [(CX - R, ty), (CX + R, ty)], color, R * 0.006, 0.25)
    stroke(c, [(tx, CY - R), (tx, CY + R)], color, R * 0.006, 0.25)
    glow_arc(c, R * 0.82, 0, TAU, color, W * 0.3, 0.3)
    s = R * (0.46 - 0.27 * f)
    l = s * 0.45
    for sx in (-1, 1):
        for sy in (-1, 1):
            stroke(c, [(tx + sx * s, ty + sy * s - sy * l), (tx + sx * s, ty + sy * s), (tx + sx * s - sx * l, ty + sy * s)],
                   color, W * 0.6, flash)
    dot(c, tx, ty, R * 0.04, color, 0.9)
    if locked:
        label(c, 'LOCKED', CX, CY + R * 0.6, R * 0.16, RED, flash)


assert set(DRAW) == set(STATE_IDS), sorted(set(DRAW) ^ set(STATE_IDS))


def render_eye(state_id='idle', t=0.0, look=0.45):
    """One 240x240 RGB frame. Unknown states draw the confused eye.

    look is where #2 Someone's here points its pupil: -1..1 across the screen, or an
    (across, down) pair; +1 across is the right-hand side as you face the screen.
    """
    if isinstance(look, (tuple, list)):
        look = (float(look[0]), float(look[1]))
    else:
        look = (float(look), 0.0)
    look = tuple(max(-1.0, min(1.0, v)) for v in look)
    c = Canvas()
    DRAW.get(state_id, DRAW['confused'])(c, max(0.0, float(t)), look)
    return c.frame()
