"""Stage the confirmed V6 headlight change without replacing any released files.

Run from the project root with cad/.venv/bin/python. Units are millimetres.
The other requested V6 changes remain pending explicit layout confirmation.
"""
from pathlib import Path
import hashlib
import json
import math
import sys

import cadquery as cq
import trimesh

HERE = Path(__file__).resolve().parent
CAD = HERE.parent
sys.path.insert(0, str(CAD / "diameter_revision"))
from package_revision import cylinder_faces, hole_axes, require, sha256, validate_mesh

OUT = HERE / "generated"
SOURCE = CAD / "front_controls_v5_10mm/generated/shell_front_DRAFT.step"
PRE_CONTROLS = CAD / "diameter_revision/generated/shell_front_DRAFT.step"
RO, RI, HEIGHT = 151.25, 148.25, 88.9
SHIFT_MM = 0.75 * 25.4
NEW_Y = RO * math.sin(math.radians(20)) + SHIFT_MM
NEW_YAW = math.degrees(math.asin(NEW_Y / RO))


def bore(angle):
    a = math.radians(angle)
    axis = cq.Vector(math.cos(a), math.sin(a), 0)
    return cq.Solid.makeCylinder(5, 40,
        cq.Vector(130 * axis.x, 130 * axis.y, 11), axis)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    sources = {str(p.relative_to(CAD)): sha256(p) for p in (SOURCE, PRE_CONTROLS)}
    old = cq.importers.importStep(str(SOURCE)).val()
    pre = cq.importers.importStep(str(PRE_CONTROLS)).val()
    checks = []
    old_tools = [bore(a) for a in (-20, 20)]
    new_tools = [bore(a) for a in (-NEW_YAW, NEW_YAW)]
    # Restore only the wall originally removed for the two V5 headlights. This
    # retains the original curved skin, engraving and all unrelated openings.
    restored = old
    for tool in old_tools:
        restored = restored.fuse(pre.intersect(tool))
    new = restored
    for i, tool in enumerate(new_tools):
        require(checks, f"new_headlight_{i}_cuts_wall", new.intersect(tool).Volume() > 100)
        new = new.cut(tool)
    require(checks, "valid_single_solid", new.isValid() and len(new.Solids()) == 1)
    unexpected_added = new.cut(old)
    for tool in old_tools:
        unexpected_added = unexpected_added.cut(tool)
    unexpected_removed = old.cut(new)
    for tool in new_tools:
        unexpected_removed = unexpected_removed.cut(tool)
    require(checks, "only_old_bores_filled_and_new_bores_cut",
        unexpected_added.Volume() < .01 and unexpected_removed.Volume() < .01,
        unexpected_added_mm3=unexpected_added.Volume(),
        unexpected_removed_mm3=unexpected_removed.Volume())
    before, after = cylinder_faces(old), cylinder_faces(new)
    for radius in (1.2, 1.65, 2.6, 3.5, 4.15):
        require(checks, f"unchanged_interface_axes_radius_{radius}",
            hole_axes(before, radius) == hole_axes(after, radius))
    for radius in (RI, RO, 121.25):
        require(checks, f"unchanged_shell_or_top_radius_{radius}",
            any(abs(f["radius"] - radius) < 1e-5 for f in after))
    for i, tool in enumerate(new_tools):
        require(checks, f"new_headlight_{i}_through_clearance", new.intersect(tool).Volume() < .01)
        require(checks, f"new_headlight_{i}_actual_10mm_axis",
            set(hole_axes(cylinder_faces(tool), 5)) <= set(hole_axes(after, 5)))
    # The relocated holes must not retain a second aperture at the old position.
    for i, tool in enumerate(old_tools):
        require(checks, f"old_headlight_{i}_wall_restored",
            pre.intersect(tool).cut(new).Volume() < .01)
    delta = RO * math.sin(math.radians(NEW_YAW)) - RO * math.sin(math.radians(20))
    require(checks, "exact_transverse_19p05mm_shift_per_side", abs(delta - SHIFT_MM) < 1e-8)
    step = OUT / "shell_front_headlights_outward.step"
    stl = OUT / "shell_front_headlights_outward.stl"
    cq.exporters.export(new, str(step))
    new.exportStl(str(stl), tolerance=.08, angularTolerance=.08, relative=False)
    m = trimesh.load_mesh(stl, process=True)
    validate_mesh(m, stl.name)
    m.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [0, 0, 1]))
    m.apply_translation([-m.bounds[:, 0].mean(), -m.bounds[:, 1].mean(), -m.bounds[0, 2]])
    printable = OUT / "01_front_shell_HEADLIGHT_CHANGE_ONLY.stl"
    m.export(printable)
    require(checks, "bed_positioned_mesh_valid", all(validate_mesh(
        trimesh.load_mesh(printable, process=True), printable.name)[k]
        for k in ("watertight", "winding_consistent", "positive_volume", "single_component")))
    require(checks, "released_sources_unchanged", all(sha256(CAD / p) == h for p, h in sources.items()))
    report = {"status": "HEADLIGHT CHANGE ONLY; OTHER V6 LAYOUTS PENDING", "units": "mm",
        "source_sha256": sources, "headlight_diameter": 10, "center_height": 11,
        "transverse_outward_shift_per_side": SHIFT_MM, "old_yaw_degrees": [-20, 20],
        "new_yaw_degrees": [-NEW_YAW, NEW_YAW], "inner_diameter": RI*2,
        "outer_diameter": RO*2, "checks": checks, "passed_check_count": len(checks),
        "sha256": {p.name: sha256(p) for p in (step, stl, printable)},
        "not_completed": ["two 14mm side holes", "rear top inner-edge notch",
            "retractable charging-spike mechanism", "physical fit acceptance"]}
    (OUT / "headlight_validation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"status": report["status"], "checks": len(checks),
        "new_yaw_degrees": report["new_yaw_degrees"], "print_stl": str(printable)}))


if __name__ == "__main__":
    main()
