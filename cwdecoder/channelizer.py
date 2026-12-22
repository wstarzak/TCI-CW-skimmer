"""Shared, overlapping FFT filter bank. All timing is in samples, never wall time."""

from collections import deque
from dataclasses import dataclass
from typing import Iterator

import numpy as np
from numpy.typing import NDArray

from .bands import FULL, DecodeRange
from .model import Band

STEP_MS = 4
HOPS = 16
BATCH_MS = HOPS * STEP_MS
HISTORY = 20  # 1.28 s of complex spectra for late acquisition
Floats = NDArray[np.float32]
Complex = NDArray[np.complex64]


@dataclass
class Batch:
    bins: Complex   # phase referenced to the centre of each short window
    power: Floats
    floor: Floats   # local RMS noise per group of bins


def noise_floor(power: Floats, group: int, previous: Floats | None) -> Floats:
    """Track local noise without letting a keyed neighbour set the entire floor."""
    local = np.sqrt(np.median(power.reshape(-1, group), axis=1))
    if len(local) > 2:
        # Abrupt keying can spread energy through one whole group. Only cap
        # isolated spikes, preserving genuine steps between noisier bands.
        adjacent = np.maximum(local[:-2], local[2:])
        local[1:-1] = np.minimum(local[1:-1], 2 * adjacent)
    if previous is not None:
        # Recover promptly after a broadband impulse or the startup edge.
        local = np.minimum(0.75 * previous + 0.25 * local, 1.4 * local)
    return np.maximum(local, 1e-10)


class Channelizer:
    """32 ms coherent channels for timing and a 128 ms search for weak carriers."""

    def __init__(self, band: Band):
        self.band = band
        self.hop = round(band.rate_hz * STEP_MS / 1000)
        if self.hop < 1:
            raise ValueError("Invalid IQ sample rate")
        self.size = self.hop * 8
        self.spacing = band.rate_hz / self.size
        window = np.hanning(self.size + 1)[:-1]
        self.window = (window / window.sum()).astype(np.float32)
        self.stride = self.hop * HOPS
        fine = np.hanning(2 * self.stride + 1)[:-1]
        self.fine_window = (fine / fine.sum()).astype(np.float32)
        self._previous = np.zeros(self.stride, dtype=np.complex64)
        self._fine_power: deque[Floats] = deque(maxlen=8)
        self._fine_floor: Floats | None = None
        self.pending = np.zeros(self.size - self.hop, dtype=np.complex64)
        self.history: deque[Batch] = deque(maxlen=HISTORY)
        self.group = 32 if self.size % 32 == 0 else 8

    def index(self, hz: float) -> int:
        return min(self.size - 1, max(0, round((hz - self.band.low_hz) / self.spacing)))

    def push(self, samples: NDArray[np.complex64]) -> Iterator[Batch]:
        data = np.concatenate((self.pending, samples))
        stride = self.stride
        needed = self.size + stride - self.hop
        while len(data) >= needed:
            frames = np.lib.stride_tricks.sliding_window_view(data[:needed], self.size)[::self.hop]
            bins = np.fft.fftshift(np.fft.fft(frames * self.window, axis=1), axes=1)
            # Move the phase origin from sample zero to the Hann maximum.
            bins[:, 1::2] *= -1
            power = np.mean(np.abs(bins) ** 2, axis=0)
            floor = noise_floor(power, self.group, self.history[-1].floor if self.history else None)
            batch = Batch(bins, power, floor)
            self.history.append(batch)
            current = data[needed - stride:needed]
            extended = np.concatenate((self._previous, current))
            self._previous = current.copy()
            fine = np.abs(np.fft.fftshift(np.fft.fft(extended * self.fine_window))) ** 2
            self._fine_power.append(fine)
            self._fine_floor = noise_floor(fine, self.group * 4, self._fine_floor)
            data = data[stride:]
            yield batch
        self.pending = data.copy()

    def _maxima(self, power: Floats, floor: Floats, resolution: int, min_db: float):
        threshold = np.repeat(floor ** 2, self.group * resolution) * 10 ** (min_db / 10)
        bins = np.flatnonzero(
            (power > threshold)
            & (power > np.roll(power, 1)) & (power >= np.roll(power, -1))
        )
        for i in bins:
            # Compare over the same physical width at both resolutions.
            radius = 3 if resolution == 1 else 9
            if power[i] < power[max(0, i - radius):i + radius + 1].max():
                continue
            left, mid, right = np.log(np.maximum(power[[i - 1, i, (i + 1) % len(power)]], 1e-24))
            offset = 0.5 * (left - right) / (left + right - 2 * mid)
            hz = self.band.low_hz + (int(i) + float(offset)) * self.spacing / resolution
            yield power[i], max(hz, self.band.low_hz)

    def peaks(self, min_db: float, selection: DecodeRange = FULL) -> Iterator[tuple[float, bool]]:
        """Yield strong carriers in descending power order and test for keying.

        Use a longer integration for locating the carrier than for measuring dits.
        Only open new tracks for carriers with repeated on/off transitions.
        """
        recent = list(self.history)[-8:]
        power = np.mean([b.power for b in recent], axis=0)
        floor = np.mean([b.floor for b in recent], axis=0)
        candidates = list(self._maxima(power, floor, 1, min_db))
        if len(self._fine_power) >= 3:
            fine = np.mean(self._fine_power, axis=0)
            candidates.extend(self._maxima(fine, self._fine_floor, 4, min_db))
        used = set()
        for _, hz in sorted(candidates, reverse=True):
            if not selection.allows(round(hz)):
                continue
            i = self.index(hz)
            if i in used:
                continue
            used.update((i - 1, i, i + 1))
            envelope = np.abs(np.concatenate([b.bins[:, i] for b in self.history]))
            on = envelope > envelope.max() * 0.45
            # Reject steady carriers, brief clicks and background noise.
            keyed = (on.sum() >= 6 and (~on).sum() >= 4
                     and np.count_nonzero(on[1:] != on[:-1]) >= 3)
            yield hz, bool(keyed)
