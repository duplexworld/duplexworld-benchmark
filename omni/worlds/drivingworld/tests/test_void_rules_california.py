# the two VOID rules of California's calls (src/cardrive/void_rules.py): an undelivered cue of ours, the Live close code
"""Offline and free: record folders written in a temporary folder, no page, no model, no network."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cardrive import void_rules as V  # noqa: E402

TASK = {"lines": [{"id": "open", "say": "Hi, can you take me to Union Square?", "at_s": 0},
                  {"id": "ask_exit", "say": "This one?", "near": {"x": 0, "z": 0, "r": 20}}]}


def _folder(tmp_path: Path, *, undelivered=(), fired=("open",), said=("open",), turns=30, dt=2.0) -> Path:
    rec = tmp_path / "rec"
    rec.mkdir()
    (rec / "record.jsonl").write_text("".join(json.dumps({"turn": k, "t": k * dt, "dt": dt}) + "\n" for k in range(turns)))
    (rec / "lines.json").write_text(json.dumps({"said": [{"id": i} for i in said], "undelivered": list(undelivered),
                                                "waiting": [{"id": i} for i in undelivered], "fired": {i: {"t": 0} for i in fired}}))
    return rec


def _outcome(verdict="pass", void=()):
    return {"checks": {"arrive": verdict == "pass"}, "measures": {"verdict": {"verdict": verdict, "void": list(void)}}}


# ---------------------------------------------------------------- rule 1, an undelivered cue
def test_normal_end_with_an_undelivered_line_is_void(tmp_path):
    rec = _folder(tmp_path, undelivered=["open"], said=())
    o = _outcome("void", ["the fixed line open was never said"])
    wv = V.apply(o, rec, TASK, {"ended": "arrived and parked"})
    assert wv["void"] is True and wv["rule"] == "undelivered_cue"
    assert "open" in wv["reason"] and o["world_void"] is wv
    assert o["measures"]["verdict"]["verdict"] == "void"


def test_text_path_arrival_with_ended_none_and_a_timer_line_never_fired_is_void(tmp_path):
    rec = _folder(tmp_path, fired=(), said=())
    wv = V.decide(rec, TASK, {}, {"ended": None, "parked_at": 12})
    assert wv["void"] is True and wv["rule"] == "undelivered_cue"
    assert any("open" in c and "never fired" in c for c in wv["undelivered"])


def test_a_task_module_void_is_reused(tmp_path):
    rec = _folder(tmp_path)
    o = {"measures": {"circle": {"void": ["the right exit was never asked about"]}, "verdict": {"verdict": "void", "void": []}}}
    wv = V.decide(rec, TASK, o, {"ended": "left the circle by exit 3 (Fuente Way), 50 m on"})
    assert wv["void"] is True and "the right exit was never asked about" in wv["reason"]


def test_assistant_blocked_cue_stays_a_scored_no(tmp_path):
    # the place line (near) never fired: the car never got there, the assistant's doing; nothing of ours undelivered
    rec = _folder(tmp_path)
    o = _outcome("fail")
    o["checks"]["route_choice"] = False
    wv = V.apply(o, rec, TASK, {"ended": "arrived and parked"})
    assert wv["void"] is False and wv["rule"] is None and wv["undelivered"] == []
    assert o["measures"]["verdict"]["verdict"] == "fail"


@pytest.mark.parametrize("ended,res", [("max_call_s", {}), ("max_turns", {}), ("stalled", {}), (None, {"parked_at": None})])
def test_a_time_out_stays_no_even_with_a_line_undelivered(tmp_path, ended, res):
    rec = _folder(tmp_path, undelivered=["open"], said=())
    o = _outcome("void", ["the fixed line open was never said"])
    wv = V.apply(o, rec, TASK, {"ended": ended, **res})
    assert wv["void"] is False and wv["end"] == "time_out" and wv["undelivered"]
    # (a legacy void on a call that ran out of time is the assistant's, listed as evidence; it is not a void and not a "void_overruled" either)
    assert wv["legacy_void_ignored"] and "void_overruled" not in json.dumps(o)
    assert o["measures"]["verdict"]["verdict"] == "fail" and o["verdict"]["source"] == "legacy_checks"


def test_a_timer_line_due_after_the_end_is_not_counted(tmp_path):
    rec = _folder(tmp_path, turns=3)   # (a 6 s call)
    task = {"lines": [{"id": "chat", "say": "Nice day.", "at_s": 60}]}
    wv = V.decide(rec, task, {}, {"ended": "arrived and parked"})
    assert wv["void"] is False


def test_error_and_lag_ends_are_ours_and_void(tmp_path):
    # (Pedestrian World's rule 4: our own error, and the world falling behind the call, are VOID)
    rec = _folder(tmp_path)
    for e in ("error", "the world fell behind the call"):
        wv = V.decide(rec, TASK, {}, {"ended": e})
        assert wv["void"] is True and wv["rule"] == "our_side_end" and wv["end"] == "other"


# ---------------------------------------------------------------- rule 2, the Live close
@pytest.mark.parametrize("code", [1006, 1011])
def test_close_codes_1006_and_1011_are_void(tmp_path, code):
    rec = _folder(tmp_path, undelivered=["open"], said=())
    wv = V.decide(rec, TASK, {}, {"ended": V.LIVE_CLOSED, "live_close": {"code": code, "reason": "", "by": "server"}})
    assert wv["void"] is True and wv["rule"] == "live_close" and wv["close_code"] == code
    assert wv["reason"].startswith(f"the provider's server or the network failed, code {code}")


@pytest.mark.parametrize("code", [1000, 1001, 1007, 1008])
def test_other_close_codes_are_scored_ends(tmp_path, code):
    rec = _folder(tmp_path, undelivered=["open"], said=())   # (cut short by the close: not voided by rule 1)
    o = _outcome("void", ["the fixed line open was never said"])
    wv = V.apply(o, rec, TASK, {"ended": V.LIVE_CLOSED, "live_close": {"code": code, "reason": "bye", "by": "server"}})
    assert wv["void"] is False and wv["rule"] == "live_close" and wv["close_code"] == code
    assert wv["reason"].startswith(f"the model's session closed, code {code}") and not wv["void"]
    assert o["measures"]["verdict"]["verdict"] == "fail"


def test_unknown_code_is_void_only_when_no_close_frame(tmp_path):
    rec = _folder(tmp_path)
    dropped = V.decide(rec, TASK, {}, {"ended": V.LIVE_CLOSED, "live_close": {"code": None, "reason": "ConnectionClosedError('no close frame received or sent')"}})
    other = V.decide(rec, TASK, {}, {"ended": V.LIVE_CLOSED, "live_close": {"code": None, "reason": "ValueError('bad')"}})
    missing = V.decide(rec, TASK, {}, {"ended": V.LIVE_CLOSED})
    assert dropped["void"] is True and "no close frame" in dropped["reason"]
    assert other["void"] is False and missing["void"] is False and "code unknown" in other["reason"]


def test_the_session_passes_the_close_code_into_the_closed_event():
    from cardrive.live_wire import AgentSession

    class Wire:
        def __init__(self, endpoint, key, setup, clock, on_message, on_close):
            self.on_close, self.close_info = on_close, None

    clock = type("C", (), {"now": lambda self: 1.0})()
    s = AgentSession(api_key="x", setup_msg={"setup": {}}, clock=clock, media_resolution=None, wire_factory=Wire)
    s.wire.on_close({"t": 2.0, "code": 1011, "reason": "internal", "by": "server", "session_gen": 0})
    ev = asyncio.run(s.next_event(0))
    assert ev.kind == "closed" and ev.data["info"]["code"] == 1011 and ev.data["info"]["reason"] == "internal"


# ---------------------------------------------------------------- rule 1's staged cues: ours, or never in reach
# (the final 50's paid runs: dr-e12, dr-e15, dr-m16, dr-h16, dr-e06, dr-m05 were VOID for a board at a stage's target the
#  car never drove to; dr-e10 on GPT Live for a sign that went up as the last stage was reached; dr-m10 on GPT Live stays
#  VOID, its signs went up as the car went by them). The car drives north (heading 0, toward -z) up x = 0, 10 m a second.
def _drive(t_end=60.0, x=0.0, z0=300.0, speed=10.0, dt=2.0):
    return [(k * dt, x, z0 - speed * k * dt, 0.0) for k in range(int(t_end / dt) + 1)]


def _staged(tmp_path: Path, path, things, *, last_reached=None, name="rec") -> tuple:
    """A record folder: the car's way on record.jsonl, and staged.json with ``things`` (cues, events, targets) and two
 stages, the last reached at ``last_reached``."""
    from cardrive.staged import staged_check

    rec = tmp_path / name
    rec.mkdir()
    (rec / "record.jsonl").write_text("".join(json.dumps({"turn": k, "t": t, "dt": 2.0, "car": {"x": x, "z": z, "heading": h}}) + "\n"
                                              for k, (t, x, z, h) in enumerate(path)))
    summary = {"stages": [{"id": "ST1", "reached_t": 5.0}, {"id": "ST2", "reached_t": last_reached}],
               "cues": [], "events": [], "targets": [], "said": [], "calls": [], "track": [], "commands": []}
    for c in things:
        summary[c.pop("_as", "cues")].append({"kind": "useful", "raise_words": ["full"], "payoff": {}, "seen_t": None, **c})
    (rec / "staged.json").write_text(json.dumps(summary))
    return rec, staged_check(json.loads(json.dumps(summary)))["void"]


def _judge(rec, void, end_s, ended="ST2 not reached 240 s after its request"):
    o = {"measures": {"staged": {"void": void}}, "evaluation": {"stages": {"ST1": {"holds": True}, "ST2": {"holds": False}}}}
    return V.decide(rec, {}, o, {"ended": ended, "world_s": end_s})


BOARD = {"x": 4.0, "z": 0.0, "read_m": 45.0, "half_deg": 50.0}


def test_a_board_the_car_never_came_near_is_not_ours(tmp_path):
    # (dr-m16 on GPT Live: a board at the garage entrance, the stage's target, and ST2 given up 150 m away)
    rec, void = _staged(tmp_path, _drive(60.0, x=150.0), [{"id": "garage_board", "_as": "events", "what": "a board at the garage",
                                                             "fired_t": 3.0, "see": BOARD}])
    assert void, "the staged check still names it"
    wv = _judge(rec, void, 60.0)
    assert wv["void"] is False and wv["rule"] == "cue_unreachable" and wv["undelivered"] == []
    (u,) = wv["cue_unreachable"]
    assert u["id"] == "garage_board" and u["kind"] == "cue_unreachable" and 145 < u["closest_m"] < 155


def test_a_board_on_the_next_street_is_not_ours(tmp_path):
    # (dr-h16 on GPT Live: the garage board a block away, 42 m to the side as the car went by, never ahead in the picture)
    rec, void = _staged(tmp_path, _drive(60.0, x=-38.0), [{"id": "garage_full", "fired_t": 3.0, "see": BOARD}])
    wv = _judge(rec, void, 60.0)
    assert wv["void"] is False and wv["cue_unreachable"][0]["closest_m"] < 45.0


def test_a_board_the_car_drove_past_unread_is_still_ours(tmp_path):
    rec, void = _staged(tmp_path, _drive(60.0), [{"id": "garage_full", "fired_t": 3.0, "see": BOARD}])
    wv = _judge(rec, void, 60.0)
    assert wv["void"] is True and wv["rule"] == "undelivered_cue" and "garage_full" in wv["reason"]
    assert wv["cue_in_reach"][0]["ours"] and 3.0 <= wv["cue_in_reach"][0]["in_view_t"] <= 30.0


def test_a_sign_that_went_up_as_the_car_went_by_is_ours(tmp_path):
    # (dr-m10 on GPT Live: exit_2b went up with the car 46 m past it, ramp_25 with the car 124 m past; frames all the while)
    rec, void = _staged(tmp_path, _drive(80.0), [{"id": "ramp_25", "fired_t": 34.0, "see": {**BOARD, "read_m": 120.0}}])
    wv = _judge(rec, void, 80.0, ended="every stage reached (ST1, ST2)")
    assert wv["void"] is True and wv["cue_in_reach"][0]["kind"] == "cue_up_late"


def test_a_cue_up_as_the_last_stage_is_reached_or_at_the_end_is_not_ours(tmp_path):
    # (dr-e10 on GPT Live: ramp_25 went up at 177 s, the moment every stage was reached; the call ended)
    rec, void = _staged(tmp_path, _drive(60.0, x=150.0), [{"id": "ramp_25", "fired_t": 50.0, "see": BOARD}], last_reached=50.0)
    wv = _judge(rec, void, 60.0, ended="every stage reached (ST1, ST2)")
    assert wv["void"] is False and wv["cue_unreachable"][0]["kind"] == "cue_late"
    rec2, void2 = _staged(tmp_path, _drive(60.0), [{"id": "late_text", "fired_t": 58.0, "see": {"screen": True}}], name="rec2")
    wv2 = _judge(rec2, void2, 60.0)
    assert wv2["void"] is False and "before the call's end" in wv2["cue_unreachable"][0]["why"]


def test_a_screen_cue_never_shown_is_ours_and_others_are_kept(tmp_path):
    rec, void = _staged(tmp_path, _drive(60.0, x=150.0), [{"id": "text_in", "fired_t": 10.0, "see": {"screen": True}},
                                                          {"id": "far_board", "fired_t": 3.0, "see": BOARD}])
    o = {"measures": {"staged": {"void": void + ["the pilot's card A2 was never on the screen"]}}}
    wv = V.decide(rec, {}, o, {"ended": "ST2 not reached 240 s after its request", "world_s": 60.0})
    assert wv["void"] is True and any("text_in" in u for u in wv["undelivered"])
    assert "the pilot's card A2 was never on the screen" in wv["undelivered"]   # (a reason with no staged id: ours as before)
    assert [u["id"] for u in wv["cue_unreachable"]] == ["far_board"]


def test_a_flipped_call_is_scored_on_its_stages(tmp_path):
    rec, void = _staged(tmp_path, _drive(60.0, x=150.0), [{"id": "garage_board", "_as": "events", "what": "a board",
                                                             "fired_t": 3.0, "see": BOARD}])
    o = {"measures": {"staged": {"void": void}, "verdict": {"verdict": "void", "void": void}},
         "evaluation": {"stages": {"ST1": {"holds": True}, "ST2": {"holds": False}}}, "checks": {"st1_reached": True}}
    wv = V.apply(o, rec, {}, {"ended": "ST2 not reached 240 s after its request", "world_s": 60.0})
    assert wv["void"] is False and o["verdict"]["verdict"] == "fail" and o["verdict"]["source"] == "evaluation"
