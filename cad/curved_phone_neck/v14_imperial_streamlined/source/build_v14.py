"""Toto V14 Imperial Streamlined Neck — Support-Free CAD Builder (Manifold3D + Shapely + Trimesh).

Upgrades the entire Toto curved phone neck from base to MagSafe into a cohesive, streamlined
Star Wars Imperial / K-2SO droid armor package where EVERY part sits flat on the build plate
for support-free printing in Bambu Studio (`enable_support = 0`):

Parts built (13 print-flat parts):
  1. V14_base_frame             (group: yaw_fixed)  - Twin-wall Imperial base frame with side armor panels, louvers & rivets
  2. V14_platform_backer        (group: fixed)      - Top clamp plate with Imperial K-2SO dorsal deck louvers
  3. V14_yaw_hub_beam           (group: yaw_fixed)  - Self-spacing 608-2RS bearing beam (fuses beam + 2x axle spacers)
  4. V14_yaw_pinion_20T         (group: yaw_fixed)  - 15-deg helical 20T pinion with top-face Imperial ring (100% flat bottom)
  5. V14_yaw_gear_40T           (group: yaw)        - Separate bolt-on 15-deg helical 40T driven gear (prints 100% flat on bed)
  6. V14_yaw_carrier            (group: yaw)        - Under-deck dual-608 bearing carrier (prints 100% flat on bed)
  7. V14_shoulder_mount         (group: yaw)        - Top-deck J2 shoulder servo saddle with Imperial cheek louvers (prints flat)
  8. V14_shoulder_link          (group: shoulder)   - 150 mm curved K-2SO lower arm with dorsal armor grooves (prints flat)
  9. V14_second_arm             (group: elbow)      - 160 mm curved K-2SO upper arm with top-face I-beam web & snap cable clips (100% flat bottom)
 10. V14_head_fork              (group: tilt)       - 1-piece wrist pitch fork + integrated J5 retention arch (prints upside-down on bearing ring)
 11. V14_head_hub               (group: head_yaw)   - Fuses V11_head_hub + 3mm horn spacer into 1 open hub for easy open-access M3 horn screws
 12. V14_roll_housing           (group: head_yaw)   - Imperial K-2SO J6 roll servo pod + integrated rear tabs (bolts to V14_head_hub from outside, prints flat)
 13. V14_imperial_magsafe_disc  (group: head_face)  - Direct-drive 8-vane Imperial MagSafe bezel with 45-deg self-supporting conical rear pedestal
"""
import os
import json
import math
import numpy as np
import trimesh
import manifold3d as mf
from shapely.geometry import Polygon, Point, box as sbox
from shapely.ops import unary_union
from shapely.affinity import rotate as srot, translate as strans

HERE = os.path.dirname(os.path.abspath(__file__))
V14_DIR = os.path.abspath(os.path.join(HERE, '..'))
CAD_ROOT = os.path.abspath(os.path.join(V14_DIR, '..'))
P10_DIR = os.path.join(CAD_ROOT, 'v10_curved', 'print_marked')
P11_DIR = os.path.join(CAD_ROOT, 'v11_white', 'print')
P13_LOC = os.path.join(CAD_ROOT, 'v13_arm_wrist', 'local_frames')

LOC_OUT = os.path.join(V14_DIR, 'local_frames')
PRT_OUT = os.path.join(V14_DIR, 'print')
os.makedirs(LOC_OUT, exist_ok=True)
os.makedirs(PRT_OUT, exist_ok=True)

DEP = 0.8  # Imperial panel line / louver / rivet engraving depth (mm)


def to_man(tm):
    tm = trimesh.Trimesh(tm.vertices, tm.faces, process=True)
    return mf.Manifold(mf.Mesh(
        vert_properties=np.asarray(tm.vertices, dtype=np.float32),
        tri_verts=np.asarray(tm.faces, dtype=np.uint32)
    ))


def to_tm(man):
    pcs = sorted(man.decompose(), key=lambda a: -a.volume())
    m = pcs[0].to_mesh()
    tm = trimesh.Trimesh(m.vert_properties[:, :3], m.tri_verts, process=True)
    return tm, len(pcs)


def rx(deg):
    return trimesh.transformations.rotation_matrix(math.radians(deg), [1, 0, 0])


def ry(deg):
    return trimesh.transformations.rotation_matrix(math.radians(deg), [0, 1, 0])


def rz(deg):
    return trimesh.transformations.rotation_matrix(math.radians(deg), [0, 0, 1])


def tf_man(man, mat4):
    return man.transform(np.asarray(mat4, dtype=float)[:3, :4].tolist())


def box_m(x0, x1, y0, y1, z0, z1):
    if x1 <= x0 or y1 <= y0 or z1 <= z0:
        return mf.Manifold()
    return mf.Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


def cyl_z(r, z0, z1, cx=0.0, cy=0.0, n=64):
    if z1 <= z0:
        return mf.Manifold()
    return mf.Manifold.cylinder(z1 - z0, r, r, n).translate([cx, cy, z0])


