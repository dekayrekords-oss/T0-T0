"""Lower-platform tray v5: center-pole notch, curved shell edge, post reliefs, F3, HW-903B and drawing-based HW-319 mount.

Run with cad/.venv/bin/python. Dimensions in mm; reference robot is estimated.
"""
import json
import zipfile
from pathlib import Path
import cadquery as cq
import trimesh

ROOT = Path(__file__).resolve().parent
CAD = ROOT.parents[1]
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)
P = {
    "tray_size_xy_mm": [76.0, 124.0], "base_thickness_mm": 3.6,
    "foot_height_mm": 4.0, "rim_height_mm": 4.0, "rim_width_mm": 3.0,
    "pcb_standoff_height_mm": 6.0, "f3_center_xy_mm": [0.0, -31.0],
    "f3_hole_pitch_mm": 30.5, "f3_hole_diameter_mm": 3.4,
    "monitor_center_xy_mm": [0.0, 31.0],
    "monitor_nominal_outline_mm": [38.0, 33.0],
    "monitor_nominal_mounts_relative_to_board_mm": [[-16.0, 13.0], [-16.0, -5.5], [16.0, -5.5]],
    "monitor_slot_width_mm": 4.4, "monitor_slot_length_mm": 27.4,
    "monitor_slot_center_y_mm": 3.5,
    "monitor_bolt_diameter_mm": 2.4,
    "platform_mount_centers_xy_mm": [[x, y] for x in (-29.0, 29.0) for y in (-53.0, 53.0)],
    "platform_mount_slot_mm": [10.0, 3.4],
    "proposed_robot_placement_xy_mm": [55.0, 0.0],
    "reference_board_and_connector_envelope_height_mm": 12.0,
    "f3_source": "https://shop.seriouslypro.com/sp-racing-f3-osd-pdb (30.5 mm stacking pattern compatible with F3 Acro/Deluxe); original F3 manual https://flymod.net/download/manual_sp_pro_racing_f3",
    "monitor_source": "User photos 1076–1078. Board marked HW-903B; outline and hole locations are approximate because digital caliper values are unreadable. Three mounting holes appear in the photographs.",
    "platform_mount_status": "New mounting positions, NOT a verified match to existing platform holes.",
    "fit_status": "CAD checks only. Physical board, connector and robot fit untested.",
}
if (ROOT / "parameters.json").exists():
    P.update(json.loads((ROOT / "parameters.json").read_text()))
(ROOT / "parameters.json").write_text(json.dumps(P, indent=2) + "\n")
bx, by = P["tray_size_xy_mm"]
floor = 0.0
installed_lift = P["foot_height_mm"]
top = P["base_thickness_mm"]
board_z = top + P["pcb_standoff_height_mm"]
fcx, fcy = P["f3_center_xy_mm"]
mx, my = P["monitor_center_xy_mm"]
rx, ry = P["regulator_center_xy_mm"]

def rounded_plate(width, height, depth, z=0, radius=3):
    return (cq.Workplane("XY").rect(width, height).extrude(depth)
            .edges("|Z").fillet(radius).translate((0, 0, z)))

def disk_hole(x, y, diameter, z, depth):
    return cq.Workplane("XY").workplane(offset=z).center(x, y).circle(diameter / 2).extrude(depth)

# Coordinates are tray-local; the circular edge is centered on the ROBOT.
placement = P["proposed_robot_placement_xy_mm"]
arc_radius = P["shell_inner_radius_mm"] - P["shell_radial_clearance_mm"]
rear_x = P["tray_rear_robot_x_mm"] - placement[0]
half_y = P["tray_half_width_y_mm"]

def footprint(depth, z=0, inset=0):
    radius = arc_radius - inset
    back = rear_x + inset
    front = radius - placement[0]
    disk = cq.Workplane("XY").center(-placement[0], -placement[1]).circle(radius).extrude(depth)
    clip = cq.Workplane("XY").center((back+front)/2,0).rect(front-back,2*(half_y-inset)).extrude(depth)
    return disk.intersect(clip).edges("|Z").fillet(2).translate((0,0,z))

