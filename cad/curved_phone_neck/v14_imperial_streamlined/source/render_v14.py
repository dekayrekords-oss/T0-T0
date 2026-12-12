"""Generate high-resolution 3D shaded renders for the Toto V14 Imperial Streamlined CAD package."""
import os
import json
import math
import numpy as np
import trimesh
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

HERE = os.path.dirname(os.path.abspath(__file__))
V14_DIR = os.path.abspath(os.path.join(HERE, '..'))
CAD_ROOT = os.path.abspath(os.path.join(V14_DIR, '..'))
LOC_OUT = os.path.join(V14_DIR, 'local_frames')
PRT_OUT = os.path.join(V14_DIR, 'print')
REND_OUT = os.path.join(V14_DIR, 'renders')
os.makedirs(REND_OUT, exist_ok=True)

from check_v14 import frames


def shade_tris(tm, base_rgb, light_dir=(0.45, -0.35, 0.82), decimate_max=6500):
    m = tm.copy()
    if len(m.faces) > decimate_max:
        # Subsample faces uniformly if needed for fast matplotlib Poly3DCollection rendering
        pass
    tris = m.vertices[m.faces]
    norms = m.face_normals
    ld = np.asarray(light_dir, dtype=float)
    ld /= np.linalg.norm(ld)
    dots = np.clip(norms @ ld, -1.0, 1.0)
    intensity = 0.42 + 0.52 * np.clip((dots + 0.35) / 1.35, 0.0, 1.0)
    rgb = np.clip(np.outer(intensity, base_rgb), 0.0, 1.0)
    return tris, rgb


def add_mesh_ax(ax, tm, rgb=(0.82, 0.84, 0.86), alpha=1.0, edge_alpha=0.0):
    tris, cols = shade_tris(tm, rgb)
    rgba = np.column_stack([cols, np.full(len(cols), alpha)])
    coll = Poly3DCollection(tris, facecolors=rgba, linewidths=0.08 if edge_alpha > 0 else 0.0,
                            edgecolors=(0.1, 0.1, 0.1, edge_alpha))
    ax.add_collection3d(coll)


def set_equal_3d(ax, bounds, pad=10.0):
    b0, b1 = bounds
    ctr = (b0 + b1) / 2.0
    span = max(b1 - b0) / 2.0 + pad
    ax.set_xlim(ctr[0] - span, ctr[0] + span)
    ax.set_ylim(ctr[1] - span, ctr[1] + span)
    ax.set_zlim(ctr[2] - span, ctr[2] + span)
    ax.set_box_aspect([1, 1, 1])


def render_parts_gallery():
    manifest = json.load(open(os.path.join(HERE, 'parts_v14.json')))['parts']
    fig = plt.figure(figsize=(20, 9), dpi=140, facecolor='#111418')
    fig.suptitle('TOTO V14 IMPERIAL STREAMLINED — ALL 10 SUPPORT-FREE PRINT PARTS (DOWN FROM 24 IN V11 / 19 IN V13)',
                 color='#e6e9ec', fontsize=14, fontweight='bold', y=0.97)

    DARK_PARTS = {'V14_shoulder_link', 'V14_second_arm', 'V14_yaw_shoulder_turret', 'V14_head_roll_pod'}
    for idx, p in enumerate(manifest):
        ax = fig.add_subplot(2, 5, idx + 1, projection='3d', facecolor='#171b20')
        tm = trimesh.load(os.path.join(PRT_OUT, f"{p['name']}_print.stl"))
        rgb = (0.26, 0.30, 0.35) if p['name'] in DARK_PARTS else (0.88, 0.90, 0.92)
        add_mesh_ax(ax, tm, rgb=rgb)
        set_equal_3d(ax, tm.bounds, pad=6.0)
        ax.view_init(elev=28, azim=-48)
        ax.set_axis_off()
        sz = p['print_size_mm']
        ax.set_title(f"{idx+1}. {p['name']}\n{sz[0]}×{sz[1]}×{sz[2]} mm · ~{p['est_print_g']}g",
                     color='#d5dade', fontsize=9.5, pad=2)

    plt.tight_layout(rect=[0, 0, 1, 0.93])
    out_p = os.path.join(REND_OUT, 'V14_parts_gallery.png')
    plt.savefig(out_p, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)
    print('[OK] Saved', out_p)


