# the VOID rules, one test per cause (src/call/void_rules.py), 
"""Offline, nothing billed. Ported in shape from the original Midtown world ``tests/test_void_rules_nyc.py``; rule 2 is provider neutral."""
import pytest

from pedestrianworld.call import void_rules as V
from tau2.scoring import reach as R


@pytest.mark.parametrize("info,void", [
    ({"code": 1006}, True),                                        # Gemini Live: abnormal drop
    ({"code": 1011}, True),                                        # Gemini Live: server internal error
    ({"code": None, "reason": "no close frame received"}, True),   # a dropped websocket (GPT Live bridge)
    ({"code": 1006, "reason": "bridge socket dropped"}, True),
    ({"kind": "error", "error": "the model errored"}, True),       # GPT Live: an error event
    ({"status": 503, "reason": "bad gateway"}, True),              # a provider 5xx
    ({"code": 1000, "reason": "agent hung up", "by": "agent"}, False),   # a normal close after the agent hangs up: the agent's
    ({"code": 1001}, False),
    ({"code": 1008, "reason": "policy"}, False),
])
def test_rule_2_the_close_is_judged_for_either_provider(info, void):
    assert V.close_rule(info)["void"] is void


def test_rule_1_an_undelivered_fixed_line_voids_a_normal_end_only():
    pend = [("walk_end_3", "Okay, I'm at the corner."), ("goodbye", "Bye!")]
    assert V.decide(end_kind="normal", pending=pend)["void"]
    assert "walk_end_3" in V.decide(end_kind="normal", pending=pend)["reasons"][0]
    assert not V.decide(end_kind="time_out", pending=pend)["void"]       # ran out of time: the agent's
    assert not V.decide(end_kind="normal", pending=[("goodbye", "Bye!")])["void"]


def test_rule_1_a_card_due_and_never_shown_voids():
    cards = [{"id": "friend_msg", "t": 40.0, "t_end": 52.0}]
    shown = [{"cards": [{"id": "friend_msg"}]}]
    assert V.decide(end_kind="normal", cards=cards, frames=[{"cards": []}], end_t=120.0)["void"]
    assert not V.decide(end_kind="normal", cards=cards, frames=shown, end_t=120.0)["void"]
    assert not V.decide(end_kind="normal", cards=cards, frames=[], end_t=42.0)["void"]     # due within GRACE_S of the end


def test_rule_3_a_picture_gap_over_5_s_voids_a_voice_call_not_a_text_call():
    ts = [float(i) for i in range(30)] + [37.0, 38.0]
    assert V.frame_gap_rule(ts, 40.0) and "8.0 s" in V.frame_gap_rule(ts, 40.0)
    assert V.frame_gap_rule(ts, 40.0, text_mode=True) is None
    assert V.frame_gap_rule([float(i) for i in range(60)], 60.0) is None


def test_rule_3_the_microphone_lag_voids():
    assert V.latency_rule({"mic": {"lag_max_s": 4.2}, "loop": {"stall_max_s": 0.1}}) and V.latency_rule({"mic": {"lag_max_s": 0.2}, "loop": {"stall_max_s": 3.5}})
    assert V.latency_rule({"mic": {"lag_max_s": 1.0}, "loop": {"stall_max_s": 0.1}}) is None
    assert V.latency_rule(None) is None


def test_rule_4_our_own_error_voids_and_a_spend_stop_is_ours_too():
    assert V.decide(end_kind="error", error="TTS failed")["void"]
    assert R.classify_end("harness_error", fatal=True).void
    assert R.classify_end("spend_stop", detail="void: our spend stop at 3.0 USD").void
    assert not R.classify_end("max_call_s").void and not R.classify_end("tool_cap").void
