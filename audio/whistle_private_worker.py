"""Private Whistle child. Stdout is bounded IPC, not a journal/log sink."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys
import wave

MAX_LINE = 16384


def validate_request(req, root):
    if not isinstance(req, dict) or set(req) != {'id', 'wav'}:
        raise ValueError('invalid request')
    if type(req['id']) is not int or req['id'] <= 0:
        raise ValueError('invalid request id')
    if not isinstance(req['wav'], str) or len(req['wav']) > 4096:
        raise ValueError('invalid WAV path')
    raw = Path(req['wav'])
    if not raw.is_absolute() or raw.is_symlink():
        raise ValueError('invalid WAV')
    path = raw.resolve(strict=True)
    if path.parent != root or not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size > 100096:
        raise ValueError('non-private WAV')
    with wave.open(str(path), 'rb') as wav:
        if ((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000) or
                not 1600 <= wav.getnframes() <= 48000 or
                len(wav.readframes(wav.getnframes())) != wav.getnframes() * 2):
            raise ValueError('invalid bounded WAV')
    return path


def clean_reply(result):
    text = result.get('text') if isinstance(result, dict) else None
    if (not isinstance(text, str) or len(text) > 1500 or
            any((ord(c) < 32 and c not in '\t\r\n') or ord(c) == 127 for c in text)):
        raise ValueError('invalid transcript')
    return text.strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--input-dir', required=True)
    args = parser.parse_args()
    raw_root = Path(args.input_dir)
    if raw_root.is_symlink():
        raise ValueError('private directory required')
    root = raw_root.resolve(strict=True)
    if not root.is_dir() or root.stat().st_mode & 0o077:
        raise ValueError('private directory required')
    os.environ.update(NEEDLE_TELEMETRY='0', DO_NOT_TRACK='1', HF_HUB_OFFLINE='1',
                      NEEDLE3_LIB_PATH='/home/robot/robot-data/cactus/libneedle3.so')
    import needle
    model = needle.Whistle(weights=Path(args.model))
    print(json.dumps({'ready': True}), flush=True)
    while True:
        raw = sys.stdin.buffer.readline(MAX_LINE + 1)
        if not raw:
            break
        if len(raw) > MAX_LINE or not raw.endswith(b'\n'):
            raise ValueError('oversize request')
        req = json.loads(raw.decode('utf8'))
        path = validate_request(req, root)
        text = clean_reply(model.transcribe(str(path)))
        print(json.dumps(dict(id=req['id'], text=text)), flush=True)


if __name__ == '__main__':
    main()
