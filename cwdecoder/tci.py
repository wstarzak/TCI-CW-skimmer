"""TCI 2.1 receiver IQ subscription and binary stream format (section 3.4)."""

import asyncio
import struct
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import suppress

import numpy as np
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from .model import Band, IQBlock
from .contest import Spot

RATES = (48_000, 96_000, 192_000, 384_000)
HEADER = struct.Struct("<16I")
IQ_STREAM = 0


def parse_iq(packet: bytes, receiver: int, center_hz: int) -> IQBlock | None:
    if len(packet) < HEADER.size:
        raise ValueError("Truncated TCI stream header")
    rx, rate, fmt, codec, _, length, kind, channels, *_ = HEADER.unpack_from(packet)
    if rx != receiver or kind != IQ_STREAM:
        return None
    if codec or channels != 2 or not rate or not length or length % 2:
        raise ValueError("Expected uncompressed TCI IQ pairs with a nonzero sample rate")

    # Length counts scalar values (I, Q, I, Q, ...), excluding any packet padding.
    if fmt > 3:
        raise ValueError(f"Unknown TCI sample format {fmt}")
    size = (2, 3, 4, 4)[fmt]
    end = HEADER.size + length * size
    if end > len(packet):
        raise ValueError("Truncated TCI IQ payload")
    data = memoryview(packet)[HEADER.size:end]
    if fmt == 3:
        samples = np.frombuffer(data, dtype="<c8")
    else:
        if fmt == 1:  # Packed signed INT24, aligned to the top of a signed int32.
            raw = np.zeros((length, 4), dtype=np.uint8)
            raw[:, 1:] = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3)
            integers = raw.view("<i4").ravel()
        else:
            integers = np.frombuffer(data, dtype="<i2" if fmt == 0 else "<i4")
        values = integers.astype(np.float32)
        values /= 2.0 ** (integers.itemsize * 8 - 1)
        samples = values.view(np.complex64)
    return IQBlock(Band(center_hz, rate), samples)


def commands(message: str) -> Iterator[tuple[str, list[str]]]:
    for command in message.split(";"):
        name, _, args = command.strip().partition(":")
        if name:
            yield name.lower(), [arg.strip() for arg in args.split(",")]


async def stream(url: str, receiver: int, rate_hz: int | None,
                 spots: deque[Spot] | None = None,
                 on_sent: Callable[[], None] | None = None) -> AsyncIterator[IQBlock]:
    """Follow DDS updates without changing the radio's tuning or power state."""
    async with connect(url, compression=None, proxy=None, close_timeout=2) as ws:
        center = None
        native_rate = max(RATES)
        subscribed = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 10
        try:
            while True:
                async with asyncio.timeout_at(deadline):
                    message = await ws.recv()
                if isinstance(message, str):
                    for name, args in commands(message):
                        if name == "dds" and len(args) == 2 and args[0] == str(receiver):
                            center = int(args[1])
                        elif name == "if_limits" and len(args) == 2:
                            # Requesting more than the receiver's native span
                            # can produce resampling images of every station.
                            low, high = map(int, args)
                            if low == -high and high - low in RATES:
                                native_rate = high - low
                        elif name == "ready" and not subscribed:
                            await ws.send(f"dds:{receiver};")
                            await ws.send(f"iq_samplerate:{rate_hz or native_rate};")
                            await ws.send(f"iq_start:{receiver};")
                            subscribed = True
                elif subscribed and center is not None:
                    block = parse_iq(message, receiver, center)
                    if block is not None:
                        try:
                            yield block
                        finally:
                            # A finite capture may close immediately after its final word.
                            while spots:
                                spot = spots[0]
                                await ws.send(f"spot:{spot.call},CW,{spot.hz},16766720,CWDecoder;")
                                spots.popleft()
                                if on_sent:
                                    on_sent()
                        # Only usable IQ resets the deadline, never meter traffic.
                        deadline = loop.time() + 10
        except TimeoutError:
            raise TimeoutError(
                f"No IQ with DDS for RX{receiver} in 10 s. Check that the "
                "receiver is running and TCI streaming is enabled."
            ) from None
        finally:
            if subscribed:
                with suppress(ConnectionClosed):
                    await ws.send(f"iq_stop:{receiver};")
            # Normal UI shutdown cancels the receive task. Close explicitly so
            # the WebSocket context doesn't report cancellation as server error.
            await ws.close()
