"""A local Gemini Live compatible websocket server in front of an open full-duplex model.

The benchmark harness talks to Gemini 3.8 Live through ``LiveWireSession``. This server speaks the same wire
protocol, as far as the harness's ``CalcGeminiAdapter`` consumes it, so the harness can drive a local model
(``backends/``) with only its endpoint, model name and prices changed.

Client to server (accepted): ``setup`` (first message), ``realtimeInput`` (``audio`` PCM16, ``video`` JPEG,
``mediaChunks``; ``text`` and activity signals are logged only), ``toolResponse.functionResponses``,
``clientContent`` (logged, its newest text is shown to the delegation agent).

Server to client (sent): ``setupComplete``; ``serverContent.modelTurn.parts[].inlineData`` with
``audio/pcm;rate=24000``; ``serverContent.outputTranscription.text``; ``serverContent.generationComplete`` then
``serverContent.turnComplete`` at a model turn end; ``toolCall.functionCalls[{id, name, args}]``;
``usageMetadata`` with the back-end Luna tokens as TEXT; ``serverContent.interrupted`` only when a backend emits
``Interrupted`` (the openai backend's Realtime protocol with ``barge_in=on``). Never sent:
``inputTranscription``, ``voiceActivity``, ``toolCallCancellation``, ``goAway``, ``sessionResumptionUpdate`` (all
optional to the adapter; see README.md).

The model steps once per 1.0 s of user audio on one worker thread; the socket loop never waits for it. A step
slower than real time makes later audio queue up; nothing is dropped, and the wait is logged as ``lag_s``.

A streaming backend (``streaming = True``, for example ``openai``) is not stepped: user audio is forwarded as it
arrives and the backend emits events whenever its remote side produces them (contract in ``backends/base.py``).
With ``concurrent = True`` several sessions run at once, each with its own backend session.

Binds the loopback address only. The ``key`` query parameter is ignored and never logged.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import collections
import concurrent.futures
import contextlib
import hashlib
import io
import itertools
import json
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Any, Optional

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from .backends import IN_RATE, OUT_RATE, STEP_BYTES, STEP_SECONDS, AudioOut, Delegate, TextOut, ToolCall, TurnEnd, Usage
from .backends.base import Interrupted, ToBrain
from .brain import AzureBrain, brain_from_path
from .backends import load_backend, BACKENDS
from .delegate import AzureLuna, DelegationRunner, LunaClient, ScriptedLuna, load_env_files, luna_usd

log = logging.getLogger("live_bridge")

LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
AUDIO_OUT_MIME = f"audio/pcm;rate={OUT_RATE}"
AUDIO_CHUNK_BYTES = OUT_RATE * 2 // 5  # 200 ms per inlineData part
HEALTH_PATHS = ("/healthz", "/health")


class _RedactKey(logging.Filter):
    """Belt and braces: no log line may carry the ``key`` query value."""

    _re = re.compile(r"(key=)[^&\s'\"]+")

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if "key=" in msg:
            record.msg = self._re.sub(r"\1***", msg)
            record.args = ()
        return True


# ---------------------------------------------------------------------------------------------- setup parsing
def _json_schema(s: Any) -> Any:
    """Gemini ``parameters`` (OpenAPI subset, upper-case types) or ``parametersJsonSchema`` to JSON Schema."""
    if isinstance(s, list):
        return [_json_schema(x) for x in s]
    if not isinstance(s, dict):
        return s
    out: dict[str, Any] = {}
    for k, v in s.items():
        if k == "type":
            out[k] = [str(t).lower() for t in v] if isinstance(v, list) else str(v).lower()
        elif k in ("properties", "$defs", "definitions", "patternProperties") and isinstance(v, dict):
            out[k] = {name: _json_schema(sub) for name, sub in v.items()}
        elif k in ("items", "additionalProperties", "not", "anyOf", "oneOf", "allOf", "prefixItems"):
            out[k] = _json_schema(v)
        else:
            out[k] = v
    return out


def gemini_tools_to_openai(setup: dict) -> list[dict]:
    tools: list[dict] = []
    for tool in setup.get("tools") or []:
        for d in (tool or {}).get("functionDeclarations") or []:
            name = d.get("name")
            if not name:
                continue
            schema = d.get("parametersJsonSchema") or d.get("parameters") or {}
            params = _json_schema(schema) if schema else {}
            if not params.get("type"):
                params["type"] = "object"
            if params.get("type") == "object" and "properties" not in params:
                params["properties"] = {}
            tools.append({
                "type": "function",
                "function": {"name": name, "description": d.get("description") or "", "parameters": params},
            })
    return tools


def system_prompt_of(setup: dict) -> str:
    si = setup.get("systemInstruction")
    if isinstance(si, str):
        return si
    if isinstance(si, dict):
        return "".join(str(p.get("text") or "") for p in si.get("parts") or [] if isinstance(p, dict))
    return ""


def _rate_of(mime: str) -> Optional[int]:
    m = re.search(r"rate=(\d+)", mime or "")
    return int(m.group(1)) if m else None


def _resample_pcm16(pcm: bytes, src: int, dst: int) -> bytes:
    import numpy as np

    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    if len(x) == 0 or src == dst:
        return pcm
    n = int(round(len(x) * dst / src))
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(y, -32768, 32767).astype("<i2").tobytes()


def _to_jpeg(data: bytes) -> bytes:
    """JPEG bytes of an image message; raises on bytes PIL cannot read (they would fail the models and Luna)."""
    from PIL import Image

    if data[:2] == b"\xff\xd8":
        Image.open(io.BytesIO(data)).verify()
        return data
    buf = io.BytesIO()
    Image.open(io.BytesIO(data)).convert("RGB").save(buf, format="JPEG", quality=90)
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------- session log
class SessionLog:
    """One jsonl file per session: every event, with ``t`` (wall) and ``t_s`` (seconds since the session start)."""

    def __init__(self, log_dir: Optional[Path], session_id: str):
        self.t0 = time.monotonic()
        self.path: Optional[Path] = None
        self._f = None
        self._lock = threading.Lock()
        if log_dir is not None:
            log_dir.mkdir(parents=True, exist_ok=True)
            self.path = log_dir / f"{session_id}.jsonl"
            self._f = open(self.path, "a", encoding="utf-8")

    def __call__(self, kind: str, **fields: Any) -> None:
        if self._f is None:
            return
        rec = {"t": round(time.time(), 3), "t_s": round(time.monotonic() - self.t0, 3), "kind": kind, **fields}
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with self._lock:
            self._f.write(line + "\n")
            self._f.flush()

    def close(self) -> None:
        with self._lock:
            if self._f is not None:
                self._f.close()
                self._f = None


# ---------------------------------------------------------------------------------------------- session
@dataclass
class Unit:
    index: int
    pcm: bytes
    frames: list[bytes]
    t_ready: float  # monotonic time the unit's last audio byte arrived


@dataclass
class Pending:
    kind: str  # "front" or "delegate"
    name: str
    backend_call_id: str = ""
    future: Optional[asyncio.Future] = None
    t_sent: float = 0.0
    acks: int = 0


@dataclass
class Stats:
    units: int = 0
    steps: int = 0
    step_s: list = field(default_factory=list)
    max_lag_s: float = 0.0
    lag_events: int = 0
    audio_in_s: float = 0.0
    audio_out_s: float = 0.0
    frames_in: int = 0
    turns: int = 0
    front_tool_calls: int = 0
    delegate_tool_calls: int = 0
    tool_responses: int = 0
    tool_images: int = 0   # inline image parts of tool responses fed to the backend
    usage_messages: int = 0
    luna_prompt_tokens: int = 0
    luna_completion_tokens: int = 0
    client_content: int = 0
    backend_usage_in: dict = field(default_factory=dict)
    backend_usage_out: dict = field(default_factory=dict)


class BridgeSession:
    def __init__(self, server: "BridgeServer", ws: ServerConnection, session_id: str):
        self.server = server
        self.cfg = server.cfg
        self.ws = ws
        self.id = session_id
        self.log = SessionLog(self.cfg.log_dir, session_id)
        self.backend = server.backend
        self.stats = Stats()
        self._send_lock = asyncio.Lock()
        self._in = bytearray()
        self._unit_frames: list[bytes] = []
        self._last_frame: Optional[bytes] = None
        self._last_frame_t = 0.0
        self._frame_event = asyncio.Event()
        self._units: asyncio.Queue = asyncio.Queue()
        self._unit_seq = itertools.count()
        self._pending: dict[str, Pending] = {}
        self._call_seq = itertools.count(1)
        self._turn_open = False
        self._context_text = ""
        self.system_prompt = ""
        self.tools: list[dict] = []
        self.delegation: Optional[DelegationRunner] = None
        self._fatal: Optional[str] = None
        self._drop_queued = False
        self.stream: Any = None  # the backend session of a streaming backend
        # (each open model gets the back brain its design expects): the backend's own brain runtime
        # (make_brain), its Azure brain model, the frame ring the runtimes read, and the micro-USD already reported
        self.brain: Optional[AzureBrain] = None
        self.brain_runtime: Any = None
        self.frame_ring: collections.deque = collections.deque(maxlen=120)   # (monotonic t, jpeg)
        self._brain_micro_sent = 0
        self._setup_sent = asyncio.Event()

    # ------------------------------------------------------------------ sending
    async def _send(self, obj: dict) -> None:
        text = json.dumps(obj)
        async with self._send_lock:
            await self.ws.send(text)

    async def _send_audio(self, pcm24: bytes) -> None:
        if len(pcm24) % 2:
            pcm24 = pcm24[:-1]
        for i in range(0, len(pcm24), AUDIO_CHUNK_BYTES):
            chunk = pcm24[i : i + AUDIO_CHUNK_BYTES]
            await self._send({"serverContent": {"modelTurn": {"parts": [
                {"inlineData": {"mimeType": AUDIO_OUT_MIME, "data": base64.b64encode(chunk).decode("ascii")}}
            ]}}})
        self.stats.audio_out_s += len(pcm24) / 2 / OUT_RATE

    async def _end_turn(self) -> None:
        await self._send({"serverContent": {"generationComplete": True}})
        await self._send({"serverContent": {"turnComplete": True}})
        self._turn_open = False
        self.stats.turns += 1

    async def _send_tool_call(self, call_id: str, name: str, args: dict) -> None:
        await self._send({"toolCall": {"functionCalls": [{"id": call_id, "name": name, "args": args}]}})

    async def report_usage(self, prompt_tokens: int, completion_tokens: int) -> None:
        """Back-end Luna tokens as TEXT, in the shape ``GeminiWireProvider._parse_usage`` reads (one delta)."""
        um = {
            "promptTokenCount": int(prompt_tokens),
            "responseTokenCount": int(completion_tokens),
            "totalTokenCount": int(prompt_tokens) + int(completion_tokens),
            "promptTokensDetails": [{"modality": "TEXT", "tokenCount": int(prompt_tokens)}],
            "responseTokensDetails": [{"modality": "TEXT", "tokenCount": int(completion_tokens)}],
        }
        self.stats.usage_messages += 1
        self.stats.luna_prompt_tokens += int(prompt_tokens)
        self.stats.luna_completion_tokens += int(completion_tokens)
        self.log("usage_sent", usage=um, usd=luna_usd(prompt_tokens, completion_tokens))
        with contextlib.suppress(ConnectionClosed):
            await self._send({"usageMetadata": um})

    async def _send_backend_usage(self, ev: Usage) -> None:
        """A streaming backend's own usage delta, by modality, in the shape ``_parse_usage`` reads."""
        p = {str(k).upper(): int(v) for k, v in (ev.prompt or {}).items() if int(v or 0) > 0}
        r = {str(k).upper(): int(v) for k, v in (ev.response or {}).items() if int(v or 0) > 0}
        if not p and not r:
            return
        pt, rt = sum(p.values()), sum(r.values())
        um = {"promptTokenCount": pt, "responseTokenCount": rt, "totalTokenCount": pt + rt,
              "promptTokensDetails": [{"modality": m, "tokenCount": n} for m, n in p.items()],
              "responseTokensDetails": [{"modality": m, "tokenCount": n} for m, n in r.items()]}
        st = self.stats
        st.usage_messages += 1
        for m, n in p.items():
            st.backend_usage_in[m] = st.backend_usage_in.get(m, 0) + n
        for m, n in r.items():
            st.backend_usage_out[m] = st.backend_usage_out.get(m, 0) + n
        self.log("usage_sent", usage=um, source="backend", note=ev.note)
        with contextlib.suppress(ConnectionClosed):
            await self._send({"usageMetadata": um})

    async def _emit_from_stream(self, events: list) -> None:
        """A streaming backend's events; nothing reaches the client before setupComplete."""
        await self._setup_sent.wait()
        other = [_event_summary(e) for e in events if not isinstance(e, AudioOut)]
        if other:  # audio deltas are counted in the close summary, not logged one by one
            self.log("stream_events", events=other)
        await self._emit(events)

    async def _stream_failed(self, reason: str) -> None:
        """Called by a streaming backend session when its remote side is gone: the client socket is closed."""
        self.log("backend_stream_failed", error=str(reason)[:500])
        log.warning(f"session {self.id}: backend stream failed: {str(reason)[:300]}")
        self._fatal = "backend stream failed"
        with contextlib.suppress(Exception):
            await self.ws.close(1011, "backend stream failed")

    # ------------------------------------------------------------------ delegation host
    async def call_tool(self, name: str, args: dict, timeout_s: float) -> dict:
        call_id = f"dlg_{next(self._call_seq)}"
        fut = asyncio.get_running_loop().create_future()
        self._pending[call_id] = Pending("delegate", name, future=fut, t_sent=time.monotonic())
        self.stats.delegate_tool_calls += 1
        self.log("tool_call_sent", source="delegate", id=call_id, name=name, args=args)
        await self._send_tool_call(call_id, name, args)
        try:
            return await asyncio.wait_for(fut, timeout_s)
        finally:
            self._pending.pop(call_id, None)

    async def frame_after(self, t: float, wait_s: float) -> Optional[bytes]:
        end = time.monotonic() + wait_s
        while self._last_frame_t <= t and time.monotonic() < end:
            self._frame_event.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._frame_event.wait(), max(0.01, end - time.monotonic()))
        return self._last_frame

    def latest_frame(self) -> Optional[bytes]:
        return self._last_frame

    def inject(self, text: str) -> None:
        try:
            self.backend.inject_backend_text(text)
            self.log("backend_text_injected", text=text)
        except NotImplementedError:
            self.log("backend_text_unsupported", backend=self.backend.name, text=text)

    # ------------------------------------------------------------------ the session
    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        self.log("connect", backend=self.backend.name, remote=str(self.ws.remote_address[0]))
        try:
            raw = await asyncio.wait_for(self.ws.recv(), self.cfg.setup_wait_s)
        except (asyncio.TimeoutError, ConnectionClosed):
            self.log("no_setup")
            await self.ws.close(1007, "no setup message")
            return
        try:
            msg = json.loads(raw)
            setup = msg["setup"]
            if not isinstance(setup, dict) or len(msg) != 1:
                raise ValueError("the first message must be exactly {'setup': {...}}")
        except (ValueError, KeyError, TypeError) as e:
            self.log("bad_setup", error=str(e)[:300])
            await self.ws.close(1007, f"invalid setup: {e}"[:120])
            return
        self.system_prompt = system_prompt_of(setup)
        self.tools = gemini_tools_to_openai(setup)
        resumption = setup.get("sessionResumption") or {}
        self.log(
            "setup", model=setup.get("model"), setup_keys=sorted(setup),
            system_prompt=self.system_prompt,
            system_prompt_sha256=hashlib.sha256(self.system_prompt.encode()).hexdigest(),
            tools=[t["function"]["name"] for t in self.tools],
            tools_openai=self.tools,
            generation_config=setup.get("generationConfig"),
            resumption_handle_given=bool(resumption.get("handle")),
        )
        if resumption.get("handle"):
            log.warning("setup carries a resumption handle; the bridge cannot resume, the session starts fresh")
        t0 = time.monotonic()
        try:
            if getattr(self.backend, "streaming", False):
                self.stream = self.backend.open_session(log=self.log)
                await self.stream.start(self.system_prompt, self.tools, self._emit_from_stream, fail=self._stream_failed)
            else:
                await loop.run_in_executor(self.server.step_pool, self.backend.start, self.system_prompt, self.tools)
        except Exception as e:
            log.exception("backend.start failed")
            self.log("backend_start_failed", error=f"{type(e).__name__}: {e}"[:500])
            if self.stream is not None:
                with contextlib.suppress(Exception):
                    await self.stream.close()
            await self.ws.close(1011, "backend start failed")
            return
        self.log("backend_started", start_s=round(time.monotonic() - t0, 3))
        if not await self._start_brain():
            return
        if self.brain_runtime is None and self.server.luna is not None:
            self.delegation = DelegationRunner(
                luna=self.server.luna, host=self, system_prompt=self.system_prompt, tools=self.tools,
                max_tool_calls=self.cfg.delegate_max_tool_calls, wall_cap_s=self.cfg.delegate_wall_cap_s,
                image_detail=self.cfg.luna_image_detail,
            )
        stepper = asyncio.create_task(self._stepper())
        try:
            await self._send({"setupComplete": {}})
            self._setup_sent.set()
            self.log("setup_complete_sent")
            async for raw in self.ws:
                if self._fatal:
                    break
                await self._on_message(raw)
                if stepper.done():
                    break
        except ConnectionClosed:
            pass
        finally:
            await self._finish(stepper)

    async def _start_brain(self) -> bool:
        """Build the backend's own brain runtime when the backend asks for one (``brain_wanted``). The brain model is the
 URL's ``/brain/<model>[:<effort>]/`` prefix, else ``--brain-model``/``--brain-effort``. False: session closed."""
        wants = getattr(self.backend, "brain_wanted", None)
        if not callable(wants) or not wants():
            return True
        try:
            model, effort = brain_from_path(getattr(getattr(self.ws, "request", None), "path", "") or "")
        except ValueError as e:
            self.log("brain_refused", error=str(e)[:300])
            await self.ws.close(1008, str(e)[:120])
            return False
        model = model or self.cfg.brain_model
        if effort is None:
            effort = self.cfg.brain_effort or getattr(self.backend, "brain_default_effort", None)
        if not model:
            self.log("brain_refused", error="the backend runs with a brain but no brain model was given")
            await self.ws.close(1008, "no brain model (URL /brain/<model>/ or --brain-model)")
            return False
        self.brain = AzureBrain(model, effort or None, log=self.log, on_usage=self._brain_usage)
        try:
            self.brain_runtime = self.backend.make_brain(host=self, brain=self.brain, system_prompt=self.system_prompt,
                                                         tools=self.tools)
            start = getattr(self.brain_runtime, "start", None)
            if start is not None:
                res = start()
                if asyncio.iscoroutine(res):
                    await res
        except Exception as e:
            log.exception("brain runtime start failed")
            self.log("brain_start_failed", error=f"{type(e).__name__}: {e}"[:500])
            await self.ws.close(1011, "brain start failed")
            return False
        self.log("brain_started", model=model, effort=effort, runtime=type(self.brain_runtime).__name__)
        return True

    async def _brain_usage(self, reply: Any) -> None:
        """Each brain request's list price goes to the client at once, as AUDIO response units of 1e-6 USD (the a1/a2
 convention: the run sets ``audio_out_per_mtok=1.0``); the running remainder keeps the total exact."""
        total = int(round(self.brain.totals.usd * 1e6))
        units, self._brain_micro_sent = total - self._brain_micro_sent, total
        if units > 0:
            await self._send_backend_usage(Usage(response={"AUDIO": units}, note=(
                f"brain {self.brain.model} USD in micro-USD units: in {reply.input_tokens} (cached {reply.cached_tokens}), "
                f"out {reply.output_tokens} (reasoning {reply.reasoning_tokens}), {reply.usd:.6f} USD")))

    def recent_frames(self, since_t: Optional[float] = None, until_t: Optional[float] = None) -> list:
        """The frame ring as ``(monotonic t, jpeg)``, oldest first, optionally within ``[since_t, until_t]``."""
        return [(t, j) for t, j in self.frame_ring
                if (since_t is None or t >= since_t) and (until_t is None or t <= until_t)]

    async def _finish(self, stepper: asyncio.Task) -> None:
        leftover = len(self._in)
        # the worker thread cannot be interrupted mid-step: the running step ends, queued units are skipped
        self._drop_queued = True
        await self._units.put(None)
        with contextlib.suppress(BaseException):
            await stepper
        if self.delegation is not None:
            await self.delegation.close()
        if self.brain_runtime is not None:
            with contextlib.suppress(BaseException):
                await self.brain_runtime.close()
        if self.brain is not None:
            await self.brain.close()
        for p in self._pending.values():
            if p.future is not None and not p.future.done():
                p.future.cancel()
        if self.stream is not None:
            with contextlib.suppress(Exception):
                await self.stream.close()
        else:
            with contextlib.suppress(Exception):
                await asyncio.get_running_loop().run_in_executor(self.server.step_pool, self.backend.close)
        st = self.stats
        summary = {
            "units": st.units, "steps": st.steps, "audio_in_s": round(st.audio_in_s, 3),
            "audio_out_s": round(st.audio_out_s, 3), "frames_in": st.frames_in, "tool_images": st.tool_images, "turns": st.turns,
            "step_s_mean": round(sum(st.step_s) / len(st.step_s), 4) if st.step_s else None,
            "step_s_max": round(max(st.step_s), 4) if st.step_s else None,
            "max_lag_s": round(st.max_lag_s, 3), "lag_events": st.lag_events,
            "front_tool_calls": st.front_tool_calls, "delegate_tool_calls": st.delegate_tool_calls,
            "tool_responses": st.tool_responses, "usage_messages": st.usage_messages,
            "luna_prompt_tokens": st.luna_prompt_tokens, "luna_completion_tokens": st.luna_completion_tokens,
            "luna_usd": round(luna_usd(st.luna_prompt_tokens, st.luna_completion_tokens), 6),
            "client_content": st.client_content, "leftover_audio_bytes": leftover,
            "backend_usage_in": st.backend_usage_in, "backend_usage_out": st.backend_usage_out,
            "close_code": self.ws.close_code, "close_reason": self.ws.close_reason,
        }
        if self.brain is not None:
            summary["brain"] = {"model": self.brain.model, "effort": self.brain.effort, **self.brain.totals.as_dict(),
                                "micro_usd_reported": self._brain_micro_sent}
            st_fn = getattr(self.brain_runtime, "summary", None)
            if callable(st_fn):
                with contextlib.suppress(Exception):
                    summary["brain"]["runtime"] = st_fn()
        if self.delegation is not None:
            d = self.delegation.stats
            summary["delegations"] = {"n": d.n, "replaced": d.replaced, "tool_calls": d.tool_calls,
                                      "luna_calls": d.luna_calls, "timeouts": d.timeouts, "errors": d.errors,
                                      "durations_s": d.durations_s}
        self.log("close", **summary)
        log.info(f"session {self.id} closed: {json.dumps(summary, default=str)}")
        self.log.close()

    async def _on_message(self, raw: Any) -> None:
        if isinstance(raw, (bytes, bytearray)):
            raw = bytes(raw).decode("utf-8", errors="replace")
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            self.log("unparsed_message", head=raw[:200])
            return
        if not isinstance(msg, dict):
            self.log("unparsed_message", head=str(raw)[:200])
            return
        for key, value in msg.items():
            if key == "realtimeInput" and isinstance(value, dict):
                self._on_realtime(value)
            elif key == "toolResponse" and isinstance(value, dict):
                for fr in value.get("functionResponses") or []:
                    if isinstance(fr, dict):
                        self._on_tool_response(fr)
            elif key == "clientContent" and isinstance(value, dict):
                self.stats.client_content += 1
                texts = [str(p.get("text") or "") for t in value.get("turns") or [] for p in (t or {}).get("parts") or []
                         if isinstance(p, dict)]
                self._context_text = "\n".join(x for x in texts if x)
                self.log("client_content", turn_complete=value.get("turnComplete"), text=self._context_text)
            else:
                self.log("unknown_client_field", field=key)

    def _on_realtime(self, ri: dict) -> None:
        media: list[dict] = []
        for k in ("audio", "video"):
            if isinstance(ri.get(k), dict):
                media.append(ri[k])
        media += [c for c in ri.get("mediaChunks") or [] if isinstance(c, dict)]
        for blob in media:
            mime = str(blob.get("mimeType") or "")
            data = blob.get("data") or ""
            try:
                raw = base64.b64decode(data + "=" * (-len(data) % 4))
            except ValueError:
                self.log("bad_media", mime=mime)
                continue
            if mime.startswith("audio/"):
                self._on_audio(raw, mime)
            elif mime.startswith("image/"):
                self._on_frame(raw, mime, ri.get("mediaResolution"))
            else:
                self.log("unknown_media", mime=mime, bytes=len(raw))
        for k in ri:
            if k not in ("audio", "video", "mediaChunks", "mediaResolution"):
                self.log("realtime_input_ignored", field=k, value=ri[k] if k == "text" else None)

    def _on_audio(self, pcm: bytes, mime: str) -> None:
        rate = _rate_of(mime) or IN_RATE
        if self.stream is not None:
            self.stats.audio_in_s += len(pcm) / 2 / rate
            self.stream.feed_audio(pcm, rate)
            return
        if rate != IN_RATE:
            pcm = _resample_pcm16(pcm, rate, IN_RATE)
        self._in += pcm
        self.stats.audio_in_s += len(pcm) / 2 / IN_RATE
        while len(self._in) >= STEP_BYTES:
            unit_pcm = bytes(self._in[:STEP_BYTES])
            del self._in[:STEP_BYTES]
            frames = self._unit_frames[-self.cfg.max_frames_per_step :]
            if not frames and self._last_frame is not None:
                frames = [self._last_frame]
            self._unit_frames = []
            unit = Unit(next(self._unit_seq), unit_pcm, frames, time.monotonic())
            self.stats.units += 1
            self._units.put_nowait(unit)

    def _on_frame(self, data: bytes, mime: str, resolution: Any, tool: Optional[str] = None) -> None:
        try:
            jpeg = _to_jpeg(data)
        except Exception as e:
            self.log("bad_frame", mime=mime, error=str(e)[:200])
            return
        if self.stream is not None:   # a streaming backend decides itself when to use a frame (openai: frames=on)
            # a tool's own image (zoom's crop) goes to feed_tool_image when the backend has one, so it is sent with
            # the tool result whatever its frame moments are; otherwise it is an ordinary frame
            feed = (getattr(self.stream, "feed_tool_image", None) if tool else None) or getattr(self.stream, "feed_frame", None)
            if feed is not None:
                feed(jpeg)
        elif tool and callable(getattr(self.backend, "tool_image", None)):
            # a step backend with a tool_image hook (qwen3omni) pins the crop for its next turn itself;
            # it is counted and logged, but is not a screen frame (not in _unit_frames, not _last_frame)
            try:
                self.backend.tool_image(jpeg, tool)
            except Exception as e:
                self.log("backend_tool_image_failed", error=f"{type(e).__name__}: {e}"[:300])
            self.stats.frames_in += 1
            self.log("frame_in", bytes=len(jpeg), mime=mime, media_resolution=resolution, unit=self.stats.units,
                     tool=tool, hook="tool_image")
            return
        self._unit_frames.append(jpeg)
        self._last_frame = jpeg
        self._last_frame_t = time.monotonic()
        ring = getattr(self, "frame_ring", None)   # tests build bare sessions without __init__
        if ring is not None:
            ring.append((self._last_frame_t, jpeg))
        self._frame_event.set()
        self.stats.frames_in += 1
        self.log("frame_in", bytes=len(jpeg), mime=mime, media_resolution=resolution, unit=self.stats.units,
                 **({"tool": tool} if tool else {}))

    def _on_tool_response(self, fr: dict) -> None:
        self.stats.tool_responses += 1
        call_id = str(fr.get("id") or "")
        name = str(fr.get("name") or "")
        response = fr.get("response")
        will_continue = fr.get("willContinue")
        parts = fr.get("parts") or []
        self.log("tool_response", id=call_id, name=name, response=response, will_continue=will_continue,
                 scheduling=fr.get("scheduling"), n_parts=len(parts))
        p = self._pending.get(call_id)
        if p is None:
            self.log("tool_response_unmatched", id=call_id, name=name)
            return
        if will_continue is True:
            p.acks += 1  # interim ack: the final response follows with the same id
            return
        if p.kind == "delegate":
            if p.future is not None and not p.future.done():
                p.future.set_result({"id": call_id, "name": name, "response": response, "parts": parts})
            return
        self._pending.pop(call_id, None)
        # a functionResponse's inline image parts (CUW zoom's crop, delivery path F) reach the backend
        # through the frame input, before the JSON result, so every backend sees the crop with the tool result
        # (before this, only json.dumps(response) went through and the crop was dropped for every bridge model)
        for part in parts:
            inline = (part or {}).get("inlineData") if isinstance(part, dict) else None
            mime = str((inline or {}).get("mimeType") or "")
            if not mime.startswith("image/"):
                continue
            data = str(inline.get("data") or "")
            try:
                raw = base64.b64decode(data + "=" * (-len(data) % 4))
            except ValueError:
                self.log("bad_tool_image", id=call_id, name=name, mime=mime)
                continue
            self.stats.tool_images += 1
            self._on_frame(raw, mime, "tool_response", tool=name)
        result = json.dumps(response, ensure_ascii=False)
        try:
            (self.stream or self.backend).tool_result(p.backend_call_id, p.name, result)
        except Exception as e:
            self.log("backend_tool_result_failed", error=f"{type(e).__name__}: {e}"[:300])

    # ------------------------------------------------------------------ the stepper
    async def _stepper(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            unit = await self._units.get()
            if unit is None or self._drop_queued:
                return
            t_start = time.monotonic()
            lag_s = t_start - unit.t_ready
            try:
                events = await loop.run_in_executor(self.server.step_pool, self.backend.step, unit.pcm, unit.frames)
            except Exception as e:
                log.exception("backend.step failed")
                self.log("step_failed", unit=unit.index, error=f"{type(e).__name__}: {e}"[:500])
                self._fatal = "backend step failed"
                with contextlib.suppress(Exception):
                    await self.ws.close(1011, "backend step failed")
                return
            t_done = time.monotonic()
            step_s = t_done - t_start
            st = self.stats
            st.steps += 1
            st.step_s.append(step_s)
            st.max_lag_s = max(st.max_lag_s, lag_s)
            queued = self._units.qsize()
            if step_s > STEP_SECONDS or lag_s > self.cfg.lag_warn_s:
                st.lag_events += 1
                if st.lag_events <= 5 or st.lag_events % 30 == 0:
                    log.warning(f"session {self.id}: step {unit.index} took {step_s:.3f} s, lag {lag_s:.3f} s, "
                                f"{queued} units queued (audio kept, nothing dropped)")
            self.log("step", unit=unit.index, step_s=round(step_s, 4), lag_s=round(lag_s, 4), queued=queued,
                     frames=len(unit.frames), events=[_event_summary(e) for e in events or []])
            try:
                await self._emit(events or [])
            except ConnectionClosed:
                return

    async def _emit(self, events: list) -> None:
        for ev in events:
            if isinstance(ev, AudioOut):
                if ev.pcm16_24k:
                    self._turn_open = True
                    await self._send_audio(ev.pcm16_24k)
            elif isinstance(ev, TextOut):
                if ev.text:
                    self._turn_open = True
                    await self._send({"serverContent": {"outputTranscription": {"text": ev.text}}})
            elif isinstance(ev, TurnEnd):
                if self._turn_open:
                    await self._end_turn()
                else:
                    self.log("turn_end_without_turn")
            elif isinstance(ev, ToolCall):
                wire_id = ev.call_id or f"call_{next(self._call_seq)}"
                if wire_id in self._pending:
                    wire_id = f"{wire_id}_{next(self._call_seq)}"
                args = ev.args if isinstance(ev.args, dict) else {"value": ev.args}
                self._pending[wire_id] = Pending("front", ev.name, backend_call_id=ev.call_id, t_sent=time.monotonic())
                self.stats.front_tool_calls += 1
                self.log("tool_call_sent", source="front", id=wire_id, backend_call_id=ev.call_id, name=ev.name,
                         args=args, declared=ev.name in {t["function"]["name"] for t in self.tools})
                await self._send_tool_call(wire_id, ev.name, args)
            elif isinstance(ev, Usage):
                await self._send_backend_usage(ev)
            elif isinstance(ev, Interrupted):   # the client drops unplayed model audio (openai realtime)
                await self._send({"serverContent": {"interrupted": True}})
            elif isinstance(ev, ToBrain):
                if self.brain_runtime is None:
                    self.log("to_brain_without_runtime", payload=ev.payload)
                else:
                    self.brain_runtime.on_backend_event(ev.payload)
            elif isinstance(ev, Delegate):
                self.log("delegate", text=ev.text)
                if self.brain_runtime is not None:
                    self.brain_runtime.on_delegate(ev.text)
                elif self.delegation is None:
                    self.log("delegate_unavailable", reason="no Luna client (start the bridge with --env-file)")
                    self.inject("The back-end agent is not available, so the task was not done.")
                else:
                    self.delegation.submit(ev.text)
            else:
                self.log("unknown_backend_event", type=type(ev).__name__)


def _event_summary(ev: Any) -> dict:
    if isinstance(ev, AudioOut):
        return {"type": "audio", "s": round(len(ev.pcm16_24k) / 2 / OUT_RATE, 3)}
    if isinstance(ev, TextOut):
        return {"type": "text", "text": ev.text}
    if isinstance(ev, ToolCall):
        return {"type": "tool_call", "id": ev.call_id, "name": ev.name, "args": ev.args}
    if isinstance(ev, Delegate):
        return {"type": "delegate", "text": ev.text}
    if isinstance(ev, TurnEnd):
        return {"type": "turn_end"}
    if isinstance(ev, Usage):
        return {"type": "usage", "prompt": ev.prompt, "response": ev.response}
    if isinstance(ev, Interrupted):
        return {"type": "interrupted"}
    if isinstance(ev, ToBrain):
        return {"type": "to_brain", "payload": ev.payload}
    return {"type": type(ev).__name__}


# ---------------------------------------------------------------------------------------------- server
@dataclass
class BridgeConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    log_dir: Optional[Path] = None
    max_frames_per_step: int = 4
    setup_wait_s: float = 30.0
    busy_wait_s: float = 8.0
    lag_warn_s: float = 0.5
    delegate_max_tool_calls: int = 12
    delegate_wall_cap_s: float = 120.0
    luna_image_detail: str = "auto"
    brain_model: Optional[str] = None     # default brain for backends that run their own (make_brain)
    brain_effort: Optional[str] = None


class BridgeServer:
    def __init__(self, cfg: BridgeConfig, backend: Any, luna: Optional[LunaClient] = None):
        if cfg.host not in LOOPBACK_HOSTS:
            raise ValueError(f"the bridge binds the loopback address only, got --host {cfg.host!r}")
        self.cfg = cfg
        self.backend = backend
        self.luna = luna
        self.step_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="step")
        self.ready = True
        self.sessions = 0
        self.active: Optional[BridgeSession] = None
        self.n_active = 0
        self._lock: Optional[asyncio.Lock] = None
        self._server: Any = None

    def _health(self, connection: ServerConnection, request: Any) -> Any:
        path = request.path.split("?", 1)[0]
        if path not in HEALTH_PATHS:
            return None
        body = json.dumps({"ok": self.ready, "backend": getattr(self.backend, "name", "?"),
                           "session_active": self.active is not None, "active_sessions": self.n_active,
                           "sessions": self.sessions,
                           "delegation": self.luna is not None, "brain_model": self.cfg.brain_model,
                           "brain": bool(callable(getattr(self.backend, "brain_wanted", None)) and self.backend.brain_wanted())}) + "\n"
        status = HTTPStatus.OK if self.ready else HTTPStatus.SERVICE_UNAVAILABLE
        return connection.respond(status, body)

    async def _handler(self, ws: ServerConnection) -> None:
        assert self._lock is not None
        if getattr(self.backend, "streaming", False) and getattr(self.backend, "concurrent", False):
            await self._run_concurrent(ws)
            return
        try:
            await asyncio.wait_for(self._lock.acquire(), self.cfg.busy_wait_s)
        except asyncio.TimeoutError:
            log.warning("a second connection while a session is active: refused with 1013")
            await ws.close(1013, "bridge busy: one session at a time")
            return
        try:
            self.sessions += 1
            sid = time.strftime("%Y%m%dT%H%M%S") + f"_s{self.sessions}"
            session = BridgeSession(self, ws, sid)
            self.active = session
            log.info(f"session {sid} open")
            await session.run()
        except Exception:
            log.exception("session failed")
            with contextlib.suppress(Exception):
                await ws.close(1011, "bridge error")
        finally:
            self.active = None
            self._lock.release()

    async def _run_concurrent(self, ws: ServerConnection) -> None:
        """A streaming backend with independent remote sessions: no lock, one backend session per socket."""
        self.sessions += 1
        sid = time.strftime("%Y%m%dT%H%M%S") + f"_s{self.sessions}"
        session = BridgeSession(self, ws, sid)
        self.n_active += 1
        self.active = session
        log.info(f"session {sid} open ({self.n_active} active)")
        try:
            await session.run()
        except Exception:
            log.exception("session failed")
            with contextlib.suppress(Exception):
                await ws.close(1011, "bridge error")
        finally:
            self.n_active -= 1
            if self.active is session:
                self.active = None

    async def start(self) -> None:
        self._lock = asyncio.Lock()
        self._server = await serve(
            self._handler, self.cfg.host, self.cfg.port, process_request=self._health,
            max_size=32 * 1024 * 1024, compression=None, ping_interval=20, ping_timeout=20,
        )
        log.info(f"live bridge ({getattr(self.backend, 'name', '?')}) listening on ws://{self.cfg.host}:{self.cfg.port}/ "
                 f"(health: http://{self.cfg.host}:{self.cfg.port}/healthz)")

    @property
    def port(self) -> int:
        return self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        self.step_pool.shutdown(wait=False)


