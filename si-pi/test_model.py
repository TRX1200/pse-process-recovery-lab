"""Analytic limits, nodal cross-checks, and time-domain conventions."""
import unittest

import numpy as np

from model import CapacitorBranch, Line, channel_response, eye_metrics, fft_response, pdn_impedance


class ChannelTests(unittest.TestCase):
    def test_matched_lossless_line_is_analytic_delay(self):
        freq = np.r_[0, np.geomspace(1e5, 2e10, 50)]
        segments = [Line(.024, 50, 1.6e8), Line(.008, 50, 1.6e8)]
        s11, s21, voltage = channel_response(freq, segments, 50, 50)
        delay = np.exp(-2j*np.pi*freq*200e-12)
        np.testing.assert_allclose(s11, 0, atol=1e-14)
        np.testing.assert_allclose(s21, delay, atol=1e-14)
        np.testing.assert_allclose(voltage, .5*delay, atol=1e-14)

    def test_dc_loss_is_the_series_voltage_divider(self):
        line = Line(.024, 50, 1.6e8, 350)
        _, _, voltage = channel_response([0], [line], 50, 65)
        self.assertAlmostEqual(voltage[0].real, 65/(50+350*.024+65), places=13)
        self.assertEqual(voltage[0].imag, 0)

    def test_lossy_network_is_reciprocal_and_passive(self):
        frequency = np.linspace(0, 20e9, 301)
        lines = [Line(.024, 50, 1.6e8, 350), Line(.008, 65, 1.6e8)]
        a, b, _ = channel_response(frequency, lines, 50, 65)
        _, reverse, _ = channel_response(frequency, lines[::-1], 50, 65)
        np.testing.assert_allclose(b, reverse, atol=1e-14)
        self.assertTrue(np.all(np.abs(a)**2+np.abs(b)**2 < 1))

    def test_zero_length_and_invalid_channel(self):
        a, b, h = channel_response([0, 1e9], [Line(0, 50, 1.6e8)], 50, 50)
        np.testing.assert_equal(a, 0)
        np.testing.assert_equal(b, 1)
        np.testing.assert_equal(h, .5)
        with self.assertRaises(ValueError):
            Line(1, 0, 1.6e8)
        with self.assertRaises(ValueError):
            channel_response([float("nan")], [], 50, 50)


class PowerTests(unittest.TestCase):
    def setUp(self):
        self.supply = (.025, .8e-9)
        self.link = (.012, .55e-9)
        self.board = CapacitorBranch(100e-9, .018, .35e-9)
        self.die = CapacitorBranch(30e-9, .012, .08e-9)

    def test_dc_ports_and_reciprocity(self):
        impedance, = pdn_impedance([0], self.supply, self.link, self.board, self.die)
        np.testing.assert_allclose(impedance, [[.025, .025], [.025, .037]], atol=1e-14)

    def test_frequency_result_matches_direct_nodal_injections(self):
        for f in (1e6, 35e6, 490e6):
            jw = 2j*np.pi*f
            board_z = .018 + jw*.35e-9 + 1/(jw*100e-9)
            die_z = .012 + jw*.08e-9 + 1/(jw*30e-9)
            source_z = .025 + jw*.8e-9
            link = 1/(.012 + jw*.55e-9)
            matrix = np.array([[1/source_z + 1/board_z + link, -link],
                               [-link, 1/die_z + link]])
            expected = np.linalg.solve(matrix, np.eye(2))
            calculated, = pdn_impedance([f], self.supply, self.link, self.board, self.die)
            np.testing.assert_allclose(calculated, expected, rtol=1e-12, atol=1e-14)

    def test_positive_real_and_reject_zero_esr(self):
        z = pdn_impedance(np.r_[0, np.geomspace(1e5, 3e9, 300)], self.supply, self.link, self.board, self.die)
        np.testing.assert_allclose(z, z.swapaxes(1, 2))
        floor = np.min(np.linalg.eigvalsh((z+z.conj().swapaxes(1, 2))*.5))
        self.assertGreaterEqual(floor, -1e-12)
        with self.assertRaises(ValueError):
            CapacitorBranch(1e-9, 0, 1e-10)


class WaveformTests(unittest.TestCase):
    def test_fft_handles_analytic_delay_and_two_output_ports(self):
        x = np.zeros(128)
        x[10:20] = 1
        known = np.roll(x, 7)
        delay = fft_response(x, 0.1, 256, lambda f: np.exp(-2j*np.pi*f*.7))
        np.testing.assert_allclose(delay, known, atol=1e-14)
        terminal_v = fft_response(x, 0.1, 256, lambda f: np.tile([-.025, -.037], (f.size, 1)))
        np.testing.assert_allclose(terminal_v, -x[:, None]*[.025, .037], atol=1e-14)
        with self.assertRaises(ValueError):
            fft_response(x, 0.1, 32, lambda f: f)

    def test_eye_uses_finite_pattern_and_fixed_strobe(self):
        traces = [[0.9, 0.4, 0.8], [0.05, 0.2, 0.1], [0.8, 0.9, 0.9]]
        metrics = eye_metrics(traces, [1, 0, 1], [0, .5, 1], .5)
        self.assertAlmostEqual(metrics["eye_height_v"], .2)
        self.assertAlmostEqual(metrics["worst_threshold_margin_v"], -.1)
        self.assertEqual(metrics["bit_errors"], 1)
        with self.assertRaises(ValueError):
            eye_metrics([[.1], [.3]], [0, 0], [.5], .5)


if __name__ == "__main__":
    unittest.main()
