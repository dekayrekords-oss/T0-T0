"""Offline receive normalization with explicit clocks and external-fault claims.

No ROS, camera, device, serial, network, service or actuator I/O. Callbacks must
be trusted bounded local readers, not fields supplied by an untrusted message.
Source/header clocks must share an explicitly pinned domain; callback age is
not exposure latency. Fault snapshots/hash pins are claims, not attestation.
A future runtime bridge must implement the real persistent-fault snapshot reader
and preserve all existing consumed requests; this module never reads/writes them.
Even accepted pairs retain STOP and no geometry/coverage/navigation authority.
"""
import json
import threading

from kinect_depth_evidence import finite, MAX_BYTES, MAX_AGE_S
from kinect_factory_evidence import _keys, _pairs, _constant, _stamp, MAX_JSON_BYTES
from kinect_frame_pairing import FramePairer, IMAGE_KEYS, _ns
from kinect_metric_projection import sha
from kinect_replay_ledger import MAX_STAMP_NS

RAW_IMAGE_KEYS = IMAGE_KEYS - {'receipt_age_s', 'source_age_s'}
FAULT_SCHEMA = 'toto-receive-fault-snapshot-v1'
FAULT_KEYS = frozenset(('schema','boot','fault_file_sha256','fault_active',
                        'sampled_at_monotonic','monotonic_domain'))
CLOCK_KEYS = frozenset(('monotonic_s','source_clock_ns','clock_domain',
                        'monotonic_domain','boot'))
MAX_CLOCK_SKEW_S = .05


