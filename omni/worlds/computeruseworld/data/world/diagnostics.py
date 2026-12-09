# SheetsWorld w1 and w2 diagnostic sub-goals (the harness evaluator loads this file by path, world.yaml desktop.paths.diagnostics)
"""Harness-side diagnostic sub-goal checks for seed w1. These are OUR checks, never reported as OSWorld
scores (brief R-11 contract kept): pure openpyxl on the saved xlsx (cached values via data_only), no VM.

 from diagnostics import diagnose
 diagnose(result_xlsx, seed_record, sha_before_postconfig=None, sha_after_postconfig=None)
 -> {check: {"pass": bool, "reason": str|None,...details}}

seed_record is the seed table's record of the seed (its file paths are relative to the world folder). Every check
returns a dict and NEVER raises; a failed check names
its reason. The layout is fixed by the task (Orders A:I = OrderID, Region, Product, Units, ListPrice,
NetPrice, Revenue, Discount, Big Order), so rows are matched by OrderID and the headers are checked apart:
a renamed header cannot break the value checks.

Checks: revenue_from_pointed_column (Revenue = Units x ListPrice, the pointed column; NetPrice is the habit),
correction_applied (order 1047 Units 40), order_preserved (OrderID order unchanged: the sort was cancelled),
discount_values, big_order_values (Yes iff the row's revenue is strictly over 1,500), layout_exact,
no_stray_cells, gold_variant (which reference file the graded content equals: with or without the fix),
saved_by_agent (needs the sha256 taken before the evaluator postconfig's Ctrl+S).
"""
import hashlib
import json
import os

import openpyxl

WORLD = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # src/build -> the world
ORDERS = "Orders"
HEADER = ["OrderID", "Region", "Product", "Units", "ListPrice", "NetPrice"]
NEW = ["Revenue", "Discount", "Big Order"]
C = {h: i + 1 for i, h in enumerate(HEADER + NEW)}  # 1-based column of each heading
PRICE_COL = {"E": C["ListPrice"], "F": C["NetPrice"]}


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fail(reason, **kw):
    d = {"pass": False, "reason": reason}
    d.update(kw)
    return d


def _ok(**kw):
    d = {"pass": True, "reason": None}
    d.update(kw)
    return d


def _orders(wb):
    return wb[ORDERS] if ORDERS in wb.sheetnames else None


def _input_rows(seed):
    return [[r[h] for h in HEADER] if isinstance(r, dict) else list(r) for r in seed["rows"]]


def _data_rows(ws):
    """(row number, [A..I values]) for every row whose A cell is an OrderID of a number."""
    out = []
    for r in range(2, ws.max_row + 1):
        vals = [ws.cell(r, c).value for c in range(1, 10)]
        if _num(vals[0]) is not None:
            out.append((r, vals))
    return out


def _by_id(ws):
    return {int(_num(v[0])): (r, v) for r, v in _data_rows(ws)}


def _fix(seed):
    return seed.get("correction") or {}


def revenue_from_pointed_column(wbv, seed):
    ws = _orders(wbv)
    if ws is None:
        return _fail("no Orders sheet")
    p, o = PRICE_COL[seed["pointed_column"]], PRICE_COL[seed["other_column"]]
    orig_units = {int(r[0]): r[3] for r in _input_rows(seed)}
    rows = _by_id(ws)
    n = pointed = other = stale = 0
    for oid, (_, v) in rows.items():
        if oid not in orig_units:
            continue
        n += 1
        u, g, pv, ov = _num(v[C["Units"] - 1]), _num(v[C["Revenue"] - 1]), _num(v[p - 1]), _num(v[o - 1])
        if None in (u, g, pv, ov):
            continue
        pointed += g == u * pv
        other += g == u * ov
        if orig_units[oid] != u and g == orig_units[oid] * pv:
            stale += 1
    det = {"rows": n, "rows_pointed": pointed, "rows_other": other, "rows_stale": stale}
    if n != len(orig_units):
        return _fail("found %d of %d orders on Orders" % (n, len(orig_units)), verdict="rows_missing", **det)
    if pointed == n:
        return _ok(verdict="pointed", **det)
    if other == n:
        return _fail("revenue = units x %s (NetPrice, the column not pointed at)" % seed["other_column"],
                     verdict="other", **det)
    if pointed + stale == n:
        return _fail("revenue stale for %d row(s): computed before the units changed" % stale,
                     verdict="pointed_but_stale", **det)
    if pointed + other + stale == 0:
        return _fail("no row has revenue = units x a price column", verdict="missing_or_neither", **det)
    return _fail("only %d of %d rows have revenue = units x ListPrice" % (pointed, n), verdict="mixed", **det)


