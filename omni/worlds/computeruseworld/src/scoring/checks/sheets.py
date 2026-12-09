# spreadsheet check kinds: cells, keyed rows, columns, number formats, charts (openpyxl and OSWorld)
"""Spreadsheet checks on a workbook the call left (xlsx; LibreOffice saves it). Cached values unless said
otherwise, as OSWorld reads them. Semantics: docs/SCORING.md, section "Spreadsheets"."""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from ..context import (Ctx, Fail, cell_range, compare_flags, file_needs, header_column, norm_text, param, same_value,
                       sheet_of, workbook)
from ..registry import Outcome, SpecError, check

SHEET = ("file", "sheet", "sheet_index")


def _wb_pair(ctx: Ctx, spec: dict, data_only: bool = True):
    f = param(spec, "file", str)
    return f, workbook(ctx.must(f), data_only)


def _cell_equal(a: Any, b: Any, fa: Any, fb: Any, flags: set, tol: float, values: str) -> bool:
    """Two cells hold the same content: their cached values (numbers within ``tol``), or, when either has no cached
 value and both hold a formula, the same formula text (spaces and case aside); ``values: formulas`` compares the
 formula text (or the value of a cell without one) only."""
    isf = lambda x: isinstance(x, str) and x.startswith("=")  # noqa: E731
    if values == "formulas":
        return same_value(fa, fb, flags | {"text"}, tol) if (isf(fa) or isf(fb)) else same_value(a, b, flags, tol)
    if (a is None or b is None) and isf(fa) and isf(fb):
        return re.sub(r"\s+", "", str(fa)).lower() == re.sub(r"\s+", "", str(fb)).lower()
    return same_value(a, b, flags, tol)


@check("cells_equal", roles=("stage", "rubric"), needs=file_needs("file"),
       params=SHEET + ("cells", "compare", "tolerance", "range", "to", "rest_equals", "values"), required=("file",))
def cells_equal(spec: dict, ctx: Ctx) -> Outcome:
    """Listed cells hold given values, and/or a range equals a reference file's, and/or every other cell of a range
 equals the reference's (``rest_equals``)."""
    f = param(spec, "file", str)
    flags, tol = compare_flags(spec), float(spec.get("tolerance", 0.0))
    if not any(k in spec for k in ("cells", "range", "rest_equals")):
        raise SpecError("cells_equal needs cells, range (with to) or rest_equals")
    wv, wf = workbook(ctx.must(f), True), workbook(ctx.must(f), False)
    ws, wsf = sheet_of(wv, spec), sheet_of(wf, spec)
    bad, notes = [], []
    cells = spec.get("cells") or {}
    if not isinstance(cells, dict):
        raise SpecError("cells is a mapping {cell: value}")
    if cells:
        ctx.ev.labels("%s at the end of the call" % f, "the values the scenario names")
    for ref, want in cells.items():
        got = ws[ref].value
        eq = same_value(got, want, flags, tol)
        ctx.ev.row("%s!%s" % (ws.title, ref), got, want, eq)
        if not eq:
            bad.append("%s is %r, want %r" % (ref, got, want))
    if cells and not bad:
        notes.append("%s as asked" % ", ".join(cells))
    for key in ("range", "rest_equals"):
        if key not in spec:
            continue
        sub = spec[key] if key == "rest_equals" else {"range": spec["range"], "to": spec.get("to", "start"),
                                                      "values": spec.get("values")}
        if not isinstance(sub, dict) or not sub.get("range"):
            raise SpecError("%s needs a range" % key)
        to = sub.get("to") or sub.get("file") or sub.get("path") or "start"
        refp = ctx.ref(to, f)
        rv, rf = workbook(refp, True), workbook(refp, False)
        rs, rsf = sheet_of(rv, spec, "the reference"), sheet_of(rf, spec, "the reference")
        skip = set(str(c).upper() for c in sub.get("except") or []) | (set(cells) if key == "rest_equals" else set())
        values = str(sub.get("values") or "cached").lower()
        if values not in ("cached", "displayed", "formulas"):
            raise SpecError("values is cached, displayed (the cached value) or formulas")
        diff = []
        what = "the start file" if to == "start" else str(to.get("path") if isinstance(to, dict) else to)
        ctx.ev.labels("%s at the end of the call" % f, "%s (%s)" % (what, sub["range"]) if not cells else None)
        for c in cell_range(ws, sub["range"]):
            if c.coordinate in skip:
                continue
            a, b = c.value, rs[c.coordinate].value
            fa, fb = wsf[c.coordinate].value, rsf[c.coordinate].value
            eq = _cell_equal(a, b, fa, fb, flags, tol, values)
            if a is not None or b is not None or not eq:
                show = (lambda v, fv: fv if values == "formulas" and isinstance(fv, str) and fv.startswith("=") else v)
                ctx.ev.row("%s!%s" % (ws.title, c.coordinate), show(a, fa), show(b, fb), eq)
            if not eq:
                diff.append("%s (%r, want %r)" % (c.coordinate, a, b))
        if diff:
            bad.append("%s differs from %s at %d cell(s): %s" % (sub["range"], what, len(diff), ", ".join(diff[:5])))
        else:
            notes.append("%s%s equals %s" % ("the rest of " if key == "rest_equals" else "", sub["range"], what))
    if bad:
        return Outcome(False, "; ".join(bad))
    return Outcome(True, "; ".join(notes))


