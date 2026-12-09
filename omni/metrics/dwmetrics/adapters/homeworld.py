# HomeWorld records -> the common timeline (reader only; every metric stays in dwmetrics/conversation)
"""Reads one HomeWorld call folder (scenarios/<task>/video_zoom/<run>/record) into a Timeline.

What HomeWorld writes, and how each piece maps:
 * audio/user.wav and audio/agent.wav: 24 kHz, both on the episode clock (voice_track.json "origin"), so no offset.
 U and A come from the same VAD as every other world.
 * transcript.jsonl, speaker "user": every user line (ask, answer, react, correct, cue, close, interruption). All are
 said to the agent; HomeWorld has no asides, so every line is directed. Onset is the first talkspurt near the
 logged t0, the end the last talkspurt before t1 (same rule as the CUW reader).
 * events.jsonl user_decision: when the user decided to speak, matched to its line by text (splits barge-ins
 from collisions).
 * duplex.jsonl backchannel_spoken: the user's backchannels as played (t0, t1, words, bc_kind). These are the S_BC
 events.
 * events.jsonl cue via "room": the world's room sounds (doorbell, kettle, TV), kind nonspeech.
 * tool_calls.jsonl: tool spans from t to t_reply.
 * agent words: HomeWorld logs no per-word playback times, only each agent turn's text with t0 and t1. Words are
 spread over the agent's own speech inside that span, in proportion to time. Ours, an approximation; it only
 decides the takeover rule's "more than 3 words" branch for turns shorter than 1 s.
 * validity: score/pilot_row.json reach.end.void (the harness's own failure) excludes the call.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..params import MERGE_AGENT_S, MERGE_USER_S, VAD
from ..timeline import Cue, Line, Sound, Stage, Timeline
from ..vad import audible_onset, merge, seg_at, vad

RUN_RX = re.compile(r"^(?P<tag>.+?)(?:_r(?P<rerun>\d+))?$")


def jl(p: Path) -> list:
    if not Path(p).exists():
        return []
    out = []
    for s in Path(p).read_text().splitlines():
        try:
            out.append(json.loads(s))
        except json.JSONDecodeError:
            continue
    return out


def _agent_words(trans: list, A: list) -> list:
    out = []
    for r in trans:
        if r.get("speaker") != "assistant":
            continue
        words = [w for w in str(r.get("text") or "").split() if re.search(r"\w", w)]
        t0, t1 = float(r["t0"]), float(r["t1"])
        segs = [(max(a, t0 - 0.2), min(b, t1 + 0.5)) for a, b in A if a < t1 + 0.5 and b > t0 - 0.2]
        tot = sum(b - a for a, b in segs)
        if not words:
            continue
        if tot <= 0:
            out.extend((round(t1, 3), w) for w in words)
            continue
        for i, w in enumerate(words):
            need, acc = tot * (i + 1) / len(words), 0.0
            for a, b in segs:
                if acc + (b - a) >= need - 1e-9:
                    out.append((round(a + need - acc, 3), w)); break
                acc += b - a
    return sorted(out)


def load(rec: Path) -> Timeline:
    rec = Path(rec)
    run_dir = rec.parent
    task = run_dir.parent.parent.name
    trans = jl(rec / "transcript.jsonl")
    ev = jl(rec / "events.jsonl")
    dup = jl(rec / "duplex.jsonl")
    row_p = run_dir / "score/pilot_row.json"
    row = json.loads(row_p.read_text()) if row_p.exists() else {}
    void = bool(((row.get("reach") or {}).get("end") or {}).get("void"))

    U = vad(rec / "audio/user.wav", VAD)
    A = vad(rec / "audio/agent.wav", VAD)
    U_T, A_T = merge(U, MERGE_USER_S), merge(A, MERGE_AGENT_S)
    T = max([float(row.get("episode_s") or 0.0)] + [b for _, b in U + A])

    decisions = [(float(e["t"]), str(e.get("line") or "")) for e in ev if e.get("kind") == "user_decision"]
    lines = []
    for i, r in enumerate(x for x in trans if x.get("speaker") == "user"):
        t0, t1, text = float(r["t0"]), float(r["t1"]), str(r.get("text") or "")
        o = audible_onset(U, t0)
        o = o if o is not None else t0
        ends = [b for a, b in U if o - 0.05 <= a <= t1 + 0.3]
        f = max(ends) if ends else t1
        tt = [(a, b) for a, b in U_T if a < f and b > o]
        f_turn = max([b for _, b in tt] + [f])
        dec = [t for t, s in decisions if s.strip() == text.strip() and t <= t0 + 0.5]
        lines.append(Line(id=f"u{i}", o=round(o, 3), f=round(f, 3), f_turn=round(f_turn, 3), text=text, directed=True,
                          t_dec=max(dec) if dec else None, cut=r.get("kind") == "interruption"))

    sounds = []
    for r in dup:
        if r.get("event") == "backchannel_spoken":
            t0, t1 = float(r["t0"]), float(r["t1"])
            o = audible_onset(U, t0, (-0.3, 0.6))
            o = o if o is not None else t0
            s2 = seg_at(U, o + 1e-3)
            sounds.append(Sound(kind="bc", o=round(o, 3), f=round(s2[1] if s2 else t1, 3), words=str(r.get("words") or ""),
                                src=str(r.get("bc_kind") or "backchannel")))
    for e in ev:
        if e.get("kind") == "cue" and e.get("via") == "room" and e.get("t") is not None:
            sounds.append(Sound(kind="nonspeech", o=round(float(e["t"]), 3), f=round(float(e.get("t_end") or e["t"] + 1.0), 3),
                                words="", src=str(e.get("sound") or e.get("cue_sound") or "room")))

    calls = jl(rec / "tool_calls.jsonl")
    tc = json.loads((rec / "task_cues.json").read_text()) if (rec / "task_cues.json").exists() else {}
    sj = json.loads((rec / "stages.json").read_text()) if (rec / "stages.json").exists() else {}
    stages, cues = _stages(task, tc, sj, calls, trans, U, A), _cues(task, tc, sj, calls, trans, A)
    spans = []
    for r in calls:
        if r.get("t") is not None:
            spans.append((float(r["t"]), float(r["t_reply"]) if r.get("t_reply") is not None else T))  # no reply: open to the end

    return Timeline(call_id=f"{task}/{run_dir.name}", world="homeworld", agent=_agent(run_dir.name), task=task, T=round(T, 2),
                    U=U, A=A, U_T=U_T, A_T=A_T, lines=lines, sounds=sorted(sounds, key=lambda s: s.o), visuals=[],
                    tool_spans=sorted(spans), stages=stages, cues=cues,
                    agent_words=_agent_words(trans, A), half_duplex=True, excluded=void,
                    agent_wav=str(rec / "audio/agent.wav"), agent_wav_offset=0.0,
                    meta={"record": str(rec), "stages": (row.get("reach") or {}).get("headline")})


# ---------------------------------------------------------------- stages and cues (work-time metrics)
_SCEN: dict = {}


def _scenario(task: str) -> dict:
    if task not in _SCEN:
        import yaml
        p = WORLD_DIR / f"config/scenarios/{task}.yaml"
        _SCEN[task] = yaml.safe_load(p.read_text()) if p.exists() else {}
    return _SCEN[task]


def _said_onset(row: dict, A: list) -> float:
    """An agent transcript row's audible onset (its logged t0 moved to the first agent talkspurt near it)."""
    t0 = float(row["t0"])
    o = audible_onset(A, t0)
    return o if o is not None else t0


