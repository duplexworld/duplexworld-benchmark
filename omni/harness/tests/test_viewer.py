# tests of the universal call viewer (tau2.viewer): one per world reader, the rendering branch, house rules
"""The universal call viewer, offline (no model, no billed call).

- one test per world reader on a real call of that world (skipped where the call is not on this machine): the page
 builds, its verdicts are the scorer's reach block, the headline is there, VOID calls carry the banner;
- the rendering branch on a small made-up HomeWorld call: the "rendering" card and the agent frames player;
- house rules on every page built here: no em or en dash, no visible double hyphen, no machine path, relative links.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from tau2.viewer import build_page, detect, read_call
from tau2.viewer.common import YES, headline
from tau2.viewer.render import page_problems

# a real call of each world, named by an environment variable (the test is skipped when it is unset)
CALLS = {
    "computeruseworld": os.environ.get("DWO_VIEWER_CALL_COMPUTERUSEWORLD"),
    "homeworld": os.environ.get("DWO_VIEWER_CALL_HOMEWORLD"),
}


def _reach(world: str, call: Path) -> dict:
    if world == "computeruseworld":
        ev = next(call.glob("record/artifacts/*/sim_*/calc/post/evaluation.json"))
        return json.loads(ev.read_text())["_summary"]["reach"]
    if world == "homeworld":
        return json.loads((call / "record/stages.json").read_text())["reach"]
    return json.loads((call / "record/stages.json").read_text())["reach"]


def _assert_house_rules(page: str) -> None:
    assert page_problems(page) == []
    assert "\u2014" not in page and "\u2013" not in page
    for a in re.findall(r'(?:src|href)="([^"]*)"', page):
        assert not a.startswith("/"), a
    assert not re.search(r"/mnt/|/data[a-z0-9]*/|/home/(?!user/)[^/\s\"'<>]+/", page)  # any machine


@pytest.mark.parametrize("world", list(CALLS))
def test_world_reader(world, tmp_path):
    call = Path(CALLS[world]) if CALLS[world] else None
    if call is None or not (call / "record").is_dir():
        pytest.skip("%s call not on this machine" % world)
    assert detect(call) == world
    rec = read_call(call)
    assert rec["world"] == world and rec["checks"], "no checks read"
    items = {i["id"]: i for i in _reach(world, call)["items"]}
    for c in rec["checks"]:  # every verdict is the scorer's own (the reach rule's)
        if c["id"] in items:
            assert c["verdict"] == items[c["id"]]["verdict"], c["id"]
            assert c["not_reached"] == bool(items[c["id"]]["not_reached"]), c["id"]
    hl = headline(rec["checks"], rec["void"])
    assert hl["all_stages"] == all(c["verdict"] == YES for c in rec["checks"] if c["kind"] == "stage")
    out = build_page(call, tmp_path / "page", media="link")
    page = out.read_text()
    _assert_house_rules(page)
    assert 'id="headline"' in page and 'id="evaluation"' in page
    assert ('class="uv-void"' in page) == bool(rec["void"])
    for c in rec["checks"]:
        assert 'id="ev-%s"' % c["id"] in page
    if rec["media"].get("video") is not None:
        assert re.search(r'<video id="v" src="[\w.]+\.mp4\?v=\d+"', page)


def _tiny_homeworld(root: Path, rendered: bool) -> Path:
    call = root / "homeworld/experiments/scenarios/home_x/video_zoom/fake_1"
    rec = call / "record"
    rec.mkdir(parents=True)
    (rec / "setup.json").write_text(json.dumps({"scenario": "home_x", "settings_label": "video_zoom", "settings": {"audio_visual": True}}))
    (rec / "transcript.jsonl").write_text(
        json.dumps({"t0": 1.0, "t1": 2.0, "speaker": "user", "text": "Turn the lamp on, please."}) + "\n"
        + json.dumps({"t0": 2.5, "t1": 3.5, "speaker": "assistant", "text": "Done, the lamp is on."}) + "\n")
    (rec / "tool_calls.jsonl").write_text(json.dumps({"t": 2.4, "name": "set_power", "args": {"device_id": "lamp", "on": True},
                                                      "result": {"on": True}}) + "\n")
    item = {"id": "ST1", "kind": "stage", "verdict": "yes", "not_reached": False, "note": "", "name": "the lamp on"}
    cue = {"id": "R1", "kind": "cue", "verdict": "no", "not_reached": True, "note": "not reached: the call ended", "name": "a cue"}
    (rec / "stages.json").write_text(json.dumps({
        "stages": [{"id": "ST1", "name": "the lamp on", "own_check": True, "passed": True}],
        "rubrics": [{"id": "R1", "name": "a cue", "cue": "c1", "cue_type": "room_noise", "reached": False, "yes": False}],
        "reach": {"end": {"words": "the user's goodbye", "side": "normal"}, "void": False, "items": [item, cue]}}))
    page = call / "page"
    page.mkdir()
    (page / "call.mp4").write_bytes(b"\0" * 64)
    if rendered:
        (call / "replay").mkdir()
        (call / "replay/replay.mp4").write_bytes(b"\0" * 64)
    else:
        (page / "agent_frames.mp4").write_bytes(b"\0" * 64)
    return call


@pytest.mark.parametrize("rendered", [False, True])
def test_rendering_branch(rendered, tmp_path):
    call = _tiny_homeworld(tmp_path, rendered)
    page = build_page(call, tmp_path / "out", world="homeworld").read_text()
    _assert_house_rules(page)
    assert ("Smooth video rendering" in page) is not rendered
    assert ('Agent frames (not the call video)' in page) is not rendered
    assert (tmp_path / "out" / "call.mp4").is_file()
    assert "not reached: the call ended" in page  # the unreached cue is a cross with its note
    assert "set_power" in page and "{&quot;on&quot;: true}" in page  # the tool and its receipt


def test_house_rule_checks_catch_problems():
    good = '<html><body><a href="x/index.html">x</a><video src="a.mp4?v=1"></video></body></html>'
    assert page_problems(good) == []
    assert page_problems(good.replace("x</a>", "x \u2014 y</a>"))
    assert page_problems(good.replace("x</a>", "x -- y</a>"))
    assert page_problems(good.replace("x/index.html", "/mnt/disk1/x.html"))
    assert page_problems(good.replace("x/index.html", "/abs/index.html"))
    data = '<script id="run" type="application/json">{"t": "a -- b"}</script>'
    assert page_problems(good.replace("</body>", data + "</body>"))


def test_no_world_imports():
    """The viewer reads other worlds' records, never their code: no import from a worlds folder."""
    src = Path(__file__).resolve().parents[1] / "src" / "tau2" / "viewer"
    for p in src.rglob("*.py"):
        t = p.read_text()
        assert "spec_from_file_location" not in t and "sys.path.insert" not in t, p
        assert not re.search(r"^\s*(from|import)\s+(homeworld|computeruseworld|pedestrianworld|minecraftworld|drivingworld)\b", t, re.M), p
