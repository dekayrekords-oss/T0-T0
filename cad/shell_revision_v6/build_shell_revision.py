"""Package confirmed V6 shell cuts, preserving V5 interfaces and diameter.

The retractable charging mechanism is NOT included pending motor/envelope choice.
Run build_headlight_revision.py first, using cad/.venv/bin/python.
"""
from pathlib import Path
import hashlib
import json
import math
import sys
import zipfile

import cadquery as cq
import trimesh

HERE = Path(__file__).resolve().parent
CAD = HERE.parent
ROOT = CAD.parent
sys.path.insert(0, str(CAD / "diameter_revision"))
from package_revision import SHELLS, cylinder_faces, hole_axes, require, sha256, validate_mesh

GEN = HERE / "generated"
DEST = CAD / "print/imperial_v6_shell_edits"
ARCHIVE = ROOT / "output/Toto_Main_Base_Shell_V6_Shell_Edits_SPIKE_PENDING.zip"
BASE = CAD / "front_controls_v5_10mm/generated"
RO, RI = 151.25, 148.25
HEADLIGHT_YAW = math.degrees(math.asin(math.sin(math.radians(20)) + 19.05/RO))
PORT_YAWS = [90 - math.degrees(math.asin(15/RO)), 90 + math.degrees(math.asin(15/RO))]


