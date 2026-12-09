# the VOID rules of a Pedestrian world call, adapted from the original Midtown world's src/call/void_rules.py and made provider neutral 
"""When a call is thrown out (VOID, not scored) because our side broke it, decided from the record and the end of the call.

In plain words: if our microphone, our program, our fixed line or the provider's service failed, the call is ours to redo,
not the agent's to fail. Like a driving test cancelled because the examiner's car broke down.

The rules :

1. A fixed line of ours that was queued and never said, a card of ours (a cue) that was due and never in a picture the
 agent received: VOID, only when the call ended normally (the user's goodbye). A call that ran out of time is the
 agent's, scored.
2. The Live close. Gemini Live: close codes 1006 (abnormal drop) and 1011 (server internal error) are VOID. GPT Live
 (gpt-live-1, through the bridge): an error event, a dropped websocket (1006, or no close frame) and a provider 5xx are
 VOID too. A normal close (1000 or 1001) after the agent hung up is the agent's, scored.
3. Our own delays: the agent got no picture for more than ``FRAME_GAP_VOID_S`` (5 s; one a second is due), or the
 microphone stream fell more than ``LATENCY_VOID_S`` behind the call clock (the steady microphone block, when a call has one).
4. Our own error ended the call (``harness_error``, a failed voice): VOID (the runtime already marks it fatal).

Each rule is a pure function of plain data, so each has its own test (``tests/test_void_rules.py``)."""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Optional

FRAME_GAP_VOID_S = 5.0     # rule 3 (NYC): this long with no picture sent to the agent
LATENCY_VOID_S = 3.0       # rule 3 (NYC): the microphone this far behind the call clock, or the event loop stalled this long
GRACE_S = 4.0              # a card due this close to the end may not have had its turn
GEMINI_VOID_CODES = {1006: "abnormal drop", 1011: "server internal error"}
NORMAL_CODES = (1000, 1001)
# the provider's own words for a failure of its side (GPT Live bridge: an error event, a 5xx, a dropped socket)
PROVIDER_FAILED = re.compile(r"\b(error|server[_ ]?error|internal[_ ]?error|bad gateway|service unavailable|overloaded|timed? ?out|"
                             r"no close frame|connection (?:reset|dropped|lost|aborted)|dropped|5\d\d)\b", re.I)
HANGUP = re.compile(r"\b(hang[_ ]?up|hung[_ ]?up|end[_ ]?call|agent[_ ]?(?:end|ended|stop|stopped)|goodbye|normal)\b", re.I)


def close_rule(info: Optional[Mapping[str, Any]]) -> dict:
    """Rule 2: the verdict from a Live close's info (``{code, reason, by, status, error}``), for either provider."""
    info = dict(info or {})
    code = info.get("code")
    reason = " ".join(str(info.get(k) or "") for k in ("reason", "error", "status", "kind"))
    base = {"rule": "live_close", "close_code": code, "close_reason": reason.strip()[:200], "closed_by": info.get("by")}
    if code is not None:
        try:
            code = int(code)
        except (TypeError, ValueError):
            code = None
    if code in GEMINI_VOID_CODES:
        return {**base, "void": True, "reason": f"the provider's server or the network failed, code {code} ({GEMINI_VOID_CODES[code]})"}
    if info.get("error") or (isinstance(info.get("status"), int) and 500 <= int(info["status"]) < 600) or info.get("kind") == "error":
        return {**base, "void": True, "reason": "the provider reported an error (an error event or a 5xx): our side of the line failed"}
    if code in NORMAL_CODES:
        return {**base, "void": False, "reason": f"a normal close, code {code}: the agent's end"}
    if code is None and PROVIDER_FAILED.search(reason) and not HANGUP.search(reason):
        return {**base, "void": True, "reason": "the socket dropped with no close frame or the provider failed"}
    return {**base, "void": False, "reason": f"the session closed, code {code}" + (f" ({reason.strip()[:120]})" if reason.strip() else "")}


