"""Render saved GAA sections and compare occupancy of the first sheet gap."""
import argparse
import json
from pathlib import Path
import platform
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch, Rectangle
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE/'source_snapshot'))
from fab_lab.schema import MATERIALS

IDS = {m['name']:m['id'] for m in MATERIALS}
STAGES = ('released','hfo2','tin')
STAGE_LABELS = ('After release','After HfO₂','After TiN')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,default=HERE)
    root = parser.parse_args().data_dir.resolve()
    data,out = root/'data',root/'figures'
    out.mkdir(exist_ok=True)
    summary=json.loads((data/'summary.json').read_text(encoding='utf-8'))
    plan=json.loads((HERE/'plan.json').read_text(encoding='utf-8'))
    regions=plan['roi']['z_bands_by_case_nm']
    dx=plan['numerics']['spatial_grid_nm']
    palette={'Void':'#F3F6FA','Si':'#576D85','SiGe':'#BB7A59','SiO2':'#8A94C6','HfO2':'#42A5A3','TiN':'#E4AD4F'}
    lookup=np.zeros(max(IDS.values())+1,dtype=int)
    for i,key in enumerate(palette):
        lookup[IDS[key]]=i
    norm=BoundaryNorm(np.arange(len(palette)+1)-.5,len(palette))
    cmap=ListedColormap(list(palette.values()))
    names={'A':'A · 12 nm SiGe','B':'B · 20 nm SiGe'}
    records=[]

    def save(fig,name,note):
        fig.text(.095,.028,'LEARNING SIMULATION  |  deterministic 4 nm material voxels  |  no wafer measurements',fontsize=9,color='#495C70')
        fig.savefig(out/name,dpi=170,facecolor='white')
        records.append(dict(file=name,description=note,dpi=170))
        plt.close(fig)

    with np.load(data/'sections.npz', allow_pickle=False) as sections, plt.rc_context({
            'font.size':10,'font.family':'DejaVu Sans','axes.spines.top':False,'axes.spines.right':False}):
        y,z=sections['y_nm'],sections['z_nm']
        extent=(y[0]-dx/2,y[-1]+dx/2,z[0]-dx/2,z[-1]+dx/2)
        y_probe=plan['roi']['center_column_xy_nm'][1]
        iy,=np.flatnonzero(y==y_probe)
        fig,axes=plt.subplots(3,2,figsize=(9.8,8.4),sharex=True,sharey=True)
        fig.subplots_adjust(left=.13,right=.96,top=.85,bottom=.17,hspace=.31,wspace=.18)
        fig.suptitle('GAA | Middle sacrificial layer changes the gap',x=.095,y=.97,ha='left',fontsize=17,fontweight='bold')
        fig.text(.095,.925,'Saved Y–Z slices at X = +2 nm · dashed box tracks gap 1 in each stack',color='#334155')
        for col,case in enumerate(names):
            lo,hi=regions[case][0]
            for row,stage in enumerate(STAGES):
                ax=axes[row,col]
                grid=sections[f'{case}_{stage}_yz']
                assert np.isin(grid,[IDS[v] for v in palette]).all()
                ax.imshow(lookup[grid].T,cmap=cmap,norm=norm,extent=extent,origin='lower',interpolation='nearest',aspect='equal')
                ax.set(xlim=(7,57),ylim=(39,110))
                ax.add_patch(Rectangle((24,lo),16,hi-lo,fill=False,edgecolor='#202A38',lw=1.0,ls='--'))
                ax.set_title(f'{names[case]} · {STAGE_LABELS[row]}',loc='left',fontsize=10,pad=4)
        for ax in axes[:,0]:
            ax.set_ylabel('Z (nm)')
        for ax in axes[-1,:]:
            ax.set_xlabel('Y (nm)')
        fig.legend(handles=[Patch(facecolor=color,edgecolor='#64748B',label=key) for key,color in palette.items()],
                   loc='lower center',bbox_to_anchor=(.5,.065),frameon=False,ncol=len(palette),fontsize=9)
        save(fig,'01_gaa_sections.png','Calculated sections at three stages on identical axes. Dashed box tracks the lower inter-sheet gap.')

        fig,axes=plt.subplots(1,2,figsize=(9.8,5.1),sharey=True)
        fig.subplots_adjust(left=.096,right=.97,top=.74,bottom=.23,wspace=.17)
        fig.suptitle('GAA | What occupies gap 1 at the center?',x=.095,y=.96,ha='left',fontsize=17,fontweight='bold')
        fig.text(.095,.899,'One Z column · X = +2 nm, Y = +30 nm · gap bounds follow each stack',color='#334155')
        for ax,case in zip(axes,names,strict=True):
            lo,hi=regions[case][0]
            rows=[sections[f'{case}_{stage}_yz'][iy,(z>=lo)&(z<hi)] for stage in STAGES]
            bottom=np.zeros(3)
            for material in ('SiGe','HfO2','TiN','Void'):
                values=np.array([np.count_nonzero(row==IDS[material])*dx for row in rows])
                bars=ax.bar(STAGE_LABELS,values,bottom=bottom,color=palette[material],edgecolor='#64748B',linewidth=.65,width=.60)
                for bar,value,start in zip(bars,values,bottom,strict=True):
                    if value:
                        ax.text(bar.get_x()+bar.get_width()/2,start+value/2,f'{value:g}',ha='center',va='center',fontsize=9)
                bottom+=values
            assert np.all(bottom==hi-lo)
            assert np.count_nonzero(rows[-1]==IDS['Void'])*dx==summary[case]['tin']['center_void_height_nm'][0]
            ax.set(title=names[case],ylim=(0,23))
            ax.grid(axis='y',alpha=.18)
            ax.set_axisbelow(True)
        axes[0].set_ylabel('Occupied or empty height (nm)')
        fig.legend(handles=[Patch(facecolor=palette[key],edgecolor='#64748B',label=key) for key in ('SiGe','HfO2','TiN','Void')],
                   loc='lower center',bbox_to_anchor=(.52,.095),frameon=False,ncol=4,fontsize=9)
        save(fig,'02_gap1_occupancy.png','Material counts in the exact stored center-column bins of gap 1, expressed as voxel count times 4 nm.')
    meta=dict(label='Personal learning simulation',versions=dict(python=platform.python_version(),numpy=np.__version__,matplotlib=matplotlib.__version__),
              sources=['data/sections.npz','data/summary.json','plan.json'],figures=records)
    (out/'figure_metadata.json').write_text(json.dumps(meta,indent=2)+'\n',encoding='utf-8',newline='\n')


if __name__=='__main__':
    main()
