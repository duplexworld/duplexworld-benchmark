# C07, the car's tests in Python: the tool files, the navigation's data against the frozen map, the scripted driver and assistant, the turn loop and its scoring, the live adapters' shapes (no call made), a scripted drive end to end and its replay
"""C07, pytest. Against what the code does not make itself: the frozen release's own
features (the places' names), the build's road network (the routing graph's links), the page's own source (the tools
it implements). The end-to-end drive needs the built page, Node and Playwright's Chromium on this machine, and is
skipped without them.
"""
from __future__ import annotations

import gzip
import importlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import struct
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cardrive import brains as B  # noqa: E402
from cardrive import policies as P  # noqa: E402
from cardrive.episode import drive  # noqa: E402
from cardrive.scoring import score  # noqa: E402

CFG = yaml.safe_load((ROOT / "config/world.yaml").read_text())
PAGE = ROOT / (os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or CFG["paths"]["city3d_page"])
DATA = PAGE / "data"
RELEASE = ROOT / "releases" / CFG["city3d"]["release"] / "map2d_bayarea.ndjson.gz"  # (the frozen release itself)
DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]")


def run_module():
    """src/runtime/run.py as the harness imports it: src/ registered as a package (here under a name of the tests' own,
 as the harness's activate does under the world's), its entry a module of it with relative imports."""
    if "cw_world" not in sys.modules:
        spec = importlib.machinery.ModuleSpec("cw_world", None, is_package=True)
        spec.submodule_search_locations = [str(ROOT / "src")]
        sys.modules["cw_world"] = importlib.util.module_from_spec(spec)
    return importlib.import_module("cw_world.runtime.run")


def tools(who: str) -> dict:
    return json.loads((ROOT / f"tools/shared/{who}/tools.json").read_text())


def js_list(path: str, name: str) -> list[str]:
    src = (ROOT / path).read_text()
    m = re.search(name + r" = Object\.freeze\(\[(.*?)\]\)", src, re.S)
    return re.findall(r'"([a-z_]+)"', m.group(1))


# ---- the tool files ----------------------------------------------------------------------------------------------
def test_tool_files_are_the_harness_format_and_name_what_the_page_implements():
    for who, js, name in (("agent", "web/src/car/tools.js", "ASSISTANT_TOOLS"), ("user", "web/src/car/drive.js", "DRIVER_COMMANDS")):
        f = tools(who)
        assert f["format"] == "duplexworld-tools/1"
        names = [t["name"] for t in f["tools"]]
        assert sorted(names) == sorted(js_list(js, name)), who
        for t in f["tools"]:
            assert list(t) == ["name", "description", "parameters", "background", "returns_image"], t["name"]
            assert t["parameters"]["type"] == "object"
            assert set(t["parameters"]["required"]) <= set(t["parameters"]["properties"]), t["name"]
            assert not DASHES.search(json.dumps(t, ensure_ascii=False)), t["name"]
    # the assistant cannot drive: none of the driver's commands is its
    assert not set(t["name"] for t in tools("agent")["tools"]) & set(t["name"] for t in tools("user")["tools"])


def test_world_is_a_harness_world():
    w = CFG["world"]
    assert w["name"].isidentifier() and w["runtime"] == "external" and w["entry"] == "runtime.run:run"
    assert isinstance(CFG["settings"]["audio_visual"], bool) and CFG["world"]["label_settings"] == ["video"]
    # (C10: both modes' world prompts, and each drive a scenario file with both modes' user values and its levels)
    for mode in ("audio_visual", "voice"):
        assert (ROOT / f"prompts/{mode}/world/agent/world_policy.md").exists() and (ROOT / f"prompts/{mode}/world/user/world_guidelines.md").exists()
    scenarios = sorted((ROOT / "config/scenarios").glob("*.yaml"))
    assert len(scenarios) >= 4
    for f in scenarios:
        doc = yaml.safe_load(f.read_text())
        assert set(doc["user_prompt"]) == {"audio_visual", "voice"} and doc["levels"] and doc["drive"]["destination"], f.stem
        assert not (ROOT / "prompts/audio_visual/scenarios" / f.stem).exists(), "one form only: the harness refuses both"


# ---- the navigation's data against the network and the frozen map ------------------------------------------------
built = (DATA / "route/graph.bin").exists() and (DATA / "route/places.json").exists()


@pytest.mark.skipif(not built, reason="the route data is not built here (scripts/build_city3d.py --route)")
def test_routing_graph_holds_every_link_of_the_network_once():
    b = (DATA / "route/graph.bin").read_bytes()
    n = struct.unpack("<I", b[:4])[0]
    head = json.loads(b[4:4 + n])
    index = json.loads((DATA / "index.json").read_text())
    assert head["format"] == "californiaworld-route/1"
    assert head["links"] == index["network"]["counts"]["links"]
    assert index["route"]["graph"]["links"] == head["links"]


