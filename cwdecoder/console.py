"""Console layout shared by the demo and the radio."""

import numpy as np
from numpy.typing import NDArray
from rich.text import Text

from .bands import FULL, DecodeRange
from .model import Band


def plot(
    band: Band,
    levels: NDArray[np.float64],
    frequencies: list[int],
    bars: int,
    selection: DecodeRange = FULL,
) -> Text:
    width = len(levels)
    view = Text(no_wrap=True, overflow="crop")
    view.append(" dBFS ", "dim")
    rule = Text("-" * width, style="dim")
    if selection.intervals:
        # Keep the absolute scale and use the top rule to show where
        # decoding is enabled, even when the CW portion is very narrow.
        for low, high in selection.overlap(band):
            left = (low - band.low_hz) * width // band.rate_hz
            right = (high - band.low_hz) * width // band.rate_hz
            rule.plain = rule.plain[:left] + "=" * (right - left + 1) + rule.plain[right + 1:]
            rule.stylize("bold black on bright_cyan", left, right + 1)
    view.append(rule)
    view.append("\n")
    # Keep quiet receiver spectra visible while leaving strong signals headroom.
    bottom = min(-100, max(-150, 10 * np.floor(np.median(levels) / 10) - 10))
    top = max(bottom + 60, min(-10, 10 * np.ceil(levels.max() / 10)))
    for db in np.linspace(top, bottom, bars):
        view.append(f"{db:4.0f} |", "dim")
        view.append("".join("#" if on else " " for on in levels >= db),
                    "cyan" if db < -30 else "bright_green")
        view.append("\n")

    marks = [" "] * width
    for hz in frequencies:
        col = (hz - band.low_hz) * width // band.rate_hz
        marks[col] = "^" if marks[col] == " " else "*"
    view.append("      " + "".join(marks) + "\n", "bold yellow")
    left, middle, right = (f"{hz / 1e6:.6f}" for hz in
                           (band.low_hz, band.center_hz, band.high_hz))
    start = (width - len(middle)) // 2
    view.append("  MHz " + left.ljust(start) + middle + right.rjust(width - start - len(middle)))
    return view


def render(
    source: str,
    band: Band,
    levels: NDArray[np.float64],
    rows: dict[int, str],
    height: int,
    selection: DecodeRange = FULL,
) -> Text:
    view = Text(no_wrap=True, overflow="crop")
    view.append("CW  ", "bold cyan")
    view.append(f"{source}   {band.center_hz:,} Hz   {band.rate_hz / 1000:g} kHz span\n",
                "bold")
    if selection.intervals:
        view.append(f"Decode   {selection.status(band)}\n", "cyan")
        height -= 1
    bars = max(3, min(12, height - 7 - max(1, len(rows))))
    view.append(plot(band, levels, list(rows), bars, selection))
    view.append("\n\n  Frequency (Hz)    Decoded text", "bold")
    if not selection.overlap(band):
        view.append("\n  Tune the receiver into range or choose another range.", "yellow")
    elif not rows:
        view.append("\n  No signals acquired yet. Use --mark HZ to pin a decoder.", "dim")
    for hz, transcript in rows.items():
        view.append(f"\n  {hz:>14,}    ", "yellow")
        view.append(transcript[-max(1, len(levels) - 14):] or "--")
    return view