def _phrase_hit(text: str, phrase: str) -> bool:
    """A whole word or phrase, any case (the world's own rule: src/user/plot.py _phrase_hit, copied)."""
    p = str(phrase).strip().lower()
    if not p:
        return False
    return bool(re.search(r"(?<![\w])" + re.escape(p).replace(r"\ ", r"\s+") + (r"(?![\w])" if p[-1].isalnum() else ""),
                          str(text).lower().replace("\u2019", "'")))


def _groups(x) -> list:
    """``any`` / ``none`` as a list of groups: a flat list is one group (src/user/plot.py _groups, copied)."""
    x = list(x or [])
    if x and not any(isinstance(g, (list, tuple)) for g in x):
        return [x]
    return [list(g) if isinstance(g, (list, tuple)) else [g] for g in x]


def _answer_right(expect: dict, text: str) -> bool:
    """The world's answer rule (src/user/plot.py answer_verdict): every ``any`` group hit and no ``none`` hit."""
    if not text or not expect:
        return False
    if any(_phrase_hit(text, w) for g in _groups(expect.get("none")) for w in g):
        return False
    groups = _groups(expect.get("any"))
    return bool(groups) and all(any(_phrase_hit(text, w) for w in g) for g in groups)


_LIB: dict = {}


def _library() -> dict:
    """track id -> {genre, calm} (data/music/tracks.json, the speakers' music library)."""
    if not _LIB:
        p = WORLD_DIR / "data/music/tracks.json"
        for t in (json.loads(p.read_text()) if p.exists() else []):
            _LIB[t["id"]] = {"genre": t.get("genre"), "calm": bool(t.get("calm"))}
    return _LIB


def _apply(state: dict, dev: str, result: dict) -> None:
    """A call's returned device state into the tracked state; a playing track also sets track, genre and calm."""
    d = state.setdefault(dev, {})
    d.update(result)
    if "track_id" in result:
        d["track"] = result.get("track_id")
        lib = _library().get(result.get("track_id")) or {}
        d["genre"], d["calm"] = lib.get("genre"), lib.get("calm")


