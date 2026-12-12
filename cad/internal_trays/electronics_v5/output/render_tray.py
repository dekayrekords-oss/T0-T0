"""Render actual tray meshes with simplified board and platform references."""
import json
import math
from pathlib import Path
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parent
CAD = ROOT.parents[1]
OUT = ROOT / "output"
P = json.loads((ROOT / "parameters.json").read_text())
R = json.loads((CAD / "robot_reference/parameters.json").read_text())
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)

def mat(name, color):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    return m

dark = mat("Printed charcoal tray", (.09, .11, .14))
orange = mat("Printed PCB spacers", (.82, .35, .07))
green = mat("F3 outline reference", (.035, .25, .105))
blue = mat("HW903B outline reference", (.025, .15, .34))
regblue = mat("HW319 regulator outline reference", (.035, .25, .50))
terminal = mat("Regulator terminal blocks", (.025, .22, .65))
black = mat("Connector/component size reference", (.04, .045, .05))
silver = mat("Fastener reference", (.52, .56, .59))
plate = mat("Existing lower platform reference", (.39, .42, .46))
uppermat = mat("Upper platform outline reference", (.29, .32, .36))
brass = mat("Estimated existing spacers", (.55, .37, .11))

def load(name, filename, material, position=(0, 0, 0)):
    bpy.ops.wm.stl_import(filepath=str(filename))
    o = bpy.context.object
    o.name = name
    o.data.materials.append(material)
    o.location = position
    return o

def box(name, size, center, material):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    o = bpy.context.object
    o.name = name
    o.scale = size
    o.data.materials.append(material)
    return o

def cylinder(name, radius, depth, center, material, vertices=64):
    bpy.ops.mesh.primitive_cylinder_add(vertices=vertices, radius=radius, depth=depth, location=center)
    o = bpy.context.object
    o.name = name
    o.data.materials.append(material)
    return o

lift = P["foot_height_mm"]
tray = load("PRINT electronics tray", OUT / "01_lower_platform_electronics_tray.stl", dark, (0, 0, lift))
for i, (x, y) in enumerate(P["platform_mount_centers_xy_mm"]):
    load(f"PRINT platform foot {i}", OUT / "04_platform_4mm_foot.stl", dark, (x, y, 0))
pcb_z = lift + P["base_thickness_mm"] + P["pcb_standoff_height_mm"]
fcx, fcy = P["f3_center_xy_mm"]
mx, my = P["monitor_center_xy_mm"]
load("F3 board outline reference", OUT / "F3_outline_REFERENCE.stl", green, (0, 0, lift))
load("HW903B board outline reference", OUT / "HW903B_outline_REFERENCE.stl", blue, (0, 0, lift))
box("F3 MCU illustrative", (12, 12, 2), (fcx, fcy, pcb_z + 2.6), black)
box("F3 USB illustrative", (6, 8, 3.5), (fcx + 17, fcy, pcb_z + 3.35), silver)
for y in (fcy - 15.25, fcy + 15.25):
    for x in (-15.25, 15.25):
        cylinder("F3 M3 nut reference", 2.8, 2.4, (x, y, pcb_z + 2.8), silver, 6)
for dx, dy in P["monitor_nominal_mounts_relative_to_board_mm"]:
    x, y = mx + dx, my + dy
    load("PRINT monitor spacer", OUT / "02_HW903B_6mm_spacer.stl", orange,
         (x, y, lift + P["base_thickness_mm"]))
    cylinder("Monitor M2 nut reference", 2, 1.6, (x, y, pcb_z + 2.4), silver, 6)
for x in (-12, 0, 12):
    box("HW903B shunt illustrative", (3.2, 6.3, 1.5), (mx + x, my - 6, pcb_z + 2.35), silver)
box("HW903B header illustrative", (20, 2.5, 5), (mx, my + 14, pcb_z + 4.1), black)

rx, ry = P["regulator_center_xy_mm"]
rz = lift + P["base_thickness_mm"] + P["regulator_spacer_height_mm"]
load("HW319 conservative board envelope DRAWING-BASED MOUNT", OUT / "HW319_outline_REFERENCE.stl", regblue, (0, 0, lift))
px, py = P["regulator_nominal_hole_pitch_mm"]
for dx in (-px/2, px/2):
    for dy in (-py/2, py/2):
        load("PRINT regulator spacer", OUT / "07_HW319_8mm_spacer.stl", orange,
             (rx + dx, ry + dy, lift + P["base_thickness_mm"]))
        cylinder("Regulator M3 nut reference", 2.8, 2.4, (rx+dx, ry+dy, rz+2.8), silver, 6)
for dx in (-20, 20):
    cylinder("Regulator capacitor illustrative", 5, 13, (rx+dx, ry+6, rz+8.1), silver)
