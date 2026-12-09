"""listening=voice (a music world): only the voice hears the call, and both prompts say so.

Plain version: GPT Live hears the student's piano; the model that writes its answers (gpt-6-astra) cannot, because no
GPT-6 model takes audio input. With listening=voice the voice is told to answer "how did that sound?" itself, and the
backend is told it does not hear, so it stops telling a student to check her microphone. Off by default: every other
world's prompts stay byte for byte as before. Fakes only: no network, no key.
"""

from __future__ import annotations

import asyncio

import pytest

from live_bridge.backends.openai_client_delegation import NO_EAR_NOTE
from live_bridge.backends.openai_rt import LISTEN_POLICY_LINES, OpenaiBackend, delegation_policy

from .test_openai_client_delegation import TOOLS, delegation_event, msg, rig, script, usage
from .test_openai_frames import Rig

FLAT = [{"type": "function", "name": "show_sequence", "description": "Light up keys in order. More text.", "parameters": {}}]


def _handoff_text(payload: dict) -> str:
    return payload["input"][0]["content"][0]["text"]


def test_off_by_default_policy_and_handoff_unchanged():
    assert OpenaiBackend(protocol="live", delegation="client").listening is False
    off = delegation_policy(FLAT)
    assert off == delegation_policy(FLAT, False)
    assert "cannot hear" not in off and not any(line in off for line in LISTEN_POLICY_LINES)
    assert off.endswith("do not guess its result while it runs.")
    r = rig()
    ev = r.s.config_event("PROMPT", FLAT)
    assert ev["session"]["instructions"] == "PROMPT\n\n" + off
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [msg("ok")]}])

    async def go():
        await r.s.handle(delegation_event("d"))
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    assert NO_EAR_NOTE not in _handoff_text(seen[0])


def test_voice_listening_tells_the_voice_and_the_backend():
    r = rig(listening="voice")
    instr = r.s.config_event("PROMPT", FLAT)["session"]["instructions"]
    pol = instr.split("# Backend work", 1)[1]
    dont = pol.split("Do not generate <|SpawnThinking|> when:", 1)[1].split("\n\n", 1)[0]
    assert LISTEN_POLICY_LINES[0] in dont                     # a "do not delegate" item, with the other two
    assert instr.endswith(LISTEN_POLICY_LINES[1])             # after the closing rule
    assert "- show_sequence: Light up keys in order." in pol  # the tool list is untouched
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [msg("The screen shows G, G, G, E.")]}])

    async def go():
        r.s._cd.on_user_delta("How did that sound?")
        await r.s.handle(delegation_event("d"))
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    text = _handoff_text(seen[0])
    assert text.endswith(NO_EAR_NOTE) and "User: How did that sound?" in text
    assert r.s.config_event("PROMPT", FLAT)["session"]["instructions"] == instr   # stable across calls


def test_voice_listening_on_server_side_delegation():
    ev = Rig(protocol="live", listening="voice").s.config_event("PROMPT", FLAT)["session"]
    assert ev["delegation"]["responses"]["instructions"] == "PROMPT\n\n" + NO_EAR_NOTE
    assert ev["instructions"].endswith(LISTEN_POLICY_LINES[1])
    none = Rig(protocol="live", listening="voice", backend_instructions="none").s.config_event("PROMPT", FLAT)["session"]
    assert none["delegation"]["responses"]["instructions"] == NO_EAR_NOTE
    plain = Rig(protocol="live").s.config_event("PROMPT", FLAT)["session"]
    assert plain["delegation"]["responses"]["instructions"] == "PROMPT"


def test_no_dashes_in_the_new_text():
    for t in (NO_EAR_NOTE, *LISTEN_POLICY_LINES):
        assert "\u2014" not in t and "\u2013" not in t and "--" not in t


def test_listening_validated():
    with pytest.raises(ValueError):
        OpenaiBackend(protocol="live", listening="maybe")
    with pytest.raises(ValueError):
        OpenaiBackend(protocol="realtime", listening="voice")   # Realtime has no separate backend
    assert OpenaiBackend(protocol="live", delegation="client", listening="voice").listening is True
    assert OpenaiBackend(protocol="live", listening="off").listening is False
    assert TOOLS   # the shared fixture still imports
