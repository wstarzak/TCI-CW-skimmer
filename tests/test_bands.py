import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from itertools import islice

import numpy as np

from cwdecoder import demo
from cwdecoder.__main__ import arguments
from cwdecoder.bands import FULL, PRESETS, DecodeRange
from cwdecoder.cw import CWMonitor
from cwdecoder.dashboard import Dashboard, RangeDialog
from cwdecoder.model import Band, IQBlock
from cwdecoder.receiver import Receiver


class RangeTests(unittest.TestCase):
    def test_command_line_presets_and_validation(self):
        self.assertEqual(arguments([]).decode_range, FULL)
        self.assertEqual(arguments(["--band", "40M"]).decode_range, PRESETS["40m"])
        self.assertEqual(arguments(["--range", "7000000", "7025000"]).decode_range,
                         DecodeRange.custom(7_000_000, 7_025_000))
        for args in (["--range", "0", "10"], ["--range", "90", "80"],
                     ["--range", "2", "2"], ["--band", "unknown"],
                     ["--band", "auto", "--range", "1", "2"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                arguments(args)
            self.assertEqual(exc.exception.code, 2)
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as exc:
            arguments(["--list-bands"])
        self.assertEqual(exc.exception.code, 0)
        self.assertIn("40m CW", out.getvalue())
        self.assertIn("7,040,000", out.getvalue())

    def test_limits_are_inclusive_and_exclude_new_calls_and_spots(self):
        reports = []
        selection = DecodeRange.custom(7_018_000, 7_036_000)
        m = CWMonitor(set(), on_call=lambda s, _: reports.append(s.call), decode_range=selection)
        for block in islice(demo.generate(48000), 140):
            rows = m.process(block)
            self.assertTrue(all(selection.allows(hz) for hz in rows))
        self.assertEqual(set(rows), {7_018_000, 7_036_000})
        self.assertEqual(set(m.bandmap), {"SP5ABC", "DL1XYZ"})
        self.assertEqual(set(reports), {"SP5ABC", "DL1XYZ"})

    def test_live_change_drops_probes_and_tracks_and_prunes_unsent_spots(self):
        receiver = Receiver(arguments(["--tci-spots"]))
        m = receiver.monitor
        stream = demo.generate(48000)
        for block in islice(stream, 14):
            receiver.process(block)
        self.assertGreater(m.checking, 1)
        receiver.set_range(PRESETS["40m"])
        self.assertEqual(m.checking, 2)
        for block in islice(stream, 95):
            receiver.process(block)
        self.assertEqual(set(receiver.rows), {7_018_000, 7_036_000})
        self.assertEqual([s.call for s in receiver.feed.outbox], ["SP5ABC"])
        kept = next(t for t in m.tracks.values() if t.hz == 7_036_000)
        receiver.set_range(DecodeRange.custom(7_035_000, 7_037_000))
        self.assertFalse(receiver.feed.outbox)
        self.assertEqual(list(m.tracks), [kept.id])
        self.assertIs(m.tracks[kept.id], kept)
        self.assertEqual(set(receiver.rows), {kept.hz})
        receiver.set_range(FULL)
        for block in islice(stream, 95):
            receiver.process(block)
        self.assertEqual(len(m.tracks), 3)

    def test_paused_pin_keeps_transcript_and_does_not_spot(self):
        reports = []
        m = CWMonitor({7_045_000}, auto=False, decode_range=PRESETS["40m"],
                      on_call=lambda s, _: reports.append(s.call))
        pin = m.tracks[1]
        source = demo.generate(48000)
        for block in islice(source, 100):
            self.assertEqual(m.process(block), {})
        self.assertFalse(pin.heard)
        self.assertFalse(reports)
        m.set_range(FULL)
        for block in islice(source, 140):
            m.process(block)
        self.assertIn("HA3XYZ", pin.text)
        self.assertIn("HA3XYZ", reports)
        m.set_range(PRESETS["40m"])
        archive = pin.text
        reports.clear()
        for block in islice(source, 100):
            m.process(block)
        self.assertEqual(pin.text, archive)
        self.assertIs(pin, m.tracks[1])
        self.assertFalse(pin.heard)
        self.assertFalse(reports)

    def test_auto_follows_retunes_and_fixed_preset_stays_put(self):
        auto = CWMonitor(set(), decode_range=PRESETS["auto"])
        fixed = CWMonitor(set(), decode_range=PRESETS["40m"])
        for center in (7_030_000, 14_030_000, 9_000_000):
            for block in islice(demo.generate(48000), 95):
                shifted = IQBlock(Band(center, 48000), block.samples)
                a = auto.process(shifted)
                b = fixed.process(shifted)
            if center == 7_030_000:
                self.assertEqual(set(a), {7_018_000, 7_036_000})
                self.assertEqual(set(b), set(a))
            elif center == 14_030_000:
                self.assertEqual(set(a), {14_018_000, 14_036_000, 14_045_000})
                self.assertFalse(b)
            else:
                self.assertFalse(a)
                self.assertFalse(b)
                self.assertEqual(auto.checking, 0)

    def test_drifting_carrier_exits_range_without_spotting_outside(self):
        selection = DecodeRange.custom(7_017_900, 7_018_030)
        spots = []
        m = CWMonitor(set(), decode_range=selection, on_call=lambda s, _: spots.append(s.hz))
        source = demo.generate(48000, demo.STATIONS[:1])
        acquired = False
        for i, block in enumerate(islice(source, 145)):
            seconds = (np.arange(4096) + 4096 * i) / 48000
            shifted = block.samples * np.exp(1j * np.pi * 5 * seconds ** 2)
            rows = m.process(IQBlock(block.band, shifted.astype(np.complex64)))
            acquired |= bool(rows)
            self.assertTrue(all(selection.allows(hz) for hz in rows))
        self.assertTrue(acquired)
        self.assertFalse(m.tracks)
        self.assertTrue(all(selection.allows(hz) for hz in spots))


class RangeDialogTests(unittest.IsolatedAsyncioTestCase):
    async def test_preset_manual_bounds_reset_and_cancel(self):
        receiver = Receiver(arguments(["--demo"]))
        app = Dashboard(receiver)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("r", "down", "enter")
            self.assertEqual(app.monitor.decode_range, PRESETS["auto"])
            self.assertIn("Auto CW", app.status.content)
            await pilot.press("r", "tab", *"7030000", "tab", *"7020000", "enter")
            self.assertIsInstance(app.screen, RangeDialog)
            self.assertEqual(app.monitor.decode_range, PRESETS["auto"])
            await pilot.press("escape", "r", "tab", *"7020000", "tab", *"7030000", "enter")
            self.assertEqual(app.monitor.decode_range, DecodeRange.custom(7_020_000, 7_030_000))
            await pilot.press("r", "shift+tab", "home", "enter")
            self.assertEqual(app.monitor.decode_range, FULL)
            await pilot.press("q")
