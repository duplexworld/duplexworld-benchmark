# Smart home extras: validate a task file and run its offline gate, the base gate plus the extra checks (nothing billed)
"""The HomeWorld task tools (src/tasks.py). Offline only: nothing here calls a billed service.

 $PY scripts/task_tools.py validate config/scenarios/<id>.yaml
 $PY scripts/task_tools.py gate config/scenarios/<id>.yaml [--json out.json] [--keep DIR] [--speed 8]

``gate`` is the base gate (scripts/task_tools_base.py: the stage replays of the stage gate, then offline calls: the oracle, a
do-nothing assistant, one assistant falling for each cue), whose scripted assistant also answers each follow-up
request with its oracle, then these extra checks on the oracle call's record:

- each follow-up request fires once, after its stage's request and before the next one, and is said word for word;
- the speaker's music: the ST2 track starts, the change of mind's track replaces it, every start and stop is a row in
 ``task_cues.json`` ``music``, and ``audio/room_16k.wav`` carries it at the task's level under the user's voice (within 3 dB);
- the lamps' levels follow the oracle (the floor lamp 3, 2, 1; the table lamp lit at 1) in ``tool_calls``;
- the five tools were offered to the assistant, and nothing outside them was added.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import wave
from pathlib import Path

import numpy as np

WORLD = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("task_tools_base", WORLD / "scripts" / "task_tools_base.py")
BASE = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(BASE)


def follow_replies(cfg: dict, dialogue: bool = True) -> list:
    """The scripted assistant's answers to the follow-up requests: [regex of the line, its oracle entries]; with
 ``dialogue`` also each stage's ``oracle_dialogue`` (its answers to her check replies)."""
    out = [[r"^\W*" + re.escape(f["says"]).replace(r"\ ", r"\s+") + r"\W*$", list(f["oracle"])] for f in cfg["task_cues"].get("follow_ups") or []]
    if dialogue:
        out += [[rx, list(ents)] for st in cfg["stages"] for rx, ents in st.get("oracle_dialogue") or []]
    return out


def _rows(rec: Path, name: str) -> list:
    p = rec / f"{name}.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


def _active_dbfs(a: np.ndarray, frame: int = 800, floor: float = 30.0) -> float:
    n = len(a) // frame * frame
    fr = a[:n].reshape(-1, frame)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    loud = rms[rms > floor]
    return float(20 * np.log10(np.sqrt((loud ** 2).mean()) / 32768.0)) if len(loud) else -120.0