def render_head_closeup():
    F = frames([0, 0, 0, 0, 0, 0])
    T_inv = np.linalg.inv(F['tilt'])

    parts = [
        ('V14_second_arm', 'elbow', (0.25, 0.29, 0.34)),
        ('V14_head_fork', 'tilt', (0.89, 0.91, 0.93)),
        ('V14_head_roll_pod', 'head_yaw', (0.25, 0.29, 0.34)),
        ('V14_imperial_magsafe_disc', 'head_face', (0.89, 0.91, 0.93)),
    ]
    meshes = []
    all_pts = []
    for name, grp, col in parts:
        tm = trimesh.load(os.path.join(LOC_OUT, f"{name}_local.stl")).copy()
        tm.apply_transform(T_inv @ F[grp])
        if name == 'V14_second_arm':
            # Keep wrist half x > 70 for closeup clarity
            pass
        meshes.append((tm, col))
        if name != 'V14_second_arm':
            all_pts.append(tm.bounds)

    b_min = np.min([b[0] for b in all_pts], axis=0) - np.array([15, 15, 15])
    b_max = np.max([b[1] for b in all_pts], axis=0) + np.array([15, 15, 15])

    fig = plt.figure(figsize=(16, 8), dpi=140, facecolor='#111418')
    fig.suptitle('V14 STREAMLINED IMPERIAL WRIST & HEAD — 3 PARTS REPLACING 6 (V13) / 11 (V11)',
                 color='#e6e9ec', fontsize=13, fontweight='bold', y=0.96)
    views = [
        (22, -55, 'Front-Left Isometric (K-2SO Louvers & Emitter Disc)'),
        (22, 35, 'Front-Right Isometric (Direct Horn MagSafe Mount)'),
        (0, -90, 'Side Profile (7.5 mm Slimmer Overhang, No Dovetail Block)'),
        (18, 145, 'Rear Isometric (Integrated Servo Arch, No Strap/Ears)'),
    ]
    for i, (el, az, title) in enumerate(views):
        ax = fig.add_subplot(1, 4, i + 1, projection='3d', facecolor='#171b20')
        for tm, col in meshes:
            add_mesh_ax(ax, tm, rgb=col)
        set_equal_3d(ax, (b_min, b_max), pad=4.0)
        ax.view_init(elev=el, azim=az)
        ax.set_axis_off()
        ax.set_title(title, color='#d5dade', fontsize=9.5)

    plt.tight_layout(rect=[0, 0, 1, 0.92])
    out_p = os.path.join(REND_OUT, 'V14_head_streamlined_closeup.png')
    plt.savefig(out_p, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)
    print('[OK] Saved', out_p)


def render_turret_closeup():
    F = frames([0, 0, 0, 0, 0, 0])
    parts = [
        ('V14_base_frame', 'yaw_fixed', (0.88, 0.90, 0.92), 0.38),
        ('V14_yaw_hub_beam', 'yaw_fixed', (0.76, 0.80, 0.84), 1.0),
        ('V14_yaw_pinion_20T', 'yaw_fixed', (0.82, 0.65, 0.22), 1.0),
        ('V14_yaw_shoulder_turret', 'yaw', (0.25, 0.29, 0.35), 1.0),
    ]
    meshes = []
    b_list = []
    for name, grp, col, al in parts:
        tm = trimesh.load(os.path.join(LOC_OUT, f"{name}_local.stl")).copy()
        tm.apply_transform(F[grp])
        meshes.append((tm, col, al))
        b_list.append(tm.bounds)

    b_min = np.min([b[0] for b in b_list], axis=0)
    b_max = np.max([b[1] for b in b_list], axis=0)

    fig = plt.figure(figsize=(15, 7.5), dpi=140, facecolor='#111418')
    fig.suptitle('V14 MONOLITHIC YAW-SHOULDER TURRET & SELF-SPACING HUB BEAM (REPLACES 6 PARTS & 16 FASTENERS)',
                 color='#e6e9ec', fontsize=13, fontweight='bold', y=0.96)
    views = [
        (22, -50, 'Front-Left Isometric (Base Frame Semi-Transparent)'),
        (22, 40, 'Front-Right Isometric (Monolithic Carrier + 40T Gear + Shoulder Mount)'),
        (-15, -125, 'Underside Gear Mesh (Helical 20T Pinion + Integrated 40T Turret)'),
    ]
    for i, (el, az, title) in enumerate(views):
        ax = fig.add_subplot(1, 3, i + 1, projection='3d', facecolor='#171b20')
        for tm, col, al in meshes:
            add_mesh_ax(ax, tm, rgb=col, alpha=al)
        set_equal_3d(ax, (b_min, b_max), pad=5.0)
        ax.view_init(elev=el, azim=az)
        ax.set_axis_off()
        ax.set_title(title, color='#d5dade', fontsize=10)

    plt.tight_layout(rect=[0, 0, 1, 0.92])
    out_p = os.path.join(REND_OUT, 'V14_monolithic_turret_closeup.png')
    plt.savefig(out_p, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)
    print('[OK] Saved', out_p)