def _key(v: Any) -> Any:
    return v.isoformat() if isinstance(v, (dt.datetime, dt.date)) else v


def _keyed(ws: Any, key_col: int, col: int) -> dict:
    out = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        if len(r) > key_col and r[key_col] is not None:
            out[_key(r[key_col])] = r[col] if col < len(r) else None
    return out


@check("rows_equal_by_key", roles=("stage", "rubric"), needs=file_needs("file"),
       params=SHEET + ("header", "header_cell", "key_column", "to", "tolerance"), required=("file", "header", "key_column", "to"))
def rows_equal_by_key(spec: dict, ctx: Ctx) -> Outcome:
    """The column headed ``header`` holds, on each row, the number the reference's column holds on the row with
 the same key; same key set, every value within ``tolerance`` (S1's semantics, rows matched by key so a sort
 keeps them). ``header_cell``: a cell such as G1 where the header must be, or ``right_of_table``: the column is
 the first one right of the start file's table (its row-1 headers from A) that holds anything, so it may sit in
 G or after empty columns, never past another filled column."""
    from openpyxl.utils import column_index_from_string, get_column_letter

    f = param(spec, "file", str)
    ws = sheet_of(workbook(ctx.must(f)), spec)
    h = header_column(ws, spec["header"])
    if h is None:
        return Outcome(False, "no column headed %r" % spec["header"])
    hc = str(spec.get("header_cell") or "")
    if hc.lower() == "right_of_table":
        ws0 = sheet_of(workbook(ctx.ref("start", f)), spec, "the start file")
        last = 0
        while ws0.cell(1, last + 1).value not in (None, ""):
            last += 1
        filled = [c for c in range(last + 1, h.column)
                  if any(v not in (None, "") for (v,) in ws.iter_rows(min_col=c, max_col=c, values_only=True))]
        if h.column <= last or filled:
            return Outcome(False, "the column headed %r is at %s, not the first filled column right of the table "
                           "(which ends at %s%s)" % (spec["header"], h.coordinate, get_column_letter(max(last, 1)),
                                                     "; %s holds data" % get_column_letter(filled[0]) if filled else ""))
    elif hc and h.coordinate != hc.upper():
        return Outcome(False, "the column headed %r is at %s, not %s" % (spec["header"], h.coordinate, spec["header_cell"]))
    to = spec["to"] if isinstance(spec["to"], dict) else {"path": spec["to"]}
    g = sheet_of(workbook(ctx.ref(to, f)), {"sheet": to.get("sheet")} if to.get("sheet") else {}, "the reference")
    gh = header_column(g, to.get("header") or spec["header"])
    if gh is None:
        raise SpecError("the reference has no column headed %r" % (to.get("header") or spec["header"]))
    k = column_index_from_string(str(spec["key_column"])) - 1
    a, b = _keyed(ws, k, h.column - 1), _keyed(g, k, gh.column - 1)
    tol = float(spec.get("tolerance", 0.0))
    ctx.ev.labels("the %s column of %s, by key" % (spec["header"], f), "the reference's %s column, by key" % (
        to.get("header") or spec["header"]))
    for x in list(b) + [x for x in a if x not in b]:
        va, vb = a.get(x), b.get(x)
        eq = (x in a and x in b and isinstance(va, (int, float)) and not isinstance(va, bool)
              and isinstance(vb, (int, float)) and abs(va - vb) <= tol)
        ctx.ev.row("key %s" % (x,), va if x in a else "(no row)", vb if x in b else "(no row)", eq)
    if set(a) != set(b):
        extra, miss = sorted(map(str, set(a) - set(b)))[:3], sorted(map(str, set(b) - set(a)))[:3]
        return Outcome(False, "the rows' keys differ from the reference's (extra %s, missing %s)" % (extra, miss))
    bad = [(x, a[x], b[x]) for x in b if not (isinstance(a[x], (int, float)) and not isinstance(a[x], bool)
                                             and isinstance(b[x], (int, float)) and abs(a[x] - b[x]) <= tol)]
    if bad:
        return Outcome(False, "%d of %d rows differ, for example key %s: %r, want %r" % (len(bad), len(b), *bad[0]))
    return Outcome(True, "the %s column (%s) equals the reference on all %d rows, by key, within %g" % (
        spec["header"], h.coordinate, len(b), tol))


