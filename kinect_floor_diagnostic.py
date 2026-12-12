"""Offline candidate-plane diagnostics from exact stationary depth archives.

No floor identification, body pitch/TF, free space or movement is qualified.
Factory model is historical model-only evidence, not calibrated ray accuracy.
"""
import argparse
import hashlib
import json
import math
import os
import re
import stat
import struct
import uuid
from pathlib import Path

from kinect_depth_evidence import assess_depth, finite, WIDTH, HEIGHT, FRAME, MAX_BYTES, MAX_AGE_S
from kinect_plane_fit import fit_optical_plane
from kinect_stationary_capture import SCHEMA, AUTHORITY


def read_bounded(path, limit):
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('Input must be a bounded regular file')
        with os.fdopen(descriptor, 'rb') as source:
            descriptor = None  # fdopen owns the descriptor from here.
            data = source.read(limit+1)
    finally:
        if descriptor is not None:
            os.close(descriptor)
    if len(data) > limit:
        raise ValueError('Input file exceeds bound')
    return data


def _sha(value):
    return type(value) is str and re.fullmatch('[a-f0-9]{64}', value) is not None


def model_fields(evidence, *, expected_boot, expected_serial):
    model = evidence['factory_model_only']
    if (type(model) is not dict or model.get('schema') != 'toto-kinect-factory-model-only-v1' or
            model.get('serial') != expected_serial or model.get('boot') != expected_boot or
            model.get('driver_hash_kind') != 'configured_pin_only' or
            not _sha(model.get('driver_sha256')) or model.get('image') is not None or
            model.get('stamp') is not None or
            any(model.get(k) is not False for k in ('source_binding_verified', 'geometry_usable',
                'coverage_qualified', 'navigation_valid', 'motion_authorized'))):
        raise ValueError('Historical model identity/type mismatch')
    values = model['model']
    if type(values) is not dict or set(values) != {'kind','reference_distance_mm','reference_pixel_size_mm'}:
        raise ValueError('Factory model fields missing or unknown')
    ref, pix = values['reference_distance_mm'], values['reference_pixel_size_mm']
    if (values['kind'] != 'libfreenect_zero_plane_v1' or not finite(ref) or not finite(pix) or
            not 1 <= ref <= 10000 or not .00001 <= pix <= 100 or not 10 <= ref/(2*pix) <= 10000):
        raise ValueError('Factory model numeric bounds invalid')
    return ref, pix


def _roi(value):
    if (type(value) not in (list, tuple) or len(value) != 4 or
            any(type(v) is not int for v in value)):
        raise ValueError('ROI must be four strict integer pixel coordinates')
    x,y,w,h = value
    if x < 0 or y < 0 or w < 8 or h < 8 or x+w > WIDTH or y+h > HEIGHT:
        raise ValueError('ROI is outside bounded depth image')
    return x,y,w,h


