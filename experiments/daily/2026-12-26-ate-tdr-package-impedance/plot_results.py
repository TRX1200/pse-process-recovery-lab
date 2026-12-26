"""Plot the saved ideal TDR samples with right-continuous step displays."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import platform

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image
import PIL


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent)
    root=parser.parse_args().data_dir
    output=root/'figures'
    output.mkdir(exist_ok=True)
    source=root/'data/traces.csv'
    summary=json.loads((root/'data/summary.json').read_text(encoding='utf-8'))
    with source.open(encoding='utf-8',newline='') as f:
        rows=list(csv.DictReader(f))
    keys=['time_ns','apparent_ohm','rho']
    arrays={case:np.array([[float(row[key]) for key in keys] for row in rows if row['case']==case]).T for case in ('A','B')}
    assert np.array_equal(arrays['A'][0],arrays['B'][0])
    junction=summary['A']['junction_round_trip_ns']
    end=summary['A']['load_round_trip_ns']
    colors={'A':'#0072B2','B':'#B74500'}
    styles={'A':'-','B':'--'}
    ink='#334155'
    records=[]

    def save(fig,name,description):
        fig.text(.07,.026,'LEARNING SIMULATION  |  DQ0_TX ideal fixture  |  2 ps samples  |  no calibrated tester waveform',fontsize=9,color=ink)
        path=output/name
        fig.savefig(path,dpi=180,facecolor='white')
        plt.close(fig)
        with Image.open(path) as im:
            im.load()
            assert im.width==2160 and im.height==1080 and im.getchannel('A').getextrema()==(255,255)
            records.append(dict(file=name,description=description,pixels=im.size,mode=im.mode,
                dpi=im.info['dpi'],opaque=True,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))

    with plt.rc_context({'font.family':'DejaVu Sans','font.size':11,'axes.spines.top':False,
                         'axes.spines.right':False,'axes.axisbelow':True,'grid.alpha':.22}):
        fig,axes=plt.subplots(1,2,figsize=(12,6),sharey=True)
        fig.subplots_adjust(left=.08,right=.975,top=.76,bottom=.22,wspace=.18)
        fig.suptitle('TDR | The package discontinuity changes the first step',x=.07,y=.957,ha='left',fontsize=19,fontweight='bold')
        fig.text(.07,.883,'50 Ω board and termination held fixed. Package characteristic impedance: 65 Ω vs 80 Ω.',color=ink)
        for ax in axes:
            for case,(time,z,_) in arrays.items():
                ax.step(time,z,where='post',color=colors[case],ls=styles[case],lw=2,
                        label=f"{case} / {summary[case]['package_ohm']:g} Ω package")
            ax.axvline(junction,color='#64748B',linestyle=':',linewidth=1)
            ax.axvline(end,color='#334155',linestyle=':',linewidth=1)
            ax.set(xlabel='Round-trip time (ns)',ylim=(45,88))
            ax.grid()
        axes[0].set(title='Full recorded window',xlim=(0,3.2),ylabel='Apparent impedance (Ω)')
        axes[1].set(title='First two arrivals, same impedance scale',xlim=(.22,.62))
        axes[0].legend(loc='lower right',fontsize=9)
        axes[1].text(junction,85.5,'Junction\n0.300 ns',ha='right',va='top',fontsize=9,color=ink)
        axes[1].text(end+.008,85.5,'Termination\n0.400 ns',ha='left',va='top',fontsize=9,color=ink)
        fig.text(.07,.109,'Steps hold each computed sample until the next. Both traces coincide before the junction return.',color=ink,fontsize=10)
        save(fig,'01_tdr_traces.png','Full and cropped views of the same stored apparent-impedance samples and identical vertical limits.')

        fig,axes=plt.subplots(1,2,figsize=(12,6))
        fig.subplots_adjust(left=.08,right=.975,top=.75,bottom=.22,wspace=.25)
        fig.suptitle('TDR | The first package-junction echo gets larger',x=.07,y=.957,ha='left',fontsize=19,fontweight='bold')
        fig.text(.07,.883,'Reflection is referenced to the 1 V incident step at the 50 Ω instrument plane.',color=ink)
        for case,(time,_,rho) in arrays.items():
            axes[0].step(time,rho,where='post',color=colors[case],ls=styles[case],linewidth=2,label=case)
        axes[0].set(xlim=(.22,.7),ylim=(-.025,.27),xlabel='Round-trip time (ns)',ylabel='Reflection coefficient ρ',title='Near-end reflection')
        axes[0].axvline(junction,color=ink,linestyle=':',linewidth=1)
        axes[0].axvline(end,color='#64748B',linestyle=':',linewidth=1)
        axes[0].legend(loc='upper left',fontsize=9)
        values=[summary[case]['junction_rho'] for case in ('A','B')]
        bars=axes[1].bar(['A / 65 Ω','B / 80 Ω'],values,width=.53,color=list(colors.values()),edgecolor='#334155')
        bars[1].set_hatch('//')
        axes[1].bar_label(bars,labels=[f'{value:+.4f}' for value in values],padding=4)
        axes[1].axhline(0,color=ink,linewidth=1)
        axes[1].set(title='First junction echo at 0.300 ns',ylabel='Step in reflection coefficient ρ',ylim=(0,.29))
        for ax in axes: ax.grid(axis='y')
        fig.text(.07,.109,'The junction reflection appears at 0.300 ns. Both waves reach the fixed 50 Ω termination and return by 0.400 ns.',fontsize=10,color=ink)
        save(fig,'02_junction_reflection.png','Observed reflection tracks and signed change at the first junction return, using the saved CSV and summary.')

    record=dict(label='Personal learning simulation',versions=dict(python=platform.python_version(), numpy=np.__version__,
        matplotlib=matplotlib.__version__,pillow=PIL.__version__),figures=records,
        sources=['data/traces.csv','data/summary.json'],transforms='ρ was saved from (Zapp−50)/(Zapp+50); stairs hold saved samples only.')
    (output/'figure_metadata.json').write_text(json.dumps(record,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')


if __name__=='__main__':
    main()
