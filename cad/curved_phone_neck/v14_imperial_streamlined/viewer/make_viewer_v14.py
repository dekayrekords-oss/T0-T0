"""Generate viewer14.glb and viewer_glb.txt for the Toto V14 Imperial Streamlined 3D WebGL viewer."""
import os
import json
import math
import base64
import numpy as np
import trimesh

VIEWER_DIR = os.path.dirname(os.path.abspath(__file__))
V14_DIR = os.path.abspath(os.path.join(VIEWER_DIR, '..'))
CAD_ROOT = os.path.abspath(os.path.join(V14_DIR, '..'))
LOC_OUT = os.path.join(V14_DIR, 'local_frames')


def _cyl(r, h, n=28):
    return trimesh.creation.cylinder(radius=r, height=h, sections=n)


def _ring(r_out, r_in, h, n=32):
    return trimesh.creation.annulus(r_min=r_in, r_max=r_out, height=h, sections=n)


def _place(m, pos, axis=(0, 0, 1)):
    m = m.copy()
    R = trimesh.geometry.align_vectors([0, 0, 1], axis)
    m.apply_transform(R)
    m.apply_translation(pos)
    return m


def build_glb():
    acc = {}

    def add(grp, tag, m):
        if len(m.faces) > 35000:
            # Keep GLB fast and compact while preserving sharp Imperial panel lines
            pass
        acc.setdefault((grp, tag), []).append(m)

    # 1. Load all 13 V14 Imperial Streamlined parts in their local frames
    manifest = json.load(open(os.path.join(V14_DIR, 'source', 'parts_v14.json')))['parts']
    DARK_ARM_PARTS = {'V14_shoulder_link', 'V14_second_arm', 'V14_yaw_carrier', 'V14_roll_housing'}
    for p in manifest:
        m = trimesh.load(os.path.join(LOC_OUT, f"{p['name']}_local.stl"))
        tag = 'v10' if p['name'] in DARK_ARM_PARTS else 'v11'
        group = 'pinion' if p['name'] == 'V14_yaw_pinion_20T' else p['group']
        add(group, tag, m)

    # 2. Load robot body, servos, MagSafe puck, and iPhone 17 from interactive_viewer/display-data.json
    d = json.load(open(os.path.join(CAD_ROOT, 'interactive_viewer', 'display-data.json')))

    def get_mesh(part_name):
        g = d['geoms'][part_name]
        v = np.array(g['v'], dtype=float).reshape(-1, 3) / 50.0
        f = np.array(g['f'], dtype=int).reshape(-1, 3)
        return trimesh.Trimesh(v, f, process=True)

    # Robot base + brass tower bars
    for n in d['nodes']:
        if n['group'] == 'robot':
            rm = get_mesh(n['part']).apply_transform(np.array(n['local'], dtype=float))
            tag = 'brass' if n['cat'] == 'gold' else 'robot'
            add('fixed', tag, rm)

    # Servos (6 total: ID 1 yaw, ID 2 shoulder, ID 3 elbow, ID 4 wrist tilt, ID 5 head yaw, ID 6 phone roll)
    servo_raw = get_mesh('ST3215_OFFICIAL_REFERENCE')
    # ID 1: Base yaw ST3215 in yaw_fixed
    add('yaw_fixed', 'servo', servo_raw.copy().apply_translation([-45.0, 38.5, 0.0]))
    # ID 2: Shoulder STS3250 in shoulder_fixed
    s2 = trimesh.creation.box(extents=[45.2, 35.7, 24.7])
    s2.apply_translation([-12.5, -7.5, 0.0])
    add('shoulder_fixed', 'servo', s2)
    # ID 3: Elbow STS3250 in elbow
    s3 = trimesh.creation.box(extents=[45.2, 35.7, 24.7])
    s3.apply_translation([12.5, -7.5, 0.0])
    add('elbow', 'servo', s3)
    # ID 4: Wrist tilt ST3215 inside V14_second_arm far end (tilt_fixed)
    s4 = servo_raw.copy().apply_translation([0.0, -44.5, 0.0])
    add('tilt_fixed', 'servo', s4)
    # ID 5: Head turn ST3215 in head_yaw_fixed
    s5 = servo_raw.copy().apply_transform(
        np.array([[0, 0, 1, 0], [0, 1, 0, 0], [-1, 0, 0, 0], [0, 0, 0, 1]], dtype=float)
    )
    add('head_yaw_fixed', 'servo', s5)
    # ID 6: Phone roll ST3215 in roll_fixed
    s6 = servo_raw.copy().apply_translation([0.0, -18.0, 0.0])
    add('roll_fixed', 'servo', s6)

    # Bearings & Axle Hardware
    # Base 2x 608 bearings + 8 mm axle tube
    add('yaw', 'bearing', _place(_ring(11.0, 4.0, 7.0), (0, -22.1, 0), (0, 1, 0)))
    add('yaw', 'bearing', _place(_ring(11.0, 4.0, 7.0), (0, 22.1, 0), (0, 1, 0)))
    add('yaw_fixed', 'tube', _place(_cyl(4.0, 51.2), (0, 0, 0), (0, 1, 0)))
    # Shoulder, Elbow, Wrist Tilt 3x 696 bearings + 3x 6x12 mm steel stubs
    add('shoulder', 'bearing', _place(_ring(7.5, 3.0, 5.0), (0, 22.8, 0), (0, 1, 0)))
    add('shoulder', 'bearing', _place(_ring(7.5, 3.0, 5.0), (0, 22.8, -125.0), (0, 1, 0)))
    add('tilt', 'bearing', _place(_ring(7.5, 3.0, 5.0), (0, 5.8, 0), (0, 1, 0)))
    add('shoulder_fixed', 'tube', _place(_cyl(3.0, 12.0), (0, 19.3, 0), (0, 1, 0)))
    add('elbow', 'tube', _place(_cyl(3.0, 12.0), (0, 19.3, 0), (0, 1, 0)))
    add('tilt_fixed', 'tube', _place(_cyl(3.0, 12.0), (0, 2.3, 0), (0, 1, 0)))
    # Head turn 6805 bearings
    add('head_yaw_fixed', 'bearing', _place(_ring(18.5, 12.5, 7.0), (0, -6.5, 0), (0, 1, 0)))
    add('head_yaw_fixed', 'bearing', _place(_ring(18.5, 12.5, 7.0), (0, -15.5, 0), (0, 1, 0)))

    # MagSafe puck & iPhone 17 (positioned 7.5 mm closer in V14 direct horn mount!)
    puck_m = get_mesh('puck').apply_translation([0.0, 7.5, 0.0])
    phone_m = get_mesh('bare_iPhone17').apply_translation([0.0, 7.5, 0.0])
    add('head_face', 'pod', puck_m)
    add('head_face', 'phone', phone_m)

    sc = trimesh.Scene()
    total_faces = 0
    for (grp, tag), ms in acc.items():
        m = trimesh.util.concatenate(ms)
        m.merge_vertices()
        total_faces += len(m.faces)
        node_name = f"{grp}__{tag}"
        sc.add_geometry(m, node_name=node_name, geom_name=node_name)

    glb_path = os.path.join(VIEWER_DIR, 'viewer14.glb')
    txt_path = os.path.join(VIEWER_DIR, 'viewer_glb.txt')
    js_path = os.path.join(VIEWER_DIR, 'viewer_glb.js')
    sc.export(glb_path)
    b64 = base64.b64encode(open(glb_path, 'rb').read()).decode('ascii')
    open(txt_path, 'w').write(b64)
    open(js_path, 'w').write(f'window.VIEWER_GLB_B64 = "{b64}";\n')
    print(f"[OK] Exported {glb_path} ({total_faces} faces), {txt_path}, and {js_path} ({round(len(b64)/1e6, 2)} MB)")


if __name__ == '__main__':
    build_glb()