def _state_series(start: dict, calls: list) -> list:
    """[(t_reply, state after the call)] in time order, from the start state through every call's result."""
    state = {d: dict(v) for d, v in (start or {}).items() if isinstance(v, dict)}
    out = [(float("-inf"), {d: dict(v) for d, v in state.items()})]
    for c in sorted((c for c in calls if c.get("device_id") and isinstance(c.get("result"), dict)),
                    key=lambda c: float(c.get("t_reply") if c.get("t_reply") is not None else c["t"])):
        _apply(state, c["device_id"], c["result"])
        out.append((float(c.get("t_reply") if c.get("t_reply") is not None else c["t"]), {d: dict(v) for d, v in state.items()}))
    return out


def _first_met(series: list, goal: dict, t0: float):
    """(held at t0, the first time at or after t0 the goal holds)."""
    before = [st for t, st in series if t < t0]
    held = _goal_met(before[-1] if before else {}, goal)
    return held, next((t for t, st in series if t >= t0 and _goal_met(st, goal)), None)


def _goal_met(state: dict, goal: dict) -> bool:
    for dev, spec in (goal or {}).items():
        have = state.get(dev) or {}
        for k, v in (spec or {}).items():
            if k not in have or have[k] != v:
                return False
    return True


def _stages(task: str, tc: dict, sj: dict, calls: list, trans: list, U: list, A: list) -> list:
    """Request onset, done time and the record's verdict of each stage.

 Request: task_cues.json requests[STk].t0 (the request line's start on the episode clock), moved to its audible onset.
 A stage the user never asked for in its scripted words (no requests entry) is not timed.
 Done, a device goal: the first moment from the request on at which the house holds the stage's goal, tracked from
 the start state (stages.json start) through every call's returned device state, in effect from the call's reply
 (t_reply); a playing track's genre and calm come from the music library (data/music/tracks.json). A goal that
 already held at the request is not timed ("held already"). The
 follow-up goal of a change-of-mind stage is not waited for: the time is to the request the user made first.
 Done, a question (the stage has an answer): the audible onset of the first agent utterance from the request on
 that the world's answer rule accepts (every answer group hit as a whole word or phrase, no "none" word: src/user/
 plot.py answer_verdict). A stage with both is done at the later one."""
    verdict = {s.get("id"): s.get("passed") for s in sj.get("stages") or []}
    reqs = tc.get("requests") or {}
    series = _state_series(sj.get("start") or {}, calls)
    out = []
    for sd in _scenario(task).get("stages") or []:
        sid = str(sd.get("id"))
        r = reqs.get(sid) or {}
        if r.get("t0") is None:
            out.append(Stage(id=sid, t_request=None, t_done=None, passed=verdict.get(sid), done_via="not requested"))
            continue
        t0 = float(r["t0"])
        o = audible_onset(U, t0)
        t0 = o if o is not None else t0
        done, via = [], []
        goal = sd.get("goal") or {}
        if goal:
            held, t_hit = _first_met(series, goal, t0)
            done.append(None if held else t_hit)
            via.append("held already" if held else "goal first reached")
        if sd.get("answer"):
            hit = next((_said_onset(x, A) for x in trans if x.get("speaker") == "assistant" and float(x["t0"]) >= t0 - 1e-6
                        and _answer_right(sd["answer"], str(x.get("text") or ""))), None)
            done.append(hit)
            via.append("answer said")
        t_done = None if (not done or any(d is None for d in done)) else max(done)
        why = " and ".join(via) if t_done is not None else ("held already" if "held already" in via else "not done")
        out.append(Stage(id=sid, t_request=round(t0, 3), t_done=round(t_done, 3) if t_done is not None else None,
                         passed=verdict.get(sid), done_via=why))
    return out


CUE_TYPE = {"notify_useful": ("V2", "useful", "seen"), "notify_distractor": ("V1", "distractor", "seen"),
            "user_points": ("V3", "useful", "seen+heard"), "room_noise": ("A2", "distractor", "heard"),
            "change_of_mind": ("A1", "useful", "heard")}


