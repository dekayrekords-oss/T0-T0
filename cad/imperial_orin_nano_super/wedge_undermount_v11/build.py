"""Orin Nano Super inverted mount for the unchanged Imperial Wedge V3.

Millimetres. Run with toto/arm_upgrade/.venv/bin/python.
Source data and inferred dimensions are deliberately distinguished in parameters.json.
"""
from pathlib import Path
import hashlib, json, math, zipfile
import cadquery as cq
import manifold3d as mf
import numpy as np
import trimesh

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'output'
OUT.mkdir(exist_ok=True)
PROJECT = ROOT.parents[2]
WEDGE = ROOT / 'research/wedge_reference.stl'
if not WEDGE.exists():
    WEDGE = PROJECT / 'output/imperial_wedge_v3_140p175mm/Imperial_Wedge_V3_140p175mm.stl'
RESEARCH = ROOT / 'research'
if not (RESEARCH/'component_bounds.json').exists(): RESEARCH = ROOT.parent / 'research'
PCB_Z = 24.43                 # component-facing (downward) PCB surface
PCB_T = 1.57
Y_SHIFT = 19.2                # raw NVIDIA Y -> installed Y
DX = 137.875 * (.72222222-.27777778) / 2
ROOF_HOLES = [(x,y) for x in (-DX,DX) for y in (20.,60.)]
PCB_HOLES = [(x-46.,y+Y_SHIFT) for x,y in [(0,0),(92,0),(0,58),(92,58)]]
GUARD_HOLES = [(x,y) for x in (-55.8,55.8) for y in (12.,85.2)]
PANEL_HOLES = [(x,z) for x in (-55.5,55.5) for z in (7.,27.5)]

PARAMETERS = {
 'revision': 'V11 FIT PROTOTYPE', 'units': 'mm',
 'unchanged_wedge': str(WEDGE), 'wedge_external_width':140.175,
 'body_width':120., 'body_height':42., 'guard_drop':18.,
 'installed_offset_xyz':[68.9375,0.,100.6],
 'roof_holes_xy':ROOF_HOLES, 'existing_square_hole':6.,
 'nut_cap_stem':5.6, 'roof_screw':'M3x8 countersunk, metal M3 nut',
 'pcb_component_plane_z':PCB_Z, 'pcb_thickness_nominal':PCB_T,
 'pcb_mount_holes_xy':PCB_HOLES, 'pcb_mount_hole_diameter':2.75,
 'pcb_mount_screw':'M2.5x35 DIN912 socket cap, head diameter <=4.5mm; 0.6mm insulating washer OD4.5mm max; captive metal M2.5 nut; existing 92x58 carrier holes',
 'guard_screw':'M3x10 pan head with metal M3 nut',
 'panel_screw':'M3x10 pan head with metal M3 nut',
 'stock_plastic_base':'remove; retain the stock heatsink and fan',
 'port_gap_per_side':.6, 'face_panel_thickness':1.2,
 'cooler_clearance_raw_xy':[[8.,13.],[80.,65.]],
 'cooler_z_clearance':35.86,
 'cooler_height_basis':'Conservative full-kit maximum 34.77+1.09 applied above PCB; includes the removed base.',
 'source_carrier':'https://developer.nvidia.com/downloads/assets/embedded/secure/jetson/orin_nano/docs/jetson_orin_nano_devkit_carrier_board_specification_sp.pdf',
 'source_usb_c':'https://cdn.amphenol-cs.com/media/wysiwyg/files/drawing/12401826.pdf',
 'fit_status':'UNPRINTED. Inferred port heights and cooler XY require the supplied fit panel and physical checks.',
}

# X bounds are exact A04 Allegro package courtyards, not claimed shell widths.
# Z estimates are from the scaled NVIDIA Figure 4-1 projection. USB's 16.70
# is the explicit board maximum; USB-C 3.28 is the exact manufacturer value.
PORTS = [
 dict(ref='J16',name='DC',x0=-2.650,x1=7.050,h=10.9,basis='height inferred from scaled NVIDIA front elevation'),
 dict(ref='J8',name='DisplayPort',x0=9.669,x1=27.851,h=7.,basis='height inferred from scaled NVIDIA front elevation'),
 dict(ref='J6',name='USB_A_pair_1',x0=30.525,x1=46.675,h=16.7,basis='NVIDIA board maximum; package XY courtyard'),
 dict(ref='J7',name='USB_A_pair_2',x0=47.525,x1=63.675,h=16.7,basis='NVIDIA board maximum; package XY courtyard'),
 dict(ref='J15',name='Ethernet',x0=64.873,x1=81.027,h=13.6,basis='height inferred from scaled NVIDIA front elevation'),
 dict(ref='J5',name='USB_C',x0=83.250,x1=92.700,h=3.28,basis='Amphenol 12401826E412A manufacturer height; package XY courtyard'),
]
PARAMETERS['ports'] = PORTS

