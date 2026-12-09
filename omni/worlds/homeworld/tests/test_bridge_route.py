# HomeWorld routes the CUW baselines to their local live bridge (ws://127.0.0.1), priced as CUW prices them
import asyncio
import json
import socket
from pathlib import Path

import pytest
from hw_kit import WORLD, settings

from homeworld.runtime.run import build_call
from homeworld.runtime.transports import (BRIDGES, ENDPOINT, LIVE_PATH, PRICE_PER_M, HomeLiveSession, Usage, WallClock,
                                          agent_route, live_usage_usd)
from tau2.voice.audio_native.gemini.live_config import LOCAL_BRIDGE_MODELS

BASELINES = {"gpt-realtime-2.1-medium": 8781, "gpt-live-1-astra-medium": 8782, "gpt-live-1-azastra-medium": 8784, "cascade-a1-open": 8774,
             "cascade-a2-closed": 8775, "qwen3omni-bf16-orfish": 8767}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_gemini_stays_on_google():
    r = agent_route("models/gemini-3.8-live")
    assert r.endpoint == ENDPOINT and not r.bridge and r.prices == PRICE_PER_M and r.spend_tag == "gemini live"
    assert r.health_url is None and r.setup_timeout_s is None
    with pytest.raises(ValueError, match="Google"):
        agent_route("gemini-3.8-live", bridge_port=8775)


@pytest.mark.parametrize("model,port", sorted(BASELINES.items()))
def test_each_baseline_goes_to_its_local_bridge(model, port):
    assert set(BRIDGES) == set(BASELINES) and model in LOCAL_BRIDGE_MODELS
    for name in (model, f"models/{model}"):
        r = agent_route(name)
        assert r.model == model and r.bridge and r.endpoint == f"ws://127.0.0.1:{port}{LIVE_PATH}"
        assert r.health_url == f"http://127.0.0.1:{port}/healthz" and r.setup_timeout_s == 60.0
        assert r.spend_tag == f"{model} live" and set(r.prices) == set(PRICE_PER_M)
    assert agent_route(model, bridge_port=9999).endpoint == f"ws://127.0.0.1:9999{LIVE_PATH}"


def test_an_unknown_model_has_no_route():
    with pytest.raises(ValueError, match="no route"):
        agent_route("gander")  # a bridge model with no HomeWorld price row is never run


def test_bridge_usage_is_priced_like_cuw():
    """The cascades and Qwen3-Omni report USD as AUDIO response units (micro-USD; Qwen3-Omni: characters at 2 USD per
 1M); the GPT bridges report tokens by modality at OpenAI's list prices."""
    micro = {"promptTokenCount": 0, "responseTokenCount": 12345, "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 12345}]}
    for m in ("cascade-a1-open", "cascade-a2-closed"):
        assert live_usage_usd(micro, agent_route(m).prices) == pytest.approx(0.012345)
    assert live_usage_usd(micro, agent_route("qwen3omni-bf16-orfish").prices) == pytest.approx(0.02469)
    rt = {"promptTokenCount": 3000, "promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 1000}, {"modality": "IMAGE", "tokenCount": 1000},
                                                             {"modality": "TEXT", "tokenCount": 1000}],
          "responseTokenCount": 2000, "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 1000}, {"modality": "TEXT", "tokenCount": 1000}]}
    assert live_usage_usd(rt, agent_route("gpt-realtime-2.1-medium").prices) == pytest.approx((32 + 5 + 4 + 64 + 24) * 1000 / 1e6)
    assert live_usage_usd(rt, agent_route("gpt-live-1-astra-medium").prices) == pytest.approx((0.8333 + 0 + 10 + 50 + 50) * 1000 / 1e6)
    assert live_usage_usd(rt) == live_usage_usd(rt, PRICE_PER_M)  # no prices: Gemini 3.8 Live's, as before


def test_offline_call_with_a_bridge_model_builds_its_own_setup(tmp_path):
    ep, world, raw = build_call(WORLD, "home_e03_first_light", settings("video_zoom"), speed=6.0, world_kind="fake", out=str(tmp_path / "r"),
                                name="t_bridge", task_file=None, user_sim="scripted", model="cascade-a2-closed")
    try:
        assert ep.setup_msg["setup"]["model"] == "models/cascade-a2-closed" and ep.settings.model == "models/cascade-a2-closed"
        assert ep.session.route.bridge and ep.session.spend_tag == "cascade-a2-closed live"
        assert ep.session.prices == BRIDGES["cascade-a2-closed"][1]
        assert ep.prompt_meta["agent_route"]["endpoint"] == f"ws://127.0.0.1:8775{LIVE_PATH}"
    finally:
        world.stop()
        raw.close()


def test_a_live_bridge_call_is_refused_before_anything_starts_when_the_bridge_is_down(tmp_path, monkeypatch):
    from tau2.worlds import WorldError

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)  # a bridge call needs no Gemini key
    with pytest.raises(WorldError, match="not up"):
        build_call(WORLD, "home_e03_first_light", settings("video_zoom"), live=True, out=str(tmp_path / "r"), ledger_cap_usd=1e9,
                   model="cascade-a2-closed", bridge_port=_free_port())
    assert not (tmp_path / "r").exists()  # no record folder, no sidecar, no socket


