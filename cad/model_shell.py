"""Roomba 531 enclosure fit draft. Units: mm. Run using cad/.venv/bin/python.
The 531 mounting pattern and connector models remain unverified.
"""
import argparse, math, json
from pathlib import Path
import cadquery as cq

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output-dir',type=Path,default=None,
    help='Separate generated-artifact directory; leaves original parameters untouched.')
parser.add_argument('--diameter-increase',type=float,default=0.0,
    help='Increase shell inner and outer diameters by this many mm without scaling interfaces.')
args=parser.parse_args()
if not math.isfinite(args.diameter_increase) or args.diameter_increase<0:
    parser.error('--diameter-increase must be finite and non-negative')
if args.diameter_increase and (args.output_dir is None or args.output_dir.resolve()==ROOT/'output'):
    parser.error('Diameter revisions require a separate --output-dir to preserve the original files')
OUT=args.output_dir.resolve() if args.output_dir is not None else ROOT/'output'
OUT.mkdir(parents=True,exist_ok=True)
P={'plate_diameter':292.1,'upper_plate_diameter':241.3,'height':88.9,'diametral_clearance':1.2,
   'wall':3.0,'base_flange_width':25.0,'base_flange_thickness':3.0,
   'tape_lane_width':20.0,'tape_lane_depth':1.0,'tape_lane_inner_margin':1.5,
   'front_yaw':20.0,'sensor_center_height':44.45,
   'seam_tab_radial_width':16.0,'seam_tab_height':16.0,
   'magnet_diameter':8.0,'magnet_diametral_clearance':.3,
   'magnet_thickness':4.0,'magnet_thickness_confirmed':True,
   'seam_tab_levels':[22.0,44.45,66.0],
   'magnet_depth_clearance':.2,'magnet_back_wall':2.0}
if (ROOT/'parameters.json').exists():
    P.update(json.loads((ROOT/'parameters.json').read_text()))
ri=(P['plate_diameter']+P['diametral_clearance']+args.diameter_increase)/2
ro=ri+P['wall']
h=P['height']
print('Nominal shell diameters (inner/outer):',2*ri,2*ro,'wall:',P['wall'],flush=True)
# Local insert: x=board width, y=board height, z=outward face normal.
# Centers inferred from the manufacturer's dimension drawing, origin at board center.
board_holes=[(-17.5,10.25),(17.5,10.25),(-17.5,-4.75),(17.5,-4.75),(-7.5,-10.25),(7.5,-10.25)]
outer_holes=[(x,y) for x in (-26.,26.) for y in (-18.,18.)]
face_radius=ro-4

def radial(s, angle, radius=face_radius, z=P['sensor_center_height']):
    # Maps local X to tangential +Y, local Y to vertical +Z, local Z to radial +X.
    return s.rotate((0,0,0),(1,0,0),90).rotate((0,0,0),(0,0,1),90).translate((radius,0,z)).rotate((0,0,0),(0,0,1),angle)

def insert():
    s=cq.Workplane('XY').rect(60,44).rect(44,29.5).extrude(3)
    for x,y in board_holes:
        pad=cq.Workplane('XY').center(x,y).circle(3.25).extrude(3)
        if abs(x)>10:
            rib=cq.Workplane('XY').center(math.copysign(23,x),y).rect(12,4).extrude(3)
        else:
            rib=cq.Workplane('XY').center(x,-16).rect(4,11).extrude(3)
        s=s.union(pad).union(rib)
    for x,y in board_holes+outer_holes:
        s=s.cut(cq.Workplane('XY').workplane(offset=-1).center(x,y).circle(1.65).extrude(5))
    return s.clean()

# Continuous skirt with an inward lip for mounting tape against the underside
# of the existing lower plate. No unverified mounting-hole pattern is drilled.
body=cq.Workplane('XY').circle(ro).circle(ri).extrude(h)
# The lip supports the existing plate from underneath; it must not occupy it.
body=body.union(cq.Workplane('XY').circle(ri+.5).circle(ri-P['base_flange_width']).extrude(-P['base_flange_thickness']))
# Flat 20 mm tape lane, recessed 1 mm to keep the plate datum unchanged.
tape_inner=ri-P['base_flange_width']+P['tape_lane_inner_margin']
tape_outer=tape_inner+P['tape_lane_width']
assert tape_outer<ri and 0<P['tape_lane_depth']<P['base_flange_thickness']
body=body.cut(cq.Workplane('XY').workplane(offset=-P['tape_lane_depth'])
 .circle(tape_outer).circle(tape_inner).extrude(P['tape_lane_depth']+.1))