def post_relief(x,y,z,depth):
    # Open U-reliefs allow insertion without dismantling the tier posts.
    x, y = x-placement[0], y-placement[1]
    radius = P["post_relief_radius_mm"]
    end = (half_y+20) * (1 if y>0 else -1)
    circle = disk_hole(x,y,2*radius,z,depth)
    channel = cq.Workplane("XY").workplane(offset=z).center(x,(y+end)/2).rect(2*radius,abs(end-y)).extrude(depth)
    return circle.union(channel)

# User-confirmed center pole was absent from the lower-tier reference model.
# Use an open rear notch: approach from the front and slide around the pole.
center_x = P["center_pole_robot_xy_mm"][0]-placement[0]
center_y = P["center_pole_robot_xy_mm"][1]-placement[1]
center_radius = P["center_pole_opening_diameter_mm"]/2

def center_pole_relief(z,depth):
    round_end=disk_hole(center_x,center_y,2*center_radius,z,depth)
    start=rear_x-20
    throat=(cq.Workplane("XY").workplane(offset=z)
            .center((start+center_x)/2,center_y)
            .rect(center_x-start,2*center_radius).extrude(depth))
    return round_end.union(throat)

base_outline = footprint(P["base_thickness_mm"])
tray = base_outline
rim = footprint(P["rim_height_mm"],top).cut(footprint(P["rim_height_mm"]+2,top-1,P["rim_width_mm"]))
# Cable exits on the flat rear edge and the ends beside each PCB.
for y in (fcy,ry,my):
    rim = rim.cut(cq.Workplane("XY").workplane(offset=top-1).center(rear_x,y).rect(10,22).extrude(P["rim_height_mm"]+2))
for y in (-half_y,half_y):
    rim = rim.cut(cq.Workplane("XY").workplane(offset=top-1).center(0,y).rect(24,10).extrude(P["rim_height_mm"]+2))
tray = tray.union(rim)
for x,y in P["estimated_post_centers_robot_xy_mm"]:
    tray = tray.cut(post_relief(x,y,-1,top+P["rim_height_mm"]+2))
# Remove unused floor area while retaining wide lands around every support.
for x,y,w,h in [(55,-48,35,22),(55,48,35,22),(0,0,22,30)]:
    tray = tray.cut(rounded_plate(w,h,top+1,radius=3).translate((x,y,0)))
# A low-material placement outline checks shell radius and post spacing first.
placement_coupon = footprint(1.6).cut(footprint(3,-.5,5))
for x,y in P["estimated_post_centers_robot_xy_mm"]:
    placement_coupon = placement_coupon.cut(post_relief(x,y,-1,4))
# Bridge interrupted outline sections so the jig prints as one connected part.
for y in (-62,62):
    bridge = cq.Workplane("XY").center(30,y).rect(140,5).extrude(1.6).intersect(footprint(1.6))
    placement_coupon = placement_coupon.union(bridge)
# Outline the new pole notch itself, not just the old straight rear edge.
notch_outline=(cq.Workplane("XY").center(center_x,center_y)
               .circle(center_radius+5).circle(center_radius).extrude(1.6)
               .intersect(footprint(1.6)))
placement_coupon=placement_coupon.union(notch_outline).cut(center_pole_relief(-1,4)).clean()
for x, y in P["platform_mount_centers_xy_mm"]:
    tray = tray.cut(cq.Workplane("XY").center(x, y).slot2D(10, 3.4).extrude(top + 1))
foot = rounded_plate(14, 14, installed_lift, radius=2).cut(
    cq.Workplane("XY").slot2D(10, 3.4).extrude(installed_lift + 1))

f3_holes = [(fcx + x, fcy + y) for x in (-15.25, 15.25) for y in (-15.25, 15.25)]
for x, y in f3_holes:
    tray = tray.union(disk_hole(x, y, 8, top, P["pcb_standoff_height_mm"]))
    tray = tray.cut(disk_hole(x, y, P["f3_hole_diameter_mm"], floor - 1, board_z - floor + 2))

monitor_slots = []
for x in (mx - 16, mx + 16):
    # Rounded rectangle gives independent lateral and longitudinal adjustment.
    slot = (cq.Workplane("XY").center(x, my + P["monitor_slot_center_y_mm"])
            .rect(P["monitor_slot_width_mm"], P["monitor_slot_length_mm"])
            .extrude(top + 1).edges("|Z").fillet(1.2))
    tray = tray.cut(slot)
    monitor_slots.append(slot)

