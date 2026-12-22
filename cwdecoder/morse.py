"""Adaptive Morse timing from one narrowband envelope."""

from collections import deque
from dataclasses import dataclass
from math import log10

import numpy as np

from .channelizer import STEP_MS, Floats
from .sequence import CODES, LETTERS, WordReader
from .spacing import Spacing
from .validation import KeyingHistory

# Precompute likelihoods over possible dot lengths (10..60 WPM). Timing
# deviations and occasional missing edges get a small outlier probability.
UNITS = np.arange(20, 121)
DURATIONS = np.arange(0, 1000, STEP_MS)[:, None]


def _likelihood(lengths: tuple[int, ...], priors: tuple[float, ...]) -> np.ndarray:
    p = 0.001
    for length, weight in zip(lengths, priors, strict=True):
        expected = UNITS * length
        sigma = 3 + 0.12 * expected
        p = p + weight * np.exp(-0.5 * ((DURATIONS - expected) / sigma) ** 2)
    return np.log(p)


MARK = _likelihood((1, 3), (0.55, 0.45))
GAP = _likelihood((1, 3, 7), (0.62, 0.28, 0.10))
PRIOR = -0.5 * (np.log(UNITS / 40) / 0.65) ** 2


@dataclass
class Filters:
    min_db: int = 12
    max_wpm: int = 40