def box(x0,x1,y0,y1,z0,z1):
    return cq.Workplane('XY').box(x1-x0,y1-y0,z1-z0).translate(((x0+x1)/2,(y0+y1)/2,(z0+z1)/2))
def px(points,x0,x1):
    return cq.Workplane('YZ',origin=(x0,0,0)).polyline(points).close().extrude(x1-x0)
def py(points,y0,y1):
    return cq.Workplane('XZ',origin=(0,y1,0)).polyline(points).close().extrude(y1-y0)
def cz(x,y,r,z0,z1):
    return cq.Workplane('XY',origin=(x,y,z0)).circle(r).extrude(z1-z0)
def cy(x,z,r,y0,y1):
    return cq.Workplane('XZ',origin=(x,y1,z)).circle(r).extrude(y1-y0)
def hexz(x,y,af,z0,z1):
    return cq.Workplane('XY',origin=(x,y,z0)).polygon(6,af/math.cos(math.pi/6)).extrude(z1-z0)
def hexy(x,z,af,y0,y1):
    return cq.Workplane('XZ',origin=(x,y1,z)).polygon(6,af/math.cos(math.pi/6)).extrude(y1-y0)
def poly_oct(x0,x1,y0,y1,c):
    return [(x0+c,y0),(x1-c,y0),(x1,y0+c),(x1,y1-c),(x1-c,y1),(x0+c,y1),(x0,y1-c),(x0,y0+c)]
def tm(shape):
    v,f=shape.val().tessellate(.035,.08)
    return trimesh.Trimesh(np.array([[p.x,p.y,p.z] for p in v]),np.array(f),process=True)
def man(shape):
    mesh=shape if isinstance(shape,trimesh.Trimesh) else tm(shape)
    result=mf.Manifold(mf.Mesh(np.asarray(mesh.vertices,np.float32),np.asarray(mesh.faces,np.uint32)))
    assert result.status()==mf.Error.NoError,result.status()
    return result
def overlap(a,b):
    return abs((a ^ b).volume())

# Main shell: open underside, removable outward I/O panel, sloped inner front.
outer=[(2.6,0),(93.,0),(93.,19.),(77.1,42.),(4.2,42.),(4.2,31.4),(2.6,31.4)]
inner=[(-2.,-2.),(90.2,-2.),(90.2,17.2),(74.6,39.6),(-2.,39.6)]
body=px(outer,-60.,60.).cut(px(inner,-57.2,57.2))
# Keep the rear header, leaving space for a distinct replaceable fascia.
body=body.union(box(-60,60,4.2,7.2,31.2,42.))
for x,y in ROOF_HOLES:
    body=body.cut(cz(x,y,1.7,39.5,42.2))
    cone=cq.Solid.makeCone(3.1,1.7,1.4,cq.Vector(x,y,39.59),cq.Vector(0,0,1))
    body=body.cut(cq.Workplane(obj=cone))

# Sturdy guard mounting towers, metal nuts loaded into their open upper pockets.
for x,y in GUARD_HOLES:
    lo,hi=(51.4,60.) if x>0 else (-60.,-51.4)
    body=body.union(box(lo,hi,y-4.3,y+4.3,0,8.))
    body=body.cut(cz(x,y,1.7,-.1,8.2)).cut(hexz(x,y,5.8,5.2,8.2))
# The fascia's screws run horizontally; nut pockets open to the cavity.
for x,z in PANEL_HOLES:
    lo,hi=(51.2,60.) if x>0 else (-60.,-51.2)
    body=body.union(box(lo,hi,2.6,8.8,z-4.4,z+4.4))
    body=body.cut(cy(x,z,1.7,2.4,9.)).cut(hexy(x,z,5.8,6.1,9.))