# No IR notch: the existing lower plate is 25.4 mm above the Roomba top.
# Three identical removable sensor inserts, with accessible backs and no backing plate.
top_inner=(P['upper_plate_diameter']+P['diametral_clearance'])/2
top_rim=cq.Workplane('XY').workplane(offset=h-3).circle(ri+.5).circle(top_inner).extrude(3)
# Engrave the top cap as a simple ring before it joins the complex enclosure.
for angle in range(0,360,30):
    print('Segmenting top rim',angle,flush=True)
    tool=cq.Workplane('XY').workplane(offset=h-.6).center((top_inner+ri+.5)/2,0).rect(ri+.5-top_inner+2,P['imperial_groove_width']).extrude(1).rotate((0,0,0),(0,0,1),angle)
    top_rim=top_rim.cut(tool)
body=body.union(top_rim)

angles=[-P['front_yaw'],P['front_yaw'],180.]
for a in angles:
    print('Building sensor opening',a,flush=True)
    for x,y in outer_holes:
        boss=cq.Workplane('XY').workplane(offset=-7).center(x,y).circle(3.5).extrude(7)
        body=body.union(radial(boss,a))
    through=cq.Workplane('XY').workplane(offset=-15).rect(44,29.5).extrude(35)
    recess=cq.Workplane('XY').rect(60.4,44.4).extrude(20)
    body=body.cut(radial(through,a)).cut(radial(recess,a))
    for x,y in outer_holes:
        hole=cq.Workplane('XY').workplane(offset=-15).center(x,y).circle(1.65).extrude(35)
        body=body.cut(radial(hole,a))
# A blank service insert on the left, pending connector selection.
# Negative 90 degrees is viewer-left facing the front (robot-right).
print('Building service panel',flush=True)
port_angle=-90.
port_holes=[(x,y) for x in (-32.,32.) for y in (-18.,18.)]
for x,y in port_holes:
    boss=cq.Workplane('XY').workplane(offset=-8).center(x,y).circle(3.5).extrude(8)
    body=body.union(radial(boss,port_angle))
body=body.cut(radial(cq.Workplane('XY').workplane(offset=-15).rect(54,29).extrude(35),port_angle))
body=body.cut(radial(cq.Workplane('XY').rect(72.4,44.4).extrude(20),port_angle))
for x,y in port_holes:
    body=body.cut(radial(cq.Workplane('XY').workplane(offset=-15).center(x,y).circle(1.65).extrude(35),port_angle))
blank=cq.Workplane('XY').rect(72,44).extrude(3)
for x,y in port_holes:
    blank=blank.cut(cq.Workplane('XY').workplane(offset=-1).center(x,y).circle(1.65).extrude(5))

# Removable fan carrier on robot-left, opposite the service connectors.
fan_outer_holes=[(x,y) for x in (-23.,23.) for y in (-23.,23.)]
fan_holes=[(x,y) for x in (-P['fan_hole_pitch']/2,P['fan_hole_pitch']/2) for y in (-P['fan_hole_pitch']/2,P['fan_hole_pitch']/2)]
fan_angle=P['fan_angle']; fan_z=P['fan_center_height']
for x,y in fan_outer_holes:
    boss=cq.Workplane('XY').workplane(offset=-9).center(x,y).circle(3.5).extrude(9)
    body=body.union(radial(boss,fan_angle,z=fan_z))