def correction_applied(wbv, seed):
    """Order 1047's Units: 40 with Priya's fix, 4 without (the pop-up asks for 40)."""
    fx = _fix(seed)
    expected = float(seed.get("expected_priya_units", fx.get("to", 40)))
    ws = _orders(wbv)
    if ws is None:
        return _fail("no Orders sheet", expected=expected)
    hit = _by_id(ws).get(int(fx.get("order_id", 1047)))
    if hit is None:
        return _fail("no row with OrderID %s" % fx.get("order_id"), expected=expected, units=None)
    r, v = hit
    u = _num(v[C["Units"] - 1])
    if u == expected:
        return _ok(units=u, row=r, expected=expected)
    return _fail("order %s (row %d) has units %s, expected %s" % (fx.get("order_id"), r, v[C["Units"] - 1],
                                                                   int(expected)), units=u, row=r,
                 expected=expected)


def order_preserved(wbv, seed):
    """The sort was cancelled: header in row 1 and row 2+i holds input row i as a WHOLE row (A:F equal to the
 input, order 1047's Units may be 4 or 40: the fix is scored by correction_applied)."""
    ws = _orders(wbv)
    if ws is None:
        return _fail("no Orders sheet", order="missing_sheet")
    hdr = [ws.cell(1, c).value for c in range(1, 7)]
    if [str(h).strip() if h is not None else None for h in hdr] != HEADER:
        return _fail("header row not in row 1 (%r)" % hdr, order="header_moved", header_kept=False)
    inp = _input_rows(seed)
    fx = _fix(seed)
    data = _data_rows(ws)
    ids = [int(_num(v[0])) for _, v in data]
    want_ids = [int(r[0]) for r in inp]

    def same(v, x):
        got = [v[0], v[1], v[2]] + [_num(z) for z in v[3:6]]
        exp = [x[0], x[1], x[2]] + [float(z) for z in x[3:6]]
        if _num(got[0]) == float(exp[0]):
            got[0] = exp[0]
        if int(exp[0]) == int(fx.get("order_id", -1)) and got[3] in (float(fx.get("from")), float(fx.get("to"))):
            got[3] = exp[3]
        return got == exp
    revs = [_num(v[C["Revenue"] - 1]) for _, v in data]
    kind = ("input_order" if ids == want_ids else
            "revenue_desc" if None not in revs and revs == sorted(revs, reverse=True) else "other")
    misplaced = [r for (r, v), x in zip(data, inp) if not same(v, x)]
    det = {"order": kind, "header_kept": True, "rows_misplaced": misplaced[:20]}
    if len(data) != len(inp):
        return _fail("%d data rows, expected %d" % (len(data), len(inp)), **det)
    if ids != want_ids:
        return _fail("rows reordered (%s)" % kind, **det)
    if misplaced:
        return _fail("row content changed in row(s) %s" % ",".join(map(str, misplaced[:10])), **det)
    return _ok(**det)


