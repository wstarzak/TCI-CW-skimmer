import unittest
from itertools import islice

import numpy as np

from cwdecoder import demo
from cwdecoder.cw import CWMonitor
from cwdecoder.model import IQBlock


class SignalProcessingTests(unittest.TestCase):
    def test_weak_stations_across_fft_bins(self):
        stations = []
        truth = {}
        for i in range(24):
            offset = -36000 + i * 3000 + (i * 37) % 329
            call = f"SP{i % 10}{chr(65 + i)}AB"
            truth[demo.CENTER + offset] = call
            stations.append((offset, (22, 26, 30, 34)[i % 4], f"CQ {call} {call}",
                             0.0004 * (1 + 0.12 * np.sin(2 * i))))
        m = CWMonitor(set())
        for block in islice(demo.generate(96000, stations), 257):
            m.process(block)
        recovered = sum(any(abs(t.hz - hz) < 15 and call in t.text.split()
                            for t in m.tracks.values()) for hz, call in truth.items())
        false_spots = [s for s in m.bandmap.values() if s.eligible and not any(
            abs(s.hz - hz) < 15 and s.call == call for hz, call in truth.items())]
        self.assertGreaterEqual(recovered, 21)
        self.assertLessEqual(len(false_spots), 2)

    def test_strong_keyed_neighbour_and_separate_bandwidths(self):
        stations = [(1511, 24, "CQ TEST DM5MU DM5MU", 0.005),
                    (1651, 32, "TU DL1ABC 5NN 023", 0.1)]
        m = CWMonitor(set())
        for block in islice(demo.generate(48000, stations), 117):
            m.process(block)
        weak, strong = sorted(m.tracks.values(), key=lambda t: t.hz)
        self.assertTrue(weak.text.startswith(stations[0][2]), weak.text)
        self.assertTrue(strong.text.startswith(stations[1][2]), strong.text)
        self.assertLess(weak.dsp.bandwidth, strong.dsp.bandwidth)
        self.assertTrue(weak.dsp.locked)

    def test_recovers_through_fading_with_independent_noise(self):
        m = CWMonitor(set())
        station = (1511, 24, "CQ TEST DM5MU DM5MU", 0.03)
        source = demo.generate(48000, [station])
        for i, block in enumerate(islice(source, 117)):
            t = (np.arange(4096) + i * 4096) / 48000
            fade = 10 ** (-22 / 20 * (0.5 - 0.5 * np.cos(2 * np.pi * t / 1.6)))
            noise = np.random.default_rng(i).standard_normal(len(t) * 2, dtype=np.float32)
            iq = block.samples * fade + noise.view(np.complex64) * 0.003
            m.process(IQBlock(block.band, iq.astype(np.complex64)))
        self.assertEqual(len(m.tracks), 1)
        self.assertTrue(m.tracks[1].text.startswith(station[2]), m.tracks[1].text)
        self.assertAlmostEqual(m.tracks[1].decoder.wpm, 24, delta=1)

    def test_slow_station_resumes_after_long_idle_without_extra_mark(self):
        m = CWMonitor(set())
        stream = demo.generate(48000, [(2306, 12, "CQ K2AC", 0.02)])
        for block in islice(stream, 150):
            m.process(block)
        self.assertEqual(list(m.tracks), [1])
        track = m.tracks[1]
        self.assertTrue(track.text.startswith("CQ K2AC C"), track.text)
        self.assertAlmostEqual(track.decoder.wpm, 12, delta=1)
