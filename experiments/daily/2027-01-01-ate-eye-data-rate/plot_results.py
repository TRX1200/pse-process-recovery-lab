"""Render common-population eye traces and signed decision margins from saved data."""
import argparse
import csv
import gzip
import json
from pathlib import Path
import platform

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

COLORS={"A":"#006EA8","B":"#B64508"}

def plot(root):
    data,figures=root/"data",root/"figures"
    figures.mkdir(exist_ok=True)
    captures=json.loads(gzip.decompress((data/"captures.json.gz").read_bytes()))
    summary=json.loads((data/"summary.json").read_bytes())
    stimulus=json.loads((data/"stimulus.json").read_bytes())
    with (data/"phase_margin.csv").open(encoding="utf-8",newline="") as f:
        phase_rows=list(csv.DictReader(f))
    names={case:f"{case}  ·  {row['rate_gbps']:g} Gb/s" for case,row in summary.items()}
    entries=[]
    base_note="LEARNING SIMULATION   |   DQ0_RX ideal fixture   |   fixed seed 42   |   no tester measurements"

    def save(fig,name,note):
        fig.text(.075,.028,base_note,fontsize=8,color="#45586C")
        fig.savefig(figures/name,dpi=180,facecolor="white")
        entries.append(dict(file=name,description=note,dpi=180))
        plt.close(fig)

    style={"font.family":"DejaVu Sans","font.size":11,"axes.spines.top":False,
           "axes.spines.right":False,"axes.titleweight":"bold","grid.alpha":.20}
    with plt.rc_context(style):
        fig,axes=plt.subplots(1,2,figsize=(12,5.2),sharex=True,sharey=True)
        fig.subplots_adjust(left=.075,right=.97,top=.75,bottom=.20,wspace=.17)
        fig.suptitle("ATE eye | Doubling the data rate",x=.075,y=.951,ha="left",fontsize=20,fontweight="bold")
        fig.text(.075,.868,"Same 235 source bits and 35 ps edges · markers show expected-level limits at the fixed 0.50 UI strobe",
                 color="#45586C")
        common=stimulus["common_bit_indices"]
        for ax,(case,row) in zip(axes,summary.items(),strict=True):
            idx=np.asarray(stimulus["by_case"][case]["retained_bit_indices"])
            chosen=np.searchsorted(idx,common)
            assert idx[chosen].tolist()==common
            eye=np.asarray(captures[case]["traces"])[chosen,:65]
            phase=np.asarray(captures[case]["x"])[:65]
            strobe=row["actual_strobe_ui"]
            ax.plot(phase,eye.T,color=COLORS[case],alpha=.085,lw=.65)
            ax.axhline(row["threshold_v"],color="#667785",lw=1,ls=":")
            ax.axvline(strobe,color="#45586C",lw=1,ls="--")
            ax.scatter([strobe,strobe],[row["max_zero_v"],row["min_one_v"]],color=COLORS[case],s=42,zorder=4)
            ax.set(title=f"{names[case]}   |   opening {row['central_opening_v']:.3f} V",
                   xlabel="Aligned phase (UI)",xlim=(0,1),ylim=(-.045,1.045))
            ax.grid()
        axes[0].set_ylabel("Receiver voltage (V)")
        save(fig,"01_eye_overlays.png","The same 235 retained bit indices in each saved capture, without smoothing. Fixed shared limits and strobe.")

        fig,axes=plt.subplots(1,2,figsize=(12,5.2),gridspec_kw={"width_ratios":[1.32,1]})
        fig.subplots_adjust(left=.075,right=.97,top=.76,bottom=.21,wspace=.25)
        fig.suptitle("ATE eye | Decision margin at the center",x=.075,y=.951,ha="left",fontsize=20,fontweight="bold")
        fig.text(.075,.868,"Threshold fixed at 0.50 V · signed margin uses the least favorable stored bit at each sample",
                 color="#45586C")
        left,right=axes
        for i,(case,row) in enumerate(summary.items()):
            sweep=[r for r in phase_rows if r["case"]==case]
            x=np.array([float(r["phase_ui"]) for r in sweep])
            margin=np.array([float(r["worst_threshold_margin_v"]) for r in sweep])
            assert margin[32]==row["worst_threshold_margin_v"]
            left.plot(x,margin,color=COLORS[case],ls="-" if i==0 else "--",lw=2,label=names[case])
            left.scatter(.5,margin[32],color=COLORS[case],s=45,zorder=4)
            y=1-i
            lo,hi=row["max_zero_v"],row["min_one_v"]
            right.plot([lo,hi],[y,y],color=COLORS[case],lw=2.5,ls="-" if i==0 else "--")
            right.scatter([lo,hi],[y,y],color=COLORS[case],s=46,zorder=4)
            right.text((lo+hi)/2,y+.11,f"{hi-lo:.3f} V opening",ha="center",color=COLORS[case],fontsize=10)
        left.axhline(0,color="#667785",lw=1,ls=":")
        left.axvline(.5,color="#667785",lw=1,ls=":")
        right.axvline(.5,color="#667785",lw=1,ls=":")
        left.set(title="Worst signed margin by phase",xlabel="Aligned phase (UI)",ylabel="Signed voltage margin (V)",xlim=(0,1))
        right.set(title="Expected-level limits at 0.50 UI",xlabel="Receiver voltage (V)",xlim=(0,1),
                  yticks=[1,0],yticklabels=list(names.values()),ylim=(-.43,1.5))
        left.grid();right.grid(axis="x")
        left.legend(loc="lower right",fontsize=9,frameon=False)
        save(fig,"02_decision_margin.png","Per-phase margins and opposing stored expected levels at 0.50 UI. Same underlying source bits.")
    (figures/"figure_metadata.json").write_text(json.dumps(dict(label="Personal learning simulation",
       sources=["data/captures.json.gz","data/stimulus.json","data/summary.json","data/phase_margin.csv"],
       versions=dict(python=platform.python_version(),numpy=np.__version__,matplotlib=matplotlib.__version__),
       figures=entries),indent=2)+"\n",encoding="utf-8",newline="\n")

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data-dir",type=Path,default=Path(__file__).resolve().parent)
    plot(cli.parse_args().data_dir.resolve())
