#!/usr/bin/env python3
# move aside the calls of a set that a rerun must redo (our side, not the agent's): a void call
# (reach.json void) or a call whose game ran slower than MIN_TPS ticks a second (the machine overloaded: the game's own
# pace is part of the task, so a slower game is not the same task). The record, its log and its video go to the archive;
# run_set.sh then runs those tasks again.
#   python scripts/requeue_slow.py <call name> <video dir> [MIN_TPS]
import json
import shutil
import sys
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]
ARCHIVE = Path(__import__("os").environ.get("MCW_ARCHIVE", str(Path(__file__).resolve().parents[1] / "experiments" / "archive")))
name, vdir = sys.argv[1], Path(sys.argv[2])
min_tps = float(sys.argv[3]) if len(sys.argv) > 3 else 14.5
dest = ARCHIVE / f"{name}_requeued"
moved = []
for rec in sorted(WORLD.glob(f"experiments/scenarios/*/*/{name}/record")):
    o = rec / "outcome.json"
    if not o.is_file():
        continue
    tps = json.loads(o.read_text()).get("game_ticks_per_s") or 0
    reach = rec / "reach.json"
    void = reach.is_file() and json.loads(reach.read_text()).get("void")
    if not void and tps >= min_tps:
        continue
    call = rec.parent
    task = call.parents[1].name
    d = dest / task
    d.mkdir(parents=True, exist_ok=True)
    shutil.move(str(call), str(d / "call"))
    log = WORLD / "experiments" / "logs" / name / f"{task}.log"
    if log.is_file():
        shutil.move(str(log), str(d / log.name))
    v = vdir / f"{task}.mp4"
    if v.is_file():
        shutil.move(str(v), str(d / v.name))
    (d / "why.txt").write_text(f"void={bool(void)} game_ticks_per_s={tps} (min {min_tps})\n")
    moved.append(f"{task} {'void' if void else ''} tps={tps}")
print(f"{name}: {len(moved)} moved to {dest}")
for m in moved:
    print("  " + m)
