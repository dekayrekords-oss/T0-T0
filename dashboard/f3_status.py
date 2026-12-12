"""Bounded file-backed F3 status; stale measurements remain explicitly stale."""
import json
import math
import os
import time
from pathlib import Path


def load(path=None, now=None):
    path = path if path is not None else Path(os.environ.get('TOTO_LOG_DIR', '/logs')) / 'f3-telemetry.json'
    now = time.time() if now is None else now
    try:
        with Path(path).open() as source:
            text = source.read(16385)
        if len(text) > 16384:
            raise ValueError('Oversized telemetry')
        data = json.loads(text)
        age = now-float(data['updated_at'])
        sample = data.get('sample')
        sample_age = now-float(sample['sampled_at']) if sample else None
        if not math.isfinite(age) or (sample_age is not None and not math.isfinite(sample_age)):
            raise ValueError('Invalid timestamp')
        fresh = bool(data.get('connected') is True and 0 <= age < 2 and
                     sample_age is not None and 0 <= sample_age < 2)
        return dict(data, age_s=round(age, 2), sample_age_s=round(sample_age, 2) if sample_age is not None else None,
                    fresh=fresh)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return dict(fresh=False, connected=False, reason='No valid F3 telemetry', sample=None)