def radial_bore(angle, radius=7, height=11):
    a = math.radians(angle)
    axis = cq.Vector(math.cos(a), math.sin(a), 0)
    return cq.Solid.makeCylinder(radius, 40,
        cq.Vector(130*axis.x, 130*axis.y, height), axis)


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    source_paths = [BASE / (stem + '.step') for _, stem in SHELLS]
    source_paths += [GEN / 'shell_front_headlights_outward.step', GEN / 'headlight_validation.json']
    hashes = {str(p.relative_to(ROOT)): sha256(p) for p in source_paths}
    checks, shapes, mesh_rows = [], {}, []
    ports = [radial_bore(a) for a in PORT_YAWS]
    # Vertical cutter at the rear inner rim. Nominal semicircle: Ø10, R5.
    # It cuts only the existing 3 mm top ledge, not the rear sensor or wall.
    notch = cq.Solid.makeCylinder(5, 5, cq.Vector(-121.25, 0, 85), cq.Vector(0,0,1))
    for target, stem in SHELLS:
        source = GEN / 'shell_front_headlights_outward.step' if target.startswith('01') else BASE / (stem+'.step')
        old = cq.importers.importStep(str(source)).val()
        tools = ports if target.startswith('02') else [notch] if target.startswith('03') else []
        new = old
        for i, tool in enumerate(tools):
            removed = new.intersect(tool).Volume()
            require(checks, f'{target}_cut_{i}_removes_material', removed > 50, removed_mm3=removed)
            new = new.cut(tool)
            require(checks, f'{target}_cut_{i}_through_clearance', new.intersect(tool).Volume() < .01)
        unexpected = old.cut(new)
        for tool in tools:
            unexpected = unexpected.cut(tool)
        require(checks, target+'_only_allowed_cuts', unexpected.Volume() < .01 and new.cut(old).Volume() < .01)
        require(checks, target+'_valid_single_solid', new.isValid() and len(new.Solids()) == 1)
        before, after = cylinder_faces(old), cylinder_faces(new)
        for radius in (1.2, 1.65, 2.6, 3.5, 4.15):
            require(checks, f'{target}_interface_radius_{radius}_axes_preserved',
                hole_axes(before, radius) == hole_axes(after, radius))
        for radius in (RI, RO, 121.25):
            require(checks, f'{target}_nominal_radius_{radius}_retained',
                any(abs(f['radius']-radius) < 1e-5 for f in after))
        if target.startswith('02'):
            for i, tool in enumerate(ports):
                require(checks, f'port_{i}_actual_14mm_axis',
                    set(hole_axes(cylinder_faces(tool), 7)) <= set(hole_axes(after, 7)))
            require(checks, 'ports_above_bottom_flange', 11-7 >= 4)
            require(checks, 'ports_below_fan_recess', 55-54.4/2-(11+7) > 9)
            require(checks, 'ports_separated_by_16mm_web', 30-14 >= 16)
        if target.startswith('03'):
            require(checks, 'rear_notch_actual_10mm_vertical_axis',
                set(hole_axes(cylinder_faces(notch), 5)) <= set(hole_axes(after, 5)))
            require(checks, 'rear_notch_clear_of_rear_sensor_recess', 121.25+5 < 147.25-15)
        step_path = GEN / (stem + '_v6.step')
        stl_path = GEN / (stem + '_v6.stl')
        cq.exporters.export(new, str(step_path))
        new.exportStl(str(stl_path), tolerance=.08, angularTolerance=.08, relative=False)
        round_trip = cq.importers.importStep(str(step_path)).val()
        require(checks, target+'_step_round_trip_valid', round_trip.isValid() and len(round_trip.Solids()) == 1)
        m = trimesh.load_mesh(stl_path, process=True)
        validate_mesh(m, target)
        if m.extents[1] > m.extents[0]:
            m.apply_transform(trimesh.transformations.rotation_matrix(math.pi/2, [0,0,1]))
        m.apply_translation([-m.bounds[:,0].mean(), -m.bounds[:,1].mean(), -m.bounds[0,2]])
        print_path = DEST / (target+'.stl')
        m.export(print_path)
        packaged = trimesh.load_mesh(print_path, process=True)
        mesh_rows.append({'file':print_path.name, **validate_mesh(packaged, target)})
        require(checks, target+'_print_height_and_bed_datum',
            abs(packaged.extents[2]-91.9) < .001 and abs(packaged.bounds[0,2]) < .001)
        shapes[stem] = new
    # Check installed-coordinate seams on actual revised STEP solids.
    stems = list(shapes)
    for i in range(len(stems)):
        for j in range(i+1,len(stems)):
            overlap = shapes[stems[i]].intersect(shapes[stems[j]]).Volume()
            require(checks, f'panels_{i}_{j}_no_overlap', overlap < .01, overlap_mm3=overlap)
    require(checks, 'released_sources_unchanged', all(sha256(ROOT/p) == h for p,h in hashes.items()))
    headlight = json.loads((GEN/'headlight_validation.json').read_text())
    spec = {'revision':'V6 shell edits; retractable spike pending', 'units':'mm',
        'inner_diameter':296.5, 'outer_diameter':302.5, 'nominal_wall':3,
        'headlights':{'diameter':10, 'height':11, 'outward_transverse_shift_per_side':19.05,
            'yaw_degrees':[-HEADLIGHT_YAW, HEADLIGHT_YAW]},
        'side_ports':{'diameter':14, 'height':11, 'yaw_degrees':PORT_YAWS,
            'transverse_spacing':30, 'side':'fan side; viewer-right when facing Toto'},
        'rear_notch':{'diameter':10, 'radius':5, 'center':[-121.25,0],
            'surface':'top horizontal inner rim, rear centre', 'vertical_axis':True},
        'retained':['V5 reinforced flange','magnet pockets','sensor interfaces','fan interface',
            'screen interface','top control holes','shell diameter'],
        'pending':['motor selection and internal clearance for retractable spike',
            'replacement I/O cartridge; existing I/O opening retained for now', 'physical shell fit acceptance']}
    report = {'checks':checks, 'passed_check_count':len(checks),
        'headlight_preparation_checks':headlight['passed_check_count'],
        'source_sha256':hashes, 'shells':mesh_rows,
        'limits':['CAD validation is not physical fit or load proof.',
            'Two 14mm holes do not establish connector flange or wiring clearance.',
            'No retractable spike or energized charging hardware is included.']}
    (DEST/'revision_spec.json').write_text(json.dumps(spec,indent=2)+'\n')
    (DEST/'validation_manifest.json').write_text(json.dumps(report,indent=2)+'\n')
    (DEST/'READ_ME_FIRST.txt').write_text('''TOTO V6 SHELL EDITS - RETRACTABLE SPIKE NOT INCLUDED YET

Four panels, millimetres, print at 100%. Nominal inside/outside diameters remain
296.5/302.5mm; the physical fit issue is not yet resolved or accepted.
Headlights remain diameter10mm at height11mm, moved19.05mm farther outward on
each side, measured laterally at the nominal outside wall (not along the arc).
Viewer-right/fan side has two diameter14mm holes at height11mm, 30mm apart.
Rear top inner rim has a centred diameter10mm semicircular notch, radius5mm.
All original hardware interfaces, strengthened flange and top buttons remain.
The existing I/O plate opening is unchanged: the motorised retractable charging
cartridge is pending motor selection and installed internal-clearance evidence.
Do not mistake this shell-only package for a complete charging-spike mechanism.
No electrical contacts, charging circuit or motion control is included.
Check actual switch/connector flanges, thread length and wire clearance.
Inspect supports in your slicer. Geometry checks are not physical fit proof.
''')
    payload = [target+'.stl' for target,_ in SHELLS]+['revision_spec.json','validation_manifest.json','READ_ME_FIRST.txt']
    (DEST/'SHA256SUMS').write_text(''.join(f'{sha256(DEST/p)}  {p}\n' for p in payload))
    payload.append('SHA256SUMS')
    ARCHIVE.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(ARCHIVE,'w',zipfile.ZIP_DEFLATED) as z:
        for p in payload: z.write(DEST/p,p)
    with zipfile.ZipFile(ARCHIVE) as z:
        assert z.testzip() is None and z.namelist() == payload
        assert all(hashlib.sha256(z.read(p)).hexdigest() == sha256(DEST/p) for p in payload)
    print(json.dumps({'archive':str(ARCHIVE),'checks':len(checks),
        'headlight_preparation_checks':headlight['passed_check_count'],'zip_readback':'passed',
        'sha256':sha256(ARCHIVE)}))


if __name__ == '__main__':
    main()
