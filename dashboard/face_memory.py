"""Explicit-consent face embedding registry.

The registry stores embeddings only after an identity has been explicitly
enrolled and consent has been recorded.  It has no camera, model, network, or
audio access; callers provide already-computed vectors and a model version.
"""
import copy
import fcntl
import json
import math
import os
from pathlib import Path
import tempfile


class FaceMemoryUnavailable(RuntimeError):
    pass


class FaceMemoryConflict(RuntimeError):
    pass


def _vector(value):
    if not isinstance(value, (list, tuple)) or len(value) != 128:
        raise ValueError('Embedding must contain 128 values')
    if any(type(x) not in (int, float) for x in value):
        raise ValueError('Embedding values must be numeric')
    vals = list(value)
    if not all(math.isfinite(x) for x in vals):
        raise ValueError('Embedding must be finite')
    norm = math.sqrt(sum(x * x for x in vals))
    if not math.isfinite(norm) or norm <= 1e-9:
        raise ValueError('Embedding must be nonzero')
    return [round(x / norm, 8) for x in vals]


class FaceMemory:
    MAX_IDENTITIES = 32
    MAX_SAMPLES = 5
    MIN_SCORE = 0.55
    MIN_MARGIN = 0.10
    MAX_MODEL_ID = 128
    MAX_STORE_BYTES = 512 * 1024
    MAX_FRAME_AGE = 0.5

    def __init__(self, path, identities):
        self.path = Path(path)
        self.identities = identities
        self._pending = {}

    @staticmethod
    def _validate(data):
        if (not isinstance(data, dict) or set(data) != {'version', 'revision', 'entries'} or
                data['version'] != 1 or type(data['revision']) is not int or
                data['revision'] < 0 or not isinstance(data['entries'], list) or
                len(data['entries']) > 32):
            raise ValueError('Invalid face store')
        ids = set()
        for entry in data['entries']:
            if (not isinstance(entry, dict) or set(entry) != {'identity_id', 'model_id', 'samples'} or
                    not isinstance(entry['identity_id'], str) or entry['identity_id'] in ids or
                not isinstance(entry['model_id'], str) or not 1 <= len(entry['model_id']) <= FaceMemory.MAX_MODEL_ID or
                    not isinstance(entry['samples'], list) or not 1 <= len(entry['samples']) <= 5):
                raise ValueError('Invalid face entry')
            ids.add(entry['identity_id'])
            for sample in entry['samples']:
                _vector(sample)

    def snapshot(self):
        try:
            if not self.path.exists():
                return {'version': 1, 'revision': 0, 'entries': []}
            with self.path.open('rb') as stream:
                raw = stream.read(self.MAX_STORE_BYTES + 1)
            if len(raw) > self.MAX_STORE_BYTES:
                raise ValueError('Store too large')
            data = json.loads(raw)
            self._validate(data)
            return data
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise FaceMemoryUnavailable('Face store unreadable; original preserved') from exc

    def _mutate(self, revision, operation):
        if type(revision) is not int or revision < 0:
            raise ValueError('Invalid revision')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path) + '.lock', os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = self.snapshot()
            if revision != data['revision']:
                raise FaceMemoryConflict('Face records changed; reload before editing')
            operation(data['entries'])
            data['revision'] += 1
            self._validate(data)
            temp = None
            try:
                with tempfile.NamedTemporaryFile('w', encoding='utf8', dir=self.path.parent,
                                                 prefix=self.path.name + '.', suffix='.tmp', delete=False) as stream:
                    temp = stream.name
                    os.chmod(temp, 0o600)
                    json.dump(data, stream, allow_nan=False, separators=(',', ':'))
                    stream.flush(); os.fsync(stream.fileno())
                    if os.fstat(stream.fileno()).st_size > self.MAX_STORE_BYTES:
                        raise ValueError('Face store too large')
                os.replace(temp, self.path); temp = None
            finally:
                if temp is not None:
                    os.unlink(temp)
            return copy.deepcopy(data)

    def _known_identity(self, identity_id):
        profiles = self.identities.snapshot()['profiles']
        if not any(p['id'] == identity_id and p['kind'] == 'person' for p in profiles):
            raise ValueError('Unknown person identity')

    def enroll(self, *, identity_id, embedding, model_id, consent, revision):
        if (consent is not True or not isinstance(model_id, str) or
                not 1 <= len(model_id) <= self.MAX_MODEL_ID):
            raise ValueError('Explicit consent and model id required')
        self._known_identity(identity_id)
        sample = _vector(embedding)
        def add(entries):
            if len(entries) >= self.MAX_IDENTITIES:
                raise ValueError('Face store is full')
            if any(e['identity_id'] == identity_id for e in entries):
                raise ValueError('Face identity already enrolled')
            entries.append({'identity_id': identity_id, 'model_id': model_id, 'samples': [sample]})
        return self._mutate(revision, add)

    def add_sample(self, *, identity_id, embedding, model_id, consent, revision):
        if consent is not True or not isinstance(model_id, str) or not 1 <= len(model_id) <= self.MAX_MODEL_ID:
            raise ValueError('Explicit consent required')
        self._known_identity(identity_id); sample = _vector(embedding)
        def add(entries):
            entry = next((e for e in entries if e['identity_id'] == identity_id), None)
            if entry is None or entry['model_id'] != model_id:
                raise ValueError('Unknown identity or model mismatch')
            if len(entry['samples']) >= self.MAX_SAMPLES:
                raise ValueError('Maximum face samples reached')
            entry['samples'].append(sample)
        return self._mutate(revision, add)

    def forget(self, *, identity_id, revision):
        def remove(entries):
            old = len(entries); entries[:] = [e for e in entries if e['identity_id'] != identity_id]
            if len(entries) == old:
                raise ValueError('Unknown face identity')
        self._pending.pop(identity_id, None)
        return self._mutate(revision, remove)

    def match(self, *, embedding, model_id, frame_token, track_id, observed_at, now):
        """Return an identity only after two distinct, same-model consistent frames."""
        if (not isinstance(model_id, str) or not 1 <= len(model_id) <= self.MAX_MODEL_ID or
                not isinstance(frame_token, str) or not frame_token or
                not isinstance(track_id, str) or not track_id or
                type(now) not in (int, float) or not math.isfinite(now)):
            self._pending.clear()
            return {'status': 'unknown', 'reason': 'invalid_frame'}
        if (type(observed_at) not in (int, float) or not math.isfinite(observed_at) or
                observed_at > now or now - observed_at > self.MAX_FRAME_AGE):
            self._pending.clear()
            return {'status': 'unknown', 'reason': 'invalid_frame'}
        try: sample = _vector(embedding); data = self.snapshot()
        except (ValueError, FaceMemoryUnavailable):
            self._pending.clear()
            return {'status': 'unknown', 'reason': 'unavailable'}
        try:
            ids = {p['id'] for p in self.identities.snapshot()['profiles']}
        except Exception:
            self._pending.clear()
            return {'status': 'unknown', 'reason': 'identity_unavailable'}
        scores = []
        for e in data['entries']:
            if e['identity_id'] not in ids or e['model_id'] != model_id:
                continue
            score = max(sum(a * b for a, b in zip(sample, _vector(s))) for s in e['samples'])
            scores.append((score, e['identity_id']))
        if not scores:
            self._pending.clear()
            return {'status': 'unknown', 'reason': 'no_candidates'}
        scores.sort(reverse=True); best, ident = scores[0]; second = scores[1][0] if len(scores) > 1 else -1.0
        if best < self.MIN_SCORE or best - second < self.MIN_MARGIN:
            self._pending.clear()
            return {'status': 'unknown', 'reason': 'ambiguous'}
        if self._pending and set(self._pending) != {track_id}:
            self._pending.clear()
        old = self._pending.get(track_id)
        if old and (old['model_id'] != model_id or old['identity_id'] != ident or
                    old['token'] == frame_token or observed_at <= old['observed_at'] or
                    observed_at - old['observed_at'] > 1.0):
            self._pending.clear()
            return {'status': 'unknown', 'reason': 'replayed_or_interleaved_frame'}
        if old and best >= old['score'] - .02:
            self._pending.pop(track_id, None)
            return {'status': 'match', 'identity_id': ident, 'score': round(best, 4), 'frames': 2}
        self._pending[track_id] = {'token': frame_token, 'observed_at': observed_at,
                                    'score': best, 'model_id': model_id, 'identity_id': ident}
        return {'status': 'pending', 'identity_id': ident, 'score': round(best, 4), 'frames': 1}
