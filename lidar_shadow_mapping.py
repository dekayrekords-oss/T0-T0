"""Bounded lidar-relative SE(2) diagnostics, NEVER a navigation/clearance map.

The first scan defines a coordinate convention, not a measured robot pose.
Later poses are unqualified scan matches to that fixed reference. No wheel
odometry, body transform, TF, sensor boot binding or covariance is fabricated.
Map cells are endpoint HITS or UNKNOWN, including every ray-interior cell.
"""
import hashlib
import math
import re
import time
import numpy as np

MAX_SCANS, MAX_SECONDS, MAX_RAYS = 120, 60., 10000
MAX_POINTS, MAX_ITER = 200, 15
MAX_AGE, MAX_TRANSLATION, MAX_YAW = .5, .5, .15


def _num(value):
    return type(value) in (int, float) and math.isfinite(value)


def transform(points, pose):
    x, y, yaw = pose
    c, s = math.cos(yaw), math.sin(yaw)
    return points @ np.array([[c, s], [-s, c]]) + [x, y]


class LidarShadowMapper:
    def __init__(self, *, clock=time.monotonic, source_clock=time.time,
                 expected_frame='ld19', session='shadow'):
        if (not callable(clock) or not callable(source_clock) or expected_frame != 'ld19'
                or type(session) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', session)):
            raise ValueError('Explicit bounded diagnostic session/frame required')
        self.clock, self.source_clock = clock, source_clock
        self.frame, self.session = expected_frame, session
        self.reference_id = None
        self.frame_id = 'unqualified_lidar_reference/' + session
        self.origin_clock = self.previous_clock = None
        self.last_seen_stamp = self.accepted_time = None
        self.accepted = self.rejected = self.attempts = 0
        self.fault = None
        self.anchor = self.segments = self.normals = None
        self.pose = None
        self.status = 'UNKNOWN'
        self.quality = {}
        self.width = self.height = 240
        self.resolution = .05
        self.origin_x = self.origin_y = -6.
        self.hits = np.zeros((self.height, self.width), dtype=bool)
        self.scans = []  # bounded accepted source stamps, not point-history storage

    def _now(self):
        mono, source = self.clock(), self.source_clock()
        if not (_num(mono) and _num(source) and 0 <= mono <= 1e15 and 0 < source <= 1e15):
            raise ValueError('Clock invalid')
        if self.previous_clock is not None:
            pm, ps = self.previous_clock
            if mono < pm or source < ps:
                raise ValueError('Clock regression')
        if self.origin_clock is None:
            self.origin_clock = mono, source
        om, os = self.origin_clock
        if abs((mono-om)-(source-os)) > .05:
            raise ValueError('Clock discontinuity')
        if mono-om > MAX_SECONDS:
            raise ValueError('Diagnostic session time bound exhausted')
        self.previous_clock = mono, source
        return mono, source

    def _parse(self, spec, now):
        mono, source = now
        if type(spec) is not dict:
            raise ValueError('Scan unavailable')
        if spec.get('frame_id') != self.frame:
            raise ValueError('Source frame changed')
        stamp = spec.get('source_stamp_s')
        duration = spec.get('scan_time')
        if (not _num(stamp) or not 0 < stamp <= source or not _num(duration)
                or not 0 <= duration <= .5):
            raise ValueError('Source timestamp/scan duration invalid')
        if self.last_seen_stamp is not None and stamp <= self.last_seen_stamp:
            raise ValueError('Source timestamp replay/regression')
        # Progression and accepted evidence are separate: a malformed new scan
        # cannot later be replayed with the same timestamp as a repaired frame.
        self.last_seen_stamp = stamp
        age = source-stamp+duration
        if age > MAX_AGE:
            raise ValueError('Scan stale')
        ranges = spec.get('ranges')
        amin, inc = spec.get('angle_min'), spec.get('angle_increment')
        lo, hi = spec.get('range_min'), spec.get('range_max')
        if (type(ranges) is not list or not 50 <= len(ranges) <= MAX_RAYS
                or not all(_num(v) for v in (amin, inc, lo, hi))
                or not -2*math.pi <= amin <= 2*math.pi or not 0 < inc <= .15
                or not 0 <= lo < hi <= 100 or (len(ranges)-1)*inc > 2*math.pi+.1):
            raise ValueError('Scan geometry invalid')
        # Uniform angular sampling, not the first 200 rays; malformed ray types
        # are rejected, but native nonfinite/no-return rays remain UNKNOWN.
        if any(v is not None and type(v) not in (int, float) for v in ranges):
            raise ValueError('Scan ray type invalid')
        indices = np.linspace(0, len(ranges)-1, min(MAX_POINTS, len(ranges))).astype(int)
        valid = [i for i in indices if _num(ranges[i]) and max(lo, .05) < ranges[i] < min(hi, 8.)]
        if len(valid) < 60:
            raise ValueError('Insufficient observed returns')
        angles = amin+np.array(valid)*inc
        if len(set(np.floor((angles % (2*math.pi))/(math.pi/2)).astype(int))) < 3:
            raise ValueError('Insufficient angular coverage')
        r = np.array([ranges[i] for i in valid], dtype=float)
        points = np.column_stack((r*np.cos(angles), r*np.sin(angles)))
        return points, angles, (mono, stamp, duration, age)

    @staticmethod
    def _surface(points, angles):
        delta = np.diff(points, axis=0)
        lengths = np.linalg.norm(delta, axis=1)
        keep = (lengths > .005) & (lengths < .35) & (np.diff(angles) < .055)
        if np.count_nonzero(keep) < 50:
            raise ValueError('Insufficient contiguous reference surface')
        tangent = delta[keep]/lengths[keep, None]
        centers = ((points[:-1]+points[1:])/2)[keep]
        normals = np.column_stack((-tangent[:, 1], tangent[:, 0]))
        return centers, normals

    def _correspondences(self, points, pose):
        moved = transform(points, pose)
        distance2 = np.sum((moved[:, None, :]-self.segments[None, :, :])**2, axis=2)
        index = np.argmin(distance2, axis=1)
        distance = np.sqrt(distance2[np.arange(len(points)), index])
        keep = distance < .28
        if np.count_nonzero(keep) < max(60, .7*len(points)):
            raise ValueError('Insufficient overlap')
        normals = self.normals[index]
        residual = np.sum(normals*(moved-self.segments[index]), axis=1)
        cutoff = max(.012, float(np.quantile(np.abs(residual[keep]), .85)))
        keep &= np.abs(residual) <= cutoff
        if np.count_nonzero(keep) < 50 or len(set(index[keep].tolist())) < .45*len(points):
            raise ValueError('Collapsed or sparse correspondences')
        rotated = moved-np.array(pose[:2])
        jac = np.column_stack((normals[:, 0], normals[:, 1],
            -normals[:, 0]*rotated[:, 1]+normals[:, 1]*rotated[:, 0]))
        scale = max(1., float(np.median(np.linalg.norm(points, axis=1))))
        scaled = jac[keep].copy()
        scaled[:, 2] /= scale
        eigen = np.linalg.eigvalsh(scaled.T@scaled/len(scaled))
        ratio = float(eigen[0]/max(eigen[-1], 1e-12))
        if ratio < .005:
            raise ValueError('Unobservable/degenerate surface geometry')
        return residual[keep], jac[keep], float(np.mean(distance < .28)), ratio, moved

    def _solve(self, points, seed):
        pose = np.array(seed, dtype=float)
        converged = False
        for iteration in range(MAX_ITER):
            residual, jac, overlap, ratio, moved = self._correspondences(points, pose)
            step = np.linalg.lstsq(jac, -residual, rcond=None)[0]
            if not np.all(np.isfinite(step)):
                raise ValueError('Nonfinite match')
            damping = max(1., np.linalg.norm(step[:2])/.06, abs(step[2])/.035)
            step /= damping
            pose += step
            if np.linalg.norm(pose[:2]) > MAX_TRANSLATION or abs(pose[2]) > MAX_YAW:
                raise ValueError('Relative diagnostic displacement bound exceeded')
            if np.linalg.norm(step[:2]) < .0001 and abs(step[2]) < .0001:
                converged = True
                break
        if not converged:
            raise ValueError('Match did not converge within bound')
        residual, jac, overlap, ratio, moved = self._correspondences(points, pose)
        rms = float(np.sqrt(np.mean(residual**2)))
        if rms > .025 or float(np.quantile(np.abs(residual), .95)) > .06:
            raise ValueError('Excessive match residual')
        d2 = np.sum((moved[:,None,:]-self.segments[None,:,:])**2, axis=2)
        index = np.argmin(d2, axis=1)
        distance = np.sqrt(d2[np.arange(len(moved)),index])
        plane_error = np.abs(np.sum(self.normals[index]*(moved-self.segments[index]),axis=1))
        outlier_fraction = float(np.mean((distance >= .28) | (plane_error > .06)))
        # A new nearer return along a reference bearing can be an occluder,
        # not evidence that the sensor moved. Reject substantial scene change.
        bearing = np.arctan2(moved[:,1], moved[:,0])
        reference_bearing = np.arctan2(self.anchor[:,1], self.anchor[:,0])
        gaps = np.abs((bearing[:,None]-reference_bearing[None,:]+math.pi)%(2*math.pi)-math.pi)
        nearest = np.argmin(gaps, axis=1)
        near = np.linalg.norm(moved,axis=1) < np.linalg.norm(self.anchor[nearest],axis=1)-.15
        occlusion_fraction = float(np.mean(near & (gaps[np.arange(len(moved)),nearest] < .04)))
        if outlier_fraction > .15 or occlusion_fraction > .10:
            raise ValueError('Occlusion/outlier scene change exceeds diagnostic bound')
        return pose, dict(residual_rms_m=rms, overlap_fraction=overlap,
            observability_ratio=ratio, iterations=iteration+1,
            outlier_fraction=outlier_fraction, suspected_occlusion_fraction=occlusion_fraction,
            score=rms+.05*(1-overlap)), moved

    def _match(self, points):
        candidates = []
        seeds = [(0,0,0), (.08,0,0), (-.08,0,0), (0,.08,0), (0,-.08,0), (0,0,.06), (0,0,-.06)]
        for seed in seeds:
            try:
                candidates.append(self._solve(points, seed))
            except ValueError:
                pass
        if not candidates:
            raise ValueError('No observable bounded scan match')
        candidates.sort(key=lambda item: item[1]['score'])
        best = candidates[0]
        for alternative in candidates[1:]:
            different = (np.linalg.norm(alternative[0][:2]-best[0][:2]) > .025 or
                         abs(alternative[0][2]-best[0][2]) > .015)
            if different and alternative[1]['score'] <= best[1]['score']+.006:
                raise ValueError('Ambiguous multiple scan-match hypotheses')
        best[1]['tested_seeds'] = len(seeds)
        best[1]['converged_seeds'] = len(candidates)
        return best

    def _merge(self, points):
        cells = np.floor((points-[self.origin_x, self.origin_y])/self.resolution).astype(int)
        valid = (cells[:,0] >= 0) & (cells[:,0] < self.width) & (cells[:,1] >= 0) & (cells[:,1] < self.height)
        self.hits[cells[valid,1], cells[valid,0]] = True

    def ingest(self, spec):
        self.attempts += 1
        self.pose = None  # any rejected update withdraws the previous live pose
        try:
            if self.fault:
                raise ValueError(self.fault)
            if self.attempts > MAX_SCANS:
                raise ValueError('Diagnostic session scan bound exhausted')
            points, angles, timing = self._parse(spec, self._now())
            if self.anchor is None:
                centers, normals = self._surface(points, angles)
                pose, quality, moved = None, {}, points
            else:
                pose, quality, moved = self._match(points)
            mono, source = self._now()
            receipt, stamp, duration, initial_age = timing
            if max(source-stamp+duration, initial_age+mono-receipt) > MAX_AGE:
                raise ValueError('Scan expired during match processing')
            if self.anchor is None:
                self.anchor, self.segments, self.normals = points.copy(), centers, normals
                digest = hashlib.sha256(points.tobytes()).hexdigest()[:16]
                self.reference_id = self.session + ':' + str(stamp) + ':' + digest
                self.status = 'ORIGIN_ONLY'
            else:
                self.pose = dict(x=float(pose[0]), y=float(pose[1]), yaw=float(pose[2]))
                self.status = 'MATCHED_UNQUALIFIED'
            self._merge(moved)
            self.accepted_time, self.quality = timing, quality
            self.accepted += 1
            self.scans.append(stamp)
        except Exception as exc:
            self.rejected += 1
            reason = str(exc) or type(exc).__name__
            self.status, self.quality = 'REJECTED', dict(reason=reason)
            if any(word in reason.lower() for word in ('clock', 'bound exhausted', 'frame changed', 'replay/regression')):
                self.fault = self.fault or reason
        return self.snapshot()

    def snapshot(self, *, include_grid=False):
        age = None
        try:
            mono, source = self._now()
            if self.accepted_time is not None:
                receipt, stamp, duration, initial_age = self.accepted_time
                age = max(source-stamp+duration, initial_age+mono-receipt)
        except Exception as exc:
            self.fault = self.fault or str(exc)
        fresh = not self.fault and age is not None and 0 <= age <= MAX_AGE
        status = 'FAULT' if self.fault else ('STALE' if age is not None and not fresh else self.status)
        live_pose = dict(self.pose) if fresh and self.pose is not None else None
        out = dict(schema='toto-lidar-shadow-map-v2', session=self.session, frame_id=self.frame_id,
            reference_id=self.reference_id, origin_convention='First scan defines local lidar axes; not measured body pose',
            last_seen_source_stamp_s=self.last_seen_stamp,
            accepted_source_stamp_s=None if self.accepted_time is None else self.accepted_time[1],
            transform_direction='current_lidar_coordinates_to_reference_lidar_coordinates',
            diagnostic_pose=live_pose,
            relative_anchor=None if live_pose is None else dict(reference_id=self.reference_id,
                current_scan_stamp_s=self.accepted_time[1], transform_current_lidar_to_reference=live_pose,
                qualified=False),
            pose_status=status, source_age_s=age, accepted_source_age_s=age,
            current_scan_fresh=fresh and self.status in ('ORIGIN_ONLY','MATCHED_UNQUALIFIED'),
            match_quality=dict(self.quality), attempts=self.attempts, accepted=self.accepted,
            rejected=self.rejected, occupied_cells=int(np.count_nonzero(self.hits)),
            fault=self.fault, mapping_qualified=False, localization_qualified=False,
            navigation_qualified=False, motion_authorized=False, geometry_usable=False,
            coverage_qualified=False, source_binding_verified=False,
            limitations=['Endpoint hits only; unknown is not free space',
                        'Lidar-height slice, not full robot swept volume',
                        'Unqualified fixed-reference fit; no covariance, body transform or hardware timing',
                        'Static scene assumption cannot distinguish coordinated scene motion from sensor motion',
                        'Historical accumulated hits do not establish current obstacle occupancy'])
        if include_grid:
            out['diagnostic_grid'] = dict(width=self.width, height=self.height,
                resolution=self.resolution, origin_x=self.origin_x, origin_y=self.origin_y,
                frame_id=self.frame_id, reference_id=self.reference_id,
                cells=np.where(self.hits, 100, -1).ravel().tolist(), free_cells=0,
                evidence_kind='unqualified_historical_endpoint_hits')
        return out
