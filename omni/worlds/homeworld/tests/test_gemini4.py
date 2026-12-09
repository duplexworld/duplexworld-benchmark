"""Gemini 4 Live rules in the world's own client: route, thinking HIGH, NON_BLOCKING only, no scheduling on the wire, thinking billed as text out."""
import asyncio

import pytest

from homeworld.runtime import transports as T
from homeworld.runtime.settings import CallSettings, live_setup

TOOLS = [{"name": "set_power", "description": "d", "parameters": {"type": "object", "properties": {}}, "background": False}]


class _Wire:
    def __init__(self, *a):
        self.sent = []

    async def _send_json(self, obj, guard=None):
        self.sent.append(obj)
        return 0.0


def _session(model):
    route = T.agent_route(model)
    s = T.HomeLiveSession(api_key="x", setup_msg={}, clock=T.WallClock(), route=route, wire_factory=lambda *a: _Wire())
    return s


def test_route_is_google_with_text_rate_thinking():
    r = T.agent_route("models/gemini-4-live")
    assert not r.bridge and not r.scheduling and r.thinking_level == "HIGH" and r.prices["thinking"] == 4.50
    assert T.agent_route("gemini-3.8-live").scheduling and T.agent_route("gemini-3.8-live").prices["thinking"] == 12.00


def test_no_prefix_fallback():
    with pytest.raises(ValueError):
        T.agent_route("gemini-4-live-x")


def test_setup_thinking_high_and_non_blocking_only():
    cs = CallSettings(model="models/gemini-4-live")
    g = live_setup(cs, TOOLS, "sys")["setup"]
    assert g["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "HIGH"}
    assert {f["behavior"] for t in g["tools"] for f in t["functionDeclarations"]} == {"NON_BLOCKING"}
    old = live_setup(CallSettings(), TOOLS, "sys")["setup"]
    assert "thinkingConfig" not in old["generationConfig"]


def test_tool_response_has_no_scheduling_for_gem4_and_keeps_it_for_38():
    for model, want in (("gemini-4-live", False), ("gemini-3.8-live", True)):
        s = _session(model)
        asyncio.run(s.send_tool_responses([{"id": "1", "name": "set_power", "result": {"ok": True}, "scheduling": "SILENT"}]))
        fr = s.wire.sent[-1]["toolResponse"]["functionResponses"][0]
        assert ("scheduling" in fr) is want


def test_thinking_tokens_billed_as_text_out():
    u = {"promptTokenCount": 0, "responseTokenCount": 0, "thoughtsTokenCount": 1_000_000}
    assert T.live_usage_usd(u, T.agent_route("gemini-4-live").prices) == pytest.approx(4.50)
    assert T.live_usage_usd(u, T.agent_route("gemini-3.8-live").prices) == pytest.approx(12.00)


def test_in_progress_is_busy_not_idle():
    """turnComplete + IN_PROGRESS (the lead-in is over, the tool call follows 1.5 to 2.5 s later): busy like an open tool call; only IDLE ends the turn."""
    from types import SimpleNamespace

    from homeworld.runtime.episode import HomeEpisode

    s = _session("gemini-4-live")
    s._on_message(1.0, {"serverContent": {"turnComplete": True, "interactionStatus": "IN_PROGRESS"}})
    assert s.in_progress is True
    ev = []
    while not s.queue.empty():
        ev.append(s.queue.get_nowait())
    assert [getattr(e, "kind", None) for e in ev if isinstance(e, T.OtherEvent)] == ["interaction_status"]
    ep = SimpleNamespace(pending_calls={}, gen_open=False, reply_owed=None, session=s, last_activity_t=0.0, _user_gap=lambda: 0.4)
    ep.session.play_end = 0.0
    assert HomeEpisode.assistant_idle(ep, 100.0) is False   # busy: no reply timer however long it has been quiet
    s._on_message(2.0, {"serverContent": {"turnComplete": True, "interactionStatus": "IDLE"}})
    assert s.in_progress is False
    assert HomeEpisode.assistant_idle(ep, 100.0) is True
