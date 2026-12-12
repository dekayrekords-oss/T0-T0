"""Small procedural companion face: expression only, no body control."""
from PIL import Image, ImageDraw

MOODS = frozenset(('calm', 'curious', 'content', 'delighted', 'uncertain', 'sleepy'))


def eyelid(elapsed):
    # Start the first blink after about three seconds, not seven. A longer
    # closed-eye hold remains legible on the small, 1MHz LCD.
    phase = (max(0, elapsed) + 3) % 7
    if 6.1 <= phase < 6.25:
        return 1 - (phase - 6.1) / .15
    if 6.25 <= phase < 6.8:
        return .08
    if 6.8 <= phase < 7:
        return .08 + .92 * (phase - 6.8) / .2
    return 1


def render_face(mood='calm', thinking=False, elapsed=0):
    if mood not in MOODS:
        mood = 'uncertain'
    image = Image.new('RGB', (240, 240), '#050b16')
    draw = ImageDraw.Draw(image)
    color = '#ffd07d' if mood == 'uncertain' else '#65f4ef'
    draw.ellipse((8, 8, 231, 231), outline='#183b48', width=2)
    openness = eyelid(elapsed)
    height = {'sleepy': 20, 'delighted': 36, 'curious': 52}.get(mood, 44)
    height = max(4, round(height * openness))
    look = (-5 if int(elapsed) % 2 == 0 else 5) if thinking else 0
    for cx in (75 + look, 165 + look):
        draw.rounded_rectangle((cx - 17, 105 - height // 2,
                                cx + 17, 105 + height // 2), radius=min(14, height // 2), fill=color)
    if mood == 'curious':
        draw.line((143, 65, 180, 59), fill=color, width=3)
    elif mood == 'uncertain':
        draw.line((53, 64, 91, 73), fill=color, width=3)
    if mood == 'delighted':
        draw.rounded_rectangle((105, 151, 135, 169), radius=8, fill=color)
    elif mood == 'uncertain':
        draw.line((108, 159, 134, 155), fill=color, width=3)
    elif mood == 'sleepy':
        draw.line((108, 159, 132, 159), fill=color, width=3)
    else:
        draw.arc((98, 138, 142, 166), 5, 175, fill=color, width=3)
    draw.text((109, 193), 'TOTO', fill='#7da6b4')
    return image
