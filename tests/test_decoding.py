import unittest
from itertools import islice

import numpy as np

from cwdecoder import demo
from cwdecoder.cw import CWMonitor
from cwdecoder.model import Band, IQBlock
from cwdecoder.morse import CWDecoder


def play(monitor, stations=demo.STATIONS, seconds=12, rate=48000, size=4096):
    for block in islice(demo.generate(rate, stations, size=size), round(seconds * rate / size)):
        monitor.process(block)


class DecodingTests(unittest.TestCase):
    def test_known_morse_sequence_without_demo_encoder(self):
        # SOS, 30 WPM. Durations are expressed in dots.
        decoder = CWDecoder()
        durations = [1, 1, 1, 1, 1, 3, 3, 1, 3, 1, 3, 3, 1, 1, 1, 1, 1, 7]
        for index, dots in enumerate(durations):
            decoder.feed(np.full(dots * 10, 0.1 if index % 2 == 0 else 0.0), 0.001)
        self.assertEqual(decoder.text, "SOS")
        self.assertAlmostEqual(decoder.wpm, 30, delta=2)

    def test_simultaneous_auto_and_pinned_with_non_aligned_packets(self):
        pinned = demo.CENTER + 6000
        monitor = CWMonitor({pinned})
        play(monitor, size=751)
        self.assertEqual(len(monitor.tracks), 3)
        for offset, speed, message, _ in demo.STATIONS:
            track = next(t for t in monitor.tracks.values() if t.hz == demo.CENTER + offset)
            self.assertTrue(track.text.startswith(message), track.text)
            self.assertAlmostEqual(track.decoder.wpm, speed, delta=2)
            self.assertEqual(track.pinned, track.hz == pinned)
        self.assertEqual(set(monitor.bandmap), {"SP5ABC", "HA3XYZ", "DL1XYZ"})
        self.assertEqual(monitor.bandmap["DL1XYZ"].report, "5NN 023")

    def test_fifty_distinct_channels_at_full_rate(self):
        stations = [(i * 683 - 17037, 15 + i % 46, f"CQ K{i % 10}A{chr(65 + i % 26)}", 0.04)
                    for i in range(50)]
        monitor = CWMonitor(set(), max_wpm=60)
        play(monitor, stations, seconds=10, rate=384000)
        self.assertEqual(len(monitor.tracks), len(stations))
        tracks = sorted(monitor.tracks.values(), key=lambda t: t.hz)
        for track, (offset, _, message, _) in zip(tracks, stations):
            self.assertAlmostEqual(track.hz, demo.CENTER + offset, delta=3)
            self.assertTrue(track.text.startswith(message), track.text)

    def test_close_unequal_stations(self):
        stations = [(0, 28, "CQ TEST", 0.1), (155, 32, "TU TEST", 0.01),
                    (355, 40, "QRL?", 0.05)]
        monitor = CWMonitor(set())
        play(monitor, stations, seconds=6)
        self.assertEqual(len(monitor.tracks), 3)
        for t, station in zip(sorted(monitor.tracks.values(), key=lambda t: t.hz), stations):
            self.assertTrue(t.text.startswith(station[2]), t.text)

    def test_fast_opening_preserves_the_first_character(self):
        monitor = CWMonitor(set(), max_wpm=60)
        play(monitor, [(57, 60, "CQ K0AY", 0.004)], seconds=3, rate=384000)
        self.assertTrue(monitor.tracks[1].text.startswith("CQ K0AY"))

    def test_default_speed_filter_frees_slot_for_40_wpm(self):
        monitor = CWMonitor(set(), limit=1)
        stations = [(1500, 50, "CQ TEST DL1XYZ DL1XYZ", 0.09),
                    (5400, 40, "CQ TEST SP5ABC SP5ABC", 0.05)]
        play(monitor, stations, seconds=10)
        self.assertEqual(len(monitor.tracks), 1)
        track = next(iter(monitor.tracks.values()))
        self.assertAlmostEqual(track.hz, demo.CENTER + 5400, delta=2)
        self.assertIn("SP5ABC", track.text)
        self.assertNotIn("DL1XYZ", monitor.bandmap)

    def test_fast_pin_keeps_measuring_without_text_or_spots(self):
        monitor = CWMonitor({demo.CENTER}, auto=False)
        stream = demo.generate(48000, [(0, 50, "CQ TEST DL1XYZ DL1XYZ", 0.05)])
        for block in islice(stream, 110):
            monitor.process(block)
        track = monitor.tracks[1]
        self.assertEqual(track.state(monitor.now), "FAST")
        self.assertGreater(track.decoder.wpm, 40)
        self.assertEqual(track.text, "")
        self.assertFalse(monitor.bandmap)
        monitor.set_filters(12, 60)
        for block in islice(stream, 110):
            monitor.process(block)
        self.assertIs(monitor.tracks[1], track)
        self.assertIn("DL1XYZ", track.text)

    def test_threshold_adjustment_on_live_signals(self):
        stations = [(1500, 28, "CQ TEST", 0.001), (5400, 32, "TU TEST", 0.05)]
        monitor = CWMonitor(set())
        stream = demo.generate(48000, stations)
        for block in islice(stream, 90):
            monitor.process(block)
        self.assertEqual(len(monitor.tracks), 2)
        monitor.set_filters(24, 40)
        for block in islice(stream, 60):
            monitor.process(block)
        self.assertEqual(len(monitor.tracks), 1)
        self.assertIn("TU TEST", next(iter(monitor.tracks.values())).text)
        monitor.set_filters(12, 40)
        for block in islice(stream, 60):
            monitor.process(block)
        self.assertEqual(len(monitor.tracks), 2)

    def test_threshold_applies_to_pins(self):
        monitor = CWMonitor({demo.CENTER + 1500}, auto=False, min_db=30)
        play(monitor, [(1500, 28, "CQ TEST", 0.001)], seconds=6)
        self.assertEqual(monitor.tracks[1].text, "")
        self.assertFalse(monitor.tracks[1].heard)

    def test_noise_and_steady_carrier_do_not_open_decoders(self):
        monitor = CWMonitor(set())
        for i, block in enumerate(islice(demo.generate(48000, []), 70)):
            t = (np.arange(4096) + 4096 * i) / 48000
            samples = block.samples + 0.12 * np.exp(2j * np.pi * 1440 * t)
            monitor.process(IQBlock(block.band, samples.astype(np.complex64)))
        self.assertFalse(monitor.tracks)

    def test_frequency_drift_preserves_identity(self):
        monitor = CWMonitor(set())
        for i, block in enumerate(islice(demo.generate(48000, demo.STATIONS[:1]), 110)):
            t = (np.arange(4096) + 4096 * i) / 48000
            # 5 Hz per second over about nine seconds, crossing FFT bin boundaries.
            shifted = block.samples * np.exp(1j * np.pi * 5 * t ** 2)
            monitor.process(IQBlock(block.band, shifted.astype(np.complex64)))
        self.assertEqual(list(monitor.tracks), [1])
        self.assertGreater(monitor.tracks[1].hz, demo.CENTER - 12000 + 35)
        self.assertIn("SP5ABC", monitor.tracks[1].text)

    def test_manual_mode_retune_and_idle_lifetime(self):
        monitor = CWMonitor({demo.CENTER + 6000}, auto=False, idle=2)
        play(monitor, seconds=5)
        self.assertEqual(len(monitor.tracks), 1)
        pinned = monitor.tracks[1]
        self.assertIn("DL1", pinned.text)
        monitor.toggle_scan()
        play(monitor, seconds=2)
        self.assertEqual(len(monitor.tracks), 3)
        blank = np.zeros(48000, np.complex64)
        band = Band(demo.CENTER, 48000)
        monitor.process(IQBlock(band, blank))
        self.assertEqual(len(monitor.tracks), 3)
        for _ in range(3):
            monitor.process(IQBlock(band, blank))
        self.assertEqual(list(monitor.tracks), [1])
        self.assertEqual(pinned.state(monitor.now), "IDLE")
        monitor.process(IQBlock(Band(14025000, 48000), blank))
        self.assertFalse(monitor.visible(pinned.hz))
        monitor.process(IQBlock(band, blank))
        self.assertIn("DL1", pinned.text)
        self.assertIs(pinned, monitor.tracks[1])

    def test_close_mutes_until_scan_restart_and_pins_have_priority(self):
        m = CWMonitor(set(), limit=1)
        play(m, demo.STATIONS[:1], seconds=3)
        m.close(1)
        play(m, demo.STATIONS[:1], seconds=2)
        self.assertFalse(m.tracks)
        m.toggle_scan()
        m.toggle_scan()
        play(m, demo.STATIONS[:1], seconds=3)
        self.assertEqual(len(m.tracks), 1)
        t = m.open(demo.CENTER)
        self.assertEqual(list(m.tracks.values()), [t])
        with self.assertRaises(ValueError):
            m.open(demo.CENTER + 500)
