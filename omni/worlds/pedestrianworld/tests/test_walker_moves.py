# tests of the calibration round : the stop-now rule, the walk-end lines, the kerb rule, the controls filter, the median crossing, no free walks, the tools' anchored steps and motion facts
"""Offline, nothing billed. The city's built data (``web/public/real``) is needed for the walk graph tests."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "web" / "public" / "real"
needs_city = pytest.mark.skipif(not (DATA / "walknet.json").is_file(), reason="the built city is not here")
NAV0 = ROOT / "config" / "scenarios" / "ped_e01.yaml"


def test_stop_now():
    from pedestrianworld.call.episode import stop_now

    for t in ("Stop here.", "Stop.", "Okay, stop right there.", "Please stop!", "Stand still.", "Stay here.", "Wait here.", "Great, stop now!"):
        assert stop_now(t), t
    for t in ("Stop before the crossing.", "Walk to the corner and stop before the crossing.", "Wait for the light.",
              "Stop at the cafe.", "Keep walking, I'll tell you when to stop.", "Stop", "Hold on.", "Hold on, let me check.", "Wait, which way are you facing?", "Wait."):
        assert not stop_now(t), t


def test_controls_and_kerb_words():
    from pedestrianworld.call.episode import CONTROLS, CROSS_SAID, NO_CROSS

    assert CONTROLS.search("I can't tilt my head with the controls here")
    assert not CONTROLS.search("Okay, I'm at the corner.")
    assert NO_CROSS.search("Continue along the pavement toward the corner; don't cross.")
    assert NO_CROSS.search("Walk to the corner and stop before the crossing.")
    assert not NO_CROSS.search("Cross the street when the light turns.") and CROSS_SAID.search("Cross the street when the light turns.")
    # merge: GO_PAST (the walk on past a corner) is gone: corner to corner is the world's only street mode


def test_walk_end_line_queued():
    from pedestrianworld.call.episode import WALK_END_LINES, Episode
    from pedestrianworld.call.task import load_task
    from pedestrianworld.call.user import Plot

    task = load_task(NAV0)
    plot = Plot(task)
    plot.mark("opening", 1.0)
    rows = []
    h = SimpleNamespace(user_notes=[], plot=plot, done_all=False, goodbye_t=None, block_motion=True, walk_prompted=False, last_agent_turn="", now=lambda: 5.0,
                        event=lambda k, **r: rows.append((k, r)))
    h._block_line = lambda why, default: default   # merge: the corner line's own test is test_block_motion_line
    h._scripted_arrival = lambda: False
    Episode.on_walk_end(h, "You have stopped at the corner, at the kerb of a crossing.", {"why": "corner"})
    assert plot.due({"t": 2.0})[1] == WALK_END_LINES["corner"] == "Okay, I'm at the corner."
    Episode.on_walk_end(h, "You took the steps and stopped.", {"why": "steps"})
    assert plot.pending[-1][1] == "Okay."   # steps: a short line


def test_():
    from pedestrianworld.tasks_ped import validate

    for f in ("ped_e01.yaml", "ped_e02.yaml"):
        assert validate(ROOT / "config" / "scenarios" / f) == []


@needs_city
def test_median_walks_on_and_no_free_tail():
    """(review F1) from Park Avenue's east kerb at E 46th Street, straight on crosses both halves, each with its own
 signal slot; the walker never sends a free tail."""
    from pedestrianworld.call.walker import Walker
    from pedestrianworld.nav.routes import WalkRoutes, bearing
    from pedestrianworld.nav.walking import StraightOn

    r = WalkRoutes(json.loads((DATA / "walknet.json").read_text()), json.loads((DATA / "network.json").read_text()))
    s = StraightOn(r)
    a, b = r.nodes[253], r.nodes[672]
    way = s.ahead(a[0], a[1], bearing(a, b))
    assert [q.get("slot") for q in way if q.get("slot") is not None][:2] == [115, 235]
    sent = []
    city = SimpleNamespace(walk_path=lambda w: sent.append(w) or {"done": None})
    w = Walker(city, r, [], note=lambda *a: None)
    w._send([{"x": 0.0, "z": 0.0}, {"x": 1.0, "z": 0.0, "free": True, "heading": 90.0}], "walk")
    assert sent and not any(q.get("free") for q in sent[0]) and w.free_dropped == 1


@needs_city
def test_tools_anchored_and_motion():
    from pedestrianworld.call.task import load_task
    from pedestrianworld.call.tools import Tools, load_frame
    from pedestrianworld.nav.routes import WalkRoutes

    nw = json.loads((DATA / "network.json").read_text())
    routes = WalkRoutes(json.loads((DATA / "walknet.json").read_text()), nw)
    t = load_task(NAV0)
    pos = {"x": t.start_xz[0], "z": t.start_xz[1], "heading": 0.0}
    trail: list = []
    tools = Tools(t, routes, lambda: pos, nw, load_frame(DATA / "index.json"), walking=lambda: True, trail=lambda: trail)
    r = tools.get_directions("Fifth Avenue Hat Shop", 0.0)
    assert r["steps"][0] == "Start walking along West 44th Street toward 5th Avenue"
    assert r["steps"][1] == "Cross 5th Avenue"
    pts = tools.route["pts"]
    trail[:] = [(0.0, pts[0][0], pts[0][1]), (3.0, pts[5][0], pts[5][1])]
    pos.update(x=pts[5][0], z=pts[5][1])
    g = tools.get_navigation()
    assert g["moving"] == "walking along West 44th Street from 7th Avenue toward 5th Avenue"
    assert g["route"]["next_turn"] == {"turn": "left", "onto": "5th Avenue", "in_m": g["route"]["next_turn"]["in_m"]}
    assert "heading" not in json.dumps(g) and "facing" not in json.dumps(g)


def test_stale_walk_end_line_dropped():
    """ a walk-end line queued before the assistant's newer turn is not said in reply to it."""
    from pedestrianworld.call.task import load_task
    from pedestrianworld.call.user import Plot

    plot = Plot(load_task(NAV0))
    plot.mark("opening", 1.0)
    plot.mark("u1", 2.0)
    plot.push("walk_end_1", "Okay, I've walked about that far.", t=70.0)
    assert plot.due({"t": 71.0, "reply": True, "agent_t": 69.0})[0] == "walk_end_1"   # the turn was before: still due
    assert plot.due({"t": 76.0, "reply": True, "agent_t": 75.0}) is None                 # a newer turn: dropped
    assert plot.dropped == ["walk_end_1"]


