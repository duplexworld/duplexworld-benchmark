# C13, the assistant's side of a California World voice call: Gemini Live over the harness's LiveWireSession, with the Live setup message and the cost of a Live turn
"""The Live-bidi wire for California's voice drive, built on the shared harness primitive
``tau2.voice.audio_native.gemini.wire_session.LiveWireSession`` (no cross-world import; the same primitive New York
World's ``src/call/live.py`` and DyadWorld use). Three parts:

- ``AgentSession`` drives Gemini Live through ``LiveWireSession`` unchanged: the driver's voice and, in a vision call
 (C14), the dashcam go as ``realtimeInput``, and so do the navigation wakes, as text (``send_text``); tool results as one ``toolResponse`` per call. Nothing is sent as
 ``clientContent``. ``wire_factory`` swaps the socket for the offline ``fake_wire.FakeLiveWire``. Server messages
 become events on ``queue``; the assistant's audio goes onto the harness's ``VoiceTrack`` and ``play_end`` is when
 what has arrived so far ends playing.
- ``MicCount`` counts the driver's open microphone into the session.
- ``live_setup`` builds the Live setup message (audio out with transcription, server VAD, sliding-window compression,
 a media resolution only when frames go), and ``usage_usd`` prices one ``usageMetadata`` message; both follow
 DyadWorld's and New York World's shapes.
"""
from __future__ import annotations

import asyncio
import base64
import copy
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

ENDPOINT = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
AGENT_RATE = 24000


@dataclass
class AgentEvent:
    t: float
    kind: str        # audio, text, transcript, heard, tools, turn_complete, generation_complete, interrupted, usage,
    #                  cancelled, go_away, closed
    data: dict = field(default_factory=dict)


