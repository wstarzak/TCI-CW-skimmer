import asyncio
import struct
import unittest
from collections import deque
from contextlib import aclosing

import numpy as np
from websockets.asyncio.server import serve

from cwdecoder.contest import Spot
from cwdecoder.model import Band
from cwdecoder.tci import parse_iq, stream


def packet(data, fmt=3, rx=0, kind=0, length=2, channels=2):
    header = struct.pack("<8I32x", rx, 96000, fmt, 0, 0, length, kind, channels)
    return header + data


class PacketTests(unittest.TestCase):
    def test_formats_and_padding(self):
        encodings = [
            struct.pack("<hh", 16384, -32768),
            bytes.fromhex("000040 000080"),
            struct.pack("<ii", 2**30, -(2**31)),
            struct.pack("<ff", 0.5, -1.0),
        ]
        for fmt, data in enumerate(encodings):
            with self.subTest(fmt=fmt):
                block = parse_iq(packet(data + b"padding", fmt), 0, 7_030_000)
                self.assertEqual(block.band, Band(7_030_000, 96000))
                np.testing.assert_array_equal(block.samples, [0.5 - 1j])

    def test_ignores_non_iq_and_other_receivers(self):
        self.assertIsNone(parse_iq(packet(b"", kind=1), 0, 1))
        self.assertIsNone(parse_iq(packet(b"", rx=1), 0, 1))

    def test_malformed_packets(self):
        for data in (b"short", packet(b""), packet(bytes(8), length=1),
                     packet(bytes(8), channels=1), packet(bytes(8), fmt=4)):
            with self.assertRaises(ValueError):
                parse_iq(data, 0, 1)


class SubscriptionTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_span_avoids_images_and_explicit_rate_wins(self):
        requests = []

        async def radio(ws):
            await ws.send("if_limits:-48000,48000;dds:0,7026770;ready;")
            await ws.recv()
            requests.append(await ws.recv())
            await ws.recv()
            await ws.send(packet(bytes(8)))
            await ws.recv()

        async with asyncio.timeout(5), serve(radio, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            for requested in (None, 48000):
                async with aclosing(stream(url, 0, requested)) as blocks:
                    self.assertEqual((await anext(blocks)).band.rate_hz, 96000)
        self.assertEqual(requests, ["iq_samplerate:96000;", "iq_samplerate:48000;"])

    async def test_optional_panorama_spot_uses_same_subscription(self):
        received = []

        async def radio(ws):
            await ws.send("dds:0,7030000;ready;")
            for _ in range(3):
                await ws.recv()
            await ws.send(packet(bytes(8)))
            received.append(await ws.recv())
            await ws.send(packet(bytes(8)))
            received.append(await ws.recv())

        outbox = deque()
        async with asyncio.timeout(5), serve(radio, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            async with aclosing(stream(url, 0, 96000, outbox)) as blocks:
                await anext(blocks)
                outbox.append(Spot("SP5ABC", 7025000, 1000, 35, True, "", 2))
                await anext(blocks)
        self.assertEqual(received, ["spot:SP5ABC,CW,7025000,16766720,CWDecoder;", "iq_stop:0;"])

    async def test_spot_on_final_iq_block_is_flushed_before_stop(self):
        received = []

        async def radio(ws):
            await ws.send("dds:0,7030000;ready;")
            for _ in range(3):
                await ws.recv()
            await ws.send(packet(bytes(8)))
            async for command in ws:
                received.append(command)

        outbox = deque()
        async with asyncio.timeout(5), serve(radio, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            async with aclosing(stream(url, 0, 96000, outbox)) as blocks:
                await anext(blocks)
                outbox.append(Spot("SP5ABC", 7025000, 1000, 35, True, "", 1, 84))
        self.assertEqual(received, ["spot:SP5ABC,CW,7025000,16766720,CWDecoder;", "iq_stop:0;"])

    async def test_subscription_rate_fallback_retune_and_cleanup(self):
        received = []

        async def radio(ws):
            await ws.send("PROTOCOL:ExpertSDR3,2.1;READY;")
            for _ in range(3):
                received.append(await ws.recv())
            sample = packet(struct.pack("<ff", 0.25, -0.5), rx=1)
            await ws.send(sample)  # No DDS yet, so this packet has no RF reference.
            await ws.send("iq_samplerate:96000;dds:1,7030000;dds:0,14000000;")
            await ws.send(packet(bytes(8), rx=0))
            await ws.send(sample)
            await ws.send("DDS:1,7100000;")
            await ws.send(sample)
            received.append(await ws.recv())

        async with asyncio.timeout(5), serve(radio, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with aclosing(stream(f"ws://127.0.0.1:{port}", 1, 384000)) as blocks:
                first = await anext(blocks)
                second = await anext(blocks)
        self.assertEqual(first.band, Band(7_030_000, 96000))
        self.assertEqual(second.band, Band(7_100_000, 96000))
        self.assertEqual(received, ["dds:1;", "iq_samplerate:384000;", "iq_start:1;", "iq_stop:1;"])