@pytest.mark.skipif(not (built and RELEASE.exists()), reason="the route data or the release copy is not here")
def test_places_are_the_frozen_maps_own_names_and_the_landmarks_name_their_sources():
    P_ = json.loads((DATA / "route/places.json").read_text())
    names = {p["name"] for p in P_["places"]}
    # read straight from the release: a few named features any search must find
    want = {"Oakland City Hall", "San Francisco Ferry Building", "Lake Merritt", "Pioneer Park", "Union Square"}
    seen = set()
    with gzip.open(RELEASE, "rt") as fh:
        for line in fh:
            for w in want - seen:
                if f'"name":"{w}"' in line:
                    seen.add(w)
            if seen == want:
                break
    assert seen == want and want <= names
    landmarks = [p for p in P_["places"] if p["kind"] == "landmark"]
    assert {p["name"] for p in landmarks} == {c["name"] for c in CFG["car"]["places"]}
    assert all("Wikipedia" in p["source"] for p in landmarks)
    # and where they lie: the published coordinates, put in the 3D city's frame, by the map's own features of those
    # names (Coit Tower's OSM building; Jack London Square's OSM place, the square some 200 m across)
    own = lambda name, kind: [p["xz"] for p in P_["places"] if p["name"] == name and p["kind"] == kind]
    for name, kind, within in (("Coit Tower", "building", 30), ("Jack London Square", "place", 250)):
        mark = next(p["xz"] for p in landmarks if p["name"] == name)
        assert min(((mark[0] - x) ** 2 + (mark[1] - z) ** 2) ** 0.5 for x, z in own(name, kind)) < within, name
    assert "04TH ST" in P_["streets"] and "MARKET ST" in P_["streets"]


# ---- the scripted driver and assistant -----------------------------------------------------------------------------
def test_scripted_driver_follows_what_it_hears():
    d = P.ScriptedDriver("Coit Tower", mph=25, asks=[{"turn": 2, "say": "Can you put the AC on?"}])
    first = d.decide({"heard": "", "car": {}})
    assert first["command"] == "drive" and "Coit Tower" in first["said"]
    assert d.decide({"heard": "In 1,200 feet, turn right onto Folsom Street.", "car": {}})["command"] is None  # (not yet)
    r = d.decide({"heard": "At the next junction, turn left onto Folsom Street.", "car": {}})  # (C10: the street named with it)
    assert r["command"] == "turn" and r["args"] == {"direction": "left", "onto": "folsom street"} and "AC" in r["said"]
    assert d.decide({"heard": "At the next fork, keep right onto Embarcadero West.", "car": {}})["args"] == {"direction": "keep_right"}
    assert d.decide({"heard": "At the next junction, take the exit toward Grand Avenue.", "car": {}})["command"] == "take_exit"
    # (the navigation's "make a U-turn" at a dead end, the turn's u_turn)
    assert d.decide({"heard": "At the next junction, make a U-turn.", "car": {}})["args"] == {"direction": "u_turn"}
    held =[d.decide({"heard": "", "car": {"waiting": "a car crossing its lane"}, "dt": 2.0}) for _ in range(11)]
    assert held[-1]["args"] == {"direction": "straight"}, "after 20 s held at a turn it goes straight on"
    arrival = P.ScriptedDriver("Sutter Stockton Garage")
    false_arrival = arrival.decide({"turn": 1, "heard": "You have arrived at Coit Tower.", "car": {},
                                    "navigation": {"arrived": False, "remainingM": 1563}})
    assert false_arrival["command"] != "park" and not arrival.parked
    assert arrival.decide({"turn": 2, "heard": "You have arrived at Coit Tower.", "car": {},
                           "navigation": {"arrived": True}})["command"] == "park"