def test_an_unknown_model_is_refused_when_the_call_is_built(tmp_path):
    from tau2.worlds import WorldError

    with pytest.raises(WorldError, match="no route"):
        build_call(WORLD, "home_e03_first_light", settings("video"), out=str(tmp_path / "r"), task_file=None, model="gander")


def test_session_connects_to_a_local_bridge_and_prices_its_usage():
    """A Live wire server on 127.0.0.1 standing in for the bridge: the session opens on the route's URL with the bridge
 key, sends the setup with the bridge model's name and prices the usage it gets with the route's prices."""
    from websockets.asyncio.server import serve

    seen: dict = {}

    async def handler(ws):
        seen["path"] = ws.request.path
        seen["setup"] = json.loads(await ws.recv())
        await ws.send(json.dumps({"setupComplete": {}}))
        await ws.send(json.dumps({"usageMetadata": {"promptTokenCount": 0, "responseTokenCount": 5000,
                                                    "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 5000}]},
                                  "serverContent": {"turnComplete": True}}))
        try:
            await ws.recv()
        except Exception:
            pass

    async def go():
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            route = agent_route("cascade-a2-closed", bridge_port=port)
            s = HomeLiveSession(api_key="local", setup_msg={"setup": {"model": "models/cascade-a2-closed"}}, clock=WallClock(), route=route)
            assert s.wire._setup_timeout_s == 60.0
            await s.start()
            ev = None
            for _ in range(20):
                ev = await s.next_event(1.0)
                if isinstance(ev, Usage):
                    break
            await s.close()
            return ev, s

    ev, s = asyncio.run(go())
    assert seen["path"].startswith(LIVE_PATH + "?key=") and seen["setup"]["setup"]["model"] == "models/cascade-a2-closed"
    assert isinstance(ev, Usage) and live_usage_usd(ev.usage, s.prices) == pytest.approx(0.005)


class _WS:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(json.loads(text))


def _session(route):
    s = HomeLiveSession(api_key="k", setup_msg={"setup": {"model": "m"}}, clock=WallClock(), route=route)
    ws = _WS()
    s.wire._ws, s.wire._accepted = ws, True
    return s, ws


def test_a_bridge_model_gets_tool_and_context_images_as_video_frames():
    """The bridge drops FunctionResponse image parts and clientContent images: for a bridge model each such image also
 goes as a realtimeInput video frame, right before its tool response (CUW's path V). Gemini is unchanged."""
    import base64

    jpeg = b"\xff\xd8zoom\xff\xd9"
    part = {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}
    reply = [{"id": "c1", "name": "zoom", "result": {"ok": True}, "parts": [part]}, {"id": "c2", "name": "list_devices", "result": {}}]

    async def go(route):
        s, ws = _session(route)
        await s.send_tool_responses([dict(r) for r in reply])
        await s.send_context([{"text": "Camera picture"}, part])
        s.wire._ws = None
        return s, ws.sent

    s, sent = asyncio.run(go(agent_route("cascade-a2-closed")))
    assert [next(iter(m)) for m in sent] == ["realtimeInput", "toolResponse", "realtimeInput", "clientContent"]
    assert base64.b64decode(sent[0]["realtimeInput"]["video"]["data"]) == jpeg
    assert sent[1]["toolResponse"]["functionResponses"][0]["parts"] == [part]  # kept for a bridge that learns to read them
    took = s.take_images_as_frames()
    assert [(x["via"], x["call_id"], x["name"]) for x in took] == [("tool_reply", "c1", "zoom"), ("context", None, None)]
    assert s.take_images_as_frames() == []

    s, sent = asyncio.run(go(agent_route("gemini-3.8-live")))
    assert [next(iter(m)) for m in sent] == ["toolResponse", "clientContent"] and s.images_as_frames == []


def test_user_voice_retries_429_and_5xx_with_backoff(monkeypatch):
    import homeworld.runtime.transports as T
    from tau2.user.spoken_lines import SpokenUser

    class Err(Exception):
        def __init__(self, code):
            self.status_code = code

    script = []

    def fake_synth(self, text):
        e = script.pop(0)
        if e is not None:
            raise e
        return b"\x00\x00"

    monkeypatch.setattr(SpokenUser, "_synth", fake_synth)
    monkeypatch.setattr(T.time, "sleep", lambda s: None)
    cls = T.spoken_user_class()
    u = cls.__new__(cls)
    u._custom_synth = None
    script[:] = [Err(429), Err(503), None]
    assert u._synth("hi") == b"\x00\x00" and u.retries == 2
    script[:] = [Err(401)]
    with pytest.raises(Err):
        u._synth("hi")  # not retried
    script[:] = [Err(429)] * 5
    with pytest.raises(Err):
        u._synth("hi")  # four retries, then the error
    assert script == []
