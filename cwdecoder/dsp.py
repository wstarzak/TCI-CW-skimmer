"""Per-station coherent demodulation after the shared analysis filter bank."""

from math import atan2, tau

import numpy as np

from .channelizer import Batch, Channelizer, Complex, Floats, HOPS, STEP_MS

STEP = tau * STEP_MS / 1000
TIMES = np.arange(HOPS)
RADIUS = 7


def _filters():
    # Adjacent complex outputs are correlated by the overlapping 32 ms Hann
    # windows. Compute actual noise gains for the cascaded filters.
    hann = np.hanning(8 * 64 + 1)[:-1]
    result = []
    for radius in range(RADIUS + 1):
        taps = np.full(2 * radius + 1, 1 / (2 * radius + 1), dtype=np.float32)
        pulse = np.zeros(2 * radius * 64 + 1)
        pulse[::64] = taps
        gain = float(np.linalg.norm(np.convolve(hann, pulse)) / np.linalg.norm(hann))
        result.append((taps, gain))
    return result


FILTERS = _filters()
OFFSETS = np.arange(-7, 9)
_DISTANCE = np.arange(257)[:, None] / 256 - OFFSETS
_WEIGHTS = np.sinc(_DISTANCE) * np.sinc(_DISTANCE / 8)
_WEIGHTS = (_WEIGHTS / _WEIGHTS.sum(axis=1, keepdims=True)).astype(np.float32)


def _interpolate(bins: Complex, position: float) -> Complex:
    """Sample a phase-centred Hann spectrum between bins using windowed sinc."""
    indices = int(position) + OFFSETS
    weights = _WEIGHTS[round((position - int(position)) * 256)]
    return bins[:, indices % bins.shape[1]] @ weights


def _cancel(batch: Batch, i: int, position: float, signal: Complex, noise: float) -> Complex:
    """Remove a much stronger neighbour's symmetric AM/keying sidebands."""
    lo = max(0, i - 10)
    j = lo + int(batch.power[lo:i + 11].argmax())
    if abs(i - j) < 3 or not 0 < j < len(batch.power) - 1:
        return signal
    if batch.power[j] < 16 * max(noise ** 2, batch.power[i]):
        return signal

    # Estimate the neighbour's fractional bin from the Hann main lobe.
    left, middle, right = np.sqrt(batch.power[j - 1:j + 2])
    center = j + float(2 * (right - left) / (left + 2 * middle + right))
    mirror = 2 * center - position
    if not 0 <= mirror < len(batch.power):
        return signal
    carrier = _interpolate(batch.bins, center)
    opposite = _interpolate(batch.bins, mirror)
    # A real keyed envelope gives conjugate sidebands in the carrier's
    # phase frame. Ignore a busy opposite channel and unreliable phase.
    strength = np.abs(carrier)
    valid = (strength > 5 * noise) & (np.abs(opposite) < 0.4 * strength)
    image = np.conj(opposite) * (carrier / np.maximum(strength, noise)) ** 2
    residual = signal - image
    # Reject an unrelated stronger signal on the other side. Compare over
    # the whole block because the two signals can momentarily cancel.
    if np.vdot(opposite, opposite).real > 4 * np.vdot(signal, signal).real:
        return signal
    return np.where(valid & (np.abs(opposite) > 2 * noise), residual, signal)


class Demodulator:
    """Independent carrier oscillator, AFC, phase estimate and filter memory."""

    def __init__(self):
        self.phase = 0.0
        self.tail = np.zeros(2 * RADIUS, dtype=np.complex64)
        self.bandwidth = 0.0
        self.correction = 0.0
        self.locked = False
        self._axis = 1 + 0j

    def process(self, bank: Channelizer, batch: Batch, hz: float, wpm: int) -> tuple[Floats, float]:
        i = bank.index(hz)
        noise = float(batch.floor[i // bank.group])
        position = (hz - bank.band.low_hz) / bank.spacing
        signal = _interpolate(batch.bins, position)
        signal = _cancel(batch, i, position, signal, noise)
        # Downconvert to DC, maintaining oscillator phase across blocks and
        # bin changes. Each bin is already referenced to the frame centre.
        step = (hz - bank.band.center_hz) * STEP
        z = signal * np.exp(-1j * (self.phase + step * TIMES)).astype(np.complex64)
        self.phase = (self.phase + HOPS * step) % tau

        # Phase slope over 8 ms. Limit corrections during a fade and never
        # chase a different carrier outside the current analysis channel.
        energy = float(np.vdot(z, z).real)
        lag = np.vdot(z[:-2], z[2:])
        self.correction = 0.0
        if energy > HOPS * (2 * noise) ** 2 and abs(lag) > 0.45 * energy:
            error = atan2(lag.imag, lag.real) / (2 * STEP)
            if abs(error) <= 22:
                self.correction = max(-3.0, min(3.0, 0.35 * error))

        # Keep the delay constant as WPM changes. Long dots tolerate more
        # coherent integration, fast dots need a wider passband.
        radius = min(RADIUS, max(0, round((0.7 * 1200 / (wpm or 60) - 14) / 8)))
        taps, gain = FILTERS[radius]
        self.bandwidth = 1.5 * bank.spacing * gain ** 2
        data = np.concatenate((self.tail, z))
        self.tail[:] = data[-len(self.tail):]
        base = np.convolve(data[RADIUS - radius:RADIUS + HOPS + radius], taps, 'valid')
        noise *= gain

        # Estimate the carrier phase from the second moment (insensitive to
        # key-up). Project onto that axis when coherent, fall back to envelope
        # detection during a phase reset or acquisition.
        square = np.dot(base, base)
        power = float(np.vdot(base, base).real)
        if power > HOPS * (1.45 * noise) ** 2:
            self.locked = bool(abs(square) > 0.70 * power)
            if self.locked:
                axis = np.sqrt(complex(square) / abs(square))
                self._axis = axis if (axis.conjugate() * base.sum()).real >= 0 else -axis
        if self.locked:
            return np.maximum((base * np.complex64(self._axis.conjugate())).real, 0), noise
        return np.abs(base), noise
