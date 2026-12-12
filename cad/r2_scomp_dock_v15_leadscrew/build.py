#!/usr/bin/env python3
"""V15 beltless probe prototype. mm, L frame X outwards, Z=plate underside.
Imports retained V14 geometry read-only; never writes older versions.
Nut dimensions are from the saved official STEPPerOnline dimension SVG.
Threads are represented by envelopes. Physical fit/load not established.
"""
from pathlib import Path
import sys, importlib.util, math, json, hashlib
import cadquery as cq
import numpy as np
import trimesh
HERE=Path(__file__).resolve().parent
V14=HERE.parent/'r2_scomp_dock_v14_close_v6_wall'
sys.path.insert(0,str(V14))
spec=importlib.util.spec_from_file_location('retained_v14',V14/'build.py')
v=importlib.util.module_from_spec(spec);spec.loader.exec_module(v)
b=v.b
box,cx,cy,cz,inter=v.box,v.cx,v.cy,v.cz,v.inter
def inter(a,c):
    # Exact disjoint bounding boxes need no expensive solid Boolean.
    aa,cc=b.bb(a),b.bb(c)
    if any(getattr(aa,k+'max')<=getattr(cc,k+'min') or getattr(cc,k+'max')<=getattr(aa,k+'min') for k in 'xyz'):return 0.
    return v.inter(a,c)
GEN=HERE/'generated'; CHECKS=[]
XF=-202.; XR=XF-30.; SY=36.; SZ=-40.; XC=b.B_REAR+3
SCREW_END=XF+150.; NUT_R=19.05/2; NUT_T=2.54; NUT_TOTAL=15.88
POCKET_R=NUT_R+.5; HALF=(NUT_T+.3)/2; CAP_T=4.
KEYS=[(SY+6.35*math.cos(math.radians(a)),SZ+6.35*math.sin(math.radians(a))) for a in (90,210,330)]
SERVO_KEYS=((6.8,-6.),(35.2,-6.),(35.2,-17.8))
MOVING=('P2_SIX_INCH_BARREL_WITH_LUG','P3_SCOMP_HEAD','L1_FLOATING_NUT_CARRIAGE','L2_NUT_CAPTURE_CAP')
ROTATING=('D2_ROTARY_SLIDE_DOOR','D3_JOURNAL_RETAINER')

def check(n,c,**kw): CHECKS.append(dict(name=n,passed=bool(c),**kw))
def motor():
    # Rear connector and cable-root allocation is deliberately conservative.
    return box(XR,XF,SY-10,SY+10,SZ-10,SZ+10).union(cx(8,XF,XF+1.3,SY,SZ)).union(box(XR,XR+8,SY+10,SY+16,SZ-5,SZ+5))
def screw(): return cx(1.75,XF+1.3,SCREW_END,SY,SZ)
def nut():
    q=cx(NUT_R,XC-NUT_T/2,XC+NUT_T/2,SY,SZ).union(cx(3.175,XC+NUT_T/2-NUT_TOTAL,XC-NUT_T/2,SY,SZ))
    q=q.cut(cx(1.75,XC-18,XC+3,SY,SZ))
    for y,z in KEYS: q=q.cut(cx(3.17/2,XC-2,XC+2,y,z))
    return q

def carriage():
    q=box(XC-14,XC+14,-5,SY+10,-54,-49.9)
    for ya,yb in ((-5,-3.3),(3.3,5)):
        q=q.union(box(XC-5,XC+5,ya,yb,-51,-30.5))
    q=q.cut(cy(1.1,-7,7,XC,-34)).union(v.striker())
    cage=cx(13,XC-5.5,XC+HALF,SY,SZ)
    cage=cage.cut(cx(3.75,XC-6,XC+6,SY,SZ))
    cage=cage.cut(cx(POCKET_R,XC-HALF,XC+HALF+.1,SY,SZ))
    for y,z in KEYS:
        cage=cage.cut(cx(1.1,XC-6,XC+6,y,z))
        # Round tool/nut access pockets, M2 nuts are held with a small driver.
        cage=cage.cut(cx(2.45,XC-5.6,XC-3.7,y,z))
    # Clearance pocket for the separate cap; bridge connects on the rear side.
    return q.union(cage).cut(cx(13.2,XC+HALF,XC+HALF+CAP_T+.25,SY,SZ)).cut(cx(POCKET_R,XC-HALF,XC+HALF+.01,SY,SZ))
