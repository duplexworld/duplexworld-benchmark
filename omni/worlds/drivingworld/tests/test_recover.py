# the muted-turn fix (driver mirror) - off-route is SPOKEN but never holds the car, re-raised and capped
"""The off-route recovery, the driver mirror of New York's muted-turn fix. Going off the route or past a
turn must be SPOKEN (realtimeInput, the model must reply), not left on the silent context channel. But unlike the
walker the car is NOT held for the reply: it cannot stop in a live lane with traffic behind it, so it keeps rolling to
the next turn while the recovery is spoken. Only an approach cue (a decision point just ahead) owes a reply and eases
the car. The recovery is re-raised on a cadence while the car is still off the line, capped so it does not nag. These
are the pure pieces (the SPOKEN/HELD decision and ``recover_due``), tested offline with nothing billed."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive.voice import HELD, RECOVER_MAX, SPOKEN, recover_due  # noqa: E402
from californiaworld.cardrive.policies import ScriptedDriver  # noqa: E402


def _spoken(reasons: list) -> bool:
    return any(r in SPOKEN for r in reasons)   # True -> realtimeInput, the model is asked to speak


# ---- the driver executes a U-turn recovery in ANY phrasing (the California stall fix) ------------------------------
def _driver_hears(line: str, *, text: str = "") -> dict:
    """Give a fresh ScriptedDriver its greeting turn, then one turn hearing ``line``; return that turn's output."""
    d = ScriptedDriver("Market Street and Stockton Street", mph=50)
    car = {"junctionsPassed": 0, "intent": None, "lane": 0, "lanes": 1}
    d.decide({"car": car, "heard": "", "dt": 2.0, "text": text})          # turn 0: greeting + drive
    return d.decide({"car": car, "heard": line, "dt": 2.0, "text": text})  # turn 1: it hears the instruction


def test_driver_executes_uturn_from_the_informational_phrasing():
    # the stall bug: the guide, once off-route, only ever said "In X, make a U-turn" and the driver ignored it.
    out = _driver_hears("In 65 metres, make a U-turn.")
    assert out["command"] == "turn" and out["args"].get("direction") == "u_turn"


def test_driver_executes_uturn_from_the_actionable_phrasing():
    out = _driver_hears("At the next junction, make a U-turn.")
    assert out["command"] == "turn" and out["args"].get("direction") == "u_turn"


def test_driver_still_ignores_a_far_informational_turn():
    # the fix must not make the driver act early on a routine "In X, turn right" heads-up (only the actionable form)
    out = _driver_hears("In 200 metres, turn right onto Main Street.")
    assert out["command"] is None


def _holds(reasons: list) -> bool:
    return any(r in HELD for r in reasons)     # of those, the only one that also owes a reply and eases the car


def test_off_route_speaks_but_does_not_hold_the_car():
    assert _spoken(["off the route"]) is True            # the fix: the recovery is spoken, not muted context
    assert _holds(["off the route"]) is False            # but the car is not stopped in the road
    assert _spoken(["a junction or exit missed"]) is True
    assert _holds(["a junction or exit missed"]) is False
    assert _spoken(["approach"]) and _holds(["approach"])  # a turn ahead still speaks and eases the car
    assert _spoken(["highway alert fog"]) is False        # a plain alert stays informational context


def test_recovery_resets_when_back_on_route():
    assert recover_due(False, False, 3, 100.0, 120.0) == (False, 0, -1e9)


def test_count_change_alert_is_the_first_of_the_cap():
    assert recover_due(True, True, 0, -1e9, 10.0) == (False, 1, 10.0)


def test_recovery_re_raises_on_cadence_then_caps():
    repeats, last, t, fired = 1, 10.0, 10.0, 1
    for _ in range(40):
        t += 1.0
        raise_now, repeats, last = recover_due(True, False, repeats, last, t)
        fired += int(raise_now)
    assert fired == RECOVER_MAX and repeats == RECOVER_MAX


def test_cadence_invents_nothing_without_a_real_excursion():
    assert recover_due(True, False, 0, -1e9, 999.0) == (False, 0, -1e9)