# Four independently adjustable M3 windows centered on the independently
# authored exact-revision enclosure drawing. Loose spacers avoid bridges.
regulator_slots = []
regulator_mounts = []
pitch_x, pitch_y = P["regulator_nominal_hole_pitch_mm"]
slot_x, slot_y = P["regulator_slot_xy_mm"]
for dx in (-pitch_x / 2, pitch_x / 2):
    for dy in (-pitch_y / 2, pitch_y / 2):
        x, y = rx + dx, ry + dy
        regulator_mounts.append((x, y))
        slot = (cq.Workplane("XY").center(x, y).rect(slot_x, slot_y)
                .extrude(top + 1).edges("|Z").fillet(1.2))
        tray = tray.cut(slot)
        regulator_slots.append(slot)

# Solder-side access windows and four cable-tie anchors.
for x, y, width, height in [(fcx, fcy, 22, 22), (mx, my, 18, 14), (rx, ry, 38, 18)]:
    tray = tray.cut(rounded_plate(width, height, top + 1, radius=2).translate((x, y, 0)))
for x, y in [(-28, -31), (28, -31), (-28, 31), (28, 31), (0, -80), (0, 80)]:
    tray = tray.cut(cq.Workplane("XY").center(x, y).slot2D(12, 2.8).extrude(top + 1))

# Raised +X/front arrow beside the F3 socket.
arrow = [(36, fcy), (30, fcy - 4), (30, fcy - 1.5), (26, fcy - 1.5),
         (26, fcy + 1.5), (30, fcy + 1.5), (30, fcy + 4)]
tray = tray.union(cq.Workplane("XY").workplane(offset=top).polyline(arrow).close().extrude(.8))
tray = tray.cut(center_pole_relief(-1,board_z+2)).clean()
spacer = cq.Workplane("XY").circle(3).circle(1.2).extrude(6)
washer = cq.Workplane("XY").circle(3).circle(1.2).extrude(1.2)
regulator_spacer = cq.Workplane("XY").circle(4.5).circle(1.7).extrude(P["regulator_spacer_height_mm"])
regulator_washer = cq.Workplane("XY").circle(4.5).circle(1.7).extrude(1.2)
f3_coupon = rounded_plate(46, 46, 2.4)
for x in (-15.25, 15.25):
    for y in (-15.25, 15.25):
        f3_coupon = f3_coupon.cut(disk_hole(x, y, 3.4, 0, 3))
monitor_coupon = rounded_plate(48, 44, 2.4)
for slot in monitor_slots:
    monitor_coupon = monitor_coupon.cut(slot.translate((-mx, -my, 0)))
regulator_coupon = rounded_plate(72, 52, 2.4)
for slot in regulator_slots:
    regulator_coupon = regulator_coupon.cut(slot.translate((-rx, -ry, 0)))
parts = {
    "01_lower_platform_electronics_tray": (tray, 1),
    "02_HW903B_6mm_spacer": (spacer, 3),
    "03_HW903B_under_tray_load_washer": (washer, 3),
    "04_platform_4mm_foot": (foot, 4),
    "05_PRINT_FIRST_F3_mount_coupon": (f3_coupon, 1),
    "06_PRINT_FIRST_HW903B_slot_coupon": (monitor_coupon, 1),
    "07_HW319_8mm_spacer": (regulator_spacer, 4),
    "08_HW319_under_tray_load_washer": (regulator_washer, 4),
    "09_PRINT_FIRST_HW319_mount_coupon": (regulator_coupon, 1),
    "10_PRINT_FIRST_shell_and_post_placement_outline": (placement_coupon, 1),
}

# Simple board outlines only, to check clearances without inventing supplier CAD.
fc = cq.Workplane("XY").workplane(offset=board_z).center(fcx, fcy).rect(36, 36).extrude(1.6)
for x, y in f3_holes:
    fc = fc.cut(disk_hole(x, y, 3.0, board_z, 2))
monitor = cq.Workplane("XY").workplane(offset=board_z).center(mx, my).rect(38, 33).extrude(1.6)
monitor_mounts = [(mx + x, my + y) for x, y in P["monitor_nominal_mounts_relative_to_board_mm"]]
for x, y in monitor_mounts:
    monitor = monitor.cut(disk_hole(x, y, 3, board_z, 2))