def cap():
    q=cx(13,XC+HALF,XC+HALF+CAP_T,SY,SZ).cut(cx(2.3,XC+HALF-.1,XC+6,SY,SZ))
    for y,z in KEYS:q=q.cut(cx(1.1,XC+HALF-.1,XC+6,y,z))
    return q

def cradle():
    # One mm rear relief lets the tie-bolt retainer seat on motors 29--30mm long.
    q=box(XR+1,XF+4,SY-14,SY+14,SZ-14,SZ-10.3)
    q=q.union(box(XR+1,XF+4,SY-14,SY-10.3,SZ-14,SZ+14))
    # Connector side is open over rear 10 mm.
    q=q.union(box(XR+10,XF+4,SY+10.3,SY+14,SZ-14,SZ+14))
    q=q.union(box(XF,XF+4,SY-19,SY+19,SZ-14,SZ+14).cut(cx(8.35,XF-.1,XF+4.1,SY,SZ)))
    for y in (SY-17,SY+17):
        # Front uprights reach the top plate; slots give +/-2 mm lateral alignment.
        q=q.union(box(XF-7,XF+4,y-2,y+2,SZ-14,-4))
        q=q.union(box(XF-23,XF+8,y-4,y+4,-4,0))
        for x in (XF-18,XF+3):
            q=q.cut(cz(1.7,-5,1,x,y-2).union(cz(1.7,-5,1,x,y+2)).union(box(x-1.7,x+1.7,y-2,y+2,-5,1)))
        for z in (SZ-8,SZ+8):q=q.cut(cx(1.7,XR-5,XF+4.1,y,z))
    return q

def rear_cap():
    q=box(XR-4,XR,SY-19,SY+19,SZ-14,SZ+14)
    q=q.cut(box(XR-5,XR+1,SY-6,SY+6,SZ-6,SZ+6))
    for y in (SY-17,SY+17):
        for z in (SZ-8,SZ+8):q=q.cut(cx(1.7,XR-5,XR+1,y,z))
    return q

def keys_hardware():
    solids=[]
    for y,z in KEYS:
        # M2x12 button head, washer-free. Nut recess at the rear.
        solids += [cx(1,XC-6.58,XC+5.42,y,z),cx(1.9,XC+5.42,XC+6.92,y,z),cx(2.3,XC-5.3,XC-3.7,y,z).cut(cx(1,XC-5.4,XC-3.6,y,z))]
    return cq.Workplane(obj=cq.Compound.makeCompound([s.val() for s in solids]))
def motor_bolts():
    solids=[]
    for y in (SY-17,SY+17):
        for z in (SZ-8,SZ+8):
            solids.extend([cx(1.5,XF+4-45,XF+4,y,z),cx(2.85,XF+4,XF+7,y,z),cx(3,XR-6.4,XR-4,y,z).cut(cx(1.5,XR-6.5,XR-3.9,y,z))])
    return cq.Workplane(obj=cq.Compound.makeCompound([s.val() for s in solids]))
def relieved_servo_mount():
    # Three front-recessed M2 heads, rear nuts: no nuts trapped against the shell.
    q=box(-30,-4.7,4,39.5,-21,-1.5).cut(box(-31,-4.6,9.2,33,-17.6,-4.4))
    q=q.cut(cx(3.2,-6,0,v.PIVOT_Y,v.HINGE_Z)).union(box(-34,-6,-4,39.5,-4,0))
    for x in (-31,-8):q=q.cut(cz(1.7,-5,1,x,0))
    for y,z in SERVO_KEYS:
        q=q.cut(cx(1.1,-32,-4,y,z)).cut(cx(2.1,-12,-4,y,z))
        # Rear washer/nut tool clearance where the top flange overhangs D6.
        q=q.cut(cx(2.7,-35.4,-32.9,y,z))
    q=q.cut(cx(11.3,-55,51,0,b.AXZ)).cut(box(-35,-4.6,3.9,9.2,-22,-16.2))
    return q.intersect(cz(b.SHELL_R-3.5,-90,0,-b.SHELL_R,0))