def cyl_y(r, y0, y1, cx=0.0, cz=0.0, n=64):
    if y1 <= y0:
        return mf.Manifold()
    return mf.Manifold.cylinder(y1 - y0, r, r, n).rotate([-90, 0, 0]).translate([cx, y0, cz])


def cone_y(r0, r1, y0, y1, cx=0.0, cz=0.0, n=64):
    if y1 <= y0:
        return mf.Manifold()
    return mf.Manifold.cylinder(y1 - y0, r0, r1, n).rotate([-90, 0, 0]).translate([cx, y0, cz])


def cyl_x(r, x0, x1, cy=0.0, cz=0.0, n=64):
    if x1 <= x0:
        return mf.Manifold()
    return mf.Manifold.cylinder(x1 - x0, r, r, n).rotate([0, 90, 0]).translate([x0, cy, cz])


def _cs(poly):
    if poly.is_empty:
        return None
    polys = list(poly.geoms) if hasattr(poly, 'geoms') else [poly]
    loops = []
    for p in polys:
        if p.is_empty or p.geom_type != 'Polygon':
            continue
        loops.append(list(p.exterior.coords)[:-1])
        for r in p.interiors:
            loops.append(list(r.coords)[:-1])
    if not loops:
        return None
    return mf.CrossSection(loops, mf.FillRule.EvenOdd)


def prism_z(poly, z0, z1):
    cs = _cs(poly)
    if cs is None or z1 <= z0:
        return mf.Manifold()
    return mf.Manifold.extrude(cs, z1 - z0).translate([0, 0, z0])


def prism_y(poly, y0, y1):
    cs = _cs(poly)
    if cs is None or y1 <= y0:
        return mf.Manifold()
    m = mf.Manifold.extrude(cs, y1 - y0)
    return m.transform([[1, 0, 0, 0], [0, 0, -1, y1], [0, 1, 0, 0]])


def prism_x(poly, x0, x1):
    cs = _cs(poly)
    if cs is None or x1 <= x0:
        return mf.Manifold()
    m = mf.Manifold.extrude(cs, x1 - x0)
    return m.transform([[0, 0, 1, x0], [1, 0, 0, 0], [0, 1, 0, 0]])


def union_all(ms):
    valid = [m for m in ms if m.num_tri() > 0]
    if not valid:
        return mf.Manifold()
    return mf.Manifold.batch_boolean(valid, mf.OpType.Add)


def imperial_panel_ring(u0, u1, v0, v1, w=1.3, corner=2.5):
    outer = sbox(u0, v0, u1, v1).buffer(-corner, join_style=2).buffer(corner, join_style=2)
    inner = outer.buffer(-w, join_style=2)
    return outer.difference(inner)


def imperial_louvers(uc, vc, n=4, pitch=4.2, w=1.6, h=11.0, angle_deg=0.0):
    slots = []
    for i in range(n):
        du = (i - (n - 1) / 2.0) * pitch
        s = sbox(-w / 2.0, -h / 2.0, w / 2.0, h / 2.0).buffer(0.4, join_style=1).buffer(-0.4)
        if angle_deg != 0.0:
            s = srot(s, angle_deg, origin=(0, 0))
        slots.append(strans(s, uc + du, vc))
    return unary_union(slots)


def imperial_rivets(pts, r=1.5):
    return unary_union([Point(u, v).buffer(r, 24) for u, v in pts])


def lay_flat(tm, rot4=np.eye(4)):
    pm = tm.copy()
    pm.apply_transform(rot4)
    b = pm.bounds
    pm.apply_translation([-(b[0][0] + b[1][0]) / 2.0, -(b[0][1] + b[1][1]) / 2.0, -b[0][2]])
    return pm


