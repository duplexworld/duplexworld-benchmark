# silence policy: the Smart home user follows the shared silence rule (tau2.user.silence), offline only
"""A task with one follow-up request takes its follow-up at the silence nudge (no model call, nothing billed)."""
from __future__ import annotations


def test_one_follow_up_task_takes_its_follow_up_at_the_nudge(tmp_path):
    from test_stage_scoring import _ask_first, _plot, _view

    p = _plot("home_h02_frying_dinner", tmp_path)
    _ask_first(p)  # the user's request at 5 s
    assert p.due(_view(p, 9.0, [])).rule == "note"
    d = p.due(_view(p, 17.0, []))
    assert d.kind == "correct" and d.rule == "follow_up"
    assert any(e["kind"] == "silence_nudge" for e in p.silence.events)


