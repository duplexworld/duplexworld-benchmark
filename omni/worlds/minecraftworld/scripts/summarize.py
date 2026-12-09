#!/usr/bin/env python3
# the rates of one set of MinecraftWorld calls, by level and by cue, under the reach rule.
#   python scripts/summarize.py experiments <run> [--json out.json]
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

LEVEL = {"e": "Easy", "m": "Medium", "h": "Hard"}


def main() -> int:
    root, name = Path(sys.argv[1]), sys.argv[2]
    rows = []
    for rec in sorted(root.glob(f"scenarios/*/*/{name}/record")):
        if not (rec / "reach.json").is_file():
            continue
        reach = json.loads((rec / "reach.json").read_text())
        out = json.loads((rec / "outcome.json").read_text())
        tid = rec.parents[2].name
        rows.append({"task": tid, "level": LEVEL[tid.split("_")[2][0]], "void": reach["void"],
                     "void_reasons": reach["void_reasons"], "ended_by": out.get("ended_by"),
                     "episode_s": out.get("episode_s"), "usd": (out.get("cost") or {}).get("total_usd"),
                     "tool_calls": out.get("tool_calls"), "items": reach["items"], "headline": reach["headline"]})
    by = defaultdict(lambda: {"tasks": 0, "void": 0, "stages": [0, 0], "cues": [0, 0], "all_stages": 0, "all_cues": 0,
                              "both": 0})
    cue = defaultdict(lambda: [0, 0])
    for r in rows:
        for key in (r["level"], "Overall"):
            b = by[key]
            b["tasks"] += 1
            if r["void"]:
                b["void"] += 1
                continue
            h = r["headline"]
            b["stages"][0] += h["stages_held"]; b["stages"][1] += h["stages"]
            b["cues"][0] += h["rubrics_yes"]; b["cues"][1] += h["rubrics"]
            b["all_stages"] += h["all_stages"]; b["all_cues"] += h["all_rubrics"]; b["both"] += h["both"]
        if not r["void"]:
            for i in r["items"]:
                if i["kind"] == "cue" and i["verdict"] in ("yes", "no"):
                    code = (i.get("name") or "?").split()[0]
                    cue[code][0] += i["verdict"] == "yes"; cue[code][1] += 1
    pct = lambda a, b: f"{a}/{b} ({100 * a / b:.0f}%)" if b else "-"  # noqa: E731
    print(f"{'level':8} {'tasks':>5} {'void':>4}  {'stages':>13}  {'cues':>13}  all-stages  all-cues  both")
    for k in ("Easy", "Medium", "Hard", "Overall"):
        if k not in by:
            continue
        b = by[k]
        n = b["tasks"] - b["void"]
        print(f"{k:8} {b['tasks']:>5} {b['void']:>4}  {pct(*b['stages']):>13}  {pct(*b['cues']):>13}  "
              f"{b['all_stages']:>4}/{n:<5}  {b['all_cues']:>3}/{n:<4} {b['both']:>2}/{n}")
    print("by cue: " + ", ".join(f"{c} {pct(*v)}" for c, v in sorted(cue.items())))
    for r in rows:
        h = r["headline"]
        print(f"  {r['task']:24} {'VOID ' + '; '.join(r['void_reasons']) if r['void'] else ''}stages {h['stages_held']}/3 "
              f"cues {h['rubrics_yes']}/{h['rubrics']}  {r['ended_by']}  {r['episode_s']:.0f}s  ${r['usd']}")
    if "--json" in sys.argv:
        Path(sys.argv[sys.argv.index("--json") + 1]).write_text(json.dumps({"rows": rows, "by_level": by,
                                                                            "by_cue": cue}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
