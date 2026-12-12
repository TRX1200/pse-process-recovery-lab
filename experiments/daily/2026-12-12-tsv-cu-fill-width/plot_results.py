"""Render the saved TSV sections and compact-model metrics on common axes."""
import argparse
import json
import platform
from pathlib import Path
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent/'source_snapshot'))
from fab_lab.schema import MATERIALS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=Path(__file__).resolve().parent)
    root = parser.parse_args().data_dir
    data = root / 'data'
    out = root / 'figures'
    out.mkdir(exist_ok=True)
    summary = json.loads((data/'summary.json').read_text(encoding='utf-8'))
    geometry = json.loads((data/'measurement_geometry.json').read_text(encoding='utf-8'))
    controls = json.loads((data/'controls.json').read_text(encoding='utf-8'))['per_case_uniform_column']
    palette = dict(air='#F7F9FA', silicon='#68798E', oxide='#A7D2DA', copper='#B74500',
                   a='#0072B2', b='#B74500', text='#28394B')
    names = [f'{case} / {row["requested_fill_width_nm"]/1000:g} µm fill aperture' for case,row in summary.items()]
    figure_records = []

    def save(fig, name, description):
        fig.text(.055,.027,'LEARNING SIMULATION  |  1 µm material voxels  |  ideal bond  |  no wafer or electrical measurement',
                 color=palette['text'],fontsize=9)
        fig.savefig(out/name,dpi=180,facecolor='white')
        figure_records.append(dict(file=name,description=description,size_inches=fig.get_size_inches().tolist(),dpi=180))
        plt.close(fig)

    with plt.rc_context({'font.family':'DejaVu Sans','font.size':11,'axes.spines.top':False,
                         'axes.spines.right':False,'axes.titleweight':'bold','grid.alpha':.23}):
        fig,axes = plt.subplots(1,2,figsize=(11,6.4),sharex=True,sharey=True)
        fig.subplots_adjust(top=.79,bottom=.23,left=.08,right=.96,wspace=.18)
        fig.suptitle('TSV | Cu fill aperture and final stack',x=.055,y=.96,ha='left',fontsize=18,fontweight='bold')
        fig.text(.055,.891,f'Saved X–Z material section at Y = {geometry["xz_y_nm"]/1000:g} µm | Identical X/Z scale for both cases',
                 color=palette['text'])
        material_ids = {m['name']:m['id'] for m in MATERIALS}
        mat = [material_ids[name] for name in ('Void','Si','SiO2','Cu')]
        colors = [palette[key] for key in ('air','silicon','oxide','copper')]
        colormap = ListedColormap(colors)
        boundaries = BoundaryNorm(np.arange(5)-.5,4)
        nx, _, nz = geometry['shape']
        dx = geometry['dx_nm']/1000
        bounds = (-nx*dx/2,nx*dx/2,0,nz*dx)
        with np.load(data/'sections.npz',allow_pickle=False) as sections:
            for ax,(case,row),name in zip(axes,summary.items(),names):
                grid = sections[f'{case}_xz']
                assert np.isin(grid,mat).all()
                lookup = np.zeros(max(material_ids.values())+1,dtype=int)
                lookup[mat] = np.arange(len(mat))
                ax.imshow(lookup[grid].T,origin='lower',extent=bounds,cmap=colormap,norm=boundaries,
                          interpolation='nearest',aspect='equal')
                for z in [geometry['prebond_height_nm'],row['upper_die_base_z_nm']]:
                    ax.axhline(z/1000,color='#233247',linestyle='--',linewidth=1)
                ax.set(title=name,xlabel='X (µm)')
        axes[0].set_ylabel('Z (µm)')
        fig.legend(handles=[Patch(facecolor=c,edgecolor='#666666',label=k) for k,c in zip(('Void','Si','SiO₂','Cu'),colors)],
                   ncol=4,loc='lower center',bbox_to_anchor=(.5,.122),frameon=False)
        fig.text(.055,.082,'Dashed lines mark the lower and upper boundaries of the modeled bond layer.',color=palette['text'],fontsize=10)
        save(fig,'01_bond_sections.png','A/B X–Z sections taken directly from the saved voxel grids, same scales, no interpolation. Dashed lines show both layer interfaces.')

        fig,axes = plt.subplots(1,2,figsize=(11,5.45))
        fig.subplots_adjust(left=.085,right=.965,top=.74,bottom=.25,wspace=.30)
        fig.suptitle('TSV | Interface overlap and estimated column resistance',x=.055,y=.96,ha='left',fontsize=18,fontweight='bold')
        fig.text(.055,.885,'A/B differ only in Cu fill aperture | zero XY offset; 4 µm bond layer',color=palette['text'])
        for ax,metric,scale,title,unit,precision in [
            (axes[0],'bond_overlap_nm2',1e-6,'Shared Cu face at upper interface','Overlap area (µm²)',0),
            (axes[1],'resistance_ohm',1e3,'Connected Cu column','Estimated resistance (mΩ)',3)]:
            values = [row[metric]*scale for row in summary.values()]
            bars = ax.bar(['A · 14 µm','B · 10 µm'],values,color=[palette['a'],palette['b']],
                          width=.50,edgecolor='white',linewidth=1)
            bars[1].set_hatch('//')
            ax.set(title=title,ylabel=unit,ylim=(0,1.23*max(values)))
            ax.set_axisbelow(True)
            ax.grid(axis='y')
            for bar,value in zip(bars,values):
                ax.text(bar.get_x()+bar.get_width()/2,value+.035*max(values),f'{value:.{precision}f}',ha='center',fontweight='bold')
        fig.text(.055,.127,f'Uniform-column resistance check: A {controls["A"]["analytic_ohm"]*1e3:.3f} mΩ  |  B {controls["B"]["analytic_ohm"]*1e3:.3f} mΩ',
                 color=palette['text'],fontsize=10)
        fig.text(.055,.080,'The series-area model includes bulk Cu resistance. Contact and lateral spreading are outside its scope.',
                 color=palette['text'],fontsize=9)
        save(fig,'02_overlap_resistance.png','Shared contact-face area and 1D column-resistance estimate, plotted from summary data using zero baselines.')

    record = dict(label='Personal learning simulation',sources=['data/summary.json','data/sections.npz','data/measurement_geometry.json','data/controls.json'],
        conversions=['nm / 1000 to µm','nm² / 1e6 to µm²','Ω × 1000 to mΩ'],
        versions=dict(python=platform.python_version(),numpy=np.__version__,matplotlib=matplotlib.__version__),figures=figure_records)
    (out/'figure_metadata.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__ == '__main__':
    main()
