"""Actual V15 geometry; cutaway is a rendering operation only."""
from pathlib import Path
import bpy, math
from mathutils import Matrix,Vector
BASE=Path(__file__).resolve().parent.parent/'r2_scomp_dock_v10/render_blender.py'
exec(compile(BASE.read_text().split('def main():')[0],str(BASE),'exec'),globals())
HERE=Path(__file__).resolve().parent;WORLD=HERE/'generated/world_stl';OUT=HERE/'renders';OUT.mkdir(exist_ok=True)
METAL=mat('lead screw',(.64,.69,.76),.8,.2)
MOTOR=mat('stepper motor',(.10,.13,.18))
CAR=mat('floating nut carriage',(.92,.40,.06))
NUT=mat('POM nut',(.93,.88,.66))
FRAME=mat('motor mounts',(.11,.32,.40))
ROTATING={'D2_ROTARY_SLIDE_DOOR','D3_JOURNAL_RETAINER','HW_STOCK_HORN_ALLOCATION'}
SLIDING={'P2_SIX_INCH_BARREL_WITH_LUG','P3_SCOMP_HEAD','L1_FLOATING_NUT_CARRIAGE','L2_NUT_CAPTURE_CAP','HW_POM_NUT','HW_NUT_KEYS','HW_BARREL_PLUG'}

def role15(n):
    if n=='HW_POM_NUT':return NUT
    if n=='HW_NEMA8_BODY':return MOTOR
    if n.startswith(('L1','L2')):return CAR
    if n.startswith(('L3','L4','D','P10','P11')):return FRAME
    if n.startswith('HW_'):return METAL
    return role(n)

def cut_port(ob):
    bpy.ops.mesh.primitive_cube_add(size=1,location=(360,-190,180))
    c=bpy.context.object;c.scale=(280,180,300)
    mod=ob.modifiers.new('Display section only','BOOLEAN');mod.object=c;mod.operation='DIFFERENCE';bpy.context.view_layer.objects.active=ob;bpy.ops.object.modifier_apply(modifier=mod.name);bpy.data.objects.remove(c)

def setup(extended=True,dock=True,explode=False):
    bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
    obs={}
    for p in sorted(WORLD.glob('*.stl')):
        n=p.stem
        if not dock and n.startswith(('WALL','S1','S2','S3')):continue
        ob=imp(p,n,role15(n));obs[n]=ob
        if dock and n.startswith(('WALL','S1','S2','S3')):cut_port(ob)
        if extended and n in SLIDING:ob.location.y-=63.9
        if extended and n in ROTATING:
            pv=Vector((247,-151.25,195));ob.matrix_world=Matrix.Translation(pv)@Matrix.Rotation(math.radians(100),4,Vector((0,-1,0)))@Matrix.Translation(-pv)@ob.matrix_world
    if explode:
        obs['L2_NUT_CAPTURE_CAP'].location.y-=18
        obs['HW_NUT_KEYS'].location.y-=28
        obs['L4_NEMA8_REAR_RETAINER'].location.y+=14
        obs['HW_MOTOR_TIE_BOLTS'].hide_render=True
    return obs

setup(True,True)
render('V15_BELTLESS_DOCKED',(440,-400,360),(240,-60,171),350)
setup(False,False)
render('V15_STOWED_DRIVE',(435,-235,380),(240,-30,172),290)
setup(True,False)
render('V15_EXTENDED_DRIVE',(435,-235,380),(240,-30,172),290)
setup(False,False,True)
render('V15_SERVICE_EXPLODED',(450,-230,345),(247,8,169),205)
