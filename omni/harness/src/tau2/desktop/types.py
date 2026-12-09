# types the desktop-VM harness hands to a world's user: resolved pointable regions and masked user frames
"""Two values cross from the harness to a world's simulated user:

- ``ResolvedRegion``: a pointable screen region the harness resolved at setup (``GeometryService``), in
 0 to 1000 screen units, with the pointer targets of the plot's moves in screen pixels;
- ``UserFrame``: one frame of the user's own screen, already masked, downscaled and JPEG encoded by the
 harness (``UserFrameSelector``), handed in through ``observe_harness(view, user_frames)``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

__all__ = ["ResolvedRegion", "UserFrame"]


@dataclass(frozen=True)
class ResolvedRegion:
    """A region box resolved at setup (written to ``plot_plan.json``).

 ``box_norm`` is ``(x0, y0, x1, y1)`` in 0 to 1000 screen units. ``aim_px``/``wiggle_px`` are the pointer
 targets of the plot's moves in screen pixels; None for regions no move points at.
 """

    name: str
    box_norm: tuple[int, int, int, int]
    sheet: Optional[str]
    aim_px: Optional[tuple[int, int]] = None
    wiggle_px: Optional[tuple[int, int]] = None
    visible: bool = True  # the resolver's ``visible`` flag (setup fails closed on false)
    active_cell: bool = False  # the region's cell is the active cell (setup fails closed for a pointed header)

    def __post_init__(self) -> None:
        box = tuple(int(v) for v in self.box_norm)
        if len(box) != 4 or not (0 <= box[0] <= box[2] <= 1000 and 0 <= box[1] <= box[3] <= 1000):
            raise ValueError(f"ResolvedRegion {self.name!r} box_norm must be x0<=x1, y0<=y1 in 0..1000, got {self.box_norm!r}")
        object.__setattr__(self, "box_norm", box)
        for name in ("aim_px", "wiggle_px"):
            value = getattr(self, name)
            if value is not None:
                pair = tuple(int(v) for v in value)
                if len(pair) != 2:
                    raise ValueError(f"ResolvedRegion.{name} must be (x, y), got {value!r}")
                object.__setattr__(self, name, pair)


@dataclass(frozen=True)
class UserFrame:
    """One user frame, already masked, downscaled and JPEG encoded harness-side."""

    seq: int
    t_capture: float
    jpeg: bytes
    changed_vs_prev: bool

    def __post_init__(self) -> None:
        if not isinstance(self.seq, int) or isinstance(self.seq, bool) or self.seq < 0:
            raise ValueError(f"UserFrame.seq must be an int >= 0, got {self.seq!r}")
        if not math.isfinite(self.t_capture):
            raise ValueError(f"UserFrame.t_capture must be finite, got {self.t_capture!r}")
        if not isinstance(self.jpeg, (bytes, bytearray)) or bytes(self.jpeg[:2]) != b"\xff\xd8":
            raise ValueError("UserFrame.jpeg must be JPEG bytes (SOI marker)")
        if not isinstance(self.changed_vs_prev, bool):
            raise ValueError("UserFrame.changed_vs_prev must be a bool")
