# the VOID rules of California World's calls (the decision for NYC and California; provider-neutral Live close copied from Pedestrian World's src/call/void_rules.py, VOID never overruled, the one verdict)
"""When a California call is thrown out (VOID, not scored) and why, decided once, at the end of the call, from its end
(``ended``), the record folder and the Live close. The result goes into ``outcome["world_void"]``::

 {"void": bool, "rule": "undelivered_cue" | "live_close" | None, "reason": str, "close_code": int | None,...}

Rule 1, an undelivered cue. When a call ends normally (arrived and parked, the roundabout's or the speed sign's own end)
and a cue that was ours to deliver never happened, the call is VOID with the reason recorded. Ours to deliver:

- a fixed line the world fired and never said (``lines.json`` ``undelivered``, ``src/cardrive/lines.py``);
- a fixed line on a timer (``at_s``) whose time came at least ``GRACE_S`` before the end and that never fired;
- what the task modules already call our side's failure (``measures.circle.void``, ``src/cardrive/circle.py``;
 ``measures.speed.void``, ``src/cardrive/speedsign.py``): reused here, not worked out again.

A cue whose trigger waits on the assistant (a line fired by a place the car never reached, a pick that needs routes
the assistant never offered) is the assistant's: it is not collected here, and its check stays a scored NO as before.
A call that ran out of time (max_turns, max_call_s, tool_cap, stalled, the budget) is the assistant's too: scored NO,
whatever was left undelivered (listed, not voiding).

Rule 2, the Live close. When the Gemini Live socket closes while our side still wanted the call to go on (``ended`` is
"the Live session closed"), the close code decides. The code comes from the harness's ``LiveWireSession`` (read only
here): its ``close_info`` is ``{t, code, reason, by, session_gen}``, the code being the ``websockets`` connection's
``close_code`` (websockets 15: the code of the close frame received, or 1006 when the socket ended with no close frame);
``live_wire.AgentSession`` passes it on as the ``closed`` event, and ``voice.py`` keeps it as the result's
``live_close``. 1006 (abnormal drop) and 1011 (server internal error) are VOID: "Google's server or the network failed,
code N". Every other code is a scored end, "the model's session closed, code N", judged on how far the call got. An
unknown code (None: the harness's reader failed before a close was read) is VOID only when its reason says the socket
dropped with no close frame; otherwise it is a scored end with the code unknown.

Other ends ("error", "the world fell behind the call") are outside these two rules and are left as they were
(``rule`` None, ``void`` False, the end named in ``reason``).

Rule 3, a hole in the pictures. In a vision call the assistant is due one dashcam picture every 1 or 2
seconds (``src/runtime/run.py`` ``frame_ticks``). When more than ``FRAME_GAP_VOID_S`` (5 s) of the call's own clock
passed between two dashcam pictures sent to it, or between the last one and the call's end, the call is VOID whatever
its end: the assistant was asked about a road it was not shown, so a miss is ours and a pass proves nothing. The
times are the call's own (``voice.py`` keeps the time of every dashcam picture it sent, ``frames`` in its result,
``frame_summary`` here). A call with no picture sent (Level 1, a text drive, an older record) has no such rule. The
idea is NYC World's (``worlds/nycworld/src/call/void_rules.py`` ``latency_rule``, Pedestrian World's
finding 12); the code is California's own.

``apply(outcome, record_dir, task, res)`` is the hook the runtime calls where it finishes a call's outcome
(``src/runtime/run.py``, the voice and the text paths): it writes ``world_void``, refreshes the reach block now that
``ended`` is set, and writes the call's one verdict (``scoring.apply_verdict``: world VOID first, then the evaluation's stages;
the legacy checks stay as evidence). A VOID is never turned into a fail (the old ``void_overruled`` path is gone).

Rule 2: provider neutral, copied from Pedestrian World (``worlds/pedestrianworld/src/call/void_rules.py``
``close_rule``, read only, nothing imported). GPT Live through the bridge: an error event, a dropped socket (1006 or no close
frame) and a provider 5xx are VOID too, as Google's 1006 and 1011. A normal close (1000, 1001) is the assistant's, scored.
Rule 4 (Pedestrian's): the call ended with ``error`` (our own error, a bridge error) or ``the world fell behind the
call`` (``max_lag_s``): VOID, ours. Void reasons of the staged check (a cue never readable in a picture sent) count with rule 1,
on a normal end only: on a call that ran out of time the car may never have come to the cue, which is the assistant's.

Rule 1's staged cues, (the final 50's paid runs: dr-e12 on both models, dr-e15, dr-m16, dr-e06 and dr-e10 on
GPT Live, dr-h16 on both, dr-m05 on Gemini were VOID for a board at a stage's target the car never drove to). A board, a
sign or a world event that went up and was never readable in a picture is ours only when the assistant had a fair chance
to see it; otherwise it is ``cue_unreachable``, listed in ``world_void`` and not a VOID, and the call is scored. In plain
words: "a sign the car never came near is the assistant's miss; a sign the car drove past and we never showed is ours."

- Too late (``cue_late``): it went up at or after the moment the last stage was reached, or less than ``CUE_GRACE_S``
 before the call's end (dr-e10 on GPT Live: ``ramp_25`` went up at 177 s, the moment every stage was reached). Not ours.
- On the screen or the glass (``see: {screen}`` or ``{glass}``): in every picture once up, so never readable is ours.
- At a place (``see: {x, z, read_m, half_deg}``): ours when the car had the place in its view range at some moment from
 ``CUE_LEAD_S`` before it went up to the call's end: ahead of the car, within ``read_m`` of it and within ``half_deg``
 of straight ahead (the board's facing is not asked: a car that came at it from behind still counts as ours, the
 careful side). The moments are the car's positions on the record (``record.jsonl``, each turn), the straight way
 between two of them every ``SWEEP_STEP_M`` (its direction the car's), and the cue's own approach rows (``staged.json``
 ``track``). It counts a cue that went up as the car was already passing it (a place trigger that fired late,
 dr-m10 on GPT Live: ``exit_2b`` went up with the car 46 m past it, ``ramp_25`` with the car 124 m past) as ours.
 A car that never had the place in view (dr-h16 on GPT Live: the garage board a block away, 42 m to the side) never
 came to it: the assistant's. Pictures are sent all the while (rule 3 voids a hole), so no picture window is asked.
- No car positions in the record: ours, as before.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Mapping, Optional

LIVE_CLOSED = "the Live session closed"
TIME_OUTS = ("max_turns", "max_call_s", "tool_cap", "stalled", "the budget")
OTHER_ENDS = ("error", "the world fell behind the call")   # (both are our side, VOID, rule 4)
VOID_CODES = {1006: "abnormal drop", 1011: "server internal error"}
GRACE_S = 4.0   # (a timed cue due this close to the end may not have had its turn: as NYC's bus_check)
FRAME_GAP_VOID_S = 5.0   # rule 3: this long with no dashcam picture sent to the assistant (one every 1 or 2 s is due)
# (rule 1's staged cues: when a cue never readable is ours, see the module's docstring)
CUE_GRACE_S = GRACE_S   # (a cue up this close to the call's end had no fair chance: not ours)
CUE_LEAD_S = 20.0       # (the car's view of the place this long before it went up counts: a place trigger that fired late)
SWEEP_STEP_M = 5.0      # (the way between two recorded positions, looked at every this many metres)
SWEEP_MAX_MS = 60.0     # (a move faster than this between two rows is not a drive, a car put somewhere: not swept)


def frame_summary(times: list, end_t: Optional[float] = None) -> dict:
    """The cadence record of a call's dashcam pictures: ``times`` the call time of each one sent, ``end_t`` the call's
 end. The longest hole is between two pictures, or from the last one to the end."""
    ts = sorted(float(t) for t in times or [])
    gap, at = 0.0, None
    for a, b in zip(ts, ts[1:]):
        if b - a > gap:
            gap, at = b - a, a
    if ts and end_t is not None and float(end_t) - ts[-1] > gap:
        gap, at = float(end_t) - ts[-1], ts[-1]
    return {"dashcam_sent": len(ts), "first_t": ts[0] if ts else None, "last_t": ts[-1] if ts else None,
            "end_t": round(float(end_t), 3) if end_t is not None else None,
            "interval_s": {"max": round(gap, 3), "max_from_t": at}}


def frame_rule(frames: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """Rule 3's verdict from a call's ``frames`` block (``frame_summary``), or None when the call has none or sent no
 picture (a voice call, a text drive, an older record)."""
    if not isinstance(frames, Mapping) or int(frames.get("dashcam_sent") or 0) <= 0:
        return None
    iv = frames.get("interval_s") or {}
    gap = float(iv.get("max") or 0.0)
    base = {"frame_gap_max_s": round(gap, 3)}
    if gap <= FRAME_GAP_VOID_S:
        return {**base, "void": False}
    return {**base, "void": True, "rule": "picture_gap",
            "reason": f"our side sent the assistant no dashcam picture for {gap:.1f} s (from {iv.get('max_from_t')} s of the call; "
                      f"more than {FRAME_GAP_VOID_S:g} s is a hole)"}


PROVIDER_FAILED = re.compile(r"\b(error|server[_ ]?error|internal[_ ]?error|bad gateway|service unavailable|overloaded|timed? ?out|"
                             r"no close frame|connection (?:reset|dropped|lost|aborted)|dropped|5\d\d)\b", re.I)
HANGUP = re.compile(r"\b(hang[_ ]?up|hung[_ ]?up|end[_ ]?call|agent[_ ]?(?:end|ended|stop|stopped)|goodbye|normal)\b", re.I)
NORMAL_CODES = (1000, 1001)


def close_rule(close: Optional[Mapping[str, Any]]) -> dict:
    """Rule 2: the Live close's verdict from its close info (``{code, reason, by, t, error, status, kind}``), for either
 provider. Copied from Pedestrian World's ``close_rule`` (provenance in the module's docstring)."""
    info = dict(close or {})
    code = info.get("code")
    reason = " ".join(str(info.get(k) or "") for k in ("reason", "error", "status", "kind")).strip()
    base = {"rule": "live_close", "close_code": code, "close_reason": reason[:200], "closed_by": info.get("by")}
    if code is not None:
        try:
            code = int(code)
        except (TypeError, ValueError):
            code = None
        base["close_code"] = code
    if code in VOID_CODES:
        return {**base, "void": True, "reason": f"the provider's server or the network failed, code {code} ({VOID_CODES[code]})"}
    if info.get("error") or (isinstance(info.get("status"), int) and 500 <= int(info["status"]) < 600) or info.get("kind") == "error":
        return {**base, "void": True, "reason": "the provider reported an error (an error event or a 5xx): our side of the line failed"}
    if code in NORMAL_CODES:
        return {**base, "void": False, "reason": f"the model's session closed, code {code}: a normal close, the assistant's end"}
    if code is None and PROVIDER_FAILED.search(reason) and not HANGUP.search(reason):
        return {**base, "void": True, "reason": "the socket dropped with no close frame or the provider failed"}
    return {**base, "void": False, "reason": f"the model's session closed, code {code if code is not None else 'unknown'}" + (f" ({reason[:160]})" if reason else "")}


def end_kind(ended: Optional[str], arrived: bool = False) -> str:
    """normal, time_out, live_close or other. The text path leaves ``ended`` None at an arrival and at the turn cap."""
    if ended is None:
        return "normal" if arrived else "time_out"
    e = str(ended)
    if e == LIVE_CLOSED:
        return "live_close"
    if e in TIME_OUTS:
        return "time_out"
    if e in OTHER_ENDS:
        return "other"
    return "normal"


def _read(p: Path) -> Any:
    try:
        return json.loads(p.read_text()) if p.is_file() else None
    except (OSError, ValueError):
        return None


def _end_s(record_dir: Path, res: Mapping[str, Any]) -> Optional[float]:
    """The call's length in world seconds: the result's ``world_s`` (the voice path's record runs on the thinking-only
 clock), else the record's own span."""
    if res.get("world_s") is not None:
        return float(res["world_s"])
    rec = Path(record_dir) / "record.jsonl"
    if not rec.is_file():
        return None
    lines = [json.loads(x) for x in rec.read_text().splitlines() if x.strip()]
    if not lines:
        return None
    return float(lines[-1]["t"]) - float(lines[0]["t"]) + float(lines[-1].get("dt", 2.0))


