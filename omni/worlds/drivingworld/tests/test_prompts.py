# C10, the connection to the harness: every scenario's prompts composed by the harness in both modes (the two levels), every slot filled, and the tools it loads the page's own
"""C10, pytest. The harness (``../../harness``, read only) composes each call's
prompts from its generic prompts, our ``prompts/<mode>/world/`` files and the scenario's ``user_prompt`` values
(``tau2.worlds.build_prompts``), and loads the tools from ``tools/shared/`` (``load_tools``); this checks what it
builds, as a call would send it. Skipped where the harness is not installed (the map's own interpreter); run with
the harness's interpreter (README, "The car connected").
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

tw = pytest.importorskip("tau2.worlds")  # (the harness, where it is installed)

ROOT = Path(__file__).resolve().parents[1]
WORLD = tw.load_world(ROOT)
SCENARIOS = sorted(p.stem for p in (ROOT / "config/scenarios").glob("*.yaml"))
LEVELS = {1: {"audio_visual": False}, 2: {"audio_visual": True, "video": True}}
SLOTS = ("{{", "}}", "{world_policy}", "{world_guidelines}", "{scenario}", "<!--")
DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]|\\s--\\s")


def js_list(path: str, name: str) -> list[str]:
    m = re.search(name + r" = Object\.freeze\(\[(.*?)\]\)", (ROOT / path).read_text(), re.S)
    return re.findall(r'"([a-z_]+)"', m.group(1))


def test_the_harness_finds_the_world_and_its_settings_name_the_levels():
    assert tw.find_world(ROOT).name == "drivingworld"   # (tracked in duplex-world-omni as drivingworld)
    assert tw.settings_label(WORLD, tw.resolve_settings(WORLD, ["audio_visual=false"])) == "voice"
    assert tw.settings_label(WORLD, tw.resolve_settings(WORLD)) == "video"
    assert SCENARIOS and (ROOT / "config/scenarios" / f"{WORLD.config['world']['default_scenario']}.yaml").is_file()


@pytest.mark.parametrize("level", [1, 2])
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_every_scenario_composes_whole_at_each_level(scenario, level):
    doc = yaml.safe_load((ROOT / "config/scenarios" / f"{scenario}.yaml").read_text())
    if level not in doc["levels"]:
        pytest.skip(f"{scenario} does not run at level {level}")
    settings = tw.resolve_settings(WORLD, [f"{k}={str(v).lower()}" for k, v in LEVELS[level].items()])
    p = tw.build_prompts(WORLD, scenario, settings)
    assert p.mode == ("voice" if level == 1 else "audio_visual")
    # every slot filled, no author's note, no dash; the world's policy inside the harness's agent prompt and the
    # filled guidelines inside its user prompt's scenario block
    for text in (p.agent_system, p.user_system):
        assert text and not [s for s in SLOTS if s in text], scenario
        assert not DASHES.search(text)
    policy = (ROOT / f"prompts/{p.mode}/world/agent/world_policy.md").read_text()
    assert "# World Policy: The Car" in p.agent_system and policy.splitlines()[1] in p.agent_system
    assert "<scenario>" in p.user_system and "# World Guidelines: The Car" in p.user_system
    # the template's counts (harness/docs/world_prompts/prompt_templates/scenario.md, "How many items")
    v = doc["user_prompt"][p.mode]
    assert list(v) == ["role", "goal", "facts", "notes", "perceptual_additions", "stop"]
    assert len(v["facts"]) == 5 and 1 <= len(v["notes"]) <= 3
    rubrics = [r for r in doc["evaluation"]["rubrics"] if p.mode in r["modes"]]
    if doc.get("skill"):   # (a skill exercise has its own 1 or 2 stages and no rubric, scripts/check_task.py skill_rows)
        assert len(doc["evaluation"]["stages"]) == int(doc["skill"]["stages"])
    else:
        assert len(v["perceptual_additions"]) >= len(rubrics) and len(rubrics) == 3 and len(doc["evaluation"]["stages"]) == 3   # (at least one addition per cue)
    assert doc["evaluation"]["not_reached"] == "no"
    for item in v["perceptual_additions"]:
        assert f"When {' '.join(item['when'].split())}," in p.user_system
    # Level 1 tells the assistant it sees nothing; Level 2 that it gets the camera's and the screen's pictures
    assert ("You cannot see the road or the car" in p.agent_system) == (level == 1)
    assert ("the car's centre screen" in p.agent_system) == (level == 2)


@pytest.mark.parametrize("level", [1, 2])
def test_the_tools_the_harness_loads_are_the_pages_own(level):
    settings = tw.resolve_settings(WORLD, [f"{k}={str(v).lower()}" for k, v in LEVELS[level].items()])
    t = tw.load_tools(WORLD, settings)
    assert sorted(x["name"] for x in t.agent) == sorted(js_list("web/src/car/tools.js", "ASSISTANT_TOOLS"))
    assert sorted(x["name"] for x in t.user) == sorted(js_list("web/src/car/drive.js", "DRIVER_COMMANDS"))
    for f in t.sources:  # (the harness's own check of each file)
        assert tw.tools.validate(json.loads(Path(f).read_text()), f) is not None
    # the adapters pack them for the models under test without losing one
    assert len(tw.to_gemini(t.agent)[0]["functionDeclarations"]) == len(t.agent)


def test_the_entry_composes_the_same_prompts_as_the_harness_at_both_levels(monkeypatch):
    from tau2.worlds.world import run_entry

    run = run_entry(WORLD)
    mod = __import__(run.__module__, fromlist=["compose"])
    for level in (1, 2):
        settings = tw.resolve_settings(WORLD, [f"{k}={str(v).lower()}" for k, v in LEVELS[level].items()])
        # (buttons 2 is the default, and on 2 the driver's prompt is the short prompts/person one by
        #  design; the harness's composed prompt is the driver's on buttons 1, so the two are compared there)
        monkeypatch.setenv("CALIFORNIAWORLD_BUTTONS", "1")
        c = mod.compose(WORLD, "dr-e01", settings)
        p = tw.build_prompts(WORLD, "dr-e01", settings)
        assert c["agent_system"] == p.agent_system and c["user_system"] == p.user_system
        monkeypatch.delenv("CALIFORNIAWORLD_BUTTONS")
        c2 = mod.compose(WORLD, "dr-e01", settings)
        assert c2["agent_system"] == p.agent_system and c2["user_system"] != p.user_system and len(c2["user_system"]) < len(p.user_system)
        assert mod.level_of(settings) == level
        assert all(Path(f).is_file() for f in c["manifest"]["files"])


def _can_drive() -> bool:
    import shutil
    cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text())
    import os
    page = ROOT / (os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or cfg["paths"]["city3d_page"])
    return (page / "data/route/graph.bin").exists() and bool(shutil.which("node")) and (ROOT / "web/node_modules/@playwright/test").exists()


@pytest.mark.skipif(not _can_drive(), reason="no built page, Node or Playwright here")
@pytest.mark.parametrize("level", [1, 2])
def test_a_call_through_the_harness_writes_its_record_replays_and_has_a_demo_page(level, monkeypatch, tmp_path):
    # the harness's own run_call, as `duplexworld run --world californiaworld --scenario ferry-to-park` makes it,
    # offline and short (CALIFORNIAWORLD_MAX_TURNS): the record keeps the prompts and tools sent and the level; its
    # replay gives the same pictures; its demo page is built beside it
    import importlib.util
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path))
    monkeypatch.setenv("CALIFORNIAWORLD_MAX_TURNS", "6")
    overrides = [f"{k}={str(v).lower()}" for k, v in LEVELS[level].items()]
    r = tw.run_call(WORLD, "ferry-to-park", overrides, live=False, name="pytest")
    rec = Path(r["out"])
    assert rec.parts[-3:] == (("voice" if level == 1 else "video"), "pytest", "record")
    man = json.loads((rec / "prompts/manifest.json").read_text())
    assert man["level"] == level and r["level"] == level
    sent = tw.build_prompts(WORLD, "ferry-to-park", tw.resolve_settings(WORLD, overrides)).agent_system
    from californiaworld.runtime.run import path_of
    from tau2.opening import agent_opening, with_instruction

    if path_of(tw.resolve_settings(WORLD, overrides)) in ("voice", "vision"):  # the agent opens the Live call
        sent = with_instruction(sent, agent_opening(WORLD.config))
    assert (rec / "prompts/agent_system.md").read_text() == sent
    assert (any(rec.glob("dashcam_*.jpg")) and any(rec.glob("screen_*.jpg"))) == (level == 2)
    from tau2.worlds.world import run_entry
    again = run_entry(WORLD)(WORLD, "ferry-to-park", tw.resolve_settings(WORLD, overrides), name="pytest_again", replay=str(rec), log=lambda *_: None)
    assert again["replay"]["same"], again["replay"]
    spec = importlib.util.spec_from_file_location("cw_make_demo", ROOT / "scripts/make_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    page = demo.build_page(rec)
    assert page.is_file() and "OpenStreetMap contributors" in page.read_text()
