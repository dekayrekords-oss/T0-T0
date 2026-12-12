"""Pure standard-library Droid Binary motif definitions and renderer."""
from array import array
import math
import sys

RATE_HW = 48000

MOTIFS = {
    'hello': ((620, 760, 0.14, 8), (900, 1120, 0.16, 12), (750, 980, 0.22, 16)),
    'curious': ((440, 560, 0.15, 18), (560, 440, 0.13, 24), (660, 920, 0.22, 20)),
    'happy': ((660, 770, 0.11, 10), (770, 990, 0.11, 12), (990, 840, 0.11, 15), (840, 1180, 0.20, 25)),
    'delighted': ((660, 770, 0.11, 10), (770, 990, 0.11, 12), (990, 840, 0.11, 15), (840, 1180, 0.20, 25)),
    'drive': ((520, 640, 0.10, 8), (640, 780, 0.13, 12)),
    'obstacle': ((620, 460, 0.14, 22), (460, 580, 0.15, 18)),
    'stuck': ((580, 410, 0.16, 30), (420, 310, 0.16, 35), (340, 250, 0.22, 25)),
    'yes': ((540, 720, 0.10, 8), (720, 960, 0.14, 10)),
    'no': ((520, 380, 0.12, 10), (400, 290, 0.16, 12)),
    'listen': ((580, 760, 0.09, 6),),
    'think': ((460, 510, 0.11, 14), (510, 470, 0.11, 14)),
    'battery': ((440, 350, 0.16, 10), (350, 280, 0.16, 8), (280, 210, 0.22, 6)),
    'sleepy': ((360, 300, 0.18, 8), (300, 240, 0.22, 6)),
    'bye': ((520, 420, 0.15, 8), (420, 330, 0.15, 8), (330, 240, 0.22, 6)),
    'cat_chirp': ((780, 1080, 0.09, 32), (1040, 1360, 0.09, 38), (920, 1280, 0.12, 30)),
    'playful': ((640, 880, 0.10, 20), (880, 720, 0.09, 22), (760, 1140, 0.14, 28)),
}

MOTIF_EYE_STATES = {
    name: ('happy' if name in ('delighted', 'playful') else ('curious' if name == 'cat_chirp' else name))
    for name in MOTIFS
}


def render_droid_motif(motif, *, level=0.06, rate=RATE_HW):
    notes = MOTIFS.get(motif, MOTIFS['curious'])
    lvl = max(0.005, min(0.25, float(level)))
    pcm = array('h')

    def add_silence(sec):
        pcm.extend([0] * max(0, int(round(sec * rate))))

    add_silence(0.03)
    for low, high, duration, wobble in notes:
        count = max(1, int(round(duration * rate)))
        phase = 0.0
        for i in range(count):
            t = i / float(rate)
            hz = low + (high - low) * (i / float(count))
            hz += wobble * math.sin(2.0 * math.pi * 8.0 * t)
            phase += 2.0 * math.pi * hz / float(rate)
            env = max(0.0, min(1.0, t / 0.010, (count - 1 - i) / float(rate) / 0.022))
            voice = (0.75 * math.sin(phase) + 0.18 * math.sin(2.0 * phase) + 0.07 * math.sin(3.0 * phase))
            sample = int(round(32767.0 * lvl * env * voice))
            pcm.append(max(-32768, min(32767, sample)))
        add_silence(0.045)
    add_silence(0.04)
    if sys.byteorder != 'little':
        pcm.byteswap()
    return pcm.tobytes()