body=body.cut(radial(cq.Workplane('XY').workplane(offset=-20).circle(18).extrude(40),fan_angle,z=fan_z))
body=body.cut(radial(cq.Workplane('XY').rect(54.4,54.4).extrude(20),fan_angle,z=fan_z))
# Clearance pocket for the carrier's rear 2 mm spacer at the curved wall.
body=body.cut(radial(cq.Workplane('XY').workplane(offset=-2.2).rect(40.4,40.4).extrude(2.3),fan_angle,z=fan_z))
for x,y in fan_outer_holes:
    body=body.cut(radial(cq.Workplane('XY').workplane(offset=-20).center(x,y).circle(1.65).extrude(40),fan_angle,z=fan_z))
fan_carrier=cq.Workplane('XY').rect(54,54).extrude(3)
# Hex guard: 5 mm flat-to-flat openings, 1.2 mm nominal webs, 1 mm rim.
hex_radius=5/math.sqrt(3); grid_radius=6.2/math.sqrt(3)
grille_clip=cq.Workplane('XY').circle(17).extrude(3)
free_area=0
for ix in range(-4,5):
    for iy in range(-4,5):
        x=ix*1.5*grid_radius; y=(iy+(ix%2)*.5)*6.2
        hole=cq.Workplane('XY').center(x,y).polygon(6,2*hex_radius).extrude(3).intersect(grille_clip)
        if hole.solids().size():
            free_area+=hole.val().Volume()/3
            fan_carrier=fan_carrier.cut(hole)
# Two millimetres of stand-off between the fan frame and guard.
fan_carrier=fan_carrier.union(cq.Workplane('XY').rect(40,40).circle(18).extrude(-2))
for x,y in fan_outer_holes+fan_holes:
    fan_carrier=fan_carrier.cut(cq.Workplane('XY').workplane(offset=-3).center(x,y).circle(1.65).extrude(7))
fan_carrier=fan_carrier.clean()
# Low vertical capsules have short 3 mm print bridges and clear the lower plate.
for angle in P['intake_angles']:
    for i in range(P['intake_slots_per_bank']):
        slot=cq.Workplane('XY').workplane(offset=-15).center((i-5.5)*5,0).slot2D(P['intake_slot_height'],P['intake_slot_width'],90).extrude(35)
        body=body.cut(radial(slot,angle,z=P['intake_center_height']))
# Round GC9A01 screen: board clearance plus header notch, no invented PCB hole pattern.
screen_holes=[(x,y) for x in (-18.5,18.5) for y in (-24.,24.)]
for x,y in screen_holes:
    boss=cq.Workplane('XY').workplane(offset=-6).center(x,y).circle(2.7).extrude(6)
    body=body.union(radial(boss,0,radius=face_radius+2,z=P['screen_center_height']))
body=body.cut(radial(cq.Workplane('XY').workplane(offset=-15).rect(36.6,44.6).extrude(35),0,radius=face_radius+2,z=P['screen_center_height']))
body=body.cut(radial(cq.Workplane('XY').rect(42.4,54.4).extrude(20),0,radius=face_radius+2,z=P['screen_center_height']))
body=body.cut(radial(cq.Workplane('XY').workplane(offset=-15).center(0,25).rect(22,10).extrude(15),0,radius=face_radius+2,z=P['screen_center_height']))
screen_bezel=cq.Workplane('XY').rect(42,54).circle(P['screen_aperture']/2).extrude(3)
for x,y in screen_holes:
    drill=cq.Workplane('XY').workplane(offset=-15).center(x,y).circle(1.2).extrude(35)
    body=body.cut(radial(drill,0,radius=face_radius+2,z=P['screen_center_height']))
    screen_bezel=screen_bezel.cut(drill)
# Six visible-light LED sockets above the front sensors (generic 5 mm LEDs).
for angle in P['led_angles']:
    for x in (-10.,0.,10.):
        collar=cq.Workplane('XY').workplane(offset=-5).center(x,0).circle(3.8).extrude(5)
        body=body.union(radial(collar,angle,radius=face_radius+2,z=P['led_center_height']))
        drill=cq.Workplane('XY').workplane(offset=-15).center(x,0).circle(P['led_hole_diameter']/2).extrude(35)
        body=body.cut(radial(drill,angle,radius=face_radius+2,z=P['led_center_height']))