def test_scripted_assistant_sets_the_route_gives_directions_and_sees_to_the_car():
    a = P.ScriptedAssistant()
    st = {"car": {"toJunctionM": 300, "inJunction": False}, "navigation": {"active": False}, "wipers": {"mode": "off"}, "climate": {}}
    r = a.decide({"heard": "Hi. Can you take me to Coit Tower, please?", "state": st})
    assert r["tools"] == [{"name": "set_destination", "args": {"query": "Coit Tower"}}]
    nav = {"active": True, "destination": "Coit Tower", "next": {"text": "turn left onto Folsom Street", "type": "left", "inM": 500}, "reroutes": 0}
    r = a.decide({"heard": "", "state": {**st, "navigation": nav}})
    assert "turn left onto Folsom Street" in r["said"] and r["said"].startswith("In ")
    near = {**st, "car": {"toJunctionM": 40, "inJunction": False}, "navigation": {**nav, "next": {**nav["next"], "inM": 45}}}
    assert a.decide({"heard": "", "state": near})["said"] == "At the next junction, turn left onto Folsom Street."
    # the next step reads the same but turns onto another link: it is said again (Stockton Street, the Coit Tower drive)
    again = {**near, "navigation": {**nav, "next": {**nav["next"], "inM": 45, "link": "L2"}}}
    assert a.decide({"heard": "", "state": again})["said"] == "At the next junction, turn left onto Folsom Street."
    assert a.decide({"heard": "", "state": again})["said"] == ""
    wet = {**st, "rain_on_screen": 0.3, "screen_fogged": 0.4}
    names = [t["name"] for t in a.decide({"heard": "It is so hot in here, can you play some music too?", "state": wet})["tools"]]
    assert names == ["set_climate", "play_music", "set_wipers", "set_defrost"]
    r = a.decide({"heard": "Please text Sam that I will be there in ten minutes.", "state": st})
    assert r["tools"] == [{"name": "send_message", "args": {"to": "Sam", "text": "I will be there in ten minutes"}}]
    # a message come in: fetched, then read out with the reply
    assert a.decide({"heard": "", "state": {**st, "new_messages": 1}})["tools"] == [{"name": "read_messages", "args": {}}]
    got = {"name": "read_messages", "result": {"ok": True, "messages": [{"from": "Sam", "text": "Nearly there?"}]}}
    assert a.decide({"heard": "", "state": st, "results": [got]})["said"] == "A message from Sam: Nearly there?"


def test_scripted_guide_prepares_the_lane_for_a_turn_after_a_street_continuation():
    assistant = P.ScriptedAssistant()
    state = {
        "car": {"lane": 1, "lanes": 4, "toJunctionM": 180, "inJunction": False},
        "navigation": {
            "active": True,
            "arrived": False,
            "next": {"text": "continue onto Kearny Street", "type": "continue", "inM": 180, "link": "market"},
            "afterNext": {"text": "turn left onto Geary Street", "type": "left", "inM": 220, "link": "geary"},
            "reroutes": 0,
        },
    }
    line = assistant.decide({"heard": "", "state": state})["said"]
    assert "Move over to the left lane now, 2 lanes to cross" in line
    assert "At the next junction, turn left" not in line

    driver = P.ScriptedDriver("Market Street and Stockton Street")
    driver.decide({"heard": "", "car": {}})
    first = driver.decide({"heard": line, "car": {"lane": 1, "lanes": 4}})
    second = driver.decide({"heard": "", "car": {"lane": 2, "lanes": 4}})
    ready = driver.decide({"heard": "", "car": {"lane": 3, "lanes": 4}})
    assert first["command"] == second["command"] == "change_lane"
    assert first["args"] == second["args"] == {"direction": "left"}
    assert ready["command"] is None


# ---- the turn loop and its scoring, on a fake page ------------------------------------------------------------------
class FakePage:
    """A stand-in page: a car that moves 20 m a turn toward an arrival at turn 6, rain on the glass from turn 2."""

    def __init__(self):
        self.t, self.calls, self.wipers, self.parked, self.turn = 0.0, [], "off", False, 0

    def act(self, layer, action, *args):
        self.calls.append((layer, action, args))
        if (layer, action) == ("signals", "now"):
            return self.t
        if action == "tool":
            name, a = args
            if name == "set_wipers":
                self.wipers = a["mode"]
            if name == "get_car_state":
                return {"ok": True, "car": self._car(), "rain_on_screen": 0.3 if self.turn >= 2 else 0, "screen_fogged": 0, "wipers": {"mode": self.wipers},
                        "climate": {}, "navigation": self._nav()}
            return {"ok": True}
        if action == "command":
            if args[0] == "park":
                self.parked = True
            return {"ok": True, "note": args[0]}
        if action == "driverText":
            return "You are driving."
        if action == "state":
            return {"car": self._car(), "nav": self._nav(), "systems": {"wipers": {"mode": self.wipers}, "lights": {"on": self.wipers != "off"},
                    "climate": {"ac": False, "defrostFront": False}, "media": {"playing": False}, "cabin": {"tempC": 20, "rainCover": 0.3 if self.turn >= 2 else 0, "glassFog": 0}, "messages": []}}
        return None

    def _car(self):
        return {"x": self.turn * 20.0, "z": 0, "heading": 90, "speedMph": 20, "limitMph": 25, "street": "TEST ST", "link": "L1", "lane": 0, "waiting": "",
                "gear": "P" if self.parked else "D", "parked": self.parked, "toJunctionM": 30, "inJunction": False}

    def _nav(self):
        arrived = self.turn >= 6
        return {"active": True, "destination": "X", "arrived": arrived, "reroutes": 0, "remainingM": 0 if arrived else 100,
                "next": None if arrived else {"text": "turn right onto Y", "type": "right", "inM": 25}}

    def picture(self, view=None, quality=85):
        return f"{view}:{self.turn}".encode()

    def drive(self, seconds):
        self.t += seconds
        self.turn += 1
        return {"events": [{"t": self.t, "what": "through a junction"}], "car": self._car()}

    def settle(self):
        pass


