#!/usr/bin/env python3
"""Unit tests for Toto V14 Imperial Streamlined 6-Axis Neck Controller & K-2SO Gesture Engine."""
import unittest

from v14_imperial_neck_controller import (
    CENTER_TICK,
    K2SO_IMPERIAL_MOTIFS,
    V14ImperialNeckController,
    V14_JOINTS,
    V14_PRESET_POSES,
    build_sync_write_goal_packet,
    build_torque_enable_packet,
    clamp_pose,
    interpolate_pose,
    joint_deg_to_ticks,
    reaction_to_v14_trajectory,
)


class TestV14ImperialNeckController(unittest.TestCase):
    def test_joint_specs_and_presets_within_limits(self):
        self.assertEqual(len(V14_JOINTS), 6)
        for name, pose in V14_PRESET_POSES.items():
            self.assertEqual(clamp_pose(pose), pose, f"Preset {name} exceeded limits")

    def test_park_pose_includes_plus_5_wrist_tilt(self):
        park = V14_PRESET_POSES["park"]
        self.assertEqual(park, (0.0, 0.0, 25.0, 5.0, 0.0, 90.0))

    def test_clamp_pose_enforces_v14_bounds(self):
        raw = (-40.0, 200.0, -90.0, 25.0, 90.0, -180.0)
        clamped = clamp_pose(raw)
        self.assertEqual(clamped, (-15.0, 140.0, -25.0, 5.0, 45.0, -90.0))

    def test_base_yaw_2_to_1_helical_gear_ratio_ticks(self):
        # At home (0,0,0,0,0,0), all 6 servos sit at CENTER_TICK (2048)
        self.assertEqual(joint_deg_to_ticks((0, 0, 0, 0, 0, 0)), (2048,) * 6)
        # At base_yaw = +15 deg, sign=-1, gear_ratio=2.0 -> shaft = -30 deg -> 2048 - 341 = 1707 ticks
        ticks = joint_deg_to_ticks((15.0, 0.0, 0.0, 0.0, 0.0, 0.0))
        self.assertEqual(ticks[0], 1707)

    def test_sync_write_packet_framing_and_checksum(self):
        pkt = build_sync_write_goal_packet(V14_PRESET_POSES["park"], move_time_ms=800)
        self.assertEqual(pkt[:2], b"\xFF\xFF")
        self.assertEqual(pkt[2], 0xFE)  # broadcast ID
        self.assertEqual(pkt[4], 0x83)  # INST_SYNC_WRITE
        # 6 servos * 7 bytes + 2 (reg, len) + 2 (inst, checksum) = 46 length byte, total 50 bytes
        self.assertEqual(len(pkt), 50)
        body = pkt[2:-1]
        expected_crc = (~sum(body)) & 0xFF
        self.assertEqual(pkt[-1], expected_crc)

    def test_torque_enable_packet(self):
        pkt = build_torque_enable_packet(1, True)
        self.assertEqual(pkt[:4], b"\xFF\xFF\x01\x04")
        self.assertEqual(len(pkt), 8)

    def test_interpolate_pose_smoothstep(self):
        p0 = V14_PRESET_POSES["park"]
        p1 = V14_PRESET_POSES["landscape"]
        self.assertEqual(interpolate_pose(p0, p1, 0.0), p0)
        self.assertEqual(interpolate_pose(p0, p1, 1.0), p1)
        mid = interpolate_pose(p0, p1, 0.5)
        self.assertAlmostEqual(mid[1], 30.0, places=3)

    def test_k2so_imperial_motifs_and_reaction_bridge(self):
        sent = []
        ctrl = V14ImperialNeckController(serial_write=sent.append)
        for motif_name in K2SO_IMPERIAL_MOTIFS:
            res = ctrl.play_k2so_motif(motif_name)
            self.assertGreaterEqual(len(res), 3)
            self.assertEqual(res[-1]["pose_deg"], V14_PRESET_POSES["landscape"])
        self.assertEqual(len(sent), len(ctrl.history))

        traj = reaction_to_v14_trajectory("curiosity-02")
        self.assertEqual(len(traj), 5)
        for _, pose in traj:
            self.assertEqual(clamp_pose(pose), pose)

    def test_feature_7_tdoa_azimuth_and_aim_head(self):
        from array import array
        import math
        from audio.toto_audio_io import estimate_kinect_4mic_tdoa_azimuth
        # Synthesize 4-channel 16 kHz signal with +2 samples delay on ch0 vs ch3
        rate = 16000
        n = 4000
        ch3 = [int(6000 * math.sin(2 * math.pi * 420 * i / rate) * math.exp(-((i - 1200) / 300.0) ** 2)) for i in range(n)]
        lag = 2
        ch0 = [0] * lag + ch3[:-lag]
        interleaved = array('h')
        for i in range(n):
            interleaved.extend([ch0[i], ch0[i], ch3[i], ch3[i]])
        tdoa = estimate_kinect_4mic_tdoa_azimuth(interleaved.tobytes(), rate=rate)
        self.assertTrue(tdoa["ok"])
        self.assertGreater(tdoa["azimuth_deg"], 8.0)
        ctrl = V14ImperialNeckController()
        rec = ctrl.aim_head_at_azimuth(tdoa["azimuth_deg"])
        self.assertGreater(rec["pose_deg"][4], 5.0)

    def test_feature_9_desk_stand_preset(self):
        ctrl = V14ImperialNeckController()
        rec = ctrl.move_to_preset("desk_stand")
        self.assertEqual(rec["pose_deg"], (0.0, 110.0, -5.0, -90.0, 0.0, 90.0))


if __name__ == "__main__":
    unittest.main()