def frame_gap_rule(frame_ts: Iterable[float], end_t: Optional[float], text_mode: bool = False) -> Optional[str]:
    """Rule 3, the picture gap: the longest time with no picture sent, from the sent frames' times, when over FRAME_GAP_VOID_S.
 A text call sends a picture a turn, not one a second: no gap rule there."""
    ts = sorted(float(t) for t in frame_ts)
    if text_mode or len(ts) < 2:
        return None
    marks = ts + ([float(end_t)] if end_t is not None and float(end_t) > ts[-1] else [])
    gap = max(b - a for a, b in zip(marks, marks[1:]))
    if gap > FRAME_GAP_VOID_S:
        return f"the agent got no picture for {gap:.1f} s (one each second is due)"
    return None


def latency_rule(lat: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Rule 3, the microphone: from a call's ``latency.json`` (the steady microphone block); None when a call has none."""
    if not isinstance(lat, Mapping) or "mic" not in lat:
        return None
    lag = float((lat.get("mic") or {}).get("lag_max_s") or 0.0)
    stall = float((lat.get("loop") or {}).get("stall_max_s") or 0.0)
    why = []
    if lag > LATENCY_VOID_S:
        why.append(f"the microphone stream fell {lag:.1f} s behind the call clock")
    if stall > LATENCY_VOID_S:
        why.append(f"the event loop stalled {stall:.1f} s")
    return "our side fell behind, the agent heard the user late: " + "; ".join(why) if why else None


def undelivered(pending: Iterable[tuple], fixed_prefixes: tuple = ("walk_end_", "request_", "thanks_", "arrived_", "near_", "not_here_", "turned_")) -> list:
    """Rule 1, the fixed lines: the queued lines of ours (``plot.pending`` rows ``(key, text, ...)``) that were never said."""
    return [f"the fixed line {p[0]} was queued and never said" for p in pending if str(p[0]).startswith(fixed_prefixes)]


def cards_never_shown(cards: Iterable[Mapping[str, Any]], frames: Iterable[Mapping[str, Any]], end_t: Optional[float]) -> list:
    """Rule 1, the cards: a card due at least GRACE_S before the end that is in no picture the agent received (``frames``:
 the sent rows, each with the ids of the cards it carries)."""
    seen = {c.get("id") if isinstance(c, Mapping) else c for f in frames for c in (f.get("cards") or [])}
    out = []
    for c in cards:
        if c.get("id") not in seen and (end_t is None or float(c["t"]) <= float(end_t) - GRACE_S):
            out.append(f"the card {c.get('id')} was due and never in a picture the agent received")
    return out


def decide(*, end_kind: str, pending: Iterable[tuple] = (), cards: Iterable[Mapping[str, Any]] = (), frames: Iterable[Mapping[str, Any]] = (),
           frame_ts: Iterable[float] = (), end_t: Optional[float] = None, text_mode: bool = False, close: Optional[Mapping[str, Any]] = None,
           latency: Optional[Mapping[str, Any]] = None, error: Optional[str] = None) -> dict:
    """The call's void verdict (``end_kind``: ``normal``, ``time_out``, ``live_close`` or ``error``) and its reasons, in rule order."""
    reasons: list = []
    lat = latency_rule(latency)
    if lat:
        reasons.append(lat)
    gap = frame_gap_rule(frame_ts, end_t, text_mode)
    if gap:
        reasons.append(gap)
    if end_kind == "live_close":
        c = close_rule(close)
        if c["void"]:
            reasons.append(c["reason"])
    elif end_kind == "error":
        reasons.append(f"our side raised an error and ended the call: {str(error or 'not recorded')[:300]}")
    elif end_kind == "normal":
        reasons += undelivered(pending)
        reasons += cards_never_shown(cards, list(frames), end_t) if not text_mode else []
    return {"void": bool(reasons), "reasons": reasons, "end": end_kind}
