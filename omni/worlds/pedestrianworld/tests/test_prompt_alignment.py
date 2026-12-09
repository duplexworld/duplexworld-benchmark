# the agent's prompt is the harness world template with the world policy, describes the world and never a route, and the user's prompt agrees with it on the facts of the walk 
"""Offline, nothing billed. Written after the original Midtown world ``tests/test_prompt_alignment.py`` and Smart home world ``tests/test_prompts.py``."""
import re
from pathlib import Path

import pytest

from conftest import WORLD
from tau2.worlds import HARNESS_ROOT, build_prompts, resolve_settings, strip_comments
from tau2.worlds.prompts import agent_prompt_mode

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ["ped_e01", "ped_e02", "ped_m08", "ped_h07"]
POLICY = ROOT / "prompts" / "audio_visual" / "world" / "agent" / "world_policy.md"

# the coaching sentences removed: the agent prompt describes the world, never a route
COACHING = [r"work out from the picture which way the user is facing", r"turn them around first", r"A route's first step",
            r"Fifth, Madison, Park, Lexington", r"after every report check", r"turn them round at once", r"Your navigation tool reports",
            r"reads \"Turn around\"", r"Turn around when the user faces away"]
# the facts of the walk, in the agent's words and in the user's words (the same facts, so the two never describe two different walks)
BOTH = [("the user moves only when told", r"moves only when you tell them", r"only when the agent tells you to"),
        ("one stop at the corner, then says where they are", r"stop there on their own and tell you where they are", r"When you stop at a corner, say where you are"),
        ("says it when it reaches the place", r"if the place they want is on the block they are walking, they stop when they reach it", r"when you reach the place, say that you are there"),
        ("crosses at crossings and waits for the walk signal", r"changes sides of a street only at its crossings, and waits for the walk signal", r"wait for the walk signal before you cross")]


def _call(scn: str):
    return build_prompts(WORLD, scn, dict(resolve_settings(WORLD, ["audio_visual=true"])))


@pytest.mark.parametrize("scn", SCENARIOS)
def test_agent_prompt_is_the_template_with_the_policy_and_the_same_for_every_task(scn):
    p = _call(scn)
    # the template and policy the harness picks for the agent: no_vision/ first when DWO_AGENT_PROMPT_MODE=no_vision, else audio_visual
    mode = agent_prompt_mode()
    tpl_dir = HARNESS_ROOT / "prompts" / (mode if mode and (HARNESS_ROOT / "prompts" / mode / "agent" / "system_prompt.md").is_file() else "audio_visual")
    tpl = (tpl_dir / "agent" / "system_prompt.md").read_text()
    pol_file = ROOT / "prompts" / mode / "world" / "agent" / "world_policy.md" if mode else POLICY
    pol = strip_comments((pol_file if pol_file.is_file() else POLICY).read_text()).strip()
    assert p.agent_system.rstrip() == tpl.replace("{world_policy}", pol).rstrip() and "<!--" not in p.agent_system
    assert p.agent_system == _call(SCENARIOS[0]).agent_system


def test_policy_sections_and_do_dont_count():
    pol = strip_comments(POLICY.read_text())
    heads = re.findall(r"^#{1,3} (.+)$", pol, re.M)
    assert heads[:1] == ["World Policy: City Walk"]
    assert [h for h in heads if h in ("General instructions", "Do", "Don't", "Basics of City Walk", "Input", "Output", "Precautions")] == \
        ["General instructions", "Do", "Don't", "Basics of City Walk", "Input", "Output", "Precautions"]
    do = pol.split("### Do")[1].split("### Don't")[0]
    dont = pol.split("### Don't")[1].split("## Basics")[0]
    assert len(re.findall(r"^- ", do, re.M)) == 4      # four Do, as Smart home world's approved policy
    assert len(re.findall(r"^- ", dont, re.M)) == 3


@pytest.mark.parametrize("scn", SCENARIOS)
def test_no_coaching_sentence_in_the_agent_prompt(scn):
    for rx in COACHING:
        assert not re.search(rx, _call(scn).agent_system), rx
    low = _call(scn).agent_system.lower()
    for word in ("pemberton", "whitcomb", "lexington", "madison", "park avenue", "east 4", "get_directions", "find_place", "heading", "compass", "northbound"):
        assert word not in low, word      # never a place, a street, a route or a facing word


@pytest.mark.parametrize("scn", SCENARIOS)
def test_agent_and_user_prompts_agree_on_the_facts_of_the_walk(scn):
    c = _call(scn)
    for fact, in_agent, in_user in BOTH:
        assert re.search(in_agent, c.agent_system), f"{fact}: not in the agent's text"
        assert re.search(in_user, c.user_system), f"{fact}: not in the user's text"


def test_no_dash_punctuation_and_no_persona_name_in_the_prompt_files():
    for f in list((ROOT / "prompts").rglob("*.md")):
        t = strip_comments(f.read_text())
        assert chr(0x2014) not in t and chr(0x2013) not in t and " -- " not in t, f
        assert not re.search(r"\b(she|jessica|sarah|roger)\b", t, re.I), f
