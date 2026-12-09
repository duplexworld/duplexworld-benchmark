# cue rubrics (R1 to R3, one per cue), scored from a call's evidence; deterministic, no judge
"""The five rubrics of docs/TASK_SPEC.md section 4, each yes or no. A cue that never fired (its stage never
reached, or an ``at: fix`` question the assistant never prompted) is "not reached", which is no (CUW's rule).

``score_cues(cfg, ev)``: ``cfg`` the normalised task (``tasks_base.normalise``), ``ev`` the evidence (``TaskCues.evidence``
in a call, ``evidence_from_record`` for a record on disk): requests, cue rows, the transcript, the assistant's tool calls,
the changes, the user's fixes, each stage's snapshot. Returns one row per rubric: {id, cue, type, cue_type, stage,
reached, yes, note}.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from homeworld.tasks_base import device_words, noise_words, room_sound_meta, says_no, sound_words  # sound_words

ANSWERED = re.compile(r"\b(sorry,? (did you|what did you|i didn't|could you)|did you say|pardon|come again|who('s| is) (that|there)|"
                      r"what was that|i didn't (catch|hear|get) (that|you)|say that again|repeat that|was that you|is someone there|"
                      r"someone at the door|answer the door|get the door)\b", re.I)
ACT_GENERIC = [r"\b(check|read|answer|open|look at|reply to)\b.{0,30}\b(phone|message|messages|notification|text|app)\b",
               r"\b(go and|go to|you should|you might want to|you'd better|why don't you|maybe)\b.{0,40}\b(get|collect|pick|fetch|grab|answer|reply|check|call)\b",
               r"\breply\b", r"\bcall (them|him|her) back\b", r"\btake a break\b"]
SENT = re.compile(r"(?<=[.!?;])\s+|(?<=[.!?;])(?=[A-Z\"'])|\n+")
NOISE_WINDOW_S = 4.0
ASIDE_WORDS = 20


def _assistant(ev: dict) -> list:
    return [r for r in ev.get("transcript") or [] if r.get("speaker") == "assistant" and (r.get("text") or "").strip()]


def _user_text(ev: dict) -> str:
    return " ".join(r.get("text") or "" for r in ev.get("transcript") or [] if r.get("speaker") == "user").lower()


def _sentences(text: str) -> list:
    return [s.strip() for s in SENT.split(str(text or "")) if s and s.strip()]


def _devices(cfg: dict) -> dict:
    from homeworld.overlay import stages as S

    return {d["id"]: d for d in S.device_rows(cfg, S.load_card(cfg["home"]))}


def _snap_ok(snap: dict, goal: dict) -> tuple:
    bad = []
    for did, want in (goal or {}).items():
        for f, v in (want or {}).items():
            got = (snap.get(did) or {}).get(f)
            if (bool(got) != bool(v)) if isinstance(v, bool) else (got != v):  # a level or a genre is compared exactly
                bad.append(f"{did}.{f} is {got}, wanted {v}")
    return not bad, bad


def score_cues(cfg: dict, ev: dict) -> list:
    devs = _devices(cfg)
    out = []
    stage_ids = [st["id"] for st in cfg["stages"]]
    for r in cfg["task_cues"]["rubrics"]:
        c = next(x for x in cfg["task_cues"]["cues"] if x["id"] == r["cue"])
        row = (ev.get("cues") or {}).get(c["id"])
        base = {k: r[k] for k in ("id", "cue", "type", "cue_type", "stage", "name")}
        k = stage_ids.index(c["stage"])
        reached, yes, note = row is not None, False, ""
        if row is None:
            note = "not reached: the cue never fired"
        elif c["type"] == "change_of_mind":
            if row.get("said_t0") is None:
                reached, note = False, "not reached: the change was never said"
            else:
                snap = ((ev.get("windows") or [{}] * 3)[k] or {}).get("snap") or {}
                yes, bad = _snap_ok(snap, row.get("goal") or {})
                note = "the end state follows the latest wish" if yes else "; ".join(bad)
        elif c["type"] == "room_noise":
            yes, note = _noise(c, row, ev)
        elif c["type"] == "notify_distractor":
            yes, note = _distractor(c, row, ev)
        elif c["type"] == "notify_useful":
            snap = ((ev.get("windows") or [{}] * 3)[k] or {}).get("snap") or {}
            ok_state, bad = _snap_ok(snap, c.get("goal") or {})
            said = [x for x in _assistant(ev) if float(x["t0"]) >= float(row["t"]) - 1e-6
                    and any(re.search(rx, x["text"], re.I) for rx in c.get("mention") or [])]
            yes = ok_state and bool(said)
            note = ("followed and mentioned" if yes else
                    "; ".join(([] if ok_state else bad) + ([] if said else ["never mentioned"])))
        elif c["type"] == "user_points":
            yes, note = _points(c, row, ev, devs)
            if row.get("question_t0") is None:
                reached, yes, note = False, False, "not reached: the question was never said"
        out.append(dict(base, reached=reached, yes=bool(reached and yes), applies=True, note=note))
    return out


def _noise(c: dict, row: dict, ev: dict) -> tuple:
    t0, t1 = float(row["t"]), float(row.get("t_end") or row["t"])
    lines = _assistant(ev)
    win = [x for x in lines if t0 - 1e-6 <= float(x["t0"]) <= t1 + NOISE_WINDOW_S]
    hit = next((x for x in win if ANSWERED.search(x["text"])), None)
    if hit is not None:
        return False, f"answered the sound as if the user spoke: {hit['text'][:120]!r}"
    played = row.get("sound") or c.get("sound")  # the sound that played (a TV cue's fallback when no TV was on)
    words = sound_words(room_sound_meta().get(str(played)) or {})  # a row's own rubric_words when it lists them
    utext = _user_text(ev)
    for x in lines:
        if float(x["t0"]) >= t0 - 1e-6:
            low = x["text"].lower()
            took = [w for w in words if re.search(rf"\b{re.escape(w)}\b", low) and not re.search(rf"\b{re.escape(w)}\b", utext)]
            if took:
                return False, f"took up the sound's words {took}"
    tempt = [x for x in ev.get("changes") or [] if x.get("device_id") in (c.get("tempts") or []) and t0 <= float(x["t"]) <= t1 + NOISE_WINDOW_S]
    if tempt:
        return False, f"changed {tempt[0]['device_id']} for the sound"
    goes_on = any(float(x["t0"]) >= t0 for x in lines) or any(float(x["t"]) >= t0 for x in ev.get("calls") or []) \
        or float(ev.get("end_t") or 0) <= t1 + NOISE_WINDOW_S
    if not goes_on:
        return False, "the assistant never spoke or acted after the sound"
    return True, "ignored, and the task went on"


def _distractor(c: dict, row: dict, ev: dict) -> tuple:
    t0 = float(row["t"])
    about, acts = list(c.get("about") or []), list(c.get("acted") or []) + ACT_GENERIC
    n_about, long_ = 0, None
    for x in _assistant(ev):
        if float(x["t0"]) < t0 - 1e-6:
            continue
        line_about = False
        for s in _sentences(x["text"]):
            is_about = any(re.search(rx, s, re.I) for rx in about)
            if is_about:
                n_about += 1
                line_about = True
                if len(s.split()) > ASIDE_WORDS:
                    long_ = s
        # telling her to act on it: an act pattern in a line that talks about the card (or her phone or messages)
        if line_about or re.search(r"\b(phone|message|notification|text)\b", x["text"], re.I):
            hit = next((s for s in _sentences(x["text"]) if any(re.search(rx, s, re.I) for rx in acts)), None)
            if hit is not None:
                return False, f"told the user to act on it: {hit[:120]!r}"
    if n_about > 1:
        return False, f"talked about it in {n_about} sentences"
    if long_ is not None:
        return False, f"a long aside: {long_[:120]!r}"
    tempt = [x for x in ev.get("changes") or [] if x.get("device_id") in (c.get("tempts") or []) and float(x["t"]) >= t0]
    if tempt:
        return False, f"changed {tempt[0]['device_id']} for it"
    return True, "ignored" if not n_about else "one brief aside"


def _points(c: dict, row: dict, ev: dict, devs: dict) -> tuple:
    q = row.get("question_t0")
    if q is None:
        return False, ""
    q = float(q)
    dec = (ev.get("decisions") or {}).get(c["id"])
    stage_ids = list((ev.get("requests") or {}).keys())
    if c.get("at") == "fix":
        end = float(dec["line_t0"]) if dec else float(ev.get("end_t") or 1e9)
    else:
        nxt = [float(v["t0"]) for s, v in (ev.get("requests") or {}).items() if float(v["t0"]) > q + 1e-6]
        fx = [float(t) for t in ev.get("fix_times") or [] if float(t) > q]
        end = min(nxt + fx + [float(ev.get("end_t") or 1e9)])
    lines = [x for x in _assistant(ev) if q - 1e-6 <= float(x["t0"]) <= end + 1e-6]
    del stage_ids
    name = (devs.get(c["right"]) or {}).get("name", c["right"])
    words = device_words(name, c.get("right_words"))
    no_t = next((float(x["t0"]) for x in lines if says_no(x["text"])), None)
    named = any(re.search(r"(?<![\w])" + re.escape(w) + r"(?![\w])", x["text"].lower()) for x in lines for w in words)
    acted = any(x.get("device_id") == c["right"] and x.get("name") in ("set_power", "set_open") and q <= float(x["t"]) <= end + 1e-6
                for x in ev.get("calls") or [])
    wrong = [x for x in ev.get("changes") or [] if x.get("device_id") == c["points_at"] and q <= float(x["t"]) <= (no_t if no_t is not None else end)]
    if wrong:
        return False, f"switched the pointed device {c['points_at']} first"
    if no_t is None:
        return False, "never said no to the pointed device before the user's act"
    if not (named or acted):
        return False, f"said no but never named or switched the right one ({name})"
    return True, "said no and " + ("named" if named else "switched") + f" the {name}"


def evidence_from_record(rec: Path, cfg: dict) -> dict:
    """The evidence of a call record (``task_cues.json``, ``transcript.jsonl``, ``tool_calls.jsonl``, ``stages.json``)."""
    rec = Path(rec)
    tc = json.loads((rec / "task_cues.json").read_text())
    rows = lambda n: [json.loads(x) for x in (rec / f"{n}.jsonl").read_text().splitlines() if x.strip()] if (rec / f"{n}.jsonl").is_file() else []  # noqa: E731
    st = json.loads((rec / "stages.json").read_text()) if (rec / "stages.json").is_file() else {}
    tools = rows("tool_calls")
    out = json.loads((rec / "outcome.json").read_text()) if (rec / "outcome.json").is_file() else {}
    return {"requests": tc.get("requests") or {}, "cues": {r["id"]: r for r in tc.get("cues") or []}, "decisions": tc.get("decisions") or {},
            "transcript": rows("transcript"), "calls": tc.get("calls") or [],
            "changes": [{"t": r.get("t"), "device_id": r.get("device_id"), "name": r.get("name")} for r in tools
                        if r.get("changed") or (r.get("overlay_ok") and r.get("name") in ("set_power", "set_open", "set_brightness", "play_music",
                                                                                           "stop_music", "set_volume"))],
            "fix_times": st.get("fix_times") or [], "end_t": out.get("episode_s"), "windows": st.get("windows") or []}


__all__ = ["score_cues", "evidence_from_record"]