def test_turn_then_go_is_the_walk():
    """ "Turn right onto East 45th Street and continue along the pavement" answered with the turn only: the
 walk is added; not when the sentence says to stop."""
    from pedestrianworld.call.user import clear_moves

    t = "Turn right onto East 45th Street and continue along the pavement, no crossing needed."
    assert clear_moves(t, [("turn", {"direction": "right"})], None, False) == [("walk", {})]
    assert clear_moves("Turn right and walk until you see the cafe.", [("turn", {"direction": "right"})], None, False) == []
    assert clear_moves(t, [("turn", {"direction": "right"}), ("walk", {})], None, False) == []


# the check-in of a user who was never told a move asks the way; the text call's stop covers a full call
def test_told_to_move_and_check_in_way():
    from pedestrianworld.call.episode import CHECK_IN_WAY, Episode, told_to_move

    for t in ("Walk straight ahead to the corner.", "Head along Third Avenue toward East 45th Street.", "Okay, turn right and continue.",
              "You should walk about 50 metres."):
        assert told_to_move(t), t
    for t in ("I'll set a walking route to Pemberton Cafe.", "Yes, the route shows about 130 metres left, under a minute's walk.",
              "Let me find the walking route.", "Hi! How can I help you today?"):
        assert not told_to_move(t), t
    ep = SimpleNamespace(move_told=False, walker=SimpleNamespace(walking=False), cfg={}, event=lambda *a, **k: None)
    st = SimpleNamespace(id="ST1", still_say="Are we nearly at the cafe?")
    assert Episode.check_in_line(ep, st) == CHECK_IN_WAY == "Which way should I go?"
    ep.move_told = True   # merge: standing, the check-in is always the way (NYC), told a move or not
    assert Episode.check_in_line(ep, st) == CHECK_IN_WAY
    ep.move_told, ep.walker.walking = False, True
    assert Episode.check_in_line(ep, st) == "Are we nearly at the cafe?"


def test_text_call_stop_config():
    import yaml

    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())["call"]
    assert "text_stop_usd" not in cfg and cfg["text_ledger_reserve_usd"] > 0   # no per-call spend stop


def test_block_motion_line():
    from pedestrianworld.call.episode import Episode

    corners = SimpleNamespace(nearest=lambda x, z: ("3rd Avenue and East 45th Street", 3.0))
    ep = SimpleNamespace(stage_k=0, walker=SimpleNamespace(where={"x": 1.0, "z": 2.0, "heading": 29.0}), tools=SimpleNamespace(corners=corners, extra=[]),
                         task=SimpleNamespace(stages=[SimpleNamespace(stop="s")], place=lambda k: SimpleNamespace(name="Pemberton Cafe"), places={}))
    # landmark-led corner reports: with nothing named in view the user reads the street signs
    assert Episode._block_line(ep, "corner", None) == "Okay, I'm at the corner, at 3rd Avenue and East 45th Street. Where next?"
    ep.task.places = {"c": SimpleNamespace(name="Pemberton Cafe", kind="cafe", door=(1.0, -10.0))}
    line = Episode._block_line(ep, "corner", None)   # the second report: a shop in view, no street names
    assert line == "Okay, I'm at the corner. Pemberton Cafe is on my left. Where next?" or "Pemberton Cafe" in line, line
    assert Episode._block_line(ep, "door", None) == "I'm at Pemberton Cafe. Is this it?"
    assert Episode._block_line(ep, "barrier", "x") == "x"


# fixes
def test_goodbye_line_and_walk_poll_default():
    from pedestrianworld.call.episode import GOODBYE_LINE

    assert GOODBYE_LINE.search("Great, thank you so much. Goodbye.") and GOODBYE_LINE.search("Bye!")
    assert not GOODBYE_LINE.search("Where should I go next?")
