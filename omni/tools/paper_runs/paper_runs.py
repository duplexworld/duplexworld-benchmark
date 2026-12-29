# Pedestrian grading and per-call metrics (schema dwo-metrics/1), read by tools/evaluate/score_runs.py
"""Pedestrian World's headline grading ("clock fair") and one call's metrics from its record.

``metrics_pedestrian(record, baseline, run)`` returns one call's metrics under the strict grading;
``ped_clock_fair(record, metrics)`` re-grades them under the clock-fair rule (``PED_GRADING``).
"""
from __future__ import annotations

import json
from pathlib import Path

METRICS_SCHEMA = "dwo-metrics/1"
LEVELS = {"e": "easy", "m": "medium", "h": "hard"}
BASELINE_SETTINGS: dict = {}  # baseline name -> a one-line description of its settings (optional, shown in the metrics)


def _jl(p: Path) -> dict:
    return json.loads(p.read_text()) if p.is_file() else {}


# Pedestrian headline grading, decided "clock-fair". Pedestrian is the one world whose stops are
# requested one after another and cut by the 600 s call cap, so the strict rule (all 3 stops reached) charged agents for stops the clock
# never let the user ask for. The rule: every stop the user asked for must be reached (the strict reach of stages.json), except the stop
# in progress when the call ended, which counts if the walker covered at least half the straight-line distance from where it stood
# when that stop was requested to the stop's stand point; stops never requested are excused; at least 2 of the 3 stops must count.
# stages.json (strict) stays the raw evidence: each stage keeps passed_strict, and the summary keeps pass_task_strict. A stage counts
# as passed when it passed strictly, or when the call passes under the rule and the stage is the excused or in-progress one, so a
# task passes (all stages passed) exactly when the rule passes it. Cues are unchanged.
PED_GRADING = "clock_fair"
PED_HALF = 0.5
PED_MIN_STOPS = 2


def ped_clock_fair(rec: Path, m: dict, *, recorded_stop: bool = False) -> dict:
    """Apply the clock-fair rule (PED_GRADING) to one Pedestrian call's metrics ``m`` (dwo-metrics/1) in place, from its record:
 stages.json (requested_t, passed), task.yaml (each stop's stand point) and track.jsonl (the walker's positions).

    The default reproduces paper runs using the original task stops. For a
    sensitivity check after a change of mind, pass fresh strict metrics and
    recorded_stop=True. Use the final stop recorded for each stage, retaining
    its original request time. This does not replay the conversation.
    """
    import math
    import yaml
    st = _jl(rec / "stages.json").get("stages") or []
    if recorded_stop:
        if m.get("grading", "strict") != "strict":
            raise ValueError("Use fresh strict metrics for a recorded-stop comparison")
        if not st or not (rec / "task.yaml").is_file() or not (rec / "track.jsonl").is_file():
            raise ValueError("Recorded-stop grading requires stages, task and track")
    if not st or not (rec / "task.yaml").is_file() or not (rec / "track.jsonl").is_file() or m.get("grading") == PED_GRADING:
        return m
    task = yaml.safe_load((rec / "task.yaml").read_text())
    stand = {p["id"]: p["stand"]["xz"] for p in task.get("places", []) if p.get("stand")}
    stops = [s_.get("stop") for s_ in task.get("stages", [])]
    if recorded_stop:
        expected = ["ST1", "ST2", "ST3"]
        for rows in (st, task.get("stages", []), m.get("stages", [])):
            if [row.get("id") for row in rows] != expected:
                raise ValueError("Cannot align recorded, scripted and metric stages")
        strict_flags = [stage.get("passed") for stage in st]
        summary = m.get("summary", {})
        if (not all(isinstance(flag, bool) for flag in strict_flags)
                or [stage.get("passed") for stage in m["stages"]] != strict_flags
                or summary.get("stages_passed") != sum(strict_flags)
                or summary.get("pass_task") is not all(strict_flags)):
            raise ValueError("Metric results disagree with strict stage records")
        for i, stage in enumerate(st):
            if stage.get("requested_t") is not None:
                if stage.get("stop") not in stand:
                    raise ValueError(f"No recorded stand for pedestrian stage {i + 1}")
                stops[i] = stage["stop"]
    track = [json.loads(x) for x in (rec / "track.jsonl").read_text().splitlines() if x.strip()]
    req = [s_.get("requested_t") is not None for s_ in st]
    strict = [bool(s_.get("passed")) for s_ in st]
    prog = [None] * len(st)
    for i, s_ in enumerate(st):
        if not req[i] or i >= len(stops) or stops[i] not in stand:
            continue
        sx, sz = stand[stops[i]]
        pts = [math.hypot(x["x"] - sx, x["z"] - sz) for x in track if x.get("t", 0) >= s_["requested_t"]]
        if pts:
            prog[i] = max(0.0, 1 - pts[-1] / pts[0]) if pts[0] > 1 else 1.0
    credit = [("reached" if strict[i] else None) for i in range(len(st))]
    asked = [i for i in range(len(st)) if req[i]]
    if asked and not strict[asked[-1]] and (prog[asked[-1]] or 0) >= PED_HALF:
        credit[asked[-1]] = "in_progress_half"
    for i in range(len(st)):
        if not req[i]:
            credit[i] = "excused"
    counted = sum(c in ("reached", "in_progress_half") for c in credit)
    ok = all(c is not None for c in credit) and counted >= PED_MIN_STOPS
    for i, s_ in enumerate(m.get("stages", [])):
        if i >= len(st):
            break
        s_["passed_strict"] = strict[i]
        s_["credit"] = credit[i]
        s_["progress"] = None if prog[i] is None else round(prog[i], 3)
        s_["passed"] = strict[i] or (ok and credit[i] in ("excused", "in_progress_half"))
    sm = m["summary"]
    sm["pass_task_strict"] = sm.get("pass_task_strict", sm["pass_task"])
    sm["stages_passed_strict"] = sm.get("stages_passed_strict", sm["stages_passed"])
    sm["pass_task"] = ok
    sm["stages_passed"] = sum(bool(s_["passed"]) for s_ in m.get("stages", []))
    m["grading"] = PED_GRADING
    m["grading_rule"] = {"name": PED_GRADING, "half": PED_HALF, "min_stops": PED_MIN_STOPS, "counted_stops": counted}
    if recorded_stop:
        m["grading_rule"]["stop_source"] = "stages.json"
    return m


