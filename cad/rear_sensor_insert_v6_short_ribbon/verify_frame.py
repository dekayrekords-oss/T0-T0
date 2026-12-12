"""Check actual STL frame and source-defined V14 poses using manifold3d.
Run with system python3 (trimesh/manifold3d installed there).
"""
from pathlib import Path
import json,hashlib,math
import numpy as np
import trimesh
import manifold3d as mf
R=Path(__file__).resolve().parent;O=R/'output'
Tip=np.array([[0,1,0,-74.5],[1,0,0,0],[0,0,-1,62],[0,0,0,1.]],float)
Tpf=np.array([[1,0,0,-24.5],[0,-1,0,0],[0,0,-1,0],[0,0,0,1.]],float)
Tif=Tpf@Tip
def man(m):
    return mf.Manifold(mf.Mesh(vert_properties=np.asarray(m.vertices,dtype=np.float32),tri_verts=np.asarray(m.faces,dtype=np.uint32)))
def transform(m,t):return m.transform(t[:3,:4].tolist())
def volume(a,b):return max(0.,float((a^b).volume()))
items={}
for p in sorted((O/'assembly_meshes').glob('*.stl')):
    mesh=trimesh.load(p,force='mesh');items[p.stem]=(man(mesh),mesh)
frames={}
for version in ('V11','V14'):
    p=R/'references'/(version+'_base_frame_print.stl');frames[version]=man(trimesh.load(p,force='mesh'))
# Prove the print and arm-kinematic frames refer to the same unchanged shape.
C_yf=np.array([[1,0,0,-20],[0,0,1,0],[0,-1,0,-40],[0,0,0,1.]])
local_frame=man(trimesh.load(R/'references/arm_parts/V14_base_frame.stl',force='mesh'))
fa=transform(local_frame,C_yf);fb=transform(frames['V14'],Tpf)
assert (fa-fb).volume()+(fb-fa).volume()<.01, 'frame coordinate mismatch'
hits={}
for version,f in frames.items():
    for n,(a,_) in items.items():
        v=volume(f,transform(a,Tip));hits[version+' / '+n]=round(v,6)
        assert v<.01,(version,n,v)

# The adjustable camera cassette also clears both unchanged frames at every
# sampled height. This is a rigid envelope check, not a flex-reach test.
camera_height_max=0.
for height in np.linspace(22,31,19):
    shift=np.eye(4);shift[2,3]=float(height)-22.032
    moving=[transform(items[n][0],shift) for n in [
        '04_CAMERA_back_clamp','05_CAMERA_sliding_cradle',
        'REF_M12_camera_catalog_envelope','REF_soft_camera_edge_pads_compressed_0p38mm']]
    for u in (-13.5,13.5):
        t=trimesh.transformations.rotation_matrix(np.pi/2,[1,0,0])
        t[:3,3]=[u,12,float(height)+4.5]
        moving.append(man(trimesh.creation.cylinder(radius=2.5,height=3,sections=64,transform=t)))
    for version,f in frames.items():
        for a in moving:
            v=volume(f,transform(a,Tip));camera_height_max=max(camera_height_max,v)
            assert v<.01,('camera height / frame',version,float(height),v)

# The feet must sit on the original rear sill: no penetration in the seated
# pose, and positive overlap if pushed 0.2 mm downward through that sill.
a=items['01_MAIN_sensor_carrier'][0]
down=Tip.copy();down[2,3]+=.2
contact=volume(frames['V11'],transform(a,down))
assert contact>.5,('feet do not meet existing sill',contact)

# Rearward removal/installation is checked against the unchanged frame.
max_slide=0.
for offset in np.linspace(-52,0,27):
    t=Tip.copy();t[0,3]+=offset
    for n,(a,_) in items.items():
        if n.startswith('REF_pin'):continue
        v=volume(frames['V11'],transform(a,t));max_slide=max(max_slide,v)
        assert v<.01,('rear insertion',float(offset),n,v)

data=json.loads((R/'references/arm_pose_data.json').read_text())
def Ry(deg):
    a=math.radians(deg);c,s=math.cos(a),math.sin(a)
    return np.array([[c,0,s,0],[0,1,0,0],[-s,0,c,0],[0,0,0,1.]])
def pose(q):
    f={'fixed':np.asarray(data['CHAIN']['fixed'],float)}
    for x in data['CHAIN']['links']:
        t=np.asarray(x['C'],float)
        if x['j'] is not None:t=Ry(x['s']*q[x['j']])@t
        f[x['g']]=f[x['p']]@t
    return f
arms=[]
for p in data['parts']:
    if p['name']=='V14_base_frame':continue
    arms.append((p['name'],p['group'],man(trimesh.load(R/'references/arm_parts'/(p['name']+'.stl'),force='mesh'))))