regulator_z = top + P["regulator_spacer_height_mm"]
regulator = (cq.Workplane("XY").workplane(offset=regulator_z).center(rx, ry)
             .rect(*P["regulator_nominal_outline_mm"]).extrude(1.6))
for x, y in regulator_mounts:
    regulator = regulator.cut(disk_hole(x, y, 3.2, regulator_z, 2))
assembly = cq.Assembly(name="Lower_platform_F3_HW903B_HW319_REFERENCE")
assembly.add(tray.translate((0, 0, installed_lift)), name="PRINT_tray", color=cq.Color(.07, .08, .10))
assembly.add(fc.translate((0, 0, installed_lift)), name="F3_outline_REFERENCE", color=cq.Color(.04, .28, .10))
assembly.add(monitor.translate((0, 0, installed_lift)), name="HW903B_outline_REFERENCE", color=cq.Color(.04, .16, .36))
assembly.add(regulator.translate((0, 0, installed_lift)), name="HW319_outline_REFERENCE", color=cq.Color(.04, .24, .48))
for i, (x, y) in enumerate(P["platform_mount_centers_xy_mm"]):
    assembly.add(foot.translate((x, y, 0)), name=f"PRINT_platform_foot_{i}", color=cq.Color(.07, .08, .10))
for i, (x, y) in enumerate(monitor_mounts):
    assembly.add(spacer.translate((x, y, top + installed_lift)), name=f"PRINT_HW903B_spacer_{i}", color=cq.Color(.7, .3, .04))
for i, (x, y) in enumerate(regulator_mounts):
    assembly.add(regulator_spacer.translate((x, y, top + installed_lift)), name=f"PRINT_HW319_spacer_{i}", color=cq.Color(.7, .3, .04))
assembly.save(str(OUT / "tray_with_boards_REFERENCE.step"))
for name, part in [("F3_outline_REFERENCE", fc), ("HW903B_outline_REFERENCE", monitor), ("HW319_outline_REFERENCE", regulator)]:
    part.val().exportStl(str(OUT / f"{name}.stl"), tolerance=.03, angularTolerance=.08, relative=False)

validation = {"physical_fit": P["fit_status"], "parts": [], "checks": []}
for name, (part, quantity) in parts.items():
    assert part.val().isValid() and len(part.solids().vals()) == 1, name
    cq.exporters.export(part, str(OUT / f"{name}.step"))
    part.val().exportStl(str(OUT / f"{name}.stl"), tolerance=.03, angularTolerance=.07, relative=False)
    mesh = trimesh.load_mesh(OUT / f"{name}.stl")
    assert mesh.is_watertight and mesh.is_winding_consistent and mesh.volume > 0, name
    assert len(mesh.split(only_watertight=False)) == 1 and abs(mesh.bounds[0, 2]) < .001, name
    validation["parts"].append({"file": name + ".stl", "quantity": quantity,
                                 "bounds_mm": mesh.extents.round(3).tolist(), "watertight": True})

def check(name, value, passed):
    assert passed, (name, value)
    validation["checks"].append({"name": name, "value": value, "passed": True})

for x, y in monitor_mounts:
    bolt = disk_hole(x, y, 2.4, floor, P["base_thickness_mm"])
    v = tray.intersect(bolt).val().Volume()
    check("photo_estimated_monitor_bolt_fits_slot", v, v < 1e-5)
for name, board in [("F3", fc), ("HW903B", monitor), ("HW319", regulator)]:
    v = tray.intersect(board).val().Volume()
    check(name + "_board_does_not_overlap_tray", v, v < 1e-5)
