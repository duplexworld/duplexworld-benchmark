# ported from worlds/homeworld/src/runtime/transports.py (working tree, sha256 7dbbb475a09f5e8f...): the Live session over the harness wire, the bridge routes and prices, the clocks, the retrying spoken user; names kept
"""Clocks and the Gemini Live session of a Smart home world call.

``HomeLiveSession`` wraps the harness's ``LiveWireSession`` (connect, reader, close reused unchanged) in a subclass
that also sends ``clientContent`` turns (the harness's calc session refuses them by rule G24). Frames go as
``realtimeInput.video`` with a per-message ``mediaResolution`` object. Tool responses: one final
``functionResponse`` per call, ``scheduling`` at the FunctionResponse level, never an interim ``willContinue`` ack.
``wire_factory`` swaps the socket for the offline fake (``fake_live.FakeLiveWire``).

``agent_route`` picks where the assistant runs: Gemini 3.8 Live on Google's endpoint, or one of the CUW baselines
(``BRIDGES``) on the local live bridge, which speaks the same wire protocol on ``ws://127.0.0.1:<port>``. The route
also carries the prices its usage is billed at.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

LIVE_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
ENDPOINT = "wss://generativelanguage.googleapis.com" + LIVE_PATH
MODEL = "models/gemini-3.8-live"
PRICE_PER_M = {"audio_in": 3.00, "image_in": 1.00, "text_in": 0.75, "text_out": 4.50, "audio_out": 12.00, "thinking": 12.00}
# Gemini 4 Live: the same list prices as Gemini 3.8 Live, but
# thinking tokens bill as output text (4.50), thinkingConfig.thinkingLevel HIGH sent explicitly, tools NON_BLOCKING only and no
# FunctionResponse.scheduling. Exact name only, never a prefix match.
GEM4_MODEL = "gemini-4-live"
GEM4_THINKING_LEVEL = "HIGH"
PRICE_PER_M_GEM4 = {"audio_in": 3.00, "image_in": 1.00, "text_in": 0.75, "text_out": 4.50, "audio_out": 12.00, "thinking": 4.50}


def _prices(audio_in: float = 0.0, image_in: float = 0.0, text_in: float = 0.0, text_out: float = 0.0, audio_out: float = 0.0) -> dict:
    return {"audio_in": audio_in, "image_in": image_in, "text_in": text_in, "text_out": text_out, "audio_out": audio_out,
            "thinking": text_out}  # the bridges send no thoughtsTokenCount; if one ever does, it is priced as text out


# The CUW baselines behind the local live bridge (avfd/omni-baselines/live_bridge, a Gemini Live wire server on
# 127.0.0.1), with the port and the USD per 1M units the Computer use world uses (baselines/open_runs/start_*.sh).
# The cascades and Qwen3-Omni price every billed part themselves and report it as AUDIO response units of 1e-6 USD
# (Qwen3-Omni: one unit per character of the agent's voice, Fish via OpenRouter at 2 USD per 1M characters).
BRIDGES: dict = {
    "gpt-realtime-2.1-medium": (8781, _prices(audio_in=32.0, image_in=5.0, text_in=4.0, text_out=24.0, audio_out=64.0),
                                "gpt-realtime-2.1 on Azure OpenAI, OpenAI list prices, cached input not discounted"),
    "gpt-live-1-astra-medium": (8782, _prices(audio_in=0.8333, text_in=10.0, text_out=50.0, audio_out=50.0),
                                "GPT Live 1 (AUDIO in: Live audio in ms) delegating to gpt-6-astra (TEXT in and out, images in TEXT in)"),
    # GPT Live voice with client delegation to gpt-6-astra (medium) on our Azure
    # deployment, through the live bridge on 127.0.0.1:8784 (baselines/open_runs/start_gptlive_azure_bridge.sh); prices as
    # an earlier world's row for it (src/runtime/routes.py): Live audio in 0.8333 per 1M ms, Astra text 10 in and 50 out per 1M
    "gpt-live-1-azastra-medium": (8784, _prices(audio_in=0.8333, text_in=10.0, text_out=50.0, audio_out=50.0),
                                  "GPT Live 1 (AUDIO in: Live audio in ms), client delegation to gpt-6-astra on Azure (TEXT in and out)"),
    "cascade-a1-open": (8774, _prices(audio_out=1.0), "cascade A1 all open, billed parts priced by the bridge in micro-USD"),
    "cascade-a2-closed": (8775, _prices(audio_out=1.0),
                          "cascade A2 all closed , priced by the bridge in micro-USD"),  # voice policy
    # Gander on the H100
    # behind the live bridge in brain mode (baselines/open_runs/start_bridge.sh gander, port 8765, upstream ASR on 8995); its hand-off goes
    # to GPT-6 Astra on Azure at medium, chosen by the URL prefix (BRIDGE_PREFIX), as CUW's run_full.sh AGENT=gander-astra. The bridge
    # prices each Astra request (10 in, 1 cached, 50 out per 1M) and books it as audio out units of 1e-6 USD; the local model is not billed.
    # (port 8771, not the Computer use world's 8765)
    "gander": (8771, _prices(audio_out=1.0), "Gander on the H100 (not billed), its hand-off to gpt-6-astra medium on Azure priced by the bridge in micro-USD"),
    "qwen3omni-bf16-orfish": (8767, _prices(audio_out=2.0),
                              "Qwen3-Omni bf16 thinker on the H100 (not billed); agent voice Fish via OpenRouter, one AUDIO unit per character"),
}
BRIDGE_PREFIX: dict = {"gander": "/brain/gpt-6-astra:medium"}   # the bridge's brain model, per call, by URL prefix
BRIDGE_KEY = "local"  # the bridge ignores the key; the wire session needs a non-empty one
BRIDGE_SETUP_TIMEOUT_S = 60.0  # CUW's live.setup_timeout_s for bridge models (a backend may load state at setup)


@dataclass(frozen=True)
class AgentRoute:
    """Where a call's assistant model is served and how its usage is priced."""
    model: str  # bare name, as in the setup's ``models/<name>``
    endpoint: str
    bridge: bool
    prices: dict
    price_source: str
    setup_timeout_s: Optional[float] = None  # None: the wire session's default
    scheduling: bool = True  # False (Gemini 4 Live): a tool response carries no FunctionResponse.scheduling
    thinking_level: Optional[str] = None  # Gemini 4 Live: thinkingConfig.thinkingLevel in the setup

    @property
    def health_url(self) -> Optional[str]:
        if not self.bridge:
            return None
        from urllib.parse import urlsplit

        p = urlsplit(self.endpoint)
        return f"http://{p.hostname}:{p.port}/healthz"

    @property
    def spend_tag(self) -> str:
        return f"{self.model} live" if self.bridge else "gemini live"

    def as_dict(self) -> dict:
        return {"model": self.model, "endpoint": self.endpoint, "bridge": self.bridge, "prices_usd_per_m": dict(self.prices),
                "price_source": self.price_source, "scheduling": self.scheduling, "thinking_level": self.thinking_level}