def relieved_servo_lid():
    q=box(-33,-30.3,4,39.5,-21,-4.3).union(box(-30.4,-27.8,9.5,32.7,-17.1,-4.9))
    for y,z in SERVO_KEYS:q=q.cut(cx(1.1,-34,-26,y,z))
    return q.cut(cx(11.3,-55,51,0,b.AXZ)).cut(box(-35,-27.7,3.9,9.2,-22,-16.2))
def servo_clamp_hardware():
    solids=[]
    for y,z in SERVO_KEYS:
        solids.extend([cx(1,-37,-12,y,z),cx(1.9,-12,-10,y,z),cx(2.3,-35.1,-33.5,y,z).cut(cx(1,-35.2,-33.4,y,z)),cx(2.5,-33.5,-33,y,z).cut(cx(1.1,-33.6,-32.9,y,z))])
    return cq.Workplane(obj=cq.Compound.makeCompound([s.val() for s in solids]))
def servo_plate_hardware():
    # Only the below-plate portion; screw length depends on actual top plate.
    solids=[]
    for x in (-31,-8):
        solids.extend([cz(1.5,-7,0,x,0),cz(3.2,-6.4,-4,x,0).cut(cz(1.5,-6.5,-3.9,x,0))])
    return cq.Workplane(obj=cq.Compound.makeCompound([s.val() for s in solids]))
def parts():
    old=v.probe_parts()
    keep={n:p for n,p in old.items() if not n.startswith(('P5','P6','P7','P8','P9'))}
    return {**keep,'D5_FS90_CRADLE':relieved_servo_mount(),'D6_FS90_CLAMP':relieved_servo_lid(),'L1_FLOATING_NUT_CARRIAGE':carriage(),'L2_NUT_CAPTURE_CAP':cap(),'L3_NEMA8_AXIAL_CRADLE':cradle(),'L4_NEMA8_REAR_RETAINER':rear_cap()}

