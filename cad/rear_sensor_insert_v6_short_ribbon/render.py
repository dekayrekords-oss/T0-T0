"""Render actual V6 installed geometry and the connected short-ribbon stack."""
import bpy
import bmesh
from pathlib import Path
from mathutils import Matrix,Vector
R=Path(__file__).resolve().parent;O=R/'output'
bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
s=bpy.context.scene;s.render.engine='CYCLES';s.cycles.samples=24;s.cycles.use_denoising=True
s.render.resolution_x=1350;s.render.resolution_y=1150;s.render.resolution_percentage=100
s.world.color=(.7,.7,.7);s.view_settings.view_transform='AgX'
def mat(n,c):
 m=bpy.data.materials.new(n);m.diffuse_color=(*c,1);m.use_nodes=True
 p=m.node_tree.nodes.get('Principled BSDF');p.inputs['Base Color'].default_value=(*c,1);p.inputs['Roughness'].default_value=.45
 return m
orange=mat('V6 printed carrier',(.9,.34,.045));amber=mat('V6 removable parts',(.96,.5,.08));gray=mat('Existing arm',(.12,.15,.19));black=mat('Camera',(.015,.02,.025));green=mat('XIAO ESP32-S3 Sense',(.025,.32,.16));blue=mat('Lidar reference',(.025,.22,.31));metal=mat('Fastener heads',(.23,.25,.28))
objs={}
for p in (O/'assembly_meshes').glob('*.stl'):
 if p.stem.startswith('REF_pin') or 'USB_plug_allowance' in p.stem:continue
 bpy.ops.wm.stl_import(filepath=str(p));o=bpy.context.object;o.name=p.stem;objs[p.stem]=o
 c=orange if p.stem.startswith('01') else amber
 if p.stem.startswith('REF_'):
  c=black
  if 'XIAO_Sense' in p.stem:c=green
  elif 'lidar' in p.stem:c=blue
  elif 'screw_heads' in p.stem:c=metal
 o.data.materials.append(c)
bpy.ops.wm.stl_import(filepath=str(R/'references/V14_base_frame_print.stl'));frame=bpy.context.object;frame.name='Existing V14 arm';frame.matrix_world=Matrix(((0,1,0,0),(1,0,0,74.5),(0,0,-1,62),(0,0,0,1)));frame.data.materials.append(gray)
def aim(o,p):o.rotation_euler=(Vector(p)-o.location).to_track_quat('-Z','Y').to_euler()
for loc,power in [((80,-100,160),1000000),((-150,-60,85),650000),((40,180,170),1300000)]:
 bpy.ops.object.light_add(type='AREA',location=loc);l=bpy.context.object;l.data.energy=power;l.data.shape='DISK';l.data.size=130;aim(l,(0,20,20))
bpy.ops.object.camera_add(location=(135,-180,125));cam=bpy.context.object;s.camera=cam;cam.data.type='ORTHO';cam.data.ortho_scale=190;aim(cam,(0,35,20))
bpy.ops.mesh.primitive_plane_add(size=2000,location=(0,0,-55));floor=bpy.context.object;floor.data.materials.append(mat('Background',(.84,.86,.89)))
s.render.image_settings.file_format='PNG'
def render(n):s.render.filepath=str(O/n);bpy.ops.render.render(write_still=True)
render('01_V6_installed_in_arm.png')
frame.hide_render=True;floor.location.z=1.8;cam.location=(105,-150,110);cam.data.ortho_scale=95;aim(cam,(0,20,25));render('02_V6_connected_stack_closeup.png')
# Installed service view: hide only the lidar shelf and lidar references so
# the connected vertical XIAO and rear camera remain at their real positions.
for n,o in objs.items():
 if n.startswith('REF_lidar') or 'insulating' in n:o.hide_render=True
objs['03_LIDAR_tape_shelf'].hide_render=True
heads_obj=objs['REF_M2p5_screw_heads_D5_H3']
bm=bmesh.new();bm.from_mesh(heads_obj.data)
bmesh.ops.delete(bm,geom=[v for v in bm.verts if v.co.z>43.5],context='VERTS')
bm.to_mesh(heads_obj.data);bm.free()
cam.location=(145,-80,105);cam.data.ortho_scale=82;aim(cam,(0,15,26));render('04_V6_vertical_stack_service_view.png')
# Exploded print-only view; every reference mesh is hidden and only printed
# parts are offset for identification.
for n,o in objs.items():
 if n.startswith('REF_'):o.hide_render=True
objs['03_LIDAR_tape_shelf'].hide_render=False
objs['02_XIAO_retaining_frame'].location.z+=8
objs['03_LIDAR_tape_shelf'].location.z+=18
objs['04_CAMERA_back_clamp'].location.y+=18
objs['05_CAMERA_sliding_cradle'].location.y-=14
cam.data.ortho_scale=105;cam.location=(115,-130,120);aim(cam,(0,24,28));render('03_V6_printed_parts_exploded.png')
bpy.ops.wm.save_as_mainfile(filepath=str(O/'V6_preview.blend'))