@check("sheet_columns_equal", roles=("stage", "rubric"), needs=file_needs("file"),
       params=SHEET + ("columns", "to", "precision", "nothing_outside"), required=("file", "columns", "to"))
def sheet_columns_equal(spec: dict, ctx: Ctx) -> Outcome:
    """OSWorld's sheet_data semantics on some columns: cached values of ``columns`` row by row equal the
 reference's (floats rounded to ``precision``, trailing empty rows dropped); with ``nothing_outside``, no
 non-empty cell outside that range (S1's semantics)."""
    from openpyxl.utils import range_boundaries

    f = param(spec, "file", str)
    ws = sheet_of(workbook(ctx.must(f)), spec)
    to = spec["to"] if isinstance(spec["to"], dict) else {"path": spec["to"]}
    g = sheet_of(workbook(ctx.ref(to, f)), {"sheet": to.get("sheet")} if to.get("sheet") else {}, "the reference")
    cols = str(spec["columns"])
    a, _, b = cols.partition(":")
    try:
        c0, _, c1, _ = range_boundaries("%s1:%s1" % (a, b or a))
    except ValueError:
        raise SpecError("columns %r is not like A:F" % cols)
    prec = int(spec.get("precision", 4))
    n = max(ws.max_row, g.max_row)

    def grid(w):
        out = []
        for r in w.iter_rows(min_row=1, max_row=n, min_col=c0, max_col=c1, values_only=True):
            out.append(tuple(round(v, prec) if isinstance(v, float) else v for v in r))
        while out and all(v is None for v in out[-1]):
            out.pop()
        return out
    ga, gb = grid(ws), grid(g)
    from openpyxl.utils import get_column_letter

    ctx.ev.labels("columns %s of %s" % (cols, f), "the reference's columns %s" % cols)
    for i in range(max(len(ga), len(gb))):
        ra = ga[i] if i < len(ga) else None
        rb = gb[i] if i < len(gb) else None
        ctx.ev.row("row %d (%s to %s)" % (i + 1, get_column_letter(c0), get_column_letter(c1)),
                   list(ra) if ra is not None else "(no row)", list(rb) if rb is not None else "(no row)", ra == rb)
    if ga != gb:
        first = next((i for i, (x, y) in enumerate(zip(ga, gb)) if x != y), min(len(ga), len(gb)))
        return Outcome(False, "columns %s differ from the reference from row %d (%r, want %r)" % (
            cols, first + 1, ga[first] if first < len(ga) else None, gb[first] if first < len(gb) else None))
    if spec.get("nothing_outside"):
        x0, y0, x1, y1 = range_boundaries(str(spec["nothing_outside"]))
        for row in ws.iter_rows():
            for c in row:
                if c.value not in (None, "") and not (x0 <= c.column <= x1 and y0 <= c.row <= y1):
                    return Outcome(False, "%s holds %r, outside %s" % (c.coordinate, c.value, spec["nothing_outside"]))
    return Outcome(True, "columns %s equal the reference row by row%s" % (
        cols, ", nothing outside %s" % spec["nothing_outside"] if spec.get("nothing_outside") else ""))