def agent_route(model: str, bridge_port: Optional[int] = None) -> AgentRoute:
    """The route of ``model`` (with or without ``models/``): Gemini 3.8 Live on Google's endpoint, or a CUW baseline on
 its local bridge, ``ws://127.0.0.1:<port>`` (``bridge_port`` replaces the default port). Any other model raises
 ``ValueError``: a model with no price row is never run."""
    bare = model[len("models/"):] if model.startswith("models/") else model
    if bare == MODEL[len("models/"):]:
        if bridge_port is not None:
            raise ValueError(f"{bare} is served by Google, not a local bridge; drop the bridge port")
        return AgentRoute(bare, ENDPOINT, False, dict(PRICE_PER_M), "Gemini 3.8 Live list prices")
    if bare == GEM4_MODEL:
        if bridge_port is not None:
            raise ValueError(f"{bare} is served by Google, not a local bridge; drop the bridge port")
        return AgentRoute(bare, ENDPOINT, False, dict(PRICE_PER_M_GEM4), "Gemini 4 Live list prices, thinking tokens as output text",
                          scheduling=False, thinking_level=GEM4_THINKING_LEVEL)
    if bare not in BRIDGES:
        raise ValueError(f"no route for agent model {model!r}; known: {[MODEL[7:], GEM4_MODEL] + sorted(BRIDGES)}")
    from tau2.voice.audio_native.gemini.live_config import LOCAL_BRIDGE_MODELS

    if bare not in LOCAL_BRIDGE_MODELS:  # the harness's capability check would refuse its setup
        raise ValueError(f"{bare} is not in the harness's LOCAL_BRIDGE_MODELS")
    port, prices, src = BRIDGES[bare]
    port = int(bridge_port or port)
    return AgentRoute(bare, f"ws://127.0.0.1:{port}{BRIDGE_PREFIX.get(bare, '')}{LIVE_PATH}", True, dict(prices), f"local live bridge: {src}",
                      setup_timeout_s=BRIDGE_SETUP_TIMEOUT_S)