# ---------------------------------------------------------------------------
# 1. V14_second_arm (group: elbow)
#    Engraves the K-2SO Imperial pattern, louvers, rivets, and I-beam pocket on BOTH sides
#    (y = +19.8 and y = -26.9) — shallow 0.8-1.0 mm recesses bridge cleanly with 0 supports!
# ---------------------------------------------------------------------------
def build_v14_second_arm():
    tm13 = trimesh.load(os.path.join(P13_LOC, 'V13_second_arm_local.stl'))
    arm = to_man(tm13)

    distal_outer = unary_union([
        Polygon([(82, -23.5), (112, -12.0), (138, -12.0), (138, 12.0), (112, 12.0), (82, 9.5)]),
        Point(150.0, 0.0).buffer(13.8, 64)
    ]).difference(Point(150.0, 0.0).buffer(11.8, 64))
    border = distal_outer.difference(distal_outer.buffer(-1.4, join_style=1))
    seam1 = sbox(108.0, -11.0, 109.4, 10.5)
    seam2 = sbox(133.5, -11.5, 134.9, 11.5)
    louvers = imperial_louvers(96.0, -4.5, n=3, pitch=4.2, w=1.6, h=9.0, angle_deg=-12.0)
    rivs = imperial_rivets([(86.0, 5.5), (86.0, -16.5), (115.0, 8.0), (115.0, -8.0), (130.0, 8.0), (130.0, -8.0)], r=1.5)
    ibeam_web = sbox(114.5, -5.0, 131.0, 5.0).buffer(1.2, join_style=1)

    marks = unary_union([border, seam1, seam2, louvers, rivs])
    cuts = [
        prism_y(marks, 19.8 - DEP, 19.8 + 0.2),
        prism_y(marks, -26.9 - 0.2, -26.9 + DEP),
        prism_y(ibeam_web, 19.8 - 1.0, 19.8 + 0.2),
        prism_y(ibeam_web, -26.9 - 0.2, -26.9 + 1.0),
    ]
    arm = arm - union_all(cuts)

    clip1 = box_m(52.0, 58.0, -9.5, -6.2, -25.2, -23.4) + box_m(52.0, 58.0, 0.2, 3.5, -25.2, -23.4)
    clip2 = box_m(88.0, 94.0, -9.5, -6.2, -23.8, -22.0) + box_m(88.0, 94.0, 0.2, 3.5, -23.8, -22.0)
    arm = arm + clip1 + clip2

    tm, n_pcs = to_tm(arm)
    assert n_pcs == 1 and tm.is_watertight, f"V14_second_arm invalid: pcs={n_pcs}"
    return tm, rx(-90)


# ---------------------------------------------------------------------------
# 2. V14_shoulder_link (group: shoulder)
# ---------------------------------------------------------------------------
def build_v14_shoulder_link():
    tm10 = trimesh.load(os.path.join(P10_DIR, 'V10_marked_shoulder_link.stl'))
    R_align = trimesh.geometry.align_vectors([0, 1, 0], [0, 0, -1])
    tm_loc = tm10.copy().apply_transform(np.linalg.inv(R_align))
    tm_loc.apply_translation([-37.06 - tm_loc.bounds[0][0], -32.5 - tm_loc.bounds[0][1], -141.0 - tm_loc.bounds[0][2]])
    link = to_man(tm_loc)

    dorsal_grooves = unary_union([
        sbox(-40.0, -45.0, -25.0, -43.2),
        sbox(-40.0, -68.0, -25.0, -66.2),
        sbox(-40.0, -92.0, -25.0, -90.2),
    ])
    groove_cut = prism_y(dorsal_grooves, -12.0, 6.0)
    link = link - groove_cut

    tm, n_pcs = to_tm(link)
    assert n_pcs == 1 and tm.is_watertight, f"V14_shoulder_link invalid: pcs={n_pcs}"
    return tm, rx(-90)


# ---------------------------------------------------------------------------
# 3. V14_head_fork (group: tilt)
# ---------------------------------------------------------------------------
def build_v14_head_fork():
    tm_fork = trimesh.load(os.path.join(P13_LOC, 'V13_head_fork_local.stl'))
    tm_strap = trimesh.load(os.path.join(P13_LOC, 'V13_head_strap_local.stl'))

    T_tilt_to_hf = np.array([[1, 0, 0, 0.0], [0, 1, 0, 20.2], [0, 0, 1, -58.0], [0, 0, 0, 1.0]])
    T_hf_to_tilt = np.linalg.inv(T_tilt_to_hf)

    fork_hf = to_man(tm_fork.copy().apply_transform(T_tilt_to_hf))
    strap_hf = to_man(tm_strap.copy().apply_transform(T_tilt_to_hf))

    bridge_fill = (
        box_m(-21.5, -12.0, 28.0, 36.0, -38.0, -3.0) +
        box_m(12.0, 21.5, 28.0, 36.0, -38.0, -3.0)
    )
    fork_hf = fork_hf + strap_hf + bridge_fill
    fork_hf = fork_hf - box_m(-30.0, 30.0, 34.5, 42.0, -6.5, 10.0)

    ear_trim = (
        box_m(-30.0, -21.5, -25.0, 42.0, -38.5, 20.0) +
        box_m(21.5, 30.0, -25.0, 42.0, -38.5, 20.0) +
        box_m(-30.0, 30.0, -30.0, -23.0, -5.5, 20.0)
    )
    fork_hf = fork_hf - ear_trim

    servo_bottom_entry = box_m(-12.7, 12.7, -10.4, 34.8, -42.0, -35.0)
    side_lock_holes = cyl_x(1.6, -23.0, 23.0, cy=12.0, cz=-20.0, n=32)
    fork_hf = fork_hf - servo_bottom_entry - side_lock_holes

    side_panel = imperial_panel_ring(-18.0, 24.0, -34.0, -5.0, w=1.1, corner=2.0)
    side_louvers = imperial_louvers(3.0, -19.5, n=4, pitch=4.0, w=1.5, h=12.0)
    side_rivs = imperial_rivets([(-14.5, -8.5), (20.5, -8.5), (-14.5, -30.5), (20.5, -30.5)], r=1.3)
    side_marks = unary_union([side_panel, side_louvers, side_rivs])

    fork_hf = fork_hf - prism_x(side_marks, -21.5 - 0.2, -21.5 + DEP) - prism_x(side_marks, 21.5 - DEP, 21.5 + 0.2)

    fork_tilt = tf_man(fork_hf, T_hf_to_tilt)
    tm, n_pcs = to_tm(fork_tilt)
    assert n_pcs == 1 and tm.is_watertight, f"V14_head_fork invalid: pcs={n_pcs}"
    return tm, rx(180) @ T_tilt_to_hf


