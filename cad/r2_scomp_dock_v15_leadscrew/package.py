from pathlib import Path
import hashlib,json,zipfile
HERE=Path(__file__).resolve().parent;OUT=HERE.parents[1]/'output'
r=json.loads((HERE/'generated/validation.json').read_text());assert r['failed']==0
for p,digest in r['source_sha256'].items():assert hashlib.sha256((HERE/p).read_bytes()).hexdigest()==digest
# Editable STEP and all project sources are retained. Build uses read-only V14/V11 dependencies.
deps=[HERE.parent/'r2_scomp_dock_v14_close_v6_wall/build.py',HERE.parent/'r2_scomp_dock_v14_close_v6_wall/dock_layout.py',HERE.parent/'r2_scomp_dock_v11/build.py']
(HERE/'SOURCE_DEPENDENCIES.json').write_text(json.dumps({str(p.relative_to(HERE.parents[1])):hashlib.sha256(p.read_bytes()).hexdigest() for p in deps},indent=2)+'\n')
files=[]
for p in HERE.rglob('*'):
 if not p.is_file() or any(x in p.parts for x in ('__pycache__','frames')) or p.suffix in ('.log','.pyc') or p.name in ('MANIFEST.json','package_validation.json'):continue
 files.append((p,Path('Toto_V15_Beltless_Probe')/p.relative_to(HERE)))
for name in ('Toto_V15_Beltless_Overview.png','Toto_V15_Beltless_Cycle.gif','Toto_V15_Beltless_Cycle.mp4'):
 files.append((OUT/name,Path('Toto_V15_Beltless_Probe/MEDIA')/name))
manifest=[dict(path=str(arc),bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p,arc in files]
(HERE/'MANIFEST.json').write_text(json.dumps(manifest,indent=2)+'\n')
zpath=OUT/'Toto_V15_Beltless_Probe_Prototype.zip'
with zipfile.ZipFile(zpath,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for p,arc in files:z.write(p,str(arc))
 z.write(HERE/'MANIFEST.json','Toto_V15_Beltless_Probe/MANIFEST.json')
with zipfile.ZipFile(zpath) as z:
 assert z.testzip() is None
 for row in manifest:assert hashlib.sha256(z.read(row['path'])).hexdigest()==row['sha256']
report=dict(zip=str(zpath),bytes=zpath.stat().st_size,sha256=hashlib.sha256(zpath.read_bytes()).hexdigest(),verified_files=len(manifest),print_stls=len(list((HERE/'generated/print_stl').glob('*.stl'))),cad_passed=r['passed'],cad_failed=r['failed'])
(HERE/'package_validation.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