for dx in (-32,32):
    box("Regulator screw terminal illustrative", (12,16,10), (rx+dx,ry-3,rz+6.6),terminal)
box("Regulator inductor illustrative", (13,13,9), (rx+7,ry+1,rz+6.1), black)
box("Regulator trim-pot illustrative", (11,6,8), (rx+4,ry+14,rz+5.6),terminal)
box("Regulator voltmeter illustrative", (33,12,9), (rx,ry-22,rz+6.1),black)

bpy.ops.object.camera_add(location=(130, -175, 185))
cam = bpy.context.object
scene = bpy.context.scene
scene.camera = cam
cam.data.type = "ORTHO"
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "MATERIAL"
scene.display.shading.show_shadows = True
scene.display.shading.show_cavity = True
scene.display.shading.cavity_type = "BOTH"
scene.display.shading.background_type = "WORLD"
scene.world.color = (.92, .94, .96)
scene.view_settings.view_transform = "Standard"
scene.render.resolution_x = 1100
scene.render.resolution_y = 900
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"

def render(filename, camera, aim, scale):
    cam.location = camera
    cam.rotation_euler = (Vector(aim) - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.ortho_scale = scale
    scene.render.filepath = str(OUT / filename)
    bpy.ops.render.render(write_still=True)

render("tray_with_boards_preview.png", (210, -230, 270), (30, 0, 9), 245)

# Placement reference shows the upper platform perimeter so the tray remains visible.
for o in list(scene.objects):
    if o != cam:
        o.location.x += P["proposed_robot_placement_xy_mm"][0]
        o.location.y += P["proposed_robot_placement_xy_mm"][1]
lower_top = R["estimated_lower_plate_bottom_z_mm"] + R["estimated_plate_thickness_mm"]
load("Existing lower platform reference", CAD / "robot_reference/output/lower_plate_diameter_292p1mm.stl",
     plate, (0, 0, -lower_top))
for x in (-78, 78):
    for y in (-76, 76):
        load("Existing tier spacer estimated", CAD / f"robot_reference/output/brass_tier_spacer_{x}_{y}_EST.stl",
             brass, (0, 0, -lower_top))
# Provisional center pole: diameter 36 mm, not a measured supplier model.
poleheight=R["bottom_tier_overall_height_mm"]-2*R["estimated_plate_thickness_mm"]
centerpolemat=mat("Unmeasured center pole REFERENCE",(.64,.66,.69))
cylinder("CENTER POLE assumed 36mm diameter REFERENCE",P["center_pole_reference_diameter_mm"]/2,
         poleheight,(P["center_pole_robot_xy_mm"][0],P["center_pole_robot_xy_mm"][1],poleheight/2),centerpolemat)
gap = R["bottom_tier_overall_height_mm"] - 2 * R["estimated_plate_thickness_mm"]
# A thin perimeter tube traces the upper plate's outer edge, not a printed part.
n = 128
radius = R["upper_plate_diameter_mm"] / 2
verts = []
faces = []
for z in (gap, gap + R["estimated_plate_thickness_mm"]):
    for r in (radius, radius - 3):
        for i in range(n):
            a = 2 * math.pi * i / n
            verts.append((r * math.cos(a), r * math.sin(a), z))
for i in range(n):
    j = (i + 1) % n
    faces.extend([(i, j, 2*n+j, 2*n+i), (n+i, 3*n+i, 3*n+j, n+j),
                  (i, n+i, n+j, j), (2*n+i, 2*n+j, 3*n+j, 3*n+i)])
mesh = bpy.data.meshes.new("Upper platform perimeter mesh")
mesh.from_pydata(verts, [], faces)
mesh.update()
o = bpy.data.objects.new("Upper platform OUTLINE reference", mesh)
bpy.context.collection.objects.link(o)
o.data.materials.append(uppermat)
# Dashed low outline shows the inner shell wall without hiding the boards.
shellmat=mat("Shell inner wall footprint",(.18,.34,.40))
for i in range(96):
    a=2*math.pi*i/96
    b=a+2*math.pi/96*.72
    r=P["shell_inner_radius_mm"]
    x1,y1=r*math.cos(a),r*math.sin(a)
    x2,y2=r*math.cos(b),r*math.sin(b)
    o=box("Shell inside edge REFERENCE",(((x2-x1)**2+(y2-y1)**2)**.5,1.4,3),((x1+x2)/2,(y1+y2)/2,1.5),shellmat)
    o.rotation_euler.z=math.atan2(y2-y1,x2-x1)
render("between_platforms_reference.png", (310, -380, 285), (15, 0, 29), 340)
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "tray_placement_REFERENCE.blend"))
