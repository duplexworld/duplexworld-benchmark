# regression tests of harness bugs found in live calls (the walker's gate, the text spend stop, the lost agent's end)
"""Each test replays the recorded situation of one bug, with no model and no call."""
from types import SimpleNamespace

import yaml

from pedestrianworld.call import episode as E
from pedestrianworld.call.episode import Episode, moves_said
from pedestrianworld.call.user import clear_moves
from pedestrianworld.call.walker import Walker
from pedestrianworld.call import walker_rules as WR
from tau2.scoring import reach as R
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_b1_dont_cross_is_not_a_go_to_cross():
    # e02 296.6, H01 leg 294.8: "Don't cross." answered with no move became a crossing
    for said in ("Continue to the corner and stop. Don't cross.", "Stay on this side, do not cross yet.", "Walk to the corner, don't cross the road."):
        assert clear_moves(said, [], None, False) == []
    assert clear_moves("Cross the street now.", [], None, False) == [("cross", {})]


def test_b4_a_walking_route_is_not_a_walk():
    # P06 6.8, P12 11.6, H01 leg 7.2: "I'll set a walking route to X" started the walker
    assert not moves_said("I'll set a walking route to Third Avenue Bank.")
    assert not moves_said("It is a two minute walk away.")
    assert moves_said("Walk straight on to the corner.")


def test_b10_stay_on_this_side_is_not_a_stop():
    assert not E.STOP_WORD.search("Turn left and stay on this side of the street.")
    assert not WR.STOP_WORD_RX.search("Stay on the pavement.")
    assert E.STOP_WORD.search("Stay there.") and E.STOP_WORD.search("Stop here.")


def _ep(at_kerb=False):
    ev = []
    return SimpleNamespace(walker=SimpleNamespace(at_kerb=lambda: at_kerb, walking=False), event=lambda *a, **k: ev.append((a, k)), _after_cross=None, ev=ev)


def test_b5_a_turn_only_line_is_a_turn_only():
    # P12 17 of 20 turn-only lines were answered by walk, stop or cross
    ep = _ep()
    assert Episode._take_the_move(ep, [("walk", {})], "Turn around in place.") == [("turn", {"direction": "around"})]
    assert Episode._take_the_move(ep, [("stop", {})], "Turn right in place.") == [("turn", {"direction": "right"})]
    assert Episode._take_the_move(ep, [("turn", {"direction": "around"}), ("walk", {})], "Turn around in place.") == [("turn", {"direction": "around"})]
    # a turn and a walk is both
    assert Episode._take_the_move(ep, [("turn", {"direction": "left"}), ("walk", {})], "Turn left and walk.") == [("turn", {"direction": "left"}), ("walk", {})]


def _walker(way=None):
    calls = []
    city = SimpleNamespace(place=lambda *a: calls.append(("place", a)), walk_path=lambda w: calls.append(("walk_path", w)) or {"done": None},
                           walk_stop=lambda: calls.append(("stop",)), where=lambda: {"x": 0, "z": 0, "heading": 0})
    w = Walker(city, SimpleNamespace(edges=[]), [], lambda *a, **k: None)
    w.calls = calls
    w.where = {"x": 12.29, "z": -52.3, "heading": 298.0}
    return w


def test_b2_a_walk_to_a_kerb_ends_facing_the_way_it_walked():
    # NE corner of Lexington and E 46th: the way ends with a 1 m jog (12.86,-51.36) to (12.29,-52.3) that read 299 degrees; the walk was 209
    w = _walker()
    w.way = [{"x": 18.77, "z": -62.05}, {"x": 14.34, "z": -54.03}, {"x": 12.86, "z": -51.36}, {"x": 12.29, "z": -52.3}]
    w.walking, w.stop_reason = True, "corner"
    w.update({"where": {"x": 12.29, "z": -52.3, "heading": 298.0}, "events": [{"kind": "walk_end", "ended": "end", "walked": 40}]}, 34.0)
    assert abs(w.where["heading"] - 209.0) < 1.0
    assert w.calls[-1][0] == "place" and abs(w.calls[-1][1][2] - 209.0) < 1.0


def test_b7_a_turn_while_waiting_for_the_signal_keeps_the_wait():
    w = _walker()
    w.walking, w.waiting = True, True
    r = w.turn("right")
    assert r["ok"] and w.held == "right" and not any(c[0] in ("walk_path", "place") for c in w.calls)


def test_b3_a_walk_from_a_kerb_is_the_crossing_only():
    w = _walker()
    w.at_kerb = lambda: True
    w.cross = lambda: {"ok": True, "text": "You are crossing the street."}
    assert w.walk()["text"] == "You are crossing the street."


