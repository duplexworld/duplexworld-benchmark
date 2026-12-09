# the agent opens every HomeWorld call (tau2.opening, harness/duplex_user/docs/AGENT_OPENING.md)
"""Offline calls (fake world, the scripted fake assistant; nothing billed) with the world's agent_opening on (the
default), off, and with an agent that never greets.

On: the instruction line ends the agent's setup instruction, exactly one kickoff goes out after the first frame (at 2 s
in voice mode), the fake agent speaks the greeting first, the user's first line starts after the greeting ends, and
agent_greeting is logged matched. With no greeting she opens after user_fallback_s and agent_opening_missed is logged.
Off: the call is as before (no kickoff, no line, she opens).
"""
import asyncio
import dataclasses
import json
from pathlib import Path

import pytest
from hw_kit import WORLD, settings

from homeworld.runtime.run import build_call
from tau2.opening import (AGENT_OPENS_USER_LINE, DEFAULT_TEXT, KICKOFF_TEXT, USER_OPENS_LINE, agent_opening,
                          greeting_from_instruction, instruction_line)

# the world is prompted (the agent greets first by itself); the scripted tests run a scripted variant
SCRIPTED = dataclasses.replace(WORLD, config={**WORLD.config, "agent_opening": {**WORLD.config["agent_opening"], "mode": "scripted"}})
PROMPTED = dataclasses.replace(WORLD, config={**WORLD.config, "agent_opening": {**WORLD.config["agent_opening"], "mode": "prompted"}})