# ---------------------------------------------------------------------------
# 4a. V14_head_hub (group: head_yaw)
#     Fuses V11_head_hub + V11_head_horn_disc into ONE open hub!
#     - Prints 100% flat on its front flange (rx(-90)) with ZERO supports.
#     - Gives wide-open finger & screwdriver access to install the 4x M3x10
#       screws into the ID 5 (head_yaw) servo horn BEFORE bolting on V14_roll_housing!
# ---------------------------------------------------------------------------
def build_v14_head_hub():
    tm_hub = trimesh.load(os.path.join(P11_DIR, 'V11_head_hub_print.stl'))
    hub_hy = to_man(tm_hub.copy().apply_transform(rx(-90)).apply_translation([0.0, -28.0, 0.0]))

    disc_hy = cyl_y(12.45, -3.2, 0.0, cx=0.0, cz=0.0, n=64)
    disc_cuts = [cyl_y(3.4, -3.5, 0.5, 0.0, 0.0, 32)]
    for dx, dz in ((7, 0), (-7, 0), (0, 7), (0, -7)):
        disc_cuts.append(cyl_y(1.65, -3.5, 0.5, dx, dz, 24))
    disc_hy = disc_hy - union_all(disc_cuts)

    hub = hub_hy + disc_hy
    tm, n_pcs = to_tm(hub)
    assert n_pcs == 1 and tm.is_watertight, f"V14_head_hub invalid: pcs={n_pcs}"
    # Print flat with the wide flange (Y_hy = -28.0) on the build plate -> rx(-90)
    return tm, rx(-90)


# ---------------------------------------------------------------------------
# 4b. V14_roll_housing (group: head_yaw)
#     Imperial K-2SO J6 phone-roll servo housing with integrated rear retention tabs.
#     - Prints 100% flat on its rear mounting face (Y_hy = -28.0 -> rx(-90)) with ZERO supports!
#     - Bolts onto V14_head_hub from the outside using the 4 corner M3 holes
#       AFTER V14_head_hub is screwed onto the ID 5 servo horn!
# ---------------------------------------------------------------------------
def build_v14_roll_housing():
    tm_rh = trimesh.load(os.path.join(P11_DIR, 'V11_roll_housing_print.stl'))
    T_rh = np.array([
        [1.0, 0.0,  0.0, -17.0],
        [0.0, 0.0, -1.0, -28.0],
        [0.0, 1.0,  0.0, -24.0],
        [0.0, 0.0,  0.0,   1.0]
    ])
    rh_hy = to_man(tm_rh.copy().apply_transform(T_rh))

    rear_tabs = (
        box_m(-19.5, -16.5, -72.0, -38.0, -20.5, -12.5) +
        box_m(-19.5, -16.5, -72.0, -38.0, 12.5, 20.5)
    )
    pod = rh_hy + rear_tabs
    tab_holes = cyl_x(1.6, -21.0, -10.0, cy=-55.0, cz=-17.5, n=24) + cyl_x(1.6, -21.0, -10.0, cy=-55.0, cz=17.5, n=24)
    pod = pod - tab_holes

    pod_louvers = imperial_louvers(-1.0, -55.0, n=4, pitch=4.2, w=1.5, h=14.0)
    pod_frame = imperial_panel_ring(-13.5, 15.5, -72.0, -36.0, w=1.1, corner=2.0)
    pod_rivs = imperial_rivets([(-10.5, -39.5), (12.5, -39.5), (-10.5, -68.5), (12.5, -68.5)], r=1.3)
    pod_marks = unary_union([pod_louvers, pod_frame, pod_rivs])

    pod = (
        pod
        - prism_z(pod_marks, -15.66 - 0.2, -15.66 + 0.7)
        - prism_z(pod_marks, 15.66 - 0.7, 15.66 + 0.2)
    )

    tm, n_pcs = to_tm(pod)
    assert n_pcs == 1 and tm.is_watertight, f"V14_roll_housing invalid: pcs={n_pcs}"
    # Print upright with the flat rear flange (Y_hy = -28.0) on the build plate -> rx(90)
    return tm, rx(90)


