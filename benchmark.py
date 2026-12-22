"""Time the shared processing pipeline separately from synthetic IQ generation."""

from itertools import islice
from time import perf_counter

from cwdecoder import demo
from cwdecoder.__main__ import arguments
from cwdecoder.receiver import Receiver


def benchmark(count: int) -> None:
    rate = 384_000
    seconds = 12
    size = 3072
    stations = [
        (i * 1137 - count * 1137 // 2 + 57, 10 + i % 51,
         f"CQ K{i % 10}A{chr(65 + i % 26)}", 0.004)
        for i in range(count)
    ]
    receiver = Receiver(arguments(["--rate", str(rate), "--limit", str(count), "--max-wpm", "60"]))
    samples = demo.generate(rate, stations, size=size)
    elapsed = 0.0
    for block in islice(samples, seconds * rate // size):
        start = perf_counter()
        receiver.process(block)
        elapsed += perf_counter() - start
    tracks = list(receiver.monitor.tracks.values())
    matches = 0
    for offset, speed, message, _ in stations:
        hz = demo.CENTER + offset
        closest = min(tracks, key=lambda t: abs(t.hz - hz), default=None)
        if closest and abs(closest.hz - hz) <= 5 and closest.text.startswith(message):
            matches += 1
        else:
            actual = closest.text[:len(message) + 2] if closest else "(no tracks)"
            print(f"  {hz} Hz, {speed} WPM   expected {message!r}   nearest {actual!r}")
    print(f"{count:3} stations   {len(tracks):3} tracks   {matches:3} matches   "
          f"{elapsed:.2f} s processing / {seconds} s IQ", flush=True)


if __name__ == "__main__":
    for n in (50, 100, 300):
        benchmark(n)
