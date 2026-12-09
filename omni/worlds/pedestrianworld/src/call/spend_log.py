# the spend log of a Pedestrian world call, one tab-separated row per billed (offline: simulated) item (Smart home world's SpendLog, ported)
from __future__ import annotations

from pathlib import Path


class SpendLog:
    """Appends ``stage, what, usd`` rows to ``path`` and keeps the running total of this process."""

    def __init__(self, path: Path, stage: str) -> None:
        self.path = Path(path)
        self.stage = stage
        self.total = 0.0

    def add(self, what: str, usd: float) -> None:
        self.total += usd
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        with self.path.open("a") as f:
            if new:
                f.write("stage\twhat\tusd\n")
            f.write(f"{self.stage}\t{what}\t{usd:.6f}\n")