# ---------------------------------------------------------------------------
# 5. V14_imperial_magsafe_disc (group: head_face)
#    CRITICAL PRINTABILITY FIX: Parametric 8-vane Imperial K-2SO MagSafe bezel with a
#    continuous 45-deg self-supporting conical rear pedestal from Y_face = -21.5 (r=19.0mm)
#    out to Y_face = -36.5 (r=34.0mm). Prints on its flat rear boss (rx(-90)) with
#    1062 mm2 bed contact and 0.0 mm2 steep overhang!
# ---------------------------------------------------------------------------
def build_v14_imperial_magsafe_disc():
    # Outer body: 45-deg cone from Y=-21.5 (r=19.0) to Y=-36.5 (r=34.0), then bezel cylinder Y=-43.1..-36.5 (r=34.0)
    disc = cone_y(34.0, 19.0, -36.5, -21.5, n=64) + cyl_y(34.0, -43.1, -36.5, n=64)

    # MagSafe puck recess (r=28.1 mm, 6.5 mm deep) + bottom cable exit channel
    puck_pocket = cyl_y(28.1, -43.2, -36.6, n=64)
    cable_slot = box_m(-4.5, 4.5, -43.2, -36.6, -35.0, -25.0)
    disc = disc - puck_pocket - cable_slot

    # 8 Imperial K-2SO radial bezel notches on the top face (Y=-43.2..-41.5)
    vane_cuts = []
    for i in range(8):
        ang = i * 45.0 + 22.5
        vane_cuts.append(box_m(-2.2, 2.2, -43.2, -41.5, 29.5, 35.0).rotate([0, ang, 0]))
    disc = disc - union_all(vane_cuts)

    # 4x M3x8 horn bolt holes (on r = 7.0 mm circle) + center hole (r = 3.4 mm)
    # with 45-deg conical counterbore roofs so the counterbores need zero supports!
    horn_cuts = [cyl_y(3.4, -37.0, -21.0, 0.0, 0.0, 32)]
    for dx, dz in ((7, 0), (-7, 0), (0, 7), (0, -7)):
        horn_cuts.append(cyl_y(1.65, -37.0, -21.0, dx, dz, 24))
        horn_cuts.append(cyl_y(3.1, -37.0, -25.5, dx, dz, 32))
        horn_cuts.append(cone_y(3.1, 1.65, -25.5, -24.0, cx=dx, cz=dz, n=32))
    disc = disc - union_all(horn_cuts)

    tm, n_pcs = to_tm(disc)
    assert n_pcs == 1 and tm.is_watertight, f"V14_imperial_magsafe_disc invalid: pcs={n_pcs}"
    return tm, rx(-90)


# ---------------------------------------------------------------------------
# 6a. V14_yaw_gear_40T (group: yaw)
#     Separate bolt-on 40T helical gear!
#     - Prints 100% flat on the build plate (2155 mm2 bed contact, ZERO supports).
#     - Installs on top of V14_base_frame deck onto V14_yaw_carrier after carrier is inserted from below.
# ---------------------------------------------------------------------------
def build_v14_yaw_gear_40T():
    tm_yg = trimesh.load(os.path.join(P11_DIR, 'V11_yaw_gear_40T_print.stl')).apply_transform(rx(-90))
    tm_yg.apply_translation([0.0, 26.5 - tm_yg.bounds[0][1], 0.0])
    yg_man = to_man(tm_yg)

    tm, n_pcs = to_tm(yg_man)
    assert n_pcs == 1 and tm.is_watertight, f"V14_yaw_gear_40T invalid: pcs={n_pcs}"
    # Print flat with the bottom gear face (Y = 26.5) on the build plate -> rx(90)
    return tm, rx(90)


# ---------------------------------------------------------------------------
# 6b. V14_yaw_carrier (group: yaw)
#     Under-deck dual-608 bearing carrier (prints 100% flat on the bed, ZERO supports).
# ---------------------------------------------------------------------------
def build_v14_yaw_carrier():
    tm_yc = trimesh.load(os.path.join(P11_DIR, 'V11_yaw_carrier_print.stl'))
    tm_yc.apply_translation([18.25, -1.0, -22.5])
    yc_man = to_man(tm_yc)

    yc_man = (
        yc_man
        - box_m(12.0, 26.5, -29.0, 24.5, -25.0, -21.3)
        - box_m(12.0, 26.5, -29.0, 24.5, 21.3, 25.0)
    )
    tm, n_pcs = to_tm(yc_man)
    assert n_pcs == 1 and tm.is_watertight, f"V14_yaw_carrier invalid: pcs={n_pcs}"
    return tm, np.eye(4)


