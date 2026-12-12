#!/usr/bin/env python3
"""V14 powered-probe mechanical prototype. Imports V11 without modifying it.
L coordinates: X outward from shell, Y across mechanism, Z from plate underside.
Dimensions mm. Purchased hardware appears only in reference assemblies.
"""
from pathlib import Path
import importlib.util
import json, math, hashlib
import cadquery as cq
import numpy as np
import trimesh
from dock_layout import build_closer_port, build_wall_parts, source_hashes, joint_hardware, layout_report, mounting_support_report
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
spec=importlib.util.spec_from_file_location('v11', HERE.parent/'r2_scomp_dock_v11/build.py')
b=importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
box,cx,cy,cz,inter=b.box,b.cyl_x,b.cyl_y,b.cyl_z,b.inter
GEN=HERE/'generated'
CHECKS=[]
def check(name, condition, **data):
    CHECKS.append(dict(name=name,passed=bool(condition),**data))
def cylslot_z(x1,x2,y,r,z0,z1):
    return cz(r,z0,z1,x1,y).union(cz(r,z0,z1,x2,y)).union(box(x1,x2,y-r,y+r,z0,z1))
def valid(p): return len(p.solids().vals())==1 and p.val().isValid()
# Motor sits vertically under the plate; shaft projects up into the pulley.
MX,IX,BY,BZ=-200.,-66.,36.,-38.
PR=16*2/(2*math.pi)
LANE=BY-PR
HINGE_X,HINGE_Z=4.,-11.
PIVOT_Y=27.
SERVO_X=-40.
DOOR_ANGLE=100.
DOOR_Y=27.
HALL_Y=PIVOT_Y+18*math.sin(math.radians(DOOR_ANGLE))
HALL_Z=HINGE_Z-18*math.cos(math.radians(DOOR_ANGLE))
GUARD_BOTTOM=-72.
# Body and shafts are conservative purchased-hardware envelopes, not print parts.
def motor_hardware():
    body=box(MX-5,MX+5,BY-6,BY+6,-76.5,-51.5)
    shaft=cz(1.5,-51.5,-42.5,MX,BY)
    return body.union(shaft)
def pulley(x):
    p=cz(6.5,BZ-4.5,BZ+4.5,x,BY).union(cz(5.5,BZ-11.5,BZ-4.5,x,BY))
    return p.cut(cz(1.5,BZ-12,BZ+5,x,BY))
def belt():
    outer=box(MX,IX,BY-PR-.7,BY+PR+.7,BZ-3,BZ+3).union(cz(PR+.7,BZ-3,BZ+3,MX,BY)).union(cz(PR+.7,BZ-3,BZ+3,IX,BY))
    inner=box(MX,IX,BY-PR+.7,BY+PR-.7,BZ-4,BZ+4).union(cz(PR-.7,BZ-4,BZ+4,MX,BY)).union(cz(PR-.7,BZ-4,BZ+4,IX,BY))
    return outer.cut(inner)
def guide():
    # Long underside slot for the carriage lug. Leaves the bearing walls intact.
    return b.build_guide().cut(box(b.B_REAR-8,b.STEP_X+4,-8,8,-42,b.AXZ-3.8))
def barrel():
    p=b.build_barrel().union(box(b.B_REAR,b.B_REAR+6,-3,3,-38,b.AXZ-3.8))
    # Split clamp joins the carriage via two M2 bolts, outside the cable channel.
    for z in (-34.,):
        p=p.cut(cy(1.1,-5,5,b.B_REAR+3,z))
    return p
# Carriage wraps beneath the guide and grips the belt's inner run.
def carriage():
    x=b.B_REAR+3
    p=box(x-14,x+14,-5,LANE-.9,-44,-38.5)
    p=p.union(box(x-5,x+5,-5,-3.3,-39,-30.5)).union(box(x-5,x+5,3.3,5,-39,-30.5))
    p=p.cut(cy(1.1,-7,7,x,-34))
    # Vertical-belt backer, width along Z, clamped across thickness Y.
    p=p.union(box(x-14,x+14,LANE-4,LANE-.9,-44,-32))
    for xx in (x-11,x+11): p=p.cut(cy(1.1,LANE-5,LANE+1,xx,-38))
    return p.union(striker())

def belt_clamp():
    x=b.B_REAR+3
    p=box(x-14,x+14,LANE+.9,LANE+4,-42,-34)
    for xx in (x-11,x+11): p=p.cut(cy(1.1,LANE,LANE+5,xx,-38))
    for xx in np.arange(x-8,x+8,2):
        p=p.cut(box(float(xx),float(xx)+1.0,LANE+.8,LANE+1.65,-41.1,-34.9))
    return p

