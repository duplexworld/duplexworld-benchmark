# arm the manoeuvre (call.arm_window_m) and the staged approach wake (call.approach_wake_m), offline unit tests
"""Two config switches, each defaulting to the current behaviour, tested offline with no page and nothing billed:

1. Arm the manoeuvre (``src/cardrive/policies.py`` ``ScriptedDriver``, ``config/world.yaml`` ``call.arm_window_m``):
 a turn or an exit the assistant says is held (armed) and executed at the manoeuvre point when the car reaches it,
 within ``arm_window_m`` of the junction's line, so a correct instruction given before the point still lands. One
 never given, or given after the point is passed, still misses. 0 (the default) is the current behaviour: the
 command is issued as soon as it is heard and the turn window alone decides.

2. The staged approach wake (``src/cardrive/episode.py`` ``ApproachWake``, ``config/world.yaml``
 ``call.approach_wake_m``): near a decision point the assistant is woken at staged distances rather than on the fixed
 fast cadence of one wake per approach tick. ``[]`` (the default) wakes every tick, the current behaviour.

The driver is driven turn by turn with hand-made observations (the stand-in pattern of ``test_voice_wakes.py``); the
``ApproachWake`` class is exercised directly, like ``HighwayStages`` in ``test_highway_alerts.py``.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive.episode import ApproachWake  # noqa: E402
from californiaworld.cardrive.policies import ScriptedDriver  # noqa: E402

CALL = yaml.safe_load((ROOT / "config/world.yaml").read_text())["call"]


# ---- the world's defaults are the current behaviour --------------------------------------------------------------
def test_the_world_defaults_arm_early_turns_and_leave_the_approach_wake_off():
    # (arming on at 120 m, after NYC World's walks, so a live driver's early "turn left" is held and issued
    #  inside the turn window; the approach wake still empty, a wake every approach tick)
    assert CALL["arm_window_m"] == 120
    assert CALL["approach_wake_m"] == []


# ---- a driver driven turn by turn with hand-made observations ----------------------------------------------------
def _car(**kw):
    base = {"intent": None, "junctionsPassed": 0, "lane": 0, "lanes": 1, "waiting": "", "speedMph": 30, "toChoiceM": 200.0}
    return {**base, **kw}


def _step(driver, *, heard="", text="", car=None, last=None):
    return driver.decide({"turn": 0, "t": 0.0, "heard": heard, "text": text, "picture": b"",
                          "car": car if car is not None else _car(), "last": last, "dt": 2.0})


TURN_RIGHT = "At the next junction, turn right onto Mission Street."


def test_arm_off_is_the_current_behaviour_the_turn_is_issued_as_it_is_heard():
    d = ScriptedDriver("Golden Gate Park")  # arm_window_m defaults to 0
    _step(d)  # turn 0: the greeting
    # the turn is heard while the junction is far off (toChoiceM 200): with no arming it is issued at once
    out = _step(d, heard=TURN_RIGHT, car=_car(toChoiceM=200.0))
    assert out["command"] == "turn" and out["args"]["direction"] == "right"


def test_arm_holds_an_early_instruction_and_executes_it_at_the_point():
    d = ScriptedDriver("Golden Gate Park", arm_window_m=50.0)
    _step(d)  # the greeting
    # heard well before the point (toChoiceM 200, outside the 50 m arm window): held, no command yet
    out = _step(d, heard=TURN_RIGHT, car=_car(toChoiceM=200.0))
    assert out["command"] is None
    # the car rolls on, still no new words, still outside the window: still held
    out = _step(d, heard="", car=_car(toChoiceM=90.0))
    assert out["command"] is None
    # the car reaches the point (within 50 m): the armed turn executes
    out = _step(d, heard="", car=_car(toChoiceM=20.0))
    assert out["command"] == "turn" and out["args"]["direction"] == "right"


def test_arm_a_turn_never_given_misses():
    d = ScriptedDriver("Golden Gate Park", arm_window_m=50.0)
    _step(d)  # the greeting
    # the car comes right up to the junction and through it, never told to turn: no turn command, ever
    for m in (200.0, 90.0, 20.0, 0.0):
        out = _step(d, heard="", car=_car(toChoiceM=m))
        assert out["command"] is None


def test_arm_an_instruction_given_after_the_point_is_passed_misses():
    d = ScriptedDriver("Golden Gate Park", arm_window_m=50.0)
    _step(d)  # the greeting
    # heard before the point, held while far
    out = _step(d, heard=TURN_RIGHT, car=_car(toChoiceM=200.0, junctionsPassed=0))
    assert out["command"] is None
    # the car drives past the junction before it was ever in the arm window: the armed turn is dropped, a miss
    out = _step(d, heard="", car=_car(toChoiceM=300.0, junctionsPassed=1))
    assert out["command"] is None
    # and it is not issued at the next junction either
    out = _step(d, heard="", car=_car(toChoiceM=20.0, junctionsPassed=1))
    assert out["command"] is None


def test_arm_an_exit_is_armed_and_taken_at_the_ramp():
    d = ScriptedDriver("Oakland", arm_window_m=120.0)
    _step(d)  # the greeting
    out = _step(d, heard="At the next exit, take the exit.", car=_car(toChoiceM=400.0, lanes=4, lane=3))
    assert out["command"] is None  # held while the ramp is far
    out = _step(d, heard="", car=_car(toChoiceM=80.0, lanes=4, lane=3))
    assert out["command"] == "take_exit"


# ---- the staged approach wake ------------------------------------------------------------------------------------
KEY = ("turn right onto Mission Street", "L7")


def test_approach_wake_empty_is_a_wake_every_tick():
    aw = ApproachWake([])
    assert aw.staged is False
    # whatever the distance, every call wakes (the current fixed fast cadence)
    for inM in (95.0, 90.0, 60.0, 44.0, 20.0, 5.0):
        assert aw.wake(KEY, inM, 30.0) is True


def test_approach_wake_staged_fires_once_at_each_distance_and_at_the_window():
    aw = ApproachWake([90, 45, 20])
    assert aw.staged is True
    # the car comes up tick by tick; a wake only as it crosses a stage, or enters the window, each once
    fired = [inM for inM in (100.0, 95.0, 92.0, 90.0, 70.0, 46.0, 45.0, 30.0, 25.0, 20.0, 15.0, 8.0)
             if aw.wake(KEY, inM, 30.0)]
    # 90 crosses at 90; 45 at 45; the window (30) at 30; 20 at 20; nothing in between
    assert fired == [90.0, 45.0, 30.0, 20.0]


def test_approach_wake_a_distance_already_passed_still_fires_once_on_entry():
    aw = ApproachWake([90, 45, 20])
    # the manoeuvre becomes the next only once the car is already inside 60 m: the 90 stage, already behind, fires once
    assert aw.wake(KEY, 60.0, 30.0) is True
    assert aw.wake(KEY, 58.0, 30.0) is False  # nothing new until the next stage


def test_approach_wake_resets_for_a_new_manoeuvre():
    aw = ApproachWake([90, 45, 20])
    assert aw.wake(KEY, 40.0, 30.0) is True            # first stage seen for this manoeuvre (45 and the window)
    other = ("keep left for I-80", "L9")
    assert aw.wake(other, 88.0, 30.0) is True           # a different manoeuvre starts fresh
    assert aw.wake(other, 86.0, 30.0) is False


def test_approach_wake_no_distance_does_not_fire_when_staged():
    aw = ApproachWake([90, 45, 20])
    assert aw.wake(KEY, None, 30.0) is False


# ---- a held turn is issued on the link the navigation's turn is from ---------------------------------
def test_a_held_turn_goes_on_the_link_it_turns_from_whatever_the_metres():
    # (the free 1x voice drive after the lane fix: on Geary Street the navigation's left onto Stockton Street stood 13 m
    # past the stop line the car measures to, nav 20 m and car 7 m, so the held turn was never issued and was missed)
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    v.W, v.Ws = 30.0, 4.0
    nav = {"next": {"text": "turn left onto Stockton Street", "type": "left", "inM": 20, "from": 918, "link": 277}}
    assert v._armed_ready({"car": {"link": "L918", "toChoiceM": 7.0, "speedMph": 20}, "nav": nav}) is True
    # (outside the window it still waits: the window rule is unchanged)
    assert v._armed_ready({"car": {"link": "L918", "toChoiceM": 60.0, "speedMph": 20}, "nav": {**nav, "next": {**nav["next"], "inM": 73}}}) is False
    # (on another link, a street's change of name before the turn's junction, the metres must agree, as before)
    assert v._armed_ready({"car": {"link": "L917", "toChoiceM": 7.0, "speedMph": 20}, "nav": nav}) is False


# ---- the fake Live wire's guide tells the driver he has arrived --------------------------------------
def test_the_scripted_guide_answers_an_arrival_update_with_the_arrival():
    # (it said "Okay, carry on." and the scripted driver, who parks only on hearing "arrived", drove past the corner)
    from californiaworld.cardrive.fake_wire import ScriptedGuide
    g = ScriptedGuide(["Okay."])
    said = g.update_reply("Navigation update from the car (not the driver speaking). The car has arrived at Market Street and Stockton Street.")
    assert "arrived" in said and "park" in said
    assert g.update_reply("Navigation update. Next: turn left onto Geary Street in 35 m.") == "In 35 metres, at the next junction, turn left onto Geary Street."


# ---- row 0.13: the driver's lane change toward the next turn is kept until the car is in that lane ---------
def test_a_lane_change_toward_the_next_turn_is_kept_until_the_car_is_in_its_lane():
    # (paid voice_canary_20261101_3: Luna asked change_lane left five times in 15 s, then stopped; one lane of two crossed)
    from californiaworld.cardrive.voice import VoiceDrive

    class Page:
        def __init__(self):
            self.asked = []

        def act(self, *a):
            self.asked.append(a)
            return {"ok": True}

    v = object.__new__(VoiceDrive)
    v._armed, v._lane_want, v._lane_asked, v.lane_log, v._world_s, v.page = None, None, None, [], 0.0, Page()
    nav = {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 169},
           "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 205}}
    st = {"car": {"lane": 1, "lanes": 4, "intent": None}, "nav": nav}
    v._want_lane("left", st)
    assert v._lane_want and v._lane_want["side"] == "left"
    v._lane_assist(st)                              # (no turn asked for, yet the car keeps after the lane)
    assert v.page.asked[-1] == ("car", "command", "change_lane", {"direction": "left"})
    v._world_s = 2.5
    v._lane_assist({"car": {"lane": 2, "lanes": 4, "intent": None}, "nav": nav})
    assert len(v.page.asked) == 2                   # (one lane over, still short: asked again)
    v._lane_assist({"car": {"lane": 3, "lanes": 4, "intent": None}, "nav": nav})
    assert v._lane_want is None and len(v.page.asked) == 2   # (in the turn's lane: met, no more asking)
    # (away from the turn's side, or once the turn is no longer the next one, it stays a single change)
    v._want_lane("right", st)
    assert v._lane_want is None
    v._want_lane("left", st)
    v._lane_assist({"car": {"lane": 1, "lanes": 4, "intent": None},
                    "nav": {"next": {"text": "turn left onto Sutter Street", "type": "left", "inM": 190}}})
    assert v._lane_want is None


def test_in_the_turns_lane_the_turn_is_called_from_the_arm_window():
    # (row 0.7: Kearny Street's 36 m before Geary Street; called at twice the turn window, the car was past first)
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    v.W, v.Ws, v.arm_m, v.buttons = 30.0, 4.0, 120.0, 1
    nav = {"next": {"text": "turn left onto Geary Street", "type": "left", "inM": 100}}
    assert v._approach_stage({"car": {"lane": 3, "lanes": 4, "speedMph": 22}, "nav": nav}) == 3   # (in its lane: the early call)
    near = {"next": {**nav["next"], "inM": 40}}
    assert v._approach_stage({"car": {"lane": 3, "lanes": 4, "speedMph": 22}, "nav": near}) == 2  # (and the near call after it)
    assert v._approach_stage({"car": {"lane": 0, "lanes": 1, "speedMph": 22}, "nav": nav}) == 0   # (one lane: as before)
    v.arm_m = 0.0
    assert v._approach_stage({"car": {"lane": 3, "lanes": 4, "speedMph": 22}, "nav": nav}) == 0   # (no arming: as before)


def test_the_lane_for_the_way_on_is_picked_by_the_arrows_on_the_lanes():
    # (the free lane probe: asked "left" up 3rd Street, the car took Mission Street's left-turn lane and left its route)
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    nav = {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 220},
           "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 256, "from": 694}}
    before = {"car": {"link": "L93", "lane": 1, "lanes": 6, "toChoiceM": 40.0,
                      "laneArrows": [["right", "straight"], ["straight"], ["straight"], ["straight"], ["straight"], ["left"]]}, "nav": nav}
    assert v._target_lane(before, "left") == 4          # (the leftmost lane that goes on, not Mission's left lane)
    assert v._lanes_to_cross(before, "left") == 3
    at = {"car": {"link": "L694", "lane": 1, "lanes": 4, "toChoiceM": 23.0,
                  "laneArrows": [["right"], ["straight"], ["left", "straight"], ["left"]]}, "nav": {"next": {**nav["afterNext"], "inM": 36}}}
    assert v._target_lane(at, "left") == 3              # (on the turn's own link: the lane that turns left)
    plain = {"car": {"link": "L91", "lane": 1, "lanes": 4, "laneArrows": None}, "nav": nav}
    assert v._target_lane(plain, "left") == 3           # (no arrows painted: the far lane, as before)


# ---- row 0.14: the route's next turn asked for early is held for its own junction ----------------------
def test_the_routes_next_turn_asked_early_is_held_for_its_own_junction_and_kept_through_others():
    import asyncio
    from californiaworld.cardrive.voice import VoiceDrive
    nav = {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 160},
           "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 196, "from": 694}}

    class Page:
        def __init__(self, st):
            self.st, self.cmds = st, []

        def act(self, layer, action, *a):
            if action == "state":
                return self.st
            self.cmds.append((action, *a))
            return {"ok": True}

    v = object.__new__(VoiceDrive)
    v.W, v.Ws, v.arm_m, v._armed, v._world_s, v.armed_log = 30.0, 4.0, 120.0, None, 10.0, []
    v.page = Page({"car": {"link": "L91", "toChoiceM": 25.0, "junctionsPassed": 3, "speedMph": 22}, "nav": nav})
    v.page_lock = asyncio.Lock()
    r = asyncio.run(v._hold_for_its_junction("turn", {"direction": "left", "onto": "Geary Street"}))
    assert r and r["armed"] and v._armed["turn"] == "turn left onto Geary Street"
    assert v.page.cmds == []                                  # (not taken at the junction 25 m ahead, which is not Geary's)
    # (a junction on the way passed: still held; Geary still the next turn)
    assert v._armed_gone({"junctionsPassed": 4}, nav) is False
    # (taken or re-routed: the navigation's next turn is another, the hold ends)
    assert v._armed_gone({"junctionsPassed": 5}, {"next": {"text": "turn left onto Stockton Street", "type": "left", "inM": 300}}) is True
    # (asked the other way: not this hold; for the turn 400 m out: held too, at any distance, since free e2e_vision1)
    v._armed = None
    assert asyncio.run(v._hold_for_its_junction("turn", {"direction": "right"})) is None
    v.page.st = {"car": {"link": "L95", "toChoiceM": 25.0}, "nav": {**nav, "afterNext": {**nav["afterNext"], "inM": 400}}}
    assert asyncio.run(v._hold_for_its_junction("turn", {"direction": "left"})) is not None
    # (at the turn's own link: the command runs as asked)
    v.page.st = {"car": {"link": "L694", "toChoiceM": 20.0}, "nav": {"next": {**nav["afterNext"], "inM": 33}}}
    assert asyncio.run(v._hold_for_its_junction("turn", {"direction": "left"})) is None


def test_the_voice_drivers_turn_tool_says_an_early_turn_is_held():
    # (paid voice_canary_20261101_5: told "turn left onto Geary Street in 250 metres", Luna waited, as its tool said)
    from californiaworld.cardrive.voice import held_turn_tools
    tools = [{"type": "function", "function": {"name": "turn", "description": "At the next junction that allows it: turn left. Say it once that junction is the next one.", "parameters": {}}},
             {"type": "function", "function": {"name": "drive", "description": "Drive.", "parameters": {}}}]
    out = held_turn_tools(tools)
    turn = out[0]["function"]["description"]
    assert "Say it once that junction is the next one" not in turn and "holds it and takes it at that junction" in turn
    assert out[1] == tools[1] and "Say it once" in tools[0]["function"]["description"]   # (the shared one untouched)


def test_one_go_straight_does_not_cancel_a_turn_he_asked_for_twice_does():
    # (paid drive 5's Luna said "go straight" to stay on Kearny Street; at Geary Street's junction one word would undo the left)
    import asyncio
    from californiaworld.cardrive.voice import VoiceDrive
    nt = {"text": "turn left onto Geary Street", "type": "left", "inM": 30, "from": 694}

    class Page:
        def act(self, layer, action, *a):
            return {"car": {"link": "L694", "toChoiceM": 20.0, "intent": "left"}, "nav": {"next": nt}}

    v = object.__new__(VoiceDrive)
    v.W, v.Ws, v.arm_m, v._armed, v._world_s, v.page, v.page_lock = 30.0, 4.0, 120.0, None, 10.0, Page(), asyncio.Lock()
    first = asyncio.run(v._hold_for_its_junction("turn", {"direction": "straight"}))
    assert first and first["ok"] is False and "as you asked" in first["note"] and "straight again" not in first["note"]
    assert asyncio.run(v._hold_for_its_junction("turn", {"direction": "straight"})) is None   # (said again: it stands)


def test_a_held_route_turn_is_not_sent_before_the_street_changes_name():
    # (free e2e_lunalike4: the left onto Geary Street, held, was sent 12 times on 3rd Street before Market Street, each
    #  refused and counted as asked outside the window; it goes once it is the navigation's next step)
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    v.W, v.Ws = 30.0, 4.0
    v._armed = {"command": "turn", "args": {"direction": "left"}, "turn": "turn left onto Geary Street", "passed": 0}
    before = {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 20},
              "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 25}}
    assert v._armed_ready({"car": {"link": "L90", "toChoiceM": 20.0, "speedMph": 15}, "nav": before}) is False
    after = {"next": {"text": "turn left onto Geary Street", "type": "left", "inM": 30, "from": 694}}
    assert v._armed_ready({"car": {"link": "L694", "toChoiceM": 17.0, "speedMph": 15}, "nav": after}) is True


def test_the_lane_assist_steps_back_out_of_a_lane_that_turns_off_before_the_turn():
    # (free e2e_lane18: moved left lane after lane, the car took Howard Street's left-turn lane on 3rd Street)
    from californiaworld.cardrive.voice import VoiceDrive

    class Page:
        def __init__(self):
            self.asked = []

        def act(self, *a):
            self.asked.append(a)
            return {"ok": True}

    v = object.__new__(VoiceDrive)
    v._armed, v._lane_asked, v.lane_log, v._world_s, v.page = None, None, [], 0.0, Page()
    nav = {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 400},
           "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 436, "from": 694}}
    st = {"car": {"link": "L96", "lane": 4, "lanes": 5, "intent": None, "toChoiceM": 60.0,
                  "laneArrows": [["straight"], ["straight"], ["straight"], ["left", "straight"], ["left"]]}, "nav": nav}
    v._lane_want = {"side": "left", "turn": "turn left onto Geary Street", "t": 0.0}
    v._lane_assist(st)
    assert v.page.asked[-1] == ("car", "command", "change_lane", {"direction": "right"})


def test_a_held_turn_is_not_sent_while_the_car_is_crossing_a_junction():
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    v.W, v.Ws, v._armed = 30.0, 4.0, {"turn": "turn left onto Geary Street"}
    nav = {"next": {"text": "turn left onto Geary Street", "type": "left", "inM": 30, "from": 694}}
    assert v._armed_ready({"car": {"link": "L694", "toChoiceM": 20.0, "inJunction": True, "speedMph": 15}, "nav": nav}) is False
    assert v._armed_ready({"car": {"link": "L694", "toChoiceM": 20.0, "inJunction": False, "speedMph": 15}, "nav": nav}) is True


def test_an_early_go_straight_does_not_replace_a_turn_held_for_the_route():
    # (free e2e_lunalike7, replayed: a refused early "go straight" was held in place of the left onto Geary Street)
    import asyncio
    from californiaworld.cardrive.voice import VoiceDrive

    class Page:
        def act(self, layer, action, *a):
            return {"car": {"link": "L90", "toChoiceM": 60.0, "junctionsPassed": 2}, "nav": {}}

    v = object.__new__(VoiceDrive)
    v.arm_m, v._world_s, v.page, v.page_lock = 120.0, 5.0, Page(), asyncio.Lock()
    held = {"command": "turn", "args": {"direction": "left"}, "turn": "turn left onto Geary Street", "passed": 2}
    v._armed = dict(held)
    refused = {"ok": False, "note": "there is no junction to turn at just here"}
    assert asyncio.run(v._arm_if_early("turn", {"direction": "straight"}, refused)) == refused
    assert v._armed == held


def test_a_turn_asked_far_out_is_held_even_when_the_next_choice_is_that_junction():
    # (free e2e_lunalike9: the metres to the next choice and to the turn agreed 196 m out; the left went unheld and was lost)
    import asyncio
    from californiaworld.cardrive.voice import VoiceDrive
    nav = {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 160},
           "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 196, "from": 694}}

    class Page:
        def act(self, layer, action, *a):
            return {"car": {"link": "L92", "toChoiceM": 192.0, "junctionsPassed": 1}, "nav": nav}

    v = object.__new__(VoiceDrive)
    v.arm_m, v._armed, v._world_s, v.page, v.page_lock = 120.0, None, 5.0, Page(), asyncio.Lock()
    r = asyncio.run(v._hold_for_its_junction("turn", {"direction": "left", "onto": "Geary Street"}))
    assert r and r["armed"] and v._armed["turn"] == "turn left onto Geary Street"


def test_a_lane_change_he_cannot_make_in_the_turns_lane_names_the_turn():
    # (row 0.19, paid vision 1: in the far-left lane, told the left onto Geary Street, Luna asked to change lane left)
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    nav = {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 180},
           "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 216, "from": 694}}
    st = {"car": {"link": "L90", "lane": 3, "lanes": 4, "laneArrows": None, "toChoiceM": 180.0}, "nav": nav}
    refused = {"ok": False, "note": "there is no lane to the left here"}
    out = v._in_the_turns_lane({"direction": "left"}, refused, st)
    assert out["ok"] is False and "you are in the lane for the next turn, turn left onto Geary Street in 216 m" in out["note"]
    assert "ask the car to turn left" in out["note"]
    # (the other way, a lane short of it, or a change that worked: the reply as it was)
    assert v._in_the_turns_lane({"direction": "right"}, {"ok": False, "note": "there is no lane to the right here"}, st)["note"] == "there is no lane to the right here"
    assert v._in_the_turns_lane({"direction": "left"}, refused, {**st, "car": {**st["car"], "lane": 2}}) == refused
    assert v._in_the_turns_lane({"direction": "left"}, {"ok": True, "note": "changing lane"}, st)["note"] == "changing lane"


def test_the_routes_turn_asked_far_out_is_held_but_another_street_named_goes_as_asked():
    # (free e2e_vision1: asked 599 m out, the left went to the car and was taken at Howard Street)
    import asyncio
    from californiaworld.cardrive.voice import VoiceDrive
    nav = {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 560},
           "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 599, "from": 694}}

    class Page:
        def act(self, layer, action, *a):
            return {"car": {"link": "L96", "toChoiceM": 25.0, "junctionsPassed": 1}, "nav": nav}

    v = object.__new__(VoiceDrive)
    v.arm_m, v._armed, v._world_s, v.page, v.page_lock = 120.0, None, 5.0, Page(), asyncio.Lock()
    r = asyncio.run(v._hold_for_its_junction("turn", {"direction": "left", "onto": "Geary Street"}))
    assert r and r["armed"] and v._armed["turn"] == "turn left onto Geary Street"
    v._armed = None
    assert asyncio.run(v._hold_for_its_junction("turn", {"direction": "left", "onto": "Howard Street"})) is None
    assert asyncio.run(v._hold_for_its_junction("turn", {"direction": "left"})) is not None   # (no street named: the route's)


def test_a_turn_onto_the_street_the_car_is_on_is_not_sent_unless_the_navigation_gives_it():
    """(row 0.21, free e2e_vislag_fix4: "turn left onto Geary Street" heard late and asked on Geary Street went to the car
 as a left at the next junction, where the route goes straight on)"""
    import asyncio
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    states = {"geary": {"car": {"street": "GEARY ST", "link": "L917"},
                        "nav": {"next": {"text": "turn left onto Stockton Street", "type": "left", "inM": 176}}},
              "stockton": {"car": {"street": "STOCKTON ST", "link": "L277"},
                           "nav": {"next": {"text": "turn left onto Stockton Street", "type": "left", "inM": 190}}}}
    cur = {"k": "geary"}

    async def act(*a):
        return states[cur["k"]]
    v._act = act
    r = asyncio.run(v._already_on("turn", {"direction": "left", "onto": "Geary Street"}))
    assert r["ok"] is False and "already" in r["note"] and "Stockton Street in 176 m" in r["note"]
    assert asyncio.run(v._already_on("turn", {"direction": "left", "onto": "Stockton Street"})) is None
    assert asyncio.run(v._already_on("turn", {"direction": "left"})) is None
    assert asyncio.run(v._already_on("turn", {"direction": "straight", "onto": "Geary Street"})) is None
    cur["k"] = "stockton"   # (the navigation's own turn onto the street the car is on goes as asked)
    assert asyncio.run(v._already_on("turn", {"direction": "left", "onto": "Stockton Street"})) is None


def test_a_straight_whose_junction_is_the_routes_turn_is_answered_once_with_the_turn():
    """(row 0.23, paid vision_canary_20261101_3: "go straight" on 3rd Street before Market Street, where 3rd Street has one
 way on, so the car's next choice was Geary Street's junction; taken there, the car went past the route's left)"""
    import asyncio
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    v.arm_m, v._armed = 250.0, None
    st = {"car": {"street": "03RD ST", "link": "L90", "choiceLink": "L694", "toChoiceM": 17.4, "intent": None},
          "nav": {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 16, "link": 694, "from": 90},
                  "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 53, "link": 917, "from": 694}}}

    async def act(*a):
        return st
    v._act = act
    r = asyncio.run(v._hold_for_its_junction("turn", {"direction": "straight"}))
    assert r["ok"] is False and "turn left onto Geary Street in 53 m" in r["note"] and "ask the car to turn left" in r["note"]
    assert asyncio.run(v._hold_for_its_junction("turn", {"direction": "straight"})) is None   # said again: as asked
    st["car"]["choiceLink"] = "L90"     # (a junction of its own before the turn: a straight there is not the turn's)
    v._straight_past = None
    assert asyncio.run(v._hold_for_its_junction("turn", {"direction": "straight"})) is None


def test_the_routes_next_turn_said_by_the_assistant_and_not_asked_is_asked_for_him_and_held():
    """(row 0.24, paid vision_canary_20261101_3: told the left onto Geary Street 222 m out, Luna asked for speed, and the
 left was never asked)"""
    import asyncio
    from californiaworld.cardrive.voice import VoiceDrive
    v = object.__new__(VoiceDrive)
    v.arm_m, v._armed, v.assisted, v._world_s = 250.0, None, [], 70.0
    sent = []
    st = {"car": {"street": "03RD ST", "link": "L92", "choiceLink": "L92", "toChoiceM": 60.0, "intent": None, "lane": 3, "lanes": 4},
          "nav": {"next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 186, "link": 694, "from": 90},
                  "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 222, "link": 917, "from": 694}}}

    async def act(*a):
        if a[:2] == ("car", "command"):
            sent.append(a[2:])
            return {"ok": False, "note": "nothing happens: there is no junction to turn at just here"}
        return st
    v._act = act
    r = asyncio.run(v._heard_turn("Turn left onto Geary Street in 222 metres.", {"command": "drive", "args": {"mph": 20}}))
    assert r and r.get("armed") and v._armed["turn"] == "turn left onto Geary Street" and sent == []   # (held, not sent)
    assert len(v.assisted) == 1 and v.assisted[0]["his_command"] == "drive"
    # (not again once held; not for another street, nor the other side, nor a turn he asked for himself)
    assert asyncio.run(v._heard_turn("Turn left onto Geary Street in 200 metres.", {"command": None})) is None
    v._armed = None
    assert asyncio.run(v._heard_turn("Turn left onto Post Street in 222 metres.", {"command": None})) is None
    assert asyncio.run(v._heard_turn("Turn right onto Geary Street in 222 metres.", {"command": None})) is None
    assert asyncio.run(v._heard_turn("Turn left onto Geary Street.", {"command": "turn", "args": {"direction": "left"}})) is None
    assert len(v.assisted) == 1
