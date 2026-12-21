"""Clocks: wall time for live runs, a settable simulated clock for historical replay."""
from __future__ import annotations

import time


class WallClock:
    simulated = False

    def now(self) -> float:
        return time.time()


class SimClock:
    simulated = True

    def __init__(self, t: float = 0.0):
        self.t = float(t)

    def now(self) -> float:
        return self.t

    def set(self, t: float) -> None:
        # time never runs backwards inside a replay: this is what makes look-ahead structurally impossible
        if t < self.t - 1e-9:
            raise ValueError(f"SimClock cannot go back in time ({t} < {self.t})")
        self.t = float(t)
