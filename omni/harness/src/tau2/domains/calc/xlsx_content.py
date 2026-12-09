# content key of an xlsx (sheet titles, cached values, formulas), so a save compare ignores ZIP stamps
"""``content_key(xlsx)``: sha256 over what a workbook holds, not how it was zipped.

LibreOffice's Ctrl+S on an unchanged workbook rewrites the file with new ZIP member timestamps, so the
bytes (and their sha256) change while every sheet, value, formula and docProps member is the same.
``saved_by_agent`` and ``agent_saved_final`` compared bytes and failed on every live episode (CF4).

The key covers, per sheet in workbook order: the title, and every non-empty cell as ``(address,
cached value, formula)``, where the cached value comes from ``data_only=True`` and the formula is the
cell's value under ``data_only=False`` when it is a formula. Two files with equal keys therefore grade
identically under OSWorld's ``sheet_data`` and ``sheet_name`` rules, and a changed formula is a change
even when its cached value is the same.

``scripts/calcworld/osworld_shim_main.py`` carries a copy (it runs in OSWorld's venv and cannot import
tau2); ``tests/test_calcworld/vm/test_saved_by_content.py`` pins the two equal.
"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any, Union

CONTENT_KEY_VERSION = "xlsx-content-1"


def _cells(ws_values: Any, ws_formulas: Any) -> list[list[Any]]:
    out = []
    for row_v, row_f in zip(ws_values.iter_rows(), ws_formulas.iter_rows()):
        for cv, cf in zip(row_v, row_f):
            f = cf.value
            formula = f if isinstance(f, str) and f.startswith("=") else None
            if cv.value is None and formula is None:
                continue
            out.append([cv.coordinate, cv.value, formula])
    return out


def content_key(src: Union[str, Path, bytes, bytearray]) -> str:
    """sha256 (hex) of the workbook's content; raises on an unreadable workbook."""
    import openpyxl

    def _open(data_only: bool):
        if isinstance(src, (bytes, bytearray)):
            return openpyxl.load_workbook(io.BytesIO(bytes(src)), data_only=data_only)
        return openpyxl.load_workbook(str(src), data_only=data_only)

    wbv, wbf = _open(True), _open(False)
    blob = [CONTENT_KEY_VERSION]
    for wsv, wsf in zip(wbv.worksheets, wbf.worksheets):
        blob.append([wsv.title, _cells(wsv, wsf)])
    text = json.dumps(blob, default=str, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def content_key_or_none(src: Any) -> Any:
    """``content_key`` or None when the input is missing or unreadable."""
    if src is None:
        return None
    try:
        return content_key(src)
    except Exception:  # noqa: BLE001 - a missing or broken file has no content key
        return None