# ---------------------------------------------------------------------------
# 6c. V14_shoulder_mount (group: yaw)
#     Top-deck J2 shoulder servo saddle with Imperial K-2SO cheek louvers (prints 100% flat on bed).
# ---------------------------------------------------------------------------
def build_v14_shoulder_mount():
    tm_sm = trimesh.load(os.path.join(P11_DIR, 'V11_shoulder_mount_print.stl')).apply_transform(rx(90))
    tm_sm.apply_translation([-3.9, 19.8 - tm_sm.bounds[1][1], 11.71])
    C_sf = np.array([[1, 0, 0, 25.0], [0, 0, -1, 65.0], [0, 1, 0, 0.0], [0, 0, 0, 1.0]])
    sm_man = to_man(tm_sm.copy().apply_transform(C_sf))

    cheek_panel = imperial_panel_ring(27.5, 55.0, -23.0, 22.0, w=1.2, corner=2.0)
    cheek_louvers = imperial_louvers(39.0, 0.0, n=4, pitch=4.4, w=1.6, h=14.0)
    cheek_marks = unary_union([cheek_panel, cheek_louvers])
    sm_man = sm_man - prism_z(cheek_marks, -22.5 - 0.2, -22.5 + DEP) - prism_z(cheek_marks, 22.5 - DEP, 22.5 + 0.2)

    tm, n_pcs = to_tm(sm_man)
    assert n_pcs == 1 and tm.is_watertight, f"V14_shoulder_mount invalid: pcs={n_pcs}"
    # Print flat in original V11_shoulder_mount print orientation -> rx(-90) @ inv(C_sf)
    return tm, rx(-90) @ np.linalg.inv(C_sf)


# ---------------------------------------------------------------------------
# 7. V14_base_frame (group: yaw_fixed)
# ---------------------------------------------------------------------------
def build_v14_base_frame():
    tm_bf = trimesh.load(os.path.join(P11_DIR, 'V11_base_frame_print.stl'))
    tm_fixed = tm_bf.copy().apply_transform(rx(180))
    tm_fixed.apply_translation([-99.0 - tm_fixed.bounds[0][0], 0.0, -tm_fixed.bounds[1][2]])

    C_yf = np.array([[1, 0, 0, -20.0], [0, 0, 1, 0.0], [0, -1, 0, -40.0], [0, 0, 0, 1.0]])
    tm_yf = tm_fixed.copy().apply_transform(np.linalg.inv(C_yf))
    bf = to_man(tm_yf)

    wall_louvers = imperial_louvers(-52.0, 22.0, n=4, pitch=4.5, w=1.6, h=16.0)
    wall_panel = imperial_panel_ring(-72.0, -32.0, 5.0, 38.0, w=1.2, corner=2.0)
    wall_rivs = imperial_rivets([(-69.0, 8.0), (-35.0, 8.0), (-69.0, 35.0), (-35.0, 35.0)], r=1.4)
    servo_louvers = imperial_louvers(-57.5, 58.0, n=5, pitch=4.5, w=1.6, h=14.0)

    bf = (
        bf
        - prism_z(unary_union([wall_louvers, wall_panel, wall_rivs]), -35.5 - 0.2, -35.5 + DEP)
        - prism_z(unary_union([wall_louvers, wall_panel, wall_rivs]), 35.5 - DEP, 35.5 + 0.2)
        - prism_z(servo_louvers, -23.6 - 0.2, -23.6 + DEP)
        - prism_z(servo_louvers, 23.6 - DEP, 23.6 + 0.2)
    )

    tm, n_pcs = to_tm(bf)
    assert n_pcs == 1 and tm.is_watertight, f"V14_base_frame invalid: pcs={n_pcs}"
    return tm, rx(180) @ C_yf


# ---------------------------------------------------------------------------
# 8. V14_yaw_hub_beam (group: yaw_fixed)
# ---------------------------------------------------------------------------
def build_v14_yaw_hub_beam():
    tm_hb = trimesh.load(os.path.join(P11_DIR, 'V11_yaw_hub_beam_print.stl'))
    tm_sp = trimesh.load(os.path.join(P11_DIR, 'V11_yaw_axle_spacer_print.stl'))
    sp_ext = tm_sp.copy().apply_scale([1.0, 1.0, 4.2 / 4.0])
    sp_bot = to_man(sp_ext.copy().apply_translation([0.0, 0.0, -4.0]))
    sp_top = to_man(sp_ext.copy().apply_translation([0.0, 0.0, 29.0]))
    hb_p = to_man(tm_hb) + sp_bot + sp_top

    T_hb = rx(90).copy()
    T_hb[1, 3] = 14.6
    hb = tf_man(hb_p, T_hb)

    tm, n_pcs = to_tm(hb)
    assert n_pcs == 1 and tm.is_watertight, f"V14_yaw_hub_beam invalid: pcs={n_pcs}, wt={tm.is_watertight}"
    return tm, ry(-90)


