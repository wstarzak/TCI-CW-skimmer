import unittest

import numpy as np

from cwdecoder.console import render
from cwdecoder.cw import CWMonitor
from cwdecoder.model import Band, IQBlock
from cwdecoder.spectrum import Spectrum


class MonitorTests(unittest.TestCase):
    def test_tone_position_across_packets_and_refresh_reset(self):
        spectrum = Spectrum(1024)
        for offset in (-256, 0, 256):
            tone = np.exp(2j * np.pi * offset * np.arange(1024) / 1024).astype(np.complex64)
            self.assertFalse(spectrum.push(tone[:200]))
            self.assertTrue(spectrum.push(tone[200:]))
            levels = spectrum.read(75)
            self.assertEqual(levels.argmax(), (512 + offset) * 75 // 1024)
            self.assertAlmostEqual(levels.max(), 0, places=4)
            self.assertTrue((spectrum.read(75) < -100).all())

    def test_manual_markers_and_half_open_span(self):
        band = Band(7_030_000, 48_000)
        block = IQBlock(band, np.ones(4096, dtype=np.complex64))
        self.assertEqual(CWMonitor(set()).process(block), {})
        monitor = CWMonitor({band.high_hz, band.center_hz, band.low_hz})
        rows = monitor.process(block)
        self.assertEqual(rows, {band.low_hz: "", band.center_hz: ""})
        screen = render("TEST", band, np.zeros(74), rows, 24).plain
        self.assertIn("7,030,000    --", screen)
        self.assertEqual(screen.count("^"), 2)

    def test_shared_column_preserves_both_transcripts(self):
        band = Band(7_030_000, 48_000)
        rows = {7_030_000: "FIRST", 7_030_010: "SECOND"}
        screen = render("TEST", band, np.zeros(74), rows, 24).plain
        self.assertIn("*", screen)
        self.assertIn("7,030,000    FIRST", screen)
        self.assertIn("7,030,010    SECOND", screen)

    def test_quiet_iq_spectrum_has_visible_peak(self):
        band = Band(7_030_000, 48_000)
        levels = np.full(74, -137.0)
        levels[37] = -112.0
        screen = render("TEST", band, levels, {}, 24).plain
        self.assertTrue(any(line.count("#") == 1 for line in screen.splitlines()))