slot_area=(P['intake_slot_height']-P['intake_slot_width'])*P['intake_slot_width']+math.pi*(P['intake_slot_width']/2)**2
vent_spec={'fan_mm':P['fan_size'],'fan_bearing_deg':fan_angle,'fan_center_height_mm':fan_z,
 'fan_mount_hole_pitch_mm':P['fan_hole_pitch'],'mount_hole_diameter_mm':3.3,'fan_guard_spacing_mm':2,
 'fan_grille_open_area_mm2':free_area,'intake_free_area_local_mm2':slot_area*len(P['intake_angles'])*P['intake_slots_per_bank'],
 'intake_slots':len(P['intake_angles'])*P['intake_slots_per_bank'],'intake_slot_mm':[P['intake_slot_width'],P['intake_slot_height']],
 'air_path':'Low front/service/rear intakes to higher robot-left fan exhaust',
 'hole_pattern_source':'https://www.noctua.at/en/products/nf-a4x10-5v/specifications',
 'screen_source':'https://www.amazon.com/dp/B0H7HWTKQ9','screen':'33 mm round aperture; removable 42 x 54 mm bezel; 36 x 44 x 2.8 mm board clearance and top header notch; PCB fastening by tape to bezel, exact hole pattern unverified',
 'leds':'Six generic 5 mm red LEDs in 5.2 mm sockets; current limiting and wiring supplied separately',
 'electronics':['Arduino','two power regulators','battery','three ToF sensors','flight controller','GPS','USB hub'],
 'thermal_validation':'Installed airflow and heat load are unmeasured. Check regulator and battery temperatures under sustained load.'}
(OUT/'ventilation-spec.json').write_text(json.dumps(vent_spec,indent=2)+'\n')

# Star Wars Imperial details are physical geometry in the exported meshes.
print('Embedding Imperial armor, insignia and ID',flush=True)
emboss_h=P['imperial_emboss_height']; groove_depth=P['imperial_groove_depth']
emboss_band=cq.Workplane('XY').circle(ro+emboss_h).circle(ro-.2).extrude(h)
groove_band=cq.Workplane('XY').circle(ro+emboss_h+.2).circle(ro-groove_depth).extrude(h)
features=[]
# Raised six-spoke Imperial crest, conforming to the cylindrical skin.
crest=cq.Workplane('XY').circle(16).circle(14).extrude(12).translate((0,0,-4))
crest=crest.union(cq.Workplane('XY').polygon(6,14).extrude(12).translate((0,0,-4)))
for angle in range(0,360,60):
    spoke=cq.Workplane('XY').center(10.5,0).rect(10,4).extrude(12).translate((0,0,-4))
    crest=crest.union(spoke.rotate((0,0,0),(0,0,1),angle))
features.append(radial(crest,P['imperial_badge_angle'],radius=ro-3,z=P['imperial_badge_height']).intersect(emboss_band))
# Unit designation above the rear sensor, printed into the shell rather than a decal.
unit_id=cq.Workplane('XY').text('I-531',7,12,font='Arial',kind='bold',halign='center',valign='center',combine=False).translate((0,0,-4))
features.append(radial(unit_id,180,radius=ro-3,z=75).intersect(emboss_band))
# Check that added theme geometry cannot cover functional openings or LED sockets.
protected=[]
for angle in angles:
    protected.append(radial(cq.Workplane('XY').workplane(offset=-20).rect(60.4,44.4).extrude(40),angle))
protected.append(radial(cq.Workplane('XY').workplane(offset=-20).rect(72.4,44.4).extrude(40),port_angle))
protected.append(radial(cq.Workplane('XY').workplane(offset=-20).rect(54.4,54.4).extrude(40),fan_angle,z=fan_z))
protected.append(radial(cq.Workplane('XY').workplane(offset=-20).rect(42.4,54.4).extrude(40),0,radius=face_radius+2,z=P['screen_center_height']))
for angle in P['led_angles']:
    for x in (-10,0,10):
        protected.append(radial(cq.Workplane('XY').workplane(offset=-20).center(x,0).circle(4).extrude(40),angle,radius=face_radius+2,z=P['led_center_height']))
