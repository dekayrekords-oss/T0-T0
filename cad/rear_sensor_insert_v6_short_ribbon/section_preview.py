"""Section the actual V6 meshes to show the user's 25mm connected depth."""
from pathlib import Path
import trimesh
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
R=Path(__file__).resolve().parent;O=R/'output'
fig,ax=plt.subplots(figsize=(12,8),dpi=170)
fig.patch.set_facecolor('#f5f6f8');ax.set_facecolor('#f5f6f8')
entries=[('05_CAMERA_sliding_cradle','#e9862a','Camera pocket'),
         ('04_CAMERA_back_clamp','#3983c8','Thin camera clamp'),
         ('REF_M12_camera_catalog_envelope','#303b49','Camera'),
         ('REF_XIAO_Sense','#21885b','Vertical XIAO Sense'),
         ('02_XIAO_retaining_frame','#f1b266','PCB retaining frame'),
         ('REF_soft_camera_edge_pads_compressed_0p38mm','#68b5ad','Soft camera pads')]
for name,color,label in entries:
    m=trimesh.load(O/'assembly_meshes'/(name+'.stl'),force='mesh')
    sec=m.section(plane_origin=[6.35,0,0],plane_normal=[1,0,0])
    first=True
    if sec is not None:
        for line in sec.discrete:
            ax.fill(line[:,1],line[:,2],color=color,ec='white',lw=.55,zorder=3,label=label if first else None)
            first=False
ax.add_patch(Rectangle((-7.9,22.032-7.2),7.92,14.4,fc='#a8b2bf',alpha=.17,
                       ec='#536176',ls='--',lw=1.2,zorder=1))
ax.axvline(0,color='#c73f50',ls=(0,(5,4)),lw=1.5,zorder=4)
ax.text(-.4,42.2,'BOX REAR EDGE',ha='right',va='bottom',color='#b23242',fontsize=10,weight='bold')
ax.annotate('Camera housing flush\nwith the rear opening',xy=(0,28.982),xytext=(-11.5,34.5),
            arrowprops=dict(arrowstyle='->',color='#303b49'),ha='left',fontsize=10,color='#303b49')
ax.annotate('XIAO stays upright\ndirectly behind the camera',xy=(16.3,32.7),xytext=(21,34),
            arrowprops=dict(arrowstyle='->',color='#21885b'),fontsize=10,color='#21885b')
ax.annotate('Clamp and soft pads\nhold the housing edges',xy=(7.3,26),xytext=(21,25),
            arrowprops=dict(arrowstyle='->',color='#2869ab'),fontsize=10,color='#2869ab')
ax.annotate('USB-C exits downward\n(out of section)',xy=(13.6,15.4),xytext=(21,16),
            arrowprops=dict(arrowstyle='->',color='#526177'),fontsize=10,color='#526177')
for x in (-7.9,17.1):ax.plot([x,x],[9.5,12.4],color='#354961',lw=1)
ax.annotate('',xy=(-7.9,10.5),xytext=(17.1,10.5),arrowprops=dict(arrowstyle='<->',color='#354961',lw=1.5))
ax.text(4.6,9.5,'25 mm measured connected depth',ha='center',va='top',fontsize=11,color='#354961',weight='bold')
ax.text(-4,22.032,'LENS\nOUTSIDE',ha='center',va='center',fontsize=9,color='white',weight='bold',zorder=6)
ax.set_xlim(-13,40);ax.set_ylim(8,43.5);ax.set_aspect('equal');ax.axis('off')
fig.suptitle('V6 • camera and ESP32-S3 Sense stay together',x=.065,y=.97,ha='left',fontsize=18,weight='bold',color='#202c3b')
fig.text(.065,.91,'Actual CAD section through housing edge and PCB • vertical board directly behind the camera',fontsize=10,color='#526177')
handles,labels=ax.get_legend_handles_labels();fig.legend(handles,labels,loc='lower left',bbox_to_anchor=(.06,.065),ncol=3,frameon=False,fontsize=9)
fig.text(.065,.045,'Camera height is adjustable to the ribbon’s natural fold. Ribbon is not shown or validated by this section.',fontsize=9,color='#526177')
fig.text(.065,.022,'25 mm was measured with the lens cap fitted; actual camera head and clamp fit must be checked before the full print.',fontsize=9,color='#526177')
fig.subplots_adjust(left=.03,right=.98,bottom=.16,top=.88)
fig.savefig(O/'05_V6_connected_stack_section.png',facecolor=fig.get_facecolor())
