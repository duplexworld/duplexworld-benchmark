# new HomeWorld rescore call records offline with the independent stage rule (nothing billed)
"""Rescore call records from their saved evidence (``record/stages.json``, ``record/tool_calls.jsonl``).

 $PY scripts/rescore.py RECORD [RECORD...] [--write] [--check-old DIR]

Each stage is scored again with today's task file (``config/scenarios/<id>.yaml``) and ``score.score_stages``:
in a task every stage on its own check. The stage snapshots, the assistant's speech per stage and
the user's fixes are the saved ones; a stage's tool trace is cut at its snapshot time from ``tool_calls.jsonl``. The
cue rubrics (R1 to R3) do not depend on the stages and are kept as they were.

``--write`` keeps the old file as ``stages.pre_independent.json`` (once) and writes the new ``stages.json``, and
updates the ``stages`` block of ``outcome.json`` (old one kept as ``outcome.pre_independent.json``).
``--keep-as TAG`` (the put-back rule): with ``--write``, first keep the current ``stages.json`` and
``outcome.json`` as ``stages.TAG.json`` and ``outcome.TAG.json`` (once), and report "before" from the current file.
``--check-old DIR``: first rescore with the old task files in DIR, chained, and report whether that reproduces the
saved own checks and passes (a check of the method).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from tau2.worlds import activate, load_world

ROOT = Path(__file__).resolve().parents[1]
activate(load_world(ROOT))

from homeworld.overlay import score as sc  # noqa: E402
from homeworld.overlay import stages as S  # noqa: E402


def _rows(p: Path) -> list:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.is_file() else []


def rescore(rec: Path, cfg: dict, old: dict) -> dict:
    trace = list(old.get("trace") or [])
    tt = [float(r["t"]) for r in _rows(rec / "tool_calls.jsonl") if "overlay_ok" in r]
    windows = []
    for i, w in enumerate(old.get("windows") or []):
        w = dict(w)
        if i < len(old["windows"]) - 1 and len(tt) == len(trace) and w.get("t") is not None:
            w["trace"] = trace[:sum(1 for t in tt if t <= float(w["t"]) + 1e-6)]
        else:
            w["trace"] = trace
        windows.append(w)
    final = {"snap": old.get("end") or (windows[-1]["snap"] if windows else {}), "trace": trace, "fixes": list(old.get("fixes") or []),
             "said": " ".join((old.get("asks_said") or {}).values()), "asks_said": old.get("asks_said") or {},
             "snaps": [w.get("snap") for w in windows]}
    return sc.score_stages(cfg, old.get("start") or {}, windows, final)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("records", nargs="+", type=Path)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check-old", type=Path, default=None)
    ap.add_argument("--json", type=Path, default=None, help="write the before/after rows here")
    ap.add_argument("--keep-as", default=None, help="keep the current stages.json and outcome.json as <name>.TAG.json before writing")
    ap.add_argument("--rule", default="independent stages", help="the rule written into stages.json rescored.rule")
    a = ap.parse_args()
    rows = []
    for rec in a.records:
        rec = rec.resolve()
        src = rec / "stages.pre_independent.json" if (rec / "stages.pre_independent.json").is_file() else rec / "stages.json"
        old = json.loads(src.read_text())
        tid = old["scenario"]
        if True:  # the saved evidence of the call (the pre-independent file once it exists)
            cur = json.loads((rec / "stages.json").read_text()) if a.keep_as else old  # before = the file as it stands
            row = {"record": str(rec), "task": tid, "call": rec.parent.name,
                   "before": {"own": [s["own_check"] for s in cur["stages"]], "passed": [s["passed"] for s in cur["stages"]],
                              "held": cur.get("n_stages_passed")}}
            if a.check_old:
                ocfg = S.load_cfg(str(a.check_old / f"{tid}.yaml"))
                ocfg["stage_scoring"] = "chained"
                o = rescore(rec, ocfg, old)
                row["reproduces_old"] = ([s["own_check"] for s in o["stages"]] == row["before"]["own"]
                                         and [s["passed"] for s in o["stages"]] == row["before"]["passed"])
            new = rescore(rec, S.load_cfg(tid), old)
        row["after"] = {"own": [s["own_check"] for s in new["stages"]], "passed": [s["passed"] for s in new["stages"]],
                        "held": new["n_stages_passed"], "vacuous": [s.get("vacuous") for s in new["stages"]],
                        "put_back": {s["id"]: {"changed_any": s["put_back"]["changed_any"], "back": s["put_back"]["back"], "note": s.get("note")}
                                     for s in new["stages"] if s.get("put_back")}}
        rows.append(row)
        print(f"{tid:36s} {rec.parent.name:24s} before {row['before']['held']} {row['before']['passed']}  after {row['after']['held']} "
              f"{row['after']['passed']} vacuous {row['after']['vacuous']}" + (f"  reproduces_old {row.get('reproduces_old')}" if a.check_old else ""))
        if a.write:
            keep = rec / "stages.pre_independent.json"
            if not keep.is_file() and not a.keep_as:  # with --keep-as the evidence file is named by its tag
                shutil.copy2(src, keep)
            if not keep.is_file():
                keep = rec / f"stages.{a.keep_as}.json"
            if a.keep_as:  # keep the files as they stand before this rescore
                for nm in ("stages", "outcome"):
                    if (rec / f"{nm}.json").is_file() and not (rec / f"{nm}.{a.keep_as}.json").is_file():
                        shutil.copy2(rec / f"{nm}.json", rec / f"{nm}.{a.keep_as}.json")
            out = dict(cur if a.keep_as else old)
            for x, c in zip(new["stages"], (cur if a.keep_as else old)["stages"]):  # the user's view per stage stays
                for k in ("user_status", "user_outcome"):
                    if k in c:
                        x.setdefault(k, c[k])
            out.update({k: new[k] for k in ("stages", "passed", "n_stages_passed", "stage_scoring")})
            out["rescored"] = {"by": "scripts/rescore.py", "rule": a.rule, "from": keep.name,
                               **({"kept_as": f"stages.{a.keep_as}.json"} if a.keep_as else {})}
            (rec / "stages.json").write_text(json.dumps(out, indent=1, default=str))
            oc = rec / "outcome.json"
            if oc.is_file():
                o = json.loads(oc.read_text())
                if not (rec / "outcome.pre_independent.json").is_file() and not a.keep_as:
                    shutil.copy2(oc, rec / "outcome.pre_independent.json")
                if isinstance(o.get("stages"), dict) and "per_stage" in o["stages"]:
                    o["stages"].update(passed=new["passed"], n_stages_passed=new["n_stages_passed"], stage_scoring="independent",
                                       per_stage=[{**{k: x[k] for k in ("id", "own_check", "passed", "asked")}, **({"note": x["note"]} if x.get("note") else {})}
                                                  for x in new["stages"]])
                    oc.write_text(json.dumps(o, indent=1, default=str))
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
