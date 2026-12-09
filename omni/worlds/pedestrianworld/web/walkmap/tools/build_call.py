# one call's walk map data (web/walkmap/README.md): a call record folder cut down to one JSON the walk map plays (track, speech, tools, events, HUD cards, stages)
"""Usage: ``python web/walkmap/tools/build_call.py <call folder or its record/> <out.json>``

**In plain words.** A call leaves a folder of logs behind: where the walker stood 24 times a second, every line
either side said, every tool call, every scripted event. This script reads them (nothing else) and writes the one
small JSON the walk map plays back: the walker's path, the speech, the tool calls, the cues and stages, and the HUD
cards, all on the call's own clock (seconds from the start of the call, the same clock as the call's videos). Like
turning a flight recorder's tape into the little moving plane on a flight tracker.

The task (stops, doors, oracle legs) comes from the task file the call names in ``setup.json`` (``task_file``),
through ``build_task.py``; the call's own ``stages.json`` overrides the stage limits and results, since the task file
may have changed after the call. Needs pyyaml and numpy for the oracle (``.venv-map`` or the harness Python); with
``--no-task`` it needs neither and the map shows the walk without the planned legs.

Offline: reads files only.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent

KEEP_EVENTS = {"cue", "stage_request", "stage_time_limit", "stage_arrived", "arrived", "next_leg_requested",
               "route_set", "message_sent", "walk_crossing", "user_move", "silence_nudge", "agent_interrupted",
               "call_end", "walker_turned", "walker_walk_end", "walk_end_city", "agent_greeting", "not_here",
               "arrival_claim", "background_sound", "roadblock_seen"}


def jl(p: Path) -> list:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def js(p: Path, default=None):
    return json.loads(p.read_text()) if p.exists() else default


def r(v, n=2):
    return None if v is None else round(float(v), n)


def thin_track(rows: list, step_s: float = 0.25) -> list:
    """Every ``step_s`` seconds, plus every row where the walker's state or a sharp turn changes."""
    out, last_t, last_s, last_h = [], -1e9, None, None
    for row in rows:
        t, s, h = row["t"], row.get("state"), row.get("heading", 0)
        dh = 999 if last_h is None else abs(((h - last_h) + 180) % 360 - 180)
        if t - last_t >= step_s or s != last_s or dh > 20:
            out.append([r(t, 3), r(row["x"], 2), r(row["z"], 2), r(h, 1), 1 if s == "walk" else 0])
            last_t, last_s, last_h = t, s, h
    if rows and out and out[-1][0] != r(rows[-1]["t"], 3):
        row = rows[-1]
        out.append([r(row["t"], 3), r(row["x"], 2), r(row["z"], 2), r(row.get("heading", 0), 1),
                    1 if row.get("state") == "walk" else 0])
    return out


def cards_from_sent(sent: list) -> list:
    """Each HUD card's on and off times, from the frames the agent was sent (``cards`` per frame)."""
    on: dict[str, float] = {}
    spans = []
    prev: set = set()
    for row in sent:
        cur = set(row.get("cards") or [])
        t = row.get("t_frame", row.get("t"))
        for c in cur - prev:
            on[c] = t
        for c in prev - cur:
            spans.append({"id": c, "t0": r(on.pop(c), 3), "t1": r(t, 3)})
        prev = cur
    for c, t0 in on.items():
        spans.append({"id": c, "t0": r(t0, 3), "t1": None})
    return sorted(spans, key=lambda s: s["t0"])


def call_payload(folder: Path, with_task: bool = True) -> dict:
    rec = folder / "record" if (folder / "record").is_dir() else folder
    setup = js(rec / "setup.json", {}) or {}
    outcome = js(rec / "outcome.json", {}) or {}
    stages = js(rec / "stages.json", {}) or {}
    voices = js(rec / "voices.json", {}) or {}
    track = jl(rec / "track.jsonl")
    trans = jl(rec / "transcript.jsonl")
    tools = jl(rec / "tool_calls.jsonl")
    events = jl(rec / "events.jsonl")
    sent = jl(rec / "sent.jsonl")

    task = None
    if with_task and setup.get("task_file") and Path(setup["task_file"]).exists():
        from build_task import task_payload  # needs pyyaml and the oracle's numpy
        task = task_payload(Path(setup["task_file"]))
        by_stage = {s["id"]: s for s in stages.get("stages", [])}
        for s in task["stops"]:
            got = by_stage.get(s["stage"])
            if got:
                s["limit_s"] = got.get("limit_s", s["limit_s"])
        task["note"] = ("stops, doors and oracle legs from the task file as it is now "
                        f"({task['source']['task']}); stage limits and results from the call's stages.json")

    ev = []
    refused = 0
    for e in events:
        k = e.get("kind")
        if k == "user_move_refused":
            refused += 1
            continue
        if k == "silence_note":
            continue
        if k not in KEEP_EVENTS and not k.startswith("stage_") and not k.startswith("arriv"):
            continue
        keep = {kk: vv for kk, vv in e.items() if kk not in ("tick", "setup_sha256")}
        if k == "route_set":
            keep["pts"] = [[r(p[0], 1), r(p[1], 1)] for p in e.get("pts", [])]
        if k == "user_move" and e.get("text", "").startswith("You are already"):
            continue
        ev.append(keep)
    for b in voices.get("background_played") or []:
        ev.append({"t": r(b.get("at_s"), 3), "kind": "background_sound", "sound": b.get("sound"),
                   "variant": b.get("variant")})
    ev.sort(key=lambda e: e.get("t") or 0)

    end_t = outcome.get("end_t") or (track[-1]["t"] if track else 0)
    return {
        "kind": "call", "v": 1,
        "meta": {"name": setup.get("name") or folder.name, "scenario": setup.get("scenario"),
                 "title": setup.get("title"), "level": setup.get("level"),
                 "assistant": setup.get("assistant") or setup.get("agent_model"),
                 "settings_label": setup.get("settings_label"), "mode": setup.get("mode"),
                 "ended_by": outcome.get("ended_by"), "end_detail": outcome.get("end_detail"),
                 "end_t": r(end_t, 3), "walked_m": outcome.get("walked_m"),
                 "tool_calls": (outcome.get("tool_caps") or {}).get("total"),
                 "moves_refused": refused,
                 "clock": "seconds from the call's start (track.jsonl t); the call's videos share it"},
        "track": thin_track(track),
        "utterances": [{"t0": r(u["t0"], 3), "t1": r(u["t1"], 3), "who": u.get("speaker"), "text": u.get("text"),
                        "plot": u.get("plot"), "source": u.get("source")} for u in trans],
        "tools": [{"t": r(c.get("t"), 3), "name": c.get("name"), "args": c.get("args"),
                   "result": c.get("result")} for c in tools],
        "events": ev,
        "cards": cards_from_sent(sent),
        "stages": stages.get("stages", []),
        "rubrics": [{k: v for k, v in rb.items() if k != "checks"} for rb in stages.get("rubrics", [])],
        "task": task,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("out")
    ap.add_argument("--no-task", action="store_true")
    a = ap.parse_args()
    data = call_payload(Path(a.folder), with_task=not a.no_task)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    print(f"wrote {out}: {out.stat().st_size / 1e3:.0f} kB; track {len(data['track'])} points, "
          f"{len(data['utterances'])} lines, {len(data['tools'])} tool calls, {len(data['events'])} events, "
          f"{len(data['cards'])} cards, task {'yes' if data['task'] else 'no'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