def metrics_pedestrian(rec: Path, baseline: str, run: int) -> dict:
    """One call's metrics (schema dwo-metrics/1) from a Pedestrian World record, strict grading."""
    setup, outcome, st, hv = (_jl(rec / n) for n in ("setup.json", "outcome.json", "stages.json", "harness.json"))
    task = Path(setup.get("task_file", "")).stem or st.get("task")
    stages = [{"id": s["id"], "type": s.get("type"), "requested": s.get("reached"), "passed": bool(s.get("passed")),
               "t_s": s.get("arrived_t"), "limit_s": s.get("limit_s"), "over_limit": s.get("over_limit"),
               "walked_m": s.get("walked_m"), "shortest_m": s.get("oracle_m"), "efficiency": s.get("efficiency")} for s in st.get("stages", [])]
    cues = [{"id": r["id"], "type": r.get("cue_type"), "stage": r.get("stage"), "fired": bool(r.get("reached")), "handled": bool(r.get("yes"))}
            for r in st.get("rubrics", [])]
    reach = st.get("reach") or {}
    return {
        "schema": METRICS_SCHEMA, "world": "pedestrian", "baseline": baseline, "run": run, "task": task,
        "level": LEVELS.get(str(task)[4:5], setup.get("level")),
        "call": {"name": setup.get("name"), "started_utc": setup.get("started_utc"), "duration_s": outcome.get("end_t"),
                 "ended_by": outcome.get("ended_by"), "void": bool(reach.get("void") or outcome.get("void")), "void_reasons": reach.get("void_reasons") or []},
        "agent": {"model": setup.get("agent_model"), "settings": BASELINE_SETTINGS.get(baseline), "user_model": setup.get("user_model")},
        "harness": {"fingerprint": hv.get("fingerprint"), "lock": hv.get("lock")},
        "grading": (st.get("grading") or {}).get("mode", "strict"),
        "stages": stages, "cues": cues,
        "summary": {"stages_passed": sum(s["passed"] for s in stages), "stages_total": len(stages),
                    "pass_task": bool(stages) and all(s["passed"] for s in stages),
                    "cues_handled": sum(c["handled"] for c in cues), "cues_total": len(cues),
                    "pass_q": bool(cues) and all(c["handled"] for c in cues)},
        "tool_calls": {"made": (st.get("tool_calls") or {}).get("made"), "ideal": (st.get("tool_calls") or {}).get("ideal")},
        "cost_usd": {"agent": outcome.get("agent_usd"), "user": outcome.get("user_usd"), "total": outcome.get("spend_usd_total_this_run")},
    }
