"""Offline, diagnostic-only replay of saved Kinect depth bytes.

This module reports byte/pixel statistics and transitions.  It never labels a
pixel as floor/free/obstacle, creates geometry, or grants motion authority.
"""
from __future__ import annotations

import argparse, hashlib, json, math, os, re, struct
from pathlib import Path

WIDTH, HEIGHT, BYTES = 640, 480, 614400
MAX_MM = 10000
ROI = (160, 320, 480, 480)  # fixed image ROI only

def _sha(data): return hashlib.sha256(data).hexdigest()
def _json(path):
    def pairs(pairs):
        d = {}
        for k, v in pairs:
            if k in d: raise ValueError("duplicate JSON key")
            d[k] = v
        return d
    return json.loads(Path(path).read_text(), object_pairs_hook=pairs,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError("nonfinite")))

def _raw_frame(path, expected_sha=None):
    p = Path(path)
    if not p.is_file() or p.is_symlink() or p.stat().st_size != BYTES:
        raise ValueError("depth member is not an exact regular 640x480 payload")
    b = p.read_bytes()
    actual = _sha(b)
    if expected_sha is not None and (type(expected_sha) is not str or
            re.fullmatch(r"[0-9a-f]{64}", expected_sha) is None or actual != expected_sha):
        raise ValueError("depth member hash mismatch")
    vals = struct.unpack("<%dH" % (WIDTH * HEIGHT), b)
    if any(v > MAX_MM for v in vals): raise ValueError("depth exceeds bounded range")
    return vals, actual

def _stats(vals):
    valid = [v for v in vals if 0 < v < MAX_MM]
    roi = vals[ROI[0]*WIDTH+ROI[2]:]  # replaced below; explicit row loop
    rv = [vals[r*WIDTH+c] for r in range(ROI[0], ROI[1]) for c in range(ROI[2], ROI[3])]
    near = [v for v in rv if 800 <= v <= 1500]
    return dict(valid_pixels=len(valid), unknown_pixels=len(vals)-len(valid),
                minimum_depth_mm=min(valid) if valid else None,
                roi=dict(row0=ROI[0], row1=ROI[1], col0=ROI[2], col1=ROI[3],
                         pixels=len(rv), valid_pixels=sum(0 < v < MAX_MM for v in rv),
                         unknown_pixels=sum(v in (0, MAX_MM) for v in rv),
                         near_800_1500mm_pixels=len(near)))

def load_archive(manifest_path, expected_manifest_sha256, expected_boot, receipt_sha256=None):
    """Return validated historical frame buffers; never a live/navigation sample."""
    root = Path(manifest_path).parent
    if type(expected_boot) is not str or not re.fullmatch(r'[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', expected_boot):
        raise ValueError('expected boot pin')
    mraw = (root / 'manifest.json').read_bytes()
    if _sha(mraw) != expected_manifest_sha256: raise ValueError('manifest hash mismatch')
    if receipt_sha256 is not None and _sha(mraw) != receipt_sha256:
        raise ValueError('receipt digest mismatch')
    m = _json(root / 'manifest.json')
    if m.get('expected_boot') != expected_boot: raise ValueError('boot mismatch')
    result = replay_legacy(root, expected_manifest_sha256)
    result['frames_raw'] = []
    for item in m['frames']:
        data = (root / item['filename']).read_bytes()
        result['frames_raw'].append(data)
    return result

def replay_legacy(directory, expected_manifest_sha256):
    root = Path(directory)
    if not root.is_dir() or root.is_symlink(): raise ValueError("invalid archive directory")
    mpath = root / "manifest.json"
    raw = mpath.read_bytes()
    if type(expected_manifest_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", expected_manifest_sha256) is None or _sha(raw) != expected_manifest_sha256: raise ValueError("manifest hash mismatch")
    m = _json(mpath)
    if (m.get("schema") != "toto-stationary-depth-capture-v1" or
            m.get("completed") is not True or m.get("evidence_kind") != "offline_archive" or
            m.get("captured_frames") != 3 or type(m.get("frames")) is not list or len(m["frames"]) != 3):
        raise ValueError("unsupported legacy stationary archive")
    frames=[]
    for item in m["frames"]:
        md=item.get("metadata", {})
        if set(md) != {'width','height','encoding','step','is_bigendian','frame_id','source_stamp_unix','checked_at_unix','source_age_at_capture_s','receipt_processing_s','byte_count','sha256'}:
            raise ValueError("legacy metadata schema")
        if (md['width'],md['height'],md['encoding'],md['step'],md['is_bigendian'],md['frame_id'],md['byte_count']) != (WIDTH,HEIGHT,'16UC1',1280,False,'kinect_depth_optical_frame',BYTES):
            raise ValueError("legacy depth metadata mismatch")
        vals, digest = _raw_frame(root / item['filename'], md['sha256'])
        frames.append(dict(filename=item['filename'], sha256=digest, **_stats(vals)))
    return dict(mode="legacy_stationary", authority_false=True, current_live_evidence=False,
                motion_authorized=False, geometry_usable=False, frames=frames,
                limitations=["optical-image statistics only", "ROI is image coordinates, not robot coordinates", "unknown pixels are not free", "different-scene comparisons are confounded"])

def compare(a, b):
    va,_=_raw_frame(a); vb,_=_raw_frame(b)
    uu=ur=near=0
    for x,y in zip(va,vb):
        xv, yv = 0 < x < MAX_MM, 0 < y < MAX_MM
        uu += not xv and yv; ur += xv and not yv
        near += (800 <= x <= 1500) != (800 <= y <= 1500)
    return dict(unknown_to_returned=uu, returned_to_unknown=ur, near_band_membership_changes=near,
                authority_false=True, geometry_usable=False,
                limitation="transition counts are not object or floor identification")

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("archive"); ap.add_argument("--manifest-sha256",required=True)
    ap.add_argument("--compare", metavar="OTHER")
    ns=ap.parse_args(); out=replay_legacy(ns.archive,ns.manifest_sha256)
    if ns.compare: out["comparison"]=compare(Path(ns.archive)/"frame-001.depth16",Path(ns.compare)/"frame-001.depth16")
    print(json.dumps(out,sort_keys=True))
if __name__ == '__main__': main()
