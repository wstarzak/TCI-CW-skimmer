import unittest

import numpy as np

from cwdecoder.demo import keying
from cwdecoder.morse import CWDecoder
from cwdecoder.sequence import WordReader


class SequenceTests(unittest.TestCase):
    def test_ambiguous_first_mark_can_resolve_invalid_code(self):
        reader = WordReader()
        # The opening mark of Q was only 1.8 dots long. The hard reader
        # gives .-.-, which is not in this decoder's alphabet.
        pulses = [(18, 10), (30, 10), (10, 10), (30, 0)]
        self.assertEqual(reader.read(pulses, 10, 3, False), "?")
        self.assertEqual(reader.read(pulses, 10, 3, True), "Q")
        self.assertEqual(reader.revisions, 1)
        pulses[0] = (10, 10)
        self.assertEqual(reader.read(pulses, 10, 3, True), "?")

    def test_short_dash_profile_is_local_and_only_finalized_words_train(self):
        reader = WordReader()
        other = WordReader()
        short = [(24, 10), (24, 30)] * 3
        ambiguous = [(10, 10), (17, 0)]
        for _ in range(5):
            reader.read(short, 10, 3, False)
        self.assertEqual(reader.dash.center, 3)
        self.assertEqual(reader.read(short, 10, 3, True), "MMM")
        self.assertEqual(reader.read(ambiguous, 10, 3, True), "A")
        self.assertEqual(other.read(ambiguous, 10, 3, True), "I")

    def test_considers_an_early_letter_break_only_for_uncertain_gaps(self):
        reader = WordReader()
        # C and E separated by only 1.8 dots. The five merged elements
        # have no entry in the Morse table.
        pulses = [(30, 10), (10, 10), (30, 10), (10, 18), (10, 0)]
        self.assertEqual(reader.read(pulses, 10, 3, False), "?")
        self.assertEqual(reader.read(pulses, 10, 3, True), "CE")
        pulses[3] = (10, 10)
        self.assertEqual(reader.read(pulses, 10, 3, True), "?")

    def test_click_inside_a_letter_gap_and_second_pass_word_events(self):
        decoder = CWDecoder()
        # S, a short noise click inside the gap, then P.
        decoder._word = [(10, 10), (10, 10), (10, 6), (4, 19),
                         (10, 10), (30, 10), (30, 10), (10, 0)]
        decoder._render_word(False)
        self.assertFalse(decoder.finished_words)
        decoder._render_word(True)
        self.assertEqual(decoder.text, "SP")
        self.assertEqual([w for w, *_ in decoder.take_words(1000)], ["SP"])
        self.assertFalse(list(decoder.take_words(2000)))

    def test_quick_change_of_sender_speed_without_idle_reset(self):
        decoder = CWDecoder()
        first = np.repeat(keying("CQ TEST SP5ABC SP5ABC")[:-17], 10)
        second = np.repeat(keying("CQ DE DL1XYZ DL1XYZ"), 20)
        for levels in np.array_split(np.concatenate([first, second]), 500):
            decoder.feed(levels, 0.001)
        self.assertEqual(decoder.text, "CQ TEST SP5ABC SP5ABC CQ DE DL1XYZ DL1XYZ")
        self.assertEqual(decoder.wpm, 15)
