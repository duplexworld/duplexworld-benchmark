# ComputerUseWorld's tool-call caps (harness tau2.worlds.tool_caps)
"""The world takes the harness defaults (80 calls in all, 20 per tool, zoom a tool like any other) and lists no
exceptions; the lab adapter reads them from this world's config/world.yaml; the record's words name the end reason.
The dispatch behaviour itself is tested in harness tests/test_calcworld/adapter/test_tool_caps.py and, end to end on
the all-fake stack, tests/test_calcworld/smoke/test_tool_cap_smoke.py."""

from pathlib import Path

from tau2.worlds import tool_caps as tc

WORLD = Path(__file__).resolve().parents[1]


def test_the_world_block_is_valid_and_has_no_exceptions():
    block = tc.world_block(WORLD)
    assert block == {"per_tool_exceptions": {}}
    assert tc.check_block(block) == []
    lim = tc.limits_for_world(WORLD)
    assert (lim.total, lim.per_tool) == (80, 20)
    for tool in ("zoom", "run_in_terminal", "audacity_apply_effect"):
        assert lim.limit_for(tool) == 20


def test_the_lab_adapter_reads_this_world():
    from types import SimpleNamespace

    from tau2.voice.audio_native.gemini.calc_adapter import CalcGeminiAdapter

    # the loaded calc config's source_path is this world's config/world.yaml (a full load needs a scenario)
    lim = CalcGeminiAdapter.tool_cap_limits(SimpleNamespace(source_path=WORLD / "config" / "world.yaml"))
    assert (lim.total, lim.per_tool, dict(lim.per_tool_exceptions)) == (80, 20, {})


def test_the_end_reason_has_words():
    from computeruseworld.scoring.calllog import END_WORDS
    from tau2.demo.record import END_LABELS

    assert END_WORDS["tool_cap"] == "it reached the tool-call cap"
    assert END_LABELS["tool_cap"] == "tool-call limit reached"


def test_a_refused_call_reads_as_a_receipt():
    assert tc.refusal_text("zoom", 20) == "Not done: zoom has reached its limit of 20 uses in this call."
