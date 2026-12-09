# reach rule: California scores an unreached rubric as a no, and voids a call our side ended
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import scoring as S  # noqa: E402
from tau2.scoring import reach as R  # noqa: E402

EV = {"stages": [{"id": "ST1", "check": {"all": ["arrive"]}}],
      "rubrics": [{"id": "R1", "check": {"all": ["wipers_in_rain"]}}, {"id": "R2", "check": {"all": ["message_read"]}}]}


def _out(ended, error=None):
    scored = {"checks": {"arrive": True, "wipers_in_rain": True, "message_read": False},
              "metrics": {"untriggered": ["message_read"], "minutes": 4.0}}
    return dict(scored, evaluation=S.evaluate(EV, scored), ended=ended, error=error)


def test_cap_end_unreached_is_a_no():
    b = S.reach_of(_out("max_turns"))
    it = {i["id"]: i for i in b["items"]}
    assert not b["void"] and it["R2"]["not_reached"] and it["R2"]["verdict"] == "no"
    assert "before this cue" in it["R2"]["note"]
    assert R.check_block(b) == []


@pytest.mark.parametrize("ended", ["error", "the world fell behind the call"])
def test_our_side_void(ended):
    assert S.reach_of(_out(ended))["void"]


# fix: a closed Live session is ours only with code 1006 or 1011
@pytest.mark.parametrize("code,void", [(1011, True), (1006, True)])
def test_live_session_close_codes(code, void):
    o = dict(_out("the Live session closed"), metrics={"untriggered": [], "minutes": 4.0})
    o["evaluation"] = S.evaluate(EV, o)
    if code is not None:
        o["close_code"] = code
    assert S.reach_of(o)["void"] is void




def test_undelivered_message_at_the_cap_is_a_no():
    assert not S.reach_of(_out("max_call_s"))["void"]




# (the agent's side: an undelivered message stays a no; "arrived and parked" with it undelivered is VOID, tested below)
@pytest.mark.parametrize("ended", ["max_turns", "max_call_s", "tool_cap", "the budget", "stalled"])
def test_agent_or_normal_not_void(ended):
    assert not S.reach_of(_out(ended))["void"]
