"""Morse evidence independent of the strength and speed filters."""

from collections import deque


class KeyingHistory:
    """Keep actual pulse intervals, including gaps the word decoder discards."""

    def __init__(self):
        self.first_ms: int | None = None
        self.pulses: deque[tuple[int, int]] = deque(maxlen=16)

    def record(self, start_ms: int, duration_ms: int) -> None:
        if self.first_ms is None:
            self.first_ms = start_ms
        self.pulses.append((start_ms, duration_ms))

    def periodic(self) -> bool:
        # A run of five equal marks can be a digit. Look for a longer run
        # with both nearly constant widths and nearly constant spacing.
        if len(self.pulses) < 7:
            return False
        recent = list(self.pulses)[-7:]
        widths = [length for _, length in recent]
        periods = [b[0] - a[0] for a, b in zip(recent, recent[1:])]
        return (max(widths) - min(widths) <= max(12, 0.18 * min(widths))
                and max(periods) - min(periods) <= max(12, 0.10 * min(periods)))

    def plausible(self, unit_ms: float, text: str, quality: int, letter_gap: float = 3.0) -> bool:
        """Require grouped marks, plausible 1:3 timing and a decoded character."""
        if len(self.pulses) < 4 or quality < 40 or self.periodic():
            return False
        chars = text[-24:].replace(" ", "")[-10:]
        if not chars or sum(c in "ET?" for c in chars) >= 0.9 * len(chars):
            return False

        pulses = list(self.pulses)
        dots = sum(0.5 <= length / unit_ms <= 1.6 for _, length in pulses)
        dashes = sum(2.1 <= length / unit_ms <= 4.0 for _, length in pulses)
        if not dots or not dashes or dots + dashes < 0.75 * len(pulses):
            return False

        gaps = [(b[0] - a[0] - a[1]) / unit_ms for a, b in zip(pulses, pulses[1:])]
        # Ignore word breaks and contest pauses. A real multi-element
        # character must also contain a short gap between its elements.
        short = sum(0.4 <= g <= 1.65 for g in gaps)
        letters = sum(2.1 <= g <= 1.4 * letter_gap for g in gaps)
        return short > 0 and short + letters >= 0.65 * sum(g < 1.67 * letter_gap for g in gaps)

    def interference(self, text: str, quality: int) -> bool:
        """Use stronger evidence for removal than for initial admission."""
        if self.periodic():
            return True
        chars = text[-24:].replace(" ", "")[-10:]
        if len(chars) >= 7 and all(c in "ET?" for c in chars[-7:]):
            return True
        return len(self.pulses) == self.pulses.maxlen and quality < 15
