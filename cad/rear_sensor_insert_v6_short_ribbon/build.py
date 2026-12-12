"""V6: intact short-ribbon camera/Sense stack, mm, U width/V forward/H up.
Camera front is at rear edge V=0. User measured electronics depth:25 mm.
Camera height adjustment accommodates the actual folded flex, not an extension.
"""
from pathlib import Path
import json,hashlib
import cadquery as cq
import trimesh
R=Path(__file__).resolve().parent;O=R/'output'
for d in ['STL','STEP','assembly_meshes','REFERENCE_ONLY','OPTIONAL_GAUGE']:(O/d).mkdir(parents=True,exist_ok=True)
C=22.032
XSHIFT=-.6386
def box(a,b,c,d,e,f):
    return cq.Workplane('XY').box(b-a,d-c,f-e).translate(((a+b)/2,(c+d)/2,(e+f)/2))
def cy(x,y,z,r,h):
    return cq.Workplane(cq.Plane(origin=(x,y,z),xDir=(1,0,0),normal=(0,1,0))).circle(r).extrude(h)
def cz(x,y,z,r,h):return cq.Workplane('XY',origin=(x,y,z)).circle(r).extrude(h)
def rib(poly,v0,v1):
    return cq.Workplane(cq.Plane(origin=(0,v1,0),xDir=(1,0,0),normal=(0,-1,0))).polyline(poly).close().extrude(v1-v0)

# Main insert: unchanged rear sill/tie locations, low cheeks and real supports.
holder=box(-16.5,16.5,.8,3.2,2,4.4)
for side in (-1,1):
    a,b=((-16.5,-14.1) if side<0 else (14.1,16.5))
    holder=holder.union(box(a,b,.8,44.5,2,19.4))
    for v in (12,27):holder=holder.cut(box(a-.2,b+.2,v-1.8,v+1.8,15,18.2))
    holder=holder.union(box(a,b,8.1,17.35,19.2,39.9))
    # Camera slot rails; the camera cradle is a separate moving part.
    aa,bb=((-16.2,-10.8) if side<0 else (10.8,16.2))
    rail=box(aa,bb,8.1,10.5,13,39.9)
    slot=box(side*13.5-1.4,side*13.5+1.4,7.9,10.7,26.5,35.5)
    slot=slot.union(cy(side*13.5,7.9,26.5,1.4,2.8)).union(cy(side*13.5,7.9,35.5,1.4,2.8))
    holder=holder.union(rail.cut(slot))
    p=[(10.8,13),(14.1,9.7),(16.5,9.7),(16.5,19.4),(10.8,19.4)]
    holder=holder.union(rib([(side*u,h) for u,h in p],8.1,10.5))
    # XIAO front short-end supports leave both GPIO rows and USB open.
    inner=7.6 if side<0 else 7.1
    for h0,h1 in [(18.5,20),(38,39.455)]:
        p=[(inner,h0),(14.1,h0-(14.1-inner)),(16.5,h0-(14.1-inner)),(16.5,h1),(inner,h1)]
        holder=holder.union(rib([(side*u,h) for u,h in p],14.3,15.85))
    aa,bb=((-11.4,-10.0) if side<0 else (9.2,10.6))
    for h0,h1 in [(18.1,19.1),(38.98,39.85)]:
        holder=holder.union(box(aa,bb,15.2,17.35,h0,h1))
    # Two pilots for the vertical PCB retainer, away from GPIO.
    holder=holder.union(box(side*13.5-2.7,side*13.5+2.7,13,17.35,26.3,31.7))
    holder=holder.cut(cy(side*13.5,13,29,1.05,4.6))
    # Shelf rests at the rear and front; middle posts carry the screws.
    a,b=((-16.5,-14.1) if side<0 else (14.1,16.5))
    holder=holder.union(box(a,b,8.1,10.5,39.7,41.2))
    holder=holder.union(box(a,b,36.3,38.7,19.2,41.2))
    for v0,v1 in [(8.1,10.5),(36.3,38.7)]:
        p=[(11.3,41.2),(14.1,38.4),(16.5,38.4),(16.5,41.2)]
        holder=holder.union(rib([(side*u,h) for u,h in p],v0,v1))
    holder=holder.union(box(a,b,23.8,26.2,19.2,41.2))
    u=side*13.5
    ramp=(cq.Workplane('XY',origin=(u,25,35.3)).rect(5.4,2.4)
          .workplane(offset=1.5).rect(5.4,5.4).loft())
    holder=holder.union(ramp).union(box(u-2.7,u+2.7,22.3,27.7,36.75,41.2))
    holder=holder.cut(cz(u,25,37.5,1.05,4))
