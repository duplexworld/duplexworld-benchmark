# canonical JSON for metric files, so a re-score of the same record is byte identical
"""``dumps_canonical(obj)``: indented JSON with sorted keys, ASCII only, tuples and sets as lists (sets sorted),
NaN and infinities as null and paths as strings. Every world's scorer writes its metric files with it."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

__all__ = ["canonical", "dumps_canonical"]


def canonical(obj: Any) -> Any:
    """JSON-safe copy: tuples and sets to lists (sets sorted), NaN and infinities to None."""
    if isinstance(obj, dict):
        return {str(k): canonical(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [canonical(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(canonical(v) for v in obj)
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    if isinstance(obj, Path):
        return str(obj)
    return obj


def dumps_canonical(obj: Any) -> str:
    return json.dumps(canonical(obj), indent=1, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n"
