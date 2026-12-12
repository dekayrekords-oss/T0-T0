"""Pinned archive geometry regression; synthetic delivery, never live telemetry."""
import copy
from dataclasses import asdict
import hashlib
import json
import sys

from lidar_shadow_mapping import LidarShadowMapper
from live_sensor_shadow_run import read_bounded
from nominal_lidar_geometry import build_nominal_transform
from nominal_navigation_preview import nominal_preview

MAX_BYTES = 2 * 1024 * 1024
ARCHIVE_SHA = 'aa5a4be8f5931492eb9350cd61b5c3ab910f8e716edb7ae8d0dc62e82d9bb9bf'
# Explicit synthetic fixtures, NOT a measured robot footprint or operator goal.
MODEL_GOAL = [.1, 0., 0.]
MODEL_FOOTPRINT = [[-.2, -.2], [.2, -.2], [.2, .2], [-.2, .2]]


class ReplayClock:
    def __init__(self, stamp):
        self.first_stamp = stamp
        self.set_stamp(stamp)

    def set_stamp(self, stamp):
        self.source = stamp + .02
        self.mono = 10. + stamp - self.first_stamp

    def advance(self, seconds):
        self.source += seconds
        self.mono += seconds


def _mapper(clock, session):
    return LidarShadowMapper(clock=lambda: clock.mono,
                             source_clock=lambda: clock.source, session=session)


def _inhibited(preview):
    return (preview['decision'] == 'STOP'
            and preview['actuator_command'] == {'left_m_s': 0., 'right_m_s': 0.}
            and all(preview[k] is False for k in
                    ('motion_authorized', 'navigation_qualified', 'geometry_usable')))


def _fault_cases(records, transform):
    results = {}
    for kind in ('dropout', 'stale', 'repeated_stamp', 'all_unknown', 'wrong_frame'):
        first, second = [r['lidar_mapping_diagnostic']['raw_scan'] for r in records[:2]]
        clock = ReplayClock(first['source_stamp_s'])
        mapper = _mapper(clock, 'fault-' + kind)
        mapper.ingest(first)
        clock.set_stamp(second['source_stamp_s'])
        mapper.ingest(second)
        before = mapper.snapshot(include_grid=True)
        if before['pose_status'] != 'MATCHED_UNQUALIFIED':
            raise ValueError('Fault fixture did not establish matched pose')
        if kind == 'stale':
            clock.advance(.6)
        elif kind == 'dropout':
            mapper.ingest(None)
        elif kind == 'repeated_stamp':
            mapper.ingest(second)
        else:
            bad = copy.deepcopy(second)
            bad['source_stamp_s'] += .1
            clock.set_stamp(bad['source_stamp_s'])
            if kind == 'all_unknown':
                bad['ranges'] = [None] * len(bad['ranges'])
            else:
                bad['frame_id'] = 'wrong'
            mapper.ingest(bad)
        after = mapper.snapshot(include_grid=True)
        preview = nominal_preview(after, transform)
        passed = (after['diagnostic_pose'] is None
                  and after['diagnostic_grid']['cells'] == before['diagnostic_grid']['cells']
                  and preview['nominal_body_pose'] is None and _inhibited(preview))
        results[kind] = dict(passed=passed, status=after['pose_status'],
                             preview_status=preview['status'])
        if not passed:
            raise ValueError('Fault injection failed: ' + kind)
    return results


def replay(path, config):
    raw = read_bounded(path, MAX_BYTES)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != ARCHIVE_SHA:
        raise ValueError('Expected pinned 44-scan archive; hash mismatch')
    raw_lines = raw.splitlines()
    if len(raw_lines) > 100:
        raise ValueError('Archive line bound exceeded')
    lines = [json.loads(line) for line in raw_lines if line.strip()]
    records = [row for row in lines if
               row.get('lidar_mapping_diagnostic', {}).get('raw_scan') is not None]
    artifacts = [row for row in lines if row.get('schema') == 'toto-live-lidar-map-artifact-v1']
    if len(records) != 44 or len(artifacts) != 1:
        raise ValueError('Expected 44 scans and one final map artifact')
    transform = build_nominal_transform(config)
    clock = ReplayClock(records[0]['lidar_mapping_diagnostic']['raw_scan']['source_stamp_s'])
    mapper = _mapper(clock, 'nominal-replay')
    statuses, max_pose_delta, probes = {}, 0., 0
    for record in records:
        diagnostic = record['lidar_mapping_diagnostic']
        scan = diagnostic['raw_scan']
        clock.set_stamp(scan['source_stamp_s'])
        mapper.ingest(scan)
        snapshot = mapper.snapshot(include_grid=True)
        status = snapshot['pose_status']
        statuses[status] = statuses.get(status, 0) + 1
        pose, expected_pose = snapshot['diagnostic_pose'], diagnostic['snapshot']['diagnostic_pose']
        if (pose is None) != (expected_pose is None):
            raise ValueError('Archived/replayed pose availability differs')
        if pose is not None:
            max_pose_delta = max(max_pose_delta,
                                 max(abs(pose[key] - expected_pose[key]) for key in pose))
        preview = nominal_preview(snapshot, transform, model_goal=MODEL_GOAL,
                                  model_footprint=MODEL_FOOTPRINT)
        if not _inhibited(preview):
            raise ValueError('Diagnostic authority/output changed')
        if pose is not None:
            probe = preview['route_probe']
            if (preview['status'] != 'PROVISIONAL_PREVIEW_ONLY' or probe is None
                    or probe['route_found'] or 'unknown' not in probe['reason']):
                raise ValueError('Hit-only route probe did not reject unknown space')
            probes += 1
    final = mapper.snapshot(include_grid=True)
    cells = final['diagnostic_grid']['cells']
    expected = artifacts[0]['mapping']['diagnostic_grid']
    identical = all(final['diagnostic_grid'][key] == expected[key] for key in
                    ('cells', 'width', 'height', 'resolution', 'origin_x', 'origin_y'))
    if (not identical or max_pose_delta > 1e-7
            or statuses != {'ORIGIN_ONLY': 1, 'MATCHED_UNQUALIFIED': 42, 'STALE': 1}):
        raise ValueError('Geometry parity regression: ' + repr((statuses, identical, max_pose_delta)))
    return dict(
        schema='toto-nominal-navigation-replay-v1', archive_sha256=digest,
        archive_kind='offline_archived_not_live_synthetic_20ms_delivery',
        raw_scans=len(records), pose_status_counts=statuses,
        accepted=mapper.accepted, rejected=mapper.rejected,
        final_grid_identical=identical, max_pose_component_delta=max_pose_delta,
        hit_cells=cells.count(100), unknown_cells=cells.count(-1), free_cells=cells.count(0),
        expected_unknown_route_rejections=probes, fault_cases=_fault_cases(records, transform),
        nominal_reference=asdict(transform), model_goal=list(MODEL_GOAL),
        model_footprint=copy.deepcopy(MODEL_FOOTPRINT),
        model_fixture_is_measured_geometry=False, decision='STOP',
        actuator_command={'left_m_s': 0., 'right_m_s': 0.},
        hardware_actuator_connected=False, qualified=False, motion_authorized=False,
        tf_published=False, physical_reference_verified=False,
    )


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: nominal_navigation_replay.py ARCHIVE CONFIG_JSON')
    config = json.loads(read_bounded(sys.argv[2], 4096))
    print(json.dumps(replay(sys.argv[1], config), sort_keys=True, allow_nan=False))
