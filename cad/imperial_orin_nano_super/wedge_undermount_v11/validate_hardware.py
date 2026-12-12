"""Analytical installed fastener clearance/grip checks; no print-fit claim."""
from pathlib import Path
import json, math
R=Path(__file__).resolve().parent
out=R/'output'
p=json.loads((out/'parameters.json').read_text())
refs=R/'research/component_bounds.json'
if not refs.exists():refs=R.parent/'research/component_bounds.json'
components=json.loads(refs.read_text())
z=p['pcb_component_plane_z'];hardware=[]
for i,(x,y) in enumerate(p['pcb_mount_holes_xy']):
    hardware.append((f'pcb_shaft_{i}',x,y,1.25,-8.4,z+1.73+.6))
    hardware.append((f'pcb_washer_head_{i}',x,y,2.25,z+1.41,z+1.73+.6+2.5))
for i,(x,y) in enumerate([(x,y) for x in (-55.8,55.8) for y in (12.,85.2)]):
    # Also permit the optional 12mm retainer screw stated in the notes.
    hardware.append((f'retainer_shaft_{i}',x,y,1.5,-2.4,9.6))
for i,(x,y) in enumerate(p['roof_holes_xy']):
    hardware.append((f'roof_head_shaft_{i}',x,y,3.1,39.6,47.6))
hits=[];checks=0
for comp in components:
    if comp['ref'].startswith('MEC'):continue
    lo,hi=comp['xy_raw_mm']
    a,b=lo[0]-46-.2,hi[0]-46+.2
    c,d=lo[1]+19.2-.2,hi[1]+19.2+.2
    k,l=(z+1.57,z+1.73+4.3) if comp['side']=='BOTTOM' else (z-16.7,z)
    for name,x,y,r,z0,z1 in hardware:
        checks+=1
        if min(l,z1)<=max(k,z0)+1e-6:continue
        dx=max(a-x,0,x-b);dy=max(c-y,0,y-d)
        if dx*dx+dy*dy<r*r-1e-6:hits.append([name,comp['ref'],comp['side']])
assert not hits,hits
results={'status':'PASS','cylinder_vs_component_checks':checks,
 'component_gap_allowance_mm':.2,'collisions':hits,
 'nominal_thread_engagement_mm':{'M3_roof':2.4,'M3_retainer_10mm':2.4,'M3_panel':2.4,'M2p5_board':2.0},
 'M2p5_socket_head_max_diameter_mm':4.5,'washer_max_OD_mm':4.5,
 'M2p5_35mm_tip_z_with_0p6mm_washer':-8.4,'collar_lowest_z':-10.,
 'collar_beyond_tip_mm':1.6,
 'notes':['Installed nominal hardware only. Grip lengths are analytical dimensions, not measured hardware. Thin washers/actual nut tolerances require a trial assembly.',
 'Horizontal panel screws lie outside the PCB and all component courtyards by their X positions. Roof screws sit above component-height limits.']}
(out/'hardware_validation.json').write_text(json.dumps(results,indent=2)+'\n')
print(json.dumps(results,indent=2))