class AgentSession:
    def __init__(self, *, api_key: str, setup_msg: dict, clock: Any, media_resolution: Optional[str],
                 on_raw: Optional[Callable[[float, dict], None]] = None, wire_factory: Optional[Callable[..., Any]] = None,
                 endpoint: str = ENDPOINT) -> None:
        if wire_factory is None:
            from tau2.voice.audio_native.gemini.wire_session import LiveWireSession as wire_factory  # noqa: N813
        self.clock = clock
        self.media_resolution = media_resolution
        self.on_raw = on_raw
        self.queue: asyncio.Queue = asyncio.Queue()
        self.track: Any = None            # tau2.user.spoken_lines.VoiceTrack: the assistant's audio for the record
        self.play_end = 0.0
        self.last_server_t: Optional[float] = None
        self.in_progress_since: Optional[float] = None   # turnComplete+IN_PROGRESS seen, no IDLE yet (Gemini 4 Live)
        self.audio_bytes = 0
        self.wire = wire_factory(endpoint, api_key, setup_msg, clock, self._on_message, self._on_close)
        self.extended = is_extended(((setup_msg or {}).get("setup") or {}).get("model"))

    IN_PROGRESS_MAX_S = 45.0   # a safety net: IN_PROGRESS keeps the agent busy at most this long

    def busy(self, now: float) -> bool:
        """the agent is busy (not quiet): turnComplete with interactionStatus IN_PROGRESS, no IDLE since."""
        return self.in_progress_since is not None and now - self.in_progress_since < self.IN_PROGRESS_MAX_S

    # ------------------------------------------------------------------ server to client
    def _put(self, t: float, kind: str, **data: Any) -> None:
        self.queue.put_nowait(AgentEvent(t, kind, data))

    def _on_message(self, t: float, msg: dict) -> None:
        self.last_server_t = t
        if self.on_raw is not None:
            slim = copy.deepcopy(msg)
            for p in ((slim.get("serverContent") or {}).get("modelTurn") or {}).get("parts") or []:
                if isinstance(p.get("inlineData"), dict):
                    p["inlineData"]["data"] = f"<{len(p['inlineData'].get('data') or '')} b64 chars>"
            self.on_raw(t, slim)
        if isinstance(msg.get("usageMetadata"), dict):
            self._put(t, "usage", usage=msg["usageMetadata"])
        sc = msg.get("serverContent")
        if isinstance(sc, dict):
            for p in (sc.get("modelTurn") or {}).get("parts") or []:
                if p.get("thought"):
                    continue
                if isinstance(p.get("text"), str) and p["text"]:
                    self._put(t, "text", text=p["text"])
                inl = p.get("inlineData")
                if isinstance(inl, dict) and inl.get("data"):
                    raw = base64.b64decode(inl["data"])
                    self.audio_bytes += len(raw)
                    start = max(self.play_end, t)
                    self.play_end = start + len(raw) / 2 / AGENT_RATE
                    if self.track is not None:
                        self.track.add_agent(t, raw)
                    self._put(t, "audio", bytes=len(raw), start=start)
            ot = sc.get("outputTranscription")
            if isinstance(ot, dict) and ot.get("text"):
                self._put(t, "transcript", text=ot["text"])
            it = sc.get("inputTranscription")
            if isinstance(it, dict) and it.get("text"):
                self._put(t, "heard", text=it["text"])
            if sc.get("interrupted"):
                self.in_progress_since = None
                if self.track is not None:
                    self.track.add_cut(t)
                self.play_end = min(self.play_end, t)
                self._put(t, "interrupted")
            if sc.get("generationComplete"):
                self._put(t, "generation_complete")
            # (extended thinking: a turnComplete while interactionStatus is IN_PROGRESS is not idle; IDLE is)
            status = sc.get("interactionStatus")
            if sc.get("turnComplete") and status != "IN_PROGRESS":
                self._put(t, "turn_complete")
                self.in_progress_since = None
            elif status == "IDLE" and not sc.get("turnComplete"):
                self._put(t, "turn_complete")
                self.in_progress_since = None
            elif sc.get("turnComplete"):   # IN_PROGRESS: the lead-in ended, the tool call follows: the agent is BUSY, not quiet
                self.in_progress_since = t
                self._put(t, "busy")
        tc = msg.get("toolCall")
        if isinstance(tc, dict):
            calls = [{"id": c.get("id") or "", "name": c.get("name") or "", "args": c.get("args") or {}}
                     for c in tc.get("functionCalls") or []]
            self._put(t, "tools", calls=calls)
        if "toolCallCancellation" in msg:
            self._put(t, "cancelled", ids=list((msg["toolCallCancellation"] or {}).get("ids") or []))
        if "goAway" in msg:
            self._put(t, "go_away", info=msg["goAway"])

    def _on_close(self, info: dict) -> None:
        self._put(info.get("t", self.clock.now()), "closed", info=dict(info))

    # ------------------------------------------------------------------ client to server
    async def start(self) -> dict:
        res = await self.wire.connect()
        if not res.accepted:
            raise ConnectionError(f"Gemini Live setup rejected: code {res.close_code} {res.close_reason}")
        return {"setup_sha256": self.wire.setup_sha256, "t_setup_complete": res.t_setup_complete}

    async def send_audio(self, pcm16k: bytes) -> float:
        return await self.wire.send_audio(pcm16k)

    async def send_frame(self, jpeg: bytes) -> float:
        return await self.wire.send_video(jpeg, self.media_resolution)

    async def send_text(self, text: str) -> float:
        """ A text turn into the session, ``realtimeInput.text``: the drive's navigation wakes (the car's
 navigation, what its screen shows, at a turn's approach, a missed turn, a re-plan, a freeway alert). It is a
 ``realtimeInput`` message, one of the kinds ``LiveWireSession`` sends (G24 holds: no ``clientContent``), sent
 through its locked sender; on gemini-3.8-live it starts a reply (CalcWorld's P0 probe,
 ``realtime_text_triggers_turn``). The offline fake wire takes it as ``send_realtime_text``."""
        if not isinstance(text, str) or not text:
            raise ValueError("the text must be a non-empty string")
        send = getattr(self.wire, "send_realtime_text", None)
        if send is not None:
            return await send(text)
        return await self.wire._send_json({"realtimeInput": {"text": text}})

    async def send_context(self, text: str) -> float:
        """A navigation nudge added to the model's context WITHOUT starting a turn (SPEECH-379): the harness wire's
 ``send_context_text`` (``clientContent`` with ``turnComplete: false``), measured on gemini-3.8-live to force no
 reply and cut off no speech. An informational nudge the model validly stays silent to no longer owes a reply
 the car waits for; the turn cue (approach) still goes through ``send_text`` (``realtimeInput``), which does ask."""
        if not isinstance(text, str) or not text:
            raise ValueError("the text must be a non-empty string")
        self.wire.allow_context_text = True   # (enable the clientContent context channel for this call)
        return await self.wire.send_context_text(text)

    async def send_tool_result(self, call_id: str, name: str, result: dict, parts: Optional[list] = None) -> float:
        response = {"error": result["error"]} if result.get("error") else {"output": result}
        return await self.wire.send_tool_response(call_id, name, response, scheduling=None if self.extended else "WHEN_IDLE", parts=parts)

    async def next_event(self, timeout_s: float) -> Optional[AgentEvent]:
        if timeout_s <= 0:
            try:
                return self.queue.get_nowait()
            except asyncio.QueueEmpty:
                return None
        try:
            return await asyncio.wait_for(self.queue.get(), timeout_s)
        except asyncio.TimeoutError:
            return None

    @property
    def closed(self) -> bool:
        return self.wire.close_info is not None

    async def close(self) -> None:
        await self.wire.close()


class MicCount:
    """The driver's open microphone into the session (what ``SpokenUser`` sends through), counted for the outcome."""

    def __init__(self, session: Any) -> None:
        self.session = session
        self.chunks = 0
        self.gap_max_s = 0.0
        self._last: Optional[float] = None

    async def send_audio(self, pcm16k: bytes) -> float:
        t = float(await self.session.send_audio(pcm16k))
        if self._last is not None:
            self.gap_max_s = max(self.gap_max_s, t - self._last)
        self._last = t
        self.chunks += 1
        return t