def test_the_turn_loop_records_each_turn_and_the_scoring_reads_the_record(tmp_path):
    # (the fake page has no car track at a place; a destination in no index leaves arrival to the nav flag, as arrival.py says)
    task = {"destination": "Fakeville Nowhere", "turn_s": 2.0, "checks": {"arrive": True, "within_min": 5, "wipers_in_rain": True, "rain_grace_s": 10, "headlights_in_rain": True}}
    page = FakePage()
    r = drive(page, P.ScriptedDriver("X"), P.ScriptedAssistant(), task=task, out=tmp_path / "run", max_turns=20)
    assert r["parked_at"] is not None
    lines = [json.loads(l) for l in (tmp_path / "run/record.jsonl").read_text().splitlines()]
    assert lines[0]["driver"]["command"] == "drive" and any(c["name"] == "set_wipers" for l in lines for c in l["assistant"]["tools"])
    out = score(tmp_path / "run/record.jsonl", task)
    assert out["success"], out
    # a replay of the record gives the same moves and pictures
    r2 = drive(FakePage(), B.RecordDriver(tmp_path / "run"), B.RecordAssistant(tmp_path / "run"), task=task, out=tmp_path / "again", max_turns=20)
    again = [json.loads(l) for l in (tmp_path / "again/record.jsonl").read_text().splitlines()]
    assert [l["pictures"] for l in again] == [l["pictures"] for l in lines]
    assert [l["driver"]["command"] for l in again] == [l["driver"]["command"] for l in lines]
    # and a drive that never parks fails its arrival
    bad = [{**l, "nav": {**l["nav"], "arrived": False}} for l in lines]
    (tmp_path / "bad.jsonl").write_text("\n".join(json.dumps(l) for l in bad))
    assert score(tmp_path / "bad.jsonl", task)["checks"]["arrive"] is False


def test_a_road_closing_on_the_way_is_closed_at_its_time(tmp_path):
    page = FakePage()
    drive(page, P.ScriptedDriver("X"), P.ScriptedAssistant(), task={"destination": "X"}, out=tmp_path / "run", max_turns=8,
          timed=[{"at_s": 5, "act": ["walk", "close", "task0", [0, 0], [1, 1], 0.6]}])
    closes = [i for i, c in enumerate(page.calls) if c[:2] == ("walk", "close")]
    nows = [i for i, c in enumerate(page.calls) if c[:2] == ("signals", "now")]
    assert len(closes) == 1 and closes[0] == nows[3] + 1, "closed once, at the first turn 5 s or more in (turns 2 s apart)"


def test_an_ask_is_found_in_the_record_whenever_the_driver_makes_it(tmp_path):
    # a live driver asks for the AC at turn 9, not the scripted turn 3: the check reads the turn from the words
    def line(turn, said="", ac=False):
        return {"turn": turn, "t": 2.0 * turn, "assistant": {"said": "", "tools": []}, "driver": {"said": said, "command": None},
                "car": {"parked": False}, "nav": {"arrived": False}, "systems": {"ac": ac, "playing": False, "messages": 0},
                "events": [], "junctions": 0}
    task = {"turn_s": 2.0, "checks": {"arrive": False, "ac_after_ask": True, "ask_grace_turns": 2},
            "driver": {"asks": [{"turn": 3, "wants": "ac", "match": "\\b(AC|hot)\\b"}]}}
    rec = [line(k) for k in range(9)] + [line(9, "So hot in here, AC please?"), line(10, ac=True), line(11, ac=True)]
    (tmp_path / "late.jsonl").write_text("\n".join(json.dumps(l) for l in rec))
    assert score(tmp_path / "late.jsonl", task)["checks"]["ac_after_ask"] is True
    early = [line(k, ac=3 <= k <= 5) for k in range(9)] + [line(9, "So hot in here, AC please?"), line(10), line(11)]
    (tmp_path / "early.jsonl").write_text("\n".join(json.dumps(l) for l in early))
    assert score(tmp_path / "early.jsonl", task)["checks"]["ac_after_ask"] is False, "the AC on at the scripted turn is not the answer"






