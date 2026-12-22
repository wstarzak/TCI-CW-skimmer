import unittest
from itertools import cycle, islice
from unittest.mock import patch

import numpy as np

from cwdecoder import demo
from cwdecoder.cw import CWMonitor
from cwdecoder.morse import CODES, CWDecoder
from cwdecoder.spacing import Spacing


def spaced_keying(message, letters, words):
    """Key the characters at a fixed speed, varying only the two longer gaps."""
    letter_gaps, word_gaps = cycle(letters), cycle(words)
    bits = "000"
    for i, word in enumerate(message.split()):
        if i:
            bits += "0" * next(word_gaps)
        for j, char in enumerate(word):
            if j:
                bits += "0" * next(letter_gaps)
            bits += "0".join("1" if mark == "." else "111" for mark in CODES[char])
    return np.array(list(bits + "0" * 24), dtype=np.float32)


class SpacingTests(unittest.TestCase):
    def test_simultaneous_stations_keep_separate_spacing_and_spot_whole_calls(self):
        message = "CQ CQ DE DM5MU DM5MU DM5MU + PSE K"
        normal = "CQ TEST DL1XYZ DL1XYZ"
        stations = [(1500, 24, message, 0.05), (6000, 30, normal, 0.05)]
        patterns = {message: spaced_keying(message, [5, 8, 7, 5], [9, 11, 12]),
                    normal: demo.keying(normal)}
        calls = []
        monitor = CWMonitor(set(), on_call=lambda spot, _: calls.append(spot.call))
        with patch.object(demo, "keying", side_effect=patterns.__getitem__):
            for block in islice(demo.generate(48000, stations), 250):
                monitor.process(block)

        slow, regular = sorted(monitor.tracks.values(), key=lambda t: t.hz)
        self.assertTrue(slow.text.startswith(message), slow.text)
        self.assertTrue(regular.text.startswith(normal), regular.text)
        self.assertAlmostEqual(slow.decoder.wpm, 24, delta=1)
        self.assertAlmostEqual(regular.decoder.wpm, 30, delta=1)
        self.assertGreater(slow.decoder.spacing.boundary, 7.5)
        self.assertAlmostEqual(regular.decoder.spacing.boundary, 5, delta=0.5)
        self.assertEqual(set(calls), {"DM5MU", "DL1XYZ"})
        self.assertEqual(calls.count("DM5MU"), 3)
        self.assertTrue(monitor.bandmap["DM5MU"].eligible)

    def test_ambiguous_opening_and_final_silence_emit_each_word_once(self):
        for letters, words in [([6], [14]), ([5, 6, 7, 8], [9, 10, 12]), ([4], [6]), ([5], [8])]:
            with self.subTest(letters=letters):
                decoder = CWDecoder()
                message = "CQ CQ DE DM5MU DM5MU K"
                pattern = spaced_keying(message, letters, words)
                # 12 hops of 4 ms per dot, or 25 WPM.
                for levels in np.array_split(np.repeat(pattern, 12), 150):
                    decoder.feed(levels, 0.001)
                self.assertEqual(decoder.text, message)
                events = [word for word, *_ in decoder.take_words(20000)]
                self.assertEqual(events, message.split())
                self.assertFalse(list(decoder.take_words(20000)))

    def test_new_sender_after_idle_starts_with_fresh_spacing(self):
        decoder = CWDecoder()
        pattern = spaced_keying("CQ CQ DM5MU DM5MU", [6], [14])
        decoder.feed(np.repeat(pattern, 12), 0.001)
        self.assertGreater(decoder.spacing.boundary, 8)
        decoder.feed(np.zeros(600), 0.001)
        decoder.feed(np.repeat(demo.keying("CQ TEST SP5ABC"), 12), 0.001)
        self.assertEqual(decoder.text, "CQ CQ DM5MU DM5MU CQ TEST SP5ABC")
        self.assertAlmostEqual(decoder.spacing.boundary, 5, delta=0.5)

    def test_spacing_follows_recent_gaps_and_ignores_outliers(self):
        spacing = Spacing()
        for gap in [3, 3, 7] * 8 + [6, 6, 6, 12] * 6:
            spacing.observe(gap)
        self.assertEqual((spacing.letter, spacing.word, spacing.boundary), (6, 12, 9))
        for gap in [1, 0.5, 40] * 10:
            spacing.observe(gap)
        self.assertEqual(spacing.boundary, 9)
        for gap in [3, 3, 3, 7] * 6:
            spacing.observe(gap)
        self.assertEqual((spacing.letter, spacing.word, spacing.boundary), (3, 7, 5))
