"""Plot stored eye traces, strobe markers and finite-pattern margins."""
import argparse
import csv
import gzip
import json
from pathlib import Path
import platform

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent)
    root = cli.parse_args().data_dir.resolve()
    data,out = root/'data',root/'figures'
    out.mkdir(exist_ok=True)
    captures = json.loads(gzip.decompress((data/'captures.json.gz').read_bytes()))
    stats = json.loads((data/'summary.json').read_text(encoding='utf-8'))
    with (data/'phase_margin.csv').open(encoding='utf-8',newline='') as f:
        phase_rows = list(csv.DictReader(f))
    colors = {'A':'#006CA8','B':'#B34709'}
    styles = {'A':'-','B':'--'}
    data_label = 'LEARNING SIMULATION  |  DQ0_RX  |  fixed synthetic pattern  |  no tester measurements'
    figures = []

    def save(fig,name,description):
        fig.text(.09,.036,data_label,fontsize=9,color='#475569')
        fig.savefig(out/name,dpi=170,facecolor='white')
        figures.append(dict(file=name,description=description,dpi=170))
        plt.close(fig)

    with plt.rc_context({'font.size':11,'font.family':'DejaVu Sans','axes.spines.top':False,'axes.spines.right':False}):
        fig,ax = plt.subplots(figsize=(9.5,5.8))
        fig.subplots_adjust(left=.11,right=.95,top=.73,bottom=.18)
        fig.suptitle('ATE eye | Same analog waveform, two decisions',x=.09,y=.96,ha='left',fontsize=18,fontweight='bold')
        fig.text(.09,.875,'8 Gb/s · 237 overlapping traces shown across the first UI · 0.50 V threshold',color='#334155')
        wave,x = np.asarray(captures['A']['traces']),np.asarray(captures['A']['x'])
        ax.plot(x,wave.T,color='#6D829B',alpha=.10,lw=.69)
        ax.axhline(stats['A']['threshold_v'],color='#4B5563',lw=1,ls=':',label='Decision threshold')
        for case,m in stats.items():
            phase=m['actual_strobe_ui']
            ax.axvline(phase,color=colors[case],ls=styles[case],lw=1.5,
                       label=f"{case} · {phase:g} UI · {m['finite_pattern_mismatches']} mismatches")
            ax.scatter([phase,phase],[m['min_one_v'],m['max_zero_v']],s=35,color=colors[case],zorder=4)
        ax.set(xlim=(0,1),ylim=(-.06,1.06),xlabel='Aligned phase (UI)',ylabel='Receiver voltage (V)')
        ax.grid(alpha=.19)
        ax.legend(loc='upper center',bbox_to_anchor=(.5,1.18),ncol=3,fontsize=9,frameon=False)
        save(fig,'01_eye_strobes.png','Shared eye traces with two actual sampling phases and the minimum expected-one and maximum expected-zero voltages.')

        fig,(ax,ranges) = plt.subplots(2,1,figsize=(9.5,7.8))
        fig.subplots_adjust(left=.13,right=.95,top=.79,bottom=.13,hspace=.62)
        fig.suptitle('ATE eye | Decision margin follows the strobe',x=.09,y=.97,ha='left',fontsize=18,fontweight='bold')
        fig.text(.09,.915,'Negative margin means at least one stored bit falls on the wrong side of 0.50 V.',color='#334155')
        x = [float(row['phase_ui']) for row in phase_rows]
        y = [float(row['worst_threshold_margin_v']) for row in phase_rows]
        ax.plot(x,y,color='#586F87',lw=1.8)
        ax.axhline(0,color='#697484',lw=1,ls=':')
        for i,(case,m) in enumerate(stats.items()):
            w,phase=m['worst_threshold_margin_v'],m['actual_strobe_ui']
            ax.scatter(phase,w,color=colors[case],s=45,zorder=4)
            ax.annotate(f'{case}  {w:+.3f} V',(phase,w),xytext=(7,(-18 if i else -14)),
                        textcoords='offset points',color=colors[case],fontweight='bold')
            y0 = 1-i
            ranges.plot([m['max_zero_v'],m['min_one_v']],[y0,y0],color=colors[case],lw=3,ls=styles[case])
            ranges.scatter(m['max_zero_v'],y0,color=colors[case],marker='s',s=55,zorder=4,label='Max expected 0' if not i else None)
            ranges.scatter(m['min_one_v'],y0,color=colors[case],marker='o',s=55,zorder=4,label='Min expected 1' if not i else None)
        ax.set(xlim=(0,1),ylim=(-.60,.55),xlabel='Aligned phase (UI)',ylabel='Worst signed margin (V)')
        ax.grid(alpha=.2)
        ranges.axvline(.5,color='#697484',lw=1,ls=':')
        ranges.set(yticks=[1,0],yticklabels=['A','B'],xlim=(0,1),ylim=(-.45,1.5),xlabel='Decision sample voltage (V)')
        ranges.set_title('Opposing expected-level limits at each strobe',loc='left',fontsize=12,pad=11)
        ranges.legend(loc='lower left',ncol=2,fontsize=9,frameon=False)
        ranges.grid(axis='x',alpha=.2)
        save(fig,'02_decision_margin.png','Worst signed margin at every stored phase and expected-level limits at the A/B strobes.')
    meta = dict(label='Personal learning simulation',versions=dict(python=platform.python_version(),numpy=np.__version__,matplotlib=matplotlib.__version__),
                sources=['data/captures.json.gz','data/summary.json','data/phase_margin.csv'],figures=figures)
    (out/'figure_metadata.json').write_text(json.dumps(meta,indent=2)+'\n',encoding='utf-8',newline='\n')


if __name__=='__main__':
    main()
