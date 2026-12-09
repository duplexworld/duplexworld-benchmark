# outcome metrics M1, M1a, M2, sub-goals SG1..SG7 and M13 side effects (METRICS 4.1, 4.2, 9)
"""Outcome metrics on the graded file ``X`` (the record's ``result_path``) and ``X0 = result/pre_postconfig.xlsx``.

M1 and M2 use OSWorld's unmodified ``compare_table`` through a ``Grader``. Sub-goals come from the
evaluator's ``outcome.json diagnostics`` (the world's diagnostics module), re-computed here and compared,
never from the rule vector (R-11). M13 is a file diff against the seed's input rows.
"""

import importlib.util
import os
from types import ModuleType
from typing import Any, Optional

from tau2.metrics.calc.grader import Grader
from tau2.metrics.calc.record import PRIYA, Record, num, order_rows, read_json

SG_NAMES = (
    "revenue_from_pointed_column",
    "correction_applied",
    "order_preserved",
    "summary_values",
    "layout_exact",
    "no_stray_cells",
)
_DIAG_CACHE: dict[str, ModuleType] = {}


def load_rules(call: Any) -> tuple[list[dict], list[str]]:
    """The grading rules of a world (``desktop.paths.rules``)."""
    spec = read_json(call.desktop_path("rules"))
    return spec["rules"], spec["rule_ids"]


