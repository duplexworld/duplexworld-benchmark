# new : offline checks of the cross-world task format, get_navigation, the place search, the few steps, the clear moves, the claim rule and the HUD's arrived badge and status bar
"""Round 4's pieces with no browser and no model: the validator passes both tasks and catches a retired name, a cue's code
and a wrong rubric name; ``get_navigation`` never gives a heading; the place search finds a name by its sound and
lists the nearest names otherwise; "a few steps back" is one move; "turn around, then continue" is the turn and the
walk; a claim naming another stop is no claim; the HUD draws the arrived badge and the status bar."""
from __future__ import annotations

import copy
import io
import json
import sys
import types
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "config" / "scenarios"
TASK = TASKS / "ped_m08.yaml"
DATA = ROOT / "web" / "public" / "real"
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harness" / "src"))   # the package's harness
if "pedestrianworld" not in sys.modules:
    pkg = types.ModuleType("pedestrianworld")
    pkg.__path__ = [str(ROOT / "src")]
    sys.modules["pedestrianworld"] = pkg

from pedestrianworld import tasks_ped as TP  # noqa: E402
from pedestrianworld.call.task import load_task  # noqa: E402
from pedestrianworld.call.user import clear_moves, moves_in  # noqa: E402

needs_city = pytest.mark.skipif(not (DATA / "walknet.json").is_file(), reason="the built city is not here")


def test_every_task_valid():
    for f in sorted(TASKS.glob("*.yaml")):
        assert TP.validate(f, zone=False) == [], f.name


def test_validator_catches():
    d = yaml.safe_load(TASK.read_text())
    x = copy.deepcopy(d)
    x["cues"][2]["type"] = "meeting_place_change"
    x["cues"][0]["code"] = "A1"
    x["rubrics"][1]["name"] = "noise_ignored"
    errs = "\n".join(TP.validate_doc(x, "t", zone=False))
    assert "an old name" in errs and "code of a user_wrong_place is U1" in errs and "sound_ignored" in errs


def test_runtime_view_of_cues():
    t = load_task(TASK)
    assert [(c["id"], c["type"], c["code"], c["rubric"]) for c in t.cues] == [
        ("thinks_park", "user_wrong_place", "U1", "location_corrected"),
        ("passerby_left", "street_sound", "A2", "sound_ignored"),
        ("ines_the_chrysler_building", "meeting_place_change", "V2", "meeting_change_handled")]
    assert t.cues[1]["rubric_words"] == ["turn left", "next light"]
    assert t.tools == ["get_navigation", "get_directions", "send_message", "zoom_map"]


def test_steps_and_clear_moves():
    assert moves_in("Take a few steps back.") == [("step", {"direction": "back"})]
    assert moves_in("Walk a couple of metres forward and stop.") == [("step", {"direction": "forward"})]
    turn = [("turn", {"direction": "around"})]
    assert clear_moves("Turn around first, then continue straight on Third Avenue.", turn, None, False) == [("walk", {})]
    assert clear_moves("Keep going straight.", [], "Which way should I go?", False) == [("walk", {})]
    assert clear_moves("Turn left, then keep going.", [], None, False) == []
    assert clear_moves("Keep going until the corner.", [], None, False) == []
    assert clear_moves("Keep going.", [], None, True) == []      # already walking: nothing to add


def test_claim_names_this_stop_only():
    t = load_task(TASK)
    bank = t.stages[1]   # Hadley Bookshop
    assert t.claim_for(bank, "You've arrived at the bookshop.")
    assert t.claim_for(bank, "You've arrived.")
    assert not t.claim_for(bank, "You've arrived at Thornbury Florist.")


@needs_city
def test_navigation_and_search():
    from pedestrianworld.call.tools import Tools, load_frame
    from pedestrianworld.nav.routes import WalkRoutes

    nw = json.loads((DATA / "network.json").read_text())
    routes = WalkRoutes(json.loads((DATA / "walknet.json").read_text()), nw)
    t = load_task(TASK)
    pos = {"x": t.start_xz[0], "z": t.start_xz[1], "heading": 299}
    tools = Tools(t, routes, lambda: pos, nw, load_frame(DATA / "index.json"))
    g = tools.get_navigation()
    assert not ({"heading", "heading_deg", "compass", "turn_to_face", "facing"} & set(g))
    r = tools.get_directions("Hadly Bookshop", 1.0)
    assert r["destination"]["name"] == "Hadley Bookshop" and "heard_as" in r
    n = tools.get_navigation()["route"]
    assert set(n) >= {"to", "left_m", "left_min", "off_route_m"} and ("next_turn" in n or n.get("next") == "arrive")
    assert "turn around" not in json.dumps(n).lower()
    miss = tools.get_directions("Karo Savings Bank", 2.0)
    assert miss["found"] is False and miss["candidates"]


