"""Bounded, STOP-only Image/factory-claim pairing; no ROS or hardware I/O.

Exact stamps and durable replay state check consistency, NOT authentic origin.
The receive adapter must supply trusted ages. Source age is callback-header age,
not verified exposure time. A future runtime adapter must also honor external
persistent faults; the local fault latch here has no reset API. No calibration,
coverage, localization, physical geofence or motion authority is established.
"""
import json
import threading
import time

from kinect_depth_evidence import assess_depth, finite, FRAME, MAX_BYTES, MAX_AGE_S
from kinect_factory_evidence import (assess_factory_evidence, _keys, _pairs,
    _constant, _stamp, _serial, PINS, MAX_JSON_BYTES)
from kinect_metric_projection import canonical_uuid, sha
from kinect_replay_ledger import SqliteReplayLedger

IMAGE_KEYS = frozenset(('stamp', 'data', 'width', 'height', 'encoding', 'step',
    'is_bigendian', 'frame_id', 'receipt_age_s', 'source_age_s'))


def _ns(stamp):
    return stamp['sec'] * 1_000_000_000 + stamp['nanosec']


class FramePairer:
    """One pinned stream, <=3 frames per topic, synchronous one-shot output.

    push_image/push_metadata return a detached pair only after durable CAS.
    No accepted pair is retained. poll returns unknown, never the previous pair.
    A downstream consumer must add elapsed monotonic time since paired_at_monotonic
    to the supplied ages; the returned dictionary is not a reusable freshness lease.
    Missing/expired evidence is unknown; malformed/conflicting/replayed input,
    queue overflow, clock, storage or disconnect failures latch local STOP.
    Independent consumers sharing a ledger may compete; exactly one can consume
    a given transition. Storage failure exposes no pair, even if commit outcome
    is uncertain. Ledger rollback/reset is never attempted here.
    """
    def __init__(self, *, expected, ledger, clock=time.monotonic,
                 max_pending=3, backend='python'):
        if (not _keys(expected, PINS) or not _serial(expected['serial']) or
                not canonical_uuid(expected['boot']) or
                not canonical_uuid(expected['session']) or not sha(expected['driver_sha256'])):
            raise ValueError('Explicit canonical source pins required')
        if not isinstance(ledger, SqliteReplayLedger) or ledger.source_pins != expected:
            raise ValueError('Replay ledger must bind exactly the same source')
        if type(max_pending) is not int or not 1 <= max_pending <= 3:
            raise ValueError('Pending queue bound must be 1..3')
        if backend not in ('python', 'numpy') or not callable(clock):
            raise ValueError('Explicit backend and clock required')
        self._expected, self._ledger = dict(expected), ledger
        self._clock, self._limit, self._backend = clock, max_pending, backend
        self._images, self._metadata = {}, {}
        self._lock, self._last_clock, self._fault = threading.RLock(), None, None

    def _result(self, status, reason, **extra):
        return dict(status=status, reason=reason, pair_valid=False, pair=None,
            stop=True, decision='STOP', source_binding_verified=False,
            geometry_usable=False, coverage_qualified=False, navigation_valid=False,
            motion_authorized=False, fault_latched=self._fault is not None,
            pending_images=len(self._images), pending_metadata=len(self._metadata), **extra)

    def _fail(self, reason):
        self._fault = reason
        self._images.clear(); self._metadata.clear()
        return self._result('fault', reason)

    def _now(self):
        now = self._clock()
        if (not finite(now) or not 0 <= now <= 1e15 or
                (self._last_clock is not None and now < self._last_clock)):
            raise ValueError('Clock invalid or reversed')
        self._last_clock = now
        return now

    def _ages(self, item, now):
        elapsed = now - item['received']
        ages = tuple(item[k] + elapsed for k in ('receipt_age_s', 'source_age_s'))
        return ages if all(finite(v) and 0 <= v <= MAX_AGE_S for v in ages) else None

    def _anchored_ages(self, receipt, source, anchor, now):
        # Optional trusted adapter anchor covers latency between its last clock
        # sample and this function's entry. Default preserves direct-call API.
        elapsed = 0
        if anchor is not None:
            if not finite(anchor) or not 0 <= anchor <= now:
                raise ValueError('Age anchor future, reversed or malformed')
            elapsed = now-anchor
        return receipt+elapsed, source+elapsed

    def _expire(self, now):
        removed = 0
        for cache in (self._images, self._metadata):
            for stamp in list(cache):
                if self._ages(cache[stamp], now) is None:
                    del cache[stamp]; removed += 1
        return removed

    def _before(self):
        if self._fault is not None:
            return None, self._result('fault', self._fault)
        now = self._now()
        self._expire(now)
        return now, None

    def poll(self):
        with self._lock:
            try:
                _, fault = self._before()
                return fault or self._result('unknown', 'No new complete pair')
            except Exception:
                return self._fail('Clock or internal state unavailable')

    def disconnect(self):
        with self._lock:
            return self._fail('Receive source disconnected; external recovery required')

    def push_image(self, image, *, ages_at_monotonic_s=None):
        with self._lock:
            try:
                now, fault = self._before()
                if fault: return fault
                if (not _keys(image, IMAGE_KEYS) or not _stamp(image['stamp']) or
                        type(image['data']) not in (bytes, bytearray) or
                        type(image['width']) is not int or image['width'] != 640 or
                        type(image['height']) is not int or image['height'] != 480 or
                        image['encoding'] != '16UC1' or image['frame_id'] != FRAME or
                        type(image['step']) is not int or not 1280 <= image['step'] <= 1536 or
                        image['step'] % 2 or type(image['is_bigendian']) is not bool or
                        len(image['data']) != 480 * image['step'] or len(image['data']) > MAX_BYTES):
                    return self._fail('Malformed Image envelope')
                data = image['data']
                # A producer-owned bytearray can resize between initial validation
                # and snapshot. Bound the view before copying, then recheck shape.
                frozen = data if type(data) is bytes else bytes(memoryview(data)[:MAX_BYTES+1])
                item = dict(image, stamp=dict(image['stamp']), data=frozen, received=now)
                item['receipt_age_s'],item['source_age_s'] = self._anchored_ages(
                    item['receipt_age_s'],item['source_age_s'],ages_at_monotonic_s,now)
                if len(frozen) != 480 * item['step'] or len(frozen) > MAX_BYTES:
                    return self._fail('Image resized during bounded snapshot')
                if self._ages(item, now) is None:
                    return self._result('unknown', 'Image age missing, invalid or stale')
                key = _ns(item['stamp'])
                if key <= self._ledger.read()['stamp_ns'] or key in self._images:
                    return self._fail('Image duplicate, conflicting or already consumed')
                if len(self._images) >= self._limit:
                    return self._fail('Image pending queue overflow')
                self._images[key] = item
                return self._match(key)
            except Exception:
                return self._fail('Image/clock/storage dependency failed')

    def push_metadata(self, raw, *, receipt_age_s, source_age_s, ages_at_monotonic_s=None):
        with self._lock:
            try:
                now, fault = self._before()
                if fault: return fault
                receipt_age_s,source_age_s = self._anchored_ages(
                    receipt_age_s,source_age_s,ages_at_monotonic_s,now)
                ages = dict(receipt_age_s=receipt_age_s, source_age_s=source_age_s, received=now)
                if self._ages(ages, now) is None:
                    return self._result('unknown', 'Metadata age missing, invalid or stale')
                if type(raw) not in (str, bytes, bytearray) or not 1 <= len(raw) <= MAX_JSON_BYTES:
                    return self._fail('Metadata JSON outside bounded envelope')
                raw = (raw.encode('utf8') if type(raw) is str else
                       bytes(memoryview(raw)[:MAX_JSON_BYTES+1]))
                if len(raw) > MAX_JSON_BYTES:
                    return self._fail('Metadata UTF8 exceeds bound')
                obj = json.loads(raw.decode('utf8'), object_pairs_hook=_pairs, parse_constant=_constant)
                if type(obj) is not dict or not _stamp(obj.get('stamp')):
                    return self._fail('Metadata stamp missing or malformed')
                stamp = dict(obj['stamp'])
                prior = self._ledger.read()
                assessed = assess_factory_evidence(raw, expected=self._expected, depth_stamp=stamp,
                    after_sequence=prior['sequence'], receipt_age_s=receipt_age_s,
                    source_age_s=source_age_s, clock=self._now)
                if not assessed['factory_contract_valid']:
                    return self._fail('Factory claims malformed, mismatched, stale or replayed')
                key = _ns(stamp)
                if key <= prior['stamp_ns'] or key in self._metadata:
                    return self._fail('Metadata duplicate, conflicting or already consumed')
                if len(self._metadata) >= self._limit:
                    return self._fail('Metadata pending queue overflow')
                self._metadata[key] = dict(ages, raw=raw, stamp=stamp)
                return self._match(key)
            except Exception:
                return self._fail('Metadata/clock/storage dependency failed')

    def _match(self, key):
        now = self._now()
        self._expire(now)
        if key not in self._images or key not in self._metadata:
            return self._result('unknown', 'Waiting for an exact-stamp counterpart')
        image, meta = self._images.pop(key), self._metadata.pop(key)
        ia, ma = self._ages(image, now), self._ages(meta, now)
        if ia is None or ma is None:
            return self._result('unknown', 'Pair expired before processing')
        prior = self._ledger.read()
        factory = assess_factory_evidence(meta['raw'], expected=self._expected,
            depth_stamp=image['stamp'], after_sequence=prior['sequence'],
            receipt_age_s=ma[0], source_age_s=ma[1], clock=self._now)
        if not factory['factory_contract_valid'] or key <= prior['stamp_ns']:
            return self._fail('Pair failed repeated source/frame/replay validation')
        depth = assess_depth(image['data'], backend=self._backend,
            **{k:image[k] for k in ('width','height','encoding','step','is_bigendian','frame_id')},
            receipt_age_s=ia[0], source_age_s=ia[1])
        if not depth['payload_valid']:
            return self._fail('Depth payload invalid or analyzer unavailable')
        before_commit = self._now()
        if self._ages(image, before_commit) is None or self._ages(meta, before_commit) is None:
            return self._result('unknown', 'Pair expired during processing')
        if not self._ledger.consume(previous_sequence=prior['sequence'],
                                    sequence=factory['sequence'], stamp_ns=key):
            return self._fail('Durable replay CAS lost or replay rejected')
        after_commit = self._now()
        ia, ma = self._ages(image, after_commit), self._ages(meta, after_commit)
        if ia is None or ma is None:
            return self._result('unknown', 'Pair consumed but expired during durable commit')
        # No cached accepted output; subsequent poll never reuses this evidence.
        payload = {k:v for k,v in image.items() if k != 'received'}
        payload.update(receipt_age_s=ia[0], source_age_s=ia[1])
        out = self._result('paired', 'Exact-stamp configured claims consumed durably; STOP only')
        out.update(pair_valid=True, pair=dict(image=payload, factory=factory,
            paired_at_monotonic=after_commit,
            metadata_receipt_age_s=ma[0], metadata_source_age_s=ma[1],
            valid_pixels=depth['valid_pixels'], unknown_pixels=depth['unknown_pixels']))
        return out