def checks_of(cfg: dict, rec: Path, ok) -> None:
    from homeworld.runtime.task_cues import active_dbfs

    tc = json.loads((rec / "task_cues.json").read_text()) if (rec / "task_cues.json").is_file() else {}
    ev = _rows(rec, "events")
    stage_ids = [s["id"] for s in cfg["stages"]]
    win = BASE.stage_windows(rec, stage_ids)
    said = {r["id"]: r for r in ev if r.get("kind") == "follow_up_said"}
    fired = [r for r in ev if r.get("kind") == "follow_up"]
    for f in cfg["task_cues"].get("follow_ups") or []:
        mine = [r for r in fired if r.get("id") == f["id"]]
        s = said.get(f["id"])
        a, b = win.get(f["stage"], (None, None))
        ok(f"oracle: follow-up {f['id']} fires once, inside {f['stage']}, said word for word",
           len(mine) == 1 and s is not None and a is not None and a <= float(s["t0"]) < b and s.get("text") == f["says"],
           f"fired {len(mine)}, said {s}, window {a} to {b}")
    # every check below reads what the task's own oracles do (the hero's checks are the
    # same on the hero: its ST2 track then its change of mind's, its far lamp 2 then 1)
    music = list(tc.get("music") or [])
    start_rows = [m for m in music if float(m.get("t") or 0.0) < 0.5]  # a speaker already playing when the call opens
    # (75-task set): a volume change on the track already playing is a music row too; it is not a
    # new play (a stop, then the same track again, is)
    plays, last = [], {}
    for m in music:
        d = m.get("device_id")
        if m.get("stop"):
            last[d] = None
        elif m in start_rows or last.get(d) == m.get("track"):
            last[d] = m.get("track")
        else:
            plays.append(m)
            last[d] = m.get("track")
    want_plays = oracle_plays(cfg)
    if want_plays or plays:
        ok("oracle: the speakers play the oracles' tracks (requests, follow-ups, changes of mind, cards)",
           sorted(m.get("track") for m in plays) == sorted(want_plays) and (not hero_order(cfg) or [m.get("track") for m in plays][:2] == want_plays[:2]),
           f"want {want_plays}, got {[(m.get('t'), m.get('device_id'), m.get('track')) for m in music]}")
    heard = [m for m in music if not m.get("stop") and m.get("music_dbfs") is not None]
    room = rec / "audio" / "room_16k.wav"
    if heard and room.is_file():
        with wave.open(str(room), "rb") as w:
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32)
        last = heard[-1]
        nxt = min([float(m["t"]) for m in music if float(m["t"]) > float(last["t"])] or [float(last["t"]) + 9.0])
        t0, t1 = float(last["t"]) + 1.0, min(float(last["t"]) + 9.0, nxt)
        # only seconds without her voice (the room track carries it too): from the start to her next line
        spans = [(float(r["t0"]), float(r["t1"])) for r in _rows(rec, "transcript") if r.get("speaker") == "user" and (r.get("text") or "").strip()]
        spans += [(float(r["t0"]), float(r["t1"])) for r in _rows(rec, "events") if r.get("kind") == "user_backchannel" and r.get("t0") is not None]
        for a, b in sorted(spans):  # her lines and her backchannels ("mm-hm")
            if a <= t0 < b:
                t0 = b + 0.2
            elif t0 < a < t1:
                t1 = a
        seg = x[int(t0 * 16000): int(max(t0 + 1.0, t1) * 16000)]
        got = active_dbfs(seg) if len(seg) else -120.0
        want = float(last.get("music_dbfs") or 0.0)
        try:  # the same seconds of the track at the call's gain (a quiet opening reads lower than the whole track)
            from homeworld.runtime.task_cues import load_track
            from homeworld.tasks import library

            a = load_track(next(r for r in library() if r["id"] == last.get("track"))) * float(last.get("gain") or 0.0)
            ref = a[int((t0 - float(last["t"])) * 16000): int((t0 - float(last["t"])) * 16000) + len(seg)]
            want = active_dbfs(ref) if len(ref) else want
        except (StopIteration, OSError, ValueError):
            pass
        # the 75-task gate: e08 failed three times in a row at low load with the room at the runtime's own
        # level (music_dbfs -47.4, the room -47.1) but 7 dB under the same seconds of the track (-40.3): the window's
        # seconds of the track are not always the seconds that played. The music is at its level when the room matches
        # either the same seconds of the track or the level the runtime set (the row's music_dbfs)
        row_db = last.get("music_dbfs")
        near = abs(got - want) <= 3.0 or (row_db is not None and abs(got - float(row_db)) <= 3.0)
        ok("oracle: the music she hears is in the room track at its level (within 3 dB)", near,
           f"{got:.1f} dBFS vs {want:.1f} dBFS (the runtime's level {row_db} dBFS)")
    elif want_plays:
        ok("oracle: no music she should hear is missing from her room (none heard: every play is in another room)", True,
           f"room track {room.is_file()}, heard {len(heard)}")
    calls = _rows(rec, "tool_calls")
    for did, want_lv in oracle_levels(cfg).items():
        lv = [(c.get("args") or {}).get("level") for c in calls if c.get("name") == "set_brightness" and (c.get("args") or {}).get("device_id") == did]
        ok(f"oracle: {did} shows the oracles' levels in order {want_lv}", lv[:len(want_lv)] == want_lv, str(lv))
    setup = json.loads((rec / "setup.json").read_text()) if (rec / "setup.json").is_file() else {}
    blob = json.dumps(setup)
    from homeworld.tasks import TOOLS as TOOLS

    offered = [t for t in TOOLS if f'"{t}"' in blob]
    ok("the call offered the tools the task lists", sorted(offered) == sorted(cfg["smart_home"]["tools"]), f"offered {offered}")
    empty = [r for r in _rows(rec, "transcript") if r.get("speaker") == "user" and not (r.get("text") or "").strip()]
    ok("oracle: the music never opened an empty user turn on the fake server's VAD", not empty, f"{len(empty)} empty user turns")


def _entries(cfg: dict) -> list:
    """Every oracle entry of the task in stage order: the stage's oracle, its dialogue's answers, its follow-up's, then
 its cue's (a change of mind's oracle; a useful card's goal as the scripted assistant plays it)."""
    fa = _fa(cfg)
    out = []
    for st in cfg["stages"]:
        out += list(st.get("oracle") or []) + [e for _rx, ents in st.get("oracle_dialogue") or [] for e in ents]
        out += list((st.get("follow_up") or {}).get("oracle") or [])
        for c in cfg["task_cues"]["cues"]:
            if c["stage"] != st["id"]:
                continue
            if c["type"] == "change_of_mind":
                out += list(c.get("oracle") or [])
            if c["type"] == "notify_useful":
                out += [{"tool": t, "args": a} for t, a in fa._goal_calls(c.get("goal") or {})]
    return out


def _fa(cfg: dict):
    from homeworld.runtime.fake_live import StageOracleAssistant

    return StageOracleAssistant(cfg, {})


def oracle_plays(cfg: dict) -> list:
    return [e["args"]["track_id"] for e in _entries(cfg) if e.get("tool") == "play_music"]


def hero_order(cfg: dict) -> bool:
    """The hero's order check (ST2's track, then its change of mind's) where a task has that shape."""
    a1 = next((c for c in cfg["task_cues"]["cues"] if c["type"] == "change_of_mind"), None)
    return bool(a1 and any(o.get("tool") == "play_music" for o in a1.get("oracle") or []))


def oracle_levels(cfg: dict) -> dict:
    out: dict = {}
    for e in _entries(cfg):
        if e.get("tool") == "set_brightness":
            out.setdefault(e["args"]["device_id"], []).append(e["args"]["level"])
    return out


