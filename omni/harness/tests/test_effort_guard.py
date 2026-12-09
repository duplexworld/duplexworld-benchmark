"""The effort guard stops any user-side request that is not at its required reasoning effort (no network)."""
import pytest

from tau2.utils import effort_guard as g


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("DWO_EFFORT_GUARD_NO_KILL", "1")
    monkeypatch.setattr(g, "TRIP_LOG", tmp_path / "trips.jsonl")


def stops(body):
    try:
        g.check_request(body)
        return False
    except g.EffortGuardError:
        return True


def test_luna_must_be_none():
    assert not stops({"model": "gpt-6-luna", "reasoning": {"effort": "none"}})
    assert not stops({"model": "gpt-6-luna", "reasoning_effort": "none"})
    assert stops({"model": "gpt-6-luna"})  # the drop_params case: no reasoning field at all
    assert stops({"model": "gpt-6-luna", "reasoning": {"effort": "medium"}})
    assert stops({"model": "gpt-6-luna", "reasoning": {"effort": "low"}})


def test_unguarded_models_pass():
    assert not stops({"model": "gpt-6-astra", "reasoning": {"effort": "medium"}})
    assert not stops({"model": "gpt-5.6-luna"})
    assert not stops({"input": "no model"})


def test_reply_with_reasoning_at_none_stops():
    with pytest.raises(g.EffortGuardError):
        g.check_response("gpt-6-luna", "none", {"usage": {"output_tokens_details": {"reasoning_tokens": 5}}})
    g.check_response("gpt-6-luna", "none", {"usage": {"output_tokens_details": {"reasoning_tokens": 0}}})


def test_keep_effort_adds_the_allow_list():
    kw = g._keep_effort({"model": "azure/responses/gpt-6-luna", "reasoning_effort": "none"})
    assert kw["allowed_openai_params"] == ["reasoning_effort"]
    kw = g._keep_effort({"model": "azure/responses/gpt-6-astra", "reasoning_effort": "medium"})
    assert "allowed_openai_params" not in kw
