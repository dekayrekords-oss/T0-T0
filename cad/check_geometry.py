import json,itertools
from pathlib import Path
import cadquery as cq
import trimesh
OUT=Path(__file__).resolve().parent/'output'
reports=[]
for p in OUT.glob('*_DRAFT.stl'):
 m=trimesh.load_mesh(p)
 r={'part':p.name,'watertight':bool(m.is_watertight),'consistent_winding':bool(m.is_winding_consistent),'positive_volume':bool(m.volume>0),'components':len(m.split()),'bounds_mm':m.extents.round(3).tolist()}
 reports.append(r)
assert all(r['watertight'] and r['consistent_winding'] and r['positive_volume'] and r['components']==1 for r in reports)
(OUT/'mesh-validation.json').write_text(json.dumps(reports,indent=2)+'\n')
parts=cq.importers.importStep(str(OUT/'roomba_531_shell_DRAFT.step')).solids().vals()
collisions=[]
for i,j in itertools.combinations(range(len(parts)),2):
 v=parts[i].intersect(parts[j]).Volume()
 if v>1e-4: collisions.append({'parts':[i,j],'overlap_mm3':v})
report={'assembly_solid_count':len(parts),'all_stls_watertight':True,'all_stls_single_component':True,'assembly_collisions':collisions}
(OUT/'assembly-validation.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report))
assert len(parts)==8 and not collisions
