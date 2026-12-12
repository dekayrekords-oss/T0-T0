#!/usr/bin/env python3
"""Hardware-free diagnostics for LD19 packets captured from strace."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict

FRAME_LEN = 47
_READ_RE = re.compile(r'read\((\d+),\s*"((?:\\.|[^"\\])*)",\s*(\d+)\)\s*=\s*(-?\d+)')


def _crc_table():
    t = []
    for n in range(256):
        c = n
        for _ in range(8):
            c = ((c << 1) ^ 0x4D) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        t.append(c)
    return tuple(t)


CRC8_TABLE = _crc_table()


def crc8(data: bytes) -> int:
    c = 0
    for b in data:
        c = CRC8_TABLE[c ^ b]
    return c


def _decode_c_string(s: str) -> bytes:
    # strace uses C escapes (notably \\xNN); latin-1 preserves all byte values.
    return bytes(s, "utf-8").decode("unicode_escape").encode("latin1")


def extract_reads(text: str, fd: int = 9) -> bytes:
    """Concatenate successful, complete read buffers for *fd* from strace text."""
    out = bytearray()
    for m in _READ_RE.finditer(text):
        if int(m.group(1)) != fd:
            continue
        returned = int(m.group(4))
        if returned < 0:
            continue
        try:
            data = _decode_c_string(m.group(2))
        except (UnicodeError, ValueError):
            continue
        if len(data) != returned:
            continue
        out.extend(data)
    return bytes(out)


def extract_reads_diagnostics(text: str, fd: int = 9):
    out = bytearray(); stats = {"eligible_reads": 0, "discarded_reads": 0, "malformed_lines": 0}
    lines_seen = 0
    for line in text.splitlines():
        if "read(" not in line:
            continue
        lines_seen += 1
        m = _READ_RE.search(line)
        if not m:
            stats["malformed_lines"] += 1; continue
        if int(m.group(1)) != fd:
            continue
        returned = int(m.group(4))
        if returned < 0:
            stats["discarded_reads"] += 1; continue
        try: data = _decode_c_string(m.group(2))
        except (UnicodeError, ValueError):
            stats["discarded_reads"] += 1; continue
        if len(data) != returned:
            stats["discarded_reads"] += 1; continue
        stats["eligible_reads"] += 1; out.extend(data)
    stats["read_lines"] = lines_seen
    return bytes(out), stats


def parse_frames(raw: bytes, near_m: float = 0.4) -> dict:
    frame_count = point_count = near_count = 0
    near = []
    sectors = defaultdict(lambda: {"samples": 0, "dmin": None, "dmax": None, "imin": None, "imax": None})
    invalid_crc = 0
    i = 0
    while i < len(raw):
        if raw[i] != 0x54 or (i + 1 < len(raw) and raw[i + 1] != 0x2c):
            i += 1
            continue
        if len(raw) - i < FRAME_LEN:
            break
        frame = raw[i:i + FRAME_LEN]
        if crc8(frame[:46]) != frame[46]:
            invalid_crc += 1
            i += 1
            continue
        speed = int.from_bytes(frame[2:4], "little")
        start = int.from_bytes(frame[4:6], "little") / 100.0
        end = int.from_bytes(frame[42:44], "little") / 100.0
        span = (end - start) % 360.0
        for j in range(12):
            off = 6 + j * 3
            distance = int.from_bytes(frame[off:off + 2], "little")
            intensity = frame[off + 2]
            angle = (start + span * j / 11.0) % 360.0
            p = {"angle_deg": angle, "distance_mm": distance, "intensity": intensity}
            point_count += 1
            sector = sectors[int(angle // 30) % 12]
            sector["samples"] += 1
            sector["dmin"] = distance if sector["dmin"] is None else min(sector["dmin"], distance)
            sector["dmax"] = distance if sector["dmax"] is None else max(sector["dmax"], distance)
            sector["imin"] = intensity if sector["imin"] is None else min(sector["imin"], intensity)
            sector["imax"] = intensity if sector["imax"] is None else max(sector["imax"], intensity)
            if distance != 0 and distance < near_m * 1000:
                near_count += 1
                if len(near) < 30:
                    near.append(p)
        frame_count += 1
        i += FRAME_LEN
    sector_summary = {}
    for k in sorted(sectors, key=int):
        s = sectors[k]
        sector_summary[str(k)] = {"samples": s["samples"], "range_mm": {"min": s["dmin"], "max": s["dmax"]},
                                  "intensity": {"min": s["imin"], "max": s["imax"]}}
    return {"frame_count": frame_count, "point_count": point_count, "near_point_count": near_count, "invalid_crc": invalid_crc,
            "near_samples": near, "sectors": sector_summary,
            "incomplete_trailing_bytes": len(raw) - i}


def diagnose(text: str, fd: int = 9, near_m: float = 0.4) -> dict:
    raw, stats = extract_reads_diagnostics(text, fd)
    result = parse_frames(raw, near_m)
    result["raw_bytes"] = len(raw); result["read_diagnostics"] = stats
    return result


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("logfile")
    ap.add_argument("--fd", type=int, default=9)
    ap.add_argument("--near-m", type=float, default=0.4)
    args = ap.parse_args(argv)
    with open(args.logfile, "r", encoding="utf-8", errors="replace") as f:
        result = diagnose(f.read(), args.fd, args.near_m)
    json.dump(result, sys.stdout, separators=(",", ":"), sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
