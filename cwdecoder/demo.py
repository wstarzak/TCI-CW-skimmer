"""Generate reproducible keyed IQ for demos, tests and throughput measurements."""

import asyncio
from collections.abc import AsyncIterator, Iterator

import numpy as np

from .model import Band, IQBlock
from .morse import CODES

CENTER = 7_030_000
STATIONS = (
    (-12_000, 32, "CQ TEST SP5ABC SP5ABC", 0.14),
    (6_000, 24, "DL1XYZ 5NN 023 TU", 0.07),
    (15_000, 40, "CQ TEST HA3XYZ HA3XYZ", 0.04),
)
MARKERS = {CENTER + station[0] for station in STATIONS}


def keying(message: str) -> np.ndarray:
    words = []
    for word in message.upper().split():
        letters = []
        for char in word:
            letters.append("0".join("1" if m == "." else "111" for m in CODES[char]))
        words.append("000".join(letters))
    return np.array(list("000" + "0000000".join(words) + "0" * 24), dtype=np.float32)


def generate(rate_hz: int, stations=STATIONS, *, noise=0.003, size=4096) -> Iterator[IQBlock]:
    """Each station is (offset Hz, WPM, message, amplitude)."""
    band = Band(CENTER, rate_hz)
    rng = np.random.default_rng(42)
    signals = []
    for offset, speed, message, amplitude in stations:
        tone = np.exp(2j * np.pi * offset * np.arange(size) / rate_hz)
        signals.append((offset, speed, keying(message), (tone * amplitude).astype(np.complex64)))
    start = 0
    while True:
        t = np.arange(start, start + size) / rate_hz
        samples = (rng.standard_normal(size * 2, dtype=np.float32) * noise).view(np.complex64)
        for offset, speed, pattern, carrier in signals:
            index = (t * (speed / 1.2)).astype(np.int64) % len(pattern)
            phase = np.complex64(np.exp(2j * np.pi * (offset * start % rate_hz) / rate_hz))
            samples += pattern[index] * carrier * phase
        yield IQBlock(band, samples)
        start += size


async def stream(rate_hz: int) -> AsyncIterator[IQBlock]:
    loop = asyncio.get_running_loop()
    deadline = loop.time()
    for block in generate(rate_hz):
        yield block
        deadline += len(block.samples) / rate_hz
        await asyncio.sleep(max(0, deadline - loop.time()))