def main():
    for sub in ('print_stl','step','world_stl'):(GEN/sub).mkdir(parents=True,exist_ok=True)
    print('building beltless mechanism',flush=True)
    p=parts(); new={n:q for n,q in p.items() if n.startswith('L')}
    hw={'HW_NEMA8_BODY':motor(),'HW_INTEGRATED_LEADSCREW':screw(),'HW_POM_NUT':nut(),'HW_NUT_KEYS':keys_hardware(),'HW_MOTOR_TIE_BOLTS':motor_bolts(),
        'HW_FS90_SERVO':v.servo_hardware(),'HW_STOCK_HORN_ALLOCATION':v.horn_hardware(),'HW_RETRACT_SWITCH_BODY':v.switch_hardware(XC),'HW_EXTEND_SWITCH_BODY':v.switch_hardware(XC+b.STROKE),
        'HW_SERVO_CLAMP_BOLTS':servo_clamp_hardware(),'HW_SERVO_PLATE_BOLTS':servo_plate_hardware()}
    dock=v.build_closer_port(); wall=v.build_wall_parts()['WALL_RETURN_2']
    fixed={n:q for n,q in p.items() if n not in MOVING and n not in ROTATING}
    fixed.update({n:q for n,q in hw.items() if n not in ('HW_POM_NUT','HW_NUT_KEYS','HW_STOCK_HORN_ALLOCATION')})
    fixed.update({n:v.rotate_door(p[n],100) for n in ROTATING})
    for n,q in p.items():check(n+'_valid_single_solid',len(q.solids().vals())==1 and q.val().isValid())
    for i,n in enumerate(p):
        for m in list(p)[i+1:]:check('pair_'+n+'_'+m,inter(p[n],p[m])<.02)
    for hn,h in hw.items():
        for pn,q in p.items():check('hardware_'+hn+'_'+pn,inter(h,q)<.02)
    for takeup in (0,.25,.5,.75,1):
        rc=rear_cap().translate((takeup,0,0))
        check(f'motor_rear_retainer_adjust_{takeup}',inter(rc,cradle())<.02,accepted_body_length_mm=30-takeup)
    new_hw=list(hw)[:5]
    for i,hn in enumerate(new_hw):
        for hn2 in new_hw[i+1:]:check('new_hardware_pair_'+hn+'_'+hn2,inter(hw[hn],hw[hn2])<.02)
    # Confirm solid material around the three retained servo fastener bores.
    for y,z in SERVO_KEYS:
        for name,x0,x1 in (('D5_FS90_CRADLE',-30,-12),('D6_FS90_CLAMP',-33,-30.3)):
            ann=cx(1.4,x0,x1,y,z).cut(cx(1.11,x0-.1,x1+.1,y,z))
            check(f'servo_boss_{name}_{y}_{z}',abs(inter(p[name],ann)-ann.val().Volume())<.02)
    for hn in ('HW_SERVO_CLAMP_BOLTS','HW_SERVO_PLATE_BOLTS'):
        check(hn+'_clear_servo_body',inter(hw[hn],hw['HW_FS90_SERVO'])<.02)
    check('servo_hardware_separation_min_0_5',hw['HW_SERVO_CLAMP_BOLTS'].val().distance(hw['HW_SERVO_PLATE_BOLTS'].val())>=.5)
    print('checking travel and envelope',flush=True)
    for s in np.linspace(0,b.STROKE,17):
        for n in MOVING+('HW_POM_NUT','HW_NUT_KEYS'):
            q=(p.get(n) if n in p else hw[n]).translate((float(s),0,0))
            for fn,f in fixed.items():
                vol=inter(q,f);check(f'travel_{s:.4f}_{n}_{fn}',vol<.02,overlap_mm3=round(vol,5))
            for dn,d in {**dock,'WALL_RETURN_2':wall}.items():check(f'dock_sweep_{s:.4f}_{n}_{dn}',inter(b.L2W(q),d)<.02)
        # Entire 15.88mm threaded nut stays on screw, with margins at both ends.
        rear=XC+float(s)+NUT_T/2-NUT_TOTAL;front=XC+float(s)+NUT_T/2
        check(f'full_thread_engagement_{s:.4f}',rear>XF+1.3 and front<SCREW_END,rear_margin_mm=rear-XF-1.3,front_margin_mm=SCREW_END-front)
    for angle in np.linspace(0,100,11):
        for rn in ROTATING:
            d=v.rotate_door(p[rn],float(angle))
            for nn,q in new.items():check(f'door_{angle}_{rn}_{nn}',inter(d,q)<.02)
    # Nut float: extreme translations including diagonals stay inside cage and keys.
    for y,z in ((0,0),(.49,0),(-.49,0),(0,.49),(0,-.49),(.34,.34),(-.34,-.34)):
        for x in (-.14,0,.14):
            nh=nut().translate((x,y,z))
            for n,q in [('carriage',carriage()),('cap',cap()),('keys',keys_hardware())]:check(f'nut_float_{x}_{y}_{z}_{n}',inter(nh,q)<.02)
    for n,q in {**p,**hw}.items():
        if n.startswith(('D','HW_STOCK_HORN','HW_FS90')):continue
        check(n+'_below_plate',b.bb(q).zmax<=.001)
        for i,x in enumerate(b.BAR_X):check(n+f'_plate_bar_{i}',inter(q,box(x-4,x+4,-100,100,-4,0))<.02)
        # All new mechanism components remain inside the shell's inner cylinder.
        if n.startswith('L') or n.startswith(('HW_NEMA','HW_INTEGRATED','HW_POM','HW_NUT','HW_MOTOR')):
            keep=cz(b.SHELL_R-3,-90,0,-b.SHELL_R,0)
            check(n+'_within_inner_shell',q.cut(keep).val().Volume()<.02)
    check('travel_preserved',abs(b.STROKE-63.9)<1e-6)
    check('six_inch_probe_preserved',abs(b.B_LEN+b.HEAD_LEN-b.HEAD_SOCKET+b.SLEEVE-152.4)<1e-6)
    check('nut_radial_float_0_5mm',abs(POCKET_R-NUT_R-.5)<1e-9)
    check('nut_axial_float_0_3mm',abs(HALF*2-NUT_T-.3)<1e-9)
    print('exporting prototype STLs and STEP',flush=True)
    rows=[]
    printable={**p,'C6_NUT_CAGE_FIT':carriage().intersect(cx(13.1,XC-6,XC+2,SY,SZ)),'C7_MOTOR_FACE_FIT':box(0,4,-12,12,-12,12).cut(cx(8.35,-1,5))}
    for n,q in printable.items():
        pp=q
        if n.startswith(('P1','P2','P3','D','L1','L2','L4','C')):pp=pp.rotate((0,0,0),(0,1,0),90)
        bb=b.bb(pp);pp=pp.translate((-(bb.xmin+bb.xmax)/2,-(bb.ymin+bb.ymax)/2,-bb.zmin))
        path=GEN/'print_stl'/f'{n}.stl';cq.exporters.export(pp,str(path),tolerance=.06,angularTolerance=.12)
        cq.exporters.export(q,str(GEN/'step'/f'{n}.step'))
        mesh=trimesh.load_mesh(path,process=True)
        check(n+'_mesh',mesh.is_watertight and mesh.is_winding_consistent and mesh.volume>0)
        check(n+'_bed_fit',bool(max(mesh.extents)<=250.01 and abs(mesh.bounds[0,2])<.01))
        rows.append(dict(name=n,quantity=1,extents_mm=mesh.extents.tolist(),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    W={n:b.L2W(q) for n,q in {**p,**hw}.items()};W.update(dock);W['WALL_RETURN_2']=wall
    # Nominal plug sleeve is explanatory, never printable.
    plug=cx(2.75,b.STOW_TIP-9.5,b.STOW_TIP,0,b.AXZ).cut(cx(1.25,b.STOW_TIP-9.6,b.STOW_TIP+.1,0,b.AXZ))
    W['HW_BARREL_PLUG']=b.L2W(plug)
    for n,q in W.items():cq.exporters.export(q,str(GEN/'world_stl'/f'{n}.stl'),tolerance=.12,angularTolerance=.2)
    for state,s,angle in (('STOWED',0,0),('EXTENDED',b.STROKE,100)):
        asm=cq.Assembly(name='V15_'+state)
        for n,q in {**p,**hw,'HW_BARREL_PLUG':plug}.items():
            if n in MOVING+('HW_POM_NUT','HW_NUT_KEYS','HW_BARREL_PLUG'):q=q.translate((s,0,0))
            if n in ROTATING+('HW_STOCK_HORN_ALLOCATION',):q=v.rotate_door(q,angle)
            asm.add(b.L2W(q),name=n)
        for n,q in {**dock,'WALL_RETURN_2':wall}.items():asm.add(q,name=n)
        asm.save(str(GEN/'step'/f'ASSEMBLY_{state}.step'))
    failures=[c for c in CHECKS if not c['passed']]
    report=dict(revision='V15',passed=len(CHECKS)-len(failures),failed=len(failures),checks=CHECKS,parts=rows,geometry=dict(travel_mm=b.STROKE,overall_probe_mm=152.4,motor_front_x=XF,screw_axis_yz=[SY,SZ],nut_dimensions_mm=dict(flange_diameter=19.05,flange_thickness=2.54,total_length=15.88,stem_diameter=6.35,bolt_circle=12.7,hole_diameter=3.17)),source_sha256={str(f.relative_to(HERE)):hashlib.sha256(f.read_bytes()).hexdigest() for f in (HERE/'build.py',HERE/'research/8E11S0244AC3-150RS_Dimension.svg')},status='CAD prototype only; actual supplied motor/nut fit, force, wiring, powered cycle and docking untested')
    (GEN/'validation.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(passed=report['passed'],failed=report['failed'],parts=len(rows))))
    if failures:print(json.dumps(failures,indent=2));raise SystemExit(1)
if __name__=='__main__':main()
