"""A short, original, quiet droid greeting. No device access or background loop."""

import argparse
from array import array
import math
import sys
import wave

RATE = 48000
LEVEL = 0.025  # Peak ceiling, about -32 dBFS; never changes the speaker mixer.

# Three phrases: hello, a curious question, and a pleased little flourish.
PHRASES = (
    ((620, 760, .15, 8), (900, 1120, .17, 12), (750, 900, .24, 16)),
    ((440, 660, .22, 20), (820, 760, .13, 35), (650, 1300, .38, 25)),
    ((980, 1100, .10, 10), (1200, 980, .12, 12),
     (850, 1400, .14, 15), (1100, 720, .30, 40)),
)


def render():
    pcm = array('h')

    def silence(seconds):
        pcm.extend([0] * (round(seconds * RATE) * 2))

    silence(.25)
    for phrase in PHRASES:
        for low, high, duration, wobble in phrase:
            count = round(duration * RATE)
            phase = 0.0
            for i in range(count):
                t = i / RATE
                hz = low + (high - low) * i / count
                hz += wobble * math.sin(2 * math.pi * 8 * t)
                phase += 2 * math.pi * hz / RATE
                envelope = max(0, min(1, t / .012, (count - 1 - i) / RATE / .03))
                voice = (.75 * math.sin(phase) + .18 * math.sin(2 * phase)
                         + .07 * math.sin(3 * phase))
                sample = round(32767 * LEVEL * envelope * voice)
                pcm.extend((sample, sample))
            silence(.07)
        silence(.65)
    if sys.byteorder != 'little':
        pcm.byteswap()
    return pcm.tobytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument('--raw', action='store_true', help='Stereo PCM16LE to stdout')
    output.add_argument('--output', help='Generate a WAV preview file')
    args = parser.parse_args()
    pcm = render()
    if args.raw:
        sys.stdout.buffer.write(pcm)
    else:
        with wave.open(args.output, 'wb') as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(RATE)
            wav.writeframes(pcm)


if __name__ == '__main__':
    main()