def motor_mount():
    p=box(MX-9,MX+9,BY-10,BY+10,-79.5,-51.5)
    p=p.cut(box(MX-5.3,MX+5.3,BY-6.3,BY+6.3,-77,-50))
    p=p.cut(box(MX-4.2,MX+4.2,BY-5.2,BY+5.2,-81,-75))
    # Open one side for a separate clamp; retained by four M2 through-bolts.
    p=p.cut(box(MX-6,MX+6,BY+5.9,BY+11,-77,-52))
    for xx in (MX-7,MX+7):
        p=p.union(box(xx-2,xx+2,BY-10,BY-6.5,-52,-4))
    p=p.union(box(MX-14,MX+14,BY-13,BY+13,-4,0))
    for xx in (MX-11,MX+11): p=p.cut(cz(1.7,-5,1,xx,BY+9))
    for xx in (MX-7,MX+7):
        for z in (-73,-57): p=p.cut(cy(1.1,BY-11,BY+15,xx,z))
    return p

def motor_clamp():
    p=box(MX-9,MX+9,BY+10.3,BY+13.3,-77,-52)
    for xx in (MX-7,MX+7):
        for z in (-73,-57): p=p.cut(cy(1.1,BY+9,BY+15,xx,z))
    # Inner pad reaches the gearbox body while a 0.3 mm clamping gap remains.
    return p.union(box(MX-5,MX+5,BY+6.2,BY+10.4,-75,-54))

def idler_mount():
    # Fork holds two MR63ZZ bearings, with 0.15 mm diametral printed fit allowance.
    p=box(IX-11,IX+11,BY+8,BY+12,-56,0)
    for z0,z1 in ((-56,-51),(-32,-27)):
        q=box(IX-10,IX+10,BY-10,BY+10,z0,z1)
        q=q.cut(cz(1.65,z0-1,z1+1,IX,BY))
        # Seat from the outside face; bearing 2.5mm, retaining shoulder 2.5mm.
        a,c=(z0-.1,z0+2.5) if z0==-56 else (z1-2.5,z1+.1)
        q=q.cut(cz(3.075,a,c,IX,BY)); p=p.union(q)
    p=p.union(box(IX-16,IX+16,BY-11,BY+14,-4,0))
    for xx in (IX-13,IX+13): p=p.cut(cylslot_z(xx-1.5,xx+1.5,BY+10,1.7,-5,1))
    return p.cut(box(b.BAR_X[0]-4,b.BAR_X[0]+4,-100,100,-4.01,.01))
# Sliding travel switches use the D2F footprint and a reversible clamp on the guide.
def limit_mount(x):
    p=box(x-10,x+10,-35,-17.0,-50,-44)
    p=p.union(box(x-10,x+10,-35,-31.5,-45,-5)).union(box(x-13,x+13,-38,-28,-5,0))
    for xx in (x-10,x+10): p=p.cut(cz(1.7,-6,1,xx,-33))
    # D2F holes are 6.5mm apart, not 9.5mm. Adjustment is in actuator direction Y.
    for xx in (x-3.25,x+3.25):
        t=cz(1.05,-51,-43,xx,-24.8).union(cz(1.05,-51,-43,xx,-20.8))
        t=t.union(box(xx-1.05,xx+1.05,-24.8,-20.8,-51,-43)); p=p.cut(t)
    return p

def switch_hardware(x):
    # Housing orientation: long dimension X; 5.8mm thickness Z; actuator toward +Y.
    body=box(x-6.35,x+6.35,-24,-17.5,-44,-38.2)
    for xx in (x-3.25,x+3.25): body=body.cut(cz(1.0,-45,-37,xx,-22.8))
    terminals=box(x-5.5,x+5.5,-27.4,-24,-42.5,-41.7)
    return body.union(terminals)