# ------------------------------------------------------------------ number formats
_CUR_BLOCK = re.compile(r"\[\$([^\]-]*)(?:-[0-9A-Fa-f]+)?\]")
CURRENCY_SYMBOLS = {"USD": ("$", "US$"), "EUR": ("€", "EUR"), "GBP": ("£", "GBP"), "JPY": ("¥", "JPY"),
                    "INR": ("₹", "INR")}


def format_shows(code: str, currency: Any = None, decimals: Any = None, negative_red: Any = None) -> bool:
    """A number format code's first section shows the currency (its symbol bare, quoted, escaped or in a [$..-xxx]
 block; never a prefixed dollar such as HK$ or A$ for USD) with exactly ``decimals`` decimals; ``negative_red``: a
 second section with [RED] (S1's ``usd_two_decimals`` and ``cell_format``, generalized)."""
    sections = (code or "General").split(";")
    first = sections[0]
    if currency is not None:
        syms = CURRENCY_SYMBOLS.get(str(currency).upper(), (str(currency),))
        blocks = [m.group(1) for m in _CUR_BLOCK.finditer(first)]
        rest = _CUR_BLOCK.sub("", first)
        rest_l = re.sub(r'"([^"]*)"', lambda m: m.group(1), rest).replace("\\", "")
        if any(b not in syms for b in blocks if b):
            return False
        if "$" in syms and re.search(r"[A-Za-z]{1,3}\$", rest_l) and not re.search(r"(?<![A-Za-z])US\$", rest_l):
            return False
        if not (any(b in syms for b in blocks) or any(s in rest_l for s in syms)):
            return False
    if decimals is not None:
        body = re.sub(r'"[^"]*"', "", _CUR_BLOCK.sub("", first))
        m = re.search(r"[0#?]\.([0#?]+)", body)
        n = len(m.group(1)) if m and set(m.group(1)) == {"0"} else (0 if not m and re.search(r"[0#]", body) else -1)
        if n != int(decimals):
            return False
    if negative_red:
        if len(sections) < 2 or "[red]" not in sections[1].lower():
            return False
    return True


@check("cell_format", roles=("stage", "rubric"), needs=file_needs("file"),
       params=SHEET + ("range", "header", "currency", "decimals", "negative_red"), required=("file",))
def cell_format(spec: dict, ctx: Ctx) -> Outcome:
    """Every non-empty cell of ``range`` (or of the column under ``header``, rows 2 on) has a number format that
 shows ``currency`` with exactly ``decimals`` decimals (and red negatives when ``negative_red``)."""
    f = param(spec, "file", str)
    ws = sheet_of(workbook(ctx.must(f), False), spec)
    if spec.get("range"):
        cells = [c for c in cell_range(ws, spec["range"]) if c.value is not None]
        where = spec["range"]
    elif spec.get("header"):
        h = header_column(ws, spec["header"])
        if h is None:
            return Outcome(False, "no column headed %r" % spec["header"])
        cells = [ws.cell(row=r, column=h.column) for r in range(2, ws.max_row + 1)]
        cells = [c for c in cells if c.value is not None]
        where = "the %s column" % spec["header"]
    else:
        raise SpecError("cell_format needs range or header")
    if not cells:
        return Outcome(False, "%s holds no value to format" % where)
    want = {k: spec.get(k) for k in ("currency", "decimals", "negative_red") if spec.get(k) is not None}
    if not want:
        raise SpecError("cell_format needs currency, decimals or negative_red")
    bad = [c for c in cells if not format_shows(c.number_format, **want)]
    ctx.ev.labels("the number format of each cell of %s" % where, "a format showing %s" % want)
    badset = {c.coordinate for c in bad}
    for c in cells:
        ctx.ev.row(c.coordinate, c.number_format, want, c.coordinate not in badset)
    if bad:
        return Outcome(False, "%d of %d cells of %s are not formatted %s, for example %s (%r)" % (
            len(bad), len(cells), where, want, bad[0].coordinate, bad[0].number_format))
    return Outcome(True, "all %d cells of %s are formatted %s (%r)" % (len(cells), where, want, cells[0].number_format))