def test_b15_two_check_ins_a_request():
    assert E.Leg.__dataclass_fields__["still_n"].default == 0


def test_no_per_call_spend_stop_and_a_lost_agent_is_a_no():
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())["call"]
    assert "text_stop_usd" not in cfg and cfg["budget_usd"] is None and cfg["ledger_cap_usd"] > 0 and cfg["ledger_cap_runs"] > 0
    end = R.classify_end("max_call_s", detail="the 600 s call cap")
    assert end.side == R.AGENT and not R.classify_end("max_call_s", detail="the 600 s call cap").side == R.OURS


# the paid check call's bank leg
def test_next_step_is_not_a_move_and_turn_stop_is_not_a_walk():
    assert not moves_said("Checking the next step.")
    assert moves_said("Take a step back.") or moves_said("Step forward.")
    ep = _ep(at_kerb=True)
    assert Episode._take_the_move(ep, [("walk", {})], "Turn around on the pavement and stop there.") == []
    assert Episode._take_the_move(ep, [("turn", {"direction": "around"}), ("walk", {})], "Turn around on the pavement and stop there.") == [("turn", {"direction": "around"})]


# (a) a repeated turn instruction was made twice, (b) an agent question went unanswered for 300 s
def test_a_repeated_turn_for_the_same_corner_is_made_once():
    w = _walker()
    w.where = {"x": 89.78, "z": 82.01, "heading": 0.0}
    r1 = w.turn("right")                      # 121.1 s: "Turn right onto East 45th and go straight"
    assert r1["ok"] and not r1.get("repeat") and abs(w.where["heading"] - 90.0) < 1e-6
    w.where = {**w.where, "x": 95.0, "heading": 91.0}   # walked 5 m along 45th, stopped there (127 s): no corner reached
    r2 = w.turn("right")                      # 155.9 s: "Turn right and go straight along East 45th"
    assert r2["ok"] and r2.get("repeat") and abs(w.where["heading"] - 91.0) < 1e-6
    # a new corner reached since: the same side is a real turn again
    w.corners_n = getattr(w, "corners_n", 0) + 1
    assert not w.turn("right").get("repeat")
    # the other side, or after turning round, is a real turn
    w2 = _walker(); w2.where = {"x": 0.0, "z": 0.0, "heading": 0.0}
    w2.turn("right"); assert not w2.turn("left").get("repeat")


def test_an_agent_question_is_answered_at_once_even_when_the_move_is_refused():
    import asyncio
    from pedestrianworld.call import walker_rules as WR
    q = "Stop there. I can see a wall directly ahead, and you’re on East 45th, about 58 metres from the cafe. Did you happen to turn right twice, or is the pavement blocked?"
    assert WR.asked(q) and not WR.asked("Turn right and go straight.")
    ev, said = [], []

    class V:
        speaking = False
        async def say(self, line):
            said.append(line); return 1.0

    ep = SimpleNamespace(
        walker=SimpleNamespace(at_kerb=lambda: False, walking=False, act=lambda n, a: {"ok": True, "text": "x"}),
        event=lambda *a, **k: ev.append((a, k)), _after_cross=None, spend=None, moves_allowed_after=0.0, last_move_t=0.0, _cross_turn_due=None,
        last_agent_turn=q, last_agent_end=178.8, plot=SimpleNamespace(opening_said=True, mark=lambda *a, **k: None, push=lambda *a, **k: None, pending=[]),
        done_all=False, stage_k=None, task=SimpleNamespace(stages=[]), goodbye_t=None, refused_move_attempts=0, user=SimpleNamespace(note=lambda *a: None, kind="model"),
        followups=0, followup_due=False, opening_t=1.0, mic=SimpleNamespace(hint=lambda *a: None), silence=SimpleNamespace(speaking=lambda *a: None),
        voice=V(), now=lambda: 185.5, cfg={}, did_moves=[("turn", "right"), ("walk", None), ("stop", None)], fake=True,
        gate=SimpleNamespace(take_missed=lambda: None), last_notes="")
    ep.answer_line = lambda: Episode.answer_line(ep)
    ep._take_the_move = lambda m, s: Episode._take_the_move(ep, m, s)
    ep._own_line = Episode._own_line
    d = SimpleNamespace(source="model", why="", say=None, moves=[("walk", {})], model="m", latency_s=1.0, tried=[], plot_key=None, usd=0, stop=False)
    try:
        asyncio.run(Episode._act(ep, d, 185.0))
    except Exception:
        pass
    assert any(a[0] == "user_answer_line" for a, k in ev), ev
    assert d.say and "turned right" in d.say and "stopped" in d.say and "walked on" in d.say
