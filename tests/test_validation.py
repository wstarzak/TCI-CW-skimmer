import unittest
from itertools import islice

import numpy as np

from cwdecoder import demo
from cwdecoder.cw import CWMonitor
from cwdecoder.model import IQBlock
from cwdecoder.validation import KeyingHistory


HZ = demo.CENTER + 1500


def pulses(rate=2, seconds=9, stations=()):
    """The same smooth, periodic carrier that previously produced E T T T."""
    source = demo.generate(48000, stations, size=3072)
    for i, block in enumerate(islice(source, int(seconds / 0.064))):
        t = (np.arange(3072) + i * 3072) / 48000
        envelope = np.maximum(0, np.cos(2 * np.pi * rate * t)) ** 2
        iq = 0.025 * envelope * np.exp(2j * np.pi * 1500 * t)
        yield IQBlock(block.band, block.samples + iq.astype(np.complex64))


class ValidationTests(unittest.TestCase):
    def test_equal_periods_and_unreasonable_marks(self):
        history = KeyingHistory()
        for i in range(7):
            history.record(500 * i, 150)
        self.assertTrue(history.periodic())
        self.assertTrue(history.interference("E T T T T T T", 93))
        self.assertFalse(history.plausible(50, "CQ", 93))

        uneven = KeyingHistory()
        for start, duration in [(0, 40), (80, 120), (240, 200), (480, 240)]:
            uneven.record(start, duration)
        self.assertFalse(uneven.plausible(40, "CQ", 90))

    def test_no_periodic_signal_ever_reaches_public_output(self):
        for rate in (2, 3, 4, 5):
            with self.subTest(rate=rate):
                monitor = CWMonitor(set())
                for block in pulses(rate):
                    self.assertFalse(monitor.process(block))
                    self.assertFalse(monitor.tracks)
                    self.assertFalse(monitor.bandmap)

    def test_mixed_single_element_characters_without_fixed_period(self):
        monitor = CWMonitor(set())
        source = demo.generate(48000, [(1500, 30, "TET T T T T", 0.04)])
        for block in islice(source, 120):
            self.assertFalse(monitor.process(block))

    def test_wait_preserves_opening_and_withholds_bandmap(self):
        monitor = CWMonitor(set())
        source = demo.generate(48000, [(1500, 40, "K1A CQ TEST", 0.06)], size=3072)
        for block in islice(source, 31):
            self.assertFalse(monitor.process(block))
            self.assertFalse(monitor.bandmap)
        self.assertEqual(monitor.checking, 1)
        for block in islice(source, 16):
            monitor.process(block)
        self.assertEqual(monitor.checking, 0)
        self.assertTrue(monitor.tracks[1].text.startswith("K1A CQ"))
        self.assertIn("K1A", monitor.bandmap)

    def test_full_slot_available_for_weaker_station(self):
        monitor = CWMonitor(set(), limit=1)
        for block in pulses(stations=[(5200, 32, "CQ TEST SP5ABC", 0.005)]):
            monitor.process(block)
        self.assertEqual(len(monitor.tracks), 1)
        self.assertIn("SP5ABC", monitor.tracks[1].text)

    def test_continuous_validation_and_pinning(self):
        auto = CWMonitor(set())
        pinned = CWMonitor({HZ}, auto=False)
        source = demo.generate(48000, [(1500, 30, "CQ TEST SP5ABC", 0.04)])
        for block in islice(source, 65):
            auto.process(block)
            pinned.process(block)
        self.assertIn("CQ TEST", auto.tracks[1].text)
        for block in pulses():
            auto.process(block)
            pinned.process(block)
        self.assertFalse(auto.tracks)
        self.assertTrue(pinned.tracks[1].pinned)
        self.assertIn("CQ TEST", pinned.tracks[1].text)

    def test_manual_pin_during_validation_respects_limit(self):
        monitor = CWMonitor(set(), limit=1)
        stream = demo.generate(48000)
        for block in islice(stream, 14):
            monitor.process(block)
        self.assertGreater(monitor.checking, 1)
        pin = monitor.open(demo.CENTER + 6000)
        self.assertTrue(pin.pinned)
        self.assertEqual(monitor.checking, 0)
        for block in islice(stream, 90):
            monitor.process(block)
        self.assertEqual(list(monitor.tracks.values()), [pin])
        self.assertTrue(pin.text.startswith("DL1XYZ"))

    def test_slow_and_repetitive_contest_messages_pass(self):
        stations = [(1400, 10, "CQ TEST", 0.05), (4200, 32, "TEST TEST", 0.05),
                    (7500, 36, "5NN 599 001", 0.05), (9000, 24, "TU", 0.05)]
        monitor = CWMonitor(set())
        for block in islice(demo.generate(48000, stations), 130):
            monitor.process(block)
        self.assertEqual(len(monitor.tracks), len(stations))
        tracks = sorted(monitor.tracks.values(), key=lambda t: t.hz)
        for track, station in zip(tracks, stations):
            self.assertTrue(track.text.startswith(station[2]), track.text)