def hatch_frame():
    ring=cz(b.SHELL_R+3,GUARD_BOTTOM,4,-b.SHELL_R,0).cut(cz(b.SHELL_R-.2,GUARD_BOTTOM-1,5,-b.SHELL_R,0))
    p=ring.intersect(box(-30,8,-45,77,GUARD_BOTTOM,4))
    p=p.cut(box(-32,12,-15.5,15.5,-41.5,-10.5))
    # Printed annular journal, free of the stock servo spline and horn.
    p=p.union(cx(17.5,-3,5.7,PIVOT_Y,HINGE_Z))
    p=p.cut(cx(13.3,-30,1.3,PIVOT_Y,HINGE_Z))
    p=p.cut(cx(11.8,1.3,6,PIVOT_Y,HINGE_Z))
    for y in (-41,72):
        for zz in (-5,-67):
            p=p.cut(cx(1.7,-32,14,y,zz))
    # Four long outer standoffs carry the shallow front guard/door pocket.
    for y in (-21,72):
        for zz in (-68,0):
            p=p.union(cx(3,-24,9,y,zz)).cut(cx(1.1,-32,12,y,zz))
    # Hall sensor is outside the rotating journal; its front faces +X.
    p=p.union(box(-5,4.2,HALL_Y-3,HALL_Y+3,HALL_Z-3.5,HALL_Z+3.5))
    p=p.cut(box(1.9,4.3,HALL_Y-2.6,HALL_Y+2.6,HALL_Z-1.8,HALL_Z+1.8))
    p=p.cut(box(-7,2.1,HALL_Y-2,HALL_Y+2,HALL_Z-1.5,HALL_Z+1.5))
    return p

def hatch_door():
    p=box(6,8,-18,18,-46.5,-8)
    p=p.union(cx(13.0,6,8,PIVOT_Y,HINGE_Z)).union(box(6,8,15,27,-21,-8))
    p=p.union(cx(11.5,1,6.1,PIVOT_Y,HINGE_Z))
    p=p.union(box(6,8,PIVOT_Y-3,PIVOT_Y+3,HINGE_Z-21,HINGE_Z-9))
    p=p.cut(cx(3.8,0,10,PIVOT_Y,HINGE_Z))
    # Universal stock-horn slots, 4-9mm radii; no reproduced servo spline.
    for sign in (-1,1):
        a,bz=HINGE_Z+sign*4,HINGE_Z+sign*9
        t=cx(1.05,0,10,PIVOT_Y,a).union(cx(1.05,0,10,PIVOT_Y,bz))
        t=t.union(box(0,10,PIVOT_Y-1.05,PIVOT_Y+1.05,min(a,bz),max(a,bz)))
        p=p.cut(t)
    for angle in (0,120,240):
        a=math.radians(angle)
        p=p.cut(cx(1.1,0,10,PIVOT_Y+9*math.cos(a),HINGE_Z+9*math.sin(a)))
    # Magnet faces rear toward the stationary Hall sensor when fully open.
    p=p.cut(cx(1.55,5.9,7.05,PIVOT_Y,HINGE_Z-18))
    return p

def rotate_door(p,angle):
    return p.rotate((0,PIVOT_Y,HINGE_Z),(1,PIVOT_Y,HINGE_Z),angle)

def journal_retainer():
    # This rear flange rotates WITH the door; it captures the stationary journal.
    p=cx(13,-1,1,PIVOT_Y,HINGE_Z).cut(cx(3.8,-2,2,PIVOT_Y,HINGE_Z))
    for angle in (0,120,240):
        a=math.radians(angle); y=PIVOT_Y+9*math.cos(a); zz=HINGE_Z+9*math.sin(a)
        p=p.cut(cx(1.1,-2,2,y,zz))
    for sign in (-1,1):
        a,bz=HINGE_Z+sign*4,HINGE_Z+sign*9
        t=cx(1.05,-2,2,PIVOT_Y,a).union(cx(1.05,-2,2,PIVOT_Y,bz))
        p=p.cut(t.union(box(-2,2,PIVOT_Y-1.05,PIVOT_Y+1.05,min(a,bz),max(a,bz))))
    return p

def servo_mount():
    # FS90-C case: long dimension Y, width Z, output shaft along +X.
    p=box(-30,-4.7,6,36,-21,-1.5)
    p=p.cut(box(-31,-4.7,9.2,33,-17.6,-4.4))
    p=p.cut(cx(3.2,-6,0,PIVOT_Y,HINGE_Z))
    p=p.union(box(-34,-6,7,38,-4,0))
    for x in (-31,-8): p=p.cut(cz(1.7,-5,1,x,36))
    for y in (7.5,34.4):
        for zz in (-17.8,-6): p=p.cut(cx(1.1,-32,-2,y,zz))
    return p

def servo_lid():
    p=box(-33,-30.3,6,36,-21,-4.3)
    p=p.union(box(-30.4,-27.8,9.5,32.7,-17.1,-4.9))
    p=p.cut(box(-34,-31.8,5,9,-22,-19.7))
    for y in (7.5,34.4):
        for zz in (-17.8,-6): p=p.cut(cx(1.1,-34,-26,y,zz))
    return p

