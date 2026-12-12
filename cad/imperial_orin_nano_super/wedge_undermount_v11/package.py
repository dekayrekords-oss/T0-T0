"""Create print-oriented STLs, standard 3MF and the portable V11 fit package."""
from pathlib import Path
import hashlib, json, shutil, zipfile
import numpy as np
import trimesh
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'output'
DEST=ROOT.parents[2]/'output/Orin_Wedge_Undermount_V11_Fit_Prototype'
DEST.mkdir(exist_ok=True)
for d in ['STL_Print_Oriented','STEP_Editable','Source/research','Previews','Evidence']:
    (DEST/d).mkdir(parents=True,exist_ok=True)
names=['01_Main_Box','02_Fan_Shroud_Retainer','03_IO_Fit_Panel',
       '04_Square_Hole_Nut_Cap','05_Four_Hole_Fit_Coupon','06_Small_Insulating_Washer']
orientations=[(np.pi,0,0),(0,0,0),(np.pi/2,0,0),(np.pi,0,0),(0,0,0),(0,0,0)]
meshes=[]
for name,angles in zip(names,orientations):
    mesh=trimesh.load_mesh(OUT/(name+'.stl'))
    mesh.apply_transform(trimesh.transformations.euler_matrix(*angles))
    mesh.apply_translation(-mesh.bounds[0])
    assert mesh.is_watertight and len(mesh.split())==1,name
    assert np.min(mesh.vertices)>=-1e-5,name
    mesh.export(DEST/'STL_Print_Oriented'/(name+'.stl'))
    shutil.copy2(OUT/(name+'.step'),DEST/'STEP_Editable'/(name+'.step'))
    meshes.append(mesh)
shutil.copy2(OUT/'V11_Assembly.step',DEST/'STEP_Editable/V11_Assembly.step')
for f in ['validation.json','parameters.json','hardware_validation.json']:
    shutil.copy2(OUT/f,DEST/'Evidence'/f)
shutil.copy2(ROOT/'PRINT_NOTES.txt',DEST/'PRINT_NOTES.txt')
shutil.copy2(ROOT/'build.py',DEST/'Source/build.py')
shutil.copy2(ROOT/'validate_hardware.py',DEST/'Source/validate_hardware.py')
shutil.copy2(ROOT.parent/'research/component_bounds.json',DEST/'Source/research/component_bounds.json')
shutil.copy2(ROOT.parent/'research/diagram_derived_envelopes.json',DEST/'Evidence/diagram_derived_envelopes.json')
wedge=ROOT.parents[2]/'output/imperial_wedge_v3_140p175mm/Imperial_Wedge_V3_140p175mm.stl'
shutil.copy2(wedge,DEST/'Source/research/wedge_reference.stl')
(DEST/'Source/requirements.txt').write_text('cadquery==2.8.0\nmanifold3d==3.5.4\ntrimesh==5.1.1\nnumpy==2.5.3\n')
for f in ['preview_io.png','preview_fan.png','preview_in_wedge.png']:
    shutil.copy2(OUT/f,DEST/'Previews'/f)

NS='http://schemas.microsoft.com/3dmanufacturing/core/2015/02'
ET.register_namespace('',NS)
def e(tag,**attrs):return ET.Element('{'+NS+'}'+tag,attrs)
model=e('model',unit='millimeter')
meta=e('metadata',name='Title');meta.text='Orin Wedge V11 Fit Prototype — select printer and add supports';model.append(meta)
resources=e('resources');model.append(resources)
for idx,(name,mesh) in enumerate(zip(names,meshes),1):
    obj=e('object',id=str(idx),type='model',name=name)
    m=e('mesh');verts=e('vertices');faces=e('triangles')
    for v in mesh.vertices:verts.append(e('vertex',x=f'{v[0]:.6f}',y=f'{v[1]:.6f}',z=f'{v[2]:.6f}'))
    for f in mesh.faces:faces.append(e('triangle',v1=str(f[0]),v2=str(f[1]),v3=str(f[2])))
    m.extend([verts,faces]);obj.append(m);resources.append(obj)
build=e('build');model.append(build)
items=[(1,10,10),(2,10,110),(3,135,10),(5,135,75)]+[(4,x,50) for x in (140,157,174,191)]+[(6,x,66) for x in (140,150,160,170)]
for idx,x,y in items:
    ext=meshes[idx-1].extents
    assert x+ext[0]<=256 and y+ext[1]<=256,(idx,x,y,ext)
    build.append(e('item',objectid=str(idx),transform=f'1 0 0 0 1 0 0 0 1 {x} {y} 0'))
mf=DEST/'Full_Plate_Fit_Prototype.3mf'
with zipfile.ZipFile(mf,'w',zipfile.ZIP_DEFLATED) as z:
    z.writestr('[Content_Types].xml','<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
    z.writestr('_rels/.rels','<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    z.writestr('3D/3dmodel.model',ET.tostring(model,encoding='utf-8',xml_declaration=True))
with zipfile.ZipFile(mf) as z:
    assert z.testzip() is None
    parsed=ET.fromstring(z.read('3D/3dmodel.model'))
    assert len(parsed.find('{'+NS+'}build'))==12
# Verify actual transformed model bounds and no overlapping print objects.
boxes=[]
for idx,x,y in items:
    ext=meshes[idx-1].extents
    for (ax,ay,bx,by) in boxes:
        assert x>=bx or x+ext[0]<=ax or y>=by or y+ext[1]<=ay,'overlapping 3MF layout'
    boxes.append((x,y,x+ext[0],y+ext[1]))
hashes=[]
for f in sorted(DEST.rglob('*')):
    if f.is_file() and f.name!='SHA256SUMS.txt':
        hashes.append(hashlib.sha256(f.read_bytes()).hexdigest()+'  '+str(f.relative_to(DEST)))
(DEST/'SHA256SUMS.txt').write_text('\n'.join(hashes)+'\n')
archive=DEST.with_suffix('.zip')
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    for f in sorted(DEST.rglob('*')):
        if f.is_file():z.write(f,f.relative_to(DEST.parent))
with zipfile.ZipFile(archive) as z:assert z.testzip() is None
print(json.dumps({'package':str(archive),'bytes':archive.stat().st_size,
 'print_3mf':str(mf),'print_objects':len(items),'validated_meshes':len(meshes),
 'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()},indent=2))
