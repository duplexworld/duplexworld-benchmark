# MinecraftWorld offline tests (no game, no keys, nothing billed): the world loads, every task
# validates, the prompts and tools build through the harness, and the engine form round-trips.
#   cd worlds/minecraftworld && ${MCW_ENGINE_PY:-../../var/envs/minestudio/bin/python} -m pytest tests -q -p no:cacheprovider
from __future__ import annotations

import sys
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORLD / "src"))
sys.path.insert(0, str(WORLD / "src" / "runtime"))
import harness_link  # noqa: E402

harness_link.install()

import tasks_mc as T  # noqa: E402
from tau2.worlds import build_prompts, find_world, load_tools, resolve_settings, settings_label, to_gemini  # noqa: E402

IDS = [p.stem for p in sorted(T.SCENARIOS.glob("*.yaml"))]


def test_tasks_match_the_task_list():
    listed = [x.strip() for x in (WORLD.parents[1] / "tasks" / "minecraft.txt").read_text().splitlines() if x.strip()]
    assert len(IDS) == 68 and sorted(listed) == IDS


@pytest.mark.parametrize("tid", IDS)
def test_task_validates(tid):
    assert T.problems(T.load(tid), T.task_path(tid)) == []


def test_cue_mix_counts():
    mixes = [T.load(i)["cue_mix"] for i in IDS]
    assert set(mixes) == {"2A1V", "2V1A"}


def test_world_loads_and_label():
    w = find_world(WORLD)
    assert w.name == "minecraftworld" and w.runtime == "external" and w.entry == "runtime.run:run"
    assert settings_label(w, resolve_settings(w, [])) == "video_zoom"


@pytest.mark.parametrize("tid", IDS[::7])
def test_prompts_and_tools_build(tid):
    w = find_world(WORLD)
    s = resolve_settings(w, [])
    pr = build_prompts(w, tid, s)
    assert "World Policy: Overworld Survival" in pr.agent_system
    assert "<scenario>" in pr.user_system and "{{" not in pr.user_system
    doc = T.load(tid)
    for line in doc["user_prompt"]["audio_visual"]["facts"]:
        assert " ".join(line.split()) in pr.user_system
    tools = load_tools(w, s)
    names = {t["name"] for t in tools.agent}
    assert set(doc["tools"]) <= names
    assert set(doc["user_tools"]) <= {t["name"] for t in tools.user}
    decl = to_gemini([t for t in tools.agent if t["name"] in doc["tools"]])[0]["functionDeclarations"]
    assert {d["name"] for d in decl} == set(doc["tools"])


def test_zoom_off_drops_the_tool():
    w = find_world(WORLD)
    assert "zoom" not in {t["name"] for t in load_tools(w, resolve_settings(w, ["zoom=false"])).agent}


def test_engine_form():
    for tid in IDS[::5]:
        doc = T.load(tid)
        e = T.to_engine(doc)
        assert e["format"] == T.ENGINE_FORMAT and e["agent_edit_tools"] is True
        for s, s0 in zip(e["stages"], doc["stages"]):
            assert s["max_hold_s"] == s0["station"]["max_hold_s"] and "max_hold_s" not in s["station"]
            assert s["wrong_oracle"]["actions"] == s0["wrong_oracle"]
