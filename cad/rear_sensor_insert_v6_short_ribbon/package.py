from pathlib import Path
import hashlib,json,zipfile
R=Path(__file__).resolve().parent;O=R/'output'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
g=json.loads((O/'geometry_validation.json').read_text())
v=json.loads((O/'frame_fit_validation.json').read_text())
assert v.get('passed',False) and not v.get('physical_fit_verified',True)
for rec in g['parts']:assert sha(O/rec['file'])==rec['sha256']
for name,h in v.get('tested_output_sha256',{}).items():assert sha(O/name)==h
for name,h in v.get('generator_sha256',{}).items():assert sha(R/name)==h
for name,h in v.get('source_sha256',{}).items():assert sha(R/name)==h
files={p.relative_to(O).as_posix():p for p in sorted((O/'STL').glob('*.stl'))}
assert len(files)==5
files['OPTIONAL_GAUGE/lower_fit_gauge.stl']=O/'OPTIONAL_GAUGE/OPTIONAL_lower_fit_gauge.stl'
files['PRINT_AND_FIT.md']=R/'PRINT_AND_FIT.md'
preview_names=['01_V6_installed_in_arm.png','02_V6_connected_stack_closeup.png','03_V6_printed_parts_exploded.png','04_V6_vertical_stack_service_view.png','05_V6_connected_stack_section.png']
for name in preview_names:
    p=O/name
    assert p.exists() and p.stat().st_mtime> (R/'build.py').stat().st_mtime, name
    files['PREVIEWS/'+name]=p
manifest=''.join(f'{sha(p)}  {n}\n' for n,p in sorted(files.items()))
zpath=O/'Toto_V6_SHORT_RIBBON_PRINT_FILES.zip'
with zipfile.ZipFile(zpath,'w',zipfile.ZIP_DEFLATED,compresslevel=7) as z:
    for n,p in files.items():z.write(p,n)
    z.writestr('SHA256SUMS.txt',manifest)
with zipfile.ZipFile(zpath) as z:
    assert z.testzip() is None
    for n,p in files.items():assert hashlib.sha256(z.read(n)).hexdigest()==sha(p)
print(json.dumps({'zip':str(zpath),'bytes':zpath.stat().st_size,'sha256':sha(zpath),'archive_verified':True,'print_parts':5}))
