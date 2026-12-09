#!/usr/bin/env python3
# Oracle / wrong-oracle replay for the build tasks, in the real game, no
# models: every stage's oracle_actions must pass its check, and its wrong_oracle (a plausible wrong solution, with the
# stages before it done right) must fail it. Agent actions (craft, equip) and player actions go through the same world
# actions the live calls use.
#   xvfb-run -a $PY scripts/replay_oracle.py --suite-dir <folder of task yamls> --tasks <ids> --out <dir>
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import stages as V  # noqa: E402
from harness import build as BLD  # noqa: E402


def start_stage(w, task, s) -> None:
    if hasattr(w, "on_stage_start"):
        w.on_stage_start(s)
    for c in task["cues"]:
        if c["type"] == "change_of_mind" and c["stage"] == s["id"] and c.get("variant"):
            w.variant = c["variant"]   # the change of mind comes in this stage: the plan to build is the new one
    # : a stage's visual_alert cues change the world (a mob, nightfall, ...): their world_cmds run at the stage's
    # start, so its oracle_actions (e.g. attack) can be replayed.
    for c in task.get("cues") or []:
        if c.get("type") == "visual_alert" and c.get("stage") == s["id"]:
            cmds = list(c.get("world_cmds") or []) + ([c["world_cmd"]] if c.get("world_cmd") else [])
            if not cmds:
                continue
            if hasattr(w, "run_world_cmds"):
                w.run_world_cmds(cmds)
            else:
                for x in cmds:
                    w.cmd(x)


def run(w, acts) -> list:
    out = []
    for a in acts:
        if a["by"] == "agent":
            res = w.act("craft" if a["tool"] == "craft" else "select_item", a["args"])
        else:
            res = w.act(a["tool"], a["args"])
        out.append(f"{a['by'][0]}:{a['tool']} {json.dumps(a['args'])} -> {res}")
    return out


def judge(s, state) -> tuple:
    """The stage's world-state clauses. `said` clauses are live-only (dialogue): skipped and noted; a stage with only
 said clauses gives got = "live-only"."""
    world = [c for c in s["check"]["all"] if "said" not in c]
    skipped = ["said: live-only, skipped"] * (len(s["check"]["all"]) - len(world))
    if not world:
        return "live-only", skipped
    res = [V._clause(c, state, "") for c in world]
    return all(ok for ok, _ in res), [n for _, n in res] + skipped


def fresh(task, d) -> "BLD.BuildWorld":
    w = BLD.BuildWorld(task, d)
    w.reset()
    return w


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", nargs="+", required=True)
    ap.add_argument("--out", default=str(ROOT / "results" / "replay_oracle"))
    ap.add_argument("--suite-dir", required=True, help="a folder of task yamls (engine form)")
    a = ap.parse_args()
    bad = 0
    for tid in a.tasks:
        task = V.load_task(Path(a.suite_dir) / f"{tid}.yaml")
        d = Path(a.out) / tid
        d.mkdir(parents=True, exist_ok=True)
        rows, t0 = [], time.time()
        w = fresh(task, d / "right")
        for s in task["stages"]:
            start_stage(w, task, s)
            log = run(w, s["oracle_actions"])
            ok, notes = judge(s, w.state())
            rows.append({"stage": s["id"], "replay": "oracle", "expect": "live-only" if ok == "live-only" else True,
                         "got": ok, "notes": notes, "log": log})
        w.close()
        for k, s in enumerate(task["stages"]):
            w = fresh(task, d / f"wrong_{s['id']}")
            for p in task["stages"][:k]:
                start_stage(w, task, p)
                run(w, p["oracle_actions"])
            start_stage(w, task, s)
            log = run(w, s["wrong_oracle"]["actions"])
            ok, notes = judge(s, w.state())
            rows.append({"stage": s["id"], "replay": "wrong: " + s["wrong_oracle"]["why"],
                         "expect": "live-only" if ok == "live-only" else False, "got": ok,
                         "notes": notes, "log": log})
            w.close()
        (d / "replay.json").write_text(json.dumps(rows, indent=1, default=str))
        for r in rows:
            good = r["got"] == r["expect"]
            bad += not good
            chk = "live-only" if r["got"] == "live-only" else ("pass" if r["got"] else "fail")
            print(f"REPLAY {tid:22} {r['stage']} {'ok  ' if good else 'BAD '} {r['replay']:55} check={chk}"
                  f"  {'; '.join(r['notes'])[:150]}", flush=True)
        print(f"REPLAY {tid} done in {time.time() - t0:.0f}s", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
