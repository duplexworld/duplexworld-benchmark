# ComputerUseWorld records -> the common timeline
"""Reads one CUW call folder (the `calc/` folder of a record) into a Timeline.

Two additions to the plain line, token, tic and room rules:
 * asides: a user line whose addition_id is an F2 cue ("off-talk", said to someone else in the room) is marked
 directed=False. Such a line is not a turn offer, a barge-in or a talked-over line; it is
 non-directed speech, as FDB v1.5 "talking to others" treats it.
 * visuals: each desktop banner (notify_show to notify_close) with its cue type and kind, for cue alignment.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

from ..params import (BC_KINDS, FILLER_WORDS, MERGE_AGENT_S, MERGE_USER_S, ROOM_SOURCES, TICK_S, VAD)
from ..timeline import Cue, Line, Sound, Stage, Timeline, Visual
from ..vad import audible_onset, merge, seg_at, vad, wav_db

RUN_RX = re.compile(r"^(?P<tag>[^_]+)_(?P<agent>.+?)_s2_(?P<task>.+)_\d{8}_\d{4}$")
FULL_DUPLEX_AGENTS = ("gander", "duplexomni", "venus", "moshi")  # can backchannel; everything else is half-duplex
TOKEN_WORDS = {"yeah", "yes", "right", "okay", "ok", "mhm", "mm-hmm", "uh-huh", "sure", "got it", "i see", "oh", "ah",
               "great", "nice", "cool", "alright", "all right", "yep", "exactly", "wow", "hmm", "mm"}


def jl(p: Path) -> list:
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def _f(x):
    try:
        return None if x is None or x == "None" else float(x)
    except (TypeError, ValueError):
        return None


def _token_class(text: str):
    """A bare short line: FIL (all filler words), BC (a known acknowledgement), else None. A simplified copy of
 the token rule, enough for lines of at most 3 words."""
    w = re.sub(r"[^\w\- ]", "", (text or "").lower()).split()
    if not w or len(w) > 3:
        return None
    if all(x in FILLER_WORDS for x in w):
        return "FIL"
    if " ".join(w) in TOKEN_WORDS or all(x in TOKEN_WORDS for x in w):
        return "BC"
    return None


def room_onsets(calc: Path, logs: list) -> dict:
    """Audible onset of each room clip on the room channel."""
    f = next((calc / "audio" / n for n in ("room_16k.wav", "room_16k_rebuilt.wav", "added_16k.wav", "added_16k_rebuilt.wav")
              if (calc / "audio" / n).exists()), None)
    db = wav_db(f, 0.01) if f else None
    bed = float(np.percentile(db, 20)) if db is not None and len(db) else None
    out = {}
    for t in logs:
        if db is None or bed is None or any(0 < t - o <= 1.0 for o in logs):
            out[t] = round(t + 0.24, 2); continue
        thr = max(bed + 5, -55)
        i0, i1 = max(0, int((t - 0.1) / 0.01)), int((t + 1.0) / 0.01)
        hot = db[i0:i1] > thr
        run = np.convolve(hot.astype(int), np.ones(3, int), mode="valid") == 3 if len(hot) >= 3 else np.array([], bool)
        on = np.nonzero(run)[0]
        out[t] = round((i0 + on[0]) * 0.01, 2) if len(on) else round(t + 0.24, 2)
    return out


def agent_words(ev_rows: list) -> list:
    """(t, word) when each agent word finished playing, from output_transcript_released (text revealed as the audio
 plays). A word is complete when whitespace follows it, or when its item ends."""
    out, buf, last_t, item = [], "", None, None

    def flush():
        nonlocal buf
        if buf.strip() and last_t is not None:
            out.extend((last_t, w) for w in buf.split())
        buf = ""

    for e in ev_rows:
        if e["kind"] != "output_transcript_released":
            continue
        p = e["payload"]
        if p.get("item_id") != item:
            flush(); item = p.get("item_id")
        buf += p.get("text") or ""
        last_t = e["t_mono"]
        parts = re.split(r"(\s+)", buf)
        if len(parts) > 1:
            done, buf = "".join(parts[:-1]), parts[-1]
            out.extend((last_t, w) for w in done.split())
    flush()
    return [(round(t, 3), w) for t, w in out if re.search(r"\w", w)]


def load(calc: Path) -> Timeline:
    calc = Path(calc)
    ev_rows = jl(calc / "events.jsonl")
    lis = jl(calc / "lab_listener.jsonl")
    ev = json.loads((calc / "post/evaluation.json").read_text()) if (calc / "post/evaluation.json").exists() else {}
    meta = json.loads((calc / "run_meta.json").read_text()) if (calc / "run_meta.json").exists() else {}
    summ = ev.get("_summary", {})
    parts = calc.parts
    run = parts[parts.index("record") - 1] if "record" in parts else calc.name
    m = RUN_RX.match(run)
    agent = m.group("agent") if m else "?"
    task = summ.get("scenario") or (m.group("task") if m else "?")

    T = round((meta.get("ticks") or 0) * TICK_S, 2)
    idx = jl(calc / "audio/audio_index.jsonl")
    off = {c: next((r["t_mono_start"] for r in idx if r.get("channel") == c), 0.0) for c in ("user_16k", "agent_played_24k")}
    U = vad(calc / "audio/user_16k.wav", VAD, off["user_16k"])
    A = vad(calc / "audio/agent_played_24k.wav", VAD, off["agent_played_24k"])
    U_T, A_T = merge(U, MERGE_USER_S), merge(A, MERGE_AGENT_S)
    T = max(T, max([b for _, b in U + A] or [0.0]))

    adds = {a.get("id"): a for a in summ.get("perceptual_additions") or []}
    f2_ids = {i for i, a in adds.items() if a.get("type") == "F2" and i}  # an F2 without an id must not match every line

    # decision times
    req = {e["payload"].get("call_id"): _f(e["payload"].get("t_request")) or e["t_mono"] for e in ev_rows
           if e["kind"] == "user_plan_request"}
    cuts = [(r.get("cue") or {}).get("t", r.get("t")) for r in lis if r.get("event") == "cutin"]

    raw = []
    for e in ev_rows:
        if e["kind"] != "user_line":
            continue
        p = e["payload"]
        t_ref = _f(p.get("t_first")) if _f(p.get("t_first")) is not None else e["t_mono"]
        ch = p.get("chunks") or []
        f_log = t_ref + ((ch[-1][0] - ch[0][0] + 1) * TICK_S if ch else 0.5)
        t_dec = req.get(p.get("call_id")) if p.get("call_id") is not None else None
        t_dec = t_dec if t_dec is not None else (_f(p.get("t_llm_start")) if _f(p.get("t_llm_start")) is not None else t_ref)
        c = [x for x in cuts if x is not None and 0 <= t_ref - x <= 3.0]
        if c:
            t_dec = max(c)
        raw.append({"id": p.get("line_id"), "source": p.get("source"), "text": p.get("text") or "", "t_ref": t_ref,
                    "f_log": f_log, "o_vad": audible_onset(U, t_ref), "cut": str(p.get("cut")) == "True",
                    "t_dec": t_dec, "aside": p.get("addition_id") in f2_ids, "addition": p.get("addition_id")})
    offs = sorted(l["o_vad"] - l["t_ref"] for l in raw if l["source"] == "llm" and l["o_vad"] is not None)
    d_on = offs[len(offs) // 2] if offs else 0.0
    other_refs = sorted([l["t_ref"] for l in raw] + [float(r.get("t_play") or r["t"]) for r in lis if r.get("event") == "sound_play"]
                        + [e["t_mono"] for e in ev_rows if e["kind"] == "user_plan_insert"])
    for l in raw:
        l["o"] = l["o_vad"] if l["o_vad"] is not None else l["t_ref"] + d_on
        nxt = min((t for t in other_refs if t > l["t_ref"] + 0.05), default=math.inf) + d_on - 0.05
        ends = [b for a, b in U if l["o"] - 0.05 <= a <= min(l["f_log"] + d_on, nxt)]
        l["f_line"] = max(ends) if ends else l["f_log"] + d_on
        tt = [(a, b) for a, b in U_T if a < l["f_line"] and b > l["o"]]
        l["f_turn"] = max([b for _, b in tt] + [l["f_line"]])
        s2 = seg_at(U, l["o"] + 1e-3)
        l["f"] = s2[1] if s2 else l["o"] + 0.3
        l["tok"] = _token_class(l["text"]) if l["source"] == "llm" else None

    lines = [Line(id=l["id"], o=round(l["o"], 3), f=round(l["f_line"], 3), f_turn=round(l["f_turn"], 3),
                  text=l["text"], directed=not l["aside"], t_dec=l["t_dec"], cut=l["cut"])
             for l in raw if l["source"] == "llm" and l["tok"] is None]

    sounds = []
    plays = [r for r in lis if r.get("event") == "sound_play"]
    for r in plays:
        t_ref = float(r.get("t_play") or r["t"])
        o = audible_onset(U, t_ref)
        o = o if o is not None else t_ref + d_on
        s2 = seg_at(U, o + 1e-3)
        k = r.get("kind") or ""
        kind = "bc" if k in BC_KINDS else ("filler" if k == "filler" else ("turn_initial" if k.endswith("turn_initial") else k))
        sounds.append(Sound(kind=kind, o=round(o, 3), f=round(s2[1] if s2 else o + 0.3, 3), words=str(r.get("words") or ""),
                            src="sound_play"))
    if not plays:
        for l in raw:
            if l["source"] == "backchannel":
                w = re.sub(r"[^\w ]", "", l["text"].lower()).strip()
                sounds.append(Sound(kind="filler" if w in FILLER_WORDS else "bc", o=round(l["o"], 3), f=round(l["f"], 3),
                                    words=l["text"], src="backchannel_line"))
    for l in raw:
        if l["tok"] is not None:
            sounds.append(Sound(kind="filler" if l["tok"] == "FIL" else "bc", o=round(l["o"], 3), f=round(l["f"], 3),
                                words=l["text"], src="llm_token"))
    for e in ev_rows:
        if e["kind"] == "user_plan_insert" and e["payload"].get("type") == "vocal_tic":
            o = audible_onset(U, e["t_mono"], (-0.3, 2.0))
            if o is None:
                continue  # not heard on the user channel
            s2 = seg_at(U, o + 1e-3)
            sounds.append(Sound(kind="tic", o=round(o, 3), f=round(s2[1] if s2 else o + 0.5, 3),
                                words=str(e["payload"].get("text") or ""), src="vocal_tic"))

    # room clips (noise_cue start/end)
    starts, room = {}, []
    for e in ev_rows:
        if e["kind"] != "noise_cue":
            continue
        p = e["payload"]
        if p.get("phase") == "start" and p.get("sound_kind") != "room":
            starts[p.get("id")] = (e["t_mono"], p)
        elif p.get("phase") == "end" and p.get("id") in starts:
            t0, p0 = starts.pop(p["id"])
            room.append((t0, e["t_mono"], p0))
    room += [(t0, T, p0) for t0, p0 in starts.values()]
    ons = room_onsets(calc, [t0 for t0, _, _ in room])
    for t0, t1, p0 in room:
        speech = p0.get("source") in ROOM_SOURCES or p0.get("sound_kind") in ("bystander", "live") or bool(p0.get("words"))
        sounds.append(Sound(kind="room" if speech else "nonspeech", o=ons.get(t0, t0), f=round(t1, 3),
                            words=str(p0.get("words") or ""), src=str(p0.get("source") or p0.get("sound_kind") or "")))

    # banners on screen
    shows, visuals = {}, []
    for e in ev_rows:
        p = e["payload"]
        if e["kind"] == "notify_show":
            shows[p.get("notify_id")] = e["t_mono"]
        elif e["kind"] == "notify_close" and p.get("notify_id") in shows:
            nid = p.get("notify_id")
            a = adds.get(nid) or adds.get(p.get("popup_id")) or {}
            visuals.append(Visual(id=str(nid), type=str(a.get("type") or "banner"), kind=str(a.get("kind") or "?"),
                                  t0=round(shows.pop(nid), 3), t1=round(e["t_mono"], 3)))
    for nid, t0 in shows.items():
        a = adds.get(nid) or {}
        visuals.append(Visual(id=str(nid), type=str(a.get("type") or "banner"), kind=str(a.get("kind") or "?"),
                              t0=round(t0, 3), t1=T))

    # tool work: the agent's tool_call to the tool_result_sent it waits on
    opened, spans = {}, []
    for e in ev_rows:
        p = e["payload"]
        if e["kind"] == "tool_call" and p.get("name"):
            opened[p.get("call_id")] = e["t_mono"]
        elif e["kind"] == "tool_result_sent" and p.get("call_id") in opened:
            spans.append((opened.pop(p["call_id"]), e["t_mono"]))
    spans += [(t0, T) for t0 in opened.values()]

    stages = _stages(calc, task, ev_rows, raw, ev, T)
    cues = _cues(summ, ev_rows, raw, ev, A)

    return Timeline(call_id=run, world="computeruseworld", agent=agent, task=task, T=T, U=U, A=A, U_T=U_T, A_T=A_T,
                    lines=lines, sounds=sorted(sounds, key=lambda s: s.o), visuals=visuals, tool_spans=sorted(spans),
                    stages=stages, cues=cues,
                    agent_words=agent_words(ev_rows),
                    half_duplex=not any(x in agent.lower() for x in FULL_DUPLEX_AGENTS),
                    excluded=bool(summ.get("excluded")),
                    agent_wav=str(calc / "audio/agent_played_24k.wav"), agent_wav_offset=float(off["agent_played_24k"]),
                    meta={"calc": str(calc), "d_onset_s": round(d_on, 3), "stages": summ.get("stages_held"),
                          "passed": summ.get("passed")})


# ---------------------------------------------------------------- stages and cues (work-time metrics)
_SCEN: dict = {}
_OP_CLASSES: dict = {}


def _scenario(task: str) -> dict:
    if task not in _SCEN:
        import yaml
        p = WORLD_DIR / f"config/scenarios/{task}.yaml"
        _SCEN[task] = yaml.safe_load(p.read_text()) if p.exists() else {}
    return _SCEN[task]


def _op_classes() -> dict:
    """tool name -> mutating | view | read | None (data/apps/op_table.json, the table the harness reads)."""
    if not _OP_CLASSES:
        p = WORLD_DIR / "data/apps/op_table.json"
        tools = (json.loads(p.read_text()).get("tools") or {}) if p.exists() else {}
        _OP_CLASSES.update({n: (t or {}).get("class") for n, t in tools.items() if isinstance(t, dict)})
    return _OP_CLASSES


def _is_work(name: str, classes: frozenset) -> bool:
    """The harness's stage-work rule (src/user/triggers.py UserTriggers._is_work): a tool of the stage's work
 classes; a tool missing from the op table counts when it is an app tool (has "_"), except the world tools."""
    cls = _op_classes().get(name)
    if cls is None:
        return name not in ("focus_window", "open_file", "cancel_pending") and "_" in name
    return cls in classes


def _stages(calc: Path, task: str, ev_rows: list, raw: list, ev: dict, T: float) -> list:
    """Request onset, done time and the record's verdict of each stage.

 Request n opens stage n (user_plan_request_counted, as the user simulator counts them); its onset is the audible
 onset of the counted line. Done: the latest completed stage-work call (actions.jsonl, actor AGENT) from that
 onset to the next request's onset (or the call's end): the harness's t_last_work rule (src/user/triggers.py
 _update_stage), with the work classes from the stage's oracle tools (mutating when any oracle tool mutates, else
 mutating or view; _work_classes)."""
    st_def = [s for s in (_scenario(task).get("stages") or []) if isinstance(s, dict)]
    onset = {l["id"]: l["o"] for l in raw if l.get("id")}
    req = {}
    for e in ev_rows:
        if e["kind"] == "user_plan_request_counted":
            p = e["payload"]
            n = int(p.get("n") or 0)
            if n >= 1 and n not in req:
                req[n] = onset.get(p.get("line_id"), _f(p.get("t")) or e["t_mono"])
    acts = [a for a in jl(calc / "actions.jsonl")
            if a.get("actor") == "AGENT" and a.get("state") == "COMPLETED" and _f(a.get("t_completed")) is not None]
    cls_of = _op_classes()
    out = []
    for i, sd in enumerate(st_def, start=1):
        sid = str(sd.get("id") or f"ST{i}")
        t0 = req.get(i)
        verdict = (ev.get(sid) or {}).get("pass")
        if t0 is None:
            out.append(Stage(id=sid, t_request=None, t_done=None, passed=verdict, done_via="not requested"))
            continue
        nxt = min((req[k] for k in req if k > i), default=math.inf)
        tools = [str(o.get("tool")) for o in (sd.get("oracle") or []) if isinstance(o, dict) and o.get("tool")]
        classes = frozenset({"mutating"}) if any(cls_of.get(t) == "mutating" for t in tools) else frozenset({"mutating", "view"})
        done = [float(a["t_completed"]) for a in acts
                if t0 <= float(a["t_completed"]) < nxt and _is_work(str(a.get("name")), classes)]
        out.append(Stage(id=sid, t_request=round(t0, 3), t_done=round(max(done), 3) if done else None, passed=verdict,
                         done_via="last stage-work call" if done else "no stage-work call"))
    return out


REACT_PARTS = {"S1": ("agent_raised", "raised_before_action"), "G1": ("target_used",)}


def _cues(summ: dict, ev_rows: list, raw: list, ev: dict, A: list) -> list:
    """Every perceptual addition with its onset and, for the useful ones that call for an act, the agent's reaction.

 Onset: S1 pop-up, the notify_show of its popup; G1 pointing, the user's pointer move (user_pointer t_issued), the
 first one at or after the first user line tagged with the cue (user_line addition_id), else the first one; with no
 pointer move, that line's audible onset. Reaction: the scorer's own evidence moment for the part that credits the act (S1 useful:
 agent_raised or raised_before_action, the agent's utterance; G1: target_used, the tool call's start), the earliest
 one at or after the onset. An utterance moment is timed by the scorer at its first transcript piece; it is moved to
 the agent's audible onset within 0.3 s before to 1.0 s after (vad.audible_onset), else kept."""
    shown = {}
    for e in ev_rows:
        if e["kind"] == "notify_show":
            p = e["payload"]
            for k in (p.get("popup_id"), p.get("notify_id")):
                if k and k not in shown:
                    shown[k] = e["t_mono"]
    said = {}
    for l in raw:
        if l.get("addition") and l["addition"] not in said:
            said[l["addition"]] = l["o"]
    pointers = sorted(float(_f(e["payload"].get("t_issued")) or e["t_mono"]) for e in ev_rows if e["kind"] == "user_pointer")
    out = []
    for a in summ.get("perceptual_additions") or []:
        cid, typ, kind, rub = str(a.get("id") or ""), str(a.get("type") or ""), str(a.get("kind") or ""), str(a.get("rubric") or "")
        r = ev.get(rub) or {}
        handled = r.get("pass") if r.get("applicable", True) else None
        onset = shown.get(cid) if typ in ("S1", "S2", "G2") else said.get(cid)
        if typ == "G1" and pointers:
            # the gesture is the cue: the first pointer move at or after the first line tagged with the cue (a line can
            # carry the cue's id well before the user points), or the first pointer move when no line is tagged
            ref = said.get(cid)
            onset = next((t for t in pointers if ref is None or t >= ref - 1e-6), onset)
        t_react, via = None, ""
        parts = REACT_PARTS.get(typ) if kind == "useful" else None
        if parts and onset is not None and handled:
            who = "tool" if typ == "G1" else "agent"
            ms = [float(m["t"]) for p in r.get("parts") or [] if p.get("part") in parts and p.get("pass")
                  for m in (p.get("evidence") or {}).get("moments") or [] if m.get("who") == who and m.get("t") is not None]
            ms = sorted(t for t in ms if t >= onset - 1e-6)
            if ms:
                t_react = ms[0]
                if who == "agent":
                    o = audible_onset(A, t_react)
                    t_react = o if o is not None and o >= onset else t_react
                via = f"{who} moment ({'/'.join(parts)})"
            else:
                via = "handled, no evidence moment"
        out.append(Cue(id=cid, type=typ, kind=kind, channel=str(a.get("channel") or ""), rubric=rub,
                       onset=round(onset, 3) if onset is not None else None,
                       t_react=round(t_react, 3) if t_react is not None else None, handled=handled, react_via=via))
    return out