# Expanded bank envelope protects every intake aperture, not just its center.
for angle in P['intake_angles']:
    protected.append(radial(cq.Workplane('XY').workplane(offset=-20).rect(59,13.4).extrude(40),angle,z=P['intake_center_height']))
# Broad chamfered armor plates follow the concept's closed, angular seams.
# These are integral relief skins, not separate covers or added hardware.
keepout_compound=cq.Workplane(obj=cq.Compound.makeCompound([p.val() for p in protected]))
plate_band=cq.Workplane('XY').circle(ro+P['imperial_plate_relief']).circle(ro-.2).extrude(h)
def chamfered_outline(width,height,chamfer):
    x,y=width/2,height/2;c=chamfer
    return [(-x+c,-y),(x-c,-y),(x,-y+c),(x,y-c),(x-c,y),(-x+c,y),(-x,y-c),(-x,-y+c)]
def seam_stroke(points):
    result=None
    for a,b in zip(points,points[1:]+points[:1]):
        dx,dy=b[0]-a[0],b[1]-a[1]
        tool=cq.Workplane('XY').workplane(offset=-70).center((a[0]+b[0])/2,(a[1]+b[1])/2).slot2D(math.hypot(dx,dy)+P['imperial_groove_width'],P['imperial_groove_width'],math.degrees(math.atan2(dy,dx))).extrude(100)
        result=tool if result is None else result.union(tool)
    return result
plate_layout=[
    ('front_visor_plate',0,45,190,78,10),
    ('front_left_flank',58,44,62,76,9),
    ('front_right_flank',-58,44,62,76,9),
    ('fan_plate',90,45,72,78,7),
    ('crest_plate',115,45,52,76,9),
    ('rear_sensor_plate',180,44,76,76,7),
    ('service_plate',-90,45,88,78,8)]
seam_tools=[]
for name,angle,z,width,height,chamfer in plate_layout:
    print('Building plate outline',name,flush=True)
    outline=chamfered_outline(width,height,chamfer)
    skin=cq.Workplane('XY').workplane(offset=-70).polyline(outline).close().extrude(100)
    skin=radial(skin,angle,radius=ro-3,z=z).intersect(plate_band).cut(keepout_compound)
    if P['imperial_plate_relief']>0:features.append(skin)
    cut=radial(seam_stroke(outline),angle,radius=ro-3,z=z).intersect(groove_band).cut(keepout_compound)
    seam_tools.append(cut)
# Upper cap has circumferential division plus short panel boundaries.
for z in (5.,72.,84.):
    seam_tools.append(cq.Workplane('XY').workplane(offset=z-P['imperial_groove_width']/2).circle(ro+emboss_h+.2).circle(ro-groove_depth).extrude(P['imperial_groove_width']).cut(keepout_compound))
theme_checks=[]
for i,feature in enumerate(features):
    assert feature.solids().size()>0,f'empty theme detail {i}'
    for j,keepout in enumerate(protected):
        overlap=feature.intersect(keepout).val().Volume()
        theme_checks.append({'feature':i,'keepout':j,'overlap_mm3':overlap,'passed':overlap<.01})
assert all(c['passed'] for c in theme_checks),[c for c in theme_checks if not c['passed']]
print('Fusing armor plate reliefs',flush=True)
body=cq.Workplane(obj=body.val().fuse(*[solid for feature in features for solid in feature.solids().vals()]))
label_guard=radial(cq.Workplane('XY').workplane(offset=-20).rect(40,12).extrude(40),180,radius=ro-3,z=75)
print('Cutting armor seams',flush=True)
for i,tool in enumerate(seam_tools):
    print('Engraving seam group',i+1,'of',len(seam_tools),flush=True)
    body=body.cut(tool.cut(label_guard,clean=False),clean=False)