check("F3_to_regulator_outline_gap_mm", (ry - 20) - (fcy + 18), (ry - 20) - (fcy + 18) >= 18)
check("regulator_to_monitor_outline_gap_mm", (my - 16.5) - (ry + 20), (my - 16.5) - (ry + 20) >= 18)
for x, y in regulator_mounts:
    bolt = disk_hole(x, y, P["regulator_bolt_diameter_mm"], 0, top)
    v = tray.intersect(bolt).val().Volume()
    check("drawing_based_regulator_bolt_fits_slot", v, v < 1e-5)
    v = regulator_spacer.translate((x, y, top)).intersect(tray).val().Volume()
    check("regulator_spacer_does_not_overlap_tray", v, v < 1e-5)
    nominal_contact=(cq.Workplane("XY").workplane(offset=top-.1).center(x,y)
                     .circle(4.5).circle(1.7).extrude(.1))
    a=tray.intersect(nominal_contact).val().Volume()/.1
    check("regulator_nominal_spacer_floor_support_area_mm2",a,a>10)
    # Check all four corners of the M3 hole-adjustment range, with a small
    # margin inside the straight portions of the rounded windows.
    for ox in (-1.4, 1.4):
        for oy in (-4.4, 4.4):
            v = tray.intersect(disk_hole(x+ox, y+oy, 3.4, 0, top)).val().Volume()
            check("regulator_M3_adjustment_extreme_clear", v, v < 1e-5)
            v = tray.intersect(regulator_spacer.translate((x+ox,y+oy,top))).val().Volume()
            check("regulator_spacer_adjustment_extreme_clear", v, v < 1e-5)
            # A 0.1 mm slice below the spacer must land on floor material,
            # rather than allowing the support to fall into its adjustment slot.
            contact = (cq.Workplane("XY").workplane(offset=top-.1)
                       .center(x+ox,y+oy).circle(4.5).circle(1.7).extrude(.1))
            a = tray.intersect(contact).val().Volume() / .1
            check("regulator_spacer_min_floor_support_area_mm2", a, a > 10)

R = json.loads((CAD / "robot_reference/parameters.json").read_text())
clear_height = R["bottom_tier_overall_height_mm"] - 2 * R["estimated_plate_thickness_mm"]
payload_top = max(installed_lift + board_z + P["reference_board_and_connector_envelope_height_mm"],
                  installed_lift + regulator_z + P["regulator_component_envelope_height_mm"])
check("nominal_upper_plate_gap_above_tallest_payload_mm", clear_height - payload_top, clear_height - payload_top > 30)
placement = P["proposed_robot_placement_xy_mm"]
radial_bound = max(((placement[0]+v.X)**2+(placement[1]+v.Y)**2)**.5 for v in tray.val().Vertices())
check("tray_inside_lower_plate_radius_mm",radial_bound,radial_bound<R["lower_plate_diameter_mm"]/2)
check("tray_nominal_shell_wall_gap_mm",P["shell_inner_radius_mm"]-radial_bound,P["shell_inner_radius_mm"]-radial_bound>=1.99)
for x,y in P["estimated_post_centers_robot_xy_mm"]:
    keepout = disk_hole(x-placement[0],y-placement[1],20,-2,100)
    v=tray.intersect(keepout).val().Volume()
    check("tray_clear_of_20mm_post_keepout_mm3",v,v<1e-4)
    for fx,fy in P["platform_mount_centers_xy_mm"]:
        v=foot.translate((fx,fy,-installed_lift)).intersect(keepout).val().Volume()
        check("foot_clear_of_20mm_post_keepout_mm3",v,v<1e-4)
lower_top = R["estimated_lower_plate_bottom_z_mm"] + R["estimated_plate_thickness_mm"]
robot = cq.importers.importStep(str(CAD / "robot_reference/output/robot_photo_reference.step"))
placed = tray.translate((placement[0], placement[1], lower_top + installed_lift))
collision = placed.intersect(robot).val().Volume()
check("tray_overlap_with_estimated_robot_mm3", collision, collision < 1e-4)
for name, board in [("F3",fc),("HW903B",monitor),("HW319",regulator)]:
    v=board.translate((placement[0],placement[1],lower_top+installed_lift)).intersect(robot).val().Volume()
    check(name+"_outline_overlap_with_estimated_robot_mm3",v,v<1e-4)
# Include terminals/display overhang in a conservative regulator envelope.
envelope = (cq.Workplane("XY").workplane(offset=regulator_z).center(rx,ry)
            .rect(78,60).extrude(P["regulator_component_envelope_height_mm"]))
v=envelope.translate((placement[0],placement[1],lower_top+installed_lift)).intersect(robot).val().Volume()
check("regulator_78x60x22mm_estimated_envelope_robot_overlap_mm3",v,v<1e-4)
for x, y in P["platform_mount_centers_xy_mm"]:
    v = foot.translate((placement[0] + x, placement[1] + y, lower_top)).intersect(robot).val().Volume()
    check("foot_overlap_with_estimated_robot_mm3", v, v < 1e-4)