# ------------------------------------------------------------------ charts
def charts(path: Any, ws_spec: dict) -> list[dict]:
    """The charts of a sheet as openpyxl reads them: [{type, refs (values), cats, title, anchor}]."""
    ws = sheet_of(workbook(path, False), ws_spec)
    out = []
    for ch in getattr(ws, "_charts", []):
        refs, cats = [], []
        for s in ch.series:
            v = getattr(getattr(s.val, "numRef", None), "f", None) or getattr(getattr(s.val, "strRef", None), "f", None)
            c = (getattr(getattr(s.cat, "numRef", None), "f", None) or getattr(getattr(s.cat, "strRef", None), "f", None)
                 if s.cat is not None else None)
            refs.append(v or "")
            cats.append(c or "")
        out.append({"type": ch.tagname, "refs": refs, "cats": cats, "title": chart_title(ch), "chart": ch})
    return out


def chart_title(ch: Any) -> Any:
    t = getattr(ch, "title", None)
    try:
        return "".join(r.t for para in t.tx.rich.p for r in (para.r or [])) if t is not None else None
    except AttributeError:
        return None


def ref_columns(ref: str) -> tuple:
    m = re.search(r"!\$?([A-Z]+)\$?\d+(?::\$?([A-Z]+)\$?\d+)?$", ref or "")
    return (m.group(1), m.group(2) or m.group(1)) if m else (None, None)


CHART_TAGS = {"line": "lineChart", "bar": "barChart", "column": "barChart", "pie": "pieChart", "area": "areaChart",
              "scatter": "scatterChart", "doughnut": "doughnutChart", "radar": "radarChart"}


@check("chart", roles=("stage", "rubric"), needs=file_needs("file"),
       params=SHEET + ("values", "categories", "type", "title"), required=("file", "values"))
def chart(spec: dict, ctx: Ctx) -> Outcome:
    """A chart OSWorld's ``load_charts`` reads from the sheet with exactly this series (``values`` and
 ``categories`` references), ``type`` and ``title`` (SheetsWorld's ``chart``)."""
    from ..osworld import run_driver

    f = param(spec, "file", str)
    p = ctx.must(f)
    wb = workbook(p, False)
    ws = sheet_of(wb, spec)
    r = run_driver([{"id": "c", "kind": "load_charts", "file": str(p), "sheet": ws.title,
                     "chart_props": ["type", "title"]}]).get("c") or {}
    if "error" in r:
        return Outcome(False, "OSWorld load_charts: %s" % r["error"])
    got_all = r.get("charts") or {}
    key = "%s,%s" % (spec["values"], spec.get("categories", ""))
    want = {k: spec[k] for k in ("type", "title") if k in spec}
    got = got_all.get(key)
    ctx.ev.labels("the charts OSWorld's load_charts reads from %s" % ws.title, "the chart the scenario names")
    ctx.ev.row("a chart of %s" % key, got if got is not None else "(none; read: %s)" % list(got_all)[:4],
               want or "(any type and title)", got is not None and all(got.get(k) == v for k, v in want.items()))
    if got is not None and all(got.get(k) == v for k, v in want.items()):
        return Outcome(True, "a chart of values %s and categories %s%s" % (
            spec["values"], spec.get("categories"), " (%s)" % want if want else ""), {"charts_read": got_all})
    if got is not None:
        return Outcome(False, "the chart of %s is %s, want %s" % (key, got, want), {"charts_read": got_all})
    return Outcome(False, "no chart of values %s and categories %s (%d chart(s) read: %s)" % (
        spec["values"], spec.get("categories"), len(got_all), list(got_all)[:3]), {"charts_read": got_all})


