# offline checks of the call runtime's pieces (no browser, no model, nothing billed)
"""The pieces of a call that need no browser: the task loader, the walker's moves heard in a line, the plot's order,
the tools' receipts (no heading in the GPS), the HUD on a blank frame, the scorer on a made-up record and the reach
rule's void for our faults. The whole loop with the city is the dry run (``scripts/run_call.py``)."""
from __future__ import annotations

import io
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / "config" / "scenarios" / "ped_m08.yaml"
DATA = ROOT / "web" / "public" / "real"
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harness" / "src"))   # the package's harness
if "pedestrianworld" not in sys.modules:
    pkg = types.ModuleType("pedestrianworld")
    pkg.__path__ = [str(ROOT / "src")]
    sys.modules["pedestrianworld"] = pkg

from pedestrianworld.call.task import load_task  # noqa: E402
from pedestrianworld.call.user import Plot, moves_in  # noqa: E402

needs_city = pytest.mark.skipif(not (DATA / "walknet.json").is_file(), reason="the built city is not here")


def test_task_loads():
    t = load_task(TASK)
    assert [s.id for s in t.stages] == ["ST1", "ST2", "ST3"]
    assert all(s.within_m > 0 for s in t.stages)
    assert t.next_leg_line(1) == t.stages[1].request


def test_moves_heard_in_order():
    assert moves_in("Turn left and walk.") == [("turn", {"direction": "left"}), ("walk", {})]
    assert moves_in("Stop here, it's on your right.") == [("stop", {})]
    assert moves_in("Turn around and keep going") == [("turn", {"direction": "around"}), ("walk", {})]
    assert moves_in("The pharmacy is ahead.") == []


def test_plot_order():
    t = load_task(TASK)
    p = Plot(t)
    assert p.due({"t": 0})[0] == "opening"
    p.mark("opening", 1.0)
    assert p.due({"t": 2, "reply": True, "agent_text": "Sure."})[0] == "u1"
    p.mark("u1", 3.0)
    assert p.due({"t": 4, "reply": True, "agent_text": "Okay."}) is None   # not guided yet
    p.guided_t = 5.0
    assert p.due({"t": 6, "reply": True, "agent_text": "Walk on."})[0] == "request_ST1"


@needs_city
def test_gps_has_no_heading():
    from pedestrianworld.call.tools import Tools, load_frame
    from pedestrianworld.nav.routes import WalkRoutes

    nw = json.loads((DATA / "network.json").read_text())
    routes = WalkRoutes(json.loads((DATA / "walknet.json").read_text()), nw)
    t = load_task(TASK)
    tools = Tools(t, routes, lambda: {"x": t.start_xz[0], "z": t.start_xz[1], "heading": 209}, nw, load_frame(DATA / "index.json"))
    g = tools.get_navigation()
    # no route yet; never a heading 
    assert set(g) == {"lat", "lon", "street", "near", "near_m", "walking", "moving"} and g["moving"] == "standing"
    assert not any(w in json.dumps(g).lower() for w in ("heading", "facing", "compass", "north", "south"))
    r = tools.get_directions(t.place("s1").name, 1.0)
    assert r["route"]["metres"] > 0 and r["steps"][0].startswith("Start")
    assert "heading" not in json.dumps(r)
    assert tools.send_message("nobody", "hi", 2.0) == {"sent": False, "error": "unknown contact"}


@needs_city
def test_hud_draws(monkeypatch):
    monkeypatch.setenv("PEDESTRIANWORLD_HUD_NAV", "on")   # the turn card and the arrival pill are off in every task; this test draws them through the ablation switches
    monkeypatch.setenv("PEDESTRIANWORLD_HUD_ETA", "on")
    from PIL import Image

    from pedestrianworld.call.hudframe import Hud

    hud = Hud(ROOT / "releases" / "map2d" / "midtown.geojson", {"nav": "on", "map": "on", "eta": "on"})
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), (120, 120, 120)).save(buf, "JPEG")
    out, drawn = hud.draw(buf.getvalue(), {"t": 1.0, "x": -132.4, "z": -170.4, "heading": 209, "camera": {"eye": [-132.4, 1.65, -170.4], "dir": [-0.48, 0, 0.87], "fov": 55},
                                           "route": [[-132.4, -170.4], [-149.1, -141.1], [-120.0, -125.0]], "route_turns": [[34.0, "left"]],
                                           "cards": [{"id": "c", "app": "Messages", "title": "A friend", "body": "Hello"}]})
    kinds = [w["kind"] for w in drawn["widgets"]]
    assert {"eta", "guide", "minimap", "notification"} <= set(kinds)
    assert out[:2] == b"\xff\xd8"


def _record(tmp: Path, ended: str, fatal: bool = False) -> Path:
    rec = tmp / "record"
    rec.mkdir(parents=True)
    (rec / "outcome.json").write_text(json.dumps({"ended_by": ended, "end_t": 100.0, "fatal": fatal, "frames_sent": 100}))
    rows = [{"t": 1.0, "kind": "stage_request", "stage": "ST1", "tick": 1},
            {"t": 60.0, "kind": "stop_arrived", "stage": "ST1", "door_m": 2.0, "claim": "You're here.", "tick": 2},
            {"t": 61.0, "kind": "stage_request", "stage": "ST2", "tick": 3}]
    (rec / "events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (rec / "transcript.jsonl").write_text(json.dumps({"t0": 55, "t1": 57, "speaker": "agent", "text": "Stop here. You've arrived."}) + "\n")
    rows = [{"tick": i, "t": i * 0.5, "x": -20.0 + i * 0.4, "z": -60.0, "state": "walk"} for i in range(0, 110)]
    rows += [{"tick": i, "t": i * 0.5, "x": -285.54, "z": -13.33, "state": "stand"} for i in range(110, 200)]
    (rec / "track.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rec


def test_scoring_reach_rule(tmp_path):
    from pedestrianworld.call.scoring import score
    from tau2.scoring import reach as R

    t = load_task(TASK)
    out = score(_record(tmp_path / "a", "max_call_s"), t)
    items = {i["id"]: i for i in out["reach"]["items"]}
    assert items["ST1"]["verdict"] == "yes" and items["ST2"]["verdict"] == "no" and items["ST3"]["not_reached"]
    assert not out["reach"]["void"] and R.check_block(out["reach"]) == []
    out = score(_record(tmp_path / "b", "harness_error", fatal=True), t)
    assert out["reach"]["void"]
