"""Numeric battery snapshot for the round LCD; display only, no hardware queries."""
import json
import math
from pathlib import Path
import time
from PIL import Image, ImageDraw
from eye import font

REQUEST_PATH = '/home/robot/robot-data/auto-drive-stage/artifacts/battery-display.json'


def number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def validate(value, now):
    if not isinstance(value, dict) or value.get('version') != 1:
        return None
    start, end = value.get('checked_at'), value.get('until')
    if not number(start, 0, now) or not number(end, now, now + 20):
        return None
    if not 0 < end - start <= 20 or now >= end:
        return None
    out = {}
    for key, high in (('main_supply_volts', 30), ('roomba_charge_percent', 100),
                      ('roomba_battery_volts', 18)):
        v = value.get(key)
        out[key] = v if number(v, 0, high) else None
    return out


def render_battery(reading):
    # All text stays inside the circular panel. Large number is the MAIN supply,
    # never a voltage-derived percent or an unlabeled Roomba reading.
    image = Image.new('RGB', (240, 240), '#030b12')
    draw = ImageDraw.Draw(image)
    cyan, white, muted = '#3fa9ff', '#e9f4ff', '#95aabd'
    draw.ellipse((7, 7, 232, 232), outline=cyan, width=3)
    def text(label, y, size, color):
        f = font(size)
        left, top, right, bottom = draw.textbbox((0, 0), label, font=f)
        draw.text(((240 - (right-left))/2-left, y-top), label, font=f, fill=color)
    main, base = reading.get('main_supply_volts'), reading.get('roomba_charge_percent')
    text('BATTERY CHECK', 35, 16, cyan)
    text('MAIN', 66, 13, muted)
    text(f'{main:.1f} V' if main is not None else '-- V', 88, 42, white)
    draw.line((48, 143, 192, 143), fill='#243c50', width=1)
    text(f'BASE  {base:.0f}%' if base is not None else 'BASE  --%', 158, 23, white)
    text('AT REQUEST' if main is not None or base is not None else 'NO FRESH READING',
         196, 11, muted)
    return image


class BatteryReadout:
    def __init__(self, path=REQUEST_PATH, wall=time.time):
        self.path, self.wall = Path(path), wall
        self.key, self.image = None, None

    def render(self, underlying, state=None):
        # Collision/error and shutdown retain their existing display priority.
        if state in ('bump', 'obstacle', 'stuck', 'sleep'):
            return underlying
        try:
            with self.path.open() as f:
                raw = f.read(2049)
            data = validate(json.loads(raw), self.wall()) if len(raw) <= 2048 else None
        except (OSError, ValueError, TypeError):
            data = None
        if data is None:
            self.key, self.image = None, None
            return underlying
        key = tuple(sorted(data.items()))
        if key != self.key:
            self.key, self.image = key, render_battery(data)
        return self.image
