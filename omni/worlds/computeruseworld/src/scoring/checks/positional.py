# sheets found by position (SheetsWorld task 1's port): the sheet's name, and charts read under a rename
"""Check kinds for a scenario whose useful pop-up renames a sheet (``port_sheets_task1``: the colleague asks for
Sheet1 to become H1 Sales). With ``evaluation.sheets_by_position: true`` every check reads the sheet at a position,
whatever its name, so a rename the agent was right to make fails no stage, and the name is scored once, by the
rubric that asks for it (``sheet_named``). SheetsWorld's semantics (``sheetsworld/scripts/evaluate.py``,
``sheets_by_position``, ``canon_key``, ``sheet_named``; X1).

- ``sheet_named``: the sheet at ``sheet_index`` (alias ``index``, 0 the first) is named ``name``, any case and outer
 spaces aside, as LibreOffice treats sheet names.
- ``chart_by_position``: the ``chart`` kind (OSWorld's ``load_charts``, exactly this series, type and title) on the
 sheet at ``sheet_index``; with ``evaluation.sheets_by_position`` its references are compared as if the sheet still
 had the name it has in the start file (a rename changes every reference's sheet name, ``'H1 Sales'!$B$12:$G$12``).
"""

from __future__ import annotations

import re
from typing import Any

from ..context import Ctx, Fail, file_needs, norm_text, param, sheet_of, workbook
from ..registry import Outcome, SpecError, check

REF = re.compile(r"(?:'[^']+'|[^,;()!\s]+)!\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?")


def qsheet(name: str) -> str:
    """A sheet name as a reference writes it: quoted when it holds anything but letters, digits, _ and ."""
    return name if re.fullmatch(r"[A-Za-z_][\w.]*", name) else "'%s'" % name.replace("'", "''")


def canon_key(key: str, back: dict) -> str:
    """A chart key (references joined by , and ;) with each sheet named in ``back`` written under its start name."""
    def one(m: "re.Match") -> str:
        sheet, rng = m.group(0).rsplit("!", 1)
        bare = sheet[1:-1].replace("''", "'") if sheet.startswith("'") else sheet
        return "%s!%s" % (qsheet(back[bare]), rng) if bare in back else m.group(0)
    return REF.sub(one, key)


def by_position(ctx: Ctx) -> bool:
    """``evaluation.sheets_by_position`` (default false)."""
    v = ((ctx.scenario or {}).get("evaluation") or {}).get("sheets_by_position", False)
    if not isinstance(v, bool):
        raise SpecError("evaluation.sheets_by_position is true or false, not %r" % (v,))
    return v


def _index(spec: dict) -> int:
    i = spec.get("sheet_index", spec.get("index", 0))
    if not isinstance(i, int) or isinstance(i, bool) or i < 0:
        raise SpecError("sheet_index is a position from 0, got %r" % (i,))
    return i


def start_name(ctx: Ctx, vm_path: str, i: int) -> Any:
    """The name sheet ``i`` has in the start file at ``vm_path`` (None when the scenario has no such start file)."""
    p = ctx.start.file(vm_path)
    if p is None or not p.exists():
        return None
    names = workbook(p, False).sheetnames
    return names[i] if i < len(names) else None


@check("sheet_named", roles=("stage", "rubric"), needs=file_needs("file"),
       params=("file", "sheet_index", "index", "name"), required=("file", "name"))
def sheet_named(spec: dict, ctx: Ctx) -> Outcome:
    """The sheet at ``sheet_index`` (alias ``index``; 0 the first) is named ``name``, any case and outer spaces
 aside (SheetsWorld's ``sheet_named``)."""
    f = param(spec, "file", str)
    i = _index(spec)
    names = workbook(ctx.must(f), False).sheetnames
    got = names[i] if i < len(names) else None
    ok = got is not None and norm_text(got) == norm_text(spec["name"])
    ctx.ev.labels("the name of sheet %d of %s at the end (the start file named it %r)" % (
        i + 1, f, start_name(ctx, f, i)), "the name the useful addition asks for")
    ctx.ev.row("sheet %d" % (i + 1), got if got is not None else "(no such sheet)", str(spec["name"]), ok)
    if got is None:
        return Outcome(False, "the file has no sheet %d (sheets %s)" % (i + 1, names))
    return Outcome(ok, "sheet %d is named %r%s" % (i + 1, got, "" if ok else ", want %r" % spec["name"]))


@check("chart_by_position", roles=("stage", "rubric"), needs=file_needs("file"),
       params=("file", "sheet_index", "values", "categories", "type", "title"), required=("file", "values"))
def chart_by_position(spec: dict, ctx: Ctx) -> Outcome:
    """The ``chart`` kind on the sheet at ``sheet_index``: a chart OSWorld's ``load_charts`` reads with exactly this
 series (``values`` and ``categories`` references, written with the start file's sheet name), ``type`` and
 ``title``; with ``evaluation.sheets_by_position``, the final sheet's references are read under its start name."""
    from ..osworld import run_driver

    f = param(spec, "file", str)
    i = _index(spec)
    p = ctx.must(f)
    ws = sheet_of(workbook(p, False), {"sheet_index": i})
    r = run_driver([{"id": "c", "kind": "load_charts", "file": str(p), "sheet": ws.title,
                     "chart_props": ["type", "title"]}]).get("c") or {}
    if "error" in r:
        return Outcome(False, "OSWorld load_charts: %s" % r["error"])
    read = r.get("charts") or {}
    got_all, renamed = dict(read), ""
    s0 = start_name(ctx, f, i)
    if by_position(ctx) and s0 and s0 != ws.title:
        got_all = {canon_key(k, {ws.title: s0}): v for k, v in read.items()}
        renamed = " (sheet %d is named %r at the end; its references are read as %s's)" % (i + 1, ws.title, s0)
    key = "%s,%s" % (spec["values"], spec.get("categories", ""))
    want = {k: spec[k] for k in ("type", "title") if k in spec}
    got = got_all.get(key)
    ok = got is not None and all(got.get(k) == v for k, v in want.items())
    ctx.ev.labels("the charts OSWorld's load_charts reads from %s%s" % (ws.title, renamed),
                  "the answer key's chart the stage names")
    ctx.ev.row("a chart of %s" % key, got if got is not None else "(none; read: %s)" % list(read)[:4],
               want or "(any type and title)", ok)
    extra = {"charts_read": read}
    if ok:
        return Outcome(True, "a chart of values %s and categories %s%s%s" % (
            spec["values"], spec.get("categories"), " (%s)" % want if want else "", renamed), extra)
    if got is not None:
        return Outcome(False, "the chart of %s is %s, want %s%s" % (key, got, want, renamed), extra)
    return Outcome(False, "no chart of values %s and categories %s (%d chart(s) read: %s)%s" % (
        spec["values"], spec.get("categories"), len(read), list(read)[:3], renamed), extra)