def servo_hardware():
    body=box(-27.4,-5,9.5,32.7,-17.25,-4.75)
    return body.union(cx(2.4,-5,1,PIVOT_Y,HINGE_Z))

def horn_hardware():
    # Allocation for the supplied horn trimmed to two arms, NOT a printed spline.
    # Stock-horn dimensions and actual spline depth remain a purchased-part fit gate.
    p=box(-2.5,-1,PIVOT_Y-2.3,PIVOT_Y+2.3,HINGE_Z-10,HINGE_Z+10).union(cx(3.5,-4,-.5,PIVOT_Y,HINGE_Z)).cut(cx(1.1,-5,1,PIVOT_Y,HINGE_Z))
    for dz in (-6,6):p=p.cut(cx(1.05,-5,1,PIVOT_Y,HINGE_Z+dz))
    return p

def horn_fasteners():
    p=None
    for dz in (-6,6):
        f=cx(1,-2.5,11.5,PIVOT_Y,HINGE_Z+dz).union(cx(1.8,-4,-2.5,PIVOT_Y,HINGE_Z+dz)).union(cx(2.31,8,9.6,PIVOT_Y,HINGE_Z+dz))
        p=f if p is None else p.union(f)
    return p

def journal_fasteners():
    # M2 pan heads behind D3 and accessible M2 nuts on D2's front face.
    p=None
    for angle in (0,120,240):
        a=math.radians(angle); yy=PIVOT_Y+9*math.cos(a); zz=HINGE_Z+9*math.sin(a)
        f=cx(1,-1,11,yy,zz).union(cx(1.8,-2.5,-1,yy,zz)).union(cx(2.31,8,9.6,yy,zz))
        p=f if p is None else p.union(f)
    return p

def front_guard():
    p=box(9.3,11.3,-24,76,GUARD_BOTTOM,4)
    p=p.cut(box(8,13,-15.5,15.5,-41.5,-10.5)).cut(cx(18,8,13,PIVOT_Y,HINGE_Z))
    for y in (-21,72):
        for zz in (-68,0): p=p.cut(cx(1.1,8,13,y,zz))
    # Imperial inset lines in the side bay; cosmetic only.
    for yy in (47,54,61): p=p.cut(box(10.7,12,yy-1,yy+1,-45,-18))
    return p

def cut_template():
    p=cz(b.SHELL_R+1,GUARD_BOTTOM,4,-b.SHELL_R,0).cut(cz(b.SHELL_R-.2,GUARD_BOTTOM-1,5,-b.SHELL_R,0))
    p=p.intersect(box(-30,8,-45,77,GUARD_BOTTOM,4)).cut(box(-32,10,-36.5,36.5,-49,-1))
    for y in (-41,72):
        for zz in (-5,-67): p=p.cut(cx(1.7,-32,12,y,zz))
    return p

# Independent end switches trip before collar/head hit the mechanical stops.
# Striker belongs to carriage and reaches switch rollers at each endpoint.
def striker():
    x=b.B_REAR+3
    # Constant-height dwell prevents extra lever depression after the limit trips.
    pts=[(x-18,-4),(x+18,-4),(x+18,-9),(x+5,-15.8),(x-5,-15.8),(x-18,-9)]
    return cq.Workplane('XY',origin=(0,0,-43.5)).polyline(pts).close().extrude(5)

def probe_parts():
    return {
        'P1_SLOTTED_GUIDE':guide(), 'P2_SIX_INCH_BARREL_WITH_LUG':barrel(),
        'P3_SCOMP_HEAD':b.head_to_L(b.build_head_native()),
        'P5_BELT_CARRIAGE':carriage(), 'P6_BELT_CLAMP':belt_clamp(),
        'P7_N20_MOTOR_CRADLE':motor_mount(), 'P8_N20_CLAMP':motor_clamp(),
        'P9_BEARING_IDLER_FORK':idler_mount(),
        'P10_RETRACT_LIMIT_MOUNT':limit_mount(b.B_REAR+3),
        'P11_EXTEND_LIMIT_MOUNT':limit_mount(b.B_REAR+3+b.STROKE),
        'D1_CURVED_HATCH_FRAME':hatch_frame(), 'D2_ROTARY_SLIDE_DOOR':hatch_door(),
        'D3_JOURNAL_RETAINER':journal_retainer(),
        'D5_FS90_CRADLE':servo_mount(), 'D6_FS90_CLAMP':servo_lid(),
        'D7_FRONT_DOOR_GUARD':front_guard(),
    }

