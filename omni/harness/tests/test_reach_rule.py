# reach rule: unit tests of tau2.scoring.reach
from __future__ import annotations

import pytest

from tau2.scoring import reach as R


@pytest.mark.parametrize("reason,side", [
    ("horizon_wall", R.AGENT), ("horizon_ticks", R.AGENT), ("wall_timeout", R.AGENT), ("tool_cap", R.AGENT),
    ("stall", R.AGENT), ("budget_halt", R.AGENT), ("agent_end_call", R.AGENT), ("user_stop", R.NORMAL),
    ("complete", R.NORMAL), ("fatal", R.OURS), ("infrastructure_error", R.OURS), ("bridge_failed", R.OURS),
    ("setup_failed", R.OURS), ("capture_gap", R.OURS), ("gemini_1011", R.OURS), (None, R.UNKNOWN), ("", R.UNKNOWN),
    ("user_failed", R.OURS), ("user_audio_failed", R.OURS), ("error: ValueError: x", R.OURS), ("cut_short_1011", R.OURS),
    ("max_call_s", R.AGENT), ("stalled", R.AGENT), ("maya_end", R.UNKNOWN), ("user_end", R.NORMAL), ("turn_cap", R.AGENT),
    ("ladder_exhausted", R.NORMAL), ("budget", R.AGENT), ("wall_cap", R.AGENT),
])
def test_classify_end(reason, side):
    assert R.classify_end(reason).side == side


def test_fatal_flag_wins():
    assert R.classify_end("horizon_wall", fatal=True).void
    assert R.classify_end("user_stop", detail="closed by the server (code 1011)").void


def test_unreached_is_a_no_with_the_note():
    end = R.classify_end("horizon_wall", t_s=600.0)
    it = R.item("R3", "cue", reached=False, end=end)
    assert it["verdict"] == R.NO and it["not_reached"]
    assert it["note"].startswith("not reached: the call ended at the time cap (600.0 s) before this cue")
    st = R.item("ST3", "stage", reached=False, end=end)
    assert st["note"].endswith("before this stage")


def test_conditional_stays_na():
    it = R.item("R2", "cue", applies=False, note="not part of this task: no such cue")
    assert it["verdict"] == R.NA and not it["not_reached"]


def test_headline_full_count():
    end = R.classify_end("tool_cap")
    items = [R.item("ST1", "stage", passed=True), R.item("ST2", "stage", passed=True),
             R.item("ST3", "stage", reached=False, end=end),
             R.item("R1", "cue", passed=True), R.item("R2", "cue", reached=False, end=end),
             R.item("R3", "cue", applies=False)]
    b = R.reach_block(end, items)
    assert not b["void"]
    h = b["headline"]
    assert (h["all_stages"], h["all_rubrics"], h["both"]) == (False, False, False)
    assert (h["stages_held"], h["stages"], h["rubrics_yes"], h["rubrics"]) == (2, 3, 1, 2)
    assert h["not_reached"] == ["ST3", "R2"] and h["rubrics_na"] == ["R3"]
    assert R.check_block(b) == []


def test_our_side_is_void_and_left_out_of_rates():
    ours = R.reach_block(R.classify_end("fatal"), [R.item("ST1", "stage", passed=True)])
    good = R.reach_block(R.classify_end("user_stop"), [R.item("ST1", "stage", passed=True),
                                                         R.item("R1", "cue", passed=True)])
    late = R.reach_block(R.classify_end("horizon_wall"), [R.item("ST1", "stage", reached=False,
                                                                  end=R.classify_end("horizon_wall"))])
    assert ours["void"] and ours["void_reasons"]
    r = R.rates([ours, good, late, None])
    assert (r["calls"], r["void"], r["counted"]) == (3, 1, 2)
    assert r["all_stages"] == [1, 2] and r["both"] == [1, 2] and r["not_reached_no"] == 1


def test_world_void_reasons():
    b = R.reach_block(R.classify_end("user_stop"), [R.item("ST1", "stage", passed=True)],
                      void_reasons=["R1: harness failure"])
    assert b["void"] and b["void_reasons"] == ["R1: harness failure"]


def test_gate_catches_unreached_na():
    b = R.reach_block(R.classify_end("horizon_wall"), [R.item("ST1", "stage", passed=True)])
    b["items"].append({"id": "R2", "kind": "cue", "verdict": "n/a", "not_reached": False, "note": "n/a, never reached"})
    b["items"].append({"id": "R3", "kind": "cue", "verdict": "n/a", "not_reached": True, "note": ""})
    probs = R.check_block(b)
    assert any("R2" in p for p in probs) and any("R3" in p for p in probs)
    ours = R.reach_block(R.classify_end("fatal"), [])
    ours["void"] = False
    assert any("not void" in p for p in R.check_block(ours))


def test_marks():
    end = R.classify_end("horizon_wall", t_s=600.0)
    assert "not reached" in R.mark(R.item("R1", "cue", reached=False, end=end))
    assert "n/a" in R.mark(R.item("R1", "cue", applies=False))
    assert "VOID" in R.void_flag(R.reach_block(R.classify_end("fatal"), []))