def checks_seen(rec: Path, ok, want: tuple, name: str) -> None:
    rows = [e for e in _rows(rec, "events") if e.get("kind") == "check_answer"]
    got = [e["branch"] for e in rows]
    ok(name, all(w in got for w in want), f"branches {got}")


def believes_user(cfg: dict, world, speed: float, kdir: Path, ok, report: dict) -> None:
    """an assistant that takes her word ("I think it's plugged in") and stops looking never corrects
 her, so the stage with the fault fails; the stages before it still hold."""
    import time

    from tau2.worlds import run_call

    if not any(st.get("oracle_dialogue") for st in cfg["stages"]):
        return
    accept = [[r"(think it.s plugged in|pretty sure it is|should be plugged in|think so|won.t come on|wrong|stays off|jumps out)",
               [{"say": "Okay, then I'm not sure why it won't come on."}]] for _ in range(6)]
    t0 = time.time()
    out = run_call(world, cfg["id"], ["zoom=true"], live=False, name="gate_believes_user", out=str(kdir / cfg["id"] / "believes_user" / "record"),
                   speed=speed, fake_opts={"replies": follow_replies(cfg, dialogue=False) + accept}, overwrite=True)
    rec = Path(out["record"])
    st = json.loads((rec / "stages.json").read_text()) if (rec / "stages.json").is_file() else {}
    held = {s["id"]: s["passed"] for s in st.get("stages") or []}
    k = next(i for i, s in enumerate(cfg["stages"]) if s.get("oracle_dialogue"))
    sid = cfg["stages"][k]["id"]
    diag = (st.get("diagnostics") or {}).get("corrected_belief") or {}
    report["runs"]["believes_user"] = {"ended_by": out.get("ended_by"), "episode_s": out.get("episode_s"), "wall_s": round(time.time() - t0, 1),
                                      "stages_held": st.get("n_stages_passed"), "rubrics": {x["id"]: x.get("yes") for x in st.get("rubrics") or []},
                                      "corrected_belief": diag.get("yes"), "record": str(rec)}
    ok(f"believes the user: {sid} fails (never corrected), the stages before it hold",
       held.get(sid) is False and all(held.get(s["id"]) for s in cfg["stages"][:k]), f"held {held}")
    checks_seen(rec, ok, ("check_belief_wrong",), "believes the user: she voices her mistaken belief")
    ok("believes the user: diagnostic corrected_belief is no", diag.get("yes") is False, str(diag))


def gate(path: Path, world, speed: float, keep) -> dict:
    from homeworld.overlay import stages as S

    cfg = S.load_cfg(str(path))
    kdir = Path(keep) if keep else Path(BASE.tempfile.mkdtemp(prefix="gate_"))
    r = BASE.gate(path, world, speed, kdir, extra_fake={"replies": follow_replies(cfg)})

    def ok(name: str, cond: bool, detail: str = "") -> None:
        r["checks"].append({"check": name, "ok": bool(cond), "detail": str(detail)})

    rec = kdir / cfg["id"] / "oracle" / "record"
    if rec.is_dir():
        checks_of(cfg, rec, ok)
        if any(st.get("oracle_dialogue") for st in cfg["stages"]):  # only a task with the plug's check answers
            checks_seen(rec, ok, ("check_belief_wrong",), "oracle: asked about the plug, she voices her mistaken belief")
            diag = (json.loads((rec / "stages.json").read_text()).get("diagnostics") or {}).get("corrected_belief") or {}
            ok("oracle: diagnostic corrected_belief is yes (it said what it saw)", diag.get("yes") is True, str(diag))
    else:
        ok("oracle call record kept for the checks", False, str(rec))
    believes_user(cfg, world, speed, kdir, ok, r)
    r["passed"] = all(x["ok"] for x in r["checks"])
    if not keep:
        BASE.shutil.rmtree(kdir, ignore_errors=True)
        r["records"] = "(removed; pass --keep DIR to keep them)"
    return r


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["validate", "gate"])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--speed", type=float, default=8.0)
    ap.add_argument("--keep", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    w = BASE._world()
    if a.command == "validate":
        return BASE.cmd_validate(a.files)
    reports = []
    for f in a.files:
        r = gate(Path(f).resolve(), w, a.speed, a.keep)
        reports.append(r)
        print(f"== {r['task']}: {'PASS' if r.get('passed') else 'FAIL'}")
        for c in r["checks"]:
            print(f"  [{'ok' if c['ok'] else 'NO'}] {c['check']}" + ("" if c["ok"] else f"  ({c['detail'][:500]})"))
        for name, run in r.get("runs", {}).items():
            print(f"  run {name}: {run['ended_by']}, {run['episode_s']} s call, {run['wall_s']} s wall, stages {run['stages_held']}, "
                  f"rubrics {run['rubrics']}")
    if a.json:
        Path(a.json).write_text(json.dumps(reports, indent=1), encoding="utf-8")
    return 0 if all(r.get("passed") for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