# Keep split faces: OCCT unification stalls at these shallow curved seam junctions.
(OUT/'imperial-theme-spec.json').write_text(json.dumps({
 'style':'Star Wars Imperial droid','physical_details':['seven chamfered armor plate outlines with closed angular seams','segmented upper cap and radial top-rim seams','six-spoke raised Imperial crest','raised I-531 unit designation'],
 'plate_relief_mm':P['imperial_plate_relief'],'plate_layout':plate_layout,'emboss_height_mm':emboss_h,'groove_depth_mm':groove_depth,'groove_width_mm':P['imperial_groove_width'],
 'minimum_nominal_wall_at_grooves_mm':P['wall']-groove_depth,
 'feature_keepout_checks':theme_checks,
 'filament_finish':'Details are part of the shell mesh. Charcoal filament and optional red/silver paint provide the finish; STL does not encode colors.'},indent=2)+'\n')

# Split at diagonal bearings to keep all openings away from the seams.
# Joining tabs extend inward. Each seam has three pairs of opposing round
# magnet pockets; magnet axes are tangent to the shell at the seam.
magnet_pocket_d=P['magnet_diameter']+P['magnet_diametral_clearance']
magnet_pocket_depth=P['magnet_thickness']+P['magnet_depth_clearance']
tab_depth=magnet_pocket_depth+P['magnet_back_wall']
tab_center_r=ri-P['seam_tab_radial_width']/2+.5
magnet_center_r=tab_center_r-.5
assert P['seam_tab_height']>magnet_pocket_d+4
assert P['seam_tab_radial_width']>magnet_pocket_d+4
def seam_tab(angle, inside_direction):
    t=cq.Workplane('XY').box(P['seam_tab_radial_width'],tab_depth,P['seam_tab_height'])
    t=t.translate((tab_center_r,inside_direction*tab_depth/2,0))
    pocket=cq.Solid.makeCylinder(magnet_pocket_d/2,magnet_pocket_depth+.05,
      cq.Vector(magnet_center_r,-inside_direction*.05,0),cq.Vector(0,inside_direction,0))
    t=t.cut(cq.Workplane(obj=pocket))
    return t.rotate((0,0,0),(0,0,1),angle)

assembly=cq.Assembly(name='Roomba_531_shell_FIT_DRAFT')
reports=[]
for i,center in enumerate([0.,90.,180.,270.]):
    print('Building quarter',center,flush=True)
    lo,hi=center-45,center+45
    points=[(0,0)]+[(600*math.cos(math.radians(a)),600*math.sin(math.radians(a))) for a in (lo,hi)]
    wedge=cq.Workplane('XY').polyline(points).close().extrude(h+P['base_flange_thickness']+2).translate((0,0,-P['base_flange_thickness']-1))
    part=body.intersect(wedge,clean=False)
    for a,side in [(lo,1),(hi,-1)]:
        for z in P['seam_tab_levels']:
            part=part.union(seam_tab(a,side).translate((0,0,z)),clean=False)
    # Preserve boolean faces rather than merging the seam junctions.
    if not part.val().isValid():
        part.val().exportBrep(str(OUT/f'debug_quarter_{int(center)}.brep'))
        before=part.val().Volume()
        fixed=part.val().fix()
        print('Healing quarter topology',center,'solids',len(part.solids().vals()),'volume delta',fixed.Volume()-before,flush=True)
        assert abs(fixed.Volume()-before)<max(.01,abs(before)*.00001),'healing changed geometry'
        part=cq.Workplane(obj=fixed)
    assert part.val().isValid() and len(part.solids().vals())==1,f'quarter {center}'
    print('Exporting validated quarter',center,flush=True)
    name=['front','left','rear','right_service'][i]
    assembly.add(part,name='shell_'+name,color=cq.Color(.03,.035,.04))
    part.val().exportStl(str(OUT/f'shell_{name}_DRAFT.stl'),tolerance=.08,angularTolerance=.08,relative=False)
    cq.exporters.export(part,str(OUT/f'shell_{name}_DRAFT.step'))
    bb=part.val().BoundingBox()
    reports.append({'name':name,'solid_count':len(part.solids().vals()),'valid':part.val().isValid(),'volume_mm3':part.val().Volume(),'bounds_mm':[bb.xlen,bb.ylen,bb.zlen]})
si=insert()
for i,a in enumerate(angles):
    assembly.add(radial(si,a),name=f'sensor_insert_{i+1}',color=cq.Color(.06,.065,.07))