# Gemini 3.8 Live Extended Thinking (calcworld/docs/research/R3_gemini_live.md): tools NON_BLOCKING only (BLOCKING is a hard error), no tool-response scheduling, an optional thinkingLevel (low, medium, high), and idle read from interactionStatus, not turnComplete alone
def is_extended(model: Any) -> bool:
    # Gemini 4 Live (exact id, never a prefix match) has the same contract: NON_BLOCKING tools only, no tool-response
    # scheduling, thinkingConfig.thinkingLevel 
    m = str(model or "")
    return m.endswith("-extended-thinking") or m.removeprefix("models/") == "gemini-4-live"


def live_setup(cfg: Mapping[str, Any], system_text: str, tools: Any) -> dict:
    """The Live setup message: audio out with transcription, server VAD, sliding-window compression, a media resolution
 only when frames go. ``cfg`` is the world's ``call:`` section as a mapping; ``tools`` the harness's agent tools
 (already a Gemini functionDeclarations list, as ``compose`` keeps it)."""
    gen: dict = {"responseModalities": ["AUDIO"],
                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": cfg.get("voice", "Kore")}}}}
    if cfg.get("sends_frames"):
        gen["mediaResolution"] = cfg.get("media_resolution", "MEDIA_RESOLUTION_HIGH")
    s: dict = {"model": cfg.get("model", "models/gemini-3.8-live"), "generationConfig": gen,
               "systemInstruction": {"parts": [{"text": system_text}]},
               "outputAudioTranscription": {}, "inputAudioTranscription": {}}
    gemini_tools = _to_gemini(tools)
    if gemini_tools:
        s["tools"] = gemini_tools
    if is_extended(s["model"]):   # (extended thinking: every tool NON_BLOCKING; a thinking level only when one is asked for)
        for block in s.get("tools") or []:
            for fd in block.get("functionDeclarations") or []:
                fd["behavior"] = "NON_BLOCKING"
        if cfg.get("thinking_level"):
            gen["thinkingConfig"] = {"thinkingLevel": str(cfg["thinking_level"]).upper()}
    v = cfg.get("vad") or {}
    if v:
        s["realtimeInputConfig"] = {
            "automaticActivityDetection": {
                "disabled": False,
                "startOfSpeechSensitivity": v.get("start_sensitivity", "START_SENSITIVITY_HIGH"),
                "endOfSpeechSensitivity": v.get("end_sensitivity", "END_SENSITIVITY_HIGH"),
                "prefixPaddingMs": int(v.get("prefix_padding_ms", 100)),
                "silenceDurationMs": int(v.get("silence_duration_ms", 600))},
            "activityHandling": "START_OF_ACTIVITY_INTERRUPTS",
            "turnCoverage": "TURN_INCLUDES_AUDIO_ACTIVITY_AND_ALL_VIDEO",
        }
    comp = cfg.get("compression") or {}
    if comp:
        s["contextWindowCompression"] = {"triggerTokens": int(comp["trigger_tokens"]),
                                         "slidingWindow": {"targetTokens": int(comp["target_tokens"])}}
    return {"setup": s}


def _to_gemini(tools: Any) -> list:
    """The agent tools as the Live ``tools`` list, via the harness converter ``tau2.worlds.tools.to_gemini`` (the same
 one New York's Live call uses, which works): it wraps them as ``[{"functionDeclarations": [...]}]`` and drops the
 fields the Live setup rejects (such as ``background``), keeping the ones it accepts. ``compose`` gives
 ``agent_tools`` raw; an already-wrapped list is returned unchanged."""
    if not tools:
        return []
    if isinstance(tools, list) and tools and isinstance(tools[0], dict) and "functionDeclarations" in tools[0]:
        return tools
    from tau2.worlds.tools import to_gemini as _harness_to_gemini
    return _harness_to_gemini(tools)


def usage_usd(usage: Mapping[str, Any], prices: Mapping[str, float]) -> float:
    """The USD of one Live ``usageMetadata`` message (a turn's whole context), at ``prices`` per million tokens."""
    rate = {k: float(v) / 1e6 for k, v in (prices or {}).items() if isinstance(v, (int, float))}
    usd, seen = 0.0, 0
    for d in usage.get("promptTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        seen += n
        kind = {"AUDIO": "audio_in", "IMAGE": "image_in", "VIDEO": "image_in"}.get(str(d.get("modality", "TEXT")).upper(), "text_in")
        usd += n * rate.get(kind, 0.0)
    usd += max(0, int(usage.get("promptTokenCount") or 0) - seen) * rate.get("audio_in", 0.0)  # unknown: the dearest input
    out_seen = 0
    for d in usage.get("responseTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        out_seen += n
        usd += n * rate.get("audio_out" if str(d.get("modality", "")).upper() == "AUDIO" else "text_out", 0.0)
    usd += max(0, int(usage.get("responseTokenCount") or 0) - out_seen) * rate.get("audio_out", 0.0)
    usd += int(usage.get("thoughtsTokenCount") or 0) * rate.get("thinking", 0.0)
    return usd
