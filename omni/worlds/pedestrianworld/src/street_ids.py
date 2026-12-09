# review, the one rule naming a street piece of the 2D map, shared by the 2D build that writes the names and the 3D build that reads them
"""A street centreline cut in two (or more) by the area's edges becomes several ``street`` pieces with one
``physicalid``. The 2D map's lanes name each piece ``<id>`` (its first) or ``<id>/<n>`` (its n-th, in the map's own
order), and every lane feature says which piece it lies on (``of``). The frozen releases carry
those names, so the rule is part of a release's format: the 2D build (``map2d/lanes.py``) and the 3D build
(``city3d/paint.py``) both take it from here, and it changes only with a new release."""
from __future__ import annotations

from typing import Any


class StreetPieceIds:
    """Call it with each street piece's ``id``, in the map's order, for that piece's name."""

    def __init__(self) -> None:
        self.seen: dict[Any, int] = {}

    def __call__(self, raw_id: Any) -> Any:
        n = self.seen[raw_id] = self.seen.get(raw_id, 0) + 1
        return raw_id if n == 1 else f"{raw_id}/{n}"
