# MinecraftWorld under the reach rule (harness tau2.scoring.reach), as HomeWorld's src/overlay/reach_hw.py
"""A stage or cue the call never got to is a no; a call our side broke is VOID (left out of every rate).

How MinecraftWorld decides, from the record's ``outcome.json`` and ``stages.json``:

- our side, VOID: ``ended_by`` ``error`` (an exception in our code or the game), an ``error`` block, the agent's Live
 socket closed by the server with 1006 or 1011 (``session_close.code``), a cue our side failed to voice
 (``voice_error`` on its row);
- the agent's side, a no for what was left: ``time_cap`` (the 10 minute cap), ``stage_limit``, a tool-call cap;
- a normal end: ``user_end`` (her goodbye).
"""
from __future__ import annotations

from typing import Any, Optional


def _reach():
    from tau2.scoring import reach as R
    return R


def end_of(outcome: dict) -> Any:
    R = _reach()
    ended = str(outcome.get("ended_by") or "")
    err = outcome.get("error") or {}
    sc = outcome.get("session_close") or {}
    code = sc.get("code") if isinstance(sc, dict) else None
    reason = {"time_cap": "max_call_s", "user_end": "user_end", "stage_limit": "user_end"}.get(ended, ended)
    if code in (1006, 1011):
        reason = f"cut_short_{code}"
    fatal = bool(err) or ended == "error"
    return R.classify_end(reason, fatal=fatal, detail=(err or {}).get("error") if isinstance(err, dict) else err,
                          t_s=outcome.get("episode_s"))


def reach_block(stages: dict, outcome: dict, cue_rows: Optional[dict] = None) -> dict:
    R = _reach()
    end = end_of(outcome)
    items = []
    for s in stages.get("stages") or []:
        items.append(R.item(s["id"], "stage", reached=not s.get("not_reached"), passed=bool(s.get("passed")), end=end,
                            note="; ".join(s.get("notes") or ([s["note"]] if s.get("note") else [])), name=s.get("name")))
    void = []
    for r in stages.get("rubrics") or []:
        items.append(R.item(r["id"], "cue", applies=r.get("yes") is not None or r.get("type") != "X",
                            reached=bool(r.get("reached")), passed=bool(r.get("yes")), end=end, note=r.get("note") or "",
                            name=f"{r.get('type')} {r.get('cue_type')} ({r.get('stage')})"))
        row = (cue_rows or {}).get(r.get("cue")) or {}
        if row.get("voice_error"):
            void.append(f"cue {r.get('cue')} was not voiced: {row['voice_error']}")
    return R.reach_block(end, items, void_reasons=void)