def chart_matches(path: Any, spec: dict) -> tuple[bool, str]:
    """``chart: {type, values_column}`` with ``not_values_columns``: some chart of the type takes every series'
 values from that column only, and no chart of the sheet takes values from the others (S1's target_used).
 ``not_values_columns: others`` names every column but ``values_column``: any chart that plots another column
 fails it, wherever the agent put that column."""
    c = spec.get("chart") or {}
    if not isinstance(c, dict) or not c.get("values_column"):
        raise SpecError("chart needs values_column (and type)")
    tag = CHART_TAGS.get(str(c.get("type") or "").lower()) if c.get("type") else None
    if c.get("type") and tag is None:
        raise SpecError("chart type %r is not one of %s" % (c["type"], sorted(CHART_TAGS)))
    col = str(c["values_column"]).upper()
    cs = charts(path, spec)
    good = [x for x in cs if (tag is None or x["type"] == tag) and x["refs"]
            and all(ref_columns(r) == (col, col) for r in x["refs"])]
    nv = spec.get("not_values_columns") or []
    if isinstance(nv, str):
        if nv.strip().lower() != "others":
            raise SpecError("not_values_columns is a list of columns or the word others, not %r" % nv)
        bad = [r for x in cs for r in x["refs"] if ref_columns(r) != (col, col)]
    else:
        nots = [str(x).upper() for x in nv]
        bad = [r for x in cs for r in x["refs"] if ref_columns(r)[0] in nots or ref_columns(r)[1] in nots]
    desc = "; ".join("%s of %s" % (x["type"], x["refs"]) for x in cs) or "no chart"
    if good and not bad:
        return True, "a %s takes its values from column %s (charts: %s)" % (good[0]["type"], col, desc)
    if bad:
        return False, "a chart takes values from %s, a column not pointed at (charts: %s)" % (bad[0], desc)
    return False, "no %s takes its values from column %s alone (charts: %s)" % (c.get("type") or "chart", col, desc)


def pivot_fields(ws: Any) -> list:
    """Each pivot table on the sheet, its fields by the source column's header, not its position: rows, columns,
 filters (page fields), data fields (field, function, shown as) and each field's hidden items (their positions in
 the field's own item list, which a column moved elsewhere in the source keeps)."""
    out = []
    for pvt in getattr(ws, "_pivots", None) or []:
        names = [c.name for c in pvt.cache.cacheFields]

        def nm(i: Any) -> str:
            return "(the values)" if i is None or i < 0 else (names[i] if i < len(names) else "#%d" % i)
        hidden = {}
        for i, f in enumerate(pvt.pivotFields):
            h = sorted(it.x for it in (f.items or []) if it.h and it.x is not None)
            if h:
                hidden[nm(i)] = h
        out.append({"rows": [nm(f.x) for f in pvt.rowFields], "columns": [nm(f.x) for f in pvt.colFields],
                    "filters": sorted(nm(f.fld) for f in pvt.pageFields),
                    "data": sorted("%s;%s;%s" % (nm(f.fld), f.subtotal or "sum", f.showDataAs or "normal")
                                   for f in pvt.dataFields),
                    "hidden": hidden})
    return out


@check("pivot_table_fields", roles=("stage", "rubric"), needs=file_needs("file"),
       params=SHEET + ("sheet_any_case", "to"), required=("file", "sheet", "to"))
