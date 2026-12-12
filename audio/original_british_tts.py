"""Inert, local Piper renderer for Toto's original British voice.

This module never plays audio, records a microphone, touches ROS, or uses a
network.  Voice assets are deliberately supplied by the caller and verified
before Piper/ONNX loads them.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import wave

VOICE_ID = 'en_GB-northern_english_male-medium'
PINNED_REVISION = 'c10ece1aade47bb51c153c893d14e5bf8e5b7117'
MODEL_SHA256 = '57a219ae8e638873db7d18893304be5069c42868f392bb95c3ff17f0690d0689'
CONFIG_SHA256 = '69557ed3d974463453e9b0c09dd99a7ed0e52b8b87b64b357dbeeb2540a97d47'
MAX_TEXT = 600
MAX_SECONDS = 30


def _check_text(text):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ValueError('text must be 1-600 characters')
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError('text contains control characters')


def _digest(path, expected):
    # Retain the verified bytes so model/config paths are not reopened after
    # verification. A concurrent file replacement cannot change loaded assets.
    with Path(path).open('rb') as stream:
        data = stream.read(70 * 1024 * 1024 + 1)
    if len(data) > 70 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('Piper artifact checksum mismatch')
    return data


class OriginalBritishTTS:
    sample_rate = 22050

    def __init__(self, model_path):
        model_path = Path(model_path)
        config_path = Path(str(model_path) + '.json')
        if not model_path.is_file() or not config_path.is_file():
            raise FileNotFoundError('Piper model and adjacent .json config are required')
        model_bytes = _digest(model_path, MODEL_SHA256)
        config_bytes = _digest(config_path, CONFIG_SHA256)
        # Heavy dependencies are intentionally imported only after both checks.
        from piper import PiperVoice
        from piper.config import PiperConfig, SynthesisConfig
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        session = ort.InferenceSession(model_bytes, sess_options=options,
                                        providers=['CPUExecutionProvider'])
        self._synthesis_config = SynthesisConfig(length_scale=1.05, volume=0.65,
                                                  normalize_audio=False)
        self.tts = PiperVoice(config=PiperConfig.from_dict(json.loads(config_bytes)),
                             session=session, download_dir=model_path.parent)
        self.sample_rate = int(self.tts.config.sample_rate)

    def synthesize(self, text):
        _check_text(text)
        total = 0
        for chunk in self.tts.synthesize(text, syn_config=self._synthesis_config):
            data = getattr(chunk, 'audio_int16_bytes', chunk)
            if not isinstance(data, (bytes, bytearray, memoryview)) or len(data) % 2:
                raise ValueError('Piper returned malformed PCM16')
            data = bytes(data)
            total += len(data) // 2
            if total > self.sample_rate * MAX_SECONDS:
                raise ValueError('rendered audio exceeds 30 seconds')
            if data:
                yield data


def factory(model_path=None):
    model = model_path or os.environ.get('PIPER_MODEL')
    if not model:
        raise RuntimeError('PIPER_MODEL must point to a local .onnx voice')
    return OriginalBritishTTS(model)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--out', required=True)
    text_source = parser.add_mutually_exclusive_group(required=True)
    text_source.add_argument('--text')
    text_source.add_argument('--text-stdin', action='store_true',
                             help='read bounded text from stdin, not process arguments')
    args = parser.parse_args(argv)
    if args.text_stdin:
        args.text = sys.stdin.read(MAX_TEXT + 1)
    _check_text(args.text)
    output = Path(args.out)
    if output.exists():
        raise FileExistsError('refusing to overwrite existing output')
    tts = factory(args.model)
    pcm = b''.join(tts.synthesize(args.text))
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix='.tts-', dir=output.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            with wave.open(stream, 'wb') as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(tts.sample_rate)
                wav.writeframes(pcm)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp_name, output)
    finally:
        os.unlink(temp_name)


if __name__ == '__main__':
    main()
