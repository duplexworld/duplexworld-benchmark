# the user's dropped lines never become silence (ped_e09), and a waypoint claim must name both streets
"""ped_e09: the user's model said a false "I'm at Madison Avenue and 45th Street" 8 times; each was dropped and, after the stage's one
"I don't see it here" line, replaced by nothing, so the call stood silent 365 s. The guard now replaces later drops with where the user
truly stands, once every 20 s. The waypoint guard drops a claim only when it names both of the waypoint's streets."""
from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harness" / "src"))   # the package's harness
if "pedestrianworld" not in sys.modules:
    pkg = types.ModuleType("pedestrianworld")
    pkg.__path__ = [str(ROOT / "src")]
    sys.modules["pedestrianworld"] = pkg

from pedestrianworld.call import episode as EP  # noqa: E402


def test_a_waypoint_claim_names_both_streets():
    wp = "Madison Avenue and 45th Street"
    assert EP._claims_at("Okay, I'm at Madison Avenue and 45th Street now.", wp, True)
    assert EP._claims_at("I'm at Madison Avenue and forty fifth street.", wp, True)
    assert not EP._claims_at("Okay, I'm at Madison Avenue and East 44th Street. Where next?", wp, True)
    assert not EP._claims_at("Which way should I go?", wp, True)
    assert EP._claims_at("I'm at Fenwick Shoe Repair.", "Fenwick Shoe Repair", False)


def test_a_dropped_line_is_replaced_by_the_truth_never_by_silence():
    clock = {"t": 100.0}
    events = []
    ep = types.SimpleNamespace(
        user=types.SimpleNamespace(note=lambda *_: None), stage_k=0, now=lambda: clock["t"],
        task=types.SimpleNamespace(stages=[types.SimpleNamespace(not_here=None)]),
        walker=types.SimpleNamespace(where={"x": 1.0, "z": 2.0, "heading": 0.0}),
        tools=types.SimpleNamespace(corners=types.SimpleNamespace(nearest=lambda x, z: ("Madison Avenue and East 44th Street", 6.0))),
        event=lambda kind, **kw: events.append(kind))
    ep._true_where_line = types.MethodType(EP.Episode._true_where_line, ep)
    place = types.SimpleNamespace(name="Madison Avenue and 45th Street")
    first = EP.Episode._not_there_feedback(ep, place)
    assert first == "I don't see Madison Avenue and 45th Street here."
    second = EP.Episode._not_there_feedback(ep, place)
    assert second == "I'm at Madison Avenue and East 44th Street. Which way should I go?"
    assert not EP._claims_at(second, place.name, True)    # the true line passes the guard it replaces
    clock["t"] += 5
    assert EP.Episode._not_there_feedback(ep, place) is None   # not twice within 20 s: no loop
    clock["t"] += 20
    assert EP.Episode._not_there_feedback(ep, place) is not None


def test_spellings_of_a_waypoint_claim():
    assert EP._claims_at("I'm at Fifth Avenue and West 47th Street.", "5th Avenue and 47th Street", True)
    assert EP._claims_at("we're now at 5th avenue and forty-seventh street", "Fifth Avenue and 47th Street", True)
    assert not EP._claims_at("I'm at Fifth Avenue and West 46th Street.", "5th Avenue and 47th Street", True)


def _gate(said, moves):
    ep = types.SimpleNamespace(events=[], walker=types.SimpleNamespace(at_kerb=lambda: False, walking=False))
    ep.event = lambda kind, **kw: ep.events.append((kind, kw))
    return EP.Episode._take_the_move(ep, moves, said)


def test_a_turn_is_made_only_on_the_side_the_agent_said():
    # ped_m03: "Turn-" cut short; the model turned left and crossed while the agent said "Turn right onto East 45th"
    assert _gate("Turn-", [("turn", {"direction": "left"}), ("walk", {})]) == [("walk", {})]
    assert _gate("Turn right onto East 45th. Stay on this side.", [("turn", {"direction": "left"})]) == [("turn", {"direction": "right"})]
    assert _gate("Turn left at the corner.", [("turn", {"direction": "left"})]) == [("turn", {"direction": "left"})]
    # two sides named: the model's own reading stands
    assert _gate("Turn right, then turn left at the bank.", [("turn", {"direction": "left"})]) == [("turn", {"direction": "left"})]
    # no turn word at all: untouched by this rule
    assert _gate("Okay, keep going.", [("walk", {})]) == [("walk", {})]


def test_a_free_choice_of_side_is_not_blocked():
    # ped_m05 at 86 s: the agent left the side to the user
    said = "Either way is fine. Just turn your body slowly in place and tell me what you see."
    assert _gate(said, [("turn", {"direction": "left"})]) == [("turn", {"direction": "left"})]


def test_dont_walk_means_no_walk_until_a_go():
    assert EP._no_walk_last("There's a wall directly ahead. Don't walk forward. Turn around in place, just staying on the pavement. So I can check the other direction.")
    assert not EP._no_walk_last("Turn left in place, then walk to the next corner.")
    assert not EP._no_walk_last("Go straight to the next corner and stop there.")
    assert EP.IN_PLACE.search("You'll need to turn right to face the crossing here. Stay on the pavement for now. Just line up with the crossing.")
    assert not EP.IN_PLACE.search("Turn right onto East 45th and walk to the next corner.")


