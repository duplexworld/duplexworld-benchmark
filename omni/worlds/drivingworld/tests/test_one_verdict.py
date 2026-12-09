# tests of the scoring alignment: one verdict, VOID stays VOID, provider-neutral Live close, arrival from the car's track
"""Offline and free. The verdict is one function (scoring.verdict, written by void_rules.apply); a VOID is never turned into a fail;
a GPT Live error or dropped socket is VOID; arrival is the car's own track (src/cardrive/arrival.py), live and scored by one tracker."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import arrival as AR  # noqa: E402
from californiaworld.cardrive import scoring as S  # noqa: E402
from californiaworld.cardrive import staged as ST  # noqa: E402
from californiaworld.cardrive import void_rules as V  # noqa: E402

PLACE = {"name": "Test Cafe", "kind": "building", "xz": [100.0, 200.0]}
TASK = {"acts": [["car", "places", [PLACE]]], "destination": "Test Cafe"}


def car(x, z, mph=0.0, parked=False):
    return {"x": x, "z": z, "speedMph": mph, "parked": parked}


def line(t, x, z, mph=0.0, parked=False, nav_arrived=False):
    return {"t": t, "turn": int(t), "dt": 2.0, "car": car(x, z, mph, parked), "driver": {"said": ""},
            "nav": {"arrived": nav_arrived, "destination": "Test Cafe", "active": True}, "events": [], "junctions": 0,
            "assistant": {"said": "", "tools": []}, "systems": {"wipers": "off", "rain_on_screen": 0, "mist": 0, "headlights_on": False, "messages": 0}}


# ---------------------------------------------------------------- one verdict
def ev(holds, reach_void=False):
    st = {f"ST{i + 1}": {"holds": h, "checks": {}} for i, h in enumerate(holds)}
    return {"stages": st, "rubrics": {"R1": {"yes": True, "reached": True}}, "pass": all(holds), "reach": {"void": reach_void, "void_reasons": ["x"] if reach_void else []}}


def test_stages_decide_and_legacy_checks_overrule_nothing():
    o = {"success": False, "checks": {"st1_reached": True, "no_speeding": False}, "evaluation": ev([True, True, True]),
         "measures": {"verdict": {"verdict": "fail", "void": []}}, "world_void": {"void": False}}
    v = S.apply_verdict(o)
    assert v["verdict"] == "pass" and o["success"] is True and o["evaluation"]["pass"] is True
    assert o["measures"]["verdict"]["verdict"] == "pass" and o["measures"]["verdict"]["legacy_checks"] == "fail"
    assert o["legacy"]["success"] is False and o["legacy"]["checks_all"] is False   # (the old answers kept as evidence)


def test_a_missed_stage_fails_and_all_fields_agree():
    o = {"success": True, "checks": {"a": True}, "evaluation": ev([True, False, False]), "world_void": {"void": False}}
    S.apply_verdict(o)
    assert o["verdict"]["verdict"] == "fail" and o["success"] is False and o["evaluation"]["pass"] is False
    assert o["evaluation"]["stage_pass"] is False


def test_world_void_comes_first_even_when_every_stage_held():
    o = {"success": True, "checks": {}, "evaluation": ev([True, True, True]), "world_void": {"void": True, "reason": "no picture for 6 s"}}
    S.apply_verdict(o)
    assert o["verdict"]["verdict"] == "void" and o["verdict"]["source"] == "world_void" and o["success"] is False and o["evaluation"]["pass"] is False


def test_reach_void_is_void_but_not_over_a_judged_live_close():
    o = {"checks": {}, "evaluation": ev([True], reach_void=True), "world_void": {"void": False, "rule": None}}
    assert S.verdict(o)["verdict"] == "void" and S.verdict(o)["source"] == "reach"
    o["world_void"] = {"void": False, "rule": "live_close"}   # (world_void judged the close: a normal one is the assistant's end)
    assert S.verdict(o)["verdict"] == "pass"


def test_a_task_without_stages_falls_back_to_its_legacy_checks():
    assert S.verdict({"checks": {"arrive": True}, "world_void": {"void": False}})["verdict"] == "pass"
    assert S.verdict({"checks": {"arrive": True, "x": False}, "world_void": {"void": False}})["verdict"] == "fail"


def test_apply_twice_keeps_the_first_legacy_answers():
    o = {"success": False, "checks": {}, "evaluation": ev([True]), "world_void": {"void": False}}
    S.apply_verdict(o)
    S.apply_verdict(o)
    assert o["legacy"]["success"] is False


# ---------------------------------------------------------------- VOID stays VOID
def test_void_is_never_overruled_to_fail(tmp_path):
    o = {"measures": {"verdict": {"verdict": "void", "void": ["the fixed line x was never said"]}}, "checks": {}, "ended": "arrived and parked",
         "evaluation": ev([True])}
    (tmp_path / "lines.json").write_text(json.dumps({"undelivered": ["x"]}))
    wv = V.apply(o, tmp_path, {}, {"ended": "arrived and parked"})
    assert wv["void"] and o["verdict"]["verdict"] == "void" and "void_overruled" not in json.dumps(o)


def test_staged_void_counts_on_a_normal_end_not_on_a_time_out(tmp_path):
    o = {"measures": {"staged": {"void": ["the world cue c went up and was never readable in a picture"]}}, "checks": {}, "ended": "every stage reached"}
    assert V.decide(tmp_path, {}, o, {"ended": "every stage reached"})["void"] is True
    wv = V.decide(tmp_path, {}, o, {"ended": "max_call_s"})
    assert wv["void"] is False and wv["legacy_void_ignored"]


def test_error_and_world_lag_ends_are_ours():
    for e in ("error", "the world fell behind the call"):
        assert V.decide(Path("/nonexistent"), {}, {"checks": {}}, {"ended": e})["void"] is True


def test_provider_neutral_live_close():
    c = V.close_rule
    assert c({"code": 1006})["void"] and c({"code": 1011})["void"]                                   # Google, as before
    assert c({"error": "bridge error event: upstream"})["void"]                                      # GPT Live: an error event
    assert c({"status": 503})["void"] and c({"kind": "error"})["void"]                               # a provider 5xx
    assert c({"code": None, "reason": "no close frame received"})["void"]                            # a dropped socket
    assert not c({"code": 1000})["void"] and not c({"code": 1001})["void"]                           # a normal close is the assistant's
    assert not c({"code": 1008, "reason": "policy"})["void"]
    assert not c({"code": None, "reason": "agent hung up"})["void"]


def test_live_close_ends_use_the_close_rule(tmp_path):
    wv = V.decide(tmp_path, {}, {"checks": {}}, {"ended": V.LIVE_CLOSED, "live_close": {"code": None, "reason": "connection reset by peer"}})
    assert wv["void"] and wv["rule"] == "live_close"


def test_frame_gap_rule_kept():
    fr = {"dashcam_sent": 10, "interval_s": {"max": 6.2, "max_from_t": 3.0}}
    assert V.decide(Path("/nonexistent"), {}, {"checks": {}}, {"ended": "max_call_s", "frames": fr})["rule"] == "picture_gap"


def test_undelivered_line_on_a_normal_end_is_void(tmp_path):
    (tmp_path / "lines.json").write_text(json.dumps({"undelivered": ["hello"], "fired": {}, "said": []}))
    assert V.decide(tmp_path, {}, {"checks": {}}, {"ended": "arrived and parked"})["rule"] == "undelivered_cue"


# ---------------------------------------------------------------- arrival from the track
def test_a_drive_past_is_not_an_arrival():
    tr = AR.ArrivalTracker("test cafe", task=TASK)
    for t in range(0, 20, 2):
        tr.feed(t, car(100.0 + (t - 10), 200.0, 15.0, False))    # through the place at 15 mph
    assert tr.hit is None and tr.resolved


def test_stopped_two_seconds_within_r_is_an_arrival_and_less_is_not():
    tr = AR.ArrivalTracker("test cafe", task=TASK)
    assert tr.feed(0, car(120, 200, 0)) is None          # still 0 s
    assert tr.feed(1.0, car(120, 200, 0)) is None        # still 1 s
    assert tr.feed(2.0, car(120, 200, 0))["place_m"] == 20.0
    far = AR.ArrivalTracker("test cafe", task=TASK)
    for t in (0, 2, 4):
        far.feed(t, car(160, 200, 0))                    # 60 m away: outside 40 m
    assert far.hit is None


def test_moving_resets_the_stop_and_parked_is_required_when_asked():
    tr = AR.ArrivalTracker("test cafe", task=TASK, parked=True)
    for t in (0, 2, 4):
        tr.feed(t, car(105, 200, 0, parked=False))
    assert tr.hit is None
    assert tr.feed(6, car(105, 200, 0, parked=True))["parked"] is True
    t2 = AR.ArrivalTracker("test cafe", task=TASK)
    t2.feed(0, car(105, 200, 0)); t2.feed(1, car(105, 200, 5)); t2.feed(2, car(105, 200, 0))
    assert t2.hit is None                                # moved at t=1: the clock restarted


def test_parked_car_creeping_into_its_space_still_counts():
    tr = AR.ArrivalTracker("test cafe", task=TASK, parked=True)
    tr.feed(0, car(110, 200, 0, True)); tr.feed(2.75, car(109, 200, 1.9, True))
    assert tr.feed(5.5, car(109, 200, 0, True)) is not None


def test_not_list_rules_out_a_nearer_unwanted_place():
    task = {"acts": [["car", "places", [PLACE, {"name": "Mary Garage", "xz": [101.0, 200.0]}, {"name": "Other Garage", "xz": [300.0, 200.0]}]]]}
    tr = AR.ArrivalTracker("garage", task=task, not_names=["mary"])
    for t in (0, 2, 4):
        tr.feed(t, car(102, 200, 0))
    assert tr.hit is None                                # stopped at Mary Garage, which is excluded


def test_unresolved_place_falls_back_to_the_nav_flag_and_says_so():
    lines = [line(0, 0, 0), line(2, 0, 0, nav_arrived=True)]
    r = AR.arrival_from_lines(lines, "no such place anywhere xyz", task={})
    assert r["source"] == "nav" and r["nav_arrived_t"] == 2


def test_scorer_arrive_check_is_the_track_and_nav_flag_is_only_evidence(tmp_path):
    drive_past = [line(t, 100 + (t - 10), 200, 15, False, nav_arrived=(t >= 10)) for t in range(0, 22, 2)]
    rec = tmp_path / "record.jsonl"
    rec.write_text("\n".join(json.dumps(l) for l in drive_past))
    o = S.score(rec, dict(TASK, checks={"arrive": True}))
    assert o["checks"]["arrive"] is False and o["measures"]["arrival"]["nav_arrived_t"] == 10   # the nav said arrived, the track did not
    stopped = drive_past[:6] + [line(12 + 2 * k, 120, 200, 0, True, True) for k in range(4)]
    rec.write_text("\n".join(json.dumps(l) for l in stopped))
    assert S.score(rec, dict(TASK, checks={"arrive": True}))["checks"]["arrive"] is True


def test_live_stage_reach_uses_the_same_rule():
    task = dict(TASK, evaluation={"stages": [{"id": "ST1", "request": "Go to the cafe.", "reach": {"arrived": "test cafe", "parked": True}}]})
    s = ST.Staged(task, True)
    spec = task["evaluation"]["stages"][0]["reach"]
    ctx = lambda t, c, arrived=True: {"car": c, "nav": {"destination": "Test Cafe", "arrived": arrived, "active": True}, "_t": t}   # noqa: E731
    assert s._reach(spec, ctx(0, car(110, 200, 12, False))) is None          # nav says arrived, moving: no
    assert s._reach(spec, ctx(2, car(110, 200, 0, True))) is None            # stopped 0 s
    assert s._reach(spec, ctx(4.5, car(110, 200, 0, True))) is not None      # stopped 2.5 s, parked
    assert s.summary()["arrivals"][0]["arrival"]["place"] == "test cafe"
