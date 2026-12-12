import bpy, math
from pathlib import Path
from mathutils import Vector
ROOT=Path(__file__).resolve().parent
OUT=ROOT/'output'
bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete(use_global=False)
bodymat=bpy.data.materials.new('Shell slate');bodymat.diffuse_color=(.15,.27,.34,1)
insertmat=bpy.data.materials.new('Sensor inserts');insertmat.diffuse_color=(.92,.43,.09,1)
portmat=bpy.data.materials.new('Service insert');portmat.diffuse_color=(.54,.61,.66,1)
for p in sorted(OUT.glob('shell_*_DRAFT.stl')):
 bpy.ops.wm.stl_import(filepath=str(p));ob=bpy.context.object;ob.data.materials.append(bodymat)
for angle in (-20,20,180):
 bpy.ops.wm.stl_import(filepath=str(OUT/'sen0628_insert_DRAFT.stl'));ob=bpy.context.object
 # Same local-to-radial mapping as the CAD model: X->+Y, Y->+Z, Z->+X.
 for v in ob.data.vertices:
  x,y,z=v.co
  radial=145.65+z
  t=math.radians(angle)
  v.co=(radial*math.cos(t)-x*math.sin(t),radial*math.sin(t)+x*math.cos(t),44.45+y)
 ob.data.materials.append(insertmat)
bpy.ops.wm.stl_import(filepath=str(OUT/'connector_panel_blank_DRAFT.stl'));ob=bpy.context.object
for v in ob.data.vertices:
 x,y,z=v.co;v.co=(x,-145.65-z,44.45+y)
ob.data.materials.append(portmat)
# Sensor boards and electronics are omitted; the orange parts are printed inserts.
bpy.ops.object.camera_add(location=(480,-650,425));cam=bpy.context.object
cam.rotation_euler=(Vector((0,0,42))-cam.location).to_track_quat('-Z','Y').to_euler()
cam.data.type='ORTHO';cam.data.ortho_scale=405
scene=bpy.context.scene;scene.camera=cam
scene.render.engine='BLENDER_WORKBENCH'
scene.display.shading.light='STUDIO';scene.display.shading.studiolight_rotate_z=.5
scene.display.shading.color_type='MATERIAL';scene.display.shading.show_shadows=True
scene.display.shading.show_cavity=True;scene.display.shading.cavity_type='BOTH'
scene.display.shading.show_specular_highlight=True
scene.display.shading.background_type='WORLD';scene.world.color=(.88,.91,.94)
scene.view_settings.view_transform='Standard'
scene.render.resolution_x=1000;scene.render.resolution_y=760;scene.render.resolution_percentage=100
scene.render.image_settings.file_format='PNG'
scene.render.filepath=str(OUT/'shell_preview.png')
bpy.ops.wm.save_as_mainfile(filepath=str(OUT/'roomba_531_shell_DRAFT.blend'))
bpy.ops.render.render(write_still=True)
