"""Render previews for the installed Imperial Orin Nano Super wedge parts.

Run from Blender after the CAD exporter has written the four assembly STLs and
the parent wedge STL.  The script deliberately refuses to render a partial
assembly: the previews are intended to show real delivered geometry.
"""
import json
from pathlib import Path

import bpy
from mathutils import Vector


HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
PARTS = [
    "01_Main_Box.stl",
    "02_Fan_Shroud_Retainer.stl",
    "03_IO_Fit_Panel.stl",
    "04_Square_Hole_Nut_Cap.stl",
]
WEDGE = Path("/opt/development/Documents/ChatGPT/toto/output/imperial_wedge_v3_140p175mm/Imperial_Wedge_V3_140p175mm.stl")
ASSEMBLY_OFFSET = Vector((68.9375, 0.0, 100.6))


def material(name, color, roughness=0.72, metallic=0.0):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1.0)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return m


GRAY = material("printed graphite", (0.10, 0.12, 0.15))
COPPER = material("copper accent", (0.45, 0.16, 0.055), 0.48, 0.18)
GREEN = material("NVIDIA PCB", (0.025, 0.20, 0.07), 0.62)
BLACK = material("NVIDIA cooler", (0.018, 0.022, 0.026), 0.52)


def clear():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)


def import_stl(path, name, mat, offset=None):
    before = set(bpy.data.objects)
    bpy.ops.wm.stl_import(filepath=str(path))
    created = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    if not created:
        raise RuntimeError(f"STL import created no mesh: {path}")
    for obj in created:
        obj.name = name if len(created) == 1 else f"{name}_{obj.name}"
        obj.data.materials.append(mat)
        if offset is not None:
            obj.location += offset
    return created


def require_inputs():
    missing = [str(OUT / p) for p in PARTS if not (OUT / p).is_file()]
    if not WEDGE.is_file():
        missing.append(str(WEDGE))
    if missing:
        raise FileNotFoundError("Missing required STL input(s):\n" + "\n".join(missing))


def setup_scene():
    s = bpy.context.scene
    s.render.engine = "BLENDER_EEVEE"
    s.render.resolution_x, s.render.resolution_y = 1100, 900
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = "PNG"
    s.view_settings.look = "AgX - Medium High Contrast"
    s.world.use_nodes = True
    bg = s.world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.012, 0.016, 0.024, 1)
    bg.inputs["Strength"].default_value = 0.42
    for loc, energy, size in [((120, -180, 260), 1800000, 220), ((-180, 100, 180), 1400000, 180), ((160, 130, -90), 1200000, 170)]:
        bpy.ops.object.light_add(type="AREA", location=loc)
        light = bpy.context.object
        light.data.energy, light.data.shape, light.data.size = energy, "DISK", size
        light.rotation_euler = (Vector((68.9, 50, 105)) - light.location).to_track_quat("-Z", "Y").to_euler()
    bpy.ops.object.camera_add()
    cam = bpy.context.object
    cam.data.type = "ORTHO"
    bpy.context.scene.camera = cam
    return cam


def aim(cam, location, target, scale):
    cam.location = location
    cam.rotation_euler = (Vector(target) - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.ortho_scale = scale


def import_parts():
    objs = {}
    for filename in PARTS[:3]:
        objs[filename] = import_stl(OUT / filename, filename[:-4], GRAY, ASSEMBLY_OFFSET)
    manifest = OUT / "render_assembly.json"
    if manifest.is_file():
        with manifest.open() as f:
            data = json.load(f)
        cap_positions = data.get("cap_positions", [])
        for index, position in enumerate(cap_positions):
            # Manifest positions are in the same local assembly coordinates as
            # the other derived STLs; the cap's origin is its stem base.
            objs[f"{PARTS[3]}:{index}"] = import_stl(
                OUT / PARTS[3], f"{PARTS[3][:-4]}_{index}", COPPER,
                ASSEMBLY_OFFSET + Vector(position),
            )
    # Reference envelopes are intentionally excluded: the cooler file is a
    # keepout cuboid, and the requested previews show the empty enclosure.
    return objs


def render(path, cam, location, target, scale):
    aim(cam, location, target, scale)
    bpy.context.scene.render.filepath = str(OUT / path)
    bpy.ops.render.render(write_still=True)


def main():
    require_inputs()
    OUT.mkdir(parents=True, exist_ok=True)
    clear()
    cam = setup_scene()
    imported = import_parts()
    cap_objects = [obj for obj in bpy.data.objects if obj.name.startswith("04_Square_Hole_Nut_Cap_")]
    for obj in cap_objects:
        obj.hide_render = True
    render("preview_io.png", cam, (250, -300, 180), (69, 38, 118), 235)
    render("preview_fan.png", cam, (245, -180, -120), (69, 58, 105), 230)

    # Import the real wedge, then remove its left half with a Boolean cut so
    # the box is visible through an actual opening in the shell.
    wedge = import_stl(WEDGE, "Imperial wedge", GRAY)[0]
    bpy.ops.mesh.primitive_cube_add(location=(20, 50, 170), scale=(49, 180, 180))
    cutter = bpy.context.object
    mod = wedge.modifiers.new("left half cutaway", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.solver = "EXACT"
    mod.object = cutter
    bpy.context.view_layer.objects.active = wedge
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(cutter, do_unlink=True)
    for obj in cap_objects:
        obj.hide_render = False
    render("preview_in_wedge.png", cam, (-310, -280, 245), (69, 72, 108), 285)


if __name__ == "__main__":
    main()
