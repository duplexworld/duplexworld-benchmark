#!/usr/bin/env python3
"""Turn a folder of your own DuplexWorld-Omni call records into the benchmark's numbers.

Plain version: every world scores each call by itself and leaves a small verdict file in the call's record (which
stages the agent finished, which cues it handled). This script collects those verdict files from any folder, lines them
up in the same table the released Hugging Face dataset uses (one row per stage and per cue, per task and trial), and then
hands the table to the paper's own aggregation in tools/results/reproduce_tables.py (imported, not copied), so your
numbers are computed exactly like the published ones: mean over trials, then over tasks, with the task-level bootstrap.

One line to say out loud: "we read each call's own scorecard and average it the way the paper does."

    python tools/evaluate/score_runs.py --system "My model" --runs 1=var/runs_a 2=var/runs_b 3=var/runs_c
    python tools/evaluate/score_runs.py --system "My model" --runs "1=worlds/*/experiments/scenarios/*/*/mytry1"
    python tools/evaluate/score_runs.py --system "My model" --runs 1=DIR --compare /path/to/hf/data    # next to the released systems

``--runs TRIAL=DIR`` names the folder (or a glob) that holds one trial: every call record found under it is read. Give
one such folder per trial (use 3 to get p_task@3). The verdict files read, by world:

  Computer use   <record>/**/post/evaluation.json                       (stages ST1..ST3, rubrics R1..R3; the cue's class comes
                                                                          from the scenario's perceptual_additions)
  Smart home     <record>/stages.json                                    (stages[].passed, rubrics[].cue_type, .yes, .reached)
  Minecraft      <record>/stages.json                                    (same shape)
  Pedestrian     <record>/stages.json                                    (same shape; stage grading as in the paper, see --ped-grading)
  In-car         <record>/outcome.json  (key "evaluation")               (stages ST*, rubrics R*; the cue's class is read from
                                                                          the rubric name "the useful|distractor cue seen|heard")

The task id is read from the file and must be one of the 360 in tasks/<world>.txt; anything else is reported and left out.
A cue counts as handled only when it was reached and passed: a cue never reached, or not applicable, is a miss (the
paper's rule). Void calls (the world flags that the call did not really run) stay in the numbers unless you pass
``--drop-void``; they are always listed, because a result must say how many there were.

Cue classes (the table's columns): visual_positive, visual_distractor, audio_user (the user says it: a change of mind,
a correction, a hold), audio_nonuser (a sound that is not the user: room noise, street sound, background speech, an aside
to someone else). ``CUE_CLASS`` below is the mapping from each world's cue types.

``--kind`` says what the system can perceive: ``voice`` (default, everything), ``text_vision`` (a text agent: non-user
audio cues are not scored) or ``audio_only`` (no pictures: visual distractors are not scored), as in the paper.
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

OMNI = Path(__file__).resolve().parents[2]
WORLDS = ["computer_use", "smart_home", "minecraft", "pedestrian", "in_car"]

# cue type (as the world's scorer writes it) -> table column
CUE_CLASS = {
    "notify_useful": "visual_positive", "visual_alert": "visual_positive", "user_points": "visual_positive",
    "meeting_place_change": "visual_positive", "notify_distractor": "visual_distractor",
    "change_of_mind": "audio_user", "user_wrong_place": "audio_user", "barge_in": "audio_user", "pause": "audio_user",
    "room_noise": "audio_nonuser", "street_sound": "audio_nonuser", "background_speech": "audio_nonuser",
    "side_speech": "audio_nonuser",
}


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def task_lists() -> dict:
    out = {}
    for w in WORLDS:
        p = OMNI / "tasks" / f"{w}.txt"
        out[w] = [t.strip() for t in p.read_text().splitlines() if t.strip() and not t.startswith("#")]
    return out


def jl(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------------------------- per-world readers
# Each reader returns {"task", "stages": [(id, passed)], "cues": [(id, cue_class or None, passed)], "void": bool, "reasons": [...]}
def read_standard(stages_json: dict) -> dict:
    """Smart home, Minecraft and Pedestrian: stages[] and rubrics[] in <record>/stages.json."""
    st = [(s.get("id") or f"ST{i + 1}", bool(s.get("passed"))) for i, s in enumerate(stages_json.get("stages") or [])]
    cues = []
    for r in stages_json.get("rubrics") or []:
        cues.append((r.get("id"), CUE_CLASS.get(r.get("cue_type")), bool(r.get("yes")) and r.get("reached") is not False, r.get("cue_type")))
    reach = stages_json.get("reach") or {}
    return {"stages": st, "cues": cues, "void": bool(reach.get("void")), "reasons": reach.get("void_reasons") or []}


def read_incar(outcome: dict) -> dict:
    ev = outcome.get("evaluation") or {}
    st = [(k, bool(v.get("holds"))) for k, v in sorted((ev.get("stages") or {}).items())]
    cues = []
    for k, v in sorted((ev.get("rubrics") or {}).items()):
        m = re.search(r"the (useful|distractor) cue (seen|heard)", v.get("name") or "")
        cls = None
        if m:   # the world's heard cues are sounds in the car park or on the road, never the user's own words
            cls = {("useful", "seen"): "visual_positive", ("distractor", "seen"): "visual_distractor"}.get((m.group(1), m.group(2)), "audio_nonuser")
        cues.append((k, cls, bool(v.get("yes")) and v.get("reached") is not False, v.get("name", "")[:40]))
    reach = ev.get("reach") or {}
    return {"stages": st, "cues": cues, "void": bool(reach.get("void")), "reasons": reach.get("void_reasons") or []}


_CUW_ADDITIONS: dict = {}


def cuw_additions(task: str) -> dict:
    """rubric id -> perceptual addition of a Computer use scenario (config/scenarios/<task>.yaml)."""
    if task not in _CUW_ADDITIONS:
        import yaml
        p = OMNI / "worlds" / "computeruseworld" / "config" / "scenarios" / f"{task}.yaml"
        d = yaml.safe_load(p.read_text()) if p.is_file() else {}
        _CUW_ADDITIONS[task] = {a.get("rubric"): a for a in ((d.get("evaluation") or {}).get("perceptual_additions") or [])}
    return _CUW_ADDITIONS[task]


def cuw_class(a: dict):
    if not a:
        return None
    if "seen" in str(a.get("channel")):
        return "visual_positive" if a.get("kind") == "useful" else "visual_distractor"
    if a.get("type") in ("F2", "N2") or a.get("delivered_by") not in ("user", None):   # an aside, a sound: not the user's request
        return "audio_nonuser"
    return "audio_user"


def read_cuw(ev: dict, task: str) -> dict:
    add = cuw_additions(task)
    st = [(k, bool(v.get("pass"))) for k, v in sorted(ev.items()) if re.fullmatch(r"ST\d+", k)]
    cues = []
    for k, v in sorted(ev.items()):
        if re.fullmatch(r"R\d+", k):
            a = add.get(k) or {}
            cues.append((k, cuw_class(a), bool(v.get("pass")) and v.get("reached") is not False, a.get("type")))
    return {"stages": st, "cues": cues, "void": False, "reasons": []}


# ---------------------------------------------------------------------------------------------- finding records
def expand(spec: str) -> list[Path]:
    hits = sorted(glob.glob(os.path.expanduser(spec)))
    return [Path(h) for h in hits if os.path.isdir(h)]


def find_records(root: Path, tasks: dict, ped_grading: str, warn: list) -> list[dict]:
    """Every scorable call record under ``root``: {"world", "task", "path", **reader output}."""
    owner = {t: w for w, ts in tasks.items() for t in ts}
    found = []
    for dp, _dn, fn in os.walk(root):
        d = Path(dp)
        rec = None
        if "stages.json" in fn:
            j = jl(d / "stages.json")
            if isinstance(j, dict) and "stages" in j and "rubrics" in j:
                task = j.get("scenario") or j.get("task")
                rec = (task, read_standard(j), d / "stages.json", d)
        if "outcome.json" in fn:
            j = jl(d / "outcome.json")
            if isinstance(j, dict) and isinstance(j.get("evaluation"), dict) and "stages" in j["evaluation"] and j.get("task"):
                rec = (j["task"], read_incar(j), d / "outcome.json", d)
        if "evaluation.json" in fn and d.name == "post":
            j = jl(d / "evaluation.json")
            if isinstance(j, dict) and isinstance(j.get("_summary"), dict):
                task = j["_summary"].get("scenario")
                rec = (task, read_cuw(j, task), d / "evaluation.json", d)
        if rec is None:
            continue
        task, out, src, rdir = rec
        if task not in owner:
            warn.append(f"not one of the 360 tasks, left out: {task!r} ({src})")
            continue
        w = owner[task]
        if w == "pedestrian" and ped_grading == "clock_fair":
            out = ped_clock_fair(rdir, out, warn)
        found.append({"world": w, "task": task, "path": str(src), "mtime": src.stat().st_mtime, **out})
    return found


def ped_clock_fair(rdir: Path, out: dict, warn: list) -> dict:
    """The paper's Pedestrian stage grading (tools/paper_runs/paper_runs.py: ped_clock_fair), applied to this record."""
    try:
        pr = load_module("paper_runs", OMNI / "tools" / "paper_runs" / "paper_runs.py")
        m = pr.metrics_pedestrian(rdir, "mine", 0)
        m = pr.ped_clock_fair(rdir, m)
        if m.get("grading") == pr.PED_GRADING:
            out = dict(out, stages=[(s["id"], bool(s["passed"])) for s in m["stages"]])
    except Exception as e:   # a record without task.yaml or track.jsonl cannot be re-graded: strict stages stay
        warn.append(f"pedestrian clock-fair grading unavailable for {rdir} ({type(e).__name__}); strict stages used")
    return out


