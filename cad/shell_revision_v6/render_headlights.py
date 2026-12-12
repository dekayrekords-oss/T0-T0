"""Render the actual staged headlight mesh; no released artifacts are modified."""
from pathlib import Path
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
bpy.ops.wm.stl_import(filepath=str(HERE / "generated/shell_front_headlights_outward.stl"))
shell = bpy.context.object
mat = bpy.data.materials.new("V6 headlight change only")
mat.diffuse_color = (.25, .36, .43, 1)
shell.data.materials.append(mat)
bpy.ops.object.camera_add(location=(490, -55, 255))
cam = bpy.context.object
cam.data.type = "ORTHO"
cam.data.ortho_scale = 245
scene = bpy.context.scene
scene.camera = cam
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "MATERIAL"
scene.display.shading.show_shadows = True
scene.display.shading.show_cavity = True
scene.display.shading.cavity_type = "BOTH"
scene.display.shading.background_type = "WORLD"
scene.world.color = (.92, .94, .96)
scene.view_settings.view_transform = "Standard"
scene.render.resolution_x = 1250
scene.render.resolution_y = 850
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
cam.rotation_euler = (Vector((117, 0, 43))-cam.location).to_track_quat("-Z", "Y").to_euler()
scene.render.filepath = str(HERE / "headlights_outward_preview.png")
bpy.ops.render.render(write_still=True)