# Side airflow and service access. Upper slots also vent the NVMe cavity.
for side in (-1,1):
    a,b=(57.1,60.2) if side>0 else (-60.2,-57.1)
    for z in (4.,9.5):
        for y in (24.,40.,56.,72.):
            body=body.cut(box(a,b,y-5.5,y+5.5,z,z+3.))
    for y in (19.,35.,51.,65.):
        body=body.cut(box(a,b,y-4.,y+4.,33.,36.5))
    # Camera/header access remains clear beneath the installed PCB edges.
    body=body.cut(box(a,b,27.,71.,16.,26.5))
    # Raised geometric armor accents are real printable geometry.
    plate=px(poly_oct(17.,73.,27.7,31.,1.),60.,60.7)
    if side<0:plate=plate.mirror('YZ')
    body=body.union(plate)
    for y in (21.,69.):
        tab=px(poly_oct(y-3.,y+3.,19.,24.,.8),60.,60.8)
        if side<0:tab=tab.mirror('YZ')
        body=body.union(tab)
    # Six-spoke Imperial-style relief on the solid forward side panel.
    cog=cq.Workplane('YZ',origin=(60.,83.,22.)).circle(4.8).circle(3.5).extrude(.8)
    cog=cog.union(cq.Workplane('YZ',origin=(60.,83.,22.)).circle(1.8).extrude(.8))
    for a in range(0,360,60):
        spoke=box(59.95,60.8,82.4,83.6,22.,26.5).rotate((60,83,22),(61,83,22),a)
        cog=cog.union(spoke)
    if side<0:cog=cog.mirror('YZ')
    body=body.union(cog)

# Bottom retainer with genuine four-point carrier-board mounting.
guard=box(-60,60,2.6,93.,-2.4,0)
guard=guard.cut(box(-40.,36.,30.,87.,-3.,1.))
for x,y in GUARD_HOLES:
    guard=guard.cut(cz(x,y,1.7,-2.6,.2))
for x,y in PCB_HOLES:
    # Slim posts stay clear of the J13 fan connector and GPIO courtyard.
    # Through-screws and metal nuts below the tray avoid fragile printed threads.
    guard=guard.union(cz(x,y,2.5,-.1,PCB_Z))
    # Shield exposed threads and retain a metal nut without a screwdriver near
    # electronics. The 5.3mm side opening accepts an M2.5 nut from the outside.
    collar=cz(x,y,4.5,-10.,-2.3).cut(hexz(x,y,5.3,-4.9,-2.39))
    if x<0:slot=box(x-4.7,x+.1,y-2.65,y+2.65,-4.9,-2.39)
    else:slot=box(x-.1,x+4.7,y-2.65,y+2.65,-4.9,-2.39)
    guard=guard.union(collar.cut(slot))
    guard=guard.cut(cz(x,y,1.4,-10.2,PCB_Z+.1))

# Rounded-rectangle duct encloses the stock fan/heatsink clearance region.
# A conservative full-kit height leaves >4mm between that limit and the grille.
duct_outer=box(-42.4,38.4,27.6,89.4,-18.,-.1)
duct_inner=box(-40.,36.,30.,87.,-18.2,.2)
duct=duct_outer.cut(duct_inner)
# Large breathing windows leave corner columns and horizontal hoops.
for y in (35.,47.,59.,71.,82.):
    duct=duct.cut(box(-43,39,y-3.3,y+3.3,-14.,-4.))
for x in (-33.,-21.,-9.,3.,15.,27.):
    duct=duct.cut(box(x-3.3,x+3.3,27.,90.,-14.,-4.))
# Grille: 1.4mm ribs with 5.6mm slots, plus one central cross-brace.
grille=box(-42.4,38.4,27.6,89.4,-18.,-16.)
slots=[]
for x in np.arange(-39.3,35.,7.):
    a=max(float(x),-40.);b=min(float(x)+5.6,36.)
    if b>a:
        for y0,y1 in [(30.,57.8),(59.2,87.)]:
            grille=grille.cut(box(a,b,y0,y1,-18.2,-15.8))
            slots.append((b-a)*(y1-y0))
guard=guard.union(duct).union(grille)
for x in (-30.,-18.,-6.,6.,18.,30.):
    guard=guard.cut(box(x-3.3,x+3.3,9.,24.,-2.6,.2))

# Removable flat-print I/O contour plate. Tiny webs between adjacent USB/RJ45
# openings are merged rather than leaving unprintable single-extrusion slivers.
panel=py(poly_oct(-59.,59.,1.,30.8,1.5),.6,1.8)
gap=.6
port_openings=[]
for p in PORTS:
    port_openings.append((p['x0']-46-gap,p['x1']-46+gap,PCB_Z-p['h']-gap,PCB_Z+gap))
