from pathlib import Path
import json,subprocess,hashlib
from PIL import Image,ImageDraw,ImageFont
HERE=Path(__file__).resolve().parent;OUT=HERE.parents[1]/'output';OUT.mkdir(exist_ok=True)
font='/System/Library/Fonts/Supplemental/Arial.ttf'
F=lambda n:ImageFont.truetype(font,n)
# A labeled two-state mechanism sheet from actual CAD renders.
canvas=Image.new('RGB',(1600,1210),'#f3f5f7');d=ImageDraw.Draw(canvas)
d.text((48,30),'TOTO  /  V15 BELTLESS PROBE',font=F(36),fill='#152b38')
d.text((48,80),'Integral lead screw • floating nut carriage • servo door',font=F(23),fill='#435d6b')
for name,x,title in [('V15_STOWED_DRIVE',0,'RETRACTED'),('V15_EXTENDED_DRIVE',800,'EXTENDED  +63.9 mm')]:
 im=Image.open(HERE/'renders'/f'{name}.png').convert('RGB').resize((800,515));canvas.paste(im,(x,135))
 d.text((x+35,122),title,font=F(21),fill='#152b38')
for pos,title,body in [((48,690),'1  INTEGRATED MOTOR + SCREW','20 × 20 mm stepper; no belt, pulleys or shaft coupler.'),((48,790),'2  CAPTURED FLOATING NUT','Orange carriage pulls the probe; D-shaped guide prevents twist.'),((48,890),'3  POSITIVE MOTOR RETENTION','Front shoulder and adjustable rear plate react the axial loads.'),((48,990),'4  SEPARATE POWERED DOOR','Open and verify → extend → retract and verify → close.')]:
 x,y=pos;d.text((x,y),title,font=F(23),fill='#152b38');d.text((x,y+35),body,font=F(22),fill='#435d6b')
d.text((48,1140),'Actual CAD prototype • 6-inch probe retained • physical fit and force tests still required',font=F(20),fill='#526873')
canvas.save(OUT/'Toto_V15_Beltless_Overview.png')
# Captioned short CAD motion loop; time is deliberately illustrative.
poses=json.loads((HERE/'animation/poses.json').read_text());allframes=[]
for row in poses:
 im=Image.open(HERE/'animation/frames'/f"frame{row['frame']:04d}.png").convert('RGB')
 c=Image.new('RGB',(1000,750),'#f3f5f7');c.paste(im,(0,60));dd=ImageDraw.Draw(c)
 t=row['time_s'];phase='OPEN DOOR' if t<1.5 else 'VERIFY OPEN' if t<2 else 'EXTEND PROBE' if t<5 else 'DOCKED POSITION' if t<6 else 'RETRACT PROBE' if t<9 else 'CLOSE DOOR' if t<10.5 else 'STOWED'
 dd.text((25,16),'V15  /  '+phase,font=F(25),fill='#152b38')
 dd.text((25,708),f"Travel {row['travel_mm']:.1f} / 63.9 mm  •  Illustrative timing; not a powered test",font=F(19),fill='#435d6b')
 allframes.append(c)
allframes[0].save(OUT/'Toto_V15_Beltless_Cycle.gif',save_all=True,append_images=allframes[1:],duration=83,loop=0,optimize=True)
import imageio_ffmpeg
writer=imageio_ffmpeg.write_frames(str(OUT/'Toto_V15_Beltless_Cycle.mp4'),(1000,750),fps=12,codec='libx264',quality=8,macro_block_size=2,output_params=['-movflags','+faststart'])
writer.send(None)
for im in allframes:writer.send(im.tobytes())
writer.close()
report=dict(frame_count=len(poses),fps=12,illustrative_duration_s=12,door_interlock_all_frames=all(p['travel_mm']==0 or p['door_deg']==100 for p in poses),first_last_pose_equal=(poses[0]['door_deg'],poses[0]['travel_mm'])==(poses[-1]['door_deg'],poses[-1]['travel_mm']))
for file in ('Toto_V15_Beltless_Cycle.gif','Toto_V15_Beltless_Cycle.mp4','Toto_V15_Beltless_Overview.png'):
 p=OUT/file;report[file]=dict(bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
(HERE/'animation/validation.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
