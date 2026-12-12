"""Small, fail-closed appearance continuity contract for social navigation."""
import math


def same_face_bbox(target, appearance, threshold=.3):
    """Check that an appearance embedding came from the tracked face box."""
    try:
        if isinstance(target, dict): target = tuple(target[k] for k in ('x','y','w','h'))
        if isinstance(appearance, dict): appearance = tuple(appearance['bbox'][k] for k in ('x','y','w','h'))
        if len(target) != 4 or len(appearance) != 4:
            return False
        a = [float(v) for v in target]; b = [float(v) for v in appearance]
        if not all(math.isfinite(v) for v in a+b) or min(a[2],a[3],b[2],b[3]) <= 0:
            return False
        inter = max(0.0, min(a[0]+a[2],b[0]+b[2])-max(a[0],b[0])) * max(0.0, min(a[1]+a[3],b[1]+b[3])-max(a[1],b[1]))
        union = a[2]*a[3] + b[2]*b[3] - inter
        return union > 0 and inter / union >= threshold
    except (KeyError, TypeError, ValueError):
        return False


def validate_appearance(features, now, max_age=.5):
    if not isinstance(features, dict):
        raise ValueError('appearance must be a mapping')
    model_id = features.get('model_id')
    token = features.get('frame_token')
    observed = features.get('observed_at')
    embedding = features.get('embedding')
    if not isinstance(model_id, str) or not 1 <= len(model_id) <= 128:
        raise ValueError('invalid appearance model')
    if not isinstance(token, str) or not 1 <= len(token) <= 128:
        raise ValueError('invalid appearance frame token')
    if type(now) not in (int, float) or not math.isfinite(now):
        raise ValueError('invalid appearance clock')
    if type(observed) not in (int, float) or not math.isfinite(observed) or observed > now or now - observed > max_age:
        raise ValueError('stale appearance')
    if not isinstance(embedding, (list, tuple)) or len(embedding) != 128:
        raise ValueError('appearance embedding must have 128 values')
    if any(type(v) not in (int, float) for v in embedding):
        raise ValueError('appearance embedding values must be numeric')
    vals = [float(v) for v in embedding]
    if not all(math.isfinite(v) for v in vals):
        raise ValueError('appearance embedding must be finite')
    norm = math.sqrt(sum(v * v for v in vals))
    if not math.isfinite(norm) or norm <= 1e-9:
        raise ValueError('appearance embedding must be nonzero')
    return dict(model_id=model_id, embedding=[v / norm for v in vals],
                observed_at=float(observed), frame_token=token)


def same_appearance(expected, actual, threshold=.75, *, now=None, max_age=.5):
    if type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 < threshold <= 1:
        raise ValueError('invalid appearance threshold')
    if now is None:
        now = actual.get('observed_at') if isinstance(actual, dict) else None
    try:
        # The enrolled/initial appearance is a reference and may be older; only
        # the observed sample must satisfy the freshness bound.
        left = validate_appearance(expected, now, max_age=10**9)
        right = validate_appearance(actual, now, max_age=max_age)
    except (ValueError, TypeError, AttributeError):
        return False
    if left['model_id'] != right['model_id']:
        return False
    return sum(a * b for a, b in zip(left['embedding'], right['embedding'])) >= threshold
