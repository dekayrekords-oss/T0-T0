"""Illustrative V15 CAD sequence, no physical speed/force claim."""
from pathlib import Path
import bpy,math,json
from mathutils import Matrix,Vector
p=Path(__file__).resolve().parent/'render_blender.py'
exec(compile(p.read_text().split('\nsetup(True,True)')[0],str(p),'exec'),globals())
obs=setup(False,True);base={n:o.matrix_world.copy() for n,o in obs.items()}
sc=bpy.context.scene;sc.render.engine='BLENDER_WORKBENCH'
sh=sc.display.shading;sh.light='STUDIO';sh.studio_light='paint.sl';sh.color_type='MATERIAL';sh.show_shadows=True;sh.show_cavity=True;sh.cavity_type='BOTH'
sc.world.color=(.82,.84,.88);sc.render.resolution_x=1000;sc.render.resolution_y=640;sc.render.resolution_percentage=100
sc.render.image_settings.file_format='PNG';sc.render.image_settings.color_mode='RGB'
sc.camera=cam((440,-400,360),(240,-60,171),350)
frames=HERE/'animation/frames';frames.mkdir(parents=True,exist_ok=True)
def ease(u):
 u=max(0.,min(1.,u));return u*u*(3-2*u)
def pose(t):
 a=100*ease(t/1.5) if t<1.5 else 100 if t<9 else 100*(1-ease((t-9)/1.5)) if t<10.5 else 0
 s=0 if t<2 else 63.9*ease((t-2)/3) if t<5 else 63.9 if t<6 else 63.9*(1-ease((t-6)/3)) if t<9 else 0
 return a,s
rows=[];FPS=12;N=144
for i in range(N):
 t=i/FPS;a,s=pose(t)
 assert not(s>1e-8 and a<99.999)
 pivot=Vector((247,-151.25,195));rot=Matrix.Translation(pivot)@Matrix.Rotation(math.radians(a),4,Vector((0,-1,0)))@Matrix.Translation(-pivot)
 for n,o in obs.items():
  if n in ROTATING:o.matrix_world=rot@base[n]
  elif n in SLIDING:o.matrix_world=Matrix.Translation((0,-s,0))@base[n]
 sc.render.filepath=str(frames/f'frame{i:04d}.png');bpy.ops.render.render(write_still=True)
 rows.append(dict(frame=i,time_s=t,door_deg=a,travel_mm=s))
(HERE/'animation/poses.json').write_text(json.dumps(rows,indent=2))
