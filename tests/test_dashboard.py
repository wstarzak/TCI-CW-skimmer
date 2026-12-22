import asyncio
import struct
import unittest
from itertools import islice

from websockets.asyncio.server import serve

from cwdecoder import demo
from cwdecoder.__main__ import arguments
from cwdecoder.dashboard import Dashboard, Inspector
from cwdecoder.receiver import Receiver


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_filter_keys_and_dialog(self):
        args = arguments(["--demo", "--threshold", "16", "--max-wpm", "38"])
        app = Dashboard(Receiver(args))
        async with app.run_test() as pilot:
            await pilot.press("plus", "equals", "minus")
            self.assertEqual(app.monitor.filters.min_db, 17)
            await pilot.press("f", "2", "0", "tab", "3", "5", "enter")
            self.assertEqual(app.monitor.filters.min_db, 20)
            self.assertEqual(app.monitor.filters.max_wpm, 35)
            await pilot.press("f", "9", "escape")
            self.assertEqual(app.monitor.filters.min_db, 20)
            await pilot.press("q")

    async def test_keyboard_controls_while_receiving(self):
        receiver = Receiver(arguments(["--demo"]))
        for i, block in enumerate(islice(demo.generate(48000), 95)):
            receiver.process(block)
            if i % 10 == 0:
                await asyncio.sleep(0)
        app = Dashboard(receiver)
        async with app.run_test(size=(90, 26)) as pilot:
            app.paint()
            self.assertEqual(app.table.row_count, 3)
            self.assertIn("TCI off (--tci-spots)", app.status.content)
            self.assertIn(f"Decoded {receiver.feed.decoded}", app.status.content)
            await pilot.press("p", "w")
            self.assertTrue(app.selected().pinned)
            self.assertIn(app.selected().spot.call, app.monitor.worked)
            await pilot.press("enter")
            self.assertIsInstance(app.screen, Inspector)
            self.assertIn("Est. gaps (dots)", app.screen.query_one("#content").content.plain)
            self.assertIn("Noise bandwidth", app.screen.query_one("#content").content.plain)
            self.assertIn("Word revisions", app.screen.query_one("#content").content.plain)
            start = app.monitor.now
            await pilot.pause(0.25)
            self.assertGreater(app.monitor.now, start)
            await pilot.press("escape", "n", *"7030000", "enter")
            self.assertEqual(app.selected().hz, 7030000)
            self.assertEqual(app.table.row_count, 4)
            await pilot.press("x", "a")
            self.assertEqual(app.table.row_count, 3)
            self.assertFalse(app.monitor.auto)
            await pilot.press("b")
            self.assertIsInstance(app.screen, Inspector)
            await pilot.press("escape", "q")

    async def test_quit_closes_live_subscription(self):
        received = []
        subscribed = asyncio.Event()

        async def radio(ws):
            await ws.send("ready;dds:0,7030000;")
            for _ in range(3):
                received.append(await ws.recv())
            await ws.send(struct.pack("<8I32x", 0, 48000, 3, 0, 0, 8192, 0, 2) + bytes(32768))
            subscribed.set()
            async for message in ws:
                received.append(message)

        async with asyncio.timeout(6), serve(radio, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            app = Dashboard(Receiver(arguments(["--url", url])))
            async with app.run_test() as pilot:
                await subscribed.wait()
                await pilot.press("q")
        self.assertEqual(received, ["dds:0;", "iq_samplerate:384000;", "iq_start:0;", "iq_stop:0;"])