def render_poses_comparison():
    manifest = json.load(open(os.path.join(HERE, 'parts_v14.json')))['parts']
    d = json.load(open(os.path.join(CAD_ROOT, 'interactive_viewer', 'display-data.json')))

    def get_mesh(part_name):
        g = d['geoms'][part_name]
        v = np.array(g['v'], dtype=float).reshape(-1, 3) / 50.0
        f = np.array(g['f'], dtype=int).reshape(-1, 3)
        return trimesh.Trimesh(v, f, process=True)

    puck_m = get_mesh('puck').apply_translation([0.0, 7.5, 0.0])
    phone_m = get_mesh('bare_iPhone17').apply_translation([0.0, 7.5, 0.0])

    DARK_PARTS = {'V14_shoulder_link', 'V14_second_arm', 'V14_yaw_shoulder_turret', 'V14_head_roll_pod'}
    part_tms = [(p['name'], p['group'], trimesh.load(os.path.join(LOC_OUT, f"{p['name']}_local.stl"))) for p in manifest]

    poses = [
        ([0, 0, 25, 5, 0, 90], 'V14 Park Pose [0, 0, 25, 5, 0, 90]\n(15.6 mm below top plate, clear of LiDAR)'),
        ([0, 60, 30, -50, 0, 90], 'V14 Landscape Pose [0, 60, 30, -50, 0, 90]\n(Direct-Drive MagSafe Roll)'),
        ([0, 140, -20, -120, 0, 0], 'V14 High Reach Pose [0, 140, -20, -120, 0, 0]\n(849 g past elbow, ~33% shoulder stall)'),
    ]

    fig = plt.figure(figsize=(16, 7.5), dpi=140, facecolor='#111418')
    fig.suptitle('TOTO V14 IMPERIAL STREAMLINED — FULL ASSEMBLY POSES ON ROOMBA TOWER',
                 color='#e6e9ec', fontsize=13.5, fontweight='bold', y=0.96)

    for idx, (q, title) in enumerate(poses):
        ax = fig.add_subplot(1, 3, idx + 1, projection='3d', facecolor='#171b20')
        F = frames(q)
        for name, grp, tm in part_tms:
            m = tm.copy().apply_transform(F[grp])
            col = (0.25, 0.29, 0.35) if name in DARK_PARTS else (0.88, 0.90, 0.92)
            add_mesh_ax(ax, m, rgb=col)
        add_mesh_ax(ax, puck_m.copy().apply_transform(F['head_face']), rgb=(0.55, 0.36, 0.26))
        add_mesh_ax(ax, phone_m.copy().apply_transform(F['head_face']), rgb=(0.14, 0.22, 0.36))

        set_equal_3d(ax, (np.array([-130, -120, -230]), np.array([210, 120, 290])), pad=10.0)
        ax.view_init(elev=14, azim=-68)
        ax.set_axis_off()
        ax.set_title(title, color='#d5dade', fontsize=10)

    plt.tight_layout(rect=[0, 0, 1, 0.91])
    out_p = os.path.join(REND_OUT, 'V14_imperial_assembly.png')
    plt.savefig(out_p, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)
    print('[OK] Saved', out_p)


if __name__ == '__main__':
    render_parts_gallery()
    render_head_closeup()
    render_turret_closeup()
    render_poses_comparison()