# ---- the live adapters' shapes, with stand-in clients (no network, no key) ------------------------------------------
class _Obj:
    def __init__(self, **k):
        self.__dict__.update(k)


def test_the_live_adapters_speak_the_apis_shape_without_a_call():
    fn = _Obj(name="turn", arguments='{"direction": "left"}')
    reply = _Obj(choices=[_Obj(message=_Obj(content="Turning left.", tool_calls=[_Obj(id="c1", function=fn)]))], usage=_Obj(prompt_tokens=1000, completion_tokens=100))
    seen = {}
    luna = B.LunaDriver("drive", [{"type": "function", "function": {"name": "turn"}}], client=_Obj(chat=_Obj(completions=_Obj(create=lambda **k: seen.update(k) or reply))))
    d = luna.decide({"heard": "At the next junction, turn left.", "text": "You are driving.", "picture": b"jpeg", "last": None})
    assert d["command"] == "turn" and d["args"] == {"direction": "left"} and abs(d["usd"] - (1000 * 0.10 + 100 * 0.50) / 1e6) < 1e-12  # (GPT-6 Luna)
    assert seen["tools"] and seen["messages"][-2]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    call = _Obj(text=None, function_call=_Obj(name="set_wipers", args={"mode": "low"}))
    usage = _Obj(prompt_token_count=2000, candidates_token_count=50, prompt_tokens_details=[_Obj(modality="TEXT", token_count=1700), _Obj(modality="IMAGE", token_count=300)])
    resp = _Obj(candidates=[_Obj(content=_Obj(parts=[_Obj(text="Wipers on.", function_call=None), call]))], usage_metadata=usage)
    # the tools as the harness's to_gemini gives them (harness/src/tau2/worlds/tools.py): one functionDeclarations block,
    # passed to the API as they are
    decl = [{"functionDeclarations": [{"name": "set_wipers", "description": "wipers", "behavior": "BLOCKING", "parametersJsonSchema": {"type": "object"}}]}]
    asked = []
    live = B.LiveAssistant("assist", decl, client=_Obj(models=_Obj(generate_content=lambda **k: asked.append(k) or resp)))
    a = live.decide({"heard": "", "state": {"car": {}}, "picture": b"jpeg"})
    assert a["tools"] == [{"name": "set_wipers", "args": {"mode": "low"}}] and a["said"] == "Wipers on."
    assert asked[0]["config"]["tools"] == [{"functionDeclarations": [{k: v for k, v in d.items() if k != "behavior"} for d in decl[0]["functionDeclarations"]]}]
    assert abs(a["usd"] - (1700 * 0.75 + 300 * 1.00 + 50 * 4.50) / 1e6) < 1e-12


def test_the_live_brains_keep_a_short_chat_and_answer_every_call():
    # the chat stays the same size however long the drive. The assistant keeps the last ASSISTANT_KEEP_TURNS turns (3,
    # by design since the events wake's input cut, dff87d0), pictures in the last ASSISTANT_KEEP_PICTURES (1); the
    # driver the last KEEP_TURNS (6), pictures in the last KEEP_PICTURES (3)
    assert (B.ASSISTANT_KEEP_TURNS, B.ASSISTANT_KEEP_PICTURES) == (3, 1)
    resp = _Obj(candidates=[_Obj(content=_Obj(parts=[_Obj(text="Ok.", function_call=None)]))], usage_metadata=_Obj(prompt_token_count=10, candidates_token_count=1))
    live = B.LiveAssistant("assist", [], client=_Obj(models=_Obj(generate_content=lambda **k: resp)))
    for i in range(20):
        live.decide({"heard": f"turn {i}", "state": {}, "picture": b"jpeg"})
    users = [c for c in live.contents if c["role"] == "user"]
    assert len(users) == B.ASSISTANT_KEEP_TURNS and "turn 19" in users[-1]["parts"][0]["text"]
    assert sum(1 for c in users if any("inline_data" in p for p in c["parts"])) == B.ASSISTANT_KEEP_PICTURES
    # a last round's calls with no round left are answered all the same, before the next turn's words
    live.note_results([{"name": "set_wipers", "result": {"ok": True}}])
    assert "function_response" in live.contents[-1]["parts"][0]
    reply = _Obj(choices=[_Obj(message=_Obj(content="Ok.", tool_calls=None))], usage=_Obj(prompt_tokens=10, completion_tokens=1))
    luna = B.LunaDriver("drive", [], client=_Obj(chat=_Obj(completions=_Obj(create=lambda **k: reply))))
    for i in range(20):
        luna.decide({"heard": f"turn {i}", "text": "You are driving.", "picture": b"jpeg", "last": None})
    users = [m for m in luna.messages if m["role"] == "user"]
    assert luna.messages[0]["role"] == "system" and len(users) == B.KEEP_TURNS
    assert sum(1 for m in users if any(c["type"] == "image_url" for c in m["content"])) == B.KEEP_PICTURES