class ReceiveAdapter:
    """One pinned stream; no age overrides, reset, replay retry or cached pair.

    Clocks and snapshot callbacks are sampled during intake under one lock. The
    pairer shares the same monotonic monitor, including during parsing/commit.
    A changed/missing/stale/active fault, clock or dependency failure latches
    this adapter and discards pending evidence. Reconstructing this object does
    not clear a real fault: the external reader must faithfully preserve it.
    """
    def __init__(self, *, expected, ledger, clock_sample,
                 persistent_fault_snapshot, expected_fault_sha256,
                 expected_clock_domain, expected_monotonic_domain, backend='python'):
        if (not callable(clock_sample) or not callable(persistent_fault_snapshot) or
                not sha(expected_fault_sha256) or type(expected_clock_domain) is not str or
                any(type(domain) is not str or not 1 <= len(domain) <= 64 or
                    any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in domain)
                    for domain in (expected_clock_domain,expected_monotonic_domain))):
            raise ValueError('Explicit trusted callbacks, fault hash and clock domain required')
        self._clock_sample, self._fault_reader = clock_sample, persistent_fault_snapshot
        self._fault_hash, self._domain = expected_fault_sha256, expected_clock_domain
        self._monotonic_domain = expected_monotonic_domain
        self._lock, self._last_sample, self._fault = threading.RLock(), None, None
        self._origin_sample = None
        self._pairer = FramePairer(expected=expected, ledger=ledger, backend=backend,
                                  clock=self._monotonic)
        self._boot = dict(expected)['boot']

    def _sample(self):
        value = self._clock_sample()
        if not _keys(value, CLOCK_KEYS):
            raise ValueError('Explicit clock sample missing')
        value = dict(value)
        mono, source = value['monotonic_s'], value['source_clock_ns']
        if (not finite(mono) or not 0 <= mono <= 1e15 or type(source) is not int or
                not 0 < source <= MAX_STAMP_NS or type(value['clock_domain']) is not str or
                value['clock_domain'] != self._domain or
                type(value['monotonic_domain']) is not str or
                value['monotonic_domain'] != self._monotonic_domain or
                type(value['boot']) is not str or value['boot'] != self._boot):
            raise ValueError('Clock sample malformed or domain mismatched')
        if self._last_sample is not None:
            previous = self._last_sample
            dm, ds = mono-previous['monotonic_s'], source-previous['source_clock_ns']
            if dm < 0 or ds < 0 or abs(ds/1e9-dm) > MAX_CLOCK_SKEW_S:
                raise ValueError('Clock regression or source/monotonic discontinuity')
        if self._origin_sample is None:
            self._origin_sample = dict(value)
        origin = self._origin_sample
        dm = mono-origin['monotonic_s']
        ds = (source-origin['source_clock_ns'])/1e9
        if abs(ds-dm) > MAX_CLOCK_SKEW_S:
            raise ValueError('Cumulative source/monotonic clock drift exceeded bound')
        self._last_sample = value
        return value

    def _monotonic(self):
        return self._sample()['monotonic_s']

    def _gate(self):
        snapshot = self._fault_reader()
        if not _keys(snapshot, FAULT_KEYS):
            raise ValueError('Persistent fault snapshot unavailable or malformed')
        snapshot = dict(snapshot)
        current = self._sample()
        sampled = snapshot['sampled_at_monotonic']
        if (snapshot['schema'] != FAULT_SCHEMA or snapshot['boot'] != self._boot or
                type(snapshot['boot']) is not str or not sha(snapshot['fault_file_sha256']) or
                snapshot['fault_file_sha256'] != self._fault_hash or
                type(snapshot['monotonic_domain']) is not str or
                snapshot['monotonic_domain'] != self._monotonic_domain or
                snapshot['fault_active'] is not False or not finite(sampled) or
                not 0 <= current['monotonic_s']-sampled <= MAX_AGE_S):
            raise ValueError('Persistent fault active, changed, mismatched or stale')
        return current

    def _fail(self, reason):
        self._fault = reason
        out = self._pairer.disconnect()
        out.update(status='fault', reason=reason, fault_latched=True, pair_valid=False, pair=None)
        return out

    def _latched(self):
        if self._fault is not None:
            return self._fail(self._fault)
        return None

    def _ages(self, received, current, stamp):
        if not _stamp(stamp):
            raise ValueError('Exact positive header stamp required')
        receipt = current['monotonic_s']-received['monotonic_s']
        source = self._source_age(current,stamp)
        if not finite(receipt) or not 0 <= receipt <= MAX_AGE_S or not 0 <= source <= MAX_AGE_S:
            raise ValueError('Header source age future/stale or receipt processing stale')
        return receipt, source

    def _source_age(self, current, stamp):
        origin = self._origin_sample
        drift = ((current['monotonic_s']-origin['monotonic_s'])-
                 (current['source_clock_ns']-origin['source_clock_ns'])/1e9)
        # A slow source clock cannot make an old header younger than the initial
        # aligned-clock estimate; positive source drift already overestimates age.
        header_age = (current['source_clock_ns']-_ns(stamp))/1e9
        if header_age < 0:
            raise ValueError('Header is newer than the trusted source clock')
        return header_age+max(0.,drift)

    def _finish(self, out):
        if out['fault_latched']:
            return self._fail('Pairer fault: '+out['reason'])
        current = self._gate()  # Recheck after parse, pixel validation and commit.
        if not out['pair_valid']:
            return out
        pair = out['pair']
        elapsed = current['monotonic_s']-pair['paired_at_monotonic']
        source = self._source_age(current,pair['image']['stamp'])
        if not finite(elapsed) or elapsed < 0 or not 0 <= source <= MAX_AGE_S:
            return self._fail('Accepted pair became stale or clocks inconsistent')
        # Result is detached and not cached. Include reader/adapter latency, and
        # conservatively retain the larger age when source clock drifts forward.
        ages = (pair['image']['receipt_age_s']+elapsed,
                max(pair['image']['source_age_s']+elapsed,source),
                pair['metadata_receipt_age_s']+elapsed,
                max(pair['metadata_source_age_s']+elapsed,source))
        if any(not finite(age) or not 0 <= age <= MAX_AGE_S for age in ages):
            return self._fail('Accepted pair expired during post-commit fault read')
        pair['image'].update(receipt_age_s=ages[0],source_age_s=ages[1])
        pair.update(metadata_receipt_age_s=ages[2],metadata_source_age_s=ages[3],
                    paired_at_monotonic=current['monotonic_s'])
        return out

    def accept_image(self, raw_image_dict):
        with self._lock:
            try:
                latched = self._latched()
                if latched: return latched
                received = self._sample();self._gate()
                if not _keys(raw_image_dict, RAW_IMAGE_KEYS):
                    return self._fail('Raw Image keys invalid; caller ages are forbidden')
                raw = dict(raw_image_dict)
                if (not _stamp(raw['stamp']) or type(raw['data']) not in (bytes,bytearray) or
                        not 1 <= len(raw['data']) <= MAX_BYTES):
                    return self._fail('Raw Image stamp/buffer outside bounded contract')
                raw['stamp'] = dict(raw['stamp'])
                raw['data'] = (raw['data'] if type(raw['data']) is bytes else
                               bytes(memoryview(raw['data'])[:MAX_BYTES+1]))
                current = self._sample()
                receipt, source = self._ages(received,current,raw['stamp'])
                raw.update(receipt_age_s=receipt,source_age_s=source)
                return self._finish(self._pairer.push_image(raw,
                    ages_at_monotonic_s=current['monotonic_s']))
            except Exception:
                return self._fail('Image clock/fault/normalization dependency failed')

    def accept_factory(self, raw_json):
        with self._lock:
            try:
                latched = self._latched()
                if latched: return latched
                received = self._sample();self._gate()
                if type(raw_json) not in (str,bytes,bytearray) or not 1 <= len(raw_json) <= MAX_JSON_BYTES:
                    return self._fail('Factory JSON outside bounded contract')
                raw = (raw_json.encode('utf8') if type(raw_json) is str else
                       bytes(memoryview(raw_json)[:MAX_JSON_BYTES+1]))
                if len(raw) > MAX_JSON_BYTES:
                    return self._fail('Factory UTF8 exceeds bound')
                obj = json.loads(raw.decode('utf8'),object_pairs_hook=_pairs,parse_constant=_constant)
                if type(obj) is not dict or not _stamp(obj.get('stamp')):
                    return self._fail('Factory header stamp unavailable')
                current = self._sample()
                receipt, source = self._ages(received,current,obj['stamp'])
                return self._finish(self._pairer.push_metadata(raw,
                    receipt_age_s=receipt,source_age_s=source,
                    ages_at_monotonic_s=current['monotonic_s']))
            except Exception:
                return self._fail('Factory clock/fault/normalization dependency failed')

    def poll(self):
        with self._lock:
            try:
                latched = self._latched()
                if latched:return latched
                self._sample();self._gate()
                return self._finish(self._pairer.poll())
            except Exception:
                return self._fail('Poll clock or persistent fault dependency failed')

    def disconnect(self):
        with self._lock:
            return self._fail('Receive transport disconnected; no automatic recovery')
