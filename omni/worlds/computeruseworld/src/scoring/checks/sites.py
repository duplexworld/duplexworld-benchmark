# site check kind: a local site's /__state answer, read from inside the VM at collection
"""``site_state`` reads one ``/__state`` query of a local site
through in-VM command ``state_query.py``, run at collection. Semantics: docs/SCORING.md, section "Sites"."""

from __future__ import annotations

from typing import Any

from ..context import Ctx, norm_text, param
from ..registry import Need, Outcome, SpecError, check
from ..state import site_command


def _needs(spec: dict, scen: dict) -> list:
    if not spec.get("site") or not spec.get("query"):
        return []
    return [Need("command", command=site_command(str(spec["site"]), str(spec["query"])))]


def rows_of(answer: Any) -> list:
    """The rows of a /__state reply ({"ok", "result"}; a result that is a list, or a mapping with rows)."""
    if isinstance(answer, dict) and "result" in answer:
        if answer.get("ok") is False:
            raise SpecError("the site answered an error: %s" % answer.get("error"))
        answer = answer["result"]
    if isinstance(answer, dict) and isinstance(answer.get("rows"), list):
        return answer["rows"]
    if isinstance(answer, list):
        return answer
    return [answer]


def _num(v: Any) -> Any:
    if isinstance(v, bool):
        return None
    try:
        return float(str(v).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def same_cell(a: Any, b: Any) -> bool:
    """A row's value equals a wanted one: as numbers when both read as numbers (2 and 2.0), else as text (any
 case, spaces collapsed)."""
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        return abs(na - nb) <= 1e-9 * max(1.0, abs(nb))
    return norm_text(a) == norm_text(b)


def _row_has(row: Any, want: dict) -> bool:
    if not isinstance(row, dict):
        return False
    return all(same_cell(row.get(k), v) for k, v in want.items())


@check("site_state", roles=("stage", "rubric"), needs=_needs,
       params=("site", "query", "rows", "rows_at_least", "contains", "none", "equals", "created_during_call"),
       required=("site", "query"))
def site_state(spec: dict, ctx: Ctx) -> Outcome:
    """The query's rows: number ``rows`` (or at least ``rows_at_least``); some row has every column of ``contains``
 (text, any case; a list means each mapping has its own row); no row has every column of ``none``; the result
 equals ``equals`` exactly; with ``created_during_call``, only rows whose ``t_wall`` or ``created_at`` falls in
 the call count."""
    site, query = param(spec, "site", str), param(spec, "query", str)
    rows = rows_of(ctx.state.site(site, query))
    if spec.get("created_during_call"):
        a = ctx.log.epoch_anchor()
        if a is None:
            raise SpecError("created_during_call needs the record's wall-clock anchor (t0_epoch)")
        import datetime as dt

        def when(r: dict) -> Any:
            v = r.get("t_wall", r.get("created_at"))
            try:
                return float(v)
            except (TypeError, ValueError):
                try:
                    return dt.datetime.fromisoformat(str(v)).timestamp()
                except ValueError:
                    return None
        end = a + ctx.log.t_end() + 30.0
        rows = [r for r in rows if isinstance(r, dict) and when(r) is not None and a <= when(r) <= end]
    bad = []
    name = str(spec.get("label") or spec.get("what") or query)       # the part's label, else the query itself
    ctx.ev.labels("the %s site's answer to %s at the end" % (site, name), "what the scenario asks")
    ctx.ev.source("result", "%s /__state/sql: %s" % (site, query))
    want = {k: spec[k] for k in ("rows", "rows_at_least", "contains", "none", "equals") if spec.get(k) is not None}
    ctx.ev.row("rows (%d)" % len(rows), rows[:5], want, None)
    if "equals" in spec:
        got = ctx.state.site(site, query)
        got = got.get("result") if isinstance(got, dict) and "result" in got else got
        if got != spec["equals"]:
            bad.append("the answer is %r, want %r" % (got, spec["equals"]))
    if spec.get("rows") is not None and len(rows) != int(spec["rows"]):
        bad.append("%d row(s), want %s" % (len(rows), spec["rows"]))
    if spec.get("rows_at_least") is not None and len(rows) < int(spec["rows_at_least"]):
        bad.append("%d row(s), want at least %s" % (len(rows), spec["rows_at_least"]))
    cont = spec.get("contains")
    for want in (cont if isinstance(cont, list) else [cont] if cont else []):
        if not any(_row_has(r, want) for r in rows):
            bad.append("no row with %s" % want)
    if spec.get("none") and any(_row_has(r, spec["none"]) for r in rows):
        bad.append("a row has %s" % spec["none"])
    ctx.ev.row("the verdict", "; ".join(bad) or "as asked", want, not bad)
    if bad:
        return Outcome(False, "%s %s: %s" % (site, name, "; ".join(bad)))
    return Outcome(True, "%s %s: %d row(s) as asked" % (site, name, len(rows)))