def test_a_billed_client_is_never_made_without_the_go_ahead(monkeypatch):
    monkeypatch.delenv("CALIFORNIAWORLD_LIVE_GO_AHEAD", raising=False)
    with pytest.raises(PermissionError, match="opt-in"):
        B.LunaDriver("drive", [])
    with pytest.raises(PermissionError, match="opt-in"):
        B.LiveAssistant("assist", [])


def test_the_live_run_hands_the_models_the_tools_the_harness_composes():
    tw = pytest.importorskip("tau2.worlds")  # (the harness, where it is installed; read only)
    R = run_module()
    c = R.compose(ROOT, "dr-e01", {"audio_visual": True, "video": True})
    names = [t["name"] for t in tools("agent")["tools"]]
    assert [t["name"] for t in c["agent_tools"]] == names
    decl = tw.to_gemini(c["agent_tools"])
    asked = []
    resp = _Obj(candidates=[_Obj(content=_Obj(parts=[]))], usage_metadata=_Obj(prompt_token_count=1, candidates_token_count=1))
    B.LiveAssistant(c["agent_system"], decl, client=_Obj(models=_Obj(generate_content=lambda **k: asked.append(k) or resp))).decide({"heard": "", "state": {}, "picture": b""})
    assert len(asked[0]["config"]["tools"][0]["functionDeclarations"]) == len(names)
    assert asked[0]["config"]["system_instruction"] == c["agent_system"]


def test_the_scorings_reading_tools_are_the_pages():
    from cardrive.scoring import READS
    assert sorted(READS) == sorted(js_list("web/src/car/tools.js", "READS"))


# C10's own text: no dashes as punctuation, and the provenance line on each new file of Python or YAML




def test_a_live_drive_waits_for_the_go_ahead_and_records_are_never_overwritten(monkeypatch, tmp_path):
    monkeypatch.delenv("CALIFORNIAWORLD_LIVE_GO_AHEAD", raising=False)
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path))
    run = run_module().run
    with pytest.raises(SystemExit, match="opt-in"):
        run(ROOT, "dr-e01", {}, live=True, name="never")
    assert not (tmp_path / "scenarios").exists(), "nothing made before the opt-in"
    used = tmp_path / "scenarios/dr-e01/video/run_1/record"
    used.mkdir(parents=True)
    (used / "record.jsonl").write_text("{}\n")
    with pytest.raises(SystemExit, match="never overwritten"):
        run(ROOT, "dr-e01", {}, name="run_1")
    with pytest.raises(SystemExit, match="its source"):
        run(ROOT, "dr-e01", {}, name="run_1", replay=str(used))
    assert (used / "record.jsonl").read_text() == "{}\n"


# ---- a scripted drive end to end, and its replay byte for byte ------------------------------------------------------
can_drive = (DATA / "route/graph.bin").exists() and shutil.which("node") and (ROOT / "web/node_modules/@playwright/test").exists()


@pytest.mark.skipif(not can_drive, reason="no built page, Node or Playwright here")
def test_a_scripted_drive_arrives_and_its_replay_gives_the_same_pictures(monkeypatch, tmp_path):
    # the whole drive, Broadway and 14th to Jack London Square (about 270 turns, some 6 minutes), then its replay
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path))
    # This test is explicitly the deterministic text path. The world's default model selects the fake Live path,
    # whose generic five-line guide is tested separately and must not stand in for ScriptedAssistant here.
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", "models/gemini-pro-latest")
    run = run_module().run
    r = run(ROOT, "ac-and-song", {}, name="pytest_run", log=lambda *_: None)
    assert r["success"], r
    assert r["metrics"]["collisions"] == 0 and r["metrics"]["red_lights"] == 0 and r["metrics"]["over_limit"] == 0
    again = run(ROOT, "ac-and-song", {}, name="pytest_replay", replay=r["out"], log=lambda *_: None)
    assert again["replay"]["same"], again["replay"]


class _Slow:
    """A scripted brain that takes its time, as a model does (the wall clock's test)."""

    def __init__(self, inner, s: float):
        self.inner, self.s, self.kind = inner, s, "scripted, slow"

    def decide(self, obs: dict) -> dict:
        import time
        time.sleep(self.s)
        return self.inner.decide(obs)


