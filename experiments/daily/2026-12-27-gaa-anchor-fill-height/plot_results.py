"""Render archived GAA voxels and the measured interface face sums."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
import platform

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch
import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
PALETTE = ["#F3F6FA", "#536F87", "#CA9471", "#BFC9DF", "#4CA5A3", "#D7A058", "#7A6A9C", "#B56A4D", "#208A70"]
ANCHOR_COLOR = PALETTE[8]
STYLE = {"font.family":"DejaVu Sans","font.size":11,"axes.spines.top":False,"axes.spines.right":False}
INK = "#142639"
MUTED = "#455B70"
FIGURE_NOTE = "LEARNING SIMULATION   |   4 nm material voxels   |   no wafer measurements"


def unpack(grid, shape):
    runs = np.asarray(grid, dtype=np.int64).reshape(-1, 2)
    return np.repeat(runs[:, 0], runs[:, 1]).reshape(shape)


def save(fig, out, file, description):
    fig.text(0.08, 0.029, FIGURE_NOTE, color=MUTED, fontsize=8)
    path = out / file
    fig.savefig(path, dpi=180, facecolor="white")
    plt.close(fig)
    with Image.open(path) as image:
        pixels = list(image.size)
        extrema = image.getchannel("A").getextrema()
    assert extrema == (255, 255)
    return {"file": file, "description": description, "pixels": pixels, "opaque": True,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def plot(root):
    data = root / "data"
    output = root / "figures"
    output.mkdir(exist_ok=True)
    plan = json.loads((HERE / "plan.json").read_bytes())
    summary = json.loads((data / "summary.json").read_bytes())
    dx = plan["numerics"]["dx_nm"]
    nx, ny, nz = shape = tuple(plan["numerics"]["shape"])
    y = (np.arange(ny) + 0.5 - ny / 2) * dx
    y_at = -30
    iy = int(np.flatnonzero(y == y_at)[0])
    stages = plan["stages"]
    cmap = ListedColormap(PALETTE)
    norm = BoundaryNorm(np.arange(len(PALETTE) + 1) - 0.5, len(PALETTE))
    entries = []
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(1, 2, figsize=(12, 5.6), sharex=True, sharey=True)
        fig.subplots_adjust(left=0.08, right=0.96, top=0.76, bottom=0.245, wspace=0.14)
        fig.suptitle("GAA release | Where the top sheet loses anchor contact",
                     x=0.08,y=0.956,ha="left",fontsize=20,fontweight="bold",color=INK)
        fig.text(0.08,0.88,"Calculated X–Z section at Y = −30 nm · interface planes at X = ±32 nm",
                 color=MUTED)
        for ax, case in zip(axes, ("A", "B"), strict=True):
            with gzip.open(data / f"{case}.json.gz", "rt", encoding="utf-8") as stream:
                raw = json.load(stream)
            frames = {frame["index"]: frame for frame in raw["frames"]}
            before, filled, released = [
                unpack(frames[stages[stage]]["grid"],shape)[:,iy,:]
                for stage in ("pre_fill","post_fill","post_release")
            ]
            added = (before == 0) & (filled == 1) & (released == 1)
            marked = released.copy()
            marked[added] = 8
            ax.imshow(marked.T, cmap=cmap, norm=norm, origin="lower", interpolation="nearest",
                      extent=(-nx*dx/2,nx*dx/2,0,nz*dx),aspect="equal")
            for face in plan["measurement"]["xs_nm"]:
                ax.plot([face,face],[35,105],color="#172D40",ls="--",lw=0.85,alpha=0.7)
            cap = summary[case]["fill_top_z_nm"]
            ax.plot([-78,78],[cap,cap],color="#A65A24",ls=":",lw=1.7)
            ax.set(xlim=(-80,80),ylim=(33,107),xlabel="X (nm)", xticks=[-64,-32,0,32,64],
                   yticks=[40,52,64,76,88,100])
            ax.set_title(f"{case}   ·   Fill top Z = {cap:g} nm",loc="left",fontsize=12,color=INK,pad=9)
        axes[0].set_ylabel("Z (nm)")
        fig.legend(handles=[Patch(facecolor=color,edgecolor=MUTED,label=label)
                           for color,label in ((PALETTE[1],"Original Si"),(ANCHOR_COLOR,"New anchor Si"),
                                               (PALETTE[0],"Void"))],
                   loc="lower center",bbox_to_anchor=(0.5,0.095),frameon=False,ncol=3,fontsize=10)
        fig.text(0.5,0.174,"Dotted orange line: fill cap. Green marks added Si by voxel history.",
                 ha="center",fontsize=9,color=MUTED)
        entries.append(save(fig,output,"01_anchor_sections.png",
                            "X–Z views from the saved raw material arrays with added Si distinguished by its voxel history."))

        with (data / "interface_faces.csv").open(encoding="utf-8",newline="") as stream:
            measured = [row for row in csv.DictReader(stream) if row["stage"] == "post_release"]
        totals = {case:[sum(float(row["contact_area_nm2"]) for row in measured
                            if row["case"] == case and int(row["sheet"]) == sheet)
                        for sheet in (1,2,3)] for case in ("A","B")}
        assert all(totals[case] == summary[case]["post_release_contact_area_by_sheet_nm2"] for case in totals)
        fig, ax = plt.subplots(1, 1, figsize=(12,5.5))
        fig.subplots_adjust(left=0.105,right=0.95,top=0.74,bottom=0.20)
        fig.suptitle("GAA release | Direct contact area by nanosheet",
                     x=0.08,y=0.955,ha="left",fontsize=20,fontweight="bold",color=INK)
        fig.text(0.08,0.883,"Sum across two X interfaces and two Y ribbons. One shared voxel face = 16 nm².",
                 color=MUTED)
        positions = np.arange(3)
        handles = []
        for case, offset, color in (("A",-0.19,PALETTE[1]),("B",0.19,ANCHOR_COLOR)):
            label = f"{case}  ·  {summary[case]['fill_top_z_nm']:g} nm cap"
            bars = ax.bar(positions+offset,totals[case],0.33,color=color,label=label)
            handles.append(Patch(facecolor=color,label=label))
            for bar,value in zip(bars,totals[case],strict=True):
                ax.text(bar.get_x()+bar.get_width()/2,value+35,f"{value:,.0f}",ha="center",va="bottom",
                        color=INK,fontsize=11,fontweight="bold")
        labels = [f"Sheet {i} · {lo:g}–{hi:g} nm" for i,(lo,hi) in enumerate(plan["measurement"]["sheet_bands_nm"],1)]
        ax.set(xticks=positions,xticklabels=labels,ylim=(0,1500),
               ylabel="Si-to-anchor face area (nm²)")
        ax.grid(axis="y",alpha=0.18)
        ax.set_axisbelow(True)
        fig.legend(handles=handles,loc="lower center",bbox_to_anchor=(0.56,0.076),frameon=False,ncol=2)
        entries.append(save(fig,output,"02_interface_area.png",
                            "Interface area sums cross-checked against the CSV and summary with the same y scale."))
    report = {"label":"Personal learning simulation",
              "versions":{"python":platform.python_version(),"numpy":np.__version__,
                          "matplotlib":matplotlib.__version__,"pillow":Image.__version__},
              "sources":["data/A.json.gz","data/B.json.gz","data/interface_faces.csv","data/summary.json","plan.json"],
              "figures":entries}
    (output / "figure_metadata.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8",newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir",type=Path,default=HERE)
    plot(parser.parse_args().data_dir.resolve())