class CWDecoder:
    """State for one track. Pulse and gap durations are counted in 4 ms hops."""

    def __init__(self, initial_peak: float = 0.0, filters: Filters | None = None):
        self.filters = filters or Filters()
        self.text = ""
        self._peaks: deque[float] = deque(maxlen=8)
        self.wpm = 0
        self.quality = 0
        self._reference = initial_peak
        self._smooth = 0.0
        self._down = False
        self._elapsed = 0
        self._opposite = 0
        self._unit = 40.0
        self.spacing = Spacing()
        self.reader = WordReader()
        self._observations: deque[np.ndarray] = deque(maxlen=48)
        self._word: list[tuple[int, int]] = []
        self.completed = ""
        # Keep word events separate from the rolling transcript. The monitor
        # drains these only after the track has passed automatic validation.
        self.finished_words: deque[tuple[str, int, int, int]] = deque(maxlen=32)
        self._gap_stage = 0
        self.keying = KeyingHistory()
        self._clock_ms = 0

    @property
    def observed_ms(self) -> int:
        first = self.keying.first_ms
        return self._clock_ms - first if first is not None else 0

    def plausible(self) -> bool:
        return self.keying.plausible(self._unit, self.text, self.quality, self.spacing.letter)

    def interference(self) -> bool:
        return self.keying.interference(self.text, self.quality)

    @property
    def too_fast(self) -> bool:
        # A first dot or dash is ambiguous. Wait for several edges before
        # rejecting a track, and keep measuring the full speed range.
        return len(self._observations) >= 7 and self.wpm > self.filters.max_wpm

    @property
    def filter_wpm(self) -> int:
        # A first fast dash can look like a slow dot. Keep the wide filter
        # until there is enough timing evidence to preserve the next gap.
        if not self._down and self._elapsed * STEP_MS >= self.idle_ms:
            return 0
        return self.wpm if len(self._observations) >= 3 else 0

    @property
    def idle_ms(self) -> float:
        return max(1800, 22 * self._unit)

    @property
    def snr(self) -> float:
        """Display the same half-second peak used to keep the signal gate open."""
        return max(self._peaks, default=0.0)

    @property
    def below_threshold(self) -> bool:
        return self.snr < self.filters.min_db

    def _observe(self, likelihood: np.ndarray, ticks: int) -> None:
        sample = likelihood[min(ticks, len(likelihood) - 1)]
        if likelihood is MARK and len(self._word) >= 2 and len(self._observations) >= 12:
            current = int(self._unit) - int(UNITS[0])
            if sample.max() - sample[current] > 3:
                # Check a sudden tempo change against the complete timing
                # of the last three marks, including potentially misread gaps.
                recent = [sample]
                for mark, gap in self._word[-2:]:
                    recent.extend((MARK[mark], GAP[min(gap, len(GAP) - 1)]))
                score = PRIOR + np.sum(recent, axis=0)
                best = int(score.argmax())
                ratio = UNITS[best] / self._unit
                if (score[best] - score[current] > 15 and not 0.75 < ratio < 1.33
                        and all(v.max() - v[best] < 2 for v in recent)):
                    self._observations.clear()
                    self._observations.extend(reversed(recent[1:]))
                    self.spacing = Spacing()
                    self.reader = WordReader()
        self._observations.append(sample)
        score = PRIOR + np.sum(self._observations, axis=0)
        best = int(score.argmax())
        self._unit = float(UNITS[best])
        self.wpm = round(1200 / self._unit)
        # Relative timing fit, deliberately not a calibrated probability.
        fit = [v[best] - v.max() for v in self._observations]
        self.quality = round(100 * np.exp(sum(fit) / len(fit)))

    def _render_word(self, finalize: bool) -> None:
        if self.wpm > self.filters.max_wpm:
            self.text = self.completed.rstrip()
            if finalize:
                self._word.clear()
            return
        # Reclassify uncommitted marks and spaces as the timing estimates improve.
        pending = []
        consumed = 0
        start = 0
        for index, (_, gap) in enumerate(self._word, 1):
            units = gap * STEP_MS / self._unit
            if units >= self.spacing.boundary or index == len(self._word):
                final = finalize or (units >= self.spacing.boundary and len(self.spacing.gaps) >= 2)
                word = self.reader.read(self._word[start:index], self._unit / STEP_MS,
                                        self.spacing.letter, final)
                start = index
                if final:
                    self.completed = (self.completed + word + " ")[-2049:]
                    self.finished_words.append((word, self._clock_ms, self.wpm, self.quality))
                    consumed = index
                else:
                    pending.append(word)
        del self._word[:consumed]
        self.text = (self.completed + " ".join(pending))[-2048:].rstrip()

    def _end_gap(self, ticks: int) -> None:
        ms = ticks * STEP_MS
        units = ms / self._unit
        if not self.keying.pulses:
            return
        if ms >= self.idle_ms:
            self.spacing = Spacing()
            self.reader = WordReader()
            self._observations.clear()
            self.keying = KeyingHistory()
            return
        if units >= 2:
            self.spacing.observe(units)
        elif self._word:
            # Estimate speed from keying and intra-character gaps. Stretched
            # character and word spaces can have a completely different tempo.
            self._observe(GAP, ticks)
        if self._word:
            self._word[-1] = (self._word[-1][0], ticks)
            if units >= 2:
                self._render_word(False)

    def take_words(self, now_ms: int):
        while self.finished_words:
            word, when, speed, fit = self.finished_words.popleft()
            yield word, now_ms - (self._clock_ms - when), speed, fit

    def feed(self, levels: Floats, noise: float) -> bool:
        """Return whether the key was down at any point in this batch."""
        active = False
        peak = max(float(levels.max()), 1e-10)
        # Hold the gate across short fades. Feed silence when closed so a
        # real word can finish and time still advances between transmissions.
        self._peaks.append(20 * log10(peak / noise))
        if self.below_threshold:
            levels = np.zeros_like(levels)
        elif not self._observations:
            self._reference = max(self._reference, peak * 0.8)
        # Follow a fading signal more quickly while there is still keying
        # above the local noise. Hold the reference through word spaces.
        release = 0.977 if 2.5 * noise < peak < 0.85 * self._reference else 0.996
        for value in levels.tolist():
            self._clock_ms += STEP_MS
            # Smooth short key clicks while retaining the gaps at contest speeds.
            # One long pulse might be a slow dot or a fast dash. Preserve
            # short gaps until there is timing evidence from two marks.
            fast = len(self._observations) < 3 or self.wpm >= 45
            alpha = 0.65 if fast else 0.5
            self._smooth += alpha * (value - self._smooth)
            amplitude = self._smooth
            self._reference = max(amplitude, self._reference * release)
            threshold = max(noise * (1.4 if self._down else 2.0),
                            self._reference * (0.45 if self._down else 0.55))
            self._elapsed += 1
            if (amplitude >= threshold) != self._down:
                self._opposite += 1
            else:
                self._opposite = 0
            if self._opposite >= 3:  # suppress glitches shorter than 12 ms
                duration = self._elapsed - self._opposite
                self._elapsed = self._opposite
                self._opposite = 0
                self._down = not self._down
                if self._down:
                    self._end_gap(duration)
                else:
                    start_ms = self._clock_ms - (duration + self._elapsed) * STEP_MS
                    self.keying.record(start_ms, duration * STEP_MS)
                    if 3 <= duration <= 110:
                        self._observe(MARK, duration)
                        self._word.append((duration, 0))
                    self._gap_stage = 0
            active |= self._down
            if not self._down and self._word:
                silence = (self._elapsed - self._opposite) * STEP_MS
                if silence >= self.spacing.flush_after * self._unit or len(self._word) > 160:
                    self._render_word(True)
                elif silence >= 2 * self._unit and self._gap_stage == 0:
                    self._render_word(False)
                    self._gap_stage = 1
        return active
