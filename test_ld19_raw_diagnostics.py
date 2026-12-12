import unittest
from ld19_raw_diagnostics import CRC8_TABLE, FRAME_LEN, crc8, diagnose, extract_reads, parse_frames


def frame(start=10, end=20, distance=300, intensity=7, timestamp=12):
    b = bytearray(FRAME_LEN); b[0:2] = b"\x54\x2c"
    b[2:4] = (600).to_bytes(2, "little"); b[4:6] = (start * 100).to_bytes(2, "little")
    for i in range(12):
        o = 6 + 3*i; b[o:o+2] = (distance + i).to_bytes(2, "little"); b[o+2] = intensity + i
    b[42:44] = (end * 100).to_bytes(2, "little"); b[44:46] = timestamp.to_bytes(2, "little"); b[46] = crc8(b[:46])
    return bytes(b)


def line(data, fd=9):
    esc = ''.join('\\x%02x' % x for x in data)
    return f'read({fd},"{esc}",{len(data)}) = {len(data)}\n'


class TestLD19(unittest.TestCase):
 def test_crc_table_and_split_reads(self):
    assert CRC8_TABLE[:4] == (0, 0x4D, 0x9A, 0xD7)
    f = frame(); text = line(f[:17]) + line(f[17:])
    assert diagnose(text)["frame_count"] == 1


 def test_bad_crc_recovers_and_fields_endian_intensity(self):
    bad = bytearray(frame()); bad[46] ^= 1
    r = diagnose(line(bad + frame(distance=300, intensity=99)))
    assert r["invalid_crc"] == 1 and r["frame_count"] == 1
    self.assertEqual(r["near_samples"][0]["distance_mm"], 300)
    self.assertEqual(r["near_samples"][0]["intensity"], 99)


 def test_wrap_other_fd_failed_length_and_incomplete(self):
    f = frame(start=350, end=10, distance=100)
    text = line(f, 8) + line(f) + 'read(9,"\\x54",4) = -1\n' + 'read(9,"\\x54",9) = 8\n' + line(b"\x54")
    r = diagnose(text)
    assert r["frame_count"] == 1 and r["incomplete_trailing_bytes"] == 1
    self.assertEqual([round(x["angle_deg"]) for x in r["near_samples"][:2]], [350, 352])
    self.assertEqual(r["near_point_count"], 12)


 def test_string_length_mismatch_excluded(self):
    f = frame(); self.assertEqual(extract_reads(f'read(9,"\\x54",{len(f)}) = {len(f)-1}\n'), b'')

 def test_wrong_verlen_rejected(self):
    b = bytearray(frame()); b[1] = 0x2d; b[46] = crc8(b[:46])
    r = diagnose(line(bytes(b))); self.assertEqual(r["frame_count"], 0)

 def test_streamed_counts_preserve_bounded_samples(self):
    r=parse_frames(frame(distance=30,intensity=99)*100)
    self.assertEqual(r['frame_count'],100)
    self.assertEqual(r['point_count'],1200)
    self.assertEqual(r['near_point_count'],1200)
    self.assertEqual(len(r['near_samples']),30)
    self.assertEqual(r['sectors']['0']['samples'],1200)
    self.assertEqual(r['sectors']['0']['range_mm'],dict(min=30,max=41))

if __name__ == "__main__": unittest.main()
