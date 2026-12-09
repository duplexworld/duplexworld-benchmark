# FakeLiveSession (wire-level fake Gemini Live) and FakeLiveAdapter (CalcGeminiAdapter on simulated time) (C-2)
"""The fake Gemini Live of the offline stack (harness C-2 ``fake_live_adapter.py``).

``FakeLiveAdapter`` is the real ``CalcGeminiAdapter`` (same ``_async_run_tick`` template, registry, sending
claim, interim acks, dispatch on arrival, ADAPTER 8.4 wire table, played-audio split, transcript release)
with two seams replaced:

- the transport: ``GeminiWireProvider`` keeps its real parser, but its ``LiveWireSession`` is a
 ``FakeLiveSession``. That class subclasses ``LiveWireSession`` and replaces only the socket: the real
 ``send_audio``, ``send_video`` and ``send_tool_response`` build the wire JSON, and ``_send_json`` hands it
 to a scripted server (``MockServer``) instead of a websocket. Server messages are wire JSON dicts the
 mock schedules at simulated times; they enter through the real ``_ingest`` and the provider's parser.
- the waits: ``_sleep_until`` and the tick floor wait on the ``SimClock`` (registered wakeups) and deliver
 due server messages while they wait, so the receive path still dispatches calls on arrival (G21).

No network is opened; the API key is a placeholder that never leaves the process.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import heapq
import itertools
import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

import numpy as np

from tau2.voice.audio_native.gemini.calc_adapter import CalcGeminiAdapter
from tau2.voice.audio_native.gemini.live_config import encode_setup
from tau2.voice.audio_native.gemini.wire_provider import GeminiWireProvider
from tau2.voice.audio_native.gemini.wire_session import (
    LiveWireSession,
    SendRefused,
    SetupResult,
)

from .sim_time import SimClock

__all__ = [
    "OFFLINE_API_KEY",
    "SentRecord",
    "MockServer",
    "FakeLiveSession",
    "FakeLiveAdapter",
    "agent_tone_24k",
]

OFFLINE_API_KEY = "offline-fake-key"  # placeholder; FakeLiveSession never sends it anywhere
_POLL_REAL_S = 0.0002


def agent_tone_24k(seconds: float, *, freq: float = 180.0, amplitude: float = 5000.0) -> bytes:
    """Placeholder agent speech at 24 kHz PCM16 (a tone; FakeASR supplies the words, C-2)."""
    n = max(1, int(round(seconds * 24000)))
    t = np.arange(n) / 24000.0
    return np.round(amplitude * np.sin(2 * math.pi * freq * t)).astype("<i2").tobytes()


@dataclass(frozen=True)
class SentRecord:
    """One client message the server received (the I-14 audit reads these)."""

    t: float
    kind: str  # audio | video | tool_response
    payload: Mapping[str, Any]


class MockServer:
    """Base class of the scripted Gemini server behind ``FakeLiveSession``.

 Subclasses override ``on_audio``, ``on_video``, ``on_tool_response`` and ``on_connect``; they act
 through ``send(msg, t)``, ``at(t, fn)`` and the helpers of ``tau2.desktop.testing.mock_agents``.
 """

    session: Optional["FakeLiveSession"] = None

    def attach(self, session: "FakeLiveSession") -> None:
        self.session = session

    @property
    def now(self) -> float:
        assert self.session is not None
        return self.session.now()

    def send(self, msg: dict, t: Optional[float] = None) -> None:
        assert self.session is not None
        self.session.schedule(self.now if t is None else t, msg)

    def at(self, t: float, fn: Callable[[], None]) -> None:
        assert self.session is not None
        self.session.schedule_call(t, fn)

    # hooks
    def on_connect(self, gen: int) -> None:
        pass

    def on_audio(self, t: float, pcm16k: bytes) -> None:
        pass

    def on_video(self, t: float, jpeg: bytes, resolution: Optional[str]) -> None:
        pass

    def on_tool_response(self, t: float, fr: Mapping[str, Any]) -> None:
        pass


class FakeLiveSession(LiveWireSession):
    """``LiveWireSession`` with the websocket replaced by a scripted ``MockServer`` (see module docstring)."""

    def __init__(self, *args: Any, mock: MockServer, pong_delay_ms: float = 42.0, accept_setup: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.mock = mock
        self.pong_delay_ms = float(pong_delay_ms)
        self.accept_setup = accept_setup
        self.sent: list[SentRecord] = []
        self.received: list[tuple[float, dict]] = []
        self._queue: list[tuple[float, int, str, Any]] = []
        self._seq = itertools.count()
        self._drivers = 0
        mock.attach(self)

    def now(self) -> float:
        return float(self._clock.now())

    # ------------------------------------------------------------------ schedule (server side)
    def schedule(self, t: float, msg: dict) -> None:
        heapq.heappush(self._queue, (float(t), next(self._seq), "msg", copy.deepcopy(msg)))

    def schedule_call(self, t: float, fn: Callable[[], None]) -> None:
        heapq.heappush(self._queue, (float(t), next(self._seq), "call", fn))

    def next_due(self) -> Optional[float]:
        return self._queue[0][0] if self._queue else None

    def has_due(self) -> bool:
        return bool(self._queue) and self._queue[0][0] <= self.now()

    def driver_enter(self) -> None:
        self._drivers += 1

    def driver_exit(self) -> None:
        self._drivers -= 1

    @property
    def driving(self) -> bool:
        return self._drivers > 0

    def deliver_due(self) -> int:
        """Deliver every scheduled item with t <= now, in (t, order) order; returns the count."""
        n = 0
        while self._queue and self._queue[0][0] <= self.now():
            _t, _s, kind, item = heapq.heappop(self._queue)
            n += 1
            if kind == "call":
                item()
                continue
            if not self.is_open:
                continue  # a closed socket receives nothing
            t = self.now()
            self.received.append((t, item))
            self._ingest(t, item)
        return n

    # ------------------------------------------------------------------ the socket, replaced
    async def connect(self, resumption_handle: Optional[str] = None) -> SetupResult:
        if self._ws is not None and self.close_info is None:
            raise RuntimeError("LiveWireSession is still open; close() it before connecting again")
        gen = 0 if self._connects == 0 else self.session_gen + 1
        self._connects += 1
        msg = copy.deepcopy(self._setup_msg)
        if resumption_handle is not None:
            msg["setup"]["sessionResumption"] = {"handle": resumption_handle}
        data = encode_setup(msg)
        self.close_info = None
        self.go_away_deadline = None
        self._client_closing = False
        self.session_gen = gen
        self.last_setup_bytes = data
        self.setup_sha256 = hashlib.sha256(data).hexdigest()
        if not self.accept_setup:
            self._ws = object()
            self._finish(gen, 1007, "fake server rejected the setup")
            self._ws = None
            return SetupResult(False, None, 1007, "fake server rejected the setup")
        self._ws = object()
        self._accepted = True
        self.mock.on_connect(gen)
        return SetupResult(True, self.now(), None, "")

    async def _send_json(self, obj: dict, guard: Optional[Callable[[], bool]] = None) -> float:
        if len(obj) != 1 or next(iter(obj)) not in ("realtimeInput", "toolResponse"):
            raise ValueError(f"LiveWireSession sends only realtimeInput or toolResponse after setup, got {sorted(obj)}")
        if self._ws is None or not self._accepted or self.close_info is not None:
            raise ConnectionError(f"Live socket not open (close_info={self.close_info})")
        async with self._send_lock:
            if guard is not None and not guard():
                raise SendRefused()
            t = self.now()
            kind = next(iter(obj))
            body = obj[kind]
            if kind == "realtimeInput":
                if "audio" in body:
                    pcm = base64.b64decode(body["audio"]["data"])
                    self.sent.append(SentRecord(t, "audio", {"n_bytes": len(pcm), "mimeType": body["audio"]["mimeType"]}))
                    self.mock.on_audio(t, pcm)
                elif "video" in body:
                    jpeg = base64.b64decode(body["video"]["data"])
                    res = body.get("mediaResolution")
                    self.sent.append(SentRecord(t, "video", {"n_bytes": len(jpeg), "mediaResolution": res, "sha256": hashlib.sha256(jpeg).hexdigest()}))
                    self.mock.on_video(t, jpeg, res)
                elif "text" in body:  # the agent-opens kickoff (send_text)
                    self.sent.append(SentRecord(t, "text", {"text": body["text"]}))
                    on_text = getattr(self.mock, "on_text", None)
                    if on_text is not None:
                        on_text(t, body["text"])
            else:
                for fr in body.get("functionResponses") or []:
                    rec = {k: v for k, v in fr.items() if k != "parts"}
                    if fr.get("parts"):
                        rec["n_parts"] = len(fr["parts"])
                    self.sent.append(SentRecord(t, "tool_response", rec))
                    self.mock.on_tool_response(t, fr)
        return t

    async def ping_rtt_ms(self, timeout_s: float = 1.0) -> float:
        if self._ws is None or not self._accepted or self.close_info is not None:
            raise ConnectionError("Live socket not open")
        return self.pong_delay_ms

    async def close(self, code: int = 1000) -> None:
        if self._ws is None:
            return
        self._client_closing = True
        self._finish(self.session_gen, code, "client close")
        self._ws = None
        self._accepted = False

    def server_close(self, code: int, reason: str = "") -> None:
        """The server ends the socket (a death the next run_tick raises, ADAPTER G5)."""
        if self._ws is None:
            return
        self._client_closing = False
        self._finish(self.session_gen, code, reason)
        self._ws = None
        self._accepted = False


class FakeLiveAdapter(CalcGeminiAdapter):
    """``CalcGeminiAdapter`` over ``FakeLiveSession`` on a ``SimClock`` (see the module docstring).

 Args:
 mock: the scripted server behaviour.
 pong_delay_ms: what the RTT gate measures (fake pongs, C-30).
 args, kwargs: ``CalcGeminiAdapter`` arguments; ``api_key`` is the offline placeholder.
 """

    owns_clock = False  # C-3: the fake transport runs on the episode clock

    def __init__(self, *args: Any, mock: MockServer, pong_delay_ms: float = 42.0, accept_setup: bool = True, **kwargs: Any) -> None:
        kwargs.setdefault("api_key", OFFLINE_API_KEY)
        super().__init__(*args, **kwargs)
        self.mock = mock
        self.pong_delay_ms = pong_delay_ms
        self.accept_setup = accept_setup
        self.fake_session: Optional[FakeLiveSession] = None

    async def _async_connect_wire(self, api_key: str) -> SetupResult:
        if self.wire is None:
            self.wire = GeminiWireProvider(
                endpoint=self._endpoint,
                api_key=api_key,
                setup=self._setup,
                clock=self._clock,
                settings=str(self._agent.label),  # the live_setup event's "settings"
                model=self.model,
                on_event=self._on_wire_event,
                on_callback_error=self._on_callback_error,
                **self._session_kwargs,
            )
            real = self.wire.session
            self.fake_session = FakeLiveSession(
                real._endpoint,
                api_key,
                self._setup.message(),
                self._clock,
                self.wire._on_message,
                self.wire._on_close,
                mock=self.mock,
                pong_delay_ms=self.pong_delay_ms,
                accept_setup=self.accept_setup,
                open_timeout_s=real._open_timeout_s,
                setup_timeout_s=real._setup_timeout_s,
                ping_interval_s=real._ping_interval_s,
                ping_timeout_s=real._ping_timeout_s,
                close_timeout_s=real._close_timeout_s,
                mirror_scheduling=real._mirror_scheduling,
            )
            self.wire.session = self.fake_session
        return await self.wire.connect(None)

    # ------------------------------------------------------------------ simulated waits
    async def _sleep_until(self, t_mono: float) -> None:
        clock = self._clock
        session = self.fake_session
        if not isinstance(clock, SimClock):
            await super()._sleep_until(t_mono)
            return
        tok = clock.register_wakeup(t_mono)
        if session is not None:
            session.driver_enter()
        try:
            while True:
                if session is not None:
                    session.deliver_due()
                if clock.now() >= t_mono:
                    break
                await asyncio.sleep(_POLL_REAL_S)
        finally:
            clock.unregister_wakeup(tok)
            if session is not None:
                session.driver_exit()

    def _remaining_until_deadline(self, deadline_mono: float, default_remaining: float) -> float:
        # the deadline wait runs on the SimClock in _run_tick_coro; no wall-time floor here
        if isinstance(self._clock, SimClock):
            return 0.0
        return super()._remaining_until_deadline(deadline_mono, default_remaining)

    async def _run_tick_coro(self, user_audio: bytes, tick_number: int, frames: tuple, deadline_mono: Optional[float]) -> Any:
        result = await super()._run_tick_coro(user_audio, tick_number, frames, deadline_mono)
        if deadline_mono is not None and isinstance(self._clock, SimClock):
            await self._sleep_until(deadline_mono)
        return result
