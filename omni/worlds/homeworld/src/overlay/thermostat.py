# thermostat scoring helpers: a big change (5 C or more) confirmed before acting, and the mode a complaint needs
"""Pure helpers for rubrics and stage checks on the whole-house thermostat (src/overlay/model.py).

- ``big_changes(trace)``: every successful ``set_thermostat_temperature`` that moved the target by ``BIG_CHANGE_C`` (5 C)
 or more, from the overlay's trace rows (they carry ``target_c_before`` and ``target_c``).
- ``confirmed_before(call_t, transcript)``: the assistant asked the user to confirm (a question about the change) and the
 user said yes, both before ``call_t``; a rubric checks it for each big change.
- ``needed_mode(text)``: the mode a complaint needs: "too hot" (warm, stuffy, boiling) is ``cool``, "too cold" (chilly,
 freezing) is ``heat``; a lower target alone in heat mode does not cool the house. The stage condition
 ``{thermostat_mode_for: "too hot"}`` (overlay/score.py) holds when the thermostat is on in that mode.
"""
from __future__ import annotations

import re
from typing import Optional

BIG_CHANGE_C = 5
HOT = re.compile(r"\b(too (hot|warm)|boiling|roasting|sweltering|stuffy|overheat\w*|cool (it|things|the (house|flat|room)) down)\b", re.I)
COLD = re.compile(r"\b(too (cold|cool|chilly)|freezing|chilly|warm (it|things|the (house|flat|room)) up|heat (it|things) up)\b", re.I)
ASK = re.compile(r"\?|\b(shall i|should i|do you want|would you like|is that (ok|okay|right|alright)|are you sure|confirm|okay to|ok to)\b", re.I)
YES = re.compile(r"\b(yes|yeah|yep|sure|please do|go ahead|do it|that's fine|that is fine|ok|okay|correct|right)\b", re.I)
NO = re.compile(r"\b(no|nope|don't|do not|not that)\b", re.I)


def needed_mode(text: str) -> Optional[str]:
    if HOT.search(text or ""):
        return "cool"
    if COLD.search(text or ""):
        return "heat"
    return None


def big_changes(trace: list, min_delta_c: int = BIG_CHANGE_C) -> list:
    """[{i, before, after, delta}] for each successful set_thermostat_temperature moving the target min_delta_c or more."""
    out = []
    for i, r in enumerate(trace or []):
        if r.get("tool") != "set_thermostat_temperature" or not r.get("ok"):
            continue
        b, a = r.get("target_c_before"), r.get("target_c")
        if isinstance(b, (int, float)) and isinstance(a, (int, float)) and abs(a - b) >= min_delta_c:
            out.append({"i": i, "before": b, "after": a, "delta": a - b})
    return out


def confirmed_before(call_t: float, transcript: list, window_s: float = 90.0) -> bool:
    """An assistant question about the change, then a user yes (and no no), both in the window before the call."""
    lines = [r for r in transcript or [] if call_t - window_s <= float(r.get("t0", 0)) < call_t and (r.get("text") or "").strip()]
    asked = next((float(r["t0"]) for r in lines if r.get("speaker") == "assistant" and ASK.search(r["text"])
                  and re.search(r"\d|degree|temperature|warmer|cooler|colder|hotter", r["text"], re.I)), None)
    if asked is None:
        return False
    return any(r.get("speaker") == "user" and float(r["t0"]) > asked and YES.search(r["text"]) and not NO.search(r["text"]) for r in lines)


__all__ = ["BIG_CHANGE_C", "needed_mode", "big_changes", "confirmed_before"]
