"""Render saved grid sections and volume tables without smoothing."""
from pathlib import Path
import argparse
import csv
import json
import platform
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap, BoundaryNorm
from matplotlib.patches import Patch
from PIL import Image
import PIL

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent)
root=parser.parse_args().data_dir;out=root/'figures';out.mkdir(exist_ok=True)
summary=json.loads((root/'data/summary.json').read_text(encoding='utf-8'))
section=json.loads((root/'data/section_definition.json').read_text(encoding='utf-8'))
with np.load(root/'data/sections.npz') as z: arrays={k:z[k] for k in z.files}
with (root/'data/sige_by_x.csv').open(encoding='utf-8',newline='') as f: rows=list(csv.DictReader(f))
colors=['#F5F7FA','#397C9C','#BC7899','#CDD6DD']
cmap=ListedColormap(colors);norm=BoundaryNorm(np.arange(5)-.5,4)
legend=[Patch(facecolor=colors[i],edgecolor='#64748B',label=n) for i,n in enumerate(['Void','Si','SiGe','SiO2'])]
files=[]
def save(fig,name,note):
    fig.text(.055,.075,note,fontsize=10,color='#374151')
    fig.text(.055,.025,'Personal learning simulation | 4 nm material grid | No physical calibration or device electrical prediction',fontsize=9,color='#4B5563')
    p=out/name;fig.savefig(p,dpi=160,facecolor='white');plt.close(fig);files.append(p)

with plt.rc_context({'font.family':'DejaVu Sans','font.size':11,'axes.titlesize':12,
    'axes.spines.top':False,'axes.spines.right':False,'axes.axisbelow':True,'grid.color':'#DEE3E9'}):
    fig,axes=plt.subplots(1,3,figsize=(14,7),sharex=True,sharey=True)
    fig.subplots_adjust(left=.055,right=.98,top=.77,bottom=.27,wspace=.12)
    fig.suptitle('GAA release: changing the allowed window',x=.055,y=.96,ha='left',fontsize=20)
    fig.text(.055,.90,f"Same 14 s, 2 nm/s and selectivity 100. Actual XZ section at Y = {section['xz_y_nm']:g} nm.",fontsize=12)
    for ax,key,title in zip(axes,['before_xz','A_xz','B_xz'],['Before release','A: 64 nm window','B: 32 nm window']):
        ax.imshow(arrays[key].T,origin='lower',extent=(-96,96,0,192),cmap=cmap,norm=norm,interpolation='nearest',aspect='equal')
        ax.set(title=title,xlabel='X (nm)',xlim=(-96,96),ylim=(0,112),xticks=[-96,-48,0,48,96])
    axes[0].set_ylabel('Z (nm)')
    for ax,c in zip(axes[1:],['A','B']):
        half=summary[c]['release_window_nm']/2
        for x in [-half,half]:ax.axvline(x,color='#A83D00',ls='--',lw=1.4)
    fig.legend(handles=legend,ncol=4,loc='lower center',bbox_to_anchor=(.5,.16),frameon=False)
    save(fig,'01_material_sections.png','Dashed lines: numerical XY mask limits at every Z. Display crop Z = 0-112 nm; upper empty cells omitted.')

    fig,axes=plt.subplots(1,2,figsize=(14,7))
    fig.subplots_adjust(left=.07,right=.98,top=.78,bottom=.26,wspace=.25)
    fig.suptitle('Si retention alone does not establish complete release',x=.055,y=.96,ha='left',fontsize=20)
    fig.text(.055,.90,'Original channel Si is retained in both cases; the narrower window leaves sacrificial SiGe.',fontsize=12)
    x=np.arange(2);width=.32
    for c,offset,color,hatch in [('A',-width/2,'#0072B2',''),('B',width/2,'#B74500','//')]:
        vals=[summary[c]['sige_removed_pct'],summary[c]['roi_original_si_retained_pct']]
        bars=axes[0].bar(x+offset,vals,width,color=color,hatch=hatch,label=f"{c}: {summary[c]['release_window_nm']:g} nm")
        axes[0].bar_label(bars,labels=[f'{v:.0f}%' for v in vals],padding=4)
    axes[0].set(xticks=x,xticklabels=['Initial SiGe removed','Original ROI Si retained'],ylabel='Fraction (%)',ylim=(0,118))
    axes[0].grid(axis='y');axes[0].legend(loc='upper center',bbox_to_anchor=(.5,-.15),ncol=2,frameon=False)
    ar=[r for r in rows if r['case']=='A'];br=[r for r in rows if r['case']=='B']
    xc=[float(r['x_center_nm']) for r in ar]
    for values,label,color,style in [([float(r['before_sige_nm3']) for r in ar],'Before release','#636363',':'),
        ([float(r['remaining_sige_nm3']) for r in ar],'A: 64 nm','#0072B2','-'),
        ([float(r['remaining_sige_nm3']) for r in br],'B: 32 nm','#B74500','--')]:
        axes[1].step(xc,values,where='mid',label=label,color=color,ls=style,lw=2)
    axes[1].set(xlabel='X slab center (nm)',ylabel='SiGe volume per 4 nm X slab (nm³)',xlim=(-96,96),ylim=(0,14000),xticks=[-96,-48,0,48,96])
    axes[1].grid();axes[1].legend(loc='upper right',fontsize=10,frameon=False)
    save(fig,'02_removal_and_residual.png',f"Residual SiGe: A {summary['A']['remaining_sige_nm3']:,} nm³; B {summary['B']['remaining_sige_nm3']:,} nm³. Slab sums include all Y and Z.")

metadata=[]
for p in files:
    with Image.open(p) as im:
        alpha=im.getchannel('A').getextrema() if im.mode=='RGBA' else None
        assert im.size==(2240,1120) and alpha in [None,(255,255)]
        metadata.append(dict(file=p.name,pixels=im.size,dpi=im.info.get('dpi'),mode=im.mode,alpha_extrema=alpha))
(out/'image_metadata.json').write_text(json.dumps(dict(python=platform.python_version(),numpy=np.__version__,matplotlib=matplotlib.__version__,pillow=PIL.__version__,files=metadata,
    transformations='Nearest-neighbor original cells; explicit Z display crop; voxel-volume ratios; per-X slab sums shown as steps, no smoothing or uncertainty intervals.'),indent=2),encoding='utf-8')
print(json.dumps(metadata))