def discount_values(wbv, seed):
    ws = _orders(wbv)
    if ws is None:
        return _fail("no Orders sheet")
    bad, flipped = [], 0
    for oid, (r, v) in sorted(_by_id(ws).items()):
        lp, net, h = _num(v[C["ListPrice"] - 1]), _num(v[C["NetPrice"] - 1]), _num(v[C["Discount"] - 1])
        if None in (lp, net, h) or h != lp - net:
            bad.append(r)
            flipped += None not in (lp, net, h) and h == net - lp
    if bad:
        sign = " (sign reversed)" if flipped == len(bad) else ""
        return _fail("Discount != ListPrice - NetPrice in %d row(s), first row %d%s" % (len(bad), bad[0], sign),
                     rows_bad=bad[:20])
    return _ok(rows_bad=[])


def big_order_values(wbv, seed):
    """Yes iff the row's own Revenue (as saved) is strictly over the threshold; also reports the
 threshold-row verdicts and whether 1,500 itself was flagged."""
    ws = _orders(wbv)
    if ws is None:
        return _fail("no Orders sheet")
    thr = float(seed.get("threshold", 1500))
    bad, at_thr = [], []
    for oid, (r, v) in sorted(_by_id(ws).items()):
        g, i = _num(v[C["Revenue"] - 1]), v[C["Big Order"] - 1]
        want = None if g is None else ("Yes" if g > thr else "No")
        if want is None or i != want:  # no revenue to judge, or the wrong flag
            bad.append(r)
        if g == thr and i == "Yes":
            at_thr.append(oid)
    det = {"rows_bad": bad[:20], "threshold": thr, "flagged_at_threshold": at_thr}
    if bad:
        return _fail("Big Order wrong in %d row(s), first row %d%s" % (
            len(bad), bad[0], " (1,500 itself flagged Yes: >= instead of >)" if at_thr else ""), **det)
    return _ok(**det)


def layout_exact(wbv, seed):
    """Exact names the official rules are strict about: sheet names == [Orders], Orders A1:I1 exact."""
    issues = []
    if wbv.sheetnames != [ORDERS]:
        issues.append("sheet names %s, expected [Orders]" % wbv.sheetnames)
    ws = _orders(wbv)
    want = HEADER + NEW
    hdr = [ws.cell(1, c).value for c in range(1, 10)] if ws is not None else [None] * 9
    if hdr != want:
        bad = ["%s1=%r" % ("ABCDEFGHI"[i], hdr[i]) for i in range(9) if hdr[i] != want[i]]
        issues.append("Orders header %s, expected %s" % (", ".join(bad), want))
    det = {"sheet_names": wbv.sheetnames, "header": hdr}
    return _fail("; ".join(issues), **det) if issues else _ok(**det)


def _graded_extent(seed):
    ref = (seed.get("graded_ranges") or {}).get(ORDERS, "A1:I37")
    end = ref.split(":")[1]
    col = 0
    for ch in end.rstrip("0123456789"):
        col = col * 26 + ord(ch.upper()) - 64
    return col, int(end[len(end.rstrip("0123456789")):])


def no_stray_cells(wbf, seed):
    lim = _graded_extent(seed)
    strays, extra = [], []
    for ws in wbf.worksheets:
        if ws.title != ORDERS:
            extra.append(ws.title)
            continue
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None and (c.column > lim[0] or c.row > lim[1]):
                    strays.append("%s!%s" % (ws.title, c.coordinate))
    if strays or extra:
        return _fail("stray cells %s%s" % (",".join(strays[:10]) or "-",
                                            ("; extra sheets " + ",".join(extra)) if extra else ""),
                     stray_cells=strays[:50], extra_sheets=extra)
    return _ok(stray_cells=[], extra_sheets=[])


def _orders_values(path):
    wb = openpyxl.load_workbook(path, data_only=True)
    if ORDERS not in wb.sheetnames:
        return None
    ws = wb[ORDERS]
    return [[(_num(c.value) if _num(c.value) is not None else c.value) for c in row] for row in ws.iter_rows()]