# ---------------------------------------------------------------- clocks
class WallClock:
    def __init__(self) -> None:
        self.t0 = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self.t0

    async def sleep(self, s: float) -> None:
        await asyncio.sleep(max(0.0, s))


class ScaledClock:
    """Offline calls: wall time sped up ``scale`` times; sleeps shrink to match (``SpokenUser`` reads ``scale``)."""

    def __init__(self, scale: float = 1.0) -> None:
        self.scale = float(scale)
        self.t0 = time.monotonic()

    def now(self) -> float:
        return (time.monotonic() - self.t0) * self.scale

    async def sleep(self, s: float) -> None:
        await asyncio.sleep(max(0.0, s) / self.scale)


# ---------------------------------------------------------------- events
@dataclass
class TextChunk:
    t: float
    text: str
    source: str = "text"  # text | transcript


@dataclass
class ToolCallBatch:
    t: float
    calls: list  # [{id, name, args}]


@dataclass
class TurnComplete:
    t: float


@dataclass
class Usage:
    t: float
    usage: dict


@dataclass
class SessionClosed:
    t: float
    info: dict


@dataclass
class OtherEvent:
    t: float
    kind: str
    data: dict = field(default_factory=dict)


def live_usage_usd(usage: dict, prices: Optional[dict] = None) -> float:
    """One usageMetadata message (per-turn context: summing per message is correct; the bridge sends deltas).
 ``prices`` (USD per 1M units, the ``PRICE_PER_M`` keys) defaults to Gemini 3.8 Live's."""
    rate_of = prices or PRICE_PER_M
    usd, seen = 0.0, 0
    for d in usage.get("promptTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        seen += n
        mod = str(d.get("modality", "TEXT")).upper()
        rate = {"AUDIO": "audio_in", "IMAGE": "image_in", "VIDEO": "image_in"}.get(mod, "text_in")
        usd += n * rate_of[rate] / 1e6
    usd += max(0, int(usage.get("promptTokenCount") or 0) - seen) * rate_of["audio_in"] / 1e6  # unknown: charge high
    out_seen = 0
    for d in usage.get("responseTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        out_seen += n
        usd += n * rate_of["audio_out" if str(d.get("modality", "")).upper() == "AUDIO" else "text_out"] / 1e6
    usd += max(0, int(usage.get("responseTokenCount") or 0) - out_seen) * rate_of["audio_out"] / 1e6
    usd += int(usage.get("thoughtsTokenCount") or 0) * rate_of["thinking"] / 1e6
    return usd


def image_tokens(usage: dict) -> int:
    return sum(int(d.get("tokenCount") or 0) for d in usage.get("promptTokensDetails") or []
               if str(d.get("modality", "")).upper() in ("IMAGE", "VIDEO"))


# ---------------------------------------------------------------- real Live session
class HomeLiveSession:
    def __init__(self, *, api_key: str, setup_msg: dict, clock: Any, endpoint: str = ENDPOINT,
                 media_resolution: Optional[str] = "MEDIA_RESOLUTION_HIGH", on_raw: Optional[Callable[[float, dict], None]] = None,
                 wire_factory: Optional[Callable[..., Any]] = None, route: Optional[AgentRoute] = None) -> None:
        """``route`` (``agent_route``) names the endpoint, the usage prices and the setup wait of the call's model; it
 replaces ``endpoint``. Without it the call goes to Gemini 3.8 Live at its own prices."""
        from tau2.voice.audio_native.gemini import wire_session as ws_mod

        class _HomeWire(ws_mod.LiveWireSession):
            async def _send_json(self, obj, guard=None):  # home-only exception to G24: clientContent user turns
                if len(obj) != 1 or next(iter(obj)) not in ("realtimeInput", "toolResponse", "clientContent"):
                    raise ValueError(f"home session sends realtimeInput, toolResponse or clientContent, got {sorted(obj)}")
                if next(iter(obj)) != "clientContent":
                    return await super()._send_json(obj, guard)
                ws = self._ws
                if ws is None or not self._accepted or self.close_info is not None:
                    raise ConnectionError(f"Live socket not open (close_info={self.close_info})")
                async with self._send_lock:
                    await ws.send(json.dumps(obj))
                return self._now()

        self.clock = clock
        self.media_resolution = media_resolution
        self.queue: asyncio.Queue = asyncio.Queue()
        self.on_raw = on_raw
        self.audio_bytes = 0
        self.audio_sha = hashlib.sha256()
        self.track: Any = None  # a spoken_lines.VoiceTrack: both voices on one timeline for the record
        self.play_end = 0.0  # when the assistant audio received so far ends if played back to back
        self.last_server_t: Optional[float] = None  # arrival stamp of the newest server message (stall watchdog)
        # bridge models: the bridge passes only a FunctionResponse's JSON and a clientContent's text to the model, so an
        # image in a tool reply or a context push also goes as a video frame (CUW's path V); one lock keeps the camera
        # pump from slipping a frame between such an image and its tool response
        self._send_order = asyncio.Lock()
        self.images_as_frames: list = []  # [{t, call_id, name, bytes, via}] not yet taken by the episode's record
        self.route = route
        self.in_progress = False  # Gemini 4 Live: turnComplete with interactionStatus IN_PROGRESS seen, no IDLE since (the agent is busy)
        self.prices = dict(route.prices) if route is not None else dict(PRICE_PER_M)  # the episode prices usage with these
        self.spend_tag = route.spend_tag if route is not None else "gemini live"  # the spend log's row label
        if route is not None:
            endpoint = route.endpoint
        factory = wire_factory
        if factory is None:
            wait = route.setup_timeout_s if route is not None else None
            factory = _HomeWire if wait is None else (lambda *a: _HomeWire(*a, setup_timeout_s=wait))
        self.wire = factory(endpoint, api_key, setup_msg, clock, self._on_message, self._on_close)

    def _on_message(self, t: float, msg: dict) -> None:
        self.last_server_t = t
        if self.on_raw is not None:
            slim = copy.deepcopy(msg)
            for p in ((slim.get("serverContent") or {}).get("modelTurn") or {}).get("parts") or []:
                if isinstance(p.get("inlineData"), dict):
                    p["inlineData"]["data"] = f"<{len(p['inlineData'].get('data') or '')} b64 chars>"
            self.on_raw(t, slim)
        if isinstance(msg.get("usageMetadata"), dict):  # rides on the turnComplete message: queue it first
            self.queue.put_nowait(Usage(t, msg["usageMetadata"]))
        sc = msg.get("serverContent")
        if isinstance(sc, dict):
            for p in (sc.get("modelTurn") or {}).get("parts") or []:
                if p.get("thought"):
                    continue
                if isinstance(p.get("text"), str) and p["text"]:
                    self.queue.put_nowait(TextChunk(t, p["text"], "text"))
                inl = p.get("inlineData")
                if isinstance(inl, dict) and inl.get("data"):
                    raw = base64.b64decode(inl["data"])
                    self.audio_bytes += len(raw)
                    self.audio_sha.update(raw)
                    self.play_end = max(self.play_end, t) + len(raw) / 2 / 24000  # playback cursor
                    self.queue.put_nowait(OtherEvent(t, "audio", {"bytes": len(raw)}))
                    if self.track is not None:  # the agent's audio for the record
                        self.track.add_agent(t, raw)
            ot = sc.get("outputTranscription")
            if isinstance(ot, dict) and ot.get("text"):
                self.queue.put_nowait(TextChunk(t, ot["text"], "transcript"))
            it = sc.get("inputTranscription")  # what Gemini heard the user say
            if isinstance(it, dict) and it.get("text"):
                self.queue.put_nowait(TextChunk(t, it["text"], "input_transcript"))
            if sc.get("turnComplete"):
                if sc.get("interactionStatus"):  # Gemini 4 Live: IN_PROGRESS (after the lead-in, the tool call follows 1.5 to 2.5 s later at HIGH
                    # thinking) means the agent is BUSY, the same state as an open tool call: no reply timer, no stop. Only IDLE ends the agent's turn. The
                    # generation still closes at either (transcript rows as with 3.8); the flag ``in_progress`` is what the episode reads.
                    self.in_progress = sc.get("interactionStatus") == "IN_PROGRESS"
                    self.queue.put_nowait(OtherEvent(t, "interaction_status", {"status": sc.get("interactionStatus")}))
                self.queue.put_nowait(TurnComplete(t))
            for k in ("generationComplete", "interrupted"):
                if sc.get(k):
                    self.queue.put_nowait(OtherEvent(t, k))
            if sc.get("interrupted") and self.track is not None:
                self.track.add_cut(t)
            if sc.get("interrupted"):  # queued audio is dropped on the speaker
                self.play_end = min(self.play_end, t)
        tc = msg.get("toolCall")
        if isinstance(tc, dict):
            calls = [{"id": c.get("id") or "", "name": c.get("name") or "", "args": c.get("args") or {}}
                     for c in tc.get("functionCalls") or []]
            self.queue.put_nowait(ToolCallBatch(t, calls))
        if "toolCallCancellation" in msg:
            self.queue.put_nowait(OtherEvent(t, "toolCallCancellation", msg["toolCallCancellation"]))
        if "goAway" in msg:
            self.queue.put_nowait(OtherEvent(t, "goAway", msg["goAway"]))

    def _on_close(self, info: dict) -> None:
        self.queue.put_nowait(SessionClosed(info.get("t", self.clock.now()), info))

    async def start(self) -> dict:
        res = await self.wire.connect()
        if not res.accepted:
            raise ConnectionError(f"setup rejected: code {res.close_code} {res.close_reason}")
        return {"setup_sha256": self.wire.setup_sha256, "t_setup_complete": res.t_setup_complete}

    @property
    def images_as_video(self) -> bool:
        return self.route is not None and self.route.bridge

    async def send_frame(self, jpeg: bytes) -> float:
        async with self._send_order:
            return await self.wire.send_video(jpeg, self.media_resolution)

    async def _images_as_frames(self, parts: list, via: str, call_id: Optional[str] = None, name: Optional[str] = None) -> None:
        """Bridge models only: each inline JPEG of ``parts`` sent as a video frame (call under ``_send_order``)."""
        for p in parts or []:
            inl = p.get("inlineData") if isinstance(p, dict) else None
            if not isinstance(inl, dict) or not str(inl.get("mimeType", "")).startswith("image/") or not inl.get("data"):
                continue
            jpeg = base64.b64decode(inl["data"])
            t = await self.wire.send_video(jpeg, self.media_resolution)
            self.images_as_frames.append({"t": t, "call_id": call_id, "name": name, "bytes": len(jpeg), "via": via})

    def take_images_as_frames(self) -> list:
        out, self.images_as_frames = self.images_as_frames, []
        return out

    async def send_kickoff(self, msg: dict) -> float:
        """the agent opening's one kickoff (``tau2.opening.kickoff_message``, a ``realtimeInput.text``),
 after the frame in flight and never between an image and its tool response."""
        async with self._send_order:
            return await self.wire._send_json(msg)

    async def send_user_text(self, text: str) -> float:
        return await self.wire._send_json({"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}]}], "turnComplete": True}})

    async def send_tool_responses(self, responses: list) -> float:
        # a response may carry its own scheduling (SILENT for a read-only reply after the calling generation already asked
        # the user a question); WHEN_IDLE otherwise
        frs = [{"id": r["id"], "name": r["name"], "response": {"output": r["result"]} if "error" not in r["result"] else {"error": r["result"]},
                "scheduling": r.get("scheduling") or "WHEN_IDLE"} for r in responses]
        if self.route is not None and not self.route.scheduling:  # Gemini 4 Live: no FunctionResponse scheduling
            for fr in frs:
                fr.pop("scheduling", None)
        for fr, r in zip(frs, responses):  # image parts inside the FunctionResponse (path F of the harness's calc adapter)
            if r.get("parts"):
                fr["parts"] = list(r["parts"])
        async with self._send_order:
            if self.images_as_video:  # the image right before its response: the newest frame when the model continues
                for r in responses:
                    await self._images_as_frames(r.get("parts"), "tool_reply", r["id"], r["name"])
            return await self.wire._send_json({"toolResponse": {"functionResponses": frs}})

    async def send_context(self, parts: list) -> float:
        """Add parts (text, inlineData images) to the context without starting a turn (clientContent, turnComplete
 false)."""
        if not parts:
            raise ValueError("context push needs at least one part")
        async with self._send_order:
            if self.images_as_video:
                await self._images_as_frames(parts, "context")
            return await self.wire._send_json({"clientContent": {"turns": [{"role": "user", "parts": list(parts)}], "turnComplete": False}})

    async def next_event(self, timeout_s: float):
        if timeout_s <= 0:  # asyncio.wait_for(get, 0) always times out on 3.12, even with items queued
            try:
                return self.queue.get_nowait()
            except asyncio.QueueEmpty:
                return None
        try:
            return await asyncio.wait_for(self.queue.get(), timeout_s)
        except asyncio.TimeoutError:
            return None

    async def close(self) -> None:
        await self.wire.close()


# ---------------------------------------------------------------- the user's voice, retried
TTS_RETRY_DELAYS_S = (1.0, 2.0, 4.0, 8.0)  # four retries; the ElevenLabs key allows 3 requests at once across every run
# at most 2 requests talk to ElevenLabs at once and a busy reply is retried: the harness's own
# SpokenUser does it ,
# so every _synth below already holds one of its slots; a second semaphore here could only deadlock against it


def _tts_retryable(e: BaseException) -> bool:
    """A 429 (too many requests at once), a 5xx, a 408 or a network timeout is retried; any other error is not."""
    code = getattr(e, "status_code", None)
    if isinstance(code, int):
        return code in (408, 429) or code >= 500
    try:
        import httpx

        return isinstance(e, (httpx.TimeoutException, httpx.NetworkError))
    except ImportError:
        return False


def spoken_user_class(steady: bool = False) -> type:   # ``steady`` makes the user's microphone the original Midtown world's SteadyMic (src/call/micstream.py)
    """The harness's ``SpokenUser`` with ElevenLabs synthesis retried on 429 and 5xx with backoff (the SDK's own retry
 is off by default). Billing is unchanged: a line is billed once, after its audio comes back."""
    from tau2.user.spoken_lines import SpokenUser

    if steady:   # the steady microphone (a missed beat is made up at once; its lag is recorded)
        from pedestrianworld.call.micstream import SteadyMic

        SpokenUser = SteadyMic   # noqa: N806

    class RetryingSpokenUser(SpokenUser):
        retry_delays_s = TTS_RETRY_DELAYS_S
        retries = 0  # retries made in this call, for the record

        def _synth(self, text: str) -> bytes:
            for delay in (*self.retry_delays_s, None):
                try:
                    return super()._synth(text)   # (holds tau2.user.spoken_lines.TTS_SLOTS inside)
                except Exception as e:
                    if delay is None or self._custom_synth is not None or not _tts_retryable(e):
                        raise
                    self.retries += 1
                    time.sleep(delay)  # runs in a worker thread (SpokenUser.prepare)
            raise AssertionError("unreachable")

    return RetryingSpokenUser