# ---------------------------------------------------------------------------------------------- tables
def build_tables(system: str, trials: dict, tasks: dict, kind: str, ped_grading: str, drop_void: bool):
    import pandas as pd
    warn: list = []
    rows, void_list, dup_list, per_trial = [], [], [], {}
    for trial, specs in sorted(trials.items()):
        best: dict = {}
        for spec in specs:
            dirs = expand(spec)
            if not dirs:
                warn.append(f"trial {trial}: nothing matches {spec!r}")
            for root in dirs:
                for r in find_records(root, tasks, ped_grading, warn):
                    key = (r["world"], r["task"])
                    if key in best:
                        dup_list.append(f"trial {trial} {r['task']}: two records, the newer one is used ({best[key]['path']} and {r['path']})")
                        if r["mtime"] < best[key]["mtime"]:
                            continue
                    best[key] = r
        per_trial[trial] = len(best)
        for (w, t), r in sorted(best.items()):
            if r["void"]:
                void_list.append(f"trial {trial} {t}: {', '.join(map(str, r['reasons'])) or 'void'}")
                if drop_void:
                    continue
            for sid, ok in r["stages"]:
                rows.append(dict(system=system, world=w, task_id=t, trial=trial, kind="stage", item_id=sid, passed=ok, scored=True, cue_class=None))
            for cid, cls, ok, ctype in r["cues"]:
                scored = cls is not None
                if cls is None:
                    warn.append(f"unknown cue type {ctype!r} in {t} {cid}: not scored; add it to CUE_CLASS if it is a real cue type")
                if kind == "text_vision" and cls == "audio_nonuser":
                    scored = False
                if kind == "audio_only" and cls == "visual_distractor":
                    scored = False
                rows.append(dict(system=system, world=w, task_id=t, trial=trial, kind="cue", item_id=cid, passed=ok, scored=scored, cue_class=cls))
    items = pd.DataFrame(rows, columns=["system", "world", "task_id", "trial", "kind", "item_id", "passed", "scored", "cue_class"])
    tasks_df = pd.DataFrame([dict(world=w, task_id=t) for w in WORLDS for t in tasks[w]])
    return items, tasks_df, dict(warn=sorted(set(warn)), void=void_list, dup=dup_list, per_trial=per_trial)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--system", required=True, help="the name your row carries in the tables")
    ap.add_argument("--runs", nargs="+", required=True, metavar="TRIAL=DIR", help="one folder (or glob) per trial, for example 1=var/a 2=var/b 3=var/c")
    ap.add_argument("--kind", choices=["voice", "text_vision", "audio_only"], default="voice")
    ap.add_argument("--ped-grading", choices=["clock_fair", "strict"], default="clock_fair",
                    help="Pedestrian stage grading: the paper's clock-fair rule (default) or the raw strict stages")
    ap.add_argument("--drop-void", action="store_true", help="leave void calls out of the numbers (they are listed either way)")
    ap.add_argument("--compare", metavar="DIR", help="a local copy of the dataset's data/ folder: print the released systems beside yours "
                                                    "(use the word hf to download them with huggingface_hub)")
    ap.add_argument("--out", metavar="DIR", help="also write items.csv, tasks.csv and report.txt here")
    a = ap.parse_args()

    trials: dict = {}
    for item in a.runs:
        t, sep, d = item.partition("=")
        if not sep or not t.isdigit():
            ap.error(f"--runs wants TRIAL=DIR with a number for TRIAL, got {item!r}")
        trials.setdefault(int(t), []).append(d)

    import pandas as pd
    tasks = task_lists()
    items, tasks_df, rep = build_tables(a.system, trials, tasks, a.kind, a.ped_grading, a.drop_void)

    print(f"# {a.system}: {len(items[items.kind == 'stage'].groupby(['world', 'task_id', 'trial']))} scored calls "
          f"({', '.join(f'trial {t}: {n}' for t, n in sorted(rep['per_trial'].items()))})")
    got = items.drop_duplicates(["world", "task_id"]).groupby("world").size().reindex(WORLDS).fillna(0).astype(int)
    print("tasks with at least one call: " + ", ".join(f"{w} {got[w]}/{len(tasks[w])}" for w in WORLDS))
    print(f"void calls: {len(rep['void'])}" + (" (dropped)" if a.drop_void else " (kept in the numbers)"))
    for line in rep["void"]:
        print("  void  " + line)
    for line in rep["dup"] + rep["warn"]:
        print("  note  " + line)
    if items.empty:
        print("no call record found: check --runs (a record folder holds stages.json, outcome.json or post/evaluation.json)")
        return 2
    if not ((items.kind == "cue") & items.scored).any():
        print("no scored cue found, so the aggregation cannot run: the records carry no cue verdicts")
        return 2
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        items.to_csv(out / "items.csv", index=False)
        tasks_df.to_csv(out / "tasks.csv", index=False)
        (out / "report.txt").write_text("\n".join(rep["void"] + rep["dup"] + rep["warn"]) + "\n")
        print(f"wrote {out}/items.csv, tasks.csv, report.txt")

    # the paper's aggregation, imported unchanged: it reads two tables through its load(), which is pointed at ours
    rt = load_module("reproduce_tables", OMNI / "tools" / "results" / "reproduce_tables.py")
    key = "_mine"
    rt.SNAME[key] = a.system
    systems = [key]
    if a.compare:
        real_load = rt.load
        systems = list(rt.SYSTEMS) + [key]
    mine = {"tasks": tasks_df, "items": items.assign(system=key)}

    def load(tables, name):
        if a.compare:
            theirs = real_load(None if a.compare == "hf" else a.compare, name)
            return theirs if name == "tasks" else pd.concat([theirs, mine[name]], ignore_index=True)
        return mine[name]

    rt.load, rt.SYSTEMS = load, systems
    sys.argv = ["reproduce_tables.py"]
    print()
    rt.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