# Head tracks behind the slotted rails keep the height-lock screws clear of
# the upright and the front of the PCB pilot bosses over the full travel.
for u in (-13.5,13.5):
    track=box(u-2.55,u+2.55,10.5,13.7,26.5,35.5)
    track=track.union(cy(u,10.5,26.5,2.55,3.2)).union(cy(u,10.5,35.5,2.55,3.2))
    holder=holder.cut(track)
holder=holder.clean()

# Vertical XIAO retainer: 0.25 mm pad gap, no holes through the PCB.
keeper=box(-12.5,12.5,17.35,19.75,17,40.65)
keeper=keeper.cut(box(-10.8,10.8,17.1,20,19.1,38.98))
for u in (-13.5,13.5):
    keeper=keeper.union(cy(u,17.35,29,2.7,2.4)).cut(cy(u,17.1,29,1.4,3))
keeper=keeper.clean()

# Camera cassette: front square corners retain the housing; lens is free.
cradle=box(-12.5,12.5,-1.8,6.9,C-8.5,C+8.7)
for u in (-13.5,13.5):
    plane=cq.Plane(origin=(u,-1.8,C+4.5),xDir=(1,0,0),normal=(0,1,0))
    taper=cq.Workplane(plane).circle(1.25).workplane(offset=3.2).circle(2.7).loft()
    cradle=cradle.union(taper).union(cy(u,1.4,C+4.5,2.7,5.5))
cradle=cradle.cut(cy(0,-2,C,7.8,9.2))
cradle=cradle.cut(box(-7.3,7.3,0,7.2,C-7.3,C+7.3))
cradle=cradle.cut(box(-11.4,11.4,3.8,7.2,C-2.4,C+2.4))
cradle=cradle.cut(box(-6.7,6.7,5.3,7.2,C+4,C+8.9))
for u in (-13.5,13.5):cradle=cradle.cut(cy(u,1.4,C+4.5,1.05,5.8))
cradle=cradle.clean()
clamp=box(-12.5,12.5,6.9,8.1,C-8.5,C+8.7)
for u in (-13.5,13.5):clamp=clamp.union(cy(u,6.9,C+4.5,2.7,1.2))
clamp=clamp.cut(box(-5.8,5.8,6.7,8.3,C-6.15,C+6.15))
clamp=clamp.cut(box(-6.7,6.7,6.7,8.3,C+4,C+8.9))
for u in (-13.5,13.5):clamp=clamp.cut(cy(u,6.7,C+4.5,1.4,1.6))
clamp=clamp.clean()

shelf=box(-12.5,12.5,.8,42,41.2,43.6).edges('|Z').fillet(.6)
for u in (-13.5,13.5):shelf=shelf.union(cz(u,25,41.2,2.7,2.4)).cut(cz(u,25,41,1.4,3))
shelf=shelf.clean()
parts={'01_MAIN_sensor_carrier':holder,'02_XIAO_retaining_frame':keeper,'03_LIDAR_tape_shelf':shelf,
       '04_CAMERA_back_clamp':clamp,'05_CAMERA_sliding_cradle':cradle}
