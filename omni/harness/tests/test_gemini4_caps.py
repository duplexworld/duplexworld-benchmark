"""gemini-4-live: the capability row, its setup validation and the IN_PROGRESS rule for the agent's turn."""
from __future__ import annotations

import pytest

from tau2.orchestrator.calc_inbox import InboxItem
from tau2.orchestrator.calc_orchestrator import AdapterActivity
from tau2.voice.audio_native.gemini.live_config import GEMINI_MODEL_CAPS, model_caps, validate_for


def test_gemini_4_live_row_is_exact_and_nonblocking_only():
    c4 = model_caps("models/gemini-4-live")
    assert "gemini-4-live" in GEMINI_MODEL_CAPS and "gemini-3.8-live" in GEMINI_MODEL_CAPS
    assert c4.thinking == "level" and c4.thinking_levels == ("MINIMAL", "LOW", "MEDIUM", "HIGH")
    assert c4.behaviors == {"NON_BLOCKING"} and c4.scheduling is False and c4.idle_signal == "interaction_status"
    with pytest.raises(ValueError, match="no Gemini Live capability row"):
        model_caps("gemini-4-live-preview")


def _setup4(level="HIGH", behavior="NON_BLOCKING"):
    gen = {"responseModalities": ["AUDIO"]}
    if level:
        gen["thinkingConfig"] = {"thinkingLevel": level}
    decl = {"name": "f"}
    if behavior:
        decl["behavior"] = behavior
    return {"setup": {"model": "models/gemini-4-live", "generationConfig": gen, "tools": [{"functionDeclarations": [decl]}]}}


def test_gemini_4_live_validation():
    c4 = model_caps("gemini-4-live")
    validate_for(_setup4(), c4)
    for bad, word in ((_setup4(level=None), "thinkingLevel"), (_setup4(level="XHIGH"), "thinkingLevel"),
                      (_setup4(behavior="BLOCKING"), "BLOCKING")):
        with pytest.raises(ValueError, match=word):
            validate_for(bad, c4)
    b = _setup4()
    b["setup"]["generationConfig"]["thinkingConfig"]["thinkingBudget"] = 10
    with pytest.raises(ValueError, match="thinkingBudget"):
        validate_for(b, c4)


def _tc(seq, t, status):
    return InboxItem(t_mono=t, t_posted=t, seq=seq, source="adapter", kind="turn_complete",
                     payload={"interaction_status": status} if status else {})


def test_in_progress_opens_the_interaction_and_idle_or_plain_closes_it():
    """turnComplete + IN_PROGRESS is not the end of the agent's turn; IDLE and the plain turnComplete are."""
    act = AdapterActivity()
    act.observe(_tc(1, 1.0, "IN_PROGRESS"))
    assert act.interaction_open and act.agent_turn_complete_t is None
    act.observe(_tc(2, 2.0, "IN_PROGRESS"))
    assert act.interaction_open
    act.observe(_tc(3, 3.0, "IDLE"))
    assert not act.interaction_open and act.agent_turn_complete_t == 3.0
    act.observe(_tc(4, 4.0, "IN_PROGRESS"))
    act.observe(_tc(5, 5.0, None))
    assert not act.interaction_open and act.agent_turn_complete_t == 5.0