def _parse_opts(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"--backend-opt expects KEY=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        out[k] = v
    return out


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m live_bridge.server", description=__doc__.split("\n")[0])
    ap.add_argument("--backend", choices=BACKENDS, required=True)
    ap.add_argument("--host", default="127.0.0.1", help="loopback only: 127.0.0.1, ::1 or localhost")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--env-file", action="append", default=None,
                    help="dotenv file with the Azure Luna and OpenAI credentials (never printed); repeat it to load more, "
                         "a later file winning for a name both set")
    ap.add_argument("--log-dir", default=None, help="per-session jsonl logs")
    ap.add_argument("--model-path", default=None)
    ap.add_argument("--backend-opt", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--max-frames-per-step", type=int, default=4)
    ap.add_argument("--no-delegation", action="store_true", help="no Luna back-end agent (Delegate events refused)")
    ap.add_argument("--luna-deployment", default=None, help="default: $CALC_LUNA_AZURE_DEPLOYMENT or gpt-5.6-luna")
    ap.add_argument("--luna-reasoning-effort", default=None,
                    help="sent only on Luna calls without tools (see delegate.AzureLuna)")
    ap.add_argument("--luna-max-completion-tokens", type=int, default=2048)
    ap.add_argument("--luna-image-detail", default="auto", choices=["auto", "low", "high"])
    ap.add_argument("--delegate-max-tool-calls", type=int, default=12)
    ap.add_argument("--delegate-wall-cap-s", type=float, default=120.0)
    ap.add_argument("--luna-stub", action="store_true", help="tests only: a scripted Luna, no network, no cost")
    ap.add_argument("--brain-model", default=None, choices=["gpt-6-luna", "gpt-6-astra"],
                    help="default Azure brain of a backend with its own brain runtime (a URL /brain/<model>/ wins)")
    ap.add_argument("--brain-effort", default=None, help="default brain reasoning effort (else the backend's upstream one)")
    args = ap.parse_args(argv)

    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(_RedactKey())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[handler])
    logging.getLogger("websockets").setLevel(logging.WARNING)
    for noisy in ("LiteLLM", "litellm", "httpx", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    if args.host not in LOOPBACK_HOSTS:
        log.error(f"refusing --host {args.host!r}: the bridge binds the loopback address only")
        return 2
    if args.env_file:  # also for --no-delegation: a remote backend reads its key from it
        report = load_env_files(args.env_file)
        log.info(f"env files loaded ({len(report['files'])}): {len(report['loaded'])} names set, {len(report['kept'])} already set, "
                 f"aliases {report['aliased']}, missing {report['missing']}")
    luna = None
    if args.luna_stub:
        luna = ScriptedLuna()
        log.info("delegation on: scripted stub (no network)")
    elif not args.no_delegation:
        missing = [n for n in ("AZURE_API_KEY", "AZURE_API_BASE", "AZURE_API_VERSION") if not os.environ.get(n)]
        if missing:
            log.warning(f"delegation off: {missing} not set (pass --env-file)")
        else:
            luna = AzureLuna(deployment=args.luna_deployment or "", reasoning_effort=args.luna_reasoning_effort or None,
                             max_completion_tokens=args.luna_max_completion_tokens)
            log.info(f"delegation on: {luna.model}")
    log.info(f"loading backend {args.backend}")
    t0 = time.monotonic()
    backend = load_backend(args.backend, args.model_path, **_parse_opts(args.backend_opt))
    log.info(f"backend {args.backend} loaded in {time.monotonic() - t0:.1f} s")
    cfg = BridgeConfig(
        host=args.host, port=args.port, log_dir=Path(args.log_dir) if args.log_dir else None,
        max_frames_per_step=args.max_frames_per_step, delegate_max_tool_calls=args.delegate_max_tool_calls,
        delegate_wall_cap_s=args.delegate_wall_cap_s, luna_image_detail=args.luna_image_detail,
        brain_model=args.brain_model, brain_effort=args.brain_effort,
    )
    server = BridgeServer(cfg, backend, luna)

    async def _run() -> None:
        await server.start()
        await asyncio.Future()

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
