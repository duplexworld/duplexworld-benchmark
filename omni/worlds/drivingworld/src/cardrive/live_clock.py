# C13, the call clock of a California World voice drive: wall time, or wall time sped up for offline tests
"""Wall time, or wall time sped up for offline drives (``SpokenUser`` reads ``scale`` to pace the mic). The shared
harness pattern (DyadWorld's and New York World's call clocks), re-authored here; no cross-world import."""
from __future__ import annotations

import asyncio
import time


class WallClock:
    scale = 1.0

    def __init__(self) -> None:
        self.t0 = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self.t0

    async def sleep(self, s: float) -> None:
        await asyncio.sleep(max(0.0, s))


class ScaledClock:
    """Offline drives: wall time sped up ``scale`` times; sleeps shrink to match."""

    def __init__(self, scale: float = 1.0) -> None:
        if scale <= 0:
            raise ValueError("the clock's scale must be above 0")
        self.scale = float(scale)
        self.t0 = time.monotonic()

    def now(self) -> float:
        return (time.monotonic() - self.t0) * self.scale

    async def sleep(self, s: float) -> None:
        await asyncio.sleep(max(0.0, s) / self.scale)