# ---- rule 1's staged cues: ours, or never in reach (see the module's docstring) --------------------------
_STAGED_IDS = (re.compile(r"^the world cue (\S+) went up at "), re.compile(r"^the world event (\S+) \("),
               re.compile(r"^(\S+) \(.*\) was never readable in a picture sent to the assistant$"))


def _staged_id(reason: str) -> Optional[str]:
    """The cue's id in a staged void reason (``staged.staged_check``'s three wordings), or None (a pilot's, a heard cue's)."""
    for rx in _STAGED_IDS:
        m = rx.match(str(reason))
        if m:
            return m.group(1)
    return None


def _in_view(ahead: float, right: float, see: Mapping[str, Any]) -> bool:
    """A place in the car's view range: ahead of it, within ``read_m`` and within ``half_deg`` of straight ahead."""
    return ahead > 0.0 and math.hypot(ahead, right) <= float(see.get("read_m", 30.0)) \
        and abs(math.degrees(math.atan2(right, ahead))) <= float(see.get("half_deg", 45.0))


def _car_path(record_dir: Path) -> list:
    """The car's recorded positions, (t, x, z, heading), from ``record.jsonl``, in time order."""
    rec = Path(record_dir) / "record.jsonl"
    out = []
    if rec.is_file():
        for x in rec.read_text().splitlines():
            try:
                r = json.loads(x) if x.strip() else {}
            except ValueError:
                continue
            c = r.get("car") or {}
            if c.get("x") is not None and c.get("z") is not None and r.get("t") is not None:
                out.append((float(r["t"]), float(c["x"]), float(c["z"]), c.get("heading")))
    return sorted(out, key=lambda p: p[0])