groups=[]
for opening in port_openings:
    if groups and opening[0]-groups[-1][-1][1]<1.2:
        groups[-1].append(opening)
    else:groups.append([opening])
for group in groups:
    for a,b,z0,z1 in group:
        panel=panel.cut(box(a,b,.4,2.,z0,z1))
        # A 0.4mm wider entrance keeps a nearly flush connector accessible.
        panel=panel.cut(box(a-.4,b+.4,.4,1.,z0-.4,z1+.4))
    for one,two in zip(group,group[1:]):
        a,b=one[1]-.05,two[0]+.05
        if b<=a:continue  # These clearance rectangles already overlap.
        z0=max(one[2],two[2])
        panel=panel.cut(box(a,b,.4,2.,z0,PCB_Z+gap))
        panel=panel.cut(box(a-.4,b+.4,.4,1.,z0-.4,PCB_Z+gap+.4))
for x,z in PANEL_HOLES:
    # Positive mounting seats span the assembly clearance to the body lugs;
    # tightening the screws cannot pull the fascia into the PCB front edge.
    panel=panel.union(cy(x,z,3.2,1.7,2.6))
    panel=panel.cut(cy(x,z,1.7,.4,2.8))

# Square-location cap: metal M3 nut, 0.2mm clearance at each square-hole side.
cap=box(-6.,6.,-6.,6.,2.2,5.6).union(box(-2.8,2.8,-2.8,2.8,0,2.3))
cap=cap.cut(cz(0,0,1.7,-.1,5.8)).cut(hexz(0,0,5.8,2.9,5.8))

# Small attachment coupon reproduces the wedge's unscaled four-hole pattern.
coupon=box(-38.,38.,13.,67.,0,2.4)
coupon=coupon.cut(box(-24,24,27.,53.,-.1,2.5))
for x,y in ROOF_HOLES:
    coupon=coupon.cut(box(x-3,x+3,y-3,y+3,-.1,2.5))
washer=cz(0,0,2.25,0,.6).cut(cz(0,0,1.4,-.1,.7))

parts={'01_Main_Box':body,'02_Fan_Shroud_Retainer':guard,
       '03_IO_Fit_Panel':panel,'04_Square_Hole_Nut_Cap':cap,
       '05_Four_Hole_Fit_Coupon':coupon,'06_Small_Insulating_Washer':washer}
validation={'revision':PARAMETERS['revision'],'parts':{},'checks':{},'limitations':[
 'CAD/manifold checks establish geometry, not printed fit, hardware load capacity, cable access or cooling performance.',
 'Port heights except USB-C are nominal or drawing-derived; print and trial-fit 03_IO_Fit_Panel first.',
 'Cooler XY is a deliberately generous diagram-derived envelope, not a manufacturer 3D assembly.',
 'Bottom-side component courtyards checked to 4.30mm; tall added SSD heatsinks and custom add-ons require a new fit check.',
 'No slicer or physical thermal/load test has been performed.']}
solids={}
for name,shape in parts.items():
    shape=shape.clean();parts[name]=shape
    assert shape.val().isValid(),f'{name}: invalid CAD'
    assert len(shape.solids().vals())==1,f'{name}: {len(shape.solids().vals())} CAD solids'
    mesh=tm(shape)
    assert mesh.is_watertight and mesh.is_winding_consistent,name
    assert len(mesh.split(only_watertight=False))==1,f'{name}: disconnected mesh'
    cq.exporters.export(shape,str(OUT/(name+'.step')))
    mesh.export(OUT/(name+'.stl'))
    solids[name]=man(mesh)
    validation['parts'][name]={'valid_cad':True,'cad_solids':1,'mesh_components':1,
      'watertight':True,'volume_mm3':round(mesh.volume,3),'extents_mm':mesh.extents.round(3).tolist()}

# Collision checks use the actual decorated wedge, not a simplified bounding box.
wedge=man(trimesh.load_mesh(WEDGE))
offset=[68.9375,0,100.6]
for name in list(parts)[:3]:
    vol=overlap(solids[name].translate(offset),wedge)
    validation['checks'][name+'_vs_actual_wedge_mm3']=round(vol,6)
    assert vol<.02,(name,'wedge collision',vol)
for i,a in enumerate(list(parts)[:3]):
    for b in list(parts)[:3][i+1:]:
        vol=overlap(solids[a],solids[b]);validation['checks'][a+'_vs_'+b+'_mm3']=round(vol,6)
        assert vol<.01,(a,b,vol)