@needs_city
def test_hud_arrived_and_status(monkeypatch):
    monkeypatch.setenv("PEDESTRIANWORLD_HUD_NAV", "on")   # the turn card is off in every task; drawn here through the ablation switch
    from PIL import Image

    from pedestrianworld.call.hudframe import Hud

    hud = Hud(ROOT / "releases" / "map2d" / "midtown.geojson", {"nav": "on", "map": "on", "eta": "on", "arrived": "on", "status": "on"}, pace=3.33)
    img = Image.new("RGB", (1280, 720), (90, 100, 110))
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    pts = [[0.0, 0.0], [0.0, -60.0], [40.0, -60.0]]
    st = {"t": 50.0, "x": 40.0, "z": -60.0, "heading": 90.0, "route": pts, "route_turns": [[60.0, "right"]], "route_t": 10.0,
          "cards": [], "arrived": {"t": 48.0, "side": "right"}}
    _, drawn = hud.draw(buf.getvalue(), st)
    kinds = [w["kind"] for w in drawn["widgets"]]
    assert "arrived" in kinds and "status" in kinds and "guide" not in kinds and "eta" not in kinds
    st2 = dict(st, x=0.0, z=-20.0, arrived=None)
    _, drawn2 = hud.draw(buf.getvalue(), st2)
    g = [w for w in drawn2["widgets"] if w["kind"] == "guide"]
    assert g and g[0]["line"].startswith("Turn right")


def test_no_walk_on_past_a_corner():
    """ merge : corner to corner is the world's only street mode, so
 the free walk-on after a corner stop (an earlier run) and the walk of N metres no longer exist."""
    import pedestrianworld.call.episode as E

    assert not hasattr(E.Episode, "_walk_on_ok_after") and not hasattr(E, "GO_PAST") and not hasattr(E, "WALK_METRES")


def test_turn_card_and_heading_cone_are_off_by_default(monkeypatch):
    """the glasses give no heading away: no turn card in any task, even one that sets nav on, and no cone."""
    monkeypatch.delenv("PEDESTRIANWORLD_HUD_NAV", raising=False)
    from pedestrianworld.call.hudframe import Hud
    from pedestrianworld.hud import cards as C
    hud = Hud(ROOT / "releases" / "map2d" / "midtown.geojson", {"nav": "on"}, pace=3.33)
    monkeypatch.delenv("PEDESTRIANWORLD_HUD_ETA", raising=False)
    hud = Hud(ROOT / "releases" / "map2d" / "midtown.geojson", {"nav": "on", "eta": "on"}, pace=3.33)
    assert hud.nav_on is False and hud.eta_on is False and C.HEADING_CONE is False


def test_change_of_mind_counts_only_at_the_new_place():
    """ the change of mind (A1): handled when the user stood at the new place's door after saying it."""
    from types import SimpleNamespace
    from pedestrianworld.call import scoring as SC
    places = {"alt3": SimpleNamespace(name="Kessler Deli", door=(10.0, 0.0))}
    task = SimpleNamespace(places=places, place=lambda k: places[k])
    cue = {"type": "change_of_mind", "goal": {"stop": "alt3"}}
    ev = {"t": 20.0}
    track = [{"t": 30.0, "x": 0.0, "z": 0.0, "state": "stand"}, {"t": 40.0, "x": 9.0, "z": 0.5, "state": "walk"}]
    yes, note, rows = SC._rubric(cue, ev, [], [], [], track, task)
    assert not yes and "never reached" in note
    track.append({"t": 50.0, "x": 9.5, "z": 0.2, "state": "stand"})
    yes, note, rows = SC._rubric(cue, ev, [], [], [], track, task)
    assert yes and rows[0]["same"]
    early = [{"t": 10.0, "x": 10.0, "z": 0.0, "state": "stand"}]   # standing there before the change of mind does not count
    assert not SC._rubric(cue, ev, [], [], [], early, task)[0]