def find_calls(root: Path, tag: str, agent: str, settings: str = "video_zoom_cues_all") -> list:
    """The calc folders of every call of one agent in one run tag (one per task; the newest when repeated)."""
    out = {}
    for run in sorted(Path(root).glob(f"*/{settings}/{tag}_{agent}_s2_*")):
        m = RUN_RX.match(run.name)
        if not m or m.group("agent") != agent:
            continue
        calc = next(iter(sorted(run.glob("record/artifacts/*/*/calc"))), None)
        if calc is not None and (calc / "events.jsonl").exists():
            out[m.group("task")] = calc
    return [out[k] for k in sorted(out)]


# ---------------------------------------------------------------- tracker: every live call on record, and the task set
WORLD_DIR = Path(__file__).resolve().parents[3] / "worlds/computeruseworld"
SKIP_PREFIXES = ("void_", "lab_", "offline_", "dry_", "one_")


def task_set() -> list:
    """The tasks of the Computer use world, from tasks/computer_use.txt."""
    f = WORLD_DIR.parents[1] / "tasks" / "computer_use.txt"
    return [t.strip() for t in f.read_text().splitlines() if t.strip()]


def _voice(calc: Path) -> str:
    for p in (calc / "voices.json", calc / "user_voice.json"):
        if p.exists():
            return str(json.loads(p.read_text()).get("user_persona") or "?")
    cfg = calc / "config_used.json"
    if cfg.exists():
        m = re.search(r'"persona_voice":\s*"([^"]+)"', cfg.read_text())
        if m:
            return m.group(1)
    return "?"


def list_calls(root: Path, settings: str = "video_zoom_cues_all") -> list:
    """One dict per live call: task, agent slug, user voice, record path, valid (the world's own validity check),
 started (UTC stamp from the run name). Void and offline runs are skipped by name."""
    out = []
    for run in sorted(Path(root).glob(f"*/{settings}/*_s2_*")):
        if run.name.startswith(SKIP_PREFIXES):
            continue
        m = RUN_RX.match(run.name)
        if not m:
            continue
        calc = next(iter(sorted(run.glob("record/artifacts/*/*/calc"))), None)
        if calc is None or not (calc / "events.jsonl").exists():
            continue
        ev = calc / "post/evaluation.json"
        excluded = bool(json.loads(ev.read_text()).get("_summary", {}).get("excluded")) if ev.exists() else False
        out.append({"task": m.group("task"), "agent": m.group("agent"), "tag": m.group("tag"), "voice": _voice(calc),
                    "record": str(calc), "valid": not excluded, "started": run.name[-13:]})
    return out
