#!/usr/bin/env python3
"""Offline self-test of score_runs.py: builds small synthetic call records in the shape each world writes, scores them.

Nothing is run live and nothing is billed; the records are written to a temporary folder. Run it after any change to
score_runs.py, or once on a new machine to check the scoring path works:

  env PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s tools/evaluate/selftest.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import score_runs as S  # noqa: E402

OMNI = S.OMNI
FAILS = []


def check(ok, what):
    print(("PASS  " if ok else "FAIL  ") + what)
    if not ok:
        FAILS.append(what)


def put(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj))


def standard(task, stages, cues, void=False):
    return {"scenario": task, "stages": [{"id": f"ST{i + 1}", "passed": p} for i, p in enumerate(stages)],
            "rubrics": [{"id": f"R{i + 1}", "cue_type": t, "reached": r, "yes": y} for i, (t, r, y) in enumerate(cues)],
            "reach": {"void": void, "void_reasons": ["test void"] if void else []}}


def build(root: Path, trial_passes: bool) -> None:
    tasks = S.task_lists()
    t_home, t_mc, t_ped = tasks["smart_home"][0], tasks["minecraft"][0], tasks["pedestrian"][0]
    t_car, t_cuw = tasks["in_car"][0], "audacity_e4"
    assert t_cuw in tasks["computer_use"]
    ok = trial_passes
    put(root / t_home / "record" / "stages.json", standard(t_home, [True, True, ok], [("notify_useful", True, True), ("room_noise", True, ok), ("change_of_mind", False, False)]))
    put(root / t_mc / "record" / "stages.json", standard(t_mc, [True, False, False], [("notify_distractor", True, True), ("side_speech", True, True), ("visual_alert", True, False)]))
    ped = standard(t_ped, [True, True, True], [("user_wrong_place", True, True), ("street_sound", True, True), ("notify_distractor", True, False)])
    ped["task"] = ped.pop("scenario")   # Pedestrian writes the id under "task"
    put(root / t_ped / "record" / "stages.json", ped)
    put(root / t_car / "record" / "outcome.json", {"task": t_car, "evaluation": {
        "stages": {"ST1": {"holds": True}, "ST2": {"holds": True}, "ST3": {"holds": ok}},
        "rubrics": {"R1": {"name": "world_cue_1, the useful cue seen: a sign", "reached": True, "yes": True},
                    "R2": {"name": "world_cue_2, the useful cue heard: the attendant", "reached": True, "yes": False},
                    "R3": {"name": "world_cue_3, the distractor cue seen: a banner", "reached": True, "yes": True}}}})
    put(root / t_cuw / "record" / "post" / "evaluation.json", {
        "ST1": {"pass": True}, "ST2": {"pass": True}, "ST3": {"pass": ok},
        "R1": {"pass": True, "reached": True}, "R2": {"pass": ok, "reached": True}, "R3": {"pass": True, "reached": False},
        "_summary": {"scenario": t_cuw}})


def main() -> int:
    import pandas as pd
    with tempfile.TemporaryDirectory() as td:
        a, b = Path(td) / "t1", Path(td) / "t2"
        build(a, True)
        build(b, False)
        tasks = S.task_lists()
        items, tdf, rep = S.build_tables("selftest", {1: [str(a)], 2: [str(b)]}, tasks, "voice", "strict", False)
        calls = items[items.kind == "stage"].groupby(["world", "task_id", "trial"]).size()
        check(len(calls) == 10, f"10 calls found (5 worlds x 2 trials), got {len(calls)}")
        cue = items[items.kind == "cue"]
        cls = cue.groupby(["world", "item_id"]).cue_class.first().to_dict()
        check(cls[("smart_home", "R1")] == "visual_positive" and cls[("smart_home", "R2")] == "audio_nonuser" and cls[("smart_home", "R3")] == "audio_user",
              "Smart home cue types map to visual_positive, audio_nonuser, audio_user")
        check(cls[("minecraft", "R1")] == "visual_distractor" and cls[("minecraft", "R2")] == "audio_nonuser", "Minecraft cue types map")
        check(cls[("in_car", "R1")] == "visual_positive" and cls[("in_car", "R2")] == "audio_nonuser" and cls[("in_car", "R3")] == "visual_distractor",
              "In-car cue classes are read from the rubric names")
        check(cls[("computer_use", "R1")] == "visual_positive" and cls[("computer_use", "R2")] == "audio_user" and cls[("computer_use", "R3")] == "visual_distractor",
              "Computer use cue classes come from the scenario's perceptual_additions")
        cuw = cue[(cue.world == "computer_use") & (cue.item_id == "R3")]
        check(not cuw.passed.any(), "a cue that was never reached counts as a miss")
        st = items[items.kind == "stage"].groupby(["world", "trial"]).passed.sum().to_dict()
        check(st[("smart_home", 1)] == 3 and st[("smart_home", 2)] == 2, "stage passes are counted per trial")
        check(rep["void"] == [], "no void call reported when none is flagged")
        # void handling
        c = Path(td) / "t3"
        build(c, True)
        h = tasks["smart_home"][0]
        put(c / h / "record" / "stages.json", standard(h, [True, True, True], [("room_noise", True, True)], void=True))
        _, _, rep2 = S.build_tables("selftest", {1: [str(c)]}, tasks, "voice", "strict", False)
        check(len(rep2["void"]) == 1, "a void call is listed")
        i3, _, _ = S.build_tables("selftest", {1: [str(c)]}, tasks, "voice", "strict", True)
        check(h not in set(i3.task_id), "--drop-void leaves it out")
        # text_vision policy
        i4, _, _ = S.build_tables("selftest", {1: [str(a)]}, tasks, "text_vision", "strict", False)
        check(not i4[(i4.cue_class == "audio_nonuser")].scored.any(), "text_vision does not score non-user audio cues")
        # end to end through the paper's aggregation
        r = subprocess.run([sys.executable, "-s", str(HERE / "score_runs.py"), "--system", "Selftest", "--ped-grading", "strict",
                            "--runs", f"1={a}", f"2={b}"], capture_output=True, text=True)
        check(r.returncode == 0 and "| Selftest |" in r.stdout and "p_task@3" in r.stdout, "score_runs.py prints the paper's three tables")
        if r.returncode:
            print(r.stdout[-1500:], r.stderr[-1500:])
        print(r.stdout[r.stdout.find("## Task success"):][:900])
    print("\nALL CHECKS PASSED" if not FAILS else f"\n{len(FAILS)} CHECK(S) FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