ins=[(n,transform(a,Tif)) for n,(a,_) in items.items()]
def bounds_overlap(a,b):
    a=np.asarray(a.bounding_box()).reshape(2,3);b=np.asarray(b.bounding_box()).reshape(2,3)
    return np.all(np.maximum(a[0],b[0])<np.minimum(a[1],b[1])+.001)
robot_max=0.
robots=[]
for p in (R/'references/robot_estimates').glob('*.stl'):
    robot=man(trimesh.load(p,force='mesh'))
    robots.append((p.stem,robot))
    for n,a in ins:
        if not bounds_overlap(robot,a):continue
        v=volume(robot,a);robot_max=max(robot_max,v)
        assert v<.01,('estimated robot obstacle',p.stem,n,v)
max_robot_slide=0.
for offset in np.linspace(-52,0,27):
    t=Tif.copy();t[0,3]+=offset
    for n,(a,_) in items.items():
        if n.startswith('REF_pin'):continue
        shifted=transform(a,t)
        for label,robot in robots:
            if not bounds_overlap(robot,shifted):continue
            v=volume(robot,shifted);max_robot_slide=max(max_robot_slide,v)
            assert v<.01,('rear insertion robot obstacle',float(offset),label,n,v)
pose_count=0;max_arm=0.;nearby={}
for label,q5 in data['named_poses'].items():
    for roll in (0,90):
        f=pose(q5+[roll]);pose_count+=1
        for n,g,a in arms:
            arm=transform(a,f[g])
            if pose_count==1 and n in ['V14_yaw_pinion_20T','V14_yaw_gear_40T']:
                nearby[n]=np.asarray(arm.bounding_box()).reshape(2,3).tolist()
            for k,b in ins:
                if not bounds_overlap(arm,b):continue
                v=volume(arm,b);max_arm=max(max_arm,v)
                assert v<.01,('arm pose',label,roll,n,k,v)

# Conservative keepout covers the whole lower servo pocket and side strap
# region, not just an assumed servo shape. Pinion/gear checked above exactly.
servo_box=trimesh.creation.box(extents=[53.5,47.2,44.6]);servo_box.apply_translation([-47.75,0,94.3])
servo=man(servo_box)
for n,(a,_) in items.items():assert volume(servo,transform(a,Tip))<.01,('servo pocket',n)

# Both tie exits must line up with existing side windows. The exterior part
# of each channel spans the original 6 mm wall; it is kept clear digitally.
tie_hits=[]
for side in (-1,1):
    for v in (12.,27.):
        m=trimesh.creation.box(extents=[8.,3.6,3.2]);m.apply_translation([side*20.5,v,16.6])
        h=volume(frames['V11'],transform(man(m),Tip));tie_hits.append(h)
        assert h<.01,('existing tie opening',side,v,h)

report={'passed':True,'existing_frame_modified':False,
        'camera_height_frame_positions_checked':19,
        'max_camera_height_frame_overlap_mm3':round(camera_height_max,6),
        'frame_collision_mm3':hits,'rear_sill_support_probe_mm3':round(contact,6),
        'rear_insertion_sample_count':27,'max_rear_insertion_collision_mm3':round(max_slide,6),
        'V14_source_named_poses_checked':pose_count,'max_arm_pose_overlap_mm3':round(max_arm,6),
        'print_to_arm_coordinate_identity_verified':True,
        'max_estimated_robot_obstacle_overlap_mm3':round(robot_max,6),
        'estimated_robot_obstacles_checked':len(robots),
        'max_rear_insertion_robot_obstacle_overlap_mm3':round(max_robot_slide,6),
        'base_gear_fixed_world_bounds_mm':nearby,'servo_pocket_keepout_clear':True,
        'existing_side_window_tie_passages_clear':True,
        'bay_inside_width_mm':35.2,'insert_width_mm':33.,'nominal_side_gap_mm':1.1,
        'physical_fit_verified':False,'continuous_motion_or_cable_sweep_verified':False,
        'scope':'Actual V11/V14 frame STL, rigid electronics references, rear insertion, source-defined V14 named arm poses, lower servo pocket, and estimated robot obstacles including brass rods. Cables, hardware variants, complete motion paths and real robot fit require acceptance.',
        'tested_output_sha256':{str(p.relative_to(O)):hashlib.sha256(p.read_bytes()).hexdigest() for d in ['STL','assembly_meshes'] for p in (O/d).glob('*.stl')},
        'generator_sha256':{n:hashlib.sha256((R/n).read_bytes()).hexdigest() for n in ['build.py','verify_frame.py']},
        'source_sha256':{str(p.relative_to(R)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (R/'references').rglob('*') if p.is_file()}}
(O/'frame_fit_validation.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'passed':True,'frame_max_overlap':max(hits.values()),'rear_sill_probe':round(contact,3),'poses':pose_count,'max_pose_overlap':max_arm}))