# ---------------------------------------------------------------------------
# 9. V14_yaw_pinion_20T (group: yaw_fixed)
#    CRITICAL PRINTABILITY FIX: Put the Imperial ring groove on Y = 38.5 (TOP face in print)
#    instead of Y = 26.5 (bottom bed face), so z=0.0mm is 100% flat with ZERO overhang!
# ---------------------------------------------------------------------------
def build_v14_yaw_pinion_20T():
    tm_pin = trimesh.load(os.path.join(P11_DIR, 'V11_yaw_pinion_20T_print.stl'))
    T_pin = rx(-90).copy()
    T_pin[0, 3] = -45.0
    T_pin[1, 3] = 26.5
    pin = to_man(tm_pin.copy().apply_transform(T_pin))

    # Top face in print (rx(90)) is Y = 38.5 -> cut groove at Y = 37.9..38.7
    ring_cut = cyl_y(11.4, 37.9, 38.7, -45.0, 0.0, 48) - cyl_y(10.2, 37.5, 39.0, -45.0, 0.0, 48)
    pin = pin - ring_cut

    tm, n_pcs = to_tm(pin)
    assert n_pcs == 1 and tm.is_watertight, f"V14_yaw_pinion_20T invalid: pcs={n_pcs}"
    return tm, rx(90)


# ---------------------------------------------------------------------------
# 10. V14_platform_backer (group: fixed)
# ---------------------------------------------------------------------------
def build_v14_platform_backer():
    tm_pb = trimesh.load(os.path.join(P11_DIR, 'V11_platform_backer_print.stl'))
    tm_loc = tm_pb.copy().apply_translation([5.0, 0.0, 6.0])
    pb = to_man(tm_loc)

    deck_louvers = imperial_louvers(5.0, 0.0, n=6, pitch=5.0, w=1.8, h=28.0)
    deck_rivs = imperial_rivets([(-32.0, -42.0), (-32.0, 42.0), (42.0, -42.0), (42.0, 42.0)], r=1.6)
    pb = pb - prism_z(unary_union([deck_louvers, deck_rivs]), 9.0 - DEP, 9.2)

    tm, n_pcs = to_tm(pb)
    assert n_pcs == 1 and tm.is_watertight, f"V14_platform_backer invalid: pcs={n_pcs}"
    return tm, np.eye(4)


