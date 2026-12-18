"""Render saved TSV material sections and connectivity metrics without smoothing."""
import argparse
import csv
import json
from pathlib import Path
import platform

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch
import numpy as np


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent)
    root = cli.parse_args().data_dir.resolve()
    data, out = root/'data', root/'figures'
    out.mkdir(exist_ok=True)
    stats = json.loads((data/'summary.json').read_text(encoding='utf-8'))
    plan = json.loads((Path(__file__).resolve().parent/'plan.json').read_text(encoding='utf-8'))
    dom = plan['cases']['A']['domain']
    dx = dom['dx']/1000
    x_span = dom['nx']*dx/2
    z_span = dom['nz']*dx
    names = {case:f"{case} · {row['etch_time_s']:g} s" for case,row in stats.items()}
    ids = [0,1,3,7]
    colors = ['#F7F9FB','#64778F','#A6D6DA','#B84805']
    lookup = np.zeros(max(ids)+1,dtype=int)
    lookup[ids] = np.arange(4)
    cmap = ListedColormap(colors)
    norm = BoundaryNorm(np.arange(5)-.5,4)
    records = []
    model_line = 'LEARNING SIMULATION  |  1 µm material voxel grid  |  ideal fill and bond'

    def save(fig, name, description):
        fig.savefig(out/name,dpi=180,facecolor='white')
        records.append(dict(file=name,description=description,dpi=180))
        plt.close(fig)

    with plt.rc_context({'font.family':'DejaVu Sans','font.size':11,'axes.spines.top':False,'axes.spines.right':False}):
        fig,axes = plt.subplots(2,2,figsize=(9.6,9),sharex=True)
        fig.subplots_adjust(left=.11,right=.96,top=.85,bottom=.15,hspace=.30,wspace=.18)
        fig.suptitle('TSV | Through etch and the final stacked path',x=.09,y=.97,ha='left',fontsize=18,fontweight='bold')
        fig.text(.09,.925,'Fixed 32 µm Si and 1 µm/s etch rate · X–Z section at Y = +0.5 µm',color='#334155')
        with np.load(data/'sections.npz',allow_pickle=False) as arrays:
            for col,(case,row) in enumerate(stats.items()):
                ax_top, ax_bottom = axes[:,col]
                for ax,key in ((ax_top,'etched_xz'),(ax_bottom,'final_xz')):
                    section = arrays[f'{case}_{key}']
                    assert np.isin(section,ids).all()
                    ax.imshow(lookup[section].T,extent=(-x_span,x_span,0,z_span),origin='lower',
                              cmap=cmap,norm=norm,interpolation='nearest',aspect='auto')
                    ax.set_xlim(-13,13)
                ax_top.set_ylim(0,34)
                ax_top.set_title(f"After etch · {names[case]} · {row['residual_si_floor_um']:g} µm Si floor")
                if row['residual_si_floor_um']:
                    ax_top.axhline(row['residual_si_floor_um'],color='#263449',ls=':',lw=1)
                ax_bottom.set_ylim(0,73)
                for z in (row['bond_lower_z_um'],row['bond_upper_z_um']):
                    ax_bottom.axhline(z,color='#263449',ls='--',lw=.9)
                label = 'through-connected' if row['through_connected'] else 'open'
                ax_bottom.set(title=f'After bond · {label}',xlabel='X (µm)')
        for ax in axes[:,0]:
            ax.set_ylabel('Z (µm)')
        fig.legend(handles=[Patch(facecolor=c,edgecolor='#606D7C',label=key) for key,c in zip(('Void','Si','SiO₂','Cu'),colors)],
                   loc='lower center',bbox_to_anchor=(.52,.051),ncol=4,frameon=False)
        fig.text(.09,.021,model_line,fontsize=9,color='#475569')
        save(fig,'01_tsv_sections.png','Saved A/B grid cross-sections after etch and after bond. Dashed lines mark bond-layer boundaries.')

        with (data/'cu_profile.csv').open(encoding='utf-8',newline='') as stream:
            rows = list(csv.DictReader(stream))
        fig,axes = plt.subplots(1,2,figsize=(10.8,5.8),gridspec_kw={'width_ratios':[1.25,1]})
        fig.subplots_adjust(left=.09,right=.96,top=.76,bottom=.22,wspace=.37)
        fig.suptitle('TSV | Cu continuity at the upper bond interface',x=.09,y=.96,ha='left',fontsize=18,fontweight='bold')
        fig.text(.09,.895,'Same fill aperture, bond layer and alignment in both cases',color='#334155')
        palette = ['#0072B2','#B84805']
        left,right = axes
        lower,upper = (stats['A'][key] for key in ('bond_lower_z_um','bond_upper_z_um'))
        left.axvspan(lower,upper,color='#D8E4F0',alpha=.7,label='Bond layer')
        for (case,row),color,style in zip(stats.items(),palette,('-', '--'),strict=True):
            curve = [r for r in rows if r['case']==case]
            zz = [float(r['z_center_um']) for r in curve]
            area = [float(r['cu_area_um2']) for r in curve]
            left.step(zz,area,where='mid',color=color,ls=style,lw=1.9,label=names[case])
        left.set(title='Total Cu area in each Z slice',xlabel='Z (µm)',ylabel='Cu area (µm²)',ylim=(0,190))
        left.grid(alpha=.18)
        left.legend(fontsize=9,loc='lower right')
        vals = [row['upper_interface_overlap_um2'] for row in stats.values()]
        bars = right.bar(list(names.values()),vals,color=palette,width=.55)
        right.set(title='Cu face shared across interface',ylabel='Overlap (µm²)',ylim=(0,190))
        right.grid(axis='y',alpha=.19)
        right.set_axisbelow(True)
        for bar,val in zip(bars,vals,strict=True):
            right.annotate(f'{val:g}',(bar.get_x()+bar.get_width()/2,val),xytext=(0,7),textcoords='offset points',ha='center',fontweight='bold')
        text = '  |  '.join(f"{case}: {row['bulk_resistance_mohm']:.3f} mΩ (bulk estimate)" if row['through_connected']
                           else f'{case}: open (no resistance estimate)' for case,row in stats.items())
        fig.text(.09,.103,text,fontsize=10,color='#334155')
        fig.text(.09,.047,model_line,fontsize=9,color='#475569')
        save(fig,'02_tsv_connectivity.png','Total Cu area by layer and adjacent shared Cu area at the upper bond face. Resistance is shown only for a through path.')
    meta = dict(label='Personal learning simulation',sources=['data/summary.json','data/sections.npz','data/cu_profile.csv'],
                versions=dict(python=platform.python_version(),numpy=np.__version__,matplotlib=matplotlib.__version__),figures=records)
    (out/'figure_metadata.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False)+'\n',encoding='utf-8',newline='\n')


if __name__=='__main__':
    main()