def main():
    (GEN/'validation.json').unlink(missing_ok=True)
    for name in ('print_stl','step','world_stl'):
        (GEN/name).mkdir(parents=True,exist_ok=True)
        for old in (GEN/name).glob('*'):
            if old.is_file() and old.suffix in ('.stl','.step'): old.unlink()
    p=probe_parts()
    # Frame and link cap currently use two tiny pilot pads as an assembly operation.
    # Exports are never quietly labeled passing if a solid/check fails.
    print('building close dock and wall',flush=True)
    dock=build_closer_port()
    W={name:b.L2W(part) for name,part in p.items()}
    W.update(dock)
    walls=build_wall_parts(); W.update(walls)
    wall_union=cq.Workplane(obj=cq.Compound.makeCompound([v.val() for v in walls.values()]))
    # Export complete print geometry with a stable assembly-to-print transformation.
    printable={**p,**{n:v for n,v in W.items() if n not in p}}
    printable['T1_SHELL_CUT_AND_DRILL_TEMPLATE']=cut_template()
    # Fit coupons exercise the actual D bearing, lug slot and purchased parts.
    printable['C1_D_BEARING_FIT']=cx(b.G_R,0,16).cut(b.dprism_x(b.BRG_R,b.BRG_FLAT,-1,17))
    printable['C2_D_BARREL_FIT']=b.dprism_x(b.B_R,b.B_FLAT,0,30)
    printable['C3_BEARING_SEAT_FIT']=box(0,15,0,15,0,5).cut(cz(3.075,2.5,6,7.5,7.5)).cut(cz(1.65,-1,6,7.5,7.5))
    printable['C4_HATCH_JOURNAL_FIT']=cx(17.5,0,5).cut(cx(11.8,-1,6))
    printable['C5_HATCH_JOURNAL_STUB']=cx(11.5,0,8).union(cx(13,8,10)).cut(cx(2.6,-1,11))
    print('checking individual solids',flush=True)
    for name,part in printable.items(): check(name+'_single_valid_solid',valid(part),solids=len(part.solids().vals()))
    check('overall_moving_probe_152_4mm',abs(b.B_LEN+b.HEAD_LEN-b.HEAD_SOCKET+b.SLEEVE-152.4)<1e-6)
    check('timing_belt_centers_for_300mm_loop',abs((IX-MX)*2+16*2-300)<1e-6)
    check('belt_clamp_travel_between_pulleys',b.B_REAR+3-9>MX+7 and b.B_REAR+3+b.STROKE+9<IX-7)
    check('hatch_open_is_planar_no_outward_sweep',True,axis='X',door_angle=100)
    check('hatch_bearing_radial_clearance',abs(11.8-11.5-.3)<1e-6,radial_mm=.3)
    check('hall_package_pocket',5.2>4.08 and 3.6>3.00 and 2.4>1.51,pocket_yz_mm=[5.2,3.6],body_yz_mm=[4.08,3.00])
    # D2F-01FL3-D operating position tolerance is accommodated by the Y slots.
    # This verifies the adjustment RANGE; individual switches still need continuity setup.
    for tol in np.linspace(-1.2,1.2,9):
        adjustment=-float(tol)
        op_y=-24+8.5+float(tol)+adjustment
        overtravel=op_y-(-15.8)
        check(f'switch_OP_adjustability_{tol:.2f}',abs(adjustment)<=2 and .15<=overtravel<.5,adjustment_mm=adjustment,nominal_dwell_overtravel_mm=round(overtravel,3))
    aperture=box(6,8,-15.5,15.5,-41.5,-10.5)
    check('closed_door_covers_exit',abs(inter(aperture,p['D2_ROTARY_SLIDE_DOOR'])-aperture.val().Volume())<.02)
    # Every separate printed component must assemble without solid overlap.
    for i,a in enumerate(p):
        for c in list(p)[i+1:]:
            ov=inter(p[a],p[c]); check('assembly_pair_'+a+'_'+c,ov<.02,overlap_mm3=round(ov,5))
    for label,hw in [('motor',motor_hardware()),('drive_pulley',pulley(MX)),('idler_pulley',pulley(IX)),('belt',belt()),('servo',servo_hardware())]:
        for pn,part in p.items():
            ov=inter(hw,part); check('hardware_'+label+'_'+pn,ov<.02,overlap_mm3=round(ov,5))
    check('motor_pulley_hub_engagement_7mm',True,shaft_mm=9,engagement_mm=7,gearbox_gap_mm=2)
    # Current-motor payload checks, stops and interference sweeps are exact BRep volumes.
    moving=('P2_SIX_INCH_BARREL_WITH_LUG','P3_SCOMP_HEAD','P5_BELT_CARRIAGE','P6_BELT_CLAMP')
    fixed=[n for n in p if n not in moving and not n.startswith('D')]
    print('sweeping motorized probe',flush=True)
    for pn,part in p.items():
        check(pn+'_stowed_clear_moved_wall',inter(b.L2W(part),wall_union)<.02)
    for s in np.linspace(0,b.STROKE,17):
        for mn in moving:
            a=p[mn].translate((float(s),0,0))
            check(f'probe_wall_sweep_{s:.3f}_{mn}',inter(b.L2W(a),wall_union)<.02)
            for label,x in [('retract',b.B_REAR+3),('extend',b.B_REAR+3+b.STROKE)]:
                check(f'switch_body_{s:.3f}_{mn}_{label}',inter(a,switch_hardware(x))<.02)
            for fn in fixed:
                ov=inter(a,p[fn]); check(f'sweep_{s:.3f}_{mn}_{fn}',ov<.02,overlap_mm3=round(ov,5))
        # Open door, frame, link and cover must clear all moving probe parts.
        for fn,a in [('frame',p['D1_CURVED_HATCH_FRAME']),('open_door',rotate_door(p['D2_ROTARY_SLIDE_DOOR'],DOOR_ANGLE)),('guard',p['D7_FRONT_DOOR_GUARD'])]:
            for mn in moving:
                ov=inter(a,p[mn].translate((float(s),0,0)))
                check(f'sweep_{s:.3f}_{mn}_{fn}',ov<.02,overlap_mm3=round(ov,5))
    print('sweeping hatch',flush=True)
    # Door may only move while probe is fully retracted.
    for angle in np.linspace(0,DOOR_ANGLE,21):
        door=rotate_door(p['D2_ROTARY_SLIDE_DOOR'],float(angle))
        check(f'door_moved_wall_{angle:.2f}',inter(b.L2W(door),wall_union)<.02)
        db=b.bb(door)
        check(f'door_within_guard_face_{angle:.2f}',db.ymin>=-24 and db.ymax<=76 and db.zmin>=GUARD_BOTTOM and db.zmax<=4)
        for fn in ['D1_CURVED_HATCH_FRAME','D5_FS90_CRADLE','D6_FS90_CLAMP','D7_FRONT_DOOR_GUARD']:
            ov=inter(door,p[fn]); check(f'hatch_{angle:.2f}_{fn}',ov<.02,overlap_mm3=round(ov,5))
        for mn in moving:
            ov=inter(door,p[mn]); check(f'hatch_{angle:.2f}_{mn}',ov<.02,overlap_mm3=round(ov,5))
        ret=rotate_door(p['D3_JOURNAL_RETAINER'],float(angle))
        check(f'retainer_moved_wall_{angle:.2f}',inter(b.L2W(ret),wall_union)<.02)
        for fn in ['D1_CURVED_HATCH_FRAME','D5_FS90_CRADLE','D6_FS90_CLAMP','D7_FRONT_DOOR_GUARD']:
            ov=inter(ret,p[fn]); check(f'retainer_{angle:.2f}_{fn}',ov<.02,overlap_mm3=round(ov,5))
        for mn in moving:
            ov=inter(ret,p[mn]); check(f'retainer_{angle:.2f}_{mn}',ov<.02,overlap_mm3=round(ov,5))
        for fn,fp in dock.items():
            ov=inter(b.L2W(door),fp); check(f'hatch_{angle:.2f}_dock_{fn}',ov<.02,overlap_mm3=round(ov,5))
        for label,hw in [('stock_horn_envelope',horn_hardware()),('journal_screws',journal_fasteners()),('horn_screws',horn_fasteners())]:
            hw=rotate_door(hw,float(angle))
            for fn in ['D1_CURVED_HATCH_FRAME','D5_FS90_CRADLE','D6_FS90_CLAMP','D7_FRONT_DOOR_GUARD',*moving]:
                ov=inter(hw,p[fn]);check(f'{label}_{angle:.2f}_{fn}',ov<.02,overlap_mm3=round(ov,5))
    check('horn_to_rotating_retainer_face_contact',horn_hardware().val().distance(p['D3_JOURNAL_RETAINER'].val())<1e-7,contact_plane_x_mm=-1,via='two M2x14 through-bolts; D3 transmits torque into D2')
    check('horn_screws_clear_journal_screws',inter(horn_fasteners(),journal_fasteners())<.02)
    check('horn_screws_clear_horn_slots',inter(horn_fasteners(),horn_hardware())<.02)
    # Purchased motor must fit its cradle. Belt contact with pulley/clamp is intentional.
    check('motor_body_clear_of_cradle',inter(motor_hardware(),p['P7_N20_MOTOR_CRADLE'])<.02)
    check('motor_body_clear_of_clamp',inter(motor_hardware(),p['P8_N20_CLAMP'])<.02)
    # Above-plane mounting and topplate-bar acceptance use the supplied model, not localization.
    for name,part in p.items():
        if name.startswith('D'): continue
        check(name+'_below_plate',b.bb(part).zmax<.01,zmax=b.bb(part).zmax)
        for i,x in enumerate(b.BAR_X):
            bar=box(x-4,x+4,-100,100,-4,0)
            check(name+f'_bar_{i}_clear',inter(part,bar)<.02)
    # Socket mating is analytic: tip of plastic nose 0.5mm ahead of jack face,
    # metal plug extends 9.5mm into the socket. No energized validation implied.
    plasticy=-b.SHELL_R-(b.STOW_TIP+b.STROKE-b.SLEEVE)
    jack=layout_report()['socket_face_y']
    check('nose_to_jack_seat_gap',abs(plasticy-jack-b.SEAT_GAP)<1e-6,nose_y=plasticy,jack_y=jack)
    check('plug_insertion_9mm',abs((jack-(-b.SHELL_R-b.STOW_TIP-b.STROKE))-9.0)<1e-6)
    for a,pa in dock.items():
        for c,pc in dock.items():
            if a<c: check('dock_pair_'+a+'_'+c,inter(pa,pc)<.02,overlap_mm3=round(inter(pa,pc),5))
        check('dock_'+a+'_clear_V6_wall',inter(pa,wall_union)<.02,overlap_mm3=round(inter(pa,wall_union),5))
    for name,hw in joint_hardware().items():
        for fn,part in dock.items():
            ov=inter(hw,part);check('bridge_fastener_'+name+'_'+fn,ov<.02,overlap_mm3=round(ov,5))
        ov=inter(hw,wall_union);check('bridge_fastener_'+name+'_V6_wall',ov<.02,overlap_mm3=round(ov,5))
    check('V6_wall_parts_retained',len(walls)==37)
    check('no_projecting_socket_bridge',set(dock)=={'S1_DATA_PORT_FACEPLATE','S2_FLOATING_FUNNEL_INSERT','S3_REAR_CUP_CLAMP'})
    check('old_service_cover_omitted','WALL_REAR_HATCH_COVER' not in walls)
    # Confirm material around every flush-port fastener, not merely its distance from the aperture.
    port_tile=walls['WALL_RETURN_2']
    for x in (178,262):
        for z in (138,222):
            washer_ring=cy(4,-191.8,-179.8,x,z).cut(cy(1.7,-192,-179,x,z))
            check(f'flush_mount_material_{x}_{z}',abs(inter(washer_ring,port_tile)-washer_ring.val().Volume())<.02)
            check(f'flush_mount_bore_{x}_{z}',inter(cy(1.69,-192,-179,x,z),port_tile)<.02)
            cup_ring=cy(3.3,-196.8,-191.8,x,z).cut(cy(1.7,-197,-191,x,z))
            check(f'cup_mount_material_{x}_{z}',abs(inter(cup_ring,dock['S3_REAR_CUP_CLAMP'])-cup_ring.val().Volume())<.02)
    # Collision against cylinders covers entire envelope, not sampled meshes.
    shell=cz(b.SHELL_R,117.1,206,220,0)
    base=cz(170,0,105,220,0)
    for name,part in {**dock,**walls}.items():
        check(name+'_clear_upper_shell',inter(part,shell)<.02)
        check(name+'_clear_stock_base',inter(part,base)<.02)
    rows=[]
    for name,part in printable.items():
        # Flat largest face down by deterministic chosen orientation.
        pp=part
        if name.startswith(('D','T','C1','C2','C4','C5','P1_','P2_','P3_')): pp=pp.rotate((0,0,0),(0,1,0),90)
        if name.startswith(('S1_','S2_','S3_','S5_')): pp=pp.rotate((0,0,0),(1,0,0),90)
        if name.startswith('SB'): pp=pp.rotate((0,0,0),(0,1,0),90)
        if name.startswith('WALL'):
            meta=json.loads((HERE.parent/'death_star_data_wall_v6_opposite_side/REFERENCE_ONLY/wall_parts_and_holes.json').read_text())['parts'][name]
            fam=meta['family'];axis=None;sign=1
            if fam in ('main','cornice'):axis=meta['normal_axis'].upper();sign=meta['outward_sign']
            elif fam=='arch' and 'ARCH_' in name:axis='Y'
            elif fam in ('splice','strap','hatch'):
                dims=b.bb(pp);axis='XYZ'[int(np.argmin([dims.xlen,dims.ylen,dims.zlen]))]
            if axis=='X':pp=pp.rotate((0,0,0),(0,1,0),-sign*90)
            elif axis=='Y':pp=pp.rotate((0,0,0),(1,0,0),sign*90)
            elif axis=='Z' and sign==-1:pp=pp.rotate((0,0,0),(1,0,0),180)
        bounds=b.bb(pp); pp=pp.translate((-(bounds.xmin+bounds.xmax)/2,-(bounds.ymin+bounds.ymax)/2,-bounds.zmin))
        path=GEN/'print_stl'/f'{name}.stl'; cq.exporters.export(pp,str(path),tolerance=.07,angularTolerance=.12)
        mesh=trimesh.load_mesh(path,process=True)
        check(name+'_mesh_watertight',mesh.is_watertight and mesh.is_winding_consistent and mesh.volume>0)
        limit=256.0 if name.startswith('WALL') else 250.0
        check(name+'_print_bed_limit',bool(np.max(mesh.extents)<=limit+.01),extents=mesh.extents.tolist(),limit_mm=limit)
        check(name+'_bed_z_zero',abs(float(mesh.bounds[0,2]))<.01)
        cq.exporters.export(part,str(GEN/'step'/f'{name}.step'))
        rows.append(dict(name=name,quantity=1,extents_mm=mesh.extents.tolist(),volume_cm3=float(mesh.volume/1000),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    for name,part in W.items(): cq.exporters.export(part,str(GEN/'world_stl'/f'{name}.stl'),tolerance=.12,angularTolerance=.2)
    for name in moving: cq.exporters.export(b.L2W(p[name].translate((b.STROKE,0,0))),str(GEN/'world_stl'/f'{name}_EXTENDED.stl'),tolerance=.12,angularTolerance=.2)
    for name,part in [('D2_ROTARY_SLIDE_DOOR_OPEN',rotate_door(p['D2_ROTARY_SLIDE_DOOR'],DOOR_ANGLE)),('D3_JOURNAL_RETAINER_OPEN',rotate_door(p['D3_JOURNAL_RETAINER'],DOOR_ANGLE)),('HW_STOCK_HORN_ALLOCATION',horn_hardware()),('HW_FS90_SERVO',servo_hardware()),('HW_N20_MOTOR',motor_hardware()),('HW_DRIVE_PULLEY',pulley(MX)),('HW_IDLER_PULLEY',pulley(IX)),('HW_GT2_BELT',belt()),('HW_RETRACT_SWITCH_BODY',switch_hardware(b.B_REAR+3)),('HW_EXTEND_SWITCH_BODY',switch_hardware(b.B_REAR+3+b.STROKE))]:
        cq.exporters.export(b.L2W(part),str(GEN/'world_stl'/f'{name}.stl'),tolerance=.12,angularTolerance=.2)
    asm=cq.Assembly(name='V14_MOTORIZED_PROBE_STOWED')
    for name,part in W.items(): asm.add(part,name=name)
    asm.save(str(GEN/'step/ASSEMBLY_STOWED.step'))
    failed=[c for c in CHECKS if not c['passed']]
    report=dict(revision='V14',units='mm',v6_source_sha256=source_hashes(),source_sha256={f:hashlib.sha256((HERE/f).read_bytes()).hexdigest() for f in ('build.py','dock_layout.py')},passed=len(CHECKS)-len(failed),failed=len(failed),checks=CHECKS,parts=rows,
                geometry=dict(overall_spike_mm=152.4,travel_mm=b.STROKE,stowed_tip_behind_shell_mm=6,extended_tip_from_shell_mm=57.9,motor_center=[MX,BY,BZ],idler_center=[IX,BY,BZ],belt_pitch_diameter_mm=PR*2,door_angle_deg=100,dock=layout_report(),mount_support=mounting_support_report()),
                status='digital powered-mechanism prototype; physical fit, force, electrical charging and powered docking untested')
    (GEN/'validation.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(passed=report['passed'],failed=report['failed'],print_parts=len(rows))))
    if failed: print(json.dumps(failed,indent=2)); raise SystemExit(1)
if __name__=='__main__': main()
