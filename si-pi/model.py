"""Synthetic single-ended interconnect and linear two-node power network.

Time inputs use seconds and the phasor convention is exp(+j*omega*t).
Voltage and current transfer functions use engineering units, not power waves.
"""
from dataclasses import dataclass
import math

import numpy as np


def frequency_axis(values):
    array = np.asarray(values, dtype=float)
    if array.ndim != 1 or not array.size or np.any(~np.isfinite(array)) or np.any(array < 0):
        raise ValueError("Expected a nonempty 1D frequency axis in Hz, including optional DC")
    return array


def require_values(*values, zero_ok=False):
    if any(not math.isfinite(value) or (value < 0 if zero_ok else value <= 0) for value in values):
        raise ValueError("Expected finite nonnegative values" if zero_ok else "Expected finite positive values")


@dataclass(frozen=True)
class Line:
    length_m: float
    z0_ohm: float
    velocity_m_s: float
    resistance_ohm_m: float = 0.0

    def __post_init__(self):
        require_values(self.z0_ohm, self.velocity_m_s)
        require_values(self.length_m, self.resistance_ohm_m, zero_ok=True)

    def abcd(self, frequency_hz):
        jw = 2j * np.pi * frequency_axis(frequency_hz)
        series = self.resistance_ohm_m + jw * self.z0_ohm / self.velocity_m_s
        shunt = jw / (self.z0_ohm * self.velocity_m_s)
        electrical_length = np.sqrt(series * shunt) * self.length_m
        # sinh(gamma*l)/(gamma*l) tends to 1, including a purely resistive DC segment.
        sinc = np.ones_like(electrical_length)
        nonzero = electrical_length != 0
        sinc[nonzero] = np.sinh(electrical_length[nonzero]) / electrical_length[nonzero]
        diagonal = np.cosh(electrical_length)
        transfer = np.empty((jw.size, 2, 2), dtype=complex)
        transfer[:, 0, 0] = transfer[:, 1, 1] = diagonal
        transfer[:, 0, 1] = self.length_m * series * sinc
        transfer[:, 1, 0] = self.length_m * shunt * sinc
        return transfer


def channel_response(frequency_hz, lines, source_ohm, load_ohm, reference_ohm=50.0):
    """Return equal-reference S11/S21 and actual loaded Vrx/VThevenin."""
    require_values(source_ohm, load_ohm, reference_ohm)
    frequency_hz = frequency_axis(frequency_hz)
    chain = np.broadcast_to(np.eye(2), (frequency_hz.size, 2, 2))
    for line in lines:
        chain = chain @ line.abcd(frequency_hz)
    a, b = chain[:, 0, 0], chain[:, 0, 1]
    c, d = chain[:, 1, 0], chain[:, 1, 1]
    denom = a + b / reference_ohm + c * reference_ohm + d
    return (
        (a + b / reference_ohm - c * reference_ohm - d) / denom,
        2 / denom,
        1 / (a + b / load_ohm + source_ohm * (c + d / load_ohm)),
    )


@dataclass(frozen=True)
class CapacitorBranch:
    capacitance_f: float
    esr_ohm: float
    esl_h: float

    def __post_init__(self):
        require_values(self.capacitance_f, self.esr_ohm)
        require_values(self.esl_h, zero_ok=True)

    def admittance(self, jw):
        # This polynomial form gives exactly zero at DC without division by zero.
        return jw * self.capacitance_f / (
            1 + jw * self.capacitance_f * (self.esr_ohm + jw * self.esl_h)
        )


def pdn_impedance(frequency_hz, supply_rl, link_rl, board_cap, die_cap):
    """2x2 board/die Z matrix. Current is positive when injected into a port."""
    supply_r, supply_l = supply_rl
    link_r, link_l = link_rl
    require_values(supply_r, link_r)
    require_values(supply_l, link_l, zero_ok=True)
    jw = 2j * np.pi * frequency_axis(frequency_hz)
    supply = 1 / (supply_r + jw * supply_l)
    link = 1 / (link_r + jw * link_l)
    y_board = supply + board_cap.admittance(jw) + link
    y_die = die_cap.admittance(jw) + link
    result = np.empty((jw.size, 2, 2), dtype=complex)
    result[:, 0, 0], result[:, 1, 1] = y_die, y_board
    result[:, 0, 1] = result[:, 1, 0] = link
    return result / (y_board * y_die - link**2)[:, None, None]


def fft_response(signal, dt_s, nfft, transfer):
    """Evaluate a real-signal transfer on the positive FFT frequency grid."""
    require_values(dt_s)
    signal = np.asarray(signal, dtype=float)
    if signal.ndim != 1 or not signal.size or np.any(~np.isfinite(signal)):
        raise ValueError("Expected a nonempty finite real signal")
    if type(nfft) is not int or nfft < signal.size:
        raise ValueError("FFT length must be an integer at least as large as the signal")
    response = np.asarray(transfer(np.fft.rfftfreq(nfft, dt_s)))
    spectrum = np.fft.rfft(signal, n=nfft)
    if not response.ndim or response.shape[0] != spectrum.size or np.any(~np.isfinite(response)):
        raise ValueError("Expected a finite response on the matching frequency grid")
    scale_shape = (-1,) + (1,) * (response.ndim - 1)
    return np.fft.irfft(spectrum.reshape(scale_shape) * response, n=nfft, axis=0)[:signal.size]


def eye_metrics(traces, expected_bits, phase_ui, threshold_v):
    """Report central eye height and finite-pattern decision margin at 0.5 UI."""
    traces = np.asarray(traces)
    expected_bits = np.asarray(expected_bits)
    phase_ui = np.asarray(phase_ui)
    if (expected_bits.ndim != 1 or phase_ui.ndim != 1 or traces.ndim != 2
            or traces.shape != (expected_bits.size, phase_ui.size)):
        raise ValueError("Trace, bit and phase dimensions disagree")
    if (not np.all(np.isfinite(traces)) or not np.all(np.isfinite(phase_ui))
            or not math.isfinite(threshold_v) or set(expected_bits.tolist()) != {0, 1}):
        raise ValueError("Eye needs finite voltage, phase and threshold, and both bit levels")
    sample_index, = np.flatnonzero(np.isclose(phase_ui, 0.5, atol=1e-12, rtol=0))
    samples = traces[:, sample_index]
    high = float(samples[expected_bits == 1].min())
    low = float(samples[expected_bits == 0].max())
    return {
        "eye_height_v": high - low,
        "worst_threshold_margin_v": min(high - threshold_v, threshold_v - low),
        "bit_errors": int(np.count_nonzero((samples >= threshold_v) != expected_bits)),
        "bits_scored": expected_bits.size,
    }