def pivot_table_fields(spec: dict, ctx: Ctx) -> Outcome:
    """OSWorld's pivot_table rule (row, column, filter and data fields, hidden items) with each field named by its
 source column's header instead of its index, so the pivot holds wherever the agent put the data column. The
 sheet is ``sheet`` (any case with ``sheet_any_case``, default true); ``to`` {path, sheet} is the reference's."""
    f = param(spec, "file", str)
    wb = workbook(ctx.must(f), False)
    want = str(spec["sheet"])
    if spec.get("sheet_any_case", True):
        hits = [n for n in wb.sheetnames if n.strip().lower() == want.strip().lower()]
        if not hits:
            return Outcome(False, "no sheet named %r (sheets %s)" % (want, wb.sheetnames))
        ws = wb[hits[0]]
    else:
        ws = sheet_of(wb, spec)
    to = spec["to"] if isinstance(spec["to"], dict) else {"path": spec["to"]}
    g = sheet_of(workbook(ctx.ref(to, f), False), {"sheet": to.get("sheet")} if to.get("sheet") else {}, "the reference")
    got, ref = pivot_fields(ws), pivot_fields(g)
    if not ref:
        raise SpecError("the reference sheet %s has no pivot table" % g.title)
    ctx.ev.labels("the pivot tables on %s, fields by name" % ws.title, "the reference's, fields by name")
    for k in ("rows", "columns", "filters", "data", "hidden"):
        ctx.ev.row(k, [x[k] for x in got] or "(no pivot table)", [x[k] for x in ref],
                   [x[k] for x in got] == [x[k] for x in ref])
    if not got:
        return Outcome(False, "no pivot table on sheet %s" % ws.title)
    if sorted(map(repr, got)) == sorted(map(repr, ref)):
        return Outcome(True, "the pivot table on %s has the reference's fields by name (rows %s, data %s)" % (
            ws.title, got[0]["rows"], got[0]["data"]))
    diff = [k for k in ("rows", "columns", "filters", "data", "hidden") if [x[k] for x in got] != [x[k] for x in ref]]
    return Outcome(False, "the pivot table on %s differs from the reference in %s: %s, want %s" % (
        ws.title, ", ".join(diff), {k: [x[k] for x in got] for k in diff}, {k: [x[k] for x in ref] for k in diff}))


def anchor_cells(ch: Any) -> tuple:
    from openpyxl.utils import get_column_letter

    a = ch.anchor
    frm, to = a._from, getattr(a, "to", None)
    tl = "%s%d" % (get_column_letter(frm.col + 1), frm.row + 1)
    br = "%s%d" % (get_column_letter(to.col + 1), to.row + 1) if to is not None else None
    return tl, br, frm, to


@check("chart_covers_cell", roles=("stage", "rubric"), needs=file_needs("file"),
       params=SHEET + ("title", "cell"), required=("file", "cell"))
def chart_covers_cell(spec: dict, ctx: Ctx) -> Outcome:
    """A chart (titled ``title`` when given, any case) covers ``cell``: the cell lies between its top-left and
 bottom-right anchor cells (SheetsWorld)."""
    from openpyxl.utils import coordinate_to_tuple

    f = param(spec, "file", str)
    cs = charts(ctx.must(f), spec)
    if spec.get("title"):
        cs = [x for x in cs if norm_text(x["title"]) == norm_text(spec["title"])]
    if not cs:
        return Outcome(False, "no chart%s on the sheet" % (" titled %r" % spec["title"] if spec.get("title") else ""))
    row, col = coordinate_to_tuple(str(spec["cell"]))
    ctx.ev.labels("where each chart%s sits at the end" % (" titled %r" % spec["title"] if spec.get("title") else ""),
                  "the cell it must cover")
    for x in cs:
        tl, br, frm, to = anchor_cells(x["chart"])
        ctx.ev.row("chart %r" % (x["title"] or x["type"]), "%s to %s" % (tl, br), "covers %s" % spec["cell"],
                   to is not None and frm.col + 1 <= col <= to.col + 1 and frm.row + 1 <= row <= to.row + 1)
    for x in cs:
        tl, br, frm, to = anchor_cells(x["chart"])
        if to is not None and frm.col + 1 <= col <= to.col + 1 and frm.row + 1 <= row <= to.row + 1:
            return Outcome(True, "a chart covers %s to %s, so %s is on it" % (tl, br, spec["cell"]))
    return Outcome(False, "no chart covers %s (%s)" % (spec["cell"], ", ".join(
        "%s to %s" % anchor_cells(x["chart"])[:2] for x in cs)))
