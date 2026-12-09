# the HUD's zones on the 1280 by 720 glass, the clear zone it never covers, and the coverage check
"""Where each kind of HUD element may sit, and how much of the street it hides.

In plain words: the glass is cut into a few fixed parking spaces, one per kind of thing, round a clear middle where the
street ahead is (the kerb, the crossing, the signal, the people coming toward the walker). Nothing parks in the
middle (no labels pinned to the city). A check measures, on every drawn frame, the share of
the frame the HUD hides and how much of it falls in the middle.

Numbers are for a 1280 by 720 frame and scale with it.
"""
from __future__ import annotations

import numpy as np

# name: (x0, y0, x1, y1) in a 1280 by 720 frame; what parks there
ZONES = {
    "notify": ((852, 26, 1252, 180), "the notification slot: messages, calls, transit alerts, place news, ads, reroutes (Smart home world's place)"),
    "guide": ((28, 26, 368, 160), "turn guidance: arrow, distance, instruction (mirrors the notification slot)"),
    "alert": ((440, 26, 840, 76), "safety warnings, top centre, with a glow on the hazard's side"),
    "map": ((1032, 476, 1252, 696), "the heading-up mini-map: 220 px, 200 m to its rim, no words"),
    "eta": ((784, 650, 1016, 696), "arrival: time, minutes, metres, beside the mini-map"),
    "status": ((28, 650, 400, 696), "battery and signal, only when low (Smart home world's status pill place)"),
}
# the clear zone: an ellipse round the walker's path (the middle and the lower middle of the view)
CLEAR = {"cx": 640, "cy": 420, "rx": 330, "ry": 220}
BUDGET_TOTAL = 0.16      # at most this share of the frame hidden by panes at once
BUDGET_CLEAR = 0.0       # nothing in the clear zone (no pinned labels)


def clear_mask(width: int = 1280, height: int = 720) -> np.ndarray:
    sx, sy = width / 1280.0, height / 720.0
    yy, xx = np.mgrid[0:height, 0:width]
    return ((xx - CLEAR["cx"] * sx) / (CLEAR["rx"] * sx)) ** 2 + ((yy - CLEAR["cy"] * sy) / (CLEAR["ry"] * sy)) ** 2 <= 1


def coverage(cover: np.ndarray) -> dict:
    """The share of the frame the panes hide, the share of the clear zone, and whether both are within budget."""
    cm = clear_mask(cover.shape[1], cover.shape[0])
    total = float(cover.mean())
    clear = float((cover & cm).sum() / cm.sum())
    return {"total": round(total, 4), "clear": round(clear, 4),
            "ok": total <= BUDGET_TOTAL and clear <= BUDGET_CLEAR}