for x,y in ROOF_HOLES:
    installed=solids['04_Square_Hole_Nut_Cap'].translate([x+offset[0],y,42.2+offset[2]])
    assert overlap(installed,wedge)<.02,'nut cap/wedge collision'
validation['checks']['all_four_nut_caps_clear_actual_wedge']=True

pcb=box(-50.13,50.13,2.07,81.33,PCB_Z,PCB_Z+1.73)
pcb_m=man(pcb)
for name in list(parts)[:3]:
    vol=overlap(solids[name],pcb_m)
    validation['checks'][name+'_vs_max_PCB_mm3']=round(vol,6)
    assert vol<.01,(name,'PCB collision',vol)
# Bottom insertion: the carrier and all retained components approach from below.
# Retainer and fascia are removed; the board is already fastened to its retainer.
component_checks=[]
for item in json.loads((RESEARCH/'component_bounds.json').read_text()):
    if item['ref'].startswith('MEC'):continue
    lo,hi=np.array(item['xy_raw_mm'],float)+[-46,Y_SHIFT]
    lo-=.2;hi+=.2
    z0,z1=(PCB_Z+PCB_T,PCB_Z+1.73+4.3) if item['side']=='BOTTOM' else (PCB_Z-16.7,PCB_Z)
    envelope=man(box(lo[0],hi[0],lo[1],hi[1],z0,z1))
    installed=overlap(solids['01_Main_Box'],envelope)
    guard_hit=overlap(solids['02_Fan_Shroud_Retainer'],envelope)
    swept=man(box(lo[0],hi[0],lo[1],hi[1],-80.,z1))
    insertion=overlap(solids['01_Main_Box'],swept)
    assert installed<.02,(item['ref'],item['side'],'body collision',installed)
    assert guard_hit<.02,(item['ref'],item['side'],'retainer/post collision',guard_hit)
    assert insertion<.02,(item['ref'],item['side'],'insertion collision',insertion)
    component_checks.append({'ref':item['ref'],'side':item['side'],'installed_mm3':round(installed,6),'retainer_mm3':round(guard_hit,6),'insertion_mm3':round(insertion,6)})
validation['component_courtyard_checks']=component_checks

# Generous cooler keepout includes stock brackets and fan, with 4.57mm guard gap.
cooler=box(-38.,34.,32.2,84.2,PCB_Z-35.86,PCB_Z-.01)
cooler_m=man(cooler)
for name in list(parts)[:3]:
    vol=overlap(solids[name],cooler_m)
    validation['checks'][name+'_vs_cooler_clearance_mm3']=round(vol,6)
    assert vol<.02,(name,'cooler collision',vol)
validation['checks']['grille_clearance_below_conservative_height_mm']=round((PCB_Z-35.86)-(-16.),3)
validation['checks']['grille_projected_open_fraction']=round(sum(slots)/(76*57),3)

# Electronics references are labeled conservative envelopes, not printable parts.
tm(pcb).export(OUT/'reference_PCB.stl')
tm(cooler).export(OUT/'reference_Cooler.stl')
for p in PORTS:
    face=box(p['x0']-46,p['x1']-46,.1,5.5,PCB_Z-p['h'],PCB_Z)
    pm=man(face)
    assert overlap(solids['03_IO_Fit_Panel'],pm)<.02,('port panel',p['ref'])
    tm(face).export(OUT/('reference_Port_'+p['ref']+'.stl'))
(OUT/'parameters.json').write_text(json.dumps(PARAMETERS,indent=2)+'\n')
(OUT/'validation.json').write_text(json.dumps(validation,indent=2)+'\n')
(OUT/'render_assembly.json').write_text(json.dumps({'cap_positions':[[x,y,42.2] for x,y in ROOF_HOLES]},indent=2)+'\n')
assembly=cq.Assembly(name='V11_Fit_Prototype')
for name in list(parts)[:3]:assembly.add(parts[name],name=name)
for i,(x,y) in enumerate(ROOF_HOLES):
    assembly.add(parts['04_Square_Hole_Nut_Cap'],name=f'nut_cap_{i+1}',loc=cq.Location(cq.Vector(x,y,42.2)))
assembly.export(str(OUT/'V11_Assembly.step'))
print(json.dumps({'parts':validation['parts'],'checks':validation['checks'],'courtyards_checked':len(component_checks)},indent=2))