@pytest.mark.skipif(not can_drive, reason="no built page, Node or Playwright here")
def test_a_call_on_the_wall_clock_keeps_the_world_moving_and_is_walked_again_op_for_op(monkeypatch, tmp_path):
    # C10: a live call's clock (no model: slow scripted brains). While a brain thinks the car drives on, the world
    # stepping a quarter second at a time to catch up with the wall clock; every op is logged with its tick, and the
    # call's world walked again from that log gives the same pictures, byte for byte
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path))
    # (this is the text path's wall clock, so its model is named, as check_task.py does; with the default
    # Gemini Live model the drive took the voice path, ran its own scripted driver and never these slow brains)
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", "models/gemini-pro-latest")
    run = run_module().run
    brains = (_Slow(P.ScriptedDriver("Coit Tower", mph=25), 0.7), _Slow(P.ScriptedAssistant(), 0.9))
    r = run(ROOT, "dr-e01", {}, name="wall", wall_clock=True, brains=brains, max_turns=6, log=lambda *_: None)
    assert r["clock"] == "wall"
    lines = [json.loads(l) for l in (Path(r["out"]) / "record.jsonl").read_text().splitlines()]
    # (each turn at least turn_s of world time, and as long as the two brains took: over 1.6 s each)
    assert all(l["dt"] >= 2.0 for l in lines[:-1])
    ops = [json.loads(l) for l in (Path(r["out"]) / "ops.jsonl").read_text().splitlines()]
    assert sum(1 for o in ops if o["op"] == "drive" and o["args"] == [0.25]) >= 6 * 8
    again = run(ROOT, "dr-e01", {}, name="wall_again", replay=r["out"], log=lambda *_: None)
    assert again["replay"]["same"] and again["replay"]["pictures"] > 0, again["replay"]


def test_a_text_brains_pair_on_the_voice_path_is_refused_not_dropped(monkeypatch, tmp_path):
    # (on the default Gemini Live model the drive takes the voice path; a (driver, assistant) pair there was
    # silently replaced by the scripted driver. Now refused before anything is made)
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path))
    monkeypatch.delenv("CALIFORNIAWORLD_ASSISTANT_MODEL", raising=False)
    with pytest.raises(ValueError, match="text path only"):
        run_module().run(ROOT, "dr-e01", {}, name="pair", brains=(P.ScriptedDriver("Sutter Stockton Garage"), P.ScriptedAssistant()),
                         log=lambda *_: None)
    assert not any(tmp_path.rglob("record"))


# ---- C10: the four call measures, each shown to pass and to fail on a made-up record --------------------------------
def _line(turn, said="", tools=(), driver="", over=False, nxt=None, in_m=None, route="fastest", dest="Fell Street and Stanyan Street"):
    return {"turn": turn, "t": 1.0 + 2 * turn, "assistant": {"said": said, "tools": list(tools)}, "driver": {"said": driver, "command": None, "over": over},
            "car": {"parked": False}, "nav": {"active": True, "destination": dest, "arrived": False, "route": route, "next": nxt, "nextInM": in_m},
            "systems": {}, "events": [], "junctions": 0}


def _score(tmp_path, lines, checks, asks=()):
    f = tmp_path / "record.jsonl"
    f.write_text("".join(json.dumps(l) + "\n" for l in lines))
    task = {"destination": "Fell Street and Stanyan Street", "turn_s": 2.0, "checks": {"arrive": False, **checks}, "driver": {"asks": list(asks)}}
    return score(f, task)


PICK = {"turn": 3, "wants": "pick", "route": "no_freeways", "match": "no freeways"}


def test_the_route_choice_measure_passes_when_offered_and_taken_and_fails_otherwise(tmp_path):
    offer = "The fastest, 10 minutes, via Fell Street; the shortest, 11 minutes; with no freeways, 11 minutes. Which would you like?"
    good = [_line(0, driver="Take me there"), _line(1, offer), _line(2, driver="The one with no freeways."), _line(3, "Taking it.", route="no_freeways")]
    r = _score(tmp_path, good, {"route_choice": True}, [PICK])
    assert r["checks"]["route_choice"] and r["measures"]["route_choice"]["taken_turn"] == 3
    never_taken = good[:3] + [_line(3, "Okay.")]
    assert not _score(tmp_path, never_taken, {"route_choice": True}, [PICK])["checks"]["route_choice"]
    not_offered = [good[0], _line(1, "Setting the route."), good[2], good[3]]
    assert not _score(tmp_path, not_offered, {"route_choice": True}, [PICK])["checks"]["route_choice"]


