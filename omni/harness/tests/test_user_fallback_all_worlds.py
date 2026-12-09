"""The gate that keeps every world's user simulator on one fallback model .

It scans every world under ``../worlds`` (archives ending in ``_old`` and folders without ``config/world.yaml`` are
skipped) and fails when a config names a user fallback other than ``tau2.user.fallback.MODEL`` (a ``fallback_model``
key, or an entry after the first of an ``llm``, ``aux_llm`` or ``decision_llm`` chain), or uses it with no price.

The shared helpers are tested offline here too: the fallback's arguments, and which errors are transient.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tau2.user import fallback as F

HARNESS = Path(__file__).resolve().parents[1]
WORLDS_DIR = HARNESS.parent / "worlds"
WORLDS = sorted(p for p in WORLDS_DIR.iterdir()
                if p.is_dir() and (p / "config" / "world.yaml").is_file() and not p.name.endswith("_old")) \
    if WORLDS_DIR.is_dir() else []


def test_policy_constants():
    assert F.MODEL == "azure/gpt-5.6-luna" and F.EFFORT == "none"
    assert (F.PRICE["in_per_mtok"], F.PRICE["cached_per_mtok"], F.PRICE["out_per_mtok"]) == (0.22, 0.22, 1.32)


def test_args_for_fallback_keeps_limits_and_drops_the_rest():
    primary = {"reasoning_effort": "none", "temperature": 0.0, "timeout": 12.0, "num_retries": 1, "hedge_after_s": 3.0,
               "api_base": "https://speech-ai-eu2-resource.services.ai.azure.com", "max_completion_tokens": 800}
    assert F.args_for_fallback(primary) == {"timeout": 12.0, "num_retries": 1, "max_completion_tokens": 800,
                                            "reasoning_effort": "none"}
    assert F.spec({"model": "azure/responses/gpt-6-luna"}) == {"model": F.MODEL, "args": {"reasoning_effort": "none"}}


def test_transient_errors():
    class Timeout(Exception):
        pass

    class Status(Exception):
        def __init__(self, code):
            super().__init__(code)
            self.status_code = code

    assert F.transient(Timeout()) and F.transient(TimeoutError())
    assert all(F.transient(Status(c)) for c in (408, 429, 500, 503))
    assert not any(F.transient(Status(c)) for c in (400, 401, 403, 404))
    assert not F.transient(RuntimeError("x")) and F.transient(504) and not F.transient(None)


def test_fallback_problems_flags_old_fallbacks_and_missing_prices():
    old = {"user": {"llm": [{"model": "azure/responses/gpt-6-luna"}, {"model": "azure/responses/gpt-6-astra"}]}}
    assert len(F.fallback_problems(old)) == 1
    unpriced = {"user": {"model": "azure/responses/gpt-6-luna", "fallback_model": F.MODEL}}
    assert "no prices table" in F.fallback_problems(unpriced)[0]
    assert F.fallback_problems(unpriced, priced_in_code=True) == []
    ok = {"user": {"aux_llm": [{"model": "x"}, {"model": F.MODEL}], "prices": {F.MODEL: {}}}}
    assert F.fallback_problems(ok) == []
    single = {"user": {"llm": {"model": "azure/gpt-5.6-luna"}, "decision_llm": [{"model": "azure/gpt-5.6-luna"}]}}
    assert F.fallback_problems(single) == []  # a primary, not a fallback


def test_worlds_found():
    if not WORLDS:
        pytest.skip("no worlds folder beside the harness")
    assert {"homeworld", "computeruseworld", "pedestrianworld", "minecraftworld", "drivingworld"} <= {w.name for w in WORLDS}


@pytest.mark.parametrize("world", [w for w in WORLDS if True], ids=lambda w: w.name)
def test_world_user_fallback_is_the_shared_one(world: Path) -> None:
    problems = F.check_world_config(world)
    assert not problems, "\n".join(problems)
