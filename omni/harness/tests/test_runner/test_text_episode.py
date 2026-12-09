# text mode helpers (frame choice, tool replies, the image budget, oracle calls, stop tokens, options)
"""Offline checks of ``tau2.runner.text_episode``: no VM, no model, no billed call."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tau2.runner.text_episode import (
    RUNAWAY_TOOL_CALLS,
    TEXT_AGENT_NOTE,
    TEXT_LABEL,
    TEXT_USER_NOTE,
    TextOptions,
    agent_tools_for_text,
    keep_newest_images,
    options_from_args,
    oracle_calls,
    select_frames,
    split_stop,
    text_tool_reply,
    _parse_args,
)


def _f(seq: int, t: float) -> SimpleNamespace:
    return SimpleNamespace(seq=seq, t_resp=t)


# ---------------------------------------------------------------------------------------------- frames
def test_select_frames_newest_plus_two_earlier_since_last_turn():
    frames = [_f(i, float(i)) for i in range(1, 11)]
    got = select_frames(frames, since_t=4.0, n=3)
    assert [f.seq for f in got][-1] == 10
    assert len(got) == 3
    assert all(f.t_resp > 4.0 for f in got)
    assert [f.seq for f in got] == sorted(f.seq for f in got)


def test_select_frames_keeps_the_newest_even_when_nothing_is_new():
    frames = [_f(1, 1.0), _f(2, 2.0)]
    assert [f.seq for f in select_frames(frames, since_t=5.0, n=3)] == [2]


def test_select_frames_all_when_few_and_none_when_empty():
    frames = [_f(2, 2.0), _f(1, 1.0)]
    assert [f.seq for f in select_frames(frames, since_t=None, n=3)] == [1, 2]
    assert select_frames([], since_t=None) == []
    assert [f.seq for f in select_frames(frames, since_t=None, n=1)] == [2]


# ---------------------------------------------------------------------------------------------- tool replies
class _Ops:
    def agent_receipt(self, name, result):
        return (result or {}).get("receipt")


def test_completed_reply_is_the_world_receipt_only():
    rec = SimpleNamespace(name="impress_save", state=SimpleNamespace(value="COMPLETED"),
                          result={"receipt": "Saved.", "secret": "the cell says 42"})
    body = text_tool_reply(rec, world_ops=_Ops())
    assert body == {"status": "completed", "action": "impress_save", "receipt": "Saved."}


def test_failed_reply_goes_through_the_adapters_failed_body():
    seen = {}

    def failed_body(name, code, *, effect_unknown, error_text):
        seen.update(name=name, code=code, unknown=effect_unknown, text=error_text)
        return {"status": "failed", "action": name, "reason": code, "detail": "x"}

    rec = SimpleNamespace(name="focus_window", state=SimpleNamespace(value="FAILED"), error_code="not_found",
                          effect_unknown=False, error="no window")
    body = text_tool_reply(rec, failed_body=failed_body)
    assert body["reason"] == "not_found" and seen == {"name": "focus_window", "code": "not_found",
                                                      "unknown": False, "text": "no window"}


def test_unfinished_record_is_a_timeout_with_unknown_effect():
    rec = SimpleNamespace(name="impress_save", state=SimpleNamespace(value="STARTED"))
    body = text_tool_reply(rec)
    assert body["status"] == "failed" and body["reason"] == "timeout" and "not known" in body["detail"]


# ---------------------------------------------------------------------------------------------- tools and images
def test_text_tools_are_the_action_tools_with_texts_unchanged():
    tools = [{"name": "focus_window", "description": "d1"}, {"name": "cancel_pending", "description": "d2"},
             {"name": "zoom", "description": "d3"}, {"name": "secret", "description": "d4"}]
    routes = {"focus_window": "action", "cancel_pending": "host", "zoom": "perception"}
    got = agent_tools_for_text(tools, lambda n: n in routes, routes.get)
    assert got == [{"name": "focus_window", "description": "d1"}]


def _img(i):
    return {"type": "image_url", "image_url": {"url": f"data:{i}"}}


def test_keep_newest_images_drops_old_images_and_empty_messages():
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": [{"type": "text", "text": "hi"}, _img(1), _img(2)]},
            {"role": "user", "content": [_img(3)]},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": [_img(4), _img(5)]}]
    got = keep_newest_images(msgs, 3)
    urls = [p["image_url"]["url"] for m in got if isinstance(m["content"], list) for p in m["content"]
            if p["type"] == "image_url"]
    assert urls == ["data:3", "data:4", "data:5"]
    assert got[1]["content"] == [{"type": "text", "text": "hi"}]  # text kept, images gone
    assert len(got) == 5
    got2 = keep_newest_images(msgs, 2)
    assert len(got2) == 4  # the image-only message with image 3 is dropped
    assert msgs[2]["content"] == [_img(3)]  # the input is not changed


# ---------------------------------------------------------------------------------------------- oracle, stop, options
def test_oracle_calls_in_stage_order():
    doc = {"stages": [{"id": "ST1", "oracle": [{"tool": "a", "args": {"x": 1}}]},
                      {"id": "ST2", "oracle": [{"tool": "b"}, {"tool": "c", "args": {}}]}]}
    assert oracle_calls(doc) == [("ST1", "a", {"x": 1}), ("ST2", "b", {}), ("ST2", "c", {})]


@pytest.mark.parametrize("text,words,token", [
    ("Thanks, bye. ###STOP###", "Thanks, bye.", "###STOP###"),
    ("###STOP###", "", "###STOP###"),
    ("All good", "All good", None),
    (None, "", None),
    ("hmm ###OUT-OF-SCOPE### trailing", "hmm", "###OUT-OF-SCOPE###"),
])
def test_split_stop(text, words, token):
    assert split_stop(text) == (words, token)


def test_options_and_constants():
    a = _parse_args(["--world", "w", "--scenario", "s", "--save-to", "n", "--agent", "oracle",
                     "--agent-reasoning", "medium"])
    o = options_from_args(a)
    assert o.agent == "oracle" and o.settings == ["zoom=false"] and o.agent_args["reasoning_effort"] == "medium"
    with pytest.raises(ValueError):
        TextOptions(world="w", scenario="s", name="n", agent="gemini")
    with pytest.raises(ValueError):
        TextOptions(world="w", scenario="s", name="a/b")
    assert TEXT_LABEL == "text" and RUNAWAY_TOOL_CALLS is None  # no tool call limit, only the horizon
    for note in (TEXT_AGENT_NOTE, TEXT_USER_NOTE):
        assert "—" not in note and "–" not in note and "--" not in note


def test_builder_refuses_an_unknown_stop_after():
    from tau2.runner import build_calc

    with pytest.raises(ValueError):
        build_calc._build(None, None, None, None, None, None, None, None, stop_after="B9")


def test_turn_note_is_on_unless_left_out():
    """the note is on by default;
 --no-turn-note leaves it out, and --turn-note is still accepted so older commands work."""
    from tau2.runner.text_episode import TEXT_AGENT_TURN_NOTE

    base = ["--world", "w", "--scenario", "s", "--save-to", "n"]
    assert options_from_args(_parse_args(base)).turn_note is True
    assert options_from_args(_parse_args(base + ["--turn-note"])).turn_note is True
    assert options_from_args(_parse_args(base + ["--no-turn-note"])).turn_note is False
    assert "--" not in TEXT_AGENT_TURN_NOTE and "—" not in TEXT_AGENT_TURN_NOTE


def test_another_scenarios_unreadable_file_is_skipped_but_the_calls_own_fails(monkeypatch):
    """a scenario file being written (no number yet) must not stop another scenario's call."""
    import tau2.desktop.call as dc
    from tau2.desktop import scenario_task
    from tau2.worlds import WorldError

    docs = {"good": {"scenario": 7}, "bad": None}

    def doc_of(world, sid):
        if docs[sid] is None:
            raise WorldError(f"{sid}: a scenario file names its number")
        return docs[sid]

    monkeypatch.setattr(scenario_task, "enabled", lambda call: True)
    monkeypatch.setattr(dc, "scenario_ids", lambda world: ["bad", "good"])
    monkeypatch.setattr(dc, "_scenario_doc", doc_of)
    monkeypatch.setattr(dc, "scenario_key", lambda doc: str(doc["scenario"]))
    other = SimpleNamespace(name="w", world=None, scenario="good")
    assert scenario_task.scenario_seeds(other, {}) == {"7": "good"}
    own = SimpleNamespace(name="w", world=None, scenario="bad")
    with pytest.raises(WorldError):
        scenario_task.scenario_seeds(own, {})


def test_text_calls_book_an_uncapped_ledger_beside_the_voice_one():
    """text calls are not budgeted; their caps are off, every other budget field is the voice one."""
    from tau2.runner.text_episode import _UncappedLedger

    class B:
        ledger_cap_runs = 360
        ledger_cap_usd = 330.0
        per_call_cap_usd = 20.0

    u = _UncappedLedger(B())
    assert u.ledger_cap_runs is None and u.ledger_cap_usd == float("inf") and u.per_call_cap_usd == 20.0