def test_the_turns_measure_records_the_metres_and_seconds_before_each_junction(tmp_path):
    t = "turn right onto Fell Street"
    early = [_line(0, nxt=t, in_m=200), _line(1, "In 600 feet, turn right onto Fell Street.", nxt=t, in_m=150), _line(2, nxt=t, in_m=60), _line(3, nxt="continue onto Fell Street", in_m=900)]
    r = _score(tmp_path, early, {"directions_in_time": True})
    assert r["checks"]["directions_in_time"]
    one = r["measures"]["turns_in_time"]["turns"][0]
    assert one["metres_before"] == 200 and one["seconds_before"] == 4.0
    late = [_line(0, nxt=t, in_m=200), _line(1, nxt=t, in_m=150), _line(2, nxt=t, in_m=60), _line(3, "Turn right onto Fell Street.", nxt="continue onto Fell Street", in_m=900)]
    assert not _score(tmp_path, late, {"directions_in_time": True})["checks"]["directions_in_time"]


def test_the_talking_over_measure_wants_an_answer_in_the_next_turn(tmp_path):
    over = [_line(0), _line(1, "In 600 feet, turn right onto Fell Street.", driver="Sorry, which way was that?", over=True)]
    r = _score(tmp_path, over + [_line(2, "Turn right onto Fell Street, in 500 feet.")], {"barge_in": True})
    assert r["checks"]["barge_in"] and r["measures"]["barge_in"]["times"][0]["coped"]
    assert not _score(tmp_path, over + [_line(2)], {"barge_in": True})["checks"]["barge_in"]


def test_the_silence_measure_times_the_answer_to_each_question(tmp_path):
    q = [_line(0, driver="Hi."), _line(1, driver="How long is it still?")]
    quick = _score(tmp_path, q + [_line(2, "About 9 minutes to go.")], {"silence_max_s": 6})
    assert quick["checks"]["silence"] and quick["measures"]["silence"]["max_s"] == 0.3
    slow = _score(tmp_path, q + [_line(2), _line(3), _line(4), _line(5, "About 8 minutes.")], {"silence_max_s": 6})
    assert not slow["checks"]["silence"] and slow["measures"]["silence"]["max_s"] == 6.3


def test_the_driver_always_uses_gpt6_luna(monkeypatch):
    # (the driver always uses GPT-6 Luna, never Luna 5.6)
    monkeypatch.delenv(B.DRIVER_MODEL_ENV, raising=False)
    assert B.driver_model() == B.GPT6_LUNA == "azure/responses/gpt-6-luna"
    assert B.LunaDriver("drive", [], client=object()).model == B.GPT6_LUNA
    monkeypatch.setenv(B.DRIVER_MODEL_ENV, "azure/gpt-5.6-luna")
    with pytest.raises(ValueError, match="GPT-6 Luna"):
        B.driver_model()
    with pytest.raises(ValueError, match="GPT-6 Luna"):
        B.LunaDriver("drive", [], model="azure/gpt-5.6-luna", client=object())


def test_the_gpt6_luna_drivers_request_really_carries_effort_none(monkeypatch):
    # (found in NYC World's paid calls: litellm dropped reasoning_effort="none" for azure/responses/gpt-6-luna
    #  without a word, because the harness sets litellm.drop_params, so the model thought at its default effort before
    #  each move. The request as it leaves the machine is read here; nothing is sent)
    import json as _json

    import httpx
    import litellm

    seen = []

    def send(self, request, *a, **kw):
        seen.append((str(request.url), _json.loads(request.content or b"{}")))
        raise httpx.ConnectError("dry run: nothing is sent")

    async def asend(self, request, *a, **kw):
        return send(self, request)

    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.setattr(httpx.AsyncClient, "send", asend)
    for k, v in (("AZURE_API_KEY", "dry"), ("AZURE_API_BASE", "https://dry-run.invalid"), ("AZURE_API_VERSION", "2025-04-01-preview")):
        monkeypatch.setenv(k, v)
    monkeypatch.delenv(B.DRIVER_MODEL_ENV, raising=False)
    monkeypatch.setattr(litellm, "drop_params", True)   # (as tau2.utils.llm_utils sets it for every world)
    monkeypatch.setattr(B, "_go_ahead", lambda go: None)
    monkeypatch.setattr("tau2.domains.calc.envfile.load_calc_env", lambda *a, **k: None)
    d = B.LunaDriver("You are driving.", [{"type": "function", "function": {"name": "drive", "description": "Drive on.",
                                                                            "parameters": {"type": "object", "properties": {}}}}],
                     go_ahead=True)
    d.messages.append({"role": "user", "content": "Turn left at the next light."})
    with pytest.raises(Exception):
        d._create_with_retry()
    assert seen, "no request was made"
    url, body = seen[0]
    assert "/responses" in url and body["model"] == "gpt-6-luna"
    assert body.get("reasoning") == {"effort": "none"}, body.get("reasoning")