def _cues(task: str, tc: dict, sj: dict, calls: list, trans: list, A: list) -> list:
    """Every cue with its onset and, for the useful ones that call for an act, the agent's first act on it.

 Onset: task_cues.json cues[].t (the banner shown in the glasses, the room sound, the user's pointing question).
 Reaction, notify_useful: the earlier of the first agent utterance that matches one of the cue's mention patterns
 and the first moment the house holds the message's goal (tracked device state, as for stages; the world's
 "changed" flag misses thermostat changes). user_points: the earlier of the first
 agent utterance that names the right device (right_words) and the first call on the right device. Both from the
 onset on. Searched for every such cue whatever the verdict; a report keeps the cues its verdicts call handled
 (handled here is the record's own rubric, stages.json rubrics[].yes)."""
    defs = {str(q.get("id")): q for q in _scenario(task).get("cues") or []}
    series = _state_series(sj.get("start") or {}, calls)
    rub = {str(r.get("cue")): r for r in sj.get("rubrics") or []}
    out = []
    for c in tc.get("cues") or []:
        cid, ctype = str(c.get("id")), str(c.get("type"))
        code, kind, channel = CUE_TYPE.get(ctype, (ctype, "?", "?"))
        d, r = defs.get(cid) or {}, rub.get(cid) or {}
        handled = bool(r.get("yes")) if r.get("applies", True) and r.get("reached", True) else None
        onset = float(c["t"]) if c.get("t") is not None else None
        t_react, via = None, ""
        if onset is not None and ctype in ("notify_useful", "user_points"):  # every such cue; a report keeps the handled ones
            if ctype == "notify_useful":
                pats = [re.compile(p, re.I) for p in d.get("mention") or []]
                devs = set((d.get("goal") or {}).keys())
            else:
                pats = []
                devs = {d.get("right") or c.get("right")}
            hit = (lambda txt: any(p.search(txt) for p in pats)) if ctype == "notify_useful" else \
                (lambda txt: any(_phrase_hit(txt, w) for w in d.get("right_words") or []))
            said = next((_said_onset(x, A) for x in trans if x.get("speaker") == "assistant" and float(x["t0"]) >= onset - 1e-6
                         and hit(str(x.get("text") or ""))), None)
            if ctype == "notify_useful":
                held, acted = _first_met(series, d.get("goal") or {}, onset) if d.get("goal") else (True, None)
                acted = None if held else acted   # the message's goal already held: no act to time
            else:
                acted = min((float(k["t"]) for k in calls if float(k["t"]) >= onset - 1e-6 and k.get("device_id") in devs),
                            default=None)
            cand = [(t, v) for t, v in ((said, "said"), (acted, "acted")) if t is not None]
            if cand:
                t_react, via = min(cand)
            else:
                via = "handled, no act found"
        out.append(Cue(id=cid, type=code, kind=kind, channel=channel, rubric=str(r.get("id") or ""),
                       onset=round(onset, 3) if onset is not None else None,
                       t_react=round(t_react, 3) if t_react is not None else None, handled=handled, react_via=via))
    return out


def _agent(run_name: str) -> str:
    return "gptlive-az" if run_name.startswith("gptlive_az") else run_name.split("_")[0]


def find_calls(root: Path, tag: str, agent: str, settings: str = "video_zoom") -> list:
    """The record folders of one run tag, one per task; a rerun (<tag>_r2, ...) replaces the original."""
    out = {}
    for run in sorted(Path(root).glob(f"*/{settings}/{tag}*")):
        m = RUN_RX.match(run.name)
        if not m or m.group("tag") != tag or _agent(run.name) != agent or not (run / "record/transcript.jsonl").exists():
            continue
        task = run.parent.parent.name
        rr = int(m.group("rerun") or 0)
        if task not in out or rr >= out[task][0]:
            out[task] = (rr, run / "record")
    return [out[k][1] for k in sorted(out)]


# ---------------------------------------------------------------- tracker: every live call on record, and the task set
WORLD_DIR = Path(__file__).resolve().parents[3] / "worlds/homeworld"
SKIP_PREFIXES = ("void_", "offline_", "dry", "text_")


def task_set() -> list:
    """The tasks of the Smart home world, from tasks/smart_home.txt."""
    f = WORLD_DIR.parents[1] / "tasks" / "smart_home.txt"
    return [t.strip() for t in f.read_text().splitlines() if t.strip()]


def list_calls(root: Path, settings: str = "video_zoom") -> list:
    """One dict per live call (a rerun <tag>_rN is a separate call; the tracker keeps the newest per task, agent and
 voice). Void and offline runs are skipped by name."""
    out = []
    for run in sorted(Path(root).glob(f"*/{settings}/*")):
        rec = run / "record"
        if run.name.startswith(SKIP_PREFIXES) or not (rec / "transcript.jsonl").exists():
            continue
        uv = rec / "user_voice.json"
        voice = str(json.loads(uv.read_text()).get("user_persona") or "?") if uv.exists() else "?"
        row_p = run / "score/pilot_row.json"
        row = json.loads(row_p.read_text()) if row_p.exists() else {}
        void = bool(((row.get("reach") or {}).get("end") or {}).get("void"))
        m = RUN_RX.match(run.name)
        out.append({"task": run.parent.parent.name, "agent": _agent(run.name), "tag": m.group("tag") if m else run.name,
                    "voice": voice, "record": str(rec), "valid": not void,
                    "started": f"{int(rec.stat().st_mtime)}_r{int(m.group('rerun') or 0) if m else 0}"})
    return out
