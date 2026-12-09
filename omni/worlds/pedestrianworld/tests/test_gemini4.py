# Gemini 4 Live rules in Pedestrian World's own client
import asyncio

import pytest

from pedestrianworld.call import transports as T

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
    from pedestrianworld.runtime.run import live_setup

    cfg = {"voice": "Kore", "media_resolution": "MEDIA_RESOLUTION_HIGH", "compression": {"trigger_tokens": 110000, "target_tokens": 60000}}
    g = live_setup(cfg, "models/gemini-4-live", TOOLS, "sys")["setup"]
    assert g["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "HIGH"}
    assert {f["behavior"] for t in g["tools"] for f in t["functionDeclarations"]} == {"NON_BLOCKING"}
    old = live_setup(cfg, "models/gemini-3.8-live", TOOLS, "sys")["setup"]
    assert "thinkingConfig" not in old["generationConfig"]
    assert {f["behavior"] for t in old["tools"] for f in t["functionDeclarations"]} == {"BLOCKING"}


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
    from types import SimpleNamespace

    from pedestrianworld.call.episode import Episode

    s = _session("gemini-4-live")
    s.play_end = 0.0
    s._on_message(1.0, {"serverContent": {"turnComplete": True, "interactionStatus": "IN_PROGRESS"}})
    assert s.in_progress is True
    ep = SimpleNamespace(agent_speaking=False, session=s, pending_calls=0)
    assert Episode.agent_quiet(ep, 100.0) is False
    s._on_message(2.0, {"serverContent": {"turnComplete": True, "interactionStatus": "IDLE"}})
    assert s.in_progress is False and Episode.agent_quiet(ep, 100.0) is True
