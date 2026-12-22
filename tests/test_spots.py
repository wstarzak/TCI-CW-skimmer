import asyncio
import struct
import unittest
from itertools import islice

from websockets.asyncio.server import serve

from cwdecoder import demo
from cwdecoder.__main__ import arguments
from cwdecoder.contest import CallContext, ContestLog
from cwdecoder.receiver import Receiver
from cwdecoder.spots import SpotFeed


class SpotTests(unittest.TestCase):
    def setUp(self):
        self.feed = SpotFeed(to_tci=True)
        self.log = ContestLog(self.feed.publish)
        self.context = CallContext()

    def hear(self, message, start=0, hz=7030000, fit=85, context=None):
        for i, word in enumerate(message.split()):
            self.log.word(context or self.context, hz, word, start + 1000 * i, 32, fit)

    def test_confident_cq_and_contest_endings(self):
        self.hear("CQ TEST SP5ABC TU DL1ABC TEST HA3XYZ TEST")
        self.assertEqual([s.call for s in self.feed.outbox], ["SP5ABC", "DL1ABC", "HA3XYZ"])
        self.assertEqual(self.feed.decoded, 3)
        self.assertEqual(self.feed.held, 0)
        self.assertEqual(self.feed.duplicates, 0)
        self.assertEqual(self.feed.tci_sent, 0)  # Queuing isn't sending.

    def test_single_low_fit_needs_confirmation_across_cqs(self):
        self.hear("CQ TEST SP5ABC", fit=45)
        self.assertFalse(self.feed.outbox)
        self.assertEqual(self.feed.held, 1)
        self.hear("CQ TEST SP5ABC", start=20_000, hz=7030012, fit=45)
        self.assertEqual(len(self.feed.outbox), 1)
        self.assertEqual(self.feed.outbox[0].repeats, 2)

    def test_no_cq_across_reopened_track_and_long_exchange(self):
        self.hear("SP5ABC 5NN 023 TU")
        self.assertFalse(self.feed.outbox)
        self.assertEqual(self.log.bandmap["SP5ABC"].report, "5NN 023")
        self.hear("TU " * 15 + "SP5ABC", start=20_000, context=CallContext())
        self.assertEqual(len(self.feed.outbox), 1)
        self.assertFalse(self.feed.outbox[0].cq)
        self.assertEqual(self.feed.decoded, 2)

    def test_replay_different_channel_and_expired_hearing_do_not_confirm(self):
        self.hear("SP5ABC")
        self.hear("SP5ABC", start=64, context=CallContext())
        self.hear("SP5ABC", start=5000, hz=7035000)
        self.hear("SP5ABC", start=121_000)
        self.assertFalse(self.feed.outbox)
        self.assertEqual(self.feed.decoded, 3)

    def test_cooldown_allows_immediate_move_and_return_after_one_minute(self):
        self.hear("CQ SP5ABC")
        self.hear("CQ SP5ABC", start=5000, hz=7030025)
        self.hear("CQ SP5ABC", start=9000, hz=7031000)
        self.hear("CQ SP5ABC", start=57_000)
        self.hear("CQ SP5ABC", start=60_000)
        self.assertEqual([s.hz for s in self.feed.outbox], [7030000, 7031000, 7030000])
        self.assertEqual(self.feed.duplicates, 2)
        self.assertEqual(self.feed.decoded, 5)

    def test_unrelated_words_never_refresh_a_stale_spot(self):
        self.hear("CQ SP5ABC 5NN 023")
        self.hear("TU TEST TU TEST", start=80_000)
        self.assertEqual(len(self.feed.outbox), 1)
        self.assertEqual(self.feed.decoded, 1)
        self.assertEqual(self.log.bandmap["SP5ABC"].heard_ms, 1000)

    def test_exchanges_and_incomplete_calls_are_not_cq(self):
        self.hear("CQ TEST SP5ABC DL1XYZ 5NN 023 TU SP5AB? TEST")
        self.assertEqual([s.call for s in self.feed.outbox], ["SP5ABC"])
        self.assertEqual(self.feed.decoded, 2)
        self.assertEqual(self.feed.held, 1)

    def test_tci_disabled_by_default(self):
        receiver = Receiver(arguments(["--demo"]))
        for block in islice(demo.generate(48000), 95):
            receiver.process(block)
        self.assertGreater(receiver.feed.decoded, 0)
        self.assertIsNone(receiver.feed.outbox)
        self.assertEqual(receiver.feed.tci_sent, 0)


class OutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_cluster_receives_qualified_spots_only(self):
        feed = SpotFeed(to_tci=True)
        log = ContestLog(feed.publish)
        ctx = CallContext()
        async with asyncio.timeout(3), await asyncio.start_server(feed.client, "127.0.0.1", 0) as srv:
            reader, writer = await asyncio.open_connection("127.0.0.1", srv.sockets[0].getsockname()[1])
            try:
                self.assertIn(b"CWDecoder", await reader.readline())
                for i, word in enumerate("DL1XYZ 5NN 023 TU SP5ABC TEST".split()):
                    log.word(ctx, 7030000, word, i * 1000, 35, 83)
                self.assertEqual(len(feed.outbox), 1)
                self.assertIn(b"7030.0  SP5ABC", await reader.readline())
            finally:
                writer.close()
                await writer.wait_closed()

    async def test_iq_through_receiver_to_tci_and_counter(self):
        commands = []

        async def radio(ws):
            await ws.send("ready;dds:0,7030000;")
            for _ in range(3):
                await ws.recv()
            stations = [(1500, 32, "CQ TEST SP5ABC", 0.05),
                        (6200, 32, "TU DL1ABC TEST", 0.04),
                        (9400, 32, "HA3XYZ HA3XYZ", 0.03)]
            for block in islice(demo.generate(48000, stations, size=1536), 250):
                header = struct.pack("<8I32x", 0, 48000, 3, 0, 0, 3072, 0, 2)
                await ws.send(header + block.samples.astype("<c8").tobytes())
                await asyncio.sleep(0)
            async for message in ws:
                commands.append(message)

        async with asyncio.timeout(10), serve(radio, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            receiver = Receiver(arguments(["--url", url, "--seconds", "8", "--tci-spots"]))
            await receiver.receive()
        self.assertEqual(commands[-1], "iq_stop:0;")
        self.assertCountEqual(commands[:-1], [
            "spot:SP5ABC,CW,7031500,16766720,CWDecoder;",
            "spot:DL1ABC,CW,7036200,16766720,CWDecoder;",
            "spot:HA3XYZ,CW,7039400,16766720,CWDecoder;",
        ])
        self.assertEqual(receiver.feed.tci_sent, 3)
        self.assertFalse(receiver.feed.outbox)
