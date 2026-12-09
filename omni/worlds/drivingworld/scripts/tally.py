#!/usr/bin/env python3
# tally the results ledger: Pass@k and Pass^k per task and level, and the stage and cue rates by level
"""Tally the results ledger written by ``scripts/audit_call.py --tsv``.

Usage::

    $PY scripts/tally.py [--ledger experiments/results/results.tsv] [--json]

Only counted rows are used (counts=yes): a call our side spoiled is left out and rerun under a new name. When the
ledger holds two rows for the same task and run name, the later one is the one used.

- Pass@k and Pass^k per task, where k is that task's number of counted runs: Pass@k is yes when any run passed,
  Pass^k is yes when all k passed (the pass^k of tau-bench). Per level the two are the share of that level's tasks with
  a yes.
- Stage and cue rates by level: the share of stages held and of cues held (the ledger's stages and cues columns).
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("drive_audit_call", Path(__file__).resolve().parent / "audit_call.py")
audit_call = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit_call)

LEVELS = ["Easy", "Medium", "Hard"]


def stage_cue(row: dict) -> tuple:
    """The row's stage and cue strings ('YYn'), read again from its record's outcome.json when the ledger has none."""
    st, cu = row.get("stages") or "", row.get("cues") or ""
    if (not st or st == "-") and row.get("record") and Path(row["record"], "outcome.json").is_file():
        st, cu = audit_call.results(audit_call.Record(Path(row["record"])))
    return st.strip("-"), cu.strip("-")


def rate(held: int, of: int) -> dict:
    return {"held": held, "of": of, "rate": round(held / of, 3) if of else None}


def tally(ledger: Path) -> dict:
    rows = [r for r in audit_call.read_ledger(ledger) if r.get("counts") == "yes"]
    tasks = collections.OrderedDict()
    for r in rows:
        level = audit_call.scenario_header(r["task"])["level"] or r.get("level") or "?"
        t = tasks.setdefault(r["task"], {"task": r["task"], "level": level, "runs": []})
        st, cu = stage_cue(r)
        t["runs"].append({"run": r["run"], "pass": r.get("verdict") == "pass", "stages": st, "cues": cu})
    per_task = []
    for t in tasks.values():
        k, n = len(t["runs"]), sum(x["pass"] for x in t["runs"])
        per_task.append({"task": t["task"], "level": t["level"], "k": k, "passed": n, "pass_at_k": n > 0, "pass_hat_k": n == k})
    per_level, rates = {}, {}
    for lv in LEVELS + sorted({p["level"] for p in per_task} - set(LEVELS)):
        ts = [p for p in per_task if p["level"] == lv]
        if ts:
            per_level[lv] = {"tasks": len(ts), "runs": sum(p["k"] for p in ts),
                             "pass_at_k": round(sum(p["pass_at_k"] for p in ts) / len(ts), 3),
                             "pass_hat_k": round(sum(p["pass_hat_k"] for p in ts) / len(ts), 3)}
            runs = [x for t in tasks.values() if t["level"] == lv for x in t["runs"]]
            rates[lv] = {"calls": len(runs),
                         "stages": rate(sum(x["stages"].count("Y") for x in runs), sum(len(x["stages"]) for x in runs)),
                         "cues": rate(sum(x["cues"].count("Y") for x in runs), sum(len(x["cues"]) for x in runs))}
    return {"ledger": str(ledger), "counted_runs": len(rows), "tasks": per_task, "levels": per_level, "rates": rates}


def pct(r: dict) -> str:
    return "-" if r["rate"] is None else f"{r['held']}/{r['of']} {100 * r['rate']:.0f}%"


def text(t: dict) -> str:
    out = [f"tally from {t['ledger']}: {t['counted_runs']} counted runs, {len(t['tasks'])} tasks", "",
           "Per task (k = counted runs; Pass@k any passed, Pass^k all passed)",
           f"  {'task':<16}{'level':<8}{'k':>3}{'passed':>8}  {'Pass@k':<8}{'Pass^k':<8}"]
    for p in t["tasks"]:
        out.append(f"  {p['task']:<16}{p['level']:<8}{p['k']:>3}{p['passed']:>8}  {'yes' if p['pass_at_k'] else 'no':<8}"
                   f"{'yes' if p['pass_hat_k'] else 'no':<8}")
    out += ["", "Per level (share of tasks)", f"  {'level':<8}{'tasks':>6}{'runs':>6}  {'Pass@k':>7}{'Pass^k':>8}"]
    for lv, v in t["levels"].items():
        out.append(f"  {lv:<8}{v['tasks']:>6}{v['runs']:>6}  {100 * v['pass_at_k']:>6.0f}%{100 * v['pass_hat_k']:>7.0f}%")
    out += ["", "Stages and cues held, by level", f"  {'':<10}{'calls':>6}  {'stages':<14}{'cues':<14}"]
    for lv, v in t["rates"].items():
        out.append(f"  {lv:<10}{v['calls']:>6}  {pct(v['stages']):<14}{pct(v['cues']):<14}")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Tally the results ledger (counted rows only).")
    ap.add_argument("--ledger", type=Path, default=audit_call.LEDGER)
    ap.add_argument("--json", action="store_true", help="print a JSON blob instead of the tables")
    args = ap.parse_args(argv)
    if not args.ledger.is_file():
        print(f"no ledger at {args.ledger}; write one with scripts/audit_call.py --tsv")
        return 1
    t = tally(args.ledger)
    print(json.dumps(t, indent=1) if args.json else text(t))
    return 0


if __name__ == "__main__":
    sys.exit(main())
