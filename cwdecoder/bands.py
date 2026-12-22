"""Receive-only CW presets from the IARU Region 1 band plans."""

from dataclasses import dataclass

from .model import Band

# Absolute carrier frequencies, in whole Hz, including both endpoints.
# These are listening ranges. Some are shared with other narrowband modes.
CW_BANDS = {
    "2200m": (135_700, 137_800),
    "630m": (472_000, 475_000),
    "160m": (1_810_000, 1_838_000),
    "80m": (3_500_000, 3_570_000),
    "60m": (5_351_500, 5_354_000),
    "40m": (7_000_000, 7_040_000),
    "30m": (10_100_000, 10_130_000),
    "20m": (14_000_000, 14_070_000),
    "17m": (18_068_000, 18_095_000),
    "15m": (21_000_000, 21_070_000),
    "12m": (24_890_000, 24_915_000),
    "10m": (28_000_000, 28_070_000),
    "6m": (50_000_000, 50_100_000),
    "4m": (70_100_000, 70_250_000),
    "2m": (144_025_000, 144_100_000),
    "70cm": (432_000_000, 432_100_000),
}


@dataclass(frozen=True)
class DecodeRange:
    name: str
    intervals: tuple[tuple[int, int], ...] = ()

    @classmethod
    def custom(cls, low: int, high: int) -> "DecodeRange":
        if not 0 < low < high:
            raise ValueError("Use positive Hz with From lower than To.")
        return cls("Custom", ((low, high),))

    def allows(self, hz: int) -> bool:
        return not self.intervals or any(lo <= hz <= hi for lo, hi in self.intervals)

    def overlap(self, band: Band) -> list[tuple[int, int]]:
        low, high = band.low_hz, band.high_hz - 1
        if not self.intervals:
            return [(low, high)]
        return [(max(low, a), min(high, b)) for a, b in self.intervals
                if a <= high and b >= low]

    def status(self, band: Band) -> str:
        if not self.intervals:
            return "Full receiver span"
        active = self.overlap(band)
        if not active:
            return f"{self.name}   Outside receiver span"
        ranges = ", ".join(f"{lo:,} - {hi:,}" for lo, hi in active)
        return f"{self.name}   {ranges} Hz"

    def menu_label(self) -> str:
        if len(self.intervals) != 1:
            return self.name
        (lo, hi), = self.intervals
        return f"{self.name:<10}  {lo:>12,}  -  {hi:>12,} Hz"


FULL = DecodeRange("Full receiver span")
PRESETS = {
    "auto": DecodeRange("Auto CW", tuple(CW_BANDS.values())),
    **{key: DecodeRange(f"{key} CW", (pair,)) for key, pair in CW_BANDS.items()},
}