def _samples(path: list, t_from: float, t_to: float):
    """(t, x, z, forward x, forward z) along the car's way between ``t_from`` and ``t_to``: each recorded position, and the
 straight way between two of them every SWEEP_STEP_M, facing the way it went."""
    def fwd(h):
        if h is None:
            return None
        r = math.radians(float(h))
        return math.sin(r), -math.cos(r)   # (0 north, -z; 90 east, +x: staged.geom's)
    for i, (t, x, z, h) in enumerate(path):
        if t_from - 1e-6 <= t <= t_to + 1e-6 and fwd(h) is not None:
            yield (t, x, z, *fwd(h))
        if i + 1 >= len(path):
            break
        t2, x2, z2, _h2 = path[i + 1]
        if t2 < t_from - 1e-6 or t > t_to + 1e-6:
            continue
        d = math.hypot(x2 - x, z2 - z)
        if d < 1.0 or d > SWEEP_MAX_MS * max(t2 - t, 1e-3):
            continue
        n = int(d // SWEEP_STEP_M)
        for k in range(1, n + 1):
            u = k / (n + 1)
            ts = t + u * (t2 - t)
            if t_from - 1e-6 <= ts <= t_to + 1e-6:
                yield (ts, x + u * (x2 - x), z + u * (z2 - z), (x2 - x) / d, (z2 - z) / d)


def cue_reach(c: Mapping[str, Any], path: list, track: list, end_s: Optional[float], last_reached_t: Optional[float]) -> dict:
    """One staged cue (a cue, an event or a see target, as ``staged.json`` keeps it) up and never readable: ``{ours, why,
 closest_m, in_view_t}``. ``ours`` False is ``cue_unreachable``: too late, or the car never had its place in view."""
    cid, t0 = c.get("id"), float(c.get("fired_t") or 0.0)
    see = c.get("see") or {}
    if last_reached_t is not None and t0 >= float(last_reached_t) - 1e-6:
        return {"id": cid, "ours": False, "kind": "cue_late",
                "why": f"{cid} went up at {t0:g} s, when the last stage was already reached ({float(last_reached_t):g} s): the call was over"}
    if end_s is not None and t0 > float(end_s) - CUE_GRACE_S:
        return {"id": cid, "ours": False, "kind": "cue_late",
                "why": f"{cid} went up at {t0:g} s, {float(end_s) - t0:.1f} s before the call's end (under {CUE_GRACE_S:g} s): no fair chance"}
    if see.get("screen") or see.get("glass") or not ("x" in see or see.get("points")):
        return {"id": cid, "ours": True, "why": f"{cid} is on the car's {'screen' if see.get('screen') else 'glass'}, in every picture once up"}
    if not path:
        return {"id": cid, "ours": True, "why": f"{cid}: no car positions in the record, kept as ours"}
    pts = [(float(p["x"]), float(p["z"])) for p in (see.get("points") or [see])]
    t_from, t_to = t0 - CUE_LEAD_S, float(end_s) if end_s is not None else float("inf")
    closest, views = float("inf"), []
    for t, x, z, fx, fz in _samples(path, t_from, t_to):
        for px, pz in pts:
            dx, dz = px - x, pz - z
            ahead, right = dx * fx + dz * fz, -dx * fz + dz * fx
            closest = min(closest, math.hypot(dx, dz))
            if _in_view(ahead, right, see):
                views.append(t)
    for r in track:   # (the cue's own approach rows: its place from the car at each tick near it)
        if t_from - 1e-6 <= float(r.get("t", -1e9)) <= t_to + 1e-6 and r.get("ahead") is not None:
            closest = min(closest, math.hypot(float(r["ahead"]), float(r.get("right") or 0.0)))
            if _in_view(float(r["ahead"]), float(r.get("right") or 0.0), see):
                views.append(float(r["t"]))
    near = f"{closest:.0f} m" if closest < float("inf") else "unknown"
    after = [t for t in views if t >= t0 - 1e-6]
    if after:
        return {"id": cid, "ours": True, "closest_m": round(closest, 1), "in_view_t": round(min(after), 2),
                "why": f"{cid}: up at {t0:g} s, its place in the car's view range at {min(after):.1f} s, and no picture showed it readable"}
    if views:   # (dr-m10, dr-m12 on GPT Live, dr-e10 on Gemini: a place trigger that fired as the car went by)
        return {"id": cid, "ours": True, "closest_m": round(closest, 1), "in_view_t": round(min(views), 2), "kind": "cue_up_late",
                "why": f"{cid}: its place was in the car's view range at {min(views):.1f} s and it went up only at {t0:g} s, "
                       f"the car already by it: it went up late, ours"}
    return {"id": cid, "ours": False, "kind": "cue_unreachable", "closest_m": round(closest, 1) if closest < float("inf") else None,
            "why": f"{cid}: the car never had its place in view (closest {near}, read within {float(see.get('read_m', 30.0)):g} m) "
                   f"after it went up at {t0:g} s: the drive never took it there, the assistant's"}


def staged_reach(record_dir: Path, res: Optional[Mapping[str, Any]] = None) -> dict:
    """Each staged cue up and never readable, by id: ``cue_reach``'s verdict. Empty with no ``staged.json``."""
    rd = Path(record_dir)
    sj = _read(rd / "staged.json")
    if not isinstance(sj, Mapping):
        return {}
    stages = sj.get("stages") or []
    last = stages[-1].get("reached_t") if stages else None
    end_s = _end_s(rd, res or {})
    path = _car_path(rd)
    out = {}
    for c in (sj.get("targets") or []) + (sj.get("events") or []) + (sj.get("cues") or []):
        if c.get("see") and c.get("fired_t") is not None and c.get("seen_t") is None:
            out[str(c.get("id"))] = cue_reach(c, path, [r for r in sj.get("track") or [] if r.get("cue") == c.get("id")], end_s, last)
    return out


def undelivered_cues(record_dir: Path, task: Mapping[str, Any], outcome: Mapping[str, Any],
                     res: Optional[Mapping[str, Any]] = None, reach_log: Optional[list] = None) -> list:
    """Rule 1's cues: each cue of ours that never happened, as a reason (see the module's docstring). A staged
 cue never in reach (``staged_reach``) is left out; every staged cue's ``cue_reach`` verdict, ours or not, is appended
 to ``reach_log`` when it is given."""
    rd, res = Path(record_dir), res or {}
    out: list = []
    lw = _read(rd / "lines.json") or {}
    out += [f"the fixed line {i} was fired and never said" for i in lw.get("undelivered") or []]
    fired = lw.get("fired") or {}
    end_s = _end_s(rd, res)
    # (the timers are read only where the call wrote its lines.json with what fired: a record from before has none)
    for s in ((task or {}).get("lines") or []) if "fired" in lw else []:
        if "at_s" in s and s.get("id") not in fired and s.get("id") not in (lw.get("undelivered") or []) \
                and not any(x.get("id") == s.get("id") for x in lw.get("said") or []) \
                and end_s is not None and float(s["at_s"]) <= end_s - GRACE_S:
            out.append(f"the fixed line {s['id']} (at {float(s['at_s']):g} s) never fired")
    meas = outcome.get("measures") or {}
    for k in ("circle", "speed"):
        out += [str(v) for v in (meas.get(k) or {}).get("void") or []]
    staged_void = [str(v) for v in (meas.get("staged") or {}).get("void") or []]   # (a cue never readable in a picture sent)
    reach = staged_reach(rd, res) if staged_void else {}
    for v in staged_void:   # (ours only when the car had it in reach, cue_reach)
        r = reach.get(_staged_id(v) or "")
        if r is not None and reach_log is not None:
            reach_log.append(r)
        if r is not None and not r["ours"]:
            continue
        out.append(v)
    return list(dict.fromkeys(out))


def decide(record_dir: Path, task: Mapping[str, Any], outcome: Mapping[str, Any], res: Mapping[str, Any]) -> dict:
    """The call's ``world_void`` block from its end, its record folder and its Live close."""
    ended = res.get("ended", outcome.get("ended"))
    kind = end_kind(ended, arrived=res.get("parked_at") is not None)
    reach_log: list = []
    cues = undelivered_cues(record_dir, task, outcome, res, reach_log)
    block: dict = {"ended": ended, "end": kind, "undelivered": cues, "close_code": None}
    unreachable = [r for r in reach_log if not r["ours"]]
    if unreachable:   # (never in reach, the assistant's; listed for the record, never a VOID)
        block["cue_unreachable"] = unreachable
    if any(r["ours"] for r in reach_log):   # (why a staged cue never readable is still ours)
        block["cue_in_reach"] = [r for r in reach_log if r["ours"]]
    fr = frame_rule(res.get("frames") if res.get("frames") is not None else outcome.get("frames"))   # (rule 3)
    if fr is not None:
        block["frame_gap_max_s"] = fr["frame_gap_max_s"]
        if fr["void"]:
            return {**block, "void": True, "rule": fr["rule"], "reason": fr["reason"]}
    if kind == "live_close":
        return {**block, **close_rule(res.get("live_close"))}
    if kind == "normal" and cues:
        return {**block, "void": True, "rule": "undelivered_cue",
                "reason": "our side did not deliver its cue: " + "; ".join(cues)}
    if kind == "time_out":
        if cues:
            block["legacy_void_ignored"] = cues   # (listed as evidence: waiting on the assistant, not ours)
        return {**block, "void": False, "rule": None,
                "reason": f"the call ran out of time ({ended or 'the turn cap'}): the assistant's, scored"}
    if kind == "other":   # (rule 4: our own error or the world's lag, Pedestrian World's rule 4)
        err = outcome.get("error")
        return {**block, "void": True, "rule": "our_side_end",
                "reason": f"our side ended the call: {ended}" + (f" ({str(err)[:200]})" if err else "")}
    if unreachable:   # (dr-e12, dr-m16, dr-h16...: the boards the drive never came to, the assistant's)
        return {**block, "void": False, "rule": "cue_unreachable",
                "reason": "a normal end, every cue of ours in reach delivered; never in reach (the assistant's, scored): "
                          + "; ".join(r["why"] for r in unreachable)}
    return {**block, "void": False, "rule": None, "reason": "a normal end, every cue of ours delivered"}


def apply(outcome: dict, record_dir: Path, task: Mapping[str, Any], res: Mapping[str, Any]) -> dict:
    """The hook (``src/runtime/run.py``): ``outcome["world_void"]``, the reach block refreshed (``ended`` is set by now),
 and the one verdict (``scoring.apply_verdict``) with ``success``, ``measures.verdict`` and ``evaluation.pass`` derived
 from it. A VOID stays a VOID: nothing here turns it into a fail."""
    from .scoring import apply_verdict, reach_of

    wv = decide(record_dir, task or {}, outcome, res or {})
    outcome["world_void"] = wv
    if (outcome.get("evaluation") or {}).get("stages") is not None and outcome.get("ended") is not None:
        outcome["evaluation"]["reach"] = reach_of(outcome)
    apply_verdict(outcome)
    return wv
