"""Display-only FFT processing. The CW hooks receive the original IQ blocks."""

import numpy as np
from numpy.typing import NDArray


class Spectrum:
    def __init__(self, size: int = 4096):
        self.size = size
        window = np.hanning(size)
        self.window = (window / window.sum()).astype(np.float32)
        self.pending = np.empty(0, dtype=np.complex64)
        self.peak = np.zeros(size)

    def push(self, samples: NDArray[np.complex64]) -> bool:
        """Keep complete FFT windows for this refresh and carry over the tail."""
        data = np.concatenate((self.pending, samples))
        end = len(data) // self.size * self.size
        self.pending = data[end:]
        if end:
            frames = data[:end].reshape(-1, self.size)
            magnitude = np.abs(np.fft.fft(frames * self.window, axis=1))
            np.maximum(self.peak, magnitude.max(axis=0), out=self.peak)
        return bool(end)

    def read(self, width: int) -> NDArray[np.float64]:
        """Take the strongest bin per column so narrow signals remain visible."""
        bins = np.fft.fftshift(self.peak)
        self.peak.fill(0)
        starts = (np.arange(width) * self.size + width - 1) // width
        amplitudes = np.maximum.reduceat(bins, starts)
        return 20 * np.log10(np.maximum(amplitudes, 1e-8))
