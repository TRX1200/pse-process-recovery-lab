"""Plot the stored voxel sections and fixed gap-region material volumes."""
from pathlib import Path
import argparse
import hashlib
import json
import platform
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch
import numpy as np
from PIL import Image
import PIL

BUNDLE=Path(__file__).resolve().parent
sys.path.insert(0,str(BUNDLE/'source_snapshot'))
from fab_lab.schema import MATERIALS


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,default=BUNDLE)
    root=parser.parse_args().data_dir
    summary=json.loads((root/'data/summary.json').read_text(encoding='utf-8'))
    destination=root/'figures';destination.mkdir(exist_ok=True)
    colors={'Void':'#F5F7F9','Si':'#63768E','SiGe':'#C391AE','SiO2':'#9FD7E1',
            'HfO2':'#D8A810','TiN':'#006F93','Si3N4':'#B19ACA','Cu':'#A24B33'}
    ordered=[m['name'] for m in sorted(MATERIALS,key=lambda m:m['id'])]
    cmap=ListedColormap([colors[name] for name in ordered])
    norm=BoundaryNorm(np.arange(len(ordered)+1)-.5,len(ordered))
    ink='#334155';files=[]

    def save(fig,name,description):
        fig.text(.065,.025,'LEARNING SIMULATION  |  deterministic 4 nm material grid  |  ideal conformal coating',
                 fontsize=9,color=ink)
        path=destination/name
        fig.savefig(path,dpi=180,facecolor='white')
        plt.close(fig)
        with Image.open(path) as im:
            im.load()
            assert im.getchannel('A').getextrema()==(255,255)
            files.append(dict(file=name,description=description,pixels=list(im.size),dpi=im.info['dpi'],
                opaque=True,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))

    with plt.rc_context({'font.size':11,'axes.titleweight':'bold','axes.spines.right':False,
                         'axes.spines.top':False,'axes.axisbelow':True,'grid.alpha':.25}):
        fig,axes=plt.subplots(2,2,figsize=(11.5,8),sharex=True,sharey=True)
        fig.subplots_adjust(top=.81,bottom=.19,left=.10,right=.95,hspace=.30,wspace=.12)
        fig.suptitle('GAA | More TiN cycles on the same HfO₂ structure',x=.065,y=.963,ha='left',fontsize=18,fontweight='bold')
        fig.text(.065,.908,'Saved Y–Z sections at X = 2 nm, cropped to the positive-Y lane. Same physical scale.',fontsize=10,color=ink)
        with np.load(root/'data/sections.npz',allow_pickle=False) as a:
            y,z=a['y_nm'],a['z_nm'];dy=y[1]-y[0];dz=z[1]-z[0]
            extent=(y[0]-dy/2,y[-1]+dy/2,z[0]-dz/2,z[-1]+dz/2)
            for row,case in enumerate(('A','B')):
                for col,(stage,title) in enumerate((('hfo2','After HfO₂'),('tin','After TiN'))):
                    ax=axes[row,col]
                    ax.imshow(a[f'{case}_{stage}_yz'].T,origin='lower',extent=extent,aspect='equal',
                        interpolation='nearest',cmap=cmap,norm=norm)
                    ax.set(title=f"{case}  {summary[case]['cycles']} TiN cycles  |  {title}",xlim=(2,62),ylim=(24,112))
                    ax.axvline(summary['measurement']['center_y_nm'],color=ink,ls=':',lw=.8,alpha=.8)
                axes[row,0].set_ylabel('Z (nm)')
            for ax in axes[-1]:ax.set_xlabel('Y (nm)')
        fig.legend(handles=[Patch(facecolor=colors[name],edgecolor='#687481',label=name)
                   for name in ('Void','Si','SiO2','HfO2','TiN')],ncol=5,loc='lower center',bbox_to_anchor=(.5,.087),frameon=False)
        fig.text(.065,.066,'The dotted line marks the Y = 30 nm probe. The section colors are material labels.',fontsize=9,color=ink)
        save(fig,'01_gaa_sections.png','Section pairs from stored material voxels. Shared extents and equal physical axes.')

        fig,axes=plt.subplots(1,2,figsize=(12,5.8))
        fig.subplots_adjust(left=.085,right=.97,top=.75,bottom=.23,wspace=.20)
        fig.suptitle('GAA | Where does the additional TiN go?',x=.065,y=.96,ha='left',fontsize=18,fontweight='bold')
        fig.text(.065,.886,'Fixed interior volume in both cases  |  gap bands 52–64 nm and 72–84 nm',fontsize=10,color=ink)
        for ax,stage,title in ((axes[0],'tin','Two inter-sheet gaps after TiN'),):
            base=np.zeros(2)
            for name,hatch in [('HfO2',''),('TiN','//'),('Void','..')]:
                values=np.array([summary[c][stage][f'{name.lower()}_nm3'] for c in ('A','B')])
                bars=ax.bar(['A / 40 cycles','B / 80 cycles'],values,bottom=base,color=colors[name],
                    width=.5,hatch=hatch,edgecolor='#435263',label=name)
                for bar,val,offset in zip(bars,values,base):
                    if val>0:
                        ax.text(bar.get_x()+bar.get_width()/2,offset+val/2,f'{val:,.0f}',ha='center',va='center',
                            color='white' if name=='TiN' else '#14212D',fontsize=10,
                            bbox=dict(facecolor=colors[name],edgecolor='none',pad=1))
                base+=values
            ax.set(title=title,ylim=(0,14000));ax.grid(axis='y')
        axes[0].set_ylabel('Material volume (nm³)')
        total=np.array([summary[c]['total_tin_nm3'] for c in ('A','B')])/1e6
        outside=np.array([summary[c]['tin_outside_roi_nm3'] for c in ('A','B')])/1e6
        bars=axes[1].bar(['A / 40 cycles','B / 80 cycles'],outside,color=colors['TiN'],width=.5,
                        edgecolor='#435263',hatch='//')
        axes[1].scatter(['A / 40 cycles','B / 80 cycles'],total,marker='_',color='#14212D',s=140)
        axes[1].bar_label(bars,labels=[f'{value:.3f}' for value in outside],padding=10)
        axes[1].set(title='TiN outside the two gap regions',ylabel='TiN volume (10⁶ nm³)',ylim=(0,total.max()*1.27))
        axes[1].grid(axis='y')
        handles,labels=axes[0].get_legend_handles_labels()
        fig.legend(handles,labels,ncol=3,loc='lower center',bbox_to_anchor=(.50,.107),frameon=False)
        fig.text(.065,.073,'Right panel: hatched bars show outside-ROI TiN. Dark ticks show total TiN. Panels have separate scales.',fontsize=9,color=ink)
        save(fig,'02_gap_materials.png','Zero-baseline bars. Left: fixed-gap HfO2, TiN and void. Right: TiN outside the fixed gaps and total TiN markers.')
    doc=dict(label='Personal learning simulation',versions=dict(python=platform.python_version(),numpy=np.__version__,
        matplotlib=matplotlib.__version__,pillow=PIL.__version__),files=files,sources=['data/sections.npz','data/summary.json'])
    (destination/'figure_metadata.json').write_text(json.dumps(doc,indent=2,ensure_ascii=False),encoding='utf-8')


if __name__=='__main__':
    main()
