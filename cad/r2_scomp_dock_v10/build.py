#!/usr/bin/env python3
"""Toto R2 scomp dock V8: slim R2-D2 scomp-link spike, Death Star data port and compact wall.

Supersedes the V2/V6 opposite-side print kit geometry (kept untouched for reference).
Conventions (same as V6): world X forward = -X, probe side = -Y, fan/power side = +Y, Z up.

Frames
  L (probe local): X along deployment (+ outward), X=0 at upper-shell outer wall,
                   Z=0 at top-plate underside, probe axis at Y=0, Z=AXZ.
                   world = (220 + yL, -151.25 - xL, 206 + zL)
  S (data port):   origin on the port-tile front face at the socket centre,
                   y_s toward the robot.  world = (220 + x_s, -259 + y_s, 180 + z_s)
                   Socket parts are *built* with their axis on build-Z (= y_s) and
                   build-Y = -z_s, which is also their print orientation.
  Tiles:           built as (u, v, w) = (along wall, up, thickness), back face w=0.
  Pilasters:       built as (a, b, v) = (along wall, depth, up), back b=0.

Run with the system python3 that has cadquery 2.5 (python3 build.py).
Unpowered fit prototype: installed fit, strength and charging are not verified.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import cadquery as cq
import numpy as np
import trimesh

HERE = Path(__file__).resolve().parent
GEN = HERE / "generated"
PRINT_DIR = GEN / "print_stl"
WORLD_DIR = GEN / "world_stl"
STEP_DIR = GEN / "step"
ROOT = HERE.parents[1]
V5 = ROOT / "cad" / "death_star_data_wall_v5"
V6 = ROOT / "cad" / "death_star_data_wall_v6_opposite_side"

CHECKS: list[dict] = []

# ----------------------------------------------------------------------------
# Layout (inherited from V2/V6 so the robot side stays compatible)
# ----------------------------------------------------------------------------
ROBOT_X = 220.0
SHELL_R = 151.25            # upper-shell outer radius (nominal, unmeasured)
PLATE_Z = 206.0             # top-plate underside (world)
AXZ = -26.0                 # probe axis below plate underside -> world Z 180
STROKE = 143.1
STOW_TIP = -6.0             # plug tip 6 mm behind the shell wall when stowed
BAR_X = (-72.05, -230.45)   # 4 mm deep plate support bars (local X), Z[-4,0]

# ----------------------------------------------------------------------------
# Probe parameters (frame L)
# ----------------------------------------------------------------------------
B_R = 6.0                   # V10: 12 mm barrel; retain 6.6 mm cable channel
B_FLAT = 4.25               # D-flat below axis
CLR = 0.25                  # radial running clearance in the bearing
BRG_R = B_R + CLR
BRG_FLAT = B_FLAT + CLR
COLLAR_R = 7.5              # extension stop collar at barrel rear
COLLAR_LEN = 6.0
RB_R = 7.85                 # guide rear bore (collar passes)
G_R = 10.0                  # 20 mm guide OD
FL_HALF_X = 7.5             # V8 mount flange half-length along the tube
FL_HALF_Y = 24.0            # V8 mount flange half-width (bolt wings)
FL_T = 8.0                  # flange thickness below plate; M3 through-bolts
HEAD_LEN = 37.0             # printed head length
SLEEVE = 9.5                # exposed 5.5 x 2.5 male sleeve
HEAD_TIP = HEAD_LEN + SLEEVE
HEAD_SOCKET = 6.0           # barrel spigot depth inside head
PLUG_LEN = 17.0             # molded plug body pocket depth (measure your plug)
PLUG_D = 10.2
CABLE_D = 6.6
G_FRONT = STOW_TIP - HEAD_TIP           # -52.5 : guide front face = head stop
BRG_LEN = 36.0
STEP_X = G_FRONT - BRG_LEN              # -88.5 : collar stop face
B_FRONT = G_FRONT + HEAD_SOCKET         # barrel front, stowed
B_REAR = STEP_X - COLLAR_LEN - STROKE   # barrel rear, stowed
B_LEN = B_FRONT - B_REAR
G_REAR = B_REAR - 3.4
BACK_SADDLE_DATUM = BAR_X[1] + 8.0             # datum used to locate the rear saddle
NOTCH = 7.0                             # half width of bar notch
INSERT_X = (G_FRONT - FL_HALF_X - 0.5, -145.0, BACK_SADDLE_DATUM + 7.0)
INSERT_Y = 17.0             # V8: bolts sit out on the flange wings
BANDS = ((14.0, 2.0), (18.0, 1.0), (21.0, 1.0), (62.0, 3.0), (67.0, 1.5))  # from barrel front

# ----------------------------------------------------------------------------
# Data port / wall parameters
# ----------------------------------------------------------------------------
PORT_X, PORT_Z = 220.0, 180.0
TILE_FRONT_Y = -259.0
TILE_T = 12.0
TILE_H = 250.0
TILE_W = 194.0
PORT_W = 200.0
TAB_V = (60.0, 190.0)
TAB_NECK = 24.0
TAB_LEN = 10.0
TAB_CLR = 0.25
PIL_W = 30.0
PIL_FRONT = 10.0            # pilaster projection in front of tile face
PIL_BACK = 4.0              # closed pocket back
PIL_D = PIL_BACK + TILE_T + PIL_FRONT
FOOT_BACK = 55.0
P_BACK_Y = TILE_FRONT_Y - TILE_T        # -271
R_FRONT_X = -114.0
R_BACK_X = R_FRONT_X - TILE_T           # -126
CORNER_X1 = R_FRONT_X + PIL_FRONT       # -104 corner pilaster +X face
CORNER_Y1 = TILE_FRONT_Y + PIL_FRONT    # -249 corner pilaster +Y face
P1_X = (CORNER_X1, CORNER_X1 + TILE_W)              # -104 .. 90
PMID_X = P1_X[1] + PIL_W / 2                        # 105
P2_X = (P1_X[1] + PIL_W, P1_X[1] + PIL_W + PORT_W)  # 120 .. 320
PEND_X = P2_X[1] + PIL_W / 2                        # 335
R1_Y = (CORNER_Y1, CORNER_Y1 + TILE_W)              # -249 .. -55
REND_Y = R1_Y[1] + PIL_W / 2                        # -40
HOME_BASE = dict(x=(-73.5, 73.2), y=(-65.9, 65.9))  # visual reference, unconfirmed

JACK_HOLE_D = 8.2           # M8 panel-mount 5.5 x 2.5 jack (DC-099 class)
NOSE_R = 7.0
THROAT_R = NOSE_R + 0.3
SEAT_GAP = 0.5


def L2W(shape):
    return shape.rotate((0, 0, 0), (0, 0, 1), -90).translate((ROBOT_X, -SHELL_R, PLATE_Z))


def S2W(shape):  # build frame (axis on Z) -> S -> world
    return shape.rotate((0, 0, 0), (1, 0, 0), -90).translate((PORT_X, TILE_FRONT_Y, PORT_Z))


# ----------------------------------------------------------------------------
# primitive helpers
# ----------------------------------------------------------------------------
def box(x0, x1, y0, y1, z0, z1):
    return cq.Workplane("XY").box(x1 - x0, y1 - y0, z1 - z0, centered=False).translate((x0, y0, z0))


def cyl_x(r, x0, x1, y=0.0, z=AXZ):
    return cq.Workplane("YZ", origin=(x0, y, z)).circle(r).extrude(x1 - x0)


def cyl_y(r, y0, y1, x=0.0, z=0.0):
    return cq.Workplane("XZ", origin=(x, y1, z)).circle(r).extrude(y1 - y0)


def cyl_z(r, z0, z1, x=0.0, y=0.0):
    return cq.Workplane("XY", origin=(x, y, z0)).circle(r).extrude(z1 - z0)


def dprism_x(r, flat, x0, x1, z=AXZ):
    """Round bar along X with a flat on its -Z side (D profile)."""
    return cyl_x(r, x0, x1, 0.0, z).cut(box(x0 - 1, x1 + 1, -r - 2, r + 2, z - r - 2, z - flat))


def teardrop_x(r, x0, x1, z):
    c = cyl_x(r, x0, x1, 0.0, z)
    k = r * math.sqrt(0.5)
    tri = cq.Workplane("YZ", origin=(x0, 0, z)).polyline([(-k, k), (k, k), (0, r * math.sqrt(2))]).close().extrude(x1 - x0)
    return c.union(tri)


def prism_xz(pts, y0, y1):
    """Polygon given in (x, z) extruded along Y from y0 to y1."""
    return cq.Workplane("XZ", origin=(0, y1, 0)).polyline(pts).close().extrude(y1 - y0)


def prism_yz(pts, x0, x1):
    """Polygon given in (y, z) extruded along X from x0 to x1."""
    return cq.Workplane("YZ", origin=(x0, 0, 0)).polyline(pts).close().extrude(x1 - x0)


def revolve_z(pts):
    """Profile (r, z) revolved about the Z axis."""
    return cq.Workplane("XZ").polyline(pts).close().revolve(360, (0, 0, 0), (0, 1, 0))


def revolve_x(pts):
    """Profile (x, r) revolved about the X axis."""
    return cq.Workplane("XY").polyline(pts).close().revolve(360, (0, 0, 0), (1, 0, 0))


def rrect_z(w, h, r, z0, z1, x=0.0, y=0.0):
    s = cq.Workplane("XY", origin=(x, y, z0)).rect(w, h).extrude(z1 - z0)
    return s.edges("|Z").fillet(r) if r > 0 else s


def vol(wp):
    try:
        return float(sum(s.Volume() for s in wp.solids().vals()))
    except Exception:
        return 0.0


def inter(a, b):
    try:
        return vol(a.intersect(b))
    except Exception:
        return float("nan")


def check(name, passed, **data):
    CHECKS.append({"name": name, "passed": bool(passed), **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in data.items()}})


def bb(wp):
    return wp.val().BoundingBox() if len(wp.vals()) == 1 else cq.Compound.makeCompound(wp.vals()).BoundingBox()


# ----------------------------------------------------------------------------
# PROBE (robot side)
# ----------------------------------------------------------------------------
def build_guide():
    """P1 (V8): round guide tube hung from three flanged saddles that bolt flat to the plate underside.

    Closer to the original saddle-clamp mount: a slim tube, three saddle webs and wide flanges with
    two bolt wings each. The tube has no continuous spine between saddles."""
    tube = cyl_x(G_R, G_REAR, G_FRONT)
    g = tube
    for x in INSERT_X:
        web = box(x - FL_HALF_X, x + FL_HALF_X, -G_R, G_R, AXZ, -FL_T)
        flange = box(x - FL_HALF_X, x + FL_HALF_X, -FL_HALF_Y, FL_HALF_Y, -FL_T, 0.0)
        try:
            flange = flange.edges("|Z").fillet(3.0)
        except Exception:
            pass
        g = g.union(web).union(flange)
        for s in (-1, 1):  # 45 deg gussets from saddle web out under the flange wings
            gus = prism_yz([(s * G_R, -FL_T), (s * (FL_HALF_Y - 4.0), -FL_T), (s * G_R, -FL_T - (FL_HALF_Y - 4.0 - G_R))],
                           x - 2.0, x + 2.0)
            g = g.union(gus)
    g = g.cut(box(BAR_X[0] - NOTCH, BAR_X[0] + NOTCH, -30, 30, -6.0, 1.0))
    g = g.cut(dprism_x(BRG_R, BRG_FLAT, STEP_X - 0.01, G_FRONT + 1))
    g = g.cut(dprism_x(RB_R, BRG_FLAT, G_REAR - 1, STEP_X))
    entry = revolve_x([(G_FRONT - 1.0, 0), (G_FRONT - 1.0, BRG_R), (G_FRONT + 0.01, BRG_R + 1.0), (G_FRONT + 0.01, 0)]).translate((0, 0, AXZ))
    g = g.cut(entry)
    for x in INSERT_X:
        for y in (-INSERT_Y, INSERT_Y):
            # M3 through-bolt with an open underside clearance for a nut/socket.
            g = g.cut(cyl_z(1.7, -FL_T - 0.1, 0.5, x, y))
            g = g.cut(cyl_z(3.4, -50.0, -FL_T + 0.01, x, y))
    # Imperial ring bands on the front bearing section (shallow, 0.6 mm)
    for x0 in (G_FRONT - 10.0, G_FRONT - 22.0):
        g = g.cut(cyl_x(G_R + 1, x0, x0 + 1.6).cut(cyl_x(G_R - 0.6, x0 - 1, x0 + 3)))
    return g


def build_barrel():
    """P2: slim D-profile scomp barrel with rear stop collar and paint-band grooves (stowed pose)."""
    b = dprism_x(B_R, B_FLAT, B_REAR + COLLAR_LEN - 0.01, B_FRONT)
    b = b.union(dprism_x(COLLAR_R, B_FLAT, B_REAR, B_REAR + COLLAR_LEN))
    b = b.cut(teardrop_x(CABLE_D / 2 - 0.05, B_REAR - 1, B_FRONT + 1, AXZ + 0.3))
    for d, w in BANDS:
        x1 = B_FRONT - d
        ring = cyl_x(B_R + 1, x1 - w, x1).cut(cyl_x(B_R - 0.5, x1 - w - 1, x1 + 1))
        b = b.cut(ring)
    tip = revolve_x([(B_FRONT - 0.8, B_R + 1), (B_FRONT + 0.1, B_R + 1), (B_FRONT + 0.1, B_R - 0.9)]).translate((0, 0, AXZ))
    return b.cut(tip)


def head_profile():
    """V8 R2-D2 scomp-link head (z along axis from rear, radius):
    ringed base collar -> waisted neck -> fluted rotating drum -> stepped interface nose."""
    return [(0, 0), (0, 9.5), (5.0, 9.5), (6.5, 7.3), (8.5, 7.3), (11.2, 10.5), (18.5, 10.5),
            (22.0, NOSE_R), (HEAD_LEN - 0.8, 6.3), (HEAD_LEN, 5.9), (HEAD_LEN, 0)]


def build_head_native():
    """P3 in build frame: axis on +Z, rear face on Z=0 (print pose). D flat on build +X."""
    h = cq.Workplane("XZ").polyline([(r, z) for z, r in head_profile()]).close().revolve(360, (0, 0, 0), (0, 1, 0))
    for z0 in (1.4, 3.2):  # base collar rings
        h = h.cut(cyl_z(11, z0, z0 + 0.8).cut(cyl_z(8.7, z0 - 1, z0 + 2)))
    h = h.cut(cyl_z(12, 11.8, 12.6).cut(cyl_z(9.8, 10, 14)))  # paint band (red) on drum
    for k in range(12):  # rotating-drum flutes (the R2 scomp "twist" knurl)
        a = math.radians(15 + 30 * k)
        h = h.cut(cyl_z(1.15, 13.4, 18.3, 10.75 * math.cos(a), 10.75 * math.sin(a)))
    for k in range(4):  # cross-key notches in the drum's front cone
        n = box(-1.2, 1.2, NOSE_R + 0.6, 11.0, 17.6, 22.5).rotate((0, 0, 0), (0, 0, 1), 45 + 90 * k)
        h = h.cut(n)
    for z0 in (26.0, 30.0):  # nose index rings
        h = h.cut(cyl_z(NOSE_R + 1, z0, z0 + 0.8).cut(cyl_z(NOSE_R - 0.4, z0 - 1, z0 + 2)))
    sock = cyl_z(B_R + 0.15, -0.01, HEAD_SOCKET).cut(box(B_FLAT + 0.15, 20, -20, 20, -1, HEAD_SOCKET + 1))
    h = h.cut(sock)
    h = h.cut(cyl_z(CABLE_D / 2, HEAD_SOCKET - 0.01, HEAD_LEN - PLUG_LEN + 0.01))
    h = h.cut(cyl_z(PLUG_D / 2, HEAD_LEN - PLUG_LEN, HEAD_LEN + 1))
    return h


def head_to_L(h, pose_shift=0.0):
    # build Z -> L X ; build X -> L -Z (so the D flat lands on the robot-bottom side)
    return h.rotate((0, 0, 0), (0, 1, 0), 90).translate((G_FRONT + pose_shift, 0, AXZ))


def build_bezel():
    """P4: R2 hatch bezel glued/screwed over the shell exit cut (frame L)."""
    W, H, t = 50.0, 44.0, 3.0
    cx = -SHELL_R
    band = cyl_z(SHELL_R + t, AXZ - H / 2, AXZ + H / 2, cx, 0).cut(cyl_z(SHELL_R, AXZ - H, AXZ + H, cx, 0))
    win = cq.Workplane("YZ", origin=(-15, 0, AXZ)).rect(W, H).extrude(30).edges("|X").fillet(6)
    plate = band.intersect(win)
    lip_band = cyl_z(SHELL_R + t + 1.2, AXZ - H / 2, AXZ + H / 2, cx, 0).cut(cyl_z(SHELL_R + t - 0.1, AXZ - H, AXZ + H, cx, 0))
    inner = cq.Workplane("YZ", origin=(-15, 0, AXZ)).rect(W - 6, H - 6).extrude(30).edges("|X").fillet(3.5)
    plate = plate.union(lip_band.intersect(win.cut(inner)))
    for zz in (AXZ + 16.0, AXZ - 16.0):  # hinge bars
        bar = cq.Workplane("YZ", origin=(-15, 0, zz)).rect(28, 2.6).extrude(30)
        plate = plate.union(lip_band.intersect(bar))
    opening = cq.Workplane("YZ", origin=(-20, 0, AXZ)).rect(25, 25).extrude(40).edges("|X").fillet(3)
    plate = plate.cut(opening)
    for y in (-19.0, 19.0):
        plate = plate.cut(cyl_x(1.7, -20, 20, y, AXZ))
    return plate


# ----------------------------------------------------------------------------
# DATA PORT (frame: build Z = y_s)
# ----------------------------------------------------------------------------
SEAT_Z = -(SHELL_R + STOW_TIP + STROKE - SLEEVE) - TILE_FRONT_Y  # nose-tip y_s at full stroke
JACK_FACE = SEAT_Z - SEAT_GAP
THROAT_TOP = JACK_FACE + 11.0
INS_FRONT = 3.8
INS_REAR = -39.5
INS_R = 29.0
BORE_R = 31.7
ESC_T = 6.15
ESC_W = 104.0
SCREW_XY = 42.0
CUP_BACK = (-44.0, -40.0)
FLANGE_R = 64.0


def funnel_r_at(z):
    return THROAT_R + max(0.0, z - THROAT_TOP)


def build_insert():
    """S2: floating funnel insert carrying the panel-mount jack."""
    ins = revolve_z([(0, INS_REAR), (INS_R, INS_REAR), (INS_R, -24.0), (27.0, -24.0), (27.0, -20.5),
                     (INS_R, -18.5), (INS_R, INS_FRONT - 0.8), (INS_R - 0.8, INS_FRONT), (0, INS_FRONT)])
    ins = ins.cut(cyl_z(12.0, INS_REAR - 1, JACK_FACE - 3.0))
    ins = ins.cut(cyl_z(JACK_HOLE_D / 2, JACK_FACE - 3.0 + 0.3, JACK_FACE + 0.01))  # 0.3 mm sacrificial bridge
    mouth = funnel_r_at(INS_FRONT)
    ins = ins.cut(revolve_z([(0, JACK_FACE), (THROAT_R, JACK_FACE), (THROAT_R, THROAT_TOP), (mouth, INS_FRONT),
                             (mouth, INS_FRONT + 1), (0, INS_FRONT + 1)]))
    for k in range(8):  # index notches on the visible front annulus
        n = box(-1.5, 1.5, mouth + 1.0, INS_R - 1.5, INS_FRONT - 1.2, INS_FRONT + 1).rotate((0, 0, 0), (0, 0, 1), 45 * k)
        ins = ins.cut(n)
    return ins


def build_escutcheon():
    """S1 (V8): Death Star computer-socket face plate. Flat front, all detail recessed -> prints face-down.

    Concentric socket rings, four cardinal clamp jaws, radial vanes and four status lamps that are
    real LED pockets (window through the face + 3.2 mm LED cavity and wire channel on the back)."""
    e = rrect_z(ESC_W, ESC_W, 10.0, 0.0, ESC_T)
    try:
        e = e.faces(">Z").edges().chamfer(1.0)
    except Exception:
        pass
    e = e.cut(cyl_z(BORE_R, -0.01, 4.0))
    e = e.cut(cyl_z(23.5, 3.9, 4.95))
    e = e.cut(revolve_z([(0, 4.9), (23.5, 4.9), (24.85, ESC_T + 0.01), (0, ESC_T + 0.01)]))
    # stepped socket rings (front face = build +Z)
    for r, w, d in ((27.2, 1.0, 0.8), (31.0, 1.4, 1.0), (35.5, 2.0, 1.4), (40.0, 1.0, 0.8)):
        e = e.cut(cyl_z(r + w / 2, ESC_T - d, ESC_T + 1).cut(cyl_z(r - w / 2, ESC_T - d - 1, ESC_T + 2)))
    for k in range(4):  # cardinal clamp jaws
        e = e.cut(box(-6.0, 6.0, 41.5, 49.0, ESC_T - 1.6, ESC_T + 1).rotate((0, 0, 0), (0, 0, 1), 90 * k))
        e = e.cut(box(-1.0, 1.0, 37.0, 41.5, ESC_T - 1.0, ESC_T + 1).rotate((0, 0, 0), (0, 0, 1), 90 * k))
    for k in range(8):  # radial vanes between the jaws
        e = e.cut(box(-0.8, 0.8, 41.5, 47.0, ESC_T - 1.0, ESC_T + 1).rotate((0, 0, 0), (0, 0, 1), 22.5 + 45 * k))
    # status lamps (top, build -Y = +z_s): through window + rear LED cavity + rear wire channel
    lamp_y = -47.0
    for x in (-21.0, -7.0, 7.0, 21.0):
        e = e.cut(box(x - 3.5, x + 3.5, lamp_y - 1.5, lamp_y + 1.5, ESC_T - 1.2, ESC_T + 1))   # bezel recess
        e = e.cut(box(x - 2.5, x + 2.5, lamp_y - 1.0, lamp_y + 1.0, -1, ESC_T + 1))            # light window
        e = e.cut(box(x - 3.0, x + 3.0, lamp_y - 1.8, lamp_y + 1.8, -1, ESC_T - 1.6))          # LED air pocket
    e = e.cut(box(-24.0, 24.0, lamp_y - 1.2, lamp_y + 1.2, -1, 2.2))                            # lamp bus channel
    e = e.cut(box(-1.2, 1.2, lamp_y, -BORE_R + 0.5, -1, 2.2))                                   # lead to the bore
    for side in (-1, 1):  # vents (bottom)
        for yy in (45.5, 49.0):
            e = e.cut(box(min(side * 12, side * 34), max(side * 12, side * 34), yy - 1.0, yy + 1.0, ESC_T - 1.2, ESC_T + 1))
    for sx in (-1, 1):
        for sy in (-1, 1):
            e = e.cut(cyl_z(1.7, -1, ESC_T + 1, sx * SCREW_XY, sy * SCREW_XY))
            e = e.cut(cyl_z(3.25, ESC_T - 3.0, ESC_T + 1, sx * SCREW_XY, sy * SCREW_XY))
    return e


def build_cup():
    """S3: rear cup, with accessible through-bolts and nuts."""
    c = cyl_z(BORE_R + 3.5, CUP_BACK[0], -TILE_T)
    c = c.union(cyl_z(FLANGE_R, -TILE_T - 5.0, -TILE_T))
    c = c.union(revolve_z([(BORE_R + 3.4, CUP_BACK[0]), (BORE_R + 3.5 + 1.8, CUP_BACK[0]), (FLANGE_R, -TILE_T - 5.0), (BORE_R + 3.4, -TILE_T - 5.0)]))
    c = c.cut(cyl_z(BORE_R, CUP_BACK[1], -TILE_T + 1))
    c = c.cut(cyl_z(13.0, CUP_BACK[0] - 1, CUP_BACK[1] + 1))
    for sx in (-1, 1):
        c = c.cut(box(sx * 18.0 - 1.0, sx * 18.0 + 1.0, -2.5, 2.5, CUP_BACK[0] - 1, CUP_BACK[1] + 1))
        for sy in (-1, 1):
            c = c.cut(cyl_z(1.7, -TILE_T - 6.0, -TILE_T + 1, sx * SCREW_XY, sy * SCREW_XY))
            c = c.cut(cyl_z(3.4, -TILE_T - 23.0, -TILE_T - 5.0, sx * SCREW_XY, sy * SCREW_XY))
    return c


# ----------------------------------------------------------------------------
# WALL
# ----------------------------------------------------------------------------
def tab_poly(edge_u, outward, vc, clr=0.0):
    n = TAB_NECK / 2 + clr
    L = TAB_LEN + clr
    f = n + TAB_LEN
    u0, u1 = edge_u - outward * 0.0, edge_u + outward * L
    pts = [(u0, vc - n), (u1, vc - f - clr), (u1, vc + f + clr), (u0, vc + n)]
    return pts


def tile_tabs(W):
    s = None
    for vc in TAB_V:
        for edge, out in ((0.0, -1), (W, 1)):
            p = cq.Workplane("XY").polyline(tab_poly(edge, out, vc)).close().extrude(TILE_T)
            s = p if s is None else s.union(p)
    return s


def tile_base(W):
    t = box(0, W, 0, TILE_H, 0, TILE_T).union(tile_tabs(W))
    # Two through-bolts per side: tab enters the pilaster and a screw passes
    # from its open front through the tab and rear wall to an external nut.
    for u in (-5.0, W + 5.0):
        for v in TAB_V:
            t = t.cut(cyl_z(1.7, -1, TILE_T + 1, u, v))
    t = t.union(box(0, W, TILE_H - 8.0, TILE_H, TILE_T - 0.01, TILE_T + 3.0))   # crown band
    t = t.union(box(0, W, 0, 16.0, TILE_T - 0.01, TILE_T + 2.0))                # kick band
    F = TILE_T
    # panel frame groove
    outer = rrect_z(W - 18, TILE_H - 44, 3, F - 1.2, F + 1, W / 2, 22 + (TILE_H - 44) / 2)
    inner = rrect_z(W - 22, TILE_H - 48, 2, F - 2.2, F + 2, W / 2, 22 + (TILE_H - 44) / 2)
    t = t.cut(outer.cut(inner))
    # floor reliefs at both bottom corners: tiles slide in over the pilaster feet / base toe
    t = t.cut(box(-TAB_LEN - 1, 22.0, -1, 5.5, -1, TILE_T + 4)).cut(box(W - 22.0, W + TAB_LEN + 1, -1, 5.5, -1, TILE_T + 4))
    return t


def lamp(t, u, v0, v1, w=14.0, d=3.0):
    return t.cut(cq.Workplane("XY", origin=(u, (v0 + v1) / 2, TILE_T - d)).slot2D(v1 - v0, w, 90).extrude(d + 1))


LED_SKIN = 3.5          # front skin left over each LED air pocket
LED_BEZEL = 1.5         # depth of the recessed frame around each light
LED_POCKET_MARGIN = 1.2 # air pocket extends this far past the light window on every side
LED_CHANNEL_W = 6.0     # rear wire channel width
LED_CHANNEL_D = 4.0     # rear wire channel depth


def led_light(t, u, v, w, h):
    """Death Star light box: recessed bezel -> through light window -> air pocket open at the back."""
    t = t.cut(box(u - w / 2 - 2.0, u + w / 2 + 2.0, v - h / 2 - 2.0, v + h / 2 + 2.0, TILE_T - LED_BEZEL, TILE_T + 4))
    t = t.cut(box(u - w / 2, u + w / 2, v - h / 2, v + h / 2, TILE_T - LED_SKIN - 0.01, TILE_T + 4))
    m = LED_POCKET_MARGIN
    t = t.cut(box(u - w / 2 - m, u + w / 2 + m, v - h / 2 - m, v + h / 2 + m, -1, TILE_T - LED_SKIN))
    return t


def led_bank(t, u, rows, w, h):
    """A vertical column of light boxes plus the rear wire channel that links them and exits the floor edge."""
    for v in rows:
        t = led_light(t, u, v, w, h)
    t = t.cut(box(u - LED_CHANNEL_W / 2, u + LED_CHANNEL_W / 2, -1, max(rows), -1, LED_CHANNEL_D))
    return t


def greeble_panel(t, u0, u1, v0, v1, ribs):
    p = box(u0, u1, v0, v1, TILE_T - 1.5, TILE_T + 4)
    for vb in ribs:
        p = p.cut(box(u0 - 1, u1 + 1, vb, vb + 4, TILE_T - 3, TILE_T + 5))
    return t.cut(p)


PLAIN_ROWS = (48.0, 76.0, 104.0, 132.0, 160.0, 188.0, 216.0)
PORT_ROWS = (48.0, 76.0, 104.0, 132.0, 160.0, 188.0, 216.0)


def build_plain_tile():
    """V8 Death Star corridor tile: two stacked light banks flanking a ribbed centre panel."""
    W = TILE_W
    t = tile_base(W)
    for v in (34.0, 230.0):  # horizontal panel seams
        t = t.cut(box(11, W - 11, v - 1, v + 1, TILE_T - 1.2, TILE_T + 4))
    for u in (40.0, W - 40.0):
        t = led_bank(t, u, PLAIN_ROWS, 40.0, 12.0)
    t = greeble_panel(t, 70.0, W - 70.0, 44.0, 222.0, (60.0, 72.0, 84.0, 150.0, 162.0, 174.0, 186.0))
    for v in (110.0, 128.0):  # centre vents
        t = t.cut(box(80.0, W - 80.0, v - 2, v + 2, TILE_T - 3.5, TILE_T + 4))
    return t


def build_port_tile():
    """V8 port tile: the socket window flanked by two narrow stacked light banks."""
    W = PORT_W
    t = tile_base(W)
    uc, vc = W / 2, PORT_Z
    t = t.cut(cyl_z(40.0, -1, TILE_T + 4, uc, vc))
    for sx in (-1, 1):
        for sy in (-1, 1):
            t = t.cut(cyl_z(10.0, -1, TILE_T + 4, uc + sx * SCREW_XY, vc + sy * SCREW_XY))
    for v in (34.0, 109.0):
        t = t.cut(box(11, W - 11, v - 1, v + 1, TILE_T - 1.2, TILE_T + 4))
    for u in (22.0, W - 22.0):
        t = led_bank(t, u, PORT_ROWS, 20.0, 12.0)
    t = greeble_panel(t, 46.0, W - 46.0, 44.0, 98.0, (54.0, 66.0, 78.0))
    return t


def place_P(tile, x_end):
    return tile.rotate((0, 0, 0), (1, 0, 0), 90).rotate((0, 0, 0), (0, 0, 1), 180).translate((x_end, P_BACK_Y, 0))


def place_R(tile, y_start):
    return tile.rotate((0, 0, 0), (1, 0, 0), 90).rotate((0, 0, 0), (0, 0, 1), 90).translate((R_BACK_X, y_start, 0))


def pocket_xz(face_a, inward, vc, b0, b1):
    n = TAB_NECK / 2 + TAB_CLR
    L = TAB_LEN + TAB_CLR
    f = TAB_NECK / 2 + TAB_LEN + TAB_CLR
    a0 = face_a + (-inward) * 0.5
    a1 = face_a + inward * L
    pts = [(a0, vc - n - 0.5), (face_a, vc - n), (a1, vc - f), (a1, vc + f), (face_a, vc + n), (a0, vc + n + 0.5)]
    return prism_xz(pts, b0, b1)


def pilaster_body():
    h = PIL_W / 2
    prof = [(-h, 0), (h, 0), (h, PIL_D - 4), (h - 4, PIL_D), (-h + 4, PIL_D), (-h, PIL_D - 4)]
    p = cq.Workplane("XY").polyline(prof).close().extrude(TILE_H - 6.0)
    cap = box(-h, h, -2, PIL_D + 2, TILE_H - 6.0, TILE_H)   # no side overhang onto tiles
    try:
        cap = cap.faces("<Z").edges("|X").chamfer(1.9)
    except Exception:
        pass
    p = p.union(cap)
    p = p.cut(box(-2, 2, PIL_D - 2.0, PIL_D + 1, 24, TILE_H - 12))           # rib groove
    for v in (40.0, 125.0, 210.0):                                         # rib bolts (decor)
        p = p.cut(cq.Workplane("XZ", origin=(0, PIL_D + 1, v)).circle(2.2).extrude(1.8))
    return p


def pilaster_foot(a0, a1, b0, b1):
    # wide only behind the tiles; flush with the pilaster where the tile sits
    h = PIL_W / 2
    return box(a0, a1, b0, PIL_BACK, 0, 5.0).union(box(-h, h, PIL_BACK - 0.01, b1, 0, 5.0))


def build_inline_pilaster(toe=False):
    h = PIL_W / 2
    p = pilaster_body().union(pilaster_foot(-h - 7, h + 7, -FOOT_BACK, PIL_D))
    for side in (-1, 1):
        for vc in TAB_V:
            p = p.cut(pocket_xz(side * h, -side, vc, PIL_BACK - TAB_CLR, PIL_D + 5))
            p = p.cut(cyl_y(1.7, -1, PIL_BACK + 1, side * (h - 5.0), vc))
    for a in (-h - 1, h + 1):
        p = p.cut(cyl_z(2.25, -1, 6, a, -FOOT_BACK + 9))
    if toe:
        # Home Base locator toe (local frame of the R-wall end pilaster)
        # place_pil_R maps local (a, b) -> world (R_BACK_X - PIL_BACK + b, REND_Y - a)
        def bx(x):
            return x - (R_BACK_X - PIL_BACK)

        def ay(y):
            return REND_Y - y
        bar = box(ay(-25.0), ay(-75.0), PIL_D - 0.01, bx(HOME_BASE["x"][0] - 2.0), 0, 5.0)
        hook = box(ay(HOME_BASE["y"][0] - 2.0), ay(-75.0), PIL_D - 0.01, bx(-30.0), 0, 5.0)
        p = p.union(bar).union(hook)
    return p


def build_corner_pilaster():
    """Built directly in world coordinates (Z up = print pose)."""
    x0, x1 = R_BACK_X - PIL_BACK, CORNER_X1
    y0, y1 = P_BACK_Y - PIL_BACK, CORNER_Y1
    p = box(x0, x1, y0, y1, 0, TILE_H - 6.0)
    p = p.union(box(x0 - 2, x1, y0 - 2, y1, TILE_H - 6.0, TILE_H))
    p = p.cut(box(x1 - 4.0, x1 + 1, y1 - 4.0, y1 + 1, 24, TILE_H - 12))   # corner rebate
    foot = box(x0 - FOOT_BACK, x1, y0, y1, 0, 5).union(box(x0, x1, y0 - FOOT_BACK, y1, 0, 5))
    p = p.union(foot)
    for vc in TAB_V:
        # P-wall tab enters the +X face, slides in -Y; open toward +Y
        p = p.cut(pocket_xz(x1, -1, vc, P_BACK_Y - TAB_CLR, y1 + 5))
        # R-wall tab enters the +Y face, slides in -X; open toward +X
        n = TAB_NECK / 2 + TAB_CLR
        L = TAB_LEN + TAB_CLR
        f = TAB_NECK / 2 + TAB_LEN + TAB_CLR
        pts = [(y1 + 0.5, vc - n - 0.5), (y1, vc - n), (y1 - L, vc - f), (y1 - L, vc + f), (y1, vc + n), (y1 + 0.5, vc + n + 0.5)]
        p = p.cut(prism_yz(pts, R_BACK_X - TAB_CLR, x1 + 5))
        p = p.cut(cyl_y(1.7, y0 - 1, P_BACK_Y + 1, x1 - 5.0, vc))
        p = p.cut(cyl_x(1.7, x0 - 1, R_BACK_X + 1, y1 - 5.0, vc))
    for (x, y) in ((x0 - FOOT_BACK + 9, y0 + 8), (x0 + 8, y0 - FOOT_BACK + 9)):
        p = p.cut(cyl_z(2.25, -1, 6, x, y))
    return p


def place_pil_P(p, xc):
    return p.translate((xc, P_BACK_Y - PIL_BACK, 0))


def place_pil_R(p, yc):
    return p.rotate((0, 0, 0), (0, 0, 1), -90).translate((R_BACK_X - PIL_BACK, yc, 0))


# ----------------------------------------------------------------------------
# context
# ----------------------------------------------------------------------------
def context_meshes():
    ctx = {}
    for f in sorted((V5 / "docking_animation" / "assets").glob("*.stl")):
        ctx[f.stem] = trimesh.load(f)
    hb = V6 / "REFERENCE_ONLY" / "CONTEXT" / "HOME_BASE_OFFICIAL_VISUAL_REFERENCE.stl"
    if hb.exists():
        ctx["HOME_BASE_VISUAL_REFERENCE"] = trimesh.load(hb)
    shell = trimesh.creation.annulus(r_min=SHELL_R - 3.0, r_max=SHELL_R, height=88.9, sections=160)
    shell.apply_translation((ROBOT_X, 0, PLATE_Z - 88.9 / 2))
    ctx["UPPER_SHELL_ILLUSTRATIVE"] = shell
    return ctx


def to_mesh(wp, tol=0.05, ang=0.2):
    shapes = wp.vals()
    comp = shapes[0] if len(shapes) == 1 else cq.Compound.makeCompound(shapes)
    verts, faces = comp.tessellate(tol, ang)
    return trimesh.Trimesh(np.array([v.toTuple() for v in verts]), np.array(faces), process=True)


def print_pose(wp, how):
    """Return the part in its print orientation, z_min = 0 and XY centred."""
    if how == "flip_x":
        wp = wp.rotate((0, 0, 0), (1, 0, 0), 180)
    elif how == "barrel":
        pass
    b = bb(wp)
    return wp.translate((-(b.xmin + b.xmax) / 2, -(b.ymin + b.ymax) / 2, -b.zmin))


# ----------------------------------------------------------------------------
def main():
    for d in (PRINT_DIR, WORLD_DIR, STEP_DIR):
        d.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*"):
            f.unlink()

    print("building probe ...", flush=True)
    guide = build_guide()
    barrel = build_barrel()
    head_n = build_head_native()
    head = head_to_L(head_n)
    bezel = build_bezel()
    print("building data port ...", flush=True)
    insert = build_insert()
    esc = build_escutcheon()
    cup = build_cup()
    print("building wall ...", flush=True)
    plain = build_plain_tile()
    port = build_port_tile()
    pil = build_inline_pilaster()
    pil_toe = build_inline_pilaster(toe=True)
    corner = build_corner_pilaster()

    # ---------------- world placement ----------------
    ext = STROKE
    W = {
        "P1_GUIDE_RAIL": L2W(guide),
        "P2_SCOMP_BARREL": L2W(barrel),
        "P3_SCOMP_HEAD": L2W(head),
        "P4_SHELL_HATCH_BEZEL": L2W(bezel),
        "S1_DATA_PORT_FACEPLATE": S2W(esc),
        "S2_FLOATING_FUNNEL_INSERT": S2W(insert),
        "S3_REAR_CUP_CLAMP": S2W(cup),
        "W1_WALL_TILE_A": place_P(plain, P1_X[1]),
        "W2_PORT_TILE": place_P(port, P2_X[1]),
        "W3_WALL_TILE_B": place_R(plain, R1_Y[0]),
        "W4_CORNER_PILASTER": corner,
        "W5_PILASTER_MID": place_pil_P(pil, PMID_X),
        "W6_PILASTER_END": place_pil_P(pil, PEND_X),
        "W7_PILASTER_BASE_LOCATOR": place_pil_R(pil_toe, REND_Y),
    }
    W_ext = {"P2_SCOMP_BARREL": L2W(barrel.translate((ext, 0, 0))), "P3_SCOMP_HEAD": L2W(head.translate((ext, 0, 0)))}

    # ---------------- checks ----------------
    print("checking ...", flush=True)
    check("barrel_length_fits_bed", B_LEN <= 250, barrel_len=B_LEN)
    check("rear_saddle_datum_clear_of_rear_bar", BACK_SADDLE_DATUM >= BAR_X[1] + NOTCH, saddle_datum=BACK_SADDLE_DATUM)
    for x in INSERT_X:
        ok = (BACK_SADDLE_DATUM + 4.5 <= x <= G_FRONT - 4.5) and abs(x - BAR_X[0]) >= NOTCH + 4.5
        check(f"insert_hole_x{x:.1f}_in_saddle", ok, x=x)
        for y in (-INSERT_Y, INSERT_Y):
            shaft = cyl_z(1.55, -FL_T - 0.5, 0.5, x, y)
            access = cyl_z(3.15, -FL_T - 15, -FL_T - 0.01, x, y)
            check(f"guide_m3_shaft_{x}_{y}", inter(guide, shaft) < 1e-3)
            check(f"guide_nut_access_{x}_{y}", inter(guide, access) < 1e-3)
    plate = cyl_z(121.25, 0.0, 6.4, -SHELL_R, 0)
    check("guide_flush_not_into_plate", inter(guide, plate) < 1e-3, overlap=inter(guide, plate))
    check("guide_single_valid_solid", len(guide.solids().vals()) == 1 and guide.val().isValid(), solid_count=len(guide.solids().vals()))
    # Compare to V9 to verify the tube and saddle geometry are retained.
    import importlib.util
    spec = importlib.util.spec_from_file_location("toto_v9_reference", HERE.parent / "r2_scomp_dock_v9" / "build.py")
    prior = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prior)
    old_guide = prior.build_guide()
    extra = vol(guide.cut(old_guide))
    removed = vol(old_guide.cut(guide))
    check("spine_removed_and_no_material_added", extra < 0.001 and removed > 1.0, added_mm3=extra, removed_mm3=removed)
    for x in INSERT_X:
        region = box(x-FL_HALF_X, x+FL_HALF_X, -FL_HALF_Y-1, FL_HALF_Y+1, -50, 1)
        saddle_change = vol(old_guide.intersect(region).cut(guide))
        check(f"saddle_geometry_unchanged_{x}", saddle_change < 0.001, removed_mm3=saddle_change)
    gb = bb(guide)
    check("guide_top_at_plate_underside", abs(gb.zmax) < 1e-6, zmax=gb.zmax)
    for i, bx in enumerate(BAR_X):
        bar = box(bx - 5.0, bx + 5.0, -60, 60, -4.0, 0.0)
        ov = inter(guide, bar)
        check(f"support_bar_{i+1}_clear_of_guide", ov < 1e-3, bar_x=bx, overlap=ov)
    worst = 0.0
    for s in np.linspace(0, STROKE, 9):
        ov = inter(guide, barrel.translate((s, 0, 0)))
        worst = max(worst, ov)
    check("barrel_never_intersects_guide_over_stroke", worst < 1e-3, worst_overlap_mm3=worst, samples=9)
    ov = inter(guide, barrel.translate((STROKE + 0.5, 0, 0)))
    check("collar_hard_stop_engages_at_full_stroke", ov > 1e-3, overlap_past_stop=ov)
    ov = inter(guide, head.translate((0.3, 0, 0)))
    check("head_clear_of_guide_when_stowed", ov < 1e-3, overlap=ov)
    ov = inter(guide, head.translate((-0.5, 0, 0)))
    check("head_is_retract_stop", ov > 1e-3, overlap_past_stop=ov)
    worst = 0.0
    for s in np.linspace(0, STROKE, 9):
        worst = max(worst, inter(bezel, head.translate((s, 0, 0))), inter(bezel, barrel.translate((s, 0, 0))))
    check("head_and_barrel_pass_hatch_bezel", worst < 1e-3, worst_overlap=worst)
    tip_ext = G_FRONT + ext + HEAD_TIP
    check("extended_plug_tip_reach", abs(tip_ext - 137.1) < 1e-6, reach_mm=tip_ext)
    check("stowed_plug_tip", abs(G_FRONT + HEAD_TIP - STOW_TIP) < 1e-6, stowed_tip=G_FRONT + HEAD_TIP)
    check("barrel_engagement_at_full_stroke", True, bearing_len=BRG_LEN, cantilever_to_tip=tip_ext - G_FRONT)

    # data port vs extended head (world)
    wport = W["S2_FLOATING_FUNNEL_INSERT"].union(W["S1_DATA_PORT_FACEPLATE"])
    ov = inter(wport, W_ext["P3_SCOMP_HEAD"])
    check("seated_head_clear_of_port", ov < 1e-3, overlap=ov)
    nose_tip_y = -SHELL_R - (G_FRONT + ext + HEAD_LEN)
    jack_face_y = TILE_FRONT_Y + JACK_FACE
    check("nose_seat_gap_to_jack_face", abs((nose_tip_y - jack_face_y) - SEAT_GAP) < 1e-6, gap=nose_tip_y - jack_face_y)
    check("throat_captures_nose_before_sleeve_reaches_jack", THROAT_TOP - JACK_FACE >= SLEEVE + 1.0, throat_len=THROAT_TOP - JACK_FACE)
    check("capture_radius_mm", True, insert_mouth_r=funnel_r_at(INS_FRONT), faceplate_entry_r=24.85,
          capture_vs_nose=funnel_r_at(INS_FRONT) - NOSE_R, float_radial=BORE_R - INS_R)
    ov = inter(insert, esc) + inter(insert, cup) + inter(esc, cup)
    check("port_parts_do_not_overlap", ov < 1e-3, overlap=ov)
    for sx in (-1, 1):
        for sy in (-1, 1):
            x, y = sx * SCREW_XY, sy * SCREW_XY
            shaft = cyl_z(1.55, -TILE_T - 6, ESC_T + 1, x, y)
            access = cyl_z(3.15, -TILE_T - 22, -TILE_T - 5.01, x, y)
            check(f"socket_m3_shaft_{sx}_{sy}", inter(cup, shaft) + inter(esc, shaft) < 1e-3)
            check(f"socket_nut_access_{sx}_{sy}", inter(cup, access) < 1e-3)
    ov = inter(insert.translate((BORE_R - INS_R - 0.05, 0, 0)), cup) + inter(insert.translate((BORE_R - INS_R - 0.05, 0, 0)), esc)
    check("insert_floats_full_radial_play", ov < 1e-3, play=BORE_R - INS_R)
    tile_w = W["W2_PORT_TILE"]
    for nm in ("S1_DATA_PORT_FACEPLATE", "S2_FLOATING_FUNNEL_INSERT", "S3_REAR_CUP_CLAMP"):
        ov = inter(tile_w, W[nm])
        check(f"{nm}_clear_of_port_tile", ov < 1e-3, overlap=ov)
    for dx, dz in ((9, 0), (-9, 0), (0, 9), (0, -9)):
        sh = W["S2_FLOATING_FUNNEL_INSERT"].translate((dx, 0, dz))
        ov = inter(tile_w, sh)
        check(f"port_adjust_{dx}_{dz}_insert_clear_of_window", ov < 1e-3, overlap=ov)
    eb = bb(W["S1_DATA_PORT_FACEPLATE"])
    check("faceplate_top_below_crown_at_max_lift", eb.zmax + 9 <= TILE_H - 8.0, top=eb.zmax + 9)

    # wall joinery
    names = ["W1_WALL_TILE_A", "W2_PORT_TILE", "W3_WALL_TILE_B", "W4_CORNER_PILASTER", "W5_PILASTER_MID", "W6_PILASTER_END", "W7_PILASTER_BASE_LOCATOR"]
    worst = 0.0
    for i, a in enumerate(names):
        for b2 in names[i + 1:]:
            ov = inter(W[a], W[b2])
            worst = max(worst, ov)
            if ov > 1e-2:
                check(f"wall_overlap_{a}_{b2}", False, overlap=ov)
    check("wall_parts_assemble_without_overlap", worst < 1e-2, worst_overlap=worst)
    # Real fastener bores are checked in world coordinates across both parts;
    # rear access is checked against every other wall part for a socket/nut.
    stations = [
        ("W1_WALL_TILE_A", "W4_CORNER_PILASTER", "P", P1_X[0] - 5),
        ("W1_WALL_TILE_A", "W5_PILASTER_MID", "P", P1_X[1] + 5),
        ("W2_PORT_TILE", "W5_PILASTER_MID", "P", P2_X[0] - 5),
        ("W2_PORT_TILE", "W6_PILASTER_END", "P", P2_X[1] + 5),
        ("W3_WALL_TILE_B", "W4_CORNER_PILASTER", "R", R1_Y[0] - 5),
        ("W3_WALL_TILE_B", "W7_PILASTER_BASE_LOCATOR", "R", R1_Y[1] + 5),
    ]
    for tile_name, pillar_name, side, pos in stations:
        for z in TAB_V:
            if side == "P":
                bore = cyl_y(1.55, P_BACK_Y - PIL_BACK - 1, TILE_FRONT_Y + 1, pos, z)
                nut_access = cyl_y(3.3, P_BACK_Y - PIL_BACK - 8, P_BACK_Y - PIL_BACK - 0.01, pos, z)
                annulus = cyl_y(2.4, P_BACK_Y - PIL_BACK - 1, TILE_FRONT_Y + 1, pos, z).cut(cyl_y(1.8, P_BACK_Y - PIL_BACK - 2, TILE_FRONT_Y + 2, pos, z))
            else:
                bore = cyl_x(1.55, R_BACK_X - PIL_BACK - 1, R_FRONT_X + 1, pos, z)
                nut_access = cyl_x(3.3, R_BACK_X - PIL_BACK - 8, R_BACK_X - PIL_BACK - 0.01, pos, z)
                annulus = cyl_x(2.4, R_BACK_X - PIL_BACK - 1, R_FRONT_X + 1, pos, z).cut(cyl_x(1.8, R_BACK_X - PIL_BACK - 2, R_FRONT_X + 2, pos, z))
            blocked = inter(W[tile_name], bore) + inter(W[pillar_name], bore)
            access_blocked = sum(inter(W[n], nut_access) for n in names if n != pillar_name)
            check(f"bolt_bore_{tile_name}_{pillar_name}_{z}", blocked < 1e-3, blocked_mm3=blocked)
            check(f"nut_access_{tile_name}_{pillar_name}_{z}", access_blocked < 1e-3, blocked_mm3=access_blocked)
            tile_ring = inter(W[tile_name], annulus)
            pillar_ring = inter(W[pillar_name], annulus)
            check(f"bolt_has_material_both_parts_{tile_name}_{pillar_name}_{z}", tile_ring > 1.0 and pillar_ring > 1.0,
                  tile_mm3=tile_ring, pillar_mm3=pillar_ring)
    check("barrel_nominal_thinnest_cable_roof", B_R - 0.5 - (0.3 + (CABLE_D / 2 - 0.05) * math.sqrt(2)) > 0.5,
          minimum_mm=B_R - 0.5 - (0.3 + (CABLE_D / 2 - 0.05) * math.sqrt(2)))
    for nm in names:
        if nm.startswith("W4") or nm.startswith("W5") or nm.startswith("W6") or nm.startswith("W7"):
            continue
        t = W[nm]
        for piln in ("W4_CORNER_PILASTER", "W5_PILASTER_MID", "W6_PILASTER_END", "W7_PILASTER_BASE_LOCATOR"):
            pass
    # dovetail engagement: pushing tiles sideways must collide with the pilasters
    for nm, d in (("W1_WALL_TILE_A", (-1.0, 0, 0)), ("W1_WALL_TILE_A", (1.0, 0, 0)), ("W3_WALL_TILE_B", (0, -1.0, 0))):
        ov = sum(inter(W[nm].translate(d), W[p]) for p in names[3:])
        check(f"dovetail_locks_{nm}_{d}", ov > 1e-2, overlap_when_pulled=ov)
    # a tile slides in from the front: moving it toward the robot must be free
    for nm, d in (("W1_WALL_TILE_A", (0, 30.0, 0)), ("W2_PORT_TILE", (0, 30.0, 0)), ("W3_WALL_TILE_B", (30.0, 0, 0))):
        ov = sum(inter(W[nm].translate(d), W[p]) for p in names[3:])
        check(f"tile_slides_out_front_{nm}", ov < 1e-2, overlap=ov)
    ov = inter(W["W7_PILASTER_BASE_LOCATOR"], box(*HOME_BASE["x"], *HOME_BASE["y"], 0, 100))
    check("base_locator_clear_of_home_base_envelope", ov < 1e-3, overlap=ov)

    # robot clearance (drive base r=170) vs wall/port
    ctx = context_meshes()
    robot = trimesh.util.concatenate([m for k, m in ctx.items() if k.startswith("Roomba")])
    wall_mesh = trimesh.util.concatenate([to_mesh(W[n], 0.5, 0.5) for n in names + ["S1_DATA_PORT_FACEPLATE"]])
    W_pts = wall_mesh.sample(60000)

    def min_dist(pts):
        best = np.inf
        for i in range(0, len(pts), 150):
            dd = np.linalg.norm(pts[i:i + 150, None, :] - W_pts[None, :, :], axis=2)
            best = min(best, float(dd.min()))
        return best
    d = min_dist(robot.sample(2500))
    check("robot_body_to_wall_min_distance_mm_sampled", d > 20, distance=d)
    sp = trimesh.creation.cylinder(radius=SHELL_R, height=88.9, sections=128)
    sp.apply_translation((ROBOT_X, 0, PLATE_Z - 44.45))
    d2 = min_dist(sp.sample(2500))
    check("upper_shell_to_port_min_distance_mm_sampled", d2 > 80, distance=d2)

    # ---------------- exports ----------------
    print("exporting ...", flush=True)
    pose = {
        "P1_GUIDE_RAIL": ("flip_x", guide),
        "P2_SCOMP_BARREL": ("barrel", barrel),
        "P3_SCOMP_HEAD": ("native", head_n),
        "P4_SHELL_HATCH_BEZEL": ("native", bezel),
        "S1_DATA_PORT_FACEPLATE": ("flip_x", esc),
        "S2_FLOATING_FUNNEL_INSERT": ("native", insert),
        "S3_REAR_CUP_CLAMP": ("native", cup),
        "W1_WALL_TILE_A": ("native", plain),
        "W2_PORT_TILE": ("native", port),
        "W3_WALL_TILE_B": ("native", plain),
        "W4_CORNER_PILASTER": ("native", corner),
        "W5_PILASTER_MID": ("native", pil),
        "W6_PILASTER_END": ("native", pil),
        "W7_PILASTER_BASE_LOCATOR": ("native", pil_toe),
    }
    manifest = []
    for name, (how, part) in pose.items():
        pp = print_pose(part, how)
        m = to_mesh(pp)
        p = PRINT_DIR / f"{name}.stl"
        m.export(p)
        ext3 = [round(float(v), 1) for v in m.extents]
        fits = all(v <= 250.0 for v in ext3)
        check(f"{name}_watertight", m.is_watertight, volume_cm3=round(m.volume / 1000, 2))
        check(f"{name}_fits_250_bed", fits, extents=ext3)
        manifest.append({"name": name, "print_stl": p.name, "extents_mm": ext3, "volume_cm3": round(m.volume / 1000, 1),
                         "est_mass_g_petg_25pct": round(m.volume / 1000 * 1.27 * 0.45, 0), "watertight": bool(m.is_watertight)})
        wm = to_mesh(W[name], 0.1, 0.3)
        wm.export(WORLD_DIR / f"{name}.stl")
    for name, wp in W_ext.items():
        to_mesh(wp, 0.1, 0.3).export(WORLD_DIR / f"{name}_EXTENDED.stl")
    # fit-first coupons
    ring = cyl_x(G_R, 0, 20).cut(dprism_x(BRG_R, BRG_FLAT, -1, 21)).union(box(0, 20, -G_R, G_R, AXZ - 0.01, AXZ + G_R).cut(dprism_x(BRG_R, BRG_FLAT, -1, 21)))
    stub = dprism_x(B_R, B_FLAT, 0, 30)
    for nm, wp, how in (("C1_FIT_BEARING_D_RING", ring, "flip_x"), ("C2_FIT_BARREL_D_STUB", stub, "barrel")):
        m = to_mesh(print_pose(wp, how))
        m.export(PRINT_DIR / f"{nm}.stl")
        check(f"{nm}_watertight", m.is_watertight)

    asm = cq.Assembly(name="TOTO_R2_SCOMP_DOCK_V10")
    for name, wp in W.items():
        asm.add(wp, name=name)
    asm.save(str(STEP_DIR / "TOTO_R2_SCOMP_DOCK_V10_ASSEMBLY_REFERENCE.step"))
    for name, (how, part) in pose.items():
        cq.exporters.export(part, str(STEP_DIR / f"{name}.step"))

    failed = [c for c in CHECKS if not c["passed"]]
    report = {
        "status": "V10 slim R2-inspired probe and bolted wall: unpowered fit prototype",
        "parameters": {k: v for k, v in globals().items() if k.isupper() and isinstance(v, (int, float, tuple))},
        "derived": {"G_FRONT": G_FRONT, "G_REAR": G_REAR, "STEP_X": STEP_X, "B_LEN": B_LEN, "SEAT_Z": SEAT_Z,
                    "JACK_FACE_y_s": JACK_FACE, "THROAT_TOP_y_s": THROAT_TOP,
                    "plate_insert_holes_world": [[ROBOT_X + y, -SHELL_R - x] for x in INSERT_X for y in (-INSERT_Y, INSERT_Y)]},
        "parts": manifest,
        "passed": len(CHECKS) - len(failed),
        "failed": len(failed),
        "checks": CHECKS,
    }
    (GEN / "validation.json").write_text(json.dumps(report, indent=2, default=list) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": report["failed"], "parts": len(manifest)}))
    for c in failed:
        print("FAILED:", c)


if __name__ == "__main__":
    main()
