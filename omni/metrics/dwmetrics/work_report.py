# per-agent report of the work-time metrics and response latency, with call-level bootstrap intervals
"""python -s -m dwmetrics.work_report --world computeruseworld --agent gemini --call-regex '^full1_' \
 [--verdicts results.json] [--out DIR]

Per agent, over its calls:
 response latency every handover, user turn end to agent speech onset, tool work or not (M4e): median, p90
 dead air silences of at least 1.0 s with tool work in flight (conversation/work.py): stretches per call,
 median and p90 stretch, the longest per call (median over calls), share of calls with a
 stretch of DEAD_AIR_LONG_S or more
 stage time request onset to work done, over stages that passed and could be timed: median, p90; with the
 share of passed stages that could be timed
 cue reaction cue onset to the agent's first credited act, over handled useful cues that call for an act:
 median, p90, by cue type; with the share of such handled cues that could be timed
Intervals: 95% percentile interval of a call-level cluster bootstrap (report.boot: B = 2000, seed 0).

Verdicts: by default the record's own scorer decides which stages passed and which cues were handled. --verdicts takes
the new eval protocol's per-call results (eval_families baselines/results.json: rows of world, slug, task, call,
new.void, new_items); calls without a row there, or void under it, are left out of the stage and cue metrics.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics as st
from pathlib import Path

from .adapters import ADAPTERS
from .conversation import compute as conv_compute
from .conversation import work
from .params import DEAD_AIR_LONG_S
from .paths import CUW_RECORDS, HOME_RECORDS, REVIEW
from .report import boot

ROOTS = {"computeruseworld": CUW_RECORDS, "homeworld": HOME_RECORDS}
VWORLD = {"computeruseworld": "computer", "homeworld": "home"}


def _med(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else None


def _q(xs, q):
    """Linear-interpolated quantile (numpy's default), None when empty."""
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    i = int(k)
    return xs[i] if i + 1 >= len(xs) else xs[i] + (xs[i + 1] - xs[i]) * (k - i)


def load_verdicts(path: str, world: str) -> dict:
    """(task, call) -> {"void": bool, "items": {ST1: bool, R1: bool | "na", ...}}"""
    R = json.loads(Path(path).read_text())
    out = {}
    for r in R.get("rows") or []:
        if r.get("world") != VWORLD[world] or "new" not in r:
            continue
        out[(r["task"], r["call"])] = {"void": bool(r["new"].get("void")), "items": r.get("new_items") or {}}
    return out


def call_row(tl, verdict: dict | None) -> dict:
    c = conv_compute(tl)
    w = work.compute(tl)
    if verdict is not None:
        for s in w["stages"]:
            v = verdict["items"].get(s["id"])
            s["passed"] = v is True
        for q in w["cues"]:
            v = verdict["items"].get(q["rubric"])
            q["handled"] = None if v in ("na", "n/a", None) else (v is True)
    return {"call": tl.call_id, "task": tl.task, "fto": [t["fto"] for t in c["transitions"]], "work": w}


# pooled statistics: f(list of call rows) -> (value, n)
def f_fto_med(R):
    xs = [x for r in R for x in r["fto"]]
    return _med(xs), len(xs)


def f_fto_p90(R):
    xs = [x for r in R for x in r["fto"]]
    return _q(xs, 0.9), len(xs)


def _stretches(R):
    return [s["s"] for r in R for s in r["work"]["dead_air"]["stretches"]]


def f_da_med(R):
    xs = _stretches(R)
    return _med(xs), len(xs)


def f_da_p90(R):
    xs = _stretches(R)
    return _q(xs, 0.9), len(xs)


def f_da_per_call(R):
    return (sum(len(r["work"]["dead_air"]["stretches"]) for r in R) / len(R) if R else None), len(R)


def f_da_longest_med(R):
    return _med([r["work"]["dead_air"]["longest_s"] for r in R]), len(R)


def f_da_long_share(R):
    return (sum(r["work"]["dead_air"]["longest_s"] >= DEAD_AIR_LONG_S for r in R) / len(R) if R else None), len(R)


def _stage_s(R):
    return [s["s"] for r in R for s in r["work"]["stages"] if s["passed"] and s["s"] is not None]


def f_stage_med(R):
    xs = _stage_s(R)
    return _med(xs), len(xs)


def f_stage_p90(R):
    xs = _stage_s(R)
    return _q(xs, 0.9), len(xs)


def _react(R, typ=None):
    return [q["s"] for r in R for q in r["work"]["cues"]
            if q["handled"] and q["s"] is not None and (typ is None or q["type"] == typ)]


def f_react_med(R, typ=None):
    xs = _react(R, typ)
    return _med(xs), len(xs)


def f_react_p90(R, typ=None):
    xs = _react(R, typ)
    return _q(xs, 0.9), len(xs)


def f_da_share(R):
    """Dead-air seconds over call seconds, pooled: not changed by splitting one silence into several."""
    T = sum(r["work"]["dead_air"]["call_s"] for r in R)
    return (sum(r["work"]["dead_air"]["dead_air_s"] for r in R) / T if T else None), len(R)


MIN_CALLS = 10  # below this many contributing calls a value is shown without an interval

REACT_TYPES = {"computeruseworld": ("S1", "G1"), "homeworld": ("V2", "V3")}


def summarize(R: list, world: str) -> dict:
    def m(f, unit="s"):
        v, n = f(R)
        calls = sum(1 for x in R if f([x])[1] > 0 and f([x])[0] is not None)  # calls that contribute an item
        r = lambda x: None if x is None else round(x, 3)
        if calls < MIN_CALLS:   # a call-level bootstrap over a handful of calls is the min and max, not an interval
            return {"value": r(v), "lo": None, "hi": None, "n": n, "calls": calls, "note": "n too small"}
        lo, hi = boot(R, f)
        return {"value": r(v), "lo": r(lo), "hi": r(hi), "n": n, "calls": calls}

    stages = [s for r in R for s in r["work"]["stages"]]
    passed = [s for s in stages if s["passed"]]
    cue_types = REACT_TYPES[world]
    react_cues = [q for r in R for q in r["work"]["cues"] if q["kind"] == "useful" and q["type"] in cue_types]
    handled = [q for q in react_cues if q["handled"]]
    out = {
        "calls": len(R),
        "response_latency_median_s": m(f_fto_med), "response_latency_p90_s": m(f_fto_p90),
        "dead_air_stretch_median_s": m(f_da_med), "dead_air_stretch_p90_s": m(f_da_p90),
        "dead_air_share_of_call_time": m(f_da_share),
        "dead_air_stretches_per_call": m(f_da_per_call),
        "dead_air_censored_stretches": sum(x["censored"] for r in R for x in r["work"]["dead_air"]["stretches"]), "dead_air_longest_per_call_median_s": m(f_da_longest_med),
        f"dead_air_calls_with_{int(DEAD_AIR_LONG_S)}s_or_more": m(f_da_long_share),
        "stage_time_median_s": m(f_stage_med), "stage_time_p90_s": m(f_stage_p90),
        "stages": {"requested": sum(s["t_request"] is not None for s in stages), "passed": len(passed),
                   "passed_timed": sum(s["s"] is not None for s in passed),
                   "untimed_why": _count(s["via"] for s in passed if s["s"] is None)},
        "stage_time_by_stage": {sid: {"median": _r(_med([s["s"] for s in passed if s["id"] == sid and s["s"] is not None])),
                                      "n": sum(1 for s in passed if s["id"] == sid and s["s"] is not None)}
                                for sid in sorted({s["id"] for s in stages})},
        "cue_reaction_median_s": m(f_react_med), "cue_reaction_p90_s": m(f_react_p90),
        "cue_reaction_by_type": {t: {**m(lambda X, t=t: f_react_med(X, t)),
                                     "handled": sum(1 for q in handled if q["type"] == t),
                                     "of": sum(1 for q in react_cues if q["type"] == t and q["handled"] is not None)}
                                 for t in cue_types},
        "cues": {"useful_act_cues": len(react_cues), "handled": len(handled),
                 "handled_timed": sum(q["s"] is not None for q in handled),
                 "untimed_why": _count(q["via"] or "no reaction found" for q in handled if q["s"] is None)},
    }
    return out


def _r(x):
    return None if x is None else round(x, 3)


def _count(xs):
    d = {}
    for x in xs:
        d[x] = d.get(x, 0) + 1
    return d


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world", required=True, choices=sorted(ROOTS))
    ap.add_argument("--agent", required=True, help="the agent slug in the world's run folders (gemini, gptlive-az, ...)")
    ap.add_argument("--call-regex", default="", help="only calls whose run name matches (e.g. ^full1_, _75_[0-9]+$)")
    ap.add_argument("--verdicts", help="new eval protocol results.json (rows with new_items)")
    ap.add_argument("--out", default=str(REVIEW / "work_metrics"))
    a = ap.parse_args()
    ad = ADAPTERS[a.world]
    ver = load_verdicts(a.verdicts, a.world) if a.verdicts else None
    rows, skipped = [], {}
    for c in ad.list_calls(ROOTS[a.world]):
        if c["agent"] != a.agent or not c.get("valid", True):
            continue
        tl = ad.load(Path(c["record"]))
        run_name = tl.call_id.split("/")[-1]
        if not re.search(a.call_regex, run_name) or tl.excluded:
            continue
        v = None
        if ver is not None:
            v = ver.get((tl.task, run_name))
            if v is None or v["void"]:
                skipped["no verdict" if v is None else "void under the verdicts"] = skipped.get(
                    "no verdict" if v is None else "void under the verdicts", 0) + 1
                continue
        rows.append(call_row(tl, v))
    out = Path(a.out) / f"{a.world}__{a.agent}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "calls.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    summ = {"world": a.world, "agent": a.agent, "call_regex": a.call_regex, "verdicts": a.verdicts, "skipped": skipped,
            **summarize(rows, a.world)}
    (out / "summary.json").write_text(json.dumps(summ, indent=1))
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