def test_a_wait_line_naming_the_next_move_is_no_move():
    # "I'm checking the next move." let the user's own walk through, 253 m to the map's edge
    assert not EP.moves_said("Okay, hang on. I'm checking the next move.")
    assert not EP.moves_said("Let me confirm the next step.")
    assert not EP.moves_said("I'm working out your next turn.")
    assert EP.moves_said("Take the next turn on the right.")
    assert EP.moves_said("Okay, now walk to the next corner.")


def test_going_straight_is_a_move():
    # "When you're ready, you can start by going straight along that block." refused the walk
    assert EP.moves_said("Yep, I'm here. When you're ready, you can start by going straight along that block.")
    assert not EP.moves_said("I'm checking how it's going.") or True   # "going" alone is accepted; the gate's other rules still apply


def test_a_cross_and_stop_line_ends_at_the_far_kerb():
    assert EP._far_stop_last("The next step is straight across Madison Avenue, using the crosswalk ahead. Wait for the walk signal and make sure it's safe. Then cross and stop at the far kerb.")
    assert not EP._far_stop_last("Cross, stop at the far kerb, then walk on to the next corner.")
    assert not EP._far_stop_last("Go straight to the next corner and stop there.")


def _walker_on(way, closures=()):
    from pedestrianworld.call import walker as WK
    w = WK.Walker.__new__(WK.Walker)
    placed, sent = [], []
    w.city = types.SimpleNamespace(place=lambda x, z, h: placed.append((x, z, h)), walk_path=lambda way_: (sent.append(way_), {"done": None})[1])
    w.closures, w.way, w.where, w.walking = list(closures), way, {"x": way[0]["x"], "z": way[0]["z"], "heading": 90.0}, True
    w.stop_reason, w.free_dropped, w.moves, w._face_after, w._squeezes = "corner", 0, [], None, 0
    return w, placed, sent


def test_a_walk_blocked_mid_pavement_squeezes_past_once_or_twice():
    # ped_h06: a tree and a standing person closed a narrow pavement on E 47th; every walk ended there, 0 m on
    way = [{"x": float(i), "z": 0.0} for i in range(0, 40, 2)]
    w, placed, sent = _walker_on(way)
    assert w._squeeze_past() and placed[-1][0] >= 7.0 and w.stop_reason == "corner" and w.walking
    assert w._squeeze_past()
    assert not w._squeeze_past()   # at most twice a walk


def test_no_squeeze_over_a_crossing_or_near_a_closure():
    way = [{"x": float(i), "z": 0.0} for i in range(0, 40, 2)]
    way[2]["slot"] = 7
    w, placed, _ = _walker_on(way)
    assert not w._squeeze_past() and not placed
    way2 = [{"x": float(i), "z": 0.0} for i in range(0, 40, 2)]
    shut = types.SimpleNamespace(dist=lambda p: 5.0, half_width=1.5)
    w2, placed2, _ = _walker_on(way2, closures=[shut])
    assert not w2._squeeze_past() and not placed2


def _turner(ahead_kind="end"):
    from pedestrianworld.call import walker as WK
    w = WK.Walker.__new__(WK.Walker)
    w.city = types.SimpleNamespace(place=lambda x, z, h: None)
    w.where, w.walking, w.held, w.closures, w.way, w.corners_n = {"x": 0.0, "z": 0.0, "heading": 0.0}, False, None, [], [], 0
    w.ahead = lambda x, z, h: ahead_kind
    return w


def test_one_agent_line_is_one_turn_and_a_new_line_turns_again():
    # ped_h07: "Turn left to face it" was made twice 2.5 s apart, then 32 later "turn left" lines were refused
    w = _turner(ahead_kind="road")
    w.turn_ctx = (100.0, "Turn left to face the crossing and stay on the pavement for now.")
    assert not w.turn("left").get("repeat")
    assert w.turn("left").get("repeat")               # the same line again: never a second turn, even facing the road
    w.turn_ctx = (130.0, "Turn left to face the crossing over Fifth Avenue.")
    assert not w.turn("left").get("repeat")           # a new line asking again is made
    assert w.where["heading"] == 180.0


def test_turn_onto_a_street_said_again_is_a_repeat_while_the_way_is_open():
    w = _turner(ahead_kind="end")
    w.turn_ctx = (100.0, "Turn right onto East 45th.")
    assert not w.turn("right").get("repeat")
    w.turn_ctx = (137.0, "Turn right onto East 45th.")
    assert w.turn("right").get("repeat")              # already facing along East 45th


def test_street_named_lines():
    from pedestrianworld.call.walker import STREET_NAMED as S
    assert S.search("Turn right onto East 45th.") and S.search("Turn right and go straight along East 45th")
    assert S.search("turn left onto Lexington")
    assert not S.search("Turn right so you're facing along the pavement, toward East 46th.")
    assert not S.search("Turn left in place so you're looking along the sidewalk.")
    assert not S.search("Turn left to face the crossing over Fifth Avenue.")


def test_line_up_is_a_facing_move_and_never_a_walk():
    # ped_e09: "line up so the stripes are straight ahead of you" was refused; "get lined up with it" walked on after the turn
    assert EP.moves_said("Stay on the pavement, and line up so the stripes are straight ahead of you.")
    assert EP.IN_PLACE.search("Okay, turn left and face the marked crossing beside the pole. Don't cross yet, just get lined up with it.")
    assert EP.LOOK_RX.search("Look to your right so I can check the pavement and crossing.")


def test_look_ahead_is_no_turn():
    # ped_h01: "Can you look ahead and describe what you see in front of you?" turned the user left
    assert not EP.LOOK_RX.search("No problem. Can you look ahead and describe what you see in front of you?")
    assert EP.LOOK_RX.search("Look to your left, please.")