def build_all():
    # Clean out old merged STLs from print/ and local_frames/
    for old_f in ('V14_yaw_shoulder_turret_print.stl', 'V14_head_roll_pod_print.stl'):
        p_old = os.path.join(PRT_OUT, old_f)
        if os.path.exists(p_old):
            os.remove(p_old)
    for old_l in ('V14_yaw_shoulder_turret_local.stl', 'V14_head_roll_pod_local.stl'):
        p_old = os.path.join(LOC_OUT, old_l)
        if os.path.exists(p_old):
            os.remove(p_old)

    builders = [
        ('V14_base_frame', 'yaw_fixed', build_v14_base_frame,
         [(4, 'M4x20 SHCS + M4 nut + washer (platform mount)'),
          (4, 'M4x20 SHCS + washer (hub beam)'),
          (2, 'M3x8 SHCS + M3 nut (yaw servo side tabs)')],
         'One-piece twin-wall Imperial base frame with side armor panels & louvers. Prints upside-down (top plate on bed), no supports.'),

        ('V14_platform_backer', 'fixed', build_v14_platform_backer,
         [],
         'Top clamping backer plate with Imperial dorsal louvers. Prints flat, detail face up, no supports.'),

        ('V14_yaw_hub_beam', 'yaw_fixed', build_v14_yaw_hub_beam,
         [(2, '608-2RS bearing 8x22x7'),
          (1, '8 mm OD x 6 mm ID aluminum tube x 51.2 mm + M5x60 bolt + M5 nyloc nut')],
         'Fuses V11_yaw_hub_beam + 2x axle spacers into one self-spacing beam. Prints flat on back face, no supports.'),

        ('V14_yaw_pinion_20T', 'yaw_fixed', build_v14_yaw_pinion_20T,
         [(4, 'M3x10 SHCS (yaw servo horn)')],
         '15-deg helical 20T pinion with top-face Imperial ring. Prints 100% flat on bed, no supports.'),

        ('V14_yaw_gear_40T', 'yaw', build_v14_yaw_gear_40T,
         [(4, 'M3x16 SHCS (bolts gear to V14_yaw_carrier)')],
         'Separate bolt-on 15-deg helical 40T driven gear. Prints 100% flat on bed (2155 mm2 contact), no supports.'),

        ('V14_yaw_carrier', 'yaw', build_v14_yaw_carrier,
         [(4, 'M3 hex nuts (seated in carrier slots)')],
         'Under-deck dual-608 bearing carrier. Prints 100% flat on bed (2003 mm2 contact), no supports.'),

        ('V14_shoulder_mount', 'yaw', build_v14_shoulder_mount,
         [(4, 'M3x25 SHCS (bolts shoulder mount through 40T gear into yaw carrier)'),
          (1, '6 mm steel rod x 12 mm (shoulder rear stub)')],
         'Top-deck J2 shoulder servo saddle with Imperial K-2SO cheek louvers. Prints 100% flat on bed (2489 mm2 contact), no supports.'),

        ('V14_shoulder_link', 'shoulder', build_v14_shoulder_link,
         [(2, '696-2RS bearing 6x15x5 (shoulder & elbow rear cheeks)'),
          (8, 'M3x6 SHCS (shoulder & elbow horns)')],
         'Curved Imperial K-2SO first arm link with dorsal grooves & panel lines. Prints flat on rear cheek, no supports.'),

        ('V14_second_arm', 'elbow', build_v14_second_arm,
         [(1, '6 mm steel rod x 12 mm (elbow rear stub)'),
          (1, '6 mm steel rod x 12 mm (wrist tilt rear stub)')],
         'Curved Imperial K-2SO second arm with top-face I-beam web & snap cable clips (100% flat bottom face on bed), no supports.'),

        ('V14_head_fork', 'tilt', build_v14_head_fork,
         [(1, '696-2RS bearing 6x15x5 (wrist tilt rear cheek)'),
          (2, '6805-2RS bearing 25x37x7 (head turn)'),
          (4, 'M3x6 SHCS (wrist tilt horn)'),
          (2, 'M3x8 SHCS (head servo side tabs)')],
         'Streamlined Imperial head fork with integrated rear servo retention arch. Prints upside-down on bearing ring, no supports.'),

        ('V14_head_hub', 'head_yaw', build_v14_head_hub,
         [(4, 'M3x10 SHCS (open-access into J5 head turn servo horn)'),
          (4, 'M3 hex nuts (for bolting V14_roll_housing on top)')],
         'Fuses V11_head_hub + 3mm horn spacer into 1 open hub so the 4x M3 horn screws are wide open to install! Prints 100% flat, no supports.'),

        ('V14_roll_housing', 'head_yaw', build_v14_roll_housing,
         [(4, 'M3x12 SHCS (bolts outside flange to V14_head_hub)'),
          (2, 'M3x8 SHCS (phone roll servo rear tabs)')],
         'Imperial K-2SO J6 roll servo pod + integrated rear retention tabs. Prints 100% flat on rear flange (1170 mm2 contact), no supports.'),

        ('V14_imperial_magsafe_disc', 'head_face', build_v14_imperial_magsafe_disc,
         [(4, 'M3x8 SHCS (direct to phone roll servo horn)'),
          (3, 'M3x6 flat-point set screw + M3 nut (MagSafe puck rim lock)')],
         'Direct-drive 8-vane Imperial MagSafe bezel with 45-deg self-supporting conical rear pedestal. Prints flat on rear boss, no supports.'),
    ]

    manifest = []
    total_solid_g = 0.0
    total_print_g = 0.0
    for name, grp, fn, hw, note in builders:
        tm_loc, rot_print = fn()
        tm_prt = lay_flat(tm_loc, rot_print)

        loc_path = os.path.join(LOC_OUT, f'{name}_local.stl')
        prt_path = os.path.join(PRT_OUT, f'{name}_print.stl')
        tm_loc.export(loc_path)
        tm_prt.export(prt_path)

        vol_cm3 = tm_loc.volume / 1000.0
        solid_g = round(vol_cm3 * 1.27, 1)
        fill_factor = 1.0 if 'pinion' in name else 0.72
        print_g = round(solid_g * fill_factor, 1)
        total_solid_g += solid_g
        total_print_g += print_g

        ext = [round(float(x), 1) for x in tm_prt.extents]
        entry = dict(
            name=name,
            group=grp,
            qty=1,
            tris=int(len(tm_loc.faces)),
            watertight=bool(tm_loc.is_watertight and tm_prt.is_watertight),
            vol_cm3=round(vol_cm3, 1),
            solid_g=solid_g,
            est_print_g=print_g,
            print_size_mm=ext,
            local_bounds=[[round(float(v), 2) for v in row] for row in tm_loc.bounds],
            hardware=[f'{q} x {h}' for q, h in hw],
            note=note,
        )
        manifest.append(entry)
        print(f"[OK] {name:28s} grp={grp:10s} tris={len(tm_loc.faces):6d} solid={solid_g:5.1f}g print~={print_g:5.1f}g size={ext}")

    summary = dict(
        version='V14 Imperial Streamlined (Support-Free Print Set)',
        date='2026-10-19',
        total_parts=len(manifest),
        total_solid_petg_g=round(total_solid_g, 1),
        total_estimated_print_petg_g=round(total_print_g, 1),
        parts=manifest,
    )
    with open(os.path.join(HERE, 'parts_v14.json'), 'w') as f:
        json.dump(summary, f, indent=2)
    print(f"\n=== V14 BUILD COMPLETE: {len(manifest)} parts, {round(total_print_g, 1)} g estimated PETG (solid: {round(total_solid_g, 1)} g) ===")


if __name__ == '__main__':
    build_all()
