"""Run the frozen synthetic SI/PI matrix and export raw arrays and comparisons."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import platform
import re

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from model import CapacitorBranch, Line, channel_response, eye_metrics, fft_response, pdn_impedance, require_values

BASE = Path(__file__).resolve().parent
COLORS = ("#0072B2", "#B74600", "#157C73", "#7950A2")
STYLES = ("-", "--", "-.", ":")


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def labels(cases):
    names = [case["id"] for case in cases]
    if not names or len(names) != len(set(names)) or any(not re.fullmatch(r"[a-z][a-z0-9_]*", key) for key in names):
        raise ValueError("Case IDs must be unique, lowercase identifiers")
    return names


def check_all(condition, description):
    if not condition:
        raise RuntimeError(description)


def run_si(cfg, destination):
    rate = cfg["rate_gbps"] * 1e9
    sps = cfg["samples_per_ui"]
    count = cfg["bit_count"]
    pre_ui, post_ui, trim = 24, 32, 16
    require_values(rate, cfg["tx_rise_ps_10_90"], cfg["source_high_v"])
    if type(sps) is not int or sps < 2 or sps % 2 or type(count) is not int or count < 2*trim+2:
        raise ValueError("SI needs an even grid with at least two samples/UI and two scored bits")
    ui = 1 / rate
    dt = ui / sps
    bits = np.random.default_rng(cfg["seed"]).integers(0, 2, count)
    source = cfg["source_high_v"] * np.repeat(np.pad(bits, (pre_ui, post_ui)), sps)
    times = np.arange(source.size) * dt
    nfft = 1 << (2 * source.size - 1).bit_length()
    tau = cfg["tx_rise_ps_10_90"] * 1e-12 / math.log(9)
    freq = np.linspace(0.1e9, 20e9, 801)
    nyquist = rate / 2
    phase = np.arange(-sps // 2, 3 * sps // 2 + 1) / sps
    selected = np.arange(trim, count - trim)
    rows, waveforms = [], {}
    names = labels(cfg["cases"])
    for name, case in zip(names, cfg["cases"], strict=True):
        lines = (
            Line(**cfg["board"], resistance_ohm_m=case["board_r_ohm_m"]),
            Line(**cfg["package"], z0_ohm=case["package_z0_ohm"]),
        )

        def channel(frequency):
            return channel_response(frequency, lines, cfg["source_ohm"], case["load_ohm"], cfg["reference_ohm"])

        def transfer(frequency):
            driver = 1 / (1 + 2j * np.pi * frequency * tau)
            return channel(frequency)[2] * driver

        s11, s21, h_loaded = channel(freq)
        voltage = fft_response(source, dt, nfft, transfer)
        reference_voltage = fft_response(source, dt, nfft * 2, transfer)
        alignment_s = sum(line.length_m / line.velocity_m_s for line in lines)
        eye_times = (selected[:, None] + pre_ui + phase[None, :]) * ui + alignment_s
        check_all(eye_times.min() >= times[0] and eye_times.max() <= times[-1],
                  f"{name}: aligned eye window falls outside the record")
        eye = np.interp(eye_times, times, voltage)
        metrics = eye_metrics(eye, bits[selected], phase, cfg["threshold_v"])
        s11_n, s21_n, _ = channel([nyquist])
        power = np.abs(s11)**2 + np.abs(s21)**2
        padding_error = float(np.max(np.abs(voltage - reference_voltage)))
        check_all(np.max(power) <= 1 + 1e-12, f"{name}: channel passivity failed")
        check_all(padding_error < 1e-3, f"{name}: SI FFT record does not meet the 1 mV padding check")
        rows.append({
            **case, **metrics, "alignment_ps": alignment_s * 1e12,
            "nyquist_ghz": nyquist / 1e9,
            "s11_magnitude_at_nyquist": abs(s11_n[0]),
            "insertion_loss_db_at_nyquist": -20 * np.log10(abs(s21_n[0])),
            "peak_scattering_power_fraction": float(np.max(power)),
            "padding_max_difference_v": padding_error,
        })
        np.savez_compressed(
            destination / f"{name}.npz", frequency_hz=freq, s11=s11, s21=s21,
            loaded_v_ratio=h_loaded,
            time_s=times, source_unshaped_thevenin_v=source, receiver_v=voltage,
            phase_ui=phase, eye_v=eye, bit_indices=selected, scored_bits=bits[selected],
            source_bits=bits,
        )
        waveforms[name] = (s11, s21, eye)

    with plt.rc_context({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False}):
        fig, axes = plt.subplots(1, 2, figsize=(11, 4.6), layout="constrained")
        for index, name in enumerate(names):
            s11, s21, _ = waveforms[name]
            style = dict(color=COLORS[index % 4], ls=STYLES[index % 4], label=name, lw=1.6)
            axes[0].plot(freq / 1e9, 20 * np.log10(np.maximum(np.abs(s11), 1e-6)), **style)
            axes[1].plot(freq / 1e9, -20 * np.log10(np.abs(s21)), **style)
        axes[0].set(ylabel="S11 magnitude (dB)", title="Input reflection · displayed floor −120 dB")
        axes[1].set(ylabel="Insertion loss (dB)", title=f"S21 with {cfg['reference_ohm']:g} Ω S-parameter reference")
        for ax in axes:
            ax.set(xlabel="Frequency (GHz)")
            ax.axvline(nyquist / 1e9, color="#596677", ls=":", lw=1)
            ax.grid(alpha=.22)
        axes[1].legend(fontsize=8)
        fig.suptitle("Synthetic SI channel · frequency response")
        fig.savefig(destination / "frequency_response.png", dpi=150)
        plt.close(fig)

        columns = min(2, len(names))
        nrows = math.ceil(len(names) / columns)
        fig, axes = plt.subplots(nrows, columns, figsize=(11, 3.5*nrows), sharex=True, sharey=True,
                                 squeeze=False, layout="constrained")
        limits = min(float(waveforms[x][2].min()) for x in names), max(float(waveforms[x][2].max()) for x in names)
        for index, (name, row) in enumerate(zip(names, rows, strict=True)):
            ax = axes.flat[index]
            eye = waveforms[name][2]
            ax.plot(phase, eye.T, color=COLORS[index % 4], alpha=.13, lw=.65)
            ax.axvline(.5, color="#374151", ls=":", lw=1)
            ax.axhline(cfg["threshold_v"], color="#374151", ls="--", lw=1)
            ax.set(xlabel="Aligned time (UI)", ylabel="Receiver voltage (V)",
                   ylim=(limits[0]-.03, limits[1]+.03),
                   title=f"{name} · eye height {row['eye_height_v']:.3f} V")
        for index in range(len(names), axes.size):
            axes.flat[index].set_visible(False)
        fig.suptitle(f"Synthetic receiver eyes · {cfg['rate_gbps']:g} Gb/s, seed {cfg['seed']}, fixed 0.5 UI")
        fig.savefig(destination / "eye_comparison.png", dpi=150)
        plt.close(fig)
    return rows, {"dt_s": dt, "nfft": nfft, "seed": cfg["seed"], "fft_padding_check_v": 1e-3}


def load_pulse(time_ns, pulse):
    start, rise, hold, fall = [pulse[key] for key in ("start_ns", "rise_ns", "hold_ns", "fall_ns")]
    amplitude = pulse["amplitude_a"]
    require_values(rise, fall, amplitude)
    require_values(hold, start, zero_ok=True)
    if start + rise + hold + fall > time_ns[-1]:
        raise ValueError("The full PI pulse must fit inside the record")
    up = np.clip((time_ns - start) / rise, 0, 1)
    down = np.clip((time_ns - start - rise - hold) / fall, 0, 1)
    return amplitude * (np.cos(np.pi * down) - np.cos(np.pi * up)) / 2


def run_pi(cfg, destination):
    low, high = cfg["sweep_band_hz"]
    band_low, band_high = cfg["assessment_band_hz"]
    dt = cfg["dt_ps"] * 1e-12
    count = cfg["record_samples"]
    require_values(dt, cfg["target_ohm"])
    if (not 0 < low <= band_low < band_high <= high or type(count) is not int or count < 4
            or type(cfg["sweep_points"]) is not int or cfg["sweep_points"] < 2):
        raise ValueError("Invalid PI sweep, assessment band, target or time grid")
    if high >= 0.5 / dt:
        raise ValueError("Frequency sweep exceeds the transient Nyquist limit")
    frequencies = np.unique(np.r_[np.geomspace(low, high, cfg["sweep_points"]), band_low, band_high])
    within = (frequencies >= band_low) & (frequencies <= band_high)
    times = np.arange(count) * dt
    time_ns = times * 1e9
    pulse = cfg["pulse"]
    current = load_pulse(time_ns, pulse)
    check_all(np.any(current > 0), "The PI time grid does not sample the pulse")
    nfft = 1 << (2 * count - 1).bit_length()
    board = CapacitorBranch(**cfg["board_cap"])
    rows, traces = [], {}
    names = labels(cfg["cases"])
    for name, case in zip(names, cfg["cases"], strict=True):
        die = CapacitorBranch(case["die_cap_nf"] * 1e-9, case["die_esr_ohm"], cfg["die_cap_esl_h"])

        def network(freq):
            return pdn_impedance(freq, cfg["supply_rl"], cfg["link_rl"], board, die)

        def negative_die_current_to_voltage(freq):
            return -network(freq)[:, :, 1]

        z = network(frequencies)
        voltage = fft_response(current, dt, nfft, negative_die_current_to_voltage)
        longer = fft_response(current, dt, nfft*2, negative_die_current_to_voltage)
        abs_z = np.abs(z[within, 1, 1])
        peak = int(np.argmax(abs_z))
        sag = -voltage[:, 1]
        padding_error = float(np.max(np.abs(voltage - longer)))
        pre_event_error = float(np.max(np.abs(voltage[time_ns < pulse["start_ns"] - 2]))) if pulse["start_ns"] > 2 else None
        passive_part = (z + z.conj().swapaxes(1, 2)) / 2
        eigen_floor = float(np.min(np.linalg.eigvalsh(passive_part)))
        check_all(eigen_floor >= -1e-12, f"{name}: PDN impedance passivity failed")
        check_all(padding_error < 1e-4, f"{name}: PI FFT record does not meet the 0.1 mV padding check")
        rows.append({
            **case, "max_die_impedance_ohm": abs_z[peak],
            "max_impedance_frequency_mhz": frequencies[within][peak] / 1e6,
            "sampled_target_pass": bool(np.all(abs_z <= cfg["target_ohm"])),
            "max_die_droop_mv": float(np.max(sag))*1e3,
            "die_droop_time_ns": time_ns[np.argmax(sag)],
            "max_board_droop_mv": float(np.max(-voltage[:, 0]))*1e3,
            "padding_max_difference_v": padding_error,
            "max_pre_event_artifact_v": pre_event_error,
            "min_passivity_eigenvalue_ohm": eigen_floor,
        })
        np.savez_compressed(destination / f"{name}.npz", frequency_hz=frequencies, z_ohm=z,
                            time_s=times, sink_current_a=current, delta_voltage_v=voltage)
        traces[name] = (z, voltage)

    with plt.rc_context({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False}):
        fig, axes = plt.subplots(1, 2, figsize=(11, 4.6), layout="constrained")
        for index, name in enumerate(names):
            z, _ = traces[name]
            style = dict(color=COLORS[index % 4], ls=STYLES[index % 4], lw=1.6, label=name)
            axes[0].loglog(frequencies / 1e6, np.abs(z[:, 1, 1]), **style)
            axes[1].loglog(frequencies / 1e6, np.abs(z[:, 0, 1]), **style)
        axes[0].set(title="Die driving-point impedance", ylabel="|Zdie,die| (Ω)")
        axes[0].plot(np.array([band_low, band_high])/1e6, [cfg["target_ohm"]]*2, color="#334155",
                     ls=":", alpha=.7, label=f"{cfg['target_ohm']:g} Ω band target")
        axes[1].set(title="Transfer impedance to board", ylabel="|Zboard,die| (Ω)")
        for ax in axes:
            ax.set(xlabel="Frequency (MHz)")
            ax.grid(alpha=.25, which="both")
        axes[0].legend(fontsize=8)
        fig.suptitle("Synthetic PI network · complex impedances shown as magnitudes")
        fig.savefig(destination / "pdn_impedance.png", dpi=150)
        plt.close(fig)

        stop = pulse["start_ns"] + pulse["rise_ns"] + pulse["hold_ns"] + pulse["fall_ns"] + 85
        mask = (time_ns >= max(0, pulse["start_ns"]-10)) & (time_ns <= stop)
        fig, axes = plt.subplots(3, 1, figsize=(10, 7.3), sharex=True, layout="constrained",
                                 height_ratios=(.55, 1, 1))
        axes[0].plot(time_ns[mask], current[mask], color="#334155", lw=1.6)
        axes[0].set(ylabel="Sink (A)", title="Common die load pulse")
        for index, name in enumerate(names):
            _, voltage = traces[name]
            for node, ax in [(1, axes[1]), (0, axes[2])]:
                ax.plot(time_ns[mask], 1e3*voltage[mask, node], color=COLORS[index % 4],
                        ls=STYLES[index % 4], label=name, lw=1.5)
        axes[1].set(ylabel="Die ΔV (mV)")
        axes[1].legend(ncol=2, fontsize=8)
        axes[2].set(xlabel="Time (ns)", ylabel="Board ΔV (mV)")
        for ax in axes:
            ax.grid(alpha=.22)
        fig.suptitle("Synthetic PI network · response to a die current pulse")
        fig.savefig(destination / "load_transient.png", dpi=150)
        plt.close(fig)
    return rows, {"dt_s": dt, "nfft": nfft, "fft_padding_check_v": 1e-4,
                  "assessment_band_hz": [band_low, band_high], "target_ohm": cfg["target_ohm"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=BASE / "cases.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", choices=("si", "pi", "both"), default="both")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=False)
    write_json(args.out / "inputs.json", config)
    manifest = {
        "classification": "Synthetic educational simulation",
        "runtime": {"python": platform.python_version(), "numpy": np.__version__, "matplotlib": matplotlib.__version__},
        "source_sha256": {name: hashlib.sha256((BASE/name).read_bytes()).hexdigest()
                          for name in ("model.py", "run_study.py")},
        "metrics": {},
    }
    methods = {"si": run_si, "pi": run_pi}
    requested = methods if args.mode == "both" else (args.mode,)
    for mode in requested:
        destination = args.out / mode
        destination.mkdir()
        rows, numerics = methods[mode](config[mode], destination)
        write_csv(destination / "summary.csv", rows)
        manifest["metrics"][mode] = {"cases": rows, "numerics": numerics}
    manifest["artifacts_sha256"] = {
        path.relative_to(args.out).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(args.out.rglob("*")) if path.is_file()
    }
    write_json(args.out / "manifest.json", manifest)


if __name__ == "__main__":
    main()