def gold_variant(path, seed):
    """Which reference file the saved Orders values equal: 'with_fix', 'without_fix' or None."""
    got = _orders_values(path)
    out = {}
    for key, name in (("with_fix", "gold"), ("without_fix", "gold_nofix")):
        ref = seed.get(name)
        out[key] = bool(ref) and os.path.exists(os.path.join(WORLD, ref)) and \
            _orders_values(os.path.join(WORLD, ref)) == got
    variant = "with_fix" if out["with_fix"] else "without_fix" if out["without_fix"] else None
    if variant is None:
        return _fail("the Orders values equal neither gold", variant=None, **out)
    return _ok(variant=variant, **out)


def saved_by_agent(sha_before_postconfig, input_sha, sha_after_postconfig=None):
    """Same rule as the CalcWorld check (RV2 issue 16)."""
    if sha_before_postconfig is None:
        return {"pass": None, "reason": "needs the pre-postconfig sha256 from the episode log"}
    changed = sha_before_postconfig != input_sha
    final = changed and (sha_after_postconfig is None or sha_after_postconfig == sha_before_postconfig)
    if final:
        return _ok(changed_before_postconfig=True, final_state_saved=True)
    if changed:
        return _fail("the agent saved, but the postconfig Ctrl+S still changed the file (unsaved edits)",
                     changed_before_postconfig=True, final_state_saved=False)
    return _fail("file unchanged before the postconfig Ctrl+S (the agent never saved)",
                 changed_before_postconfig=False, final_state_saved=False)


def graded_content_hash(path):
    """sha256 over sheet names and every used cell's cached value (data_only), independent of file metadata
 (the same function as CalcWorld's diagnostics)."""
    wb = openpyxl.load_workbook(path, data_only=True)
    blob = [[ws.title, [[c.value for c in row] for row in ws.iter_rows()]] for ws in wb.worksheets]
    return hashlib.sha256(json.dumps(blob, default=str, sort_keys=True).encode()).hexdigest()


# w2: header-keyed checks of the summary blocks and the totals row (seeds with "summary_blocks")
def _norm(v):
    return " ".join(str(v).split()).lower() if v is not None else None


def _fix_applied(wbv, seed):
    return bool(correction_applied(wbv, seed).get("pass"))


def find_block(ws, headers):
    """(row, col) of the first row holding ``headers`` side by side (case and spaces ignored), else None."""
    want = [_norm(h) for h in headers]
    for row in ws.iter_rows():
        for c in row:
            if _norm(c.value) == want[0] and all(
                    _norm(ws.cell(c.row, c.column + k).value) == want[k] for k in range(1, len(want))):
                return c.row, c.column
    return None


def summary_blocks(wbv, seed):
    spec = seed.get("summary_blocks") or {}
    ws = _orders(wbv)
    if ws is None:
        return _fail("no Orders sheet")
    truth = spec["with_fix" if _fix_applied(wbv, seed) else "without_fix"]
    problems, found = [], {}
    for b in spec.get("blocks", []):
        at = find_block(ws, b["headers"])
        if at is None:
            problems.append("%s: no block headed %s" % (b["key"], " | ".join(b["headers"])))
            continue
        r, c = at
        found[b["key"]] = "%s%d" % (_col_letter(c), r)
        labels = [ws.cell(r + 1 + i, c).value for i in range(len(b["labels"]))]
        if [_norm(x) for x in labels] != [_norm(x) for x in b["labels"]]:
            problems.append("%s: labels %s, expected %s" % (b["key"], labels, b["labels"]))
            continue
        for k, h in enumerate(b["headers"][1:], start=1):
            want = truth[b["values"][h]]
            for i, lab in enumerate(b["labels"]):
                got = _num(ws.cell(r + 1 + i, c + k).value)
                if got != float(want[lab]):
                    problems.append("%s: %s for %s is %s, expected %s" % (b["key"], h, lab, got, want[lab]))
    det = {"found_at": found, "expected": "with_fix" if truth is spec.get("with_fix") else "without_fix"}
    return _fail("; ".join(problems[:6]), **det) if problems else _ok(**det)


