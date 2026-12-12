"""Compare the legacy fixed pinion with a 20:40 external gear pair, in mm."""
from pathlib import Path

import numpy as np
import trimesh
from check_v14 import Ry, to_man

parts = Path(__file__).resolve().parents[1] / 'local_frames'


def gear(name):
    return to_man(trimesh.load(parts / f'V14_yaw_{name}_local.stl'))


def check():
    pinion, driven = gear('pinion_20T'), gear('gear_40T')
    # build_v14.py puts the pinion axis parallel to Y through (-45, 0, 0).
    offset = np.eye(4)
    offset[0, 3] = -45.0
    results = []
    for yaw in range(-15, 16):
        wheel = driven.transform(Ry(-yaw)[:3].tolist())
        motion = offset @ Ry(2 * yaw) @ np.linalg.inv(offset)
        moving = pinion.transform(motion[:3].tolist())
        results.append((yaw, (pinion ^ wheel).volume(), (moving ^ wheel).volume()))
    return results


if __name__ == '__main__':
    print('yaw_deg,fixed_pinion_mm3,coupled_pinion_mm3')
    for angle, fixed, coupled in check():
        print(f'{angle},{fixed:.6f},{coupled:.6f}')
