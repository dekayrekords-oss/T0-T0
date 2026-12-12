"""Inspect archived raw lidar bearings, fit a panel, or compare diagnostic repeats.

Reads bounded JSON only. Prints results, never writes a runtime transform.
"""
import argparse
import json
import math
import sys

from lidar_alignment import SCHEMA, digest, estimate_alignment, finite, wrap
from lidar_alignment_capture import SCHEMA as CAPTURE_SCHEMA
from live_sensor_shadow_run import read_bounded


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError('Duplicate JSON key')
        out[key] = value
    return out


def read_json(path, limit):
    def invalid(value):
        raise ValueError('Nonfinite JSON constant: '+value)
    return json.loads(read_bounded(path, limit), object_pairs_hook=unique_object,
                      parse_constant=invalid)


def capture_records(capture):
    if (type(capture) is not dict or capture.get('schema') != CAPTURE_SCHEMA
            or capture.get('status') != 'CAPTURED_UNQUALIFIED'
            or capture.get('motion_authorized') is not False
            or capture.get('tf_published') is not False
            or capture.get('geometry_qualified') is not False
            or capture.get('source_binding_verified') is not False
            or type(capture.get('records')) is not list
            or not 8 <= len(capture['records']) <= 40
            or capture.get('records_sha256') != digest(capture['records'])):
        raise ValueError('Invalid/incomplete capture envelope or records digest')
    return capture['records']


def inspect_capture(capture):
    records = capture_records(capture)
    # Summary only: no line identification, body direction or yaw inference.
    rows = []
    for rec in records:
        scan = rec['scan']
        ranges = scan['ranges']
        if (type(ranges) is not list or not 50 <= len(ranges) <= 10000
                or scan.get('frame_id') != 'ld19'
                or not finite(scan['angle_min']) or not finite(scan['angle_increment'])
                or not 0 < scan['angle_increment'] <= .15):
            raise ValueError('Invalid scan for inspection')
        bins = [[] for _ in range(24)]
        for index, distance in enumerate(ranges):
            if finite(distance) and .05 <= distance <= 20:
                angle = wrap(scan['angle_min']+index*scan['angle_increment'])
                slot = min(23, int((angle+math.pi)/(2*math.pi)*24))
                bins[slot].append(distance)
        rows.append(bins)
    sectors = []
    for slot in range(24):
        values = sorted(value for row in rows for value in row[slot])
        sectors.append(dict(raw_center_deg=-172.5+15*slot, valid_return_count=len(values),
            median_range_m=values[len(values)//2] if values else None,
            min_range_m=values[0] if values else None))
    return dict(status='RAW_LIDAR_INSPECTION_ONLY', sectors=sectors,
        source_sha256=digest(records), physical_target_identified=False,
        geometry_qualified=False, motion_authorized=False, tf_published=False)


def compare_repeats(first_capture, second_capture, selection, reference):
    # Recompute both fits from digest-checked archives and ONE shared selection /
    # reference, never trust caller-supplied fitted yaw or report frame metadata.
    # Archive integrity still does not authenticate a physical sensor/source.
    first = estimate_alignment(capture_records(first_capture), selection, reference)
    second = estimate_alignment(capture_records(second_capture), selection, reference)
    for report in (first, second):
        if (type(report) is not dict or report.get('schema') != SCHEMA
                or report.get('status') != 'DIAGNOSTIC_ONLY'
                or report.get('qualified') is not False
                or report.get('motion_authorized') is not False
                or report.get('tf_published') is not False
                or not finite(report.get('yaw_candidate_rad'))
                or not 8 <= len(report.get('frames', [])) <= 40):
            raise ValueError('Two successful diagnostic reports required')
    if first.get('source_sha256') == second.get('source_sha256'):
        raise ValueError('Same source is not an independent repeat')
    if first.get('reference_sha256') != second.get('reference_sha256'):
        raise ValueError('Repeat comparison requires the same declared physical-reference contract')
    a = [f['source_stamp_s'] for f in first['frames']]
    b = [f['source_stamp_s'] for f in second['frames']]
    if not all(finite(v) for v in a+b) or min(b) <= max(a):
        raise ValueError('Repeat sources overlap or are not chronologically ordered')
    delta = abs(wrap(second['yaw_candidate_rad']-first['yaw_candidate_rad']))
    return dict(status='REPEAT_CONSISTENT_DIAGNOSTIC_ONLY' if delta <= math.radians(1.5)
                else 'REPEAT_INCONSISTENT', difference_rad=delta, difference_deg=math.degrees(delta),
        source_sha256=[first['source_sha256'], second['source_sha256']],
        physical_reposition_verified=False, qualified=False, navigation_qualified=False,
        motion_authorized=False, tf_published=False,
        note='Consistency does not establish target identity, physical reference or calibrated uncertainty')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    inspect = commands.add_parser('inspect')
    inspect.add_argument('capture')
    fit = commands.add_parser('fit')
    fit.add_argument('capture')
    fit.add_argument('selection')
    fit.add_argument('reference')
    compare = commands.add_parser('compare')
    compare.add_argument('first')
    compare.add_argument('second')
    compare.add_argument('selection')
    compare.add_argument('reference')
    args = parser.parse_args(argv)
    try:
        if args.command == 'inspect':
            report = inspect_capture(read_json(args.capture, 8*1024*1024))
        elif args.command == 'fit':
            report = estimate_alignment(capture_records(read_json(args.capture, 8*1024*1024)),
                read_json(args.selection, 4096), read_json(args.reference, 4096))
        else:
            report = compare_repeats(read_json(args.first, 8*1024*1024),
                read_json(args.second, 8*1024*1024), read_json(args.selection, 4096),
                read_json(args.reference, 4096))
        print(json.dumps(report, allow_nan=False, separators=(',', ':')))
        return 2 if report['status'] in ('REJECTED', 'REPEAT_INCONSISTENT') else 0
    except (ValueError, TypeError, KeyError, OverflowError, OSError, RecursionError) as exc:
        print(json.dumps(dict(status='REJECTED', error=str(exc)[:180],
            motion_authorized=False, qualified=False, tf_published=False)))
        return 2


if __name__ == '__main__':
    sys.exit(main())
