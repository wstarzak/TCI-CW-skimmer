"""Learn spacing in units of the sender's current dot duration."""

from collections import deque
from itertools import pairwise
from statistics import median


class Spacing:
    def __init__(self):
        self.gaps: deque[float] = deque(maxlen=20)
        self.letter = 3.0
        self.word = 7.0
        self.boundary = 5.0

    def observe(self, units: float) -> None:
        # Only complete gaps between characters belong in this model. Long
        # receiver pauses must not stretch the estimated word length.
        if not 2 <= units <= 22:
            return
        self.gaps.append(units)
        if len(self.gaps) < 2:
            return

        # Letters usually outnumber words. Seed the shorter group below the
        # median, allowing occasional clipped or missed elements on either side.
        gaps = sorted(self.gaps)
        seed = gaps[int(0.35 * (len(gaps) - 1))]
        # Start near the normal 5-dot midpoint. With stretched letters, scale
        # that midpoint in proportion to the observed letter spacing (3 dots
        # normally). Keep pauses beyond 8.5 dots in the longer group.
        split = max(4.5, min(8.5, 5 * seed / 3))
        if seed <= 4.25:
            split = min(split, 5.5)
        # Some senders stretch letters but keep fairly short word gaps.
        # Accept a closer split only with repeated gaps on both sides, so
        # one unusually slow character cannot break the opening callsign.
        if len(gaps) >= 6 and gaps[-1] < split:
            distance, start = max((b - a, b) for a, b in pairwise(gaps[1:-1]))
            if distance >= 1.5 and start >= 5.5:
                split = start
        letters = [g for g in gaps if g < split]
        if not letters:
            return
        self.letter = min(8.0, max(2.5, median(letters)))
        words = [g for g in gaps if split <= g <= 3.6 * self.letter]
        self.word = median(words) if words else self.letter * 7 / 3
        self.boundary = max(4.25, min(1.9 * self.letter, (self.letter + self.word) / 2))
        # Uneven spacing can put the midpoint of the medians inside a
        # group. In that case use the interval between the two groups.
        if words and not letters[-1] < self.boundary < words[0]:
            self.boundary = (letters[-1] + words[0]) / 2

    @property
    def flush_after(self) -> float:
        # Until the next mark arrives we have only a lower bound on the gap.
        # Allow a stretched letter to finish before emitting an irreversible word.
        if len(self.gaps) == 1 and 4.5 <= self.gaps[0] <= 8.5:
            return 18.0
        return max(9.0, self.boundary + 0.75)