def _rows(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


def _run(tmp_path, label="video", world=WORLD, tweak=None, name="t_open"):
    ep, w, raw = build_call(world, "home_e03_first_light", settings(label), speed=6.0, world_kind="fake", out=str(tmp_path / name / "record"),
                            name=name, task_file=None, user_sim="scripted")
    if tweak:
        tweak(ep)
    try:
        out = asyncio.run(ep.run())
    finally:
        w.stop()
        raw.close()
    return out, ep.rec.root, ep


def _speech(root):
    return sorted((r for r in _rows(root / "transcript.jsonl") if (r.get("text") or "").strip()), key=lambda r: r["t0"])


def test_the_world_setting_is_on():
    assert "agent_opening" in WORLD.config
    ao = agent_opening(WORLD.config)
    assert ao.enabled and ao.text == DEFAULT_TEXT and ao.user_fallback_s == 12.0


@pytest.fixture(scope="module")
def on_call(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("open_on"), world=PROMPTED)


def test_instruction_line_and_user_prompt(on_call):
    out, root, ep = on_call
    si = json.loads((root / "gemini_setup.json").read_text())["setup"]["systemInstruction"]["parts"][0]["text"]
    assert si.endswith("\n\n" + instruction_line(DEFAULT_TEXT)) and greeting_from_instruction(si) == DEFAULT_TEXT
    setup = json.loads((root / "setup.json").read_text())
    assert setup["agent_opening"]["enabled"] is True and setup["prompts"]["agent_opening"]["text"] == DEFAULT_TEXT
    assert setup["prompts"]["user_prompt_changes"]  # her opening bullet swapped, the swap noted


def test_one_kickoff_after_the_first_frame(on_call):
    out, root, ep = on_call
    ev = _rows(root / "events.jsonl")
    kick = [e for e in ev if e["kind"] == "agent_kickoff"]
    assert len(kick) == 1 and kick[0]["text"] == KICKOFF_TEXT and kick[0]["via"] == "realtimeInput.text" and kick[0]["after_frame"]
    assert [r for r in _rows(root / "sent.jsonl") if r["kind"] == "kickoff"].__len__() == 1
    assert len(ep.session.wire.kickoffs) == 1
    first_frame = next(r for r in _rows(root / "sent.jsonl") if r["kind"] == "frame")
    assert kick[0]["t_sent"] >= first_frame["t"] - 1e-3
    assert out["agent_opening"]["kickoffs"] == 1 and out["agent_opening"]["missed"] is False


def test_agent_speaks_first_and_she_answers_after_the_greeting(on_call):
    out, root, ep = on_call
    sp = _speech(root)
    assert sp[0]["speaker"] == "assistant" and sp[0]["text"] == DEFAULT_TEXT
    user = [r for r in sp if r["speaker"] == "user"]
    assert user and user[0]["t0"] >= sp[0]["t1"]
    g = next(e for e in _rows(root / "events.jsonl") if e["kind"] == "agent_greeting")
    assert g["matched"] and g["exact"] and g["expected"] == DEFAULT_TEXT and g["first_audio_s_after_kickoff"] >= 0
    assert not [e for e in _rows(root / "events.jsonl") if e["kind"] == "agent_opening_missed"]
    assert out["ended_by"] == "user_end"


def test_no_greeting_she_opens_after_the_fallback(tmp_path):
    def mute_greeting(ep):
        ep.session.wire.greeting = None  # the agent answers the kickoff with nothing (a bridge that cannot open)

    out, root, ep = _run(tmp_path, world=PROMPTED, tweak=mute_greeting, name="t_missed")
    sp = _speech(root)
    assert sp[0]["speaker"] == "user" and sp[0]["t0"] >= 12.0 - 0.05
    miss = [e for e in _rows(root / "events.jsonl") if e["kind"] == "agent_opening_missed"]
    assert len(miss) == 1 and miss[0]["wait_s"] == 12.0 and out["agent_opening"]["missed"] is True
    g = [e for e in _rows(root / "events.jsonl") if e["kind"] == "agent_greeting"]
    assert all(not e["matched"] for e in g)  # the first turn after the kickoff is her answer's reply: visible as not matched
    assert out["agent_opening"]["kickoffs"] == 1


def test_off_is_the_call_as_before(tmp_path):
    w = dataclasses.replace(WORLD, config={**WORLD.config, "agent_opening": {"enabled": False}})
    out, root, ep = _run(tmp_path, world=w, name="t_off")
    si = json.loads((root / "gemini_setup.json").read_text())["setup"]["systemInstruction"]["parts"][0]["text"]
    assert greeting_from_instruction(si) is None
    assert not [e for e in _rows(root / "events.jsonl") if e["kind"] in ("agent_kickoff", "agent_greeting", "agent_opening_missed")]
    assert ep.session.wire.kickoffs == []
    assert _speech(root)[0]["speaker"] == "user"
    setup = json.loads((root / "setup.json").read_text())
    assert setup["prompts"]["user_prompt_changes"] == []


def test_her_prompt_bullet_swap():
    from homeworld.runtime.prompts import load_call_prompts
    from tau2.opening import user_prompt_for_opening

    from homeworld.overlay import stages as ST

    _, tf = ST.for_run("home_e03_first_light", None)
    p = load_call_prompts(WORLD, "home_e03_first_light", settings("video"), task_file=tf)
    assert p.user_system_prompt.count(USER_OPENS_LINE) == 1  # the harness user prompt as built
    swapped, notes = user_prompt_for_opening(p.user_system_prompt, agent_opening(WORLD.config))
    assert swapped.count(AGENT_OPENS_USER_LINE) == 1 and USER_OPENS_LINE not in swapped and notes


# ------------------------------------------------------------------ scripted, the recorded greeting at t = 0
@pytest.fixture(scope="module")
def scripted_call(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("open_scripted"), world=SCRIPTED, name="t_scripted")


def test_scripted_greeting_at_t0_no_kickoff_and_she_answers_after_it(scripted_call):
    from tau2.opening import scripted_instruction_line

    out, root, ep = scripted_call
    assert ep.opening.scripted and ep.opening.greeting_key == "gemini_live_kore"  # Gemini 3.8 Live, voice Kore
    si = json.loads((root / "gemini_setup.json").read_text())["setup"]["systemInstruction"]["parts"][0]["text"]
    assert si.endswith("\n\n" + scripted_instruction_line(DEFAULT_TEXT)) and greeting_from_instruction(si) is None
    ev = _rows(root / "events.jsonl")
    assert not [e for e in ev if e["kind"] in ("agent_kickoff", "agent_opening_missed")]
    assert not [r for r in _rows(root / "sent.jsonl") if r["kind"] == "kickoff"] and ep.session.wire.kickoffs == []
    start = next(e for e in ev if e["kind"] == "agent_greeting_scripted")
    assert start["recording"] == "gemini_live_kore" and start["start_s_after_call_start"] <= 0.3
    sp = _speech(root)
    assert sp[0]["speaker"] == "assistant" and sp[0]["text"] == DEFAULT_TEXT and sp[0]["t0"] - ep.t_start <= 0.3
    user = [r for r in sp if r["speaker"] == "user"]
    assert user and user[0]["t0"] >= sp[0]["t1"]
    g = next(e for e in ev if e["kind"] == "agent_greeting")
    assert g["source"] == "scripted" and g["matched"] and g["exact"]
    # the fake agent was told it already greeted: no second greeting anywhere in the call
    from tau2.opening import greeting_matches

    assert not [r for r in sp[1:] if r["speaker"] == "assistant" and greeting_matches(r["text"])]
    assert ep.session.audio_bytes >= int(start["duration_s"] * 24000) * 2  # the recording is in the agent's audio
    setup = json.loads((root / "setup.json").read_text())
    assert setup["agent_opening"]["effective_mode"] == "scripted"
    assert out["agent_opening"]["kickoffs"] == 0 and out["agent_opening"]["missed"] is False


def test_an_agent_without_a_recording_falls_back_to_prompted():
    ao = agent_opening(SCRIPTED.config).for_agent("gander")
    assert not ao.scripted and ao.fallback_reason and ao.instruction == instruction_line(DEFAULT_TEXT)
