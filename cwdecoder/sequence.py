"""Compare hard timing, element likelihoods and whole-word Morse sequences."""

from collections import deque
from math import log
from statistics import median

CODES = dict(zip(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/?.=,+-",
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. -- -. --- .--. "
    "--.- .-. ... - ..- ...- .-- -..- -.-- --.. ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----. -..-. ..--.. .-.-.- -...- "
    "--..-- .-.-. -....-".split(),
    strict=True,
))
LETTERS = {code: char for char, code in CODES.items()}
PREFIXES = {code[:i] for code in LETTERS for i in range(len(code) + 1)}
UNKNOWN_COST = 3.0
BEAM = 12


class Duration:
    """A rolling, regularized estimate in units of the sender's dot."""

    def __init__(self, nominal: float, spread: float):
        self.nominal = self.center = nominal
        self.spread = self.sigma = spread
        self.history: deque[float] = deque(maxlen=40)

    def update(self, values: list[float]) -> None:
        if not values:
            return
        self.history.extend(values)
        samples = list(self.history)
        # Three prior observations temper the first few noisy edges.
        self.center = median(samples + [self.nominal] * 3)
        mad = median(abs(v - self.center) for v in samples)
        self.sigma = max(self.spread, min(1.6 * self.spread, 1.48 * mad))

    def cost(self, value: float) -> float:
        return 0.5 * ((value - self.center) / self.sigma) ** 2 + log(self.sigma)


def _costs(first: float, second: float, hard_second: bool) -> tuple[float, float]:
    # Retain a small preference for the conventional reading on near ties.
    diff = second - first + (-0.4 if hard_second else 0.4)
    return max(0.0, -diff), max(0.0, diff)


def _sequence(elements) -> str:
    """Keep the lowest negative log likelihood per unfinished Morse prefix."""
    states = {"": (0.0, "")}
    for marks, gaps in elements:
        new = {}
        for prefix, (cost, text) in states.items():
            for symbol, mark_cost in zip(".-", marks):
                if mark_cost > UNKNOWN_COST:
                    continue
                code = prefix + symbol
                if code not in PREFIXES:
                    code = "?"
                for boundary, gap_cost in enumerate(gaps):
                    if gap_cost > UNKNOWN_COST:
                        continue
                    score = cost + mark_cost + gap_cost
                    suffix = code
                    output = text
                    if boundary:
                        suffix = ""
                        output += LETTERS.get(code, "?")
                        if code not in LETTERS:
                            score += UNKNOWN_COST
                    if suffix not in new or score < new[suffix][0]:
                        new[suffix] = score, output
        if len(new) > BEAM:
            new = dict(sorted(new.items(), key=lambda item: item[1][0])[:BEAM])
        states = new
    return states[""][1]


class WordReader:
    """One operator profile per station. Only completed words train it."""

    def __init__(self):
        self.dot = Duration(1.0, 0.27)
        self.dash = Duration(3.0, 0.37)
        self.inner = Duration(1.0, 0.26)
        self.revisions = 0

    def _remove_clicks(self, marks: list[float], gaps: list[float], letter: float) -> None:
        # A narrow click inside one letter space can look like an extra dot.
        # Compare the joint timing of both gaps and the mark with one clean
        # pause. Charge a penalty for discarding any observed mark.
        for i in range(len(marks) - 2, 0, -1):
            if marks[i] > 0.55 * self.dot.center:
                continue
            left, right = gaps[i - 1], gaps[i]
            merged = left + marks[i] + right
            if max(left, right) >= 2.4 or abs(merged - letter) > 0.55:
                continue
            keep = self.dot.cost(marks[i]) + self.inner.cost(left) + self.inner.cost(right)
            if keep > 5.0 + 0.5 * ((merged - letter) / 0.36) ** 2:
                gaps[i - 1] = merged
                del gaps[i]
                del marks[i]

    def read(self, pulses: list[tuple[int, int]], unit: float, letter: float, final: bool) -> str:
        """Read a word in ticks. Re-score all its edges together at completion."""
        marks = [m / unit for m, _ in pulses]
        gaps = [g / unit for _, g in pulses]
        hard = ""
        code = ""
        uncertain = False
        for i, (m, g) in enumerate(zip(marks, gaps)):
            code += "-" if m > 2 else "."
            if g >= 2 or i == len(marks) - 1:
                hard += LETTERS.get(code, "?")
                code = ""
            uncertain |= m < 0.65 or 1.35 < m < 2.4 or 1.35 < g < 2.45
        if not final:
            return hard

        # Learn durations from unambiguous edges, independent of the text
        # chosen by either reader. This also refines the opening of this word.
        self.dot.update([m for m in marks if 0.55 <= m <= 1.4])
        self.dash.update([m for m in marks if 2.2 <= m <= 3.9])
        self.inner.update([g for g in gaps[:-1] if 0.45 <= g <= 1.4])
        if not uncertain:
            return hard

        self._remove_clicks(marks, gaps, letter)
        elements = []
        # Allow a sender using long spaces to occasionally send a normal
        # letter break. Never merge a clear two-letter pause into a long dash.
        letter_center = min(3.3, letter)
        for i, (m, g) in enumerate(zip(marks, gaps)):
            mark = _costs(self.dot.cost(m), self.dash.cost(m), m > 2)
            if i == len(marks) - 1:
                gap = (float("inf"), 0.0)
            else:
                between = 0.5 * ((g - letter_center) / 0.36) ** 2 + log(0.36)
                gap = _costs(self.inner.cost(g), between, g >= 2)
            elements.append((mark, gap))
        best = _sequence(elements)
        if best != hard:
            self.revisions += 1
        return best