# Validate against actual shell quarters, including inward seam tabs and bosses.
shell_collision_checks=[]
for quarter in ("front","left","rear","right_service"):
    shell=cq.importers.importStep(str(CAD/"output"/f"shell_{quarter}_DRAFT.step")).translate((0,0,R["estimated_lower_plate_bottom_z_mm"]))
    payloads=[("tray",placed),("regulator_envelope",envelope.translate((placement[0],placement[1],lower_top+installed_lift))),
              ("F3_envelope",cq.Workplane("XY").center(fcx,fcy).rect(44,44).extrude(12).translate((placement[0],placement[1],lower_top+installed_lift+board_z))),
              ("monitor_envelope",cq.Workplane("XY").center(mx,my).rect(44,44).extrude(12).translate((placement[0],placement[1],lower_top+installed_lift+board_z)))]
    for name,payload in payloads:
        v=payload.intersect(shell).val().Volume()
        check(name+"_overlap_shell_"+quarter+"_mm3",v,v<1e-4)
        gap=payload.val().distance(shell.val())
        check(name+"_distance_shell_"+quarter+"_mm",gap,gap>=1.9)
        shell_collision_checks.append(dict(quarter=quarter,payload=name,gap_mm=round(gap,3)))
validation["shell_clearances"]=shell_collision_checks
# Full-height keepout ensures PCB outlines, components and feet also clear it.
center_keepout=disk_hole(center_x,center_y,2*center_radius,-10,clear_height+30)
for name,payload in [("tray",tray),("placement_outline",placement_coupon),
                     ("F3",fc),("HW903B",monitor),("HW319",regulator),("regulator_envelope",envelope)]:
    v=payload.intersect(center_keepout).val().Volume()
    check(name+"_clear_of_provisional_40mm_center_pole_keepout_mm3",v,v<1e-4)
for x,y in P["platform_mount_centers_xy_mm"]:
    v=foot.translate((x,y,0)).intersect(center_keepout).val().Volume()
    check("platform_foot_clear_of_center_pole_keepout_mm3",v,v<1e-4)
# Also check larger connector envelopes, rather than only the bare PCB.
for name,x,y in [("F3",fcx,fcy),("HW903B",mx,my)]:
    board_envelope=cq.Workplane("XY").center(x,y).rect(44,44).extrude(12).translate((0,0,board_z))
    v=board_envelope.intersect(center_keepout).val().Volume()
    check(name+"_44mm_connector_envelope_clear_of_center_pole_mm3",v,v<1e-4)
nominal_pole=disk_hole(center_x,center_y,P["center_pole_reference_diameter_mm"],-10,clear_height+30)
check("tray_to_assumed_36mm_center_pole_gap_mm",tray.val().distance(nominal_pole.val()),tray.val().distance(nominal_pole.val())>=1.99)
# Independent convex insertion sweep: shifting the tray forward can only
# move this keepout farther into the open rear throat, not into solid material.
for offset in (0,5,15,30,60,100):
    v=tray.translate((offset,0,0)).intersect(center_keepout).val().Volume()
    check("center_pole_clear_during_insertion_sweep_mm3",v,v<1e-4)
validation["center_pole_status"]=P["center_pole_status"]
cq.exporters.export(placed, str(OUT / "tray_in_robot_coordinates_REFERENCE.step"))
validation["reference_limitations"] = "Center-pole diameter is unknown; 40 mm opening is provisional. Robot plate thickness, stud/spacer locations and connector heights are estimated. No match to existing mounting holes is claimed. HW903B dimensions are approximate."
validation["reference_limitations"] += " HW319 mount pitch comes from an independent exact-revision enclosure drawing, not a factory PCB drawing. Outline and component heights remain conservative estimates; regulator fit coupon and terminal/cable clearance checks are required."
(OUT / "validation.json").write_text(json.dumps(validation, indent=2) + "\n")
(OUT / "parameters.json").write_text(json.dumps(P, indent=2) + "\n")
print(json.dumps({"print_parts": len(parts), "checks_passed": len(validation["checks"]),
                  "robot_overlap_mm3": collision, "tray_dimensions_mm": validation["parts"][0]["bounds_mm"],
                  "installed_printed_height_mm": installed_lift + max(board_z,regulator_z),
                  "nominal_payload_clearance_mm": round(clear_height - payload_top, 2)}))