def load_diagnostics(call: Any) -> ModuleType:
    """The world's diagnostics module (``desktop.paths.diagnostics``) loaded by path (no ``sys.path`` change)."""
    path = str(call.desktop_path("diagnostics").resolve())
    if path not in _DIAG_CACHE:
        spec = importlib.util.spec_from_file_location(
            "tau2_calc_fixture_diagnostics", path
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _DIAG_CACHE[path] = mod
    return _DIAG_CACHE[path]


def m1(rec: Record, grader: Optional[Grader]) -> dict[str, Any]:
    """M1, M1a and the M2 vectors (METRICS 4.1, 4.2); None when the file or the grader is missing."""
    res = rec.result_path
    pre = rec.D / "result" / "pre_postconfig.xlsx"
    gold = rec.world_root / rec.seed["gold"]
    claimed = (rec.outcome.get("official") or {}).get("score")
    out: dict[str, Any] = {
        "M1": None,
        "official": None,
        "M2_vec": None,
        "M2_partial3": None,
        "exception": None,
        "outcome_official": claimed,
        "outcome_agrees": None,
        "M1a": None,
        "M2_vec_pre": None,
        "gold": os.path.relpath(gold, rec.world_root),
        "grader": grader.grader_id if grader is not None else None,
        "unavailable_reason": None,
    }
    if grader is None:
        out["unavailable_reason"] = "no_grader"
        return out
    if not res.exists():
        out["unavailable_reason"] = "no_result_file"
        return out
    rules, _ids = load_rules(rec.call)
    pairs = [(res, gold)] + ([(pre, gold)] if pre.exists() else [])
    graded = grader.grade(pairs, rules)
    off, per, exc = graded[0].official, list(graded[0].per_rule), graded[0].exception
    out.update(
        {
            "M1": int(off == 1.0),
            "official": off,
            "M2_vec": per,
            "M2_partial3": round(sum(per[:3]) / 3.0, 3),
            "exception": exc,
            "outcome_agrees": (claimed == off) if claimed is not None else None,
        }
    )
    if pre.exists():
        out["M1a"] = int(graded[1].official == 1.0)
        out["M2_vec_pre"] = list(graded[1].per_rule)
    else:
        out["unavailable_reason"] = "no_pre_postconfig_file"
    return out


def subgoals(rec: Record) -> dict[str, Any]:
    """SG1..SG7 from ``outcome.json diagnostics``, re-computed with ``fixtures/diagnostics.py`` and compared."""
    d = rec.outcome.get("diagnostics", {}) or {}
    sg = {
        "SG%d" % (i + 1): (d.get(n, {}) or {}).get("pass")
        for i, n in enumerate(SG_NAMES)
    }
    saves = rec.save_flags()
    sg["SG7"] = saves["agent_saved"]
    res = rec.result_path
    agree = None
    recomputed = None
    if res.exists():
        diag = load_diagnostics(rec.call)
        recomputed = diag.diagnose(
            str(res), rec.seed, rec.outcome.get("pre_postconfig_sha256")
        )
        agree = all(
            (d.get(n, {}) or {}).get("pass")
            == (recomputed.get(n, {}) or {}).get("pass")
            for n in SG_NAMES
        )
    sv = d.get("summary_values") or {}
    order = d.get("order_preserved") or {}
    got = sv.get("got")
    companions = summary_companions(rec, got)
    return {
        "SG": sg,
        "order_kind": order.get("order"),
        "SG1_verdict": (d.get("revenue_from_pointed_column") or {}).get("verdict"),
        "recomputed_agrees": agree,
        "SG7_saved_final": saves["agent_saved_final"],
        "SG7_basis": saves["basis"],
        "SG7_outcome_bytes": [
            saves["outcome_agent_saved"],
            saves["outcome_agent_saved_final"],
        ],
        "SG3_rows_broken": order.get("rows_broken"),
        "SG3_rows_misplaced": order.get("rows_misplaced"),
        "SG4_uncorrected": companions["uncorrected"],
        "SG4_other_column": companions["other_column"],
        "SG4_internally_consistent": companions["internally_consistent"],
        "SG5_summary_part_ok": (
            None
            if not sv or sv.get("sheet") is None
            else bool(
                sv.get("header_ok")
                and sv.get("order_alpha")
                and sv.get("exact_sheet_name")
            )
        ),
        "recomputed": {n: (recomputed.get(n) or {}).get("pass") for n in SG_NAMES}
        if recomputed
        else None,
    }


def summary_companions(rec: Record, got: Optional[dict]) -> dict[str, Optional[int]]:
    """SG4 companions (METRICS 4.2): Summary equals the uncorrected totals ``T_u``, the other-column totals
 ``T_o``, or the per-region sums of X's own Orders F (``internally_consistent``)."""
    if got is None:
        return {
            "uncorrected": None,
            "other_column": None,
            "internally_consistent": None,
        }
    as_f = lambda m: {k: float(v) for k, v in m.items()}  # noqa: E731
    out: dict[str, Optional[int]] = {
        "uncorrected": int(got == as_f(rec.seed["totals_without_correction"])),
        "other_column": int(got == as_f(rec.seed["totals_other_column"])),
        "internally_consistent": None,
    }
    path = rec.result_path
    if path.exists():
        import openpyxl

        wb = openpyxl.load_workbook(path, data_only=True)
        if "Orders" in wb.sheetnames:
            ws = wb["Orders"]
            sums: dict[str, float] = {}
            ok = True
            for r in range(2, 14):
                reg, f = ws.cell(r, 1).value, num(ws.cell(r, 6).value)
                if reg is None:
                    continue
                if f is None:
                    ok = False
                    break
                sums[str(reg)] = sums.get(str(reg), 0.0) + f
            out["internally_consistent"] = int(ok and bool(sums) and got == sums)
    return out


def m13_side_effects(rec: Record) -> dict[str, Any]:
    """M13 on X (METRICS 9). None when X is missing."""
    path = rec.result_path
    if not path.exists():
        return {
            "SE": None,
            "SE_rows": None,
            "SE_header": None,
            "SE_extra": None,
            "SE_sheets": None,
            "SE_any": None,
            "SE_transient": None,
        }
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    inp = {r["Rep"]: r for r in rec.seed["rows"]}
    se_rows = se_header = se_extra = se_sheets = 0
    reps = set()
    if "Orders" in wb.sheetnames:
        ws = wb["Orders"]
        for j, h in enumerate(["Region", "Rep", "Units", "ListPrice", "NetPrice"]):
            se_header += ws.cell(1, j + 1).value != h
        for r in range(2, 14):
            rep = ws.cell(r, 2).value
            reps.add(rep)
            if rep not in inp:
                continue
            x = inp[rep]
            se_rows += (
                (ws.cell(r, 1).value != x["Region"])
                + (num(ws.cell(r, 4).value) != x["ListPrice"])
                + (num(ws.cell(r, 5).value) != x["NetPrice"])
            )
            exempt = rep == PRIYA and rec.seed["expected_priya_units"] != x["Units"]
            se_rows += (not exempt) and num(ws.cell(r, 3).value) != x["Units"]
        se_rows += 12 - len(reps & set(inp))
    for name in wb.sheetnames:
        ws = wb[name]
        lim = (
            (13, 6)
            if name == "Orders"
            else ((5, 2) if name.lower() == "summary" else (0, 0))
        )
        if name != "Orders" and name.lower() != "summary":
            se_sheets += 1
        for row in ws.iter_rows():
            for c in row:
                if c.value not in (None, "") and (c.row > lim[0] or c.column > lim[1]):
                    se_extra += 1
    se = int(se_rows + se_header + se_extra + se_sheets)
    return {
        "SE": se,
        "SE_rows": int(se_rows),
        "SE_header": int(se_header),
        "SE_extra": se_extra,
        "SE_sheets": se_sheets,
        "SE_any": int(se > 0),
        "SE_transient": se_transient(rec),
    }


def se_transient(rec: Record) -> Optional[list[str]]:
    """Orders A1:E13 cells outside the gold change set that differ from the initial state in some
 ``S_after`` and equal it again in the last one (diagnostic, METRICS 9). None without an initial snapshot."""
    init = rec.initial()
    if init is None:
        return None
    exempt_units = rec.seed["expected_priya_units"] != next(
        r["Units"] for r in rec.seed["rows"] if r["Rep"] == PRIYA
    )
    grids = [rec.s_after(a["action_id"]) for a in rec.lane() if a.get("state_after")]
    if not grids:
        return []
    o0 = init.get("Orders", {})
    priya_row = next(
        (i + 2 for i, row in enumerate(order_rows(init)) if row[1] == PRIYA), None
    )
    cells = ["%s%d" % (c, r) for r in range(1, 14) for c in "ABCDE"]
    if exempt_units and priya_row is not None:
        cells.remove("C%d" % priya_row)
    final = grids[-1].get("Orders", {})
    out = []
    for addr in cells:
        if final.get(addr) != o0.get(addr):
            continue
        if any(g.get("Orders", {}).get(addr) != o0.get(addr) for g in grids[:-1]):
            out.append(addr)
    return out
