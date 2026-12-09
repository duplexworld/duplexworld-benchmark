# side-by-side evidence for each check part: what it read from the call beside the ground truth
"""Every check part writes its evidence (CONTRACT.md section 11, "Side-by-side evidence"): the region or object it read
from the call's end state or log, next to the same region or object of the ground truth, with each difference marked,
so the call page can show the verdict for checking by eye.

Reconstructed by INT from every caller in src/scoring. The shape ``Evidence.to_dict`` returns::

 {"part": <kind or OSWorld func>, "pass": True | False | None, "note": <the verdict's note>,
 "model_label": <what the left column is>, "truth_label": <what the right column is>,
 "sources": {"result": [...], "truth": [...]}, # where each side came from
 "rows": [{"key", "model", "truth", "same"}], # same: True, False (a difference) or None (not compared)
 "moments": [{"t", "who", "text"}], # timed lines and tool calls the check read
 "read": [{"what",...}], # files, commands and snapshots it read
 "differences": <number of rows with same False>}

``Muted(ev)`` stops recording while a check scans many items it does not judge one by one. The helpers at the end
(``block``, ``cells``, ``fields``, ``lines``) build SheetsWorld-shaped blocks for a part that returns its own list.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import math
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

DOC_EXT = (".pdf", ".docx", ".pptx")
MAX_ROWS = 400        # rows kept per part (differences first); the count of the rest is noted
MAX_CELL_CHARS = 300


def short(v: Any, n: int = 120) -> str:
    """A value as one line of at most ``n`` characters."""
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: max(0, n - 3)].rstrip() + "..."


def _plain(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, str):
        return short(v, MAX_CELL_CHARS) if len(v) > MAX_CELL_CHARS else v
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in list(v)[:50]]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in list(v.items())[:50]}
    return short(v, MAX_CELL_CHARS)


class Evidence:
    """The running part's side-by-side record. Checks call ``labels``, ``row``, ``moment``, ``source`` and
 ``text_diff``; the call log and the final state report what they read through ``saw``."""

    def __init__(self, model_label: str = "the call's end state", truth_label: str = "the ground truth") -> None:
        self.model_label = model_label
        self.truth_label = truth_label
        self.sources: dict[str, list[str]] = {"result": [], "truth": []}
        self.rows: list[dict] = []
        self.moments: list[dict] = []
        self.read: list[dict] = []
        self.muted = 0
        self.dropped = 0

    # what the two columns are
    def labels(self, model: Optional[str] = None, truth: Optional[str] = None) -> None:
        if model:
            self.model_label = model
        if truth:
            self.truth_label = truth

    def source(self, side: str, text: str, path: Any = None) -> None:
        """Where one side came from (``result`` or ``truth``), with the local file it was read from when there is one."""
        entry = str(text) if path is None else "%s (%s)" % (text, path)
        if entry not in self.sources.setdefault(side, []):
            self.sources[side].append(entry)

    # the comparison itself
    def row(self, key: Any, model: Any, truth: Any, same: Optional[bool], **extra: Any) -> None:
        if self.muted:
            return
        if len(self.rows) >= MAX_ROWS and same is not False:
            self.dropped += 1
            return
        r = {"key": str(key), "model": _plain(model), "truth": _plain(truth),
             "same": None if same is None else bool(same)}
        r.update({k: _plain(v) for k, v in extra.items()})
        self.rows.append(r)

    def moment(self, t: Optional[float], who: str, text: Any) -> None:
        if self.muted:
            return
        self.moments.append({"t": None if t is None else round(float(t), 3), "who": str(who), "text": short(text, 400)})

    def text_diff(self, name: str, model_text: str, truth_text: str, context: int = 1) -> None:
        """Two texts line by line: each changed line a row (model line beside truth line), equal lines omitted."""
        a, b = (model_text or "").splitlines(), (truth_text or "").splitlines()
        sm = difflib.SequenceMatcher(a=b, b=a, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            for k in range(max(i2 - i1, j2 - j1)):
                tl = b[i1 + k] if i1 + k < i2 else "(no line)"
                ml = a[j1 + k] if j1 + k < j2 else "(no line)"
                self.row("%s line %d" % (name, (j1 + k + 1) if j1 + k < j2 else (i1 + k + 1)), ml, tl, False)

    def saw(self, what: str, **kw: Any) -> None:
        if self.muted:
            return
        if what == "moment":
            self.moment(kw.get("t"), kw.get("who", ""), kw.get("text"))
            return
        entry = {"what": what}
        entry.update({k: (str(v) if isinstance(v, Path) else _plain(v)) for k, v in kw.items()})
        if entry not in self.read:
            self.read.append(entry)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def to_dict(self, part: Any, note: Any = None, passed: Optional[bool] = None) -> dict:
        label = part
        if isinstance(part, dict):
            label = part.get("kind") or part.get("func") or part.get("id")
            if isinstance(label, list):
                label = "+".join(str(x) for x in label)
        rows = sorted(self.rows, key=lambda r: 0 if r["same"] is False else 1) if len(self.rows) > MAX_ROWS else self.rows
        out = {"part": None if label is None else str(label), "pass": passed, "note": note,
               "model_label": self.model_label, "truth_label": self.truth_label,
               "sources": {k: v for k, v in self.sources.items() if v}, "rows": rows,
               "moments": sorted(self.moments, key=lambda m: (m["t"] is None, m["t"] or 0.0)),
               "read": self.read, "differences": sum(1 for r in self.rows if r["same"] is False)}
        if self.dropped:
            out["rows_not_shown"] = self.dropped
        return out


@contextmanager
def Muted(ev: Optional[Evidence]) -> Iterator[None]:  # noqa: N802 - used as a context manager class
    """Record nothing inside (a scan of many items the check does not judge one by one)."""
    if ev is None:
        yield
        return
    ev.muted += 1
    try:
        yield
    finally:
        ev.muted -= 1


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _sheet_pick(idx: Any, wa: Any, wb: Any) -> tuple[Any, Optional[str]]:
    """A compare_table sheet index (an int or RI<n>: the result's n-th; RN<name>; EI<n>, EN<name>: the expected's) as
 (that side's workbook, the sheet's name), the name None when there is no such sheet."""
    if isinstance(idx, int):
        return wa, wa.sheetnames[idx] if idx < len(wa.sheetnames) else None
    side = wa if str(idx)[:1] == "R" else wb
    if str(idx)[1:2] == "I":
        n = int(str(idx)[2:])
        return side, side.sheetnames[n] if n < len(side.sheetnames) else None
    name = str(idx)[2:]
    return side, name if name in side.sheetnames else None


def files_side_by_side(ev: Evidence, label: str, a: Optional[Path], b: Optional[Path],
                       doc_text: Optional[Callable[[Path], Optional[str]]] = None, sheets: Optional[list] = None) -> None:
    """Two files compared for the evidence: workbooks cell by cell (differing cells, cached values; with ``sheets``,
 only the pairs of sheets a rule names, as compare_table indexes them, else every sheet in file order), documents
 by their text, text files line by line, anything else by size and hash."""
    if a is None or b is None:
        ev.row(label, a.name if a else "(no file)", b.name if b else "(no file)", False if (a is None) != (b is None) else None)
        return
    ev.source("result", "%s: %s" % (label, a.name))
    ev.source("truth", "%s: %s" % (label, b.name))
    suf_a, suf_b = a.suffix.lower(), b.suffix.lower()
    if suf_a in (".xlsx", ".xlsm") and suf_b in (".xlsx", ".xlsm"):
        try:
            import openpyxl

            wa = openpyxl.load_workbook(a, data_only=True, read_only=True)
            wb = openpyxl.load_workbook(b, data_only=True, read_only=True)
            todo = list(enumerate(zip(wa.worksheets, wb.worksheets)))
            if sheets:
                todo = []
                for i, (x, y) in enumerate(sheets):
                    bx, nx = _sheet_pick(x, wa, wb)
                    by, ny = _sheet_pick(y, wa, wb)
                    if nx is None or ny is None:
                        ev.row("%s: the sheets the rule names (%s, %s)" % (label, x, y), nx or "(no such sheet)",
                               ny or "(no such sheet)", False)
                        continue
                    todo.append((i, (bx[nx], by[ny])))
            for i, (sa, sb) in todo:
                ga = {c.coordinate: c.value for row in sa.iter_rows() for c in row if getattr(c, "value", None) is not None}
                gb = {c.coordinate: c.value for row in sb.iter_rows() for c in row if getattr(c, "value", None) is not None}
                for coord in sorted(set(ga) | set(gb), key=lambda k: (len(k), k)):
                    va, vb = ga.get(coord), gb.get(coord)
                    same = va == vb or (isinstance(va, (int, float)) and isinstance(vb, (int, float))
                                        and abs(float(va) - float(vb)) <= 1e-9)
                    if not same:
                        ev.row("%s sheet %d (%s / %s) %s" % (label, i + 1, sa.title, sb.title, coord), va, vb, False)
            if not sheets and len(wa.worksheets) != len(wb.worksheets):
                ev.row("%s sheets" % label, len(wa.worksheets), len(wb.worksheets), False)
            return
        except Exception as e:  # noqa: BLE001 - evidence never changes a verdict
            ev.row("%s (unreadable as a workbook: %s)" % (label, short(e, 80)), a.name, b.name, None)
            return
    if suf_a in DOC_EXT and doc_text is not None:
        ta, tb = doc_text(a), doc_text(b)
        if ta is not None and tb is not None:
            ev.text_diff(label, ta, tb)
            return
    try:
        ta, tb = a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8")
        ev.text_diff(label, ta, tb)
        return
    except (UnicodeDecodeError, OSError):
        pass
    ev.row("%s (size, sha256)" % label, "%d bytes, %s" % (a.stat().st_size, _sha(a)[:12]),
           "%d bytes, %s" % (b.stat().st_size, _sha(b)[:12]), _sha(a) == _sha(b))


# ------------------------------------------------------------------ SheetsWorld-shaped blocks (PORT's helpers)


def show(v: Any, digits: Optional[int] = None) -> str:
    """A value as the evidence shows it: "(empty)", a number rounded as it is compared, or the text."""
    if v is None or v == "":
        return "(empty)"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if isinstance(v, float) and digits is not None and math.isfinite(v):
            s = ("%.*f" % (digits, round(v, digits))).rstrip("0").rstrip(".")
            return "0" if s in ("-0", "") else s
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return repr(v) if isinstance(v, float) else str(v)
    return str(v)


def block(kind: str, title: str, left: str, right: str, rows: Iterable[dict]) -> dict:
    return {"kind": kind, "title": title, "left": left, "right": right, "rows": list(rows)}


def cells(title: str, rows: Iterable[dict], left: str = "Final file", right: str = "Answer key") -> dict:
    return block("cells", title, left, right, rows)


def cell_row(key: str, model: Any, truth: Any, same: Optional[bool], model_f: Any = None, truth_f: Any = None,
             digits: Optional[int] = None) -> dict:
    isf = lambda x: x if isinstance(x, str) and x.startswith("=") else None  # noqa: E731
    return {"key": key, "model": show(model, digits), "truth": show(truth, digits), "model_f": isf(model_f),
            "truth_f": isf(truth_f), "same": same}


def fields(title: str, rows: Iterable[dict], left: str = "Final file", right: str = "Wanted") -> dict:
    return block("fields", title, left, right, rows)


def field_row(key: str, model: Any, truth: Any, same: Optional[bool]) -> dict:
    return {"key": key, "model": show(model) if not isinstance(model, str) else (model or "(none)"),
            "truth": show(truth) if not isinstance(truth, str) else (truth or "(none)"), "same": same}


def lines(title: str, rows: Iterable[dict], left: str = "The call", right: str = "") -> dict:
    return block("lines", title, left, right, rows)


def line_row(t: Optional[float], who: str, text: str) -> dict:
    return {"t": None if t is None else round(float(t), 1), "who": who, "text": text}