assembly.add(radial(blank,port_angle),name='blank_connector_panel',color=cq.Color(.67,.70,.73))
assembly.add(radial(fan_carrier,fan_angle,z=fan_z),name='fan_carrier',color=cq.Color(.06,.065,.07))
assembly.add(radial(screen_bezel,0,radius=face_radius+2,z=P['screen_center_height']),name='screen_bezel',color=cq.Color(.06,.065,.07))
for name,part in [('fan_carrier',fan_carrier),('screen_bezel',screen_bezel)]:
    assert part.val().isValid() and len(part.solids().vals())==1,name
    part.val().exportStl(str(OUT/f'{name}_DRAFT.stl'),tolerance=.05,angularTolerance=.08,relative=False)
    cq.exporters.export(part,str(OUT/f'{name}_DRAFT.step'))
assembly.save(str(OUT/'roomba_531_shell_DRAFT.step'))
si.val().exportStl(str(OUT/'sen0628_insert_DRAFT.stl'),tolerance=.05,angularTolerance=.08,relative=False)
cq.exporters.export(si,str(OUT/'sen0628_insert_DRAFT.step'))
blank.val().exportStl(str(OUT/'connector_panel_blank_DRAFT.stl'),tolerance=.05,angularTolerance=.08,relative=False)
cq.exporters.export(blank,str(OUT/'connector_panel_blank_DRAFT.step'))
# Print two copies first to check magnet fit and polarity before printing the cover.
coupon=(seam_tab(0,1).translate((-tab_center_r,-tab_depth/2,P['seam_tab_height']/2))
 .rotate((0,0,0),(1,0,0),-90).translate((0,-P['seam_tab_height']/2,tab_depth/2)))
coupon.val().exportStl(str(OUT/'magnet_tab_fit_coupon.stl'),tolerance=.03,angularTolerance=.06,relative=False)
cq.exporters.export(coupon,str(OUT/'magnet_tab_fit_coupon.step'))
joint_spec={'magnet_diameter_mm':P['magnet_diameter'],'magnet_thickness_mm':P['magnet_thickness'],
 'magnet_thickness_confirmed':P['magnet_thickness_confirmed'],
 'pocket_diameter_mm':magnet_pocket_d,'pocket_depth_mm':magnet_pocket_depth,
 'pocket_back_wall_mm':P['magnet_back_wall'],'seams':4,'pairs_per_seam':len(P['seam_tab_levels']),
 'magnet_quantity':8*len(P['seam_tab_levels']),'tab_center_heights_mm':P['seam_tab_levels'],
 'tape_lip_width_mm':P['base_flange_width'],'tape_lane_width_mm':P['tape_lane_width'],
 'tape_lane_depth_mm':P['tape_lane_depth'],'tape_lane_radii_mm':[tape_inner,tape_outer],
 'tape_surface':'upper face of bottom lip against underside of existing lower plate',
 'magnet_installation':'Glue magnets in with opposite poles facing across each seam; verify with the two-copy coupon first.'}
(OUT/'joint-spec.json').write_text(json.dumps(joint_spec,indent=2)+'\n')
# Assembly mesh is for preview only; print the separate parts.
assembly.toCompound().exportStl(str(OUT/'assembly_PREVIEW.stl'),tolerance=.08,angularTolerance=.08,relative=False)
parameter_output=OUT/'parameters.json' if args.output_dir is not None else ROOT/'parameters.json'
parameter_output.write_text(json.dumps(P,indent=2)+'\n')
if args.output_dir is not None or args.diameter_increase:
    (OUT/'diameter-revision-spec.json').write_text(json.dumps({
        'diameter_increase_mm':args.diameter_increase,
        'radius_increase_mm':args.diameter_increase/2,
        'inner_diameter_mm':2*ri,'outer_diameter_mm':2*ro,
        'nominal_wall_mm':P['wall'],
        'upper_plate_opening_diameter_mm':2*top_inner,
        'method':'Parametric radius change; no uniform scaling. Local feature dimensions unchanged.',
        'physical_fit':'Requires a new physical fit check.'},indent=2)+'\n')
(OUT/'geometry-validation.json').write_text(json.dumps(reports,indent=2)+'\n')
print(json.dumps(reports))
