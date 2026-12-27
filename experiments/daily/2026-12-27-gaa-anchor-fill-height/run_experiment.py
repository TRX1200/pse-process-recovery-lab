"""Replay a single-input GAA comparison and measure Si face adjacency."""
import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import sys
from uuid import uuid4

import numpy as np

BUNDLE = Path(__file__).resolve().parent
sys.path.insert(0, str(BUNDLE / "source_snapshot"))
from fab_lab.engine import simulate
from fab_lab.schema import MATERIALS

IDS = {item["name"]: item["id"] for item in MATERIALS}


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, data):
    contents = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    path.write_bytes(gzip.compress(contents, mtime=0) if path.suffix == ".gz" else contents)


def unpack(encoded, shape):
    runs = np.asarray(encoded, dtype=np.int64).reshape(-1, 2)
    assert np.all(runs[:, 1] > 0) and runs[:, 1].sum() == np.prod(shape)
    return np.repeat(runs[:, 0], runs[:, 1]).reshape(shape)


def report_table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run(out):
    data = out / "data"
    data.mkdir(parents=True, exist_ok=False)
    plan = json.loads((BUNDLE / "plan.json").read_bytes())
    versions = {name: importlib.metadata.version(name) for name in plan["versions"]}
    execution = {
        "execution_id": uuid4().hex, "id_kind": "Generated direct-execution ID", "server_job_id": None,
        "state": "RUNNING", "scheduled_at_kst": plan["scheduled_at_kst"], "started_at_utc": now(),
        "plan_sha256": sha(BUNDLE / "plan.json"), "runs": {},
        "versions": {**versions, "python": platform.python_version(), "platform": platform.platform()},
        "historical_results_reused": False,
    }
    dump(out / "execution.json", execution)
    checks = {}

    def check(name, value):
        checks[name] = "PASS" if bool(value) else "FAIL"
        if not value:
            raise AssertionError(name)

    try:
        check("pinned_versions", versions == plan["versions"])
        check("source_hashes", all(sha(BUNDLE / "source_snapshot" / f) == h
                                   for f, h in plan["source_sha256"].items()))
        cases = plan["cases"]
        a, b = cases["A"], cases["B"]
        frame_numbers = plan["stages"]
        fill_slot = frame_numbers["pre_fill"]
        reverted = deepcopy(b)
        reverted["steps"][fill_slot]["params"]["height"] = plan["values_nm"]["A"]
        check("one_changed_input", reverted == a and [a["steps"][fill_slot]["params"]["height"],
              b["steps"][fill_slot]["params"]["height"]] == [92, 84])
        domain = a["domain"]
        shape = tuple(domain[key] for key in ("nx", "ny", "nz"))
        dx = domain["dx"]
        check("domain_matches_plan", list(shape) == plan["numerics"]["shape"] and dx == plan["numerics"]["dx_nm"])
        x, y, z = [(np.arange(n) + 0.5 - offset) * dx
                   for n, offset in zip(shape, (shape[0] / 2, shape[1] / 2, 0))]
        m = plan["measurement"]
        gate_indices = [int(np.flatnonzero(x == center)[0]) for center in m["x_inside_centers_nm"]]
        anchor_indices = [int(np.flatnonzero(x == center)[0]) for center in m["x_outside_centers_nm"]]
        check("adjacent_x_centers", all(abs(x[g] - x[h]) == dx and (x[g] + x[h]) / 2 == face
                                        for g, h, face in zip(gate_indices, anchor_indices, m["xs_nm"])))
        y_indices = [(y > low) & (y < high) for low, high in m["y_ribbons_nm"]]
        z_indices = [(z >= low) & (z < high) for low, high in m["sheet_bands_nm"]]
        check("whole_voxel_bands", all(mask.sum() == 10 for mask in y_indices)
              and all(mask.sum() == 2 for mask in z_indices))

        prior_frames = {}
        added_masks = {}
        summaries = {}
        rows = []
        metrics = []
        for case, request in cases.items():
            check(f"{case}_input_file", json.loads((BUNDLE / "inputs" / f"{case}.json").read_bytes()) == request)
            state_dir = data / case
            state_dir.mkdir()
            started = now()
            result = simulate(request, directory=state_dir)
            finished = now()
            raw = data / f"{case}.json.gz"
            dump(raw, result)
            execution["runs"][case] = {
                "started_at_utc": started, "finished_at_utc": finished, "raw_sha256": sha(raw),
                "config_run_hash": result["run_hash"], "frames": len(result["frames"]),
            }
            check(f"{case}_deterministic", simulate(request) == result)
            check(f"{case}_input_echo", result["request"] == request)
            frames = {frame["index"]: frame for frame in result["frames"]}
            selected = {}
            for index, frame in frames.items():
                grid = unpack(frame["grid"], shape)
                counts = np.bincount(grid.ravel(), minlength=len(IDS))
                check(f"{case}_stage_{index}_grid_volume_finite",
                      len(counts) == len(IDS)
                      and all(counts[mid] * dx**3 == frame["volume_nm3"][name] for name, mid in IDS.items() if mid)
                      and np.isfinite(frame["doping_xz_cm3"]).all())
                for stage, stage_index in frame_numbers.items():
                    if stage_index == index:
                        selected[stage] = grid
                        metrics.append({"case": case, "stage": stage, "frame": index,
                                        "si_volume_nm3": int(counts[IDS["Si"]]) * dx**3,
                                        "sige_volume_nm3": int(counts[IDS["SiGe"]]) * dx**3})
            with np.load(state_dir / "final_state.npz", allow_pickle=False) as state:
                check(f"{case}_saved_state", np.array_equal(state["material"], grid)
                      and all(np.isfinite(state[key]).all() for key in state.files))
            before = selected["pre_fill"]
            after = selected["post_fill"]
            released = selected["post_release"]
            cap = request["steps"][fill_slot]["params"]["height"]
            old_mask = unpack(frames[fill_slot]["mask"], shape[:2]).astype(bool)
            added = (before == IDS["Void"]) & (after == IDS["Si"])
            predicted = (before == IDS["Void"]) & old_mask[:, :, None] & (z[None, None, :] < cap)
            check(f"{case}_fill_cells_match_independent_cap_mask", np.array_equal(predicted, added)
                  and np.array_equal(after, np.where(predicted, IDS["Si"], before)))
            removed = released != after
            check(f"{case}_release_removes_only_target", removed.any() and np.all(after[removed] == IDS["SiGe"])
                  and np.all(released[removed] == IDS["Void"]))
            prior_frames[case] = [frame for frame in result["frames"] if frame["index"] <= fill_slot]
            added_masks[case] = added
            coverage = {}
            for stage in ("post_fill", "post_release"):
                current = selected[stage] == IDS["Si"]
                coverage[stage] = [0, 0, 0]
                for face, gate, anchor in zip(m["xs_nm"], gate_indices, anchor_indices):
                    channel_present = (before[gate] == IDS["Si"]) & current[gate]
                    anchor_present = added[anchor] & current[anchor]
                    for lane, ym in enumerate(y_indices, 1):
                        for sheet, zm in enumerate(z_indices, 1):
                            region = ym[:, None] & zm[None, :]
                            channel_count = int(np.count_nonzero(channel_present & region))
                            contact_count = int(np.count_nonzero(channel_present & anchor_present & region))
                            check(f"{case}_{stage}_{face}_{lane}_{sheet}_area_bound",
                                  0 <= contact_count <= channel_count <= int(region.sum()))
                            coverage[stage][sheet-1] += contact_count * dx**2
                            rows.append({"case":case,"stage":stage,"x_interface_nm":face,"ribbon":lane,"sheet":sheet,
                                         "sheet_z_low_nm":m["sheet_bands_nm"][sheet-1][0],
                                         "sheet_z_high_nm":m["sheet_bands_nm"][sheet-1][1],
                                         "channel_faces":channel_count,"contact_faces":contact_count,
                                         "contact_area_nm2":contact_count*dx**2})
            check(f"{case}_release_preserves_measured_si_contact", coverage["post_fill"] == coverage["post_release"])
            summaries[case] = {"fill_top_z_nm":cap,"new_anchor_si_volume_nm3":int(added.sum())*dx**3,
                               "residual_sige_volume_nm3":int(np.count_nonzero(released==IDS["SiGe"]))*dx**3,
                               "post_release_contact_area_by_sheet_nm2":coverage["post_release"]}
        check("same_pre_fill_frames", prior_frames["A"] == prior_frames["B"])
        delta = added_masks["A"] & ~added_masks["B"]
        check("nested_fill_and_expected_z_band", delta.any()
              and not np.any(added_masks["B"] & ~added_masks["A"])
              and np.all((z[np.where(delta)[2]] >= 84) & (z[np.where(delta)[2]] < 92)))
        summaries["measurement"] = m
        report_table(data / "interface_faces.csv", rows)
        report_table(data / "stage_metrics.csv", metrics)
        dump(data / "summary.json", summaries)
        checks.update(physical_calibration="NOT_RUN", mesh_convergence="NOT_RUN",
                      electrical_contact_resistance="NOT_MODELED", stress="NOT_MODELED")
        dump(data / "validation.json", checks)
        execution.update(state="COMPLETE", finished_at_utc=now())
        dump(out / "execution.json", execution)
        print(json.dumps({"cases":summaries,"checks_passed":sum(value=="PASS" for value in checks.values())},indent=2))
    except Exception as exc:
        execution.update(state="FAILED", finished_at_utc=now(), error=f"{type(exc).__name__}: {exc}")
        dump(data / "validation.json", checks)
        dump(out / "execution.json", execution)
        raise


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=BUNDLE)
    run(cli.parse_args().out.resolve())

