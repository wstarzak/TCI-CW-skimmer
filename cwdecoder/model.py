from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True)
class Band:
    center_hz: int
    rate_hz: int

    @property
    def low_hz(self) -> int:
        return self.center_hz - self.rate_hz // 2

    @property
    def high_hz(self) -> int:
        return self.low_hz + self.rate_hz


@dataclass(frozen=True)
class IQBlock:
    band: Band
    samples: NDArray[np.complex64]
