# raw-websocket Gemini Live transport for the calc adapter, ported from probe_gemini38.Session (ADAPTER Section 3)
"""``LiveWireSession``: one raw WebSocket client for ``BidiGenerateContent``.

Ported from ``probe_gemini38.Session`` (connect, setup handshake, reader, send lock, close handling)
so the calc adapter controls the wire exactly: the bundle setup bytes verbatim (G4, G23), the
per-message ``mediaResolution`` (RV3 Issue 8), ``functionResponse`` ``parts``, ``willContinue`` and
``scheduling`` (G6, G7), and native WebSocket ping RTT (G27). The SDK provider stays untouched for
every other domain .

Rules this class keeps:

- Every frame is stamped ``t_mono = clock.now()`` the moment it is read, before decoding, and passed
 to ``on_message(t_mono, msg)``; unknown keys never raise (G5).
- One ``asyncio.Lock`` around every send, the setup included (Section 3, "Concurrency").
- No method sends ``clientContent`` (G24): the only outgoing message kinds are ``setup`` (from
 ``connect``), ``realtimeInput`` and ``toolResponse``, and the private sender refuses anything else.
 One exception, off unless switched on: ``send_context_text`` (ComputerUseWorld S3, S4 screen read-out)
 sends ``clientContent`` with ``turnComplete: false`` only, on a session whose
 ``allow_context_text`` was set to True; probe evidence in the design notes.
- The API key goes only into the connect URL; every log line and error text is redacted.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import quote, urlsplit

from loguru import logger
from websockets.asyncio.client import connect as _ws_connect
from websockets.exceptions import ConnectionClosed

from tau2.voice.audio_native.gemini.live_config import (
    MEDIA_RESOLUTIONS,
    SCHEDULING_VALUES,
    encode_setup,
)

__all__ = [
    "AUDIO_MIME_16K",
    "JPEG_MIME",
    "GO_AWAY_SAFETY_MARGIN_S",
    "PING_TIMEOUT_RTT_MS",
    "SetupResult",
    "SendRefused",
    "LiveWireSession",
    "parse_duration_s",
]

AUDIO_MIME_16K = "audio/pcm;rate=16000"
JPEG_MIME = "image/jpeg"
# goAway deadline = arrival + timeLeft - 5 s (ADAPTER Section 9 step 1; T2 G5 item 8).
GO_AWAY_SAFETY_MARGIN_S = 5.0
# ping_rtt_ms on timeout (ADAPTER Section 3; harness C-27 RTT gate).
PING_TIMEOUT_RTT_MS = 1000.0
# Client message kinds after setup; clientContent is deliberately absent (G24).
_SENDABLE_KINDS = frozenset({"realtimeInput", "toolResponse"})
# the one clientContent shape allowed, and only through send_context_text (ComputerUseWorld S3, S4)
_CONTEXT_TEXT_KIND = "clientContent"


@dataclass
class SetupResult:
    """Outcome of one ``connect`` (ADAPTER Section 3).

 ``accepted`` is True once ``setupComplete`` arrived; otherwise ``close_code`` and
 ``close_reason`` carry the server's rejection verbatim (1007 names the bad field), or
 ``close_code`` is None with ``close_reason`` ``"connect:..."`` or ``"setup_timeout"``.
 """

    accepted: bool
    t_setup_complete: Optional[float]
    close_code: Optional[int]
    close_reason: str


class SendRefused(Exception):
    """A send whose ``guard`` returned False under the send lock; nothing was written."""


def parse_duration_s(value: Any) -> Optional[float]:
    """Proto Duration in JSON (``"1.250s"``) or a number, in seconds; None if unparseable."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = re.fullmatch(r"\s*(-?[0-9]+(?:\.[0-9]*)?)s\s*", str(value))
    return float(m.group(1)) if m else None


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class LiveWireSession:
    """Raw WebSocket client for ``BidiGenerateContent`` (ADAPTER Section 3).

 Args:
 endpoint: ``ws://`` or ``wss://`` URL without a query string.
 api_key: the Gemini API key; appended as ``?key=`` and never logged.
 setup_msg: the full setup message (``{"setup": {...}}``), normally a bundle file parsed by
 ``live_config.load_bundle_setup``; it is serialised with ``encode_setup`` so the bytes
 sent equal the bundle file.
 clock: EpisodeClock; every stamp is ``clock.now()``.
 on_message: called on the event loop for every frame as ``on_message(t_mono, msg)``.
 Exceptions are logged and isolated; the reader keeps going.
 on_close: called once per socket with ``close_info`` when it ends, whoever closed it.
 mirror_scheduling: also write ``scheduling`` inside ``response`` (next to ``output``), the
 placement the tools guide shows; decided by probe P3 (decisions.json
 ``mirror_scheduling_in_response``, ADAPTER 12.1). The FunctionResponse-level field is
 always written.

 Read-only state: ``session_gen`` (generation of the socket opened last: 0 for the first
 connect, +1 for every later one), ``setup_sha256`` (sha256 of the setup bytes sent last),
 ``newest_resumable_handle``, ``go_away_deadline`` (EpisodeClock seconds) and ``close_info``
 (``{t, code, reason, by, session_gen}`` with ``by`` ``"server"`` or ``"client"``).
 """

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        setup_msg: dict,
        clock: Any,
        on_message: Callable[[float, dict], None],
        on_close: Callable[[dict], None],
        *,
        open_timeout_s: float = 20.0,
        setup_timeout_s: float = 10.0,
        ping_interval_s: float = 20.0,
        ping_timeout_s: float = 20.0,
        close_timeout_s: float = 5.0,
        mirror_scheduling: bool = False,
        allow_scheduling: bool = True,
    ):
        parts = urlsplit(endpoint)
        if parts.scheme not in ("ws", "wss") or not parts.hostname:
            raise ValueError(
                f"endpoint must be a ws:// or wss:// URL, got {endpoint!r}"
            )
        if parts.query:
            raise ValueError(
                "endpoint must not carry a query string; the key is added by the session"
            )
        if not isinstance(api_key, str) or not api_key:
            raise ValueError("api_key must be a non-empty string")
        if not isinstance(setup_msg, Mapping) or set(setup_msg) != {"setup"}:
            raise ValueError("setup_msg must be exactly {'setup': {...}}")
        self._endpoint = endpoint
        self._api_key = api_key
        self._setup_msg = copy.deepcopy(dict(setup_msg))
        self._clock = clock
        self._on_message = on_message
        self._on_close = on_close
        self._open_timeout_s = open_timeout_s
        self._setup_timeout_s = setup_timeout_s
        self._ping_interval_s = ping_interval_s
        self._ping_timeout_s = ping_timeout_s
        self._close_timeout_s = close_timeout_s
        self._mirror_scheduling = mirror_scheduling
        self._allow_scheduling = allow_scheduling  # False: gemini-4-live closes 1007 on any scheduling field

        self.session_gen: int = 0
        self.setup_sha256: str = ""
        self.newest_resumable_handle: Optional[str] = None
        self.go_away_deadline: Optional[float] = None
        self.close_info: Optional[dict] = None
        self.last_setup_bytes: Optional[bytes] = None
        # ComputerUseWorld S3, S4: the screen read-out channel; False keeps G24 (no clientContent)
        self.allow_context_text: bool = False

        self._ws: Any = None
        self._reader: Optional[asyncio.Task] = None
        self._send_lock = asyncio.Lock()
        self._connects = 0
        self._accepted = False
        self._client_closing = False
        self._setup_waiter: Optional[asyncio.Future] = None
        self._finished_gens: set[int] = set()

    # ------------------------------------------------------------------ state
    @property
    def endpoint_redacted(self) -> str:
        """The connect URL as it may appear in logs."""
        return f"{self._endpoint}?key=***"

    @property
    def is_open(self) -> bool:
        """True between an accepted setup and the end of that socket."""
        return self._ws is not None and self._accepted and self.close_info is None

    def _redact(self, text: str) -> str:
        if not text:
            return text
        out = text.replace(self._api_key, "***")
        quoted = quote(self._api_key, safe="")
        return out.replace(quoted, "***") if quoted else out

    def _now(self) -> float:
        return float(self._clock.now())

    # ------------------------------------------------------------------ connect
    async def connect(self, resumption_handle: Optional[str] = None) -> SetupResult:
        """Open a socket, send the setup verbatim, wait for ``setupComplete`` (``setup_timeout_s``).

 A second call (after the previous socket ended or was closed) starts a new generation.
 With ``resumption_handle`` the setup carries ``sessionResumption: {"handle":...}``.
 """
        if self._ws is not None and self.close_info is None:
            raise RuntimeError(
                "LiveWireSession is still open; close() it before connecting again"
            )
        gen = 0 if self._connects == 0 else self.session_gen + 1
        self._connects += 1
        msg = copy.deepcopy(self._setup_msg)
        if resumption_handle is not None:
            msg["setup"]["sessionResumption"] = {"handle": resumption_handle}
        data = encode_setup(msg)
        self.close_info = None
        self.go_away_deadline = None
        self._accepted = False
        self._client_closing = False
        url = f"{self._endpoint}?key={quote(self._api_key, safe='')}"
        try:
            ws = await _ws_connect(
                url,
                max_size=None,
                open_timeout=self._open_timeout_s,
                ping_interval=self._ping_interval_s,
                ping_timeout=self._ping_timeout_s,
                close_timeout=self._close_timeout_s,
            )
        except (
            Exception
        ) as e:  # any failure to open is a non-accepted setup, never a raise
            reason = self._redact(f"connect: {type(e).__name__}: {e}")
            self.close_info = {
                "t": self._now(),
                "code": None,
                "reason": reason,
                "by": "client",
                "session_gen": gen,
            }
            logger.warning(
                f"LiveWireSession connect to {self.endpoint_redacted} failed: {reason}"
            )
            return SetupResult(False, None, None, reason)

        self._ws = ws
        self.session_gen = gen
        self._setup_waiter = asyncio.get_running_loop().create_future()
        self._reader = asyncio.create_task(self._read_loop(ws, gen))
        try:
            async with self._send_lock:
                await ws.send(data.decode("utf-8"))
        except ConnectionClosed:
            pass  # the reader records the close; the waiter below resolves from it
        self.last_setup_bytes = data
        self.setup_sha256 = hashlib.sha256(data).hexdigest()

        try:
            outcome = await asyncio.wait_for(
                asyncio.shield(self._setup_waiter), self._setup_timeout_s
            )
        except asyncio.TimeoutError:
            logger.warning(
                f"LiveWireSession gen {gen}: no setupComplete within {self._setup_timeout_s} s"
            )
            await self.close(1000)
            return SetupResult(False, None, None, "setup_timeout")
        kind, value = outcome
        if kind == "ok":
            self._accepted = True
            logger.info(
                f"LiveWireSession gen {gen} accepted by {self.endpoint_redacted} "
                f"(setup sha256 {self.setup_sha256[:12]})"
            )
            return SetupResult(True, value, None, "")
        info = value
        return SetupResult(False, None, info.get("code"), info.get("reason") or "")

    # ------------------------------------------------------------------ reader
    async def _read_loop(self, ws: Any, gen: int) -> None:
        try:
            async for raw in ws:
                t = self._now()  # stamped at arrival, before decode (G5)
                if isinstance(raw, (bytes, bytearray)):
                    raw = bytes(raw).decode("utf-8", errors="replace")
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    msg = {"_unparsed": raw[:500]}
                if not isinstance(msg, dict):
                    msg = {"_unparsed": str(raw)[:500]}
                self._ingest(t, msg)
        except asyncio.CancelledError:
            raise
        except ConnectionClosed:
            pass
        except Exception as e:  # a reader bug must still end in a recorded close
            logger.error(
                f"LiveWireSession gen {gen} reader failed: {self._redact(repr(e))}"
            )
            self._finish(gen, None, self._redact(repr(e)))
            return
        self._finish(
            gen, getattr(ws, "close_code", None), getattr(ws, "close_reason", "") or ""
        )

    def _ingest(self, t: float, msg: dict) -> None:
        waiter = self._setup_waiter
        if "setupComplete" in msg and waiter is not None and not waiter.done():
            waiter.set_result(("ok", t))
        sru = msg.get("sessionResumptionUpdate")
        if isinstance(sru, Mapping) and sru.get("resumable") and sru.get("newHandle"):
            self.newest_resumable_handle = str(sru["newHandle"])
        go_away = msg.get("goAway")
        if isinstance(go_away, Mapping):
            left = parse_duration_s(go_away.get("timeLeft"))
            if left is not None:
                self.go_away_deadline = t + left - GO_AWAY_SAFETY_MARGIN_S
        try:
            self._on_message(t, msg)
        except Exception as e:  # never let a consumer bug stop the reader (G21)
            logger.error(f"LiveWireSession on_message raised: {e!r}")

    def _finish(self, gen: int, code: Optional[int], reason: str) -> None:
        if gen in self._finished_gens:
            return
        self._finished_gens.add(gen)
        info = {
            "t": self._now(),
            "code": code,
            "reason": reason or "",
            "by": "client" if self._client_closing else "server",
            "session_gen": gen,
        }
        self.close_info = info
        waiter = self._setup_waiter
        if waiter is not None and not waiter.done():
            waiter.set_result(("closed", info))
        try:
            self._on_close(dict(info))
        except Exception as e:
            logger.error(f"LiveWireSession on_close raised: {e!r}")

    # ------------------------------------------------------------------ sends
    async def _send_json(
        self,
        obj: dict,
        guard: Optional[Callable[[], bool]] = None,
        *,
        _context_text: bool = False,
    ) -> float:
        # clientContent passes only when send_context_text built it on an allowed session
        allowed = _SENDABLE_KINDS | (
            {_CONTEXT_TEXT_KIND} if _context_text and self.allow_context_text else set()
        )
        if set(obj) - allowed or len(obj) != 1:
            raise ValueError(
                f"LiveWireSession sends only one of {sorted(_SENDABLE_KINDS)} after setup, "
                f"got {sorted(obj)}"
            )
        ws = self._ws
        if ws is None or not self._accepted or self.close_info is not None:
            raise ConnectionError(
                f"Live socket not open (close_info={self.close_info})"
            )
        # a large message (a picture) is serialized on a worker thread, before the shared send lock
        text = await asyncio.to_thread(json.dumps, obj) if "video" in (obj.get("realtimeInput") or {}) else json.dumps(obj)
        try:
            async with self._send_lock:
                if guard is not None and not guard():
                    raise SendRefused()
                await ws.send(text)
        except ConnectionClosed as e:
            raise ConnectionError(f"Live socket closed during send: {e}") from e
        return self._now()

    async def send_audio(self, pcm16k: bytes) -> float:
        """``realtimeInput.audio`` with ``audio/pcm;rate=16000``; returns the send-return stamp."""
        if not isinstance(pcm16k, (bytes, bytearray)) or not pcm16k or len(pcm16k) % 2:
            raise ValueError(
                "pcm16k must be non-empty PCM16 bytes (an even byte count)"
            )
        return await self._send_json(
            {
                "realtimeInput": {
                    "audio": {"data": _b64(bytes(pcm16k)), "mimeType": AUDIO_MIME_16K}
                }
            }
        )

    async def send_video(self, jpeg: bytes, resolution: Optional[str] = None) -> float:
        """``realtimeInput.video`` (JPEG), plus a per-message ``mediaResolution`` when given."""
        if not isinstance(jpeg, (bytes, bytearray)) or bytes(jpeg[:2]) != b"\xff\xd8":
            raise ValueError("jpeg must be JPEG bytes (starting with the SOI marker)")
        if resolution is not None and resolution not in MEDIA_RESOLUTIONS:
            raise ValueError(
                f"resolution must be one of {sorted(MEDIA_RESOLUTIONS)}, got {resolution!r}"
            )
        # (NYC World's paid pilot, owner-approved): the frame's base64 is made on a worker thread,
        # before the shared send lock, so the audio waits only for the socket send itself, never for encoding
        data = await asyncio.to_thread(_b64, bytes(jpeg))
        ri: dict[str, Any] = {
            "video": {"data": data, "mimeType": JPEG_MIME}
        }
        if resolution is not None:
            # realtimeInput.mediaResolution is a MediaResolution object; a bare enum closes the session (1007, live)
            ri["mediaResolution"] = {"level": resolution}
        return await self._send_json({"realtimeInput": ri})

    async def send_text(self, text: str) -> float:
        """``realtimeInput.text``: a short text input that starts a model turn, used once per call for
 the agent-opens kickoff. A ``realtimeInput`` kind, so G24 (no clientContent) still holds.
 Probe on gemini-3.8-live: first audio 0.73 s after the send, greeting spoken as instructed."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")
        return await self._send_json({"realtimeInput": {"text": text}})

    async def send_context_text(self, text: str) -> float:
        """Add text to the model's context without starting a turn (ComputerUseWorld S3, S4).

 Sends ``clientContent`` with one user-role text part and ``turnComplete: false``; never
 ``true``, which starts generation and cuts the model off (RV3 Issue 3). Measured on
 gemini-3.8-live: no reply, no ``interrupted``, no
 cancelled tool call; the text reaches the model with the user's next spoken turn.

 Raises:
 PermissionError: ``allow_context_text`` is False (every call without the ``screen_text`` read-out push).
 ValueError: empty text.
 """
        if not self.allow_context_text:
            raise PermissionError(
                "clientContent is off on this session (ADAPTER G24); only the screen read-out "
                "push switches it on (allow_context_text)"
            )
        if not isinstance(text, str) or not text:
            raise ValueError("context text must be a non-empty string")
        return await self._send_json(
            {
                _CONTEXT_TEXT_KIND: {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": False,
                }
            },
            _context_text=True,
        )

    async def send_tool_response(
        self,
        id: str,
        name: str,
        response: dict,
        *,
        will_continue: Optional[bool] = None,
        scheduling: Optional[str] = None,
        parts: Optional[Sequence[dict]] = None,
        guard: Optional[Callable[[], bool]] = None,
    ) -> float:
        """One ``FunctionResponse`` in a ``toolResponse`` (ADAPTER Section 3, Section 11).

 ``response`` is ``{"output": {...}}`` or ``{"error": {...}}``. ``willContinue`` and
 ``scheduling`` are written at FunctionResponse level, ``parts`` (path F images) after them,
 each only when given. ``guard`` (calc addition) is evaluated under the send lock right
 before the write; False raises ``SendRefused`` and nothing is written, so a response
 whose call the server cancelled while it waited for the lock is never sent (R-17).
 """
        if not isinstance(id, str) or not id:
            raise ValueError("a toolResponse needs a non-empty id (ADAPTER 8.3 rule 7)")
        if not isinstance(name, str) or not name:
            raise ValueError("a toolResponse needs the function name")
        if (
            not isinstance(response, Mapping)
            or len(response) != 1
            or next(iter(response)) not in ("output", "error")
        ):
            raise ValueError(
                "response must be exactly {'output': ...} or {'error': ...}"
            )
        if will_continue is not None and not isinstance(will_continue, bool):
            raise ValueError("will_continue must be a bool or None")
        if scheduling is not None and scheduling not in SCHEDULING_VALUES:
            raise ValueError(
                f"scheduling must be one of {sorted(SCHEDULING_VALUES)}, got {scheduling!r}"
            )
        if not self._allow_scheduling:
            scheduling = None
        fr: dict[str, Any] = {"id": id, "name": name, "response": dict(response)}
        if scheduling is not None and self._mirror_scheduling:
            fr["response"]["scheduling"] = scheduling  # P3 placement fallback (12.1)
        if will_continue is not None:
            fr["willContinue"] = will_continue
        if scheduling is not None:
            fr["scheduling"] = scheduling
        if parts:
            fr["parts"] = [dict(p) for p in parts]
        return await self._send_json(
            {"toolResponse": {"functionResponses": [fr]}}, guard
        )

    async def ping_rtt_ms(self, timeout_s: float = 1.0) -> float:
        """Native WebSocket ping round trip in ms, or ``PING_TIMEOUT_RTT_MS`` on timeout."""
        ws = self._ws
        if ws is None or not self._accepted or self.close_info is not None:
            raise ConnectionError("Live socket not open")
        loop = asyncio.get_running_loop()
        async with self._send_lock:
            t = loop.time()
            waiter = await ws.ping()
        try:
            await asyncio.wait_for(waiter, timeout_s)
        except asyncio.TimeoutError:
            return PING_TIMEOUT_RTT_MS
        return (loop.time() - t) * 1000.0

    # ------------------------------------------------------------------ close
    async def close(self, code: int = 1000) -> None:
        """Cancel the reader, close the socket with ``code``; idempotent."""
        ws = self._ws
        if ws is None:
            return
        self._client_closing = True
        reader = self._reader
        if reader is not None and not reader.done():
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reader
        with contextlib.suppress(Exception):
            await asyncio.wait_for(ws.close(code=code), self._close_timeout_s)
        self._finish(self.session_gen, code, "client close")
        self._ws = None
        self._reader = None
        self._accepted = False