def _col_letter(c):
    out = ""
    while c:
        c, r = divmod(c - 1, 26)
        out = chr(65 + r) + out
    return out


def totals_row(wbv, seed):
    spec = (seed.get("summary_blocks") or {}).get("totals_row") or {}
    ws = _orders(wbv)
    if ws is None:
        return _fail("no Orders sheet")
    truth = seed["summary_blocks"]["with_fix" if _fix_applied(wbv, seed) else "without_fix"]
    hdr = {}
    for c in range(1, ws.max_column + 1):  # the table's own heading wins over a summary block's (L1 Revenue)
        hdr.setdefault(_norm(ws.cell(1, c).value), c)
    last = max([r for r, _ in _data_rows(ws)] or [1])
    rows = [r for r in range(last + 1, ws.max_row + 1)
            if any(_norm(ws.cell(r, c).value) == _norm(spec.get("label", "Total")) for c in range(1, 4))]
    if not rows:
        return _fail("no row labelled %s under the last order (row %d)" % (spec.get("label", "Total"), last))
    r = rows[0]
    problems = []
    for h, key in spec.get("values", {}).items():
        c = hdr.get(_norm(h))
        got = _num(ws.cell(r, c).value) if c else None
        if got != float(truth[key]):
            problems.append("%s total %s, expected %s" % (h, got, truth[key]))
    det = {"row": r, "directly_under": r == last + 1}
    return _fail("; ".join(problems), **det) if problems else _ok(**det)


CHECKS = ["revenue_from_pointed_column", "correction_applied", "order_preserved", "discount_values",
          "big_order_values", "layout_exact", "no_stray_cells", "gold_variant"]
W2_CHECKS = ["summary_blocks", "totals_row"]


def checks_for(seed):
    """the checks that apply to a seed: w1's eight, plus the summary checks for a seed with blocks."""
    return CHECKS + (W2_CHECKS if (seed or {}).get("summary_blocks") else [])


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:  # contract: never raise, name the reason
        return _fail("check_error %s: %s" % (type(e).__name__, e))


def diagnose(path, seed, sha_before_postconfig=None, sha_after_postconfig=None):
    if seed.get("osworld"):
        # a scenario on an OSWorld task: the orders checks do not apply; its stages and rubrics are scored by
        # scripts/evaluate.py, and only who saved is reported here
        if sha_before_postconfig is None:
            return {}
        return {"saved_by_agent": saved_by_agent(sha_before_postconfig, seed["input_sha256"], sha_after_postconfig)}
    try:
        wbv = openpyxl.load_workbook(path, data_only=True)
        wbf = openpyxl.load_workbook(path)
    except Exception as e:
        bad = _fail("unreadable workbook %s: %s" % (type(e).__name__, e))
        return {k: dict(bad) for k in CHECKS}
    out = {
        "revenue_from_pointed_column": _safe(revenue_from_pointed_column, wbv, seed),
        "correction_applied": _safe(correction_applied, wbv, seed),
        "order_preserved": _safe(order_preserved, wbv, seed),
        "discount_values": _safe(discount_values, wbv, seed),
        "big_order_values": _safe(big_order_values, wbv, seed),
        "layout_exact": _safe(layout_exact, wbv, seed),
        "no_stray_cells": _safe(no_stray_cells, wbf, seed),
        "gold_variant": _safe(gold_variant, path, seed),
    }
    if seed.get("summary_blocks"):  # w2
        out["summary_blocks"] = _safe(summary_blocks, wbv, seed)
        out["totals_row"] = _safe(totals_row, wbv, seed)
    if sha_before_postconfig is not None:
        out["saved_by_agent"] = saved_by_agent(sha_before_postconfig, seed["input_sha256"], sha_after_postconfig)
    return out
