"""Visual QA of the actual V6 side-port and rear-notch STL exports."""
from pathlib import Path
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
for stem, name, camera, target in (
    ('shell_left_DRAFT_v6', 'fan_side_ports_preview', (45,490,235), (0,117,43)),
    ('shell_rear_DRAFT_v6', 'rear_notch_preview', (-490,35,310), (-117,0,43)),
):
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.wm.stl_import(filepath=str(HERE/'generated'/(stem+'.stl')))
    shell = bpy.context.object
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (.25,.36,.43,1)
    shell.data.materials.append(mat)
    bpy.ops.object.camera_add(location=camera)
    cam = bpy.context.object
    cam.data.type = 'ORTHO'
    cam.data.ortho_scale = 245
    cam.rotation_euler = (Vector(target)-cam.location).to_track_quat('-Z','Y').to_euler()
    scene = bpy.context.scene
    scene.camera = cam
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'MATERIAL'
    scene.display.shading.show_shadows = True
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_type = 'BOTH'
    scene.display.shading.background_type = 'WORLD'
    scene.world.color = (.92,.94,.96)
    scene.view_settings.view_transform = 'Standard'
    scene.render.resolution_x = 1250
    scene.render.resolution_y = 850
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(HERE/(name+'.png'))
    bpy.ops.render.render(write_still=True)