records=[]
def export_part(n,s,d):
    assert s.val().isValid() and len(s.solids().vals())==1,n
    cq.exporters.export(s,str(O/'STEP'/(n+'.step')))
    printed=s
    if n in ('02_XIAO_retaining_frame','04_CAMERA_back_clamp','05_CAMERA_sliding_cradle'):
        printed=s.rotate((0,0,0),(1,0,0),90)
    b=printed.val().BoundingBox();printed=printed.translate((-b.xmin,-b.ymin,-b.zmin))
    p=O/d/(n+'.stl');cq.exporters.export(printed,str(p),tolerance=.035,angularTolerance=.08)
    m=trimesh.load(p,force='mesh');m.merge_vertices(digits_vertex=5)
    assert m.is_volume and m.is_watertight and m.is_winding_consistent,n
    assert m.unique_faces().all() and m.nondegenerate_faces().all(),n
    records.append(dict(name=n,quantity=1,file=str(p.relative_to(O)),mm=m.extents.tolist(),
                        volume_mm3=float(m.volume),watertight=True,valid_solid=True,
                        sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
for n,s in parts.items():
    export_part(n,s,'STL')
    cq.exporters.export(s,str(O/'assembly_meshes'/(n+'.stl')),tolerance=.035)
export_part('OPTIONAL_lower_fit_gauge',holder.intersect(box(-18,18,0,46,1,8)).clean(),'OPTIONAL_GAUGE')

# The stripped reference is already vertical, USB down / camera toward -V.
xiao=cq.importers.importStep(str(R/'references/XIAO_Sense_without_standard_camera.step')).translate((XSHIFT,2.85,6.5))
cq.exporters.export(xiao,str(O/'REFERENCE_ONLY/XIAO_positioned.step'))
camera=box(-6.95,6.95,0,6.52,C-6.95,C+6.95).union(cy(0,-7.9,C,7.2,7.92))
for u in (-9,9):
    camera=camera.union(cy(u,4.52,C,2,2)).union(box(min(u,0),max(u,0),4.52,6.52,C-2,C+2))
    camera=camera.cut(cy(u,4.4,C,.75,2.3))
refs={'REF_XIAO_Sense':xiao,'REF_M12_camera_catalog_envelope':camera.clean(),
      'REF_insulating_tape_ASSUMED_1mm':box(-9,9,4,40,43.6,44.6),
      'REF_lidar_PCB_40x20':box(-10,10,3,43,44.6,46.2),
      'REF_lidar_USB_5mm':box(-4.5,4.5,0,8,46.2,51.2),
      'REF_lidar_connector_10mm':box(-6,6,37,43,46.2,56.2),
      'REF_XIAO_USB_plug_allowance':box(-6+XSHIFT,6+XSHIFT,9,18,3.2,15.392)}
heads=None
for u in (-13.5,13.5):
    for v,h in [(10.5,C+4.5),(19.75,29)]:
        s=cy(u,v,h,2.5,3);heads=s if heads is None else heads.union(s)
    heads=heads.union(cz(u,25,43.6,2.5,3))
refs['REF_M2p5_screw_heads_D5_H3']=heads
camera_pads=None;board_pads=None
for side in (-1,1):
    a,b=((-6.8,-5.9) if side<0 else (5.9,6.8))
    for h0,h1 in [(C-6.2,C-3.4),(C+1,C+3.8)]:
        p=box(a,b,6.52,6.9,h0,h1);camera_pads=p if camera_pads is None else camera_pads.union(p)
    # Stay inward of the rounded PCB corners; every pad needs real area.
    a,b=((-7.2,-5.9) if side<0 else (5.9,7.2))
    for h0,h1 in [(18.6,19.0),(39.1,39.4)]:
        p=box(a,b,17.1,17.35,h0,h1);board_pads=p if board_pads is None else board_pads.union(p)
refs['REF_soft_camera_edge_pads_compressed_0p38mm']=camera_pads
refs['REF_soft_PCB_end_pads_compressed_0p25mm']=board_pads
for n,s in refs.items():cq.exporters.export(s,str(O/'assembly_meshes'/(n+'.stl')),tolerance=.035)
hits={}
for n,s in parts.items():
    for k,t in refs.items():
        v=s.intersect(t).val().Volume();hits[n+' / '+k]=round(v,6)
        assert v<.001,(n,k,v)
    for k,t in parts.items():
        if n<k:assert s.intersect(t).val().Volume()<.001,(n,k)
for u in (-7.6229+XSHIFT,7.6229+XSHIFT):
    pin=box(u-1.6,u+1.6,17.1,31.85,19.951,38.131)
    service=box(u-2.35,u+2.35,17.1,31.85,19.201,38.881)
    for n,s in parts.items():assert s.intersect(service).val().Volume()<.001,('GPIO service',n)
    assert heads.intersect(service).val().Volume()<.001,'heads / GPIO'
    cq.exporters.export(pin,str(O/'assembly_meshes'/('REF_pin_access_'+str(u)+'.stl')))
for n,s in refs.items():
    if s is not heads:assert heads.intersect(s).val().Volume()<.001,('head',n)

# Body-only escape probes; ears never supply retention.
body=box(-6.95,6.95,0,6.52,C-6.95,C+6.95)
retention={}
for label,d in [('rear',(0,-.05,0)),('forward',(0,.45,0)),('left',(-.4,0,0)),
                ('right',(.4,0,0)),('down',(0,0,-.4)),('up',(0,0,.4))]:
    v=body.translate(d).intersect(cradle.union(clamp)).val().Volume()
    assert v>.01,('camera stop',label,v);retention[label]=round(v,6)
for i in range(21):assert camera.translate((0,i*.5,0)).intersect(cradle).val().Volume()<.001,('camera insertion',i)
assert camera_pads.intersect(body.translate((0,.05,0))).val().Volume()>.1
assert board_pads.intersect(xiao.translate((0,.05,0))).val().Volume()>.01
PCB_pad_probes=[s.intersect(xiao.translate((0,.05,0)).val()).Volume() for s in board_pads.solids().vals()]
assert len(PCB_pad_probes)==4 and min(PCB_pad_probes)>.015,('PCB pad bearing',PCB_pad_probes)
# The camera flex exits toward the Sense connector above the camera, with
# an open 13.4 mm notch. The opposite bridge keeps the clamp in one piece.
flex_exit=box(-6.7,6.7,6.52,8.3,C+4,C+10)
assert max(s.intersect(flex_exit).val().Volume() for s in [holder,cradle,clamp,keeper])<.001,'upper flex exit'
# Camera cassette is movable without printed or rigid electronic collisions.
adjustment=[]
for i in range(19):
    h=22+i*.5;delta=h-C
    moving=[cradle.translate((0,0,delta)),clamp.translate((0,0,delta)),camera.translate((0,0,delta)),
            camera_pads.translate((0,0,delta))]
    fixed=[holder,keeper,shelf,xiao,refs['REF_XIAO_USB_plug_allowance']]
    max_hit=max(s.intersect(t).val().Volume() for s in moving for t in fixed)
    assert max_hit<.001,('camera height travel',h,max_hit)
    for u in (-13.5,13.5):
        head=cy(u,10.5,h+4.5,2.5,3)
        assert max(head.intersect(t).val().Volume() for t in fixed)<.001,('moving camera head',h,u)
    adjustment.append({'H_mm':h,'max_rigid_overlap_mm3':round(max_hit,6)})
# Tape and supporting rests contact their neighbors.
assert shelf.intersect(refs['REF_insulating_tape_ASSUMED_1mm'].translate((0,0,-.05))).val().Volume()>30
rests={}
for label,v0,v1 in [('rear',8,11),('front',36,39)]:
    value=shelf.translate((0,0,-.05)).intersect(holder).intersect(box(-17,17,v0,v1,40,42)).val().Volume()
    assert value>.08,('shelf rest',label,value);rests[label]=value
report={'parts':records,'rigid_electronics_collision_mm3':hits,'pin_access_clear':True,
        'keeper_pin_access_horizontal_margin_checked_mm':.75,
        'fasteners':'4x M2.5x6: PCB frame and shelf; 2x M2.5x8: camera clamp plus height slots; D5xH3 heads',
        'user_measured_connected_electronics_depth_mm':25,
        'camera_lens_front_V_mm':-7.9,'XIAO_back_V_mm':17.1,
        'camera_housing_front_rear_edge_V_mm':0,'camera_height_default_mm':C,
        'camera_height_adjustable_range_mm':[22,31],
        'camera_height_range_rigid_clearance_checked':adjustment,
        'flex_reach_across_adjustment_range_verified':False,
        'camera_retention_stop_probe_mm3':retention,'camera_ear_fasteners_required':False,
        'camera_back_clamp_thickness_mm':1.2,'camera_soft_pad_stock_mm':.5,
        'camera_pad_compressed_gap_mm':.38,'PCB_soft_pad_stock_mm':.3,'PCB_pad_gap_mm':.25,
        'all_four_PCB_pad_contact_probe_mm3':PCB_pad_probes,
        'camera_flex_exit_direction':'up toward Sense camera connector',
        'camera_flex_exit_notch_width_mm':13.4,'printed_upper_flex_exit_clear':True,
        'XIAO_native_USB_down_vertical':True,'front_and_rear_shelf_rest_probes_mm3':rests,
        'physical_fit_verified':False,'local_to_V14_print':[[0,1,0,-74.5],[1,0,0,0],[0,0,-1,62],[0,0,0,1]],
        'uncertainty':['Camera head size still from catalog; verify actual unit using the sliding cradle and clamp first.',
                       'Native connected unit measured25mm; lens cap versus operating lens-face difference and exact short flex bends require dry fit.',
                       'Do not force camera to any height; choose its natural connected position within slot travel.',
                       'PCB thickness, printed pilots, header/USB plugs, complete cable routing and continuous arm motion require physical acceptance.']}
(O/'geometry_validation.json').write_text(json.dumps(report,indent=2)+'\n')
A=cq.Assembly(name='Toto_V6_SHORT_RIBBON_CONNECTED_STACK')
for n,s in parts.items():A.add(s,name=n,color=cq.Color(.92,.44,.06))
for n,s in refs.items():A.add(s,name=n,color=cq.Color(.05,.25,.15))
A.save(str(O/'REFERENCE_ONLY/ASSEMBLY_NOT_FOR_PRINTING.step'))
print(json.dumps({'print_parts':len(parts),'max_electronics_overlap':max(hits.values()),'camera_H_mm':C,'electronics_depth_mm':25}))