def analyze_archive(manifest_path, model_evidence, *, expected_boot, expected_serial, roi_xywh):
    out = dict(schema='toto-optical-plane-diagnostic-v1', completed=False,
        evidence_kind='offline_candidate_surface_analysis', frames=[],
        floor_identification='unverified; a fitted board/wall is not floor',
        body_pitch_deg=None, body_roll_deg=None, base_from_optical=None,
        optical_accuracy_qualified=False, historical_model_only=True,
        limitations=['Historical factory model does not establish current source/frame binding or accuracy',
                     'A candidate plane is not identified floor or a free-space/coverage certificate',
                     'No body-relative pitch, measured TF, localization or stop/watchdog acceptance',
                     'Captured source ages describe receipt time, not current live freshness'], **AUTHORITY)
    try:
        if (type(expected_boot) is not str or str(uuid.UUID(expected_boot)) != expected_boot or
                type(expected_serial) is not str or not 1 <= len(expected_serial) <= 64):
            raise ValueError('Explicit expected device identity required')
        path = Path(manifest_path)
        manifest = json.loads(read_bounded(path, 65536))
        if (type(manifest) is not dict or manifest.get('schema') != SCHEMA or
                manifest.get('completed') is not True or manifest.get('evidence_kind') != 'offline_archive' or
                manifest.get('expected_boot') != expected_boot or manifest.get('host') != 'toto-orin' or
                any(manifest.get(k) is not False for k in AUTHORITY)):
            raise ValueError('Archive provenance/authority fields invalid')
        records = manifest.get('frames')
        if (type(records) is not list or not 1 <= len(records) <= 3 or
                type(manifest.get('captured_frames')) is not int or manifest['captured_frames'] != len(records)):
            raise ValueError('Archive frame count invalid')
        ref, pix = model_fields(model_evidence, expected_boot=expected_boot, expected_serial=expected_serial)
        x,y,w,h = _roi(roi_xywh)
        stride = max(1, math.ceil(math.sqrt(w*h/2048)))
        previous_stamp = None
        results = []
        for index, record in enumerate(records, 1):
            if type(record) is not dict or record.get('filename') != 'frame-%03d.depth16' % index:
                raise ValueError('Archive filename or order invalid')
            metadata = record['metadata']
            if type(metadata) is not dict:
                raise ValueError('Frame metadata invalid')
            data = read_bounded(path.parent / record['filename'], MAX_BYTES)
            if (not _sha(metadata.get('sha256')) or hashlib.sha256(data).hexdigest() != metadata['sha256'] or
                    type(metadata.get('byte_count')) is not int or metadata['byte_count'] != len(data)):
                raise ValueError('Frame bytes/hash mismatch')
            stamp, checked = metadata.get('source_stamp_unix'), metadata.get('checked_at_unix')
            age, processing = metadata.get('source_age_at_capture_s'), metadata.get('receipt_processing_s')
            if (not finite(stamp) or not 0 < stamp < 2**32 or not finite(checked) or
                    not 0 <= checked-stamp <= MAX_AGE_S or
                    not finite(age) or not 0 <= age <= MAX_AGE_S or
                    not finite(processing) or not 0 <= processing <= age or
                    age + 1e-6 < checked-stamp or
                    (previous_stamp is not None and stamp <= previous_stamp)):
                raise ValueError('Capture freshness/stamp order invalid')
            stats = assess_depth(data, width=metadata['width'], height=metadata['height'],
                encoding=metadata['encoding'], step=metadata['step'], is_bigendian=metadata['is_bigendian'],
                frame_id=metadata['frame_id'], receipt_age_s=processing, source_age_s=age)
            if not stats['payload_valid']:
                raise ValueError('Archived depth payload invalid')
            points, sampled, unknown = [], 0, 0
            endian = '>H' if metadata['is_bigendian'] else '<H'
            for v in range(y,y+h,stride):
                for u in range(x,x+w,stride):
                    sampled += 1
                    zmm = struct.unpack_from(endian, data, v*metadata['step']+u*2)[0]
                    if zmm in (0,10000):
                        unknown += 1
                        continue
                    z = zmm/1000.
                    points.append(((u-320)*2*pix*z/ref, (v-240)*2*pix*z/ref, z))
            if sampled > 4096:
                raise ValueError('Pixel sampling bound exceeded')
            fit = fit_optical_plane(points)
            results.append(dict(frame_index=index, roi_xywh=list(roi_xywh), sample_stride_px=stride,
                sampled_pixels=sampled, unknown_sampled_pixels=unknown, projected_samples=len(points),
                source_stamp_unix=stamp, source_age_at_capture_s=age,
                plane=fit, candidate_surface_distance_from_optical_origin_m=(abs(fit['d']) if fit['plane_fit_valid'] else None)))
            previous_stamp = stamp
        out.update(completed=True, frames=results, roi_xywh=list(roi_xywh),
                   optical_frame=FRAME, model_reference_distance_mm=ref,
                   model_reference_pixel_size_mm=pix)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError, RecursionError, struct.error):
        out.update(completed=False, frames=[], error='Archive, model, ROI or raw frame rejected')
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--model-evidence', required=True)
    parser.add_argument('--expected-boot', required=True)
    parser.add_argument('--expected-serial', required=True)
    parser.add_argument('--roi', nargs=4, type=int, required=True, metavar=('X','Y','W','H'))
    args = parser.parse_args()
    try:
        model = json.loads(read_bounded(args.model_evidence, 131072))
        result = analyze_archive(args.manifest, model, expected_boot=args.expected_boot,
                                 expected_serial=args.expected_serial, roi_xywh=args.roi)
    except (OSError, ValueError, TypeError):
        result = dict(completed=False, error='Model evidence unavailable', **AUTHORITY)
    print(json.dumps(result, allow_nan=False))
    return 0 if result['completed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
