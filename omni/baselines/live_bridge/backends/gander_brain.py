# Portions of this file are copied or adapted from Omni-Interaction-Agent (Gander), https://github.com/Omni-Interaction-Gander/Omni-Interaction-Agent (revision 847ad12f),
# Copyright its authors, licensed under the Apache License, Version 2.0 (see licenses/Apache-2.0.txt).
# Changes: prompts, timing rules, the ASR turn segmenter and the thinker input builders are copied or ported; the thinker runs on a different chat model and is wired into the live bridge.
"""Gander's Cerebellum plus back brain, run inside the live bridge.

Plain version: Gander is a fast voice model (the front brain) that never does work itself. It only calls three tools
(task_start, task_send, task_resolve). A runtime around it turns each call into a job for a slow thinker (the back
brain), and hands the thinker's progress notes and results back to the voice model as short "worker_delivery"
messages. Upstream the thinker is Codex driven by GPT-5.6; here it is an Azure GPT-6 model. Everything else (what the
voice model sees, the immediate replies, the timing rules, the prompts the thinker gets) is copied from upstream.

Upstream root: Gander/gander_runtime/gander_runtime (RT) and Gander/minicpm_ft/mcpmft (FT), under
baselines. Upstream helpers are imported (not copied) where they import cleanly:
RT lean_realtime (control_tool_response, worker_delivery_response, TaskToolHandler parsers), RT lean_control
(resolve_target), RT coordination (render_task_slate, coarse_task_status, ContractBody, WorkerPolicyView,
TaskControlResult, TurnEnvelope), RT prompt, RT providers/codex (prompts, FINAL_OUTPUT_SCHEMA, input builders,
_parse_result), RT worker_tools (tool schemas and validation), FT tool_protocol (names).

Pieces in this file:
- AsrTurnSegmenter: port of the browser client's turn cutting (FT infer/static/app.js:1255-1330, 1396-1430), because
 the bridge is the only "browser" here and upstream task tools need a trusted turn.final.
- AsrPipeline: posts each cut utterance to upstream's ASR server (FT infer/asr.py, RT asr_process.py) one at a time
 (app.js asrQueue, 1345) and reports the final text (submitFinalTurn, app.js:888-905).
- GanderBrainRuntime: the Gateway/TaskToolsRealtimeCoordinator (RT task_tools_online.py, gateway.py) plus the Codex
 worker (RT providers/codex.py), with the thinker on AzureBrain.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import dataclasses
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

from ..brain import flat_tools

GANDER_REPO = Path("baselines/Gander")
IN_RATE = 16000

# ---------------------------------------------------------------------------------------------- upstream imports


def ensure_upstream_path() -> None:
    for sub in ("minicpm_ft", "gander_runtime"):
        p = str(GANDER_REPO / sub)
        if p not in sys.path:
            sys.path.insert(0, p)


# ---------------------------------------------------------------------------------------------- ASR turn cutting
# FT infer/static/app.js:3-23 (constants), gate slider default -46 dB (index.html:71), BUFFER_SIZE 4096 at the
# microphone rate (app.js:5): about 1365 samples at 16 kHz.
ASR_END_SILENCE_SAMPLES = round(IN_RATE * 0.9)          # app.js:14
ASR_START_VOICE_SAMPLES = round(IN_RATE * 0.22)         # app.js:15
ASR_MIN_VOICE_SAMPLES = round(IN_RATE * 0.32)           # app.js:16
ASR_ROLLING_SEGMENT_SAMPLES = IN_RATE * 25              # app.js:17
ASR_MIN_GATE_DB = -44                                   # app.js:18
ASR_NOISE_WINDOW_FRAMES = 64                            # app.js:19
ASR_NOISE_QUANTILE = 0.35                               # app.js:20
ASR_NOISE_SAMPLE_CEILING = 0.02                         # app.js:21
ASR_START_NOISE_MULTIPLIER = 1.8                        # app.js:22
ASR_ACTIVE_NOISE_MULTIPLIER = 1.35                      # app.js:23
GATE_DB = -46.0                                         # index.html:71 default slider value
FRAME_SAMPLES = round(4096 * IN_RATE / 48000)           # 4096-sample worklet buffer at a 48 kHz microphone


def _rms(frame: bytes) -> float:
    n = len(frame) // 2
    if n == 0:
        return 0.0
    import array

    a = array.array("h")
    a.frombytes(frame[: n * 2])
    return math.sqrt(sum(v * v for v in a) / n) / 32768.0


class AsrTurnSegmenter:
    """Cuts a 16 kHz PCM16 stream into utterances exactly as app.js appendUtteranceAudio does. Single-threaded: it is
 fed from the backend's step thread."""

    def __init__(self, gate_db: float = GATE_DB) -> None:
        self.gate_db = gate_db
        self.noise: collections.deque = collections.deque(maxlen=ASR_NOISE_WINDOW_FRAMES)
        self.noise_floor = 0.0
        self.utt: Optional[dict] = None
        self.cand: Optional[dict] = None
        self.samples = 0                    # capturedSamples (app.js:1417)
        self._rest = b""

    def _observe_noise(self, rms: float) -> None:        # app.js:1305-1311
        self.noise.append(min(rms, ASR_NOISE_SAMPLE_CEILING))
        ordered = sorted(self.noise)
        self.noise_floor = ordered[max(0, int((len(ordered) - 1) * ASR_NOISE_QUANTILE))]

    def _threshold(self) -> float:                      # app.js:1313-1319
        fixed = 10 ** (max(self.gate_db, ASR_MIN_GATE_DB) / 20)
        mult = ASR_ACTIVE_NOISE_MULTIPLIER if self.utt else ASR_START_NOISE_MULTIPLIER
        return max(fixed, self.noise_floor * mult)

    def feed(self, pcm: bytes) -> list[dict]:
        """Returns finished utterances: {"pcm", "start_ms", "end_ms"}."""
        out: list[dict] = []
        data = self._rest + pcm
        step = FRAME_SAMPLES * 2
        i = 0
        while len(data) - i >= step:
            frame = data[i : i + step]
            i += step
            u = self._frame(frame)
            if u:
                out.append(u)
        self._rest = data[i:]
        return out

    def _frame(self, frame: bytes) -> Optional[dict]:
        rms = _rms(frame)
        start = self.samples
        n = len(frame) // 2
        self.samples += n
        voice = rms >= self._threshold()                 # asrVoiceThreshold is read before the append (app.js:1421)
        done = self._append(frame, voice, start, n, rms)
        if not voice and not self.utt and not self.cand:  # app.js:1431
            self._observe_noise(rms)
        return done

    def _append(self, frame: bytes, voice: bool, start: int, n: int, rms: float) -> Optional[dict]:  # app.js:1255-1303
        end = start + n
        if not self.utt:
            if not voice:
                self.cand = None
                return None
            if not self.cand:
                self.cand = {"start": start, "count": 0, "voice": 0, "parts": []}
            c = self.cand
            c["parts"].append(frame)
            c["count"] += n
            c["voice"] += n
            if c["voice"] >= ASR_START_VOICE_SAMPLES:
                self.utt = {**c, "last_voice_end": end}
                self.cand = None
            return None
        u = self.utt
        u["parts"].append(frame)
        u["count"] += n
        if voice:
            u["last_voice_end"] = end
            u["voice"] += n
        ended = (not voice) and end - u["last_voice_end"] >= ASR_END_SILENCE_SAMPLES
        rollover = u["count"] >= ASR_ROLLING_SEGMENT_SAMPLES
        if ended or rollover:
            return self.finish()
        return None

    def close_at_boundary(self) -> Optional[dict]:      # app.js:1321-1324
        if self.utt:
            return self.finish()
        self.cand = None
        return None

    def finish(self) -> Optional[dict]:                 # app.js:1326-1337
        u, self.utt, self.cand = self.utt, None, None
        if not u or u["voice"] < ASR_MIN_VOICE_SAMPLES:
            return None
        start_ms = round(u["start"] / IN_RATE * 1000)
        end_ms = round((u["start"] + u["count"]) / IN_RATE * 1000)
        return {"pcm": b"".join(u["parts"]), "start_ms": start_ms, "end_ms": end_ms}


def http_transcribe(base_url: str, pcm: bytes, start_ms: int, language: str = "", timeout_s: float = 120.0) -> str:
    """POST to upstream's ASR server (FT infer/asr.py /transcribe; app.js:1345-1352; request timeout 120 s)."""
    url = f"{base_url.rstrip('/')}/transcribe?start_ms={int(start_ms)}&sample_rate={IN_RATE}&language={language}"
    req = urllib.request.Request(url, data=pcm, method="POST", headers={"Content-Type": "application/octet-stream"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout_s) as r:
        return str(json.load(r).get("text") or "").strip()


def asr_health(base_url: str, timeout_s: float = 3.0) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(base_url.rstrip("/") + "/health", timeout=timeout_s) as r:
        return json.load(r)


class AsrPipeline:
    """One worker thread, one utterance at a time in order (app.js asrQueue). ``transcribe(pcm, start_ms) -> text``;
 ``on_final(text, start_ms, end_ms)`` is called from the worker thread for non-empty text."""

    def __init__(self, transcribe: Callable[[bytes, int], str], on_final: Callable[[str, int, int], None]) -> None:
        self.transcribe = transcribe
        self.on_final = on_final
        self.q: "collections.deque" = collections.deque()
        self.cv = threading.Condition()
        self.closed = False
        self.turns = 0
        self.errors = 0
        self.history: list[dict] = []
        self.t = threading.Thread(target=self._run, name="gander-asr", daemon=True)
        self.t.start()

    def submit(self, utt: dict) -> None:
        with self.cv:
            self.q.append(utt)
            self.cv.notify()

    def _run(self) -> None:
        while True:
            with self.cv:
                while not self.q and not self.closed:
                    self.cv.wait()
                if self.closed:
                    return
                utt = self.q.popleft()
            try:
                text = self.transcribe(utt["pcm"], utt["start_ms"])
            except Exception as e:  # noqa: BLE001 - app.js:1376 marks ASR offline; here the error is counted and logged
                self.errors += 1
                self.history.append({"error": f"{type(e).__name__}: {e}"[:300], "start_ms": utt["start_ms"]})
                continue
            self.history.append({"text": text, "start_ms": utt["start_ms"], "end_ms": utt["end_ms"]})
            if text:
                self.turns += 1
                try:
                    self.on_final(text, utt["start_ms"], utt["end_ms"])
                except Exception as e:  # noqa: BLE001
                    self.errors += 1
                    self.history.append({"error": f"on_final {type(e).__name__}: {e}"[:300]})

    def close(self) -> None:
        with self.cv:
            self.closed = True
            self.cv.notify()


# ---------------------------------------------------------------------------------------------- constants
TOOL_CALL_TIMEOUT_S = 120.0
SIDE_QUERY_TIMEOUT_S = 45.0                 # codex side-query wait (spec section 4)
TURN_BIND_GRACE_S = 5.0                     # RT task_tools_online.py:73 turn_bind_grace_sec
MAX_TASK_TOOL_CALLS_PER_UNIT = 4            # RT task_tools_online.py:31
RECENT_WINDOW_S = 600.0                     # gateway.py:864 recent_task_window_ms
TERMINAL_TTL_S = 3600.0                     # gateway.py:862
MAX_TERMINAL = 20                           # gateway.py:863
SCREEN_WINDOW_S = 8.0                       # gateway.py:860 screen_context_window_ms
MAX_MEDIA_REFS = 32                         # gateway.py:857 max_context_media_refs
MAX_RT_EVENTS = 512                         # gateway.py:858 max_realtime_context_events
CWD_LABEL = "/workspace"
STOPPED_TEXT = "Codex 中的当前任务已被用户停止。"      # RT providers/codex.py:1488
EMPTY_SLATE_TEXT = "当前没有正在进行的后台任务。"          # RT coordination.py render_task_slate
TERMINAL = ("completed", "partial", "failed", "cancelled")

REQUEST_USER_INPUT_TOOL = {
    "name": "request_user_input",
    "description": ("Ask the user one to three short questions and wait for the answer. Use it only when missing "
                    "information would materially change the result."),
    "inputSchema": {
        "type": "object", "additionalProperties": False, "required": ["questions"],
        "properties": {"questions": {"type": "array", "minItems": 1, "maxItems": 3, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "header", "question"],
            "properties": {
                "id": {"type": "string"}, "header": {"type": "string"}, "question": {"type": "string"},
                "options": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                            "required": ["label", "description"],
                            "properties": {"label": {"type": "string"}, "description": {"type": "string"}}}},
            }}}},
    },
}


def _fn(tool: dict) -> dict:
    """An upstream MCP-style tool (name, description, inputSchema) as a Responses function tool."""
    return {"type": "function", "name": tool["name"], "description": tool["description"],
            "parameters": tool["inputSchema"]}


def _text_item(parts: list[dict], role: str = "user") -> dict:
    """Codex input parts [{"type":"text","text":...}] as one Responses message."""
    return {"role": role, "content": [{"type": "input_text", "text": p["text"]} for p in parts]}


def _jpeg_part(jpeg: bytes) -> dict:
    return {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
            "detail": "auto"}


def _keep_output(items: list[dict]) -> list[dict]:
    """The model's output items as input items for the next request (store=false): reasoning only with its encrypted
 content, assistant text rebuilt, function calls as they are."""
    out: list[dict] = []
    for o in items:
        t = o.get("type")
        if t == "function_call":
            out.append({"type": "function_call", "call_id": o["call_id"], "name": o["name"],
                        "arguments": o.get("arguments") or "{}"})
        elif t == "message":
            text = "".join(str(p.get("text") or "") for p in o.get("content") or [] if isinstance(p, dict))
            if text:
                out.append({"role": "assistant", "content": [{"type": "output_text", "text": text}]})
        elif t == "reasoning" and o.get("encrypted_content"):
            out.append(o)
    return out


@dataclasses.dataclass
class Turn:
    turn_id: str
    text: str
    start_ms: int
    end_ms: int
    timestamp_ms: int
    envelope: Any
    mono: float


@dataclasses.dataclass
class Task:
    task_id: str
    name: str
    lineage: str
    instruction: str
    turn: Turn
    status: str = "queued"
    kind: str = "main"
    result: str = ""
    finished: float = 0.0
    created_ms: int = 0
    worker: Any = None
    pending_future: Any = None
    prompt: str = ""
    snapshot_events: list = dataclasses.field(default_factory=list)
    activity: list = dataclasses.field(default_factory=list)
    last_share: str = ""

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL


class GanderBrainRuntime:
    """See the module docstring. Methods run on the bridge's asyncio loop unless marked thread-safe."""

    def __init__(self, *, host: Any, brain: Any, backend: Any, system_prompt: str, tools: list[dict],
                 profile: str = "full") -> None:
        ensure_upstream_path()
        from gander_runtime import prompt as P
        from gander_runtime.providers import codex as C
        from gander_runtime import worker_tools as W

        self.host, self.brain, self.backend = host, brain, backend
        self.session_prompt = system_prompt
        self.desktop_tools = flat_tools(tools)
        self.P, self.C, self.W = P, C, W
        self.profile = profile
        # developerInstructions = BACKBRAIN_PROMPT + pull addendum (codex.py:100-110, 1155); profile "full" keeps
        # Codex's stock base prompt, which we cannot have: BACKBRAIN_BASE_INSTRUCTIONS (prompt.py:1-8) stands in.
        self.instructions = P.BACKBRAIN_BASE_INSTRUCTIONS + "\n\n" + C._PULL_WORKER_INSTRUCTIONS
        self.tools = (self.desktop_tools + [_fn(W.SHARE_TOOL), _fn(W.CONTEXT_FETCH_TOOL), _fn(REQUEST_USER_INPUT_TOOL)])
        self.side_tools = [_fn(W.CONTEXT_FETCH_TOOL)]
        self.text_format = {"type": "json_schema", "name": "gander_final", "schema": C.FINAL_OUTPUT_SCHEMA,
                            "strict": True}
        self.effort = "default"
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.owner = "gander-bridge"
        self.session_id = "gander-bridge"
        # state (RT gateway ledger, in memory)
        self.tasks: dict[str, Task] = {}
        self.queue: list[Task] = []
        self.receipts: dict[str, Any] = {}
        self.lineages: dict[str, list] = {}
        self.lineage_events: dict[str, list] = {}
        self.latest_turn: Optional[Turn] = None
        self.turns: dict[str, Turn] = {}
        self.consumed: set[str] = set()
        self.control_pending = False
        self.pending_calls: Optional[tuple] = None
        self.pending_nonce = 0
        self.turn_counter = 0
        self.ctx_seq = 0
        self.ctx: list[dict] = []
        self.last_slate: Optional[str] = None
        self.lock = asyncio.Lock()
        self.jobs: set = set()
        self.closed = False
        self.stats = {"front_task_calls": collections.Counter(), "brain_tool_calls": collections.Counter(),
                      "deliveries": collections.Counter(), "tasks_final": collections.Counter(),
                      "task_errors": 0, "side_queries": 0, "turn_final": 0, "grace_timeouts": 0,
                      "validation_errors": 0, "ring_frames_at_task_start": []}
        self.grace_s = TURN_BIND_GRACE_S

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._sync_slate(force=True)

    async def close(self) -> None:
        self.closed = True
        for t in list(self.tasks.values()):
            if t.worker is not None and not t.worker.done():
                t.worker.cancel()
        for j in list(self.jobs):
            j.cancel()
        await asyncio.gather(*[t.worker for t in self.tasks.values() if t.worker is not None],
                             *self.jobs, return_exceptions=True)

    def summary(self) -> dict:
        s = self.stats
        return {
            "runtime": "gander_brain", "profile": self.profile, "instructions_profile_note":
                "BACKBRAIN_BASE_INSTRUCTIONS + BACKBRAIN_PROMPT + pull addendum (Codex stock base prompt not available)",
            "front_task_tool_calls": dict(s["front_task_calls"]),
            "brain_desktop_and_other_tool_calls": dict(s["brain_tool_calls"]),
            "deliveries_by_topic": dict(s["deliveries"]),
            "tasks_by_final_status": dict(s["tasks_final"]),
            "tasks_total": sum(1 for t in self.tasks.values() if t.kind == "main"),
            "side_queries": s["side_queries"], "turn_final_bound": s["turn_final"],
            "grace_timeouts": s["grace_timeouts"], "validation_errors": s["validation_errors"],
            "task_errors": s["task_errors"], "ring_frames_at_task_start": s["ring_frames_at_task_start"],
            "asr": self.backend.asr_summary() if hasattr(self.backend, "asr_summary") else {},
            "brain_totals": self.brain.totals.as_dict() if hasattr(self.brain, "totals") else {},
        }

    # ------------------------------------------------------------------ events from the backend
    def on_backend_event(self, payload: dict) -> None:
        kind = payload.get("type")
        if kind == "task_tools":
            self._on_task_calls(tuple(payload["calls"]))
        elif kind == "frontbrain_reply":                      # task_tools_online.py:243-251
            self._record_ctx("frontbrain", "frontbrain_reply", str(payload.get("text") or "").strip())
        elif kind == "frontbrain_turn_end":                   # task_tools_online.py:253-259
            if self.latest_turn is not None:
                self.consumed.add(self.latest_turn.envelope.receipt_key)
        else:
            self.host.log("gander_unknown_backend_event", payload=payload)

    def on_delegate(self, text: str) -> None:
        self.host.log("gander_unexpected_delegate", text=text)

    def turn_final_threadsafe(self, text: str, start_ms: int, end_ms: int) -> None:
        """Thread-safe: the ASR worker reports a final transcript (app.js submitFinalTurn)."""
        loop = self.loop
        if loop is None or self.closed:
            return
        ts = int(time.time() * 1000)
        loop.call_soon_threadsafe(self._bind_turn, text, start_ms, end_ms, ts)

    # ------------------------------------------------------------------ turn.final (task_tools_online.py:150-330)
    def _bind_turn(self, text: str, start_ms: int, end_ms: int, ts_ms: int) -> Turn:
        from gander_runtime.coordination import TurnEnvelope

        text = text.strip()[:32768]
        self.turn_counter += 1
        turn_id = f"bridge-{self.turn_counter}-{uuid.uuid4().hex[:8]}"
        env = TurnEnvelope(owner_id=self.owner, voice_session_id=self.session_id, turn_id=turn_id, final_asr=text,
                           context_revision=self.turn_counter, timezone="UTC", start_ms=start_ms, end_ms=end_ms,
                           timestamp_ms=ts_ms)
        turn = Turn(turn_id, text, start_ms, end_ms, ts_ms, env, time.monotonic())
        self.turns[turn_id] = turn
        self.latest_turn = turn
        self.stats["turn_final"] += 1
        self._record_ctx("user", "audio_transcript", text, start_ms=start_ms, end_ms=end_ms)
        self.host.log("gander_turn_final", turn_id=turn_id, text=text, start_ms=start_ms, end_ms=end_ms)
        pend = self.pending_calls
        if pend is not None:                                   # late-bound task tool batch (lines 326-335)
            self.pending_calls = None
            self.pending_nonce += 1
            self._spawn(self._handle_calls(pend, turn))
        return turn

    def _record_ctx(self, role: str, kind: str, text: str, **extra: Any) -> None:
        if not text:
            return
        self.ctx_seq += 1
        self.ctx.append({"event_id": f"ctx_{self.ctx_seq}", "seq": self.ctx_seq, "role": role, "kind": kind,
                         "text": text, "timestamp_ms": int(time.time() * 1000), "mono": time.monotonic(), **extra})
        del self.ctx[:-MAX_RT_EVENTS]

    # ------------------------------------------------------------------ task tool calls (task_tools_online.py:395-480)
    def _spawn(self, coro: Any) -> asyncio.Task:
        t = asyncio.ensure_future(coro)
        self.jobs.add(t)
        t.add_done_callback(self.jobs.discard)
        return t

    def _respond(self, payload: Any) -> None:
        self.backend.rt_control_response(payload)

    def _respond_error(self, detail: str) -> None:                # _deliver_tool_error, lines 730-759
        self.stats["validation_errors"] += 1
        self._respond({"status": "invalid_action", "task_ids": [], "reason": str(detail)[:512]})

    def _on_task_calls(self, calls: tuple) -> None:
        from gander_runtime.lean_realtime import TaskToolHandler

        for c in calls:
            self.stats["front_task_calls"][c["name"]] += 1
        try:
            normalized = tuple(TaskToolHandler.validate_native_tool_call(c) for c in calls)
        except (TypeError, ValueError) as exc:
            self._respond_error(str(exc))
            return
        turn = self.latest_turn
        if self.control_pending:
            self._respond_error("a task tool response is still pending")
            return
        if turn is None or turn.envelope.receipt_key in self.consumed:
            if self.grace_s == 0:
                self._respond_error("task tools require a trusted turn.final event" if turn is None
                                    else "the current final turn already consumed its task action")
                return
            self.control_pending = True
            self.pending_calls = normalized
            self.pending_nonce += 1
            self.backend.rt_close_asr()                           # turn.final.required -> closeAsrTurnAtModelBoundary
            self._spawn(self._expire_pending(self.pending_nonce))
            return
        self.control_pending = True
        self._spawn(self._handle_calls(normalized, turn))

    async def _expire_pending(self, nonce: int) -> None:
        await asyncio.sleep(self.grace_s)
        if nonce != self.pending_nonce or self.pending_calls is None:
            return
        self.pending_calls = None
        self.pending_nonce += 1
        self.stats["grace_timeouts"] += 1
        self.control_pending = False
        self._respond_error("task tools require a trusted turn.final event within the ASR grace window")

    async def _handle_calls(self, calls: tuple, turn: Turn) -> None:
        try:
            responses = []
            for c in calls:
                responses.append(await self._dispatch(c["name"], c["arguments"], turn))
            self.consumed.add(turn.envelope.receipt_key)
            self._sync_slate()
            self._respond(responses[0] if len(responses) == 1 else {"status": "batch", "results": responses})
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.host.log("gander_task_dispatch_failed", error=f"{type(exc).__name__}: {exc}"[:300])
            self._respond_error(str(exc))
        finally:
            self.control_pending = False

    # ------------------------------------------------------------------ gateway: task control
    def _views(self):
        from gander_runtime.lean_control import ActiveTask

        now = time.monotonic()
        for tid in [k for k, t in self.tasks.items() if t.terminal and now - t.finished > TERMINAL_TTL_S]:
            del self.tasks[tid]
        mains = [t for t in self.tasks.values() if t.kind == "main"]
        active = tuple(ActiveTask(t.task_id, t.name) for t in mains if not t.terminal)
        rec = sorted((t for t in mains if t.terminal and now - t.finished <= RECENT_WINDOW_S), key=lambda t: -t.finished)
        recent = tuple(ActiveTask(t.task_id, t.name) for t in rec[:MAX_TERMINAL])
        return active, recent

    async def _dispatch(self, name: str, args: dict, turn: Turn) -> dict:
        from gander_runtime.lean_realtime import (control_tool_response, parse_task_resolve_call,
                                                   parse_task_send_call, parse_task_start_call)
        from gander_runtime.contracts import stable_id

        key = turn.envelope.receipt_key
        async with self.lock:
            if name == "task_start":
                nm = parse_task_start_call(args)
                rid = stable_id("task_start", key, nm)
                res = self.receipts.get(rid) or self._start(rid, turn, nm)
            elif name == "task_send":
                ref, lane = parse_task_send_call(args)
                rid = stable_id("task_send", key, ref or "", lane)
                res = self.receipts.get(rid) or await self._send(rid, turn, ref, lane)
            else:
                ref, action = parse_task_resolve_call(args)
                rid = stable_id("task_resolve", key, ref or "", action)
                res = self.receipts.get(rid) or await self._resolve(rid, ref, action)
            self.receipts[rid] = res
        return control_tool_response(res)

    def _result(self, rid: str, disposition: str, **kw: Any):
        from gander_runtime.coordination import TaskControlResult

        return TaskControlResult(rid, disposition, **kw)

    def _start(self, rid: str, turn: Turn, proposed: str, *, lineage: str = "", reason: str = ""):
        """gateway._start_task (3091-3156)."""
        from gander_runtime.contracts import stable_id
        from mcpmft.tool_protocol import assign_frontbrain_task_name

        active, recent = self._views()
        existing = frozenset(t.name for t in (*active, *recent))
        name = assign_frontbrain_task_name(proposed, existing)
        task_id = stable_id("task", rid)
        snap = self._snapshot_events(turn)
        task = Task(task_id=task_id, name=name, lineage=lineage or task_id, instruction=turn.text, turn=turn,
                    created_ms=int(time.time() * 1000), snapshot_events=snap)
        self.tasks[task_id] = task
        self.queue.append(task)
        self.lineage_events.setdefault(task.lineage, [])
        self.lineage_events[task.lineage] = self._merge_events(self.lineage_events[task.lineage], snap)
        self._pump()
        return self._result(rid, "accepted", task_ids=(task_id,), status="ok", speech=name)

    async def _send(self, rid: str, turn: Turn, ref: Optional[str], lane: str):
        """gateway._apply_task_send (2710-2925)."""
        from gander_runtime.lean_control import resolve_target

        active, recent = self._views()
        out = resolve_target("change", ref, active, recent)
        if out.kind == "no_such_task":
            return self._result(rid, "rejected", status="no_such_task", reason_key="no_such_task")
        if out.kind == "ambiguous":
            return self._result(rid, "clarify", status="ambiguous", candidates=out.candidates)
        if out.kind in ("start", "all"):
            return self._result(rid, "rejected", status="invalid_action", reason_key="task_send_all_unsupported")
        task = self.tasks[out.task_id]
        tid = (task.task_id,)
        if out.terminal:
            if lane == "fork":
                self._side_query(task, turn, terminal=True)
                return self._result(rid, "accepted", task_ids=tid, status="ok", reason_key="native_terminal_fork")
            return self._start(rid, turn, task.name, lineage=task.lineage)
        if lane == "main":
            if task.pending_future is not None and not task.pending_future.done():
                task.pending_future.set_result(turn.text)          # _control_reply (3328-3401)
                return self._result(rid, "accepted", task_ids=tid, status="ok")
            if task.status == "queued":
                task.instruction = turn.text
                task.turn = turn
            else:
                self._replace(task, turn)
            return self._result(rid, "accepted", task_ids=tid, status="ok")
        if task.status == "queued":
            return self._result(rid, "rejected", task_ids=tid, status="unsupported", reason_key="task_not_running")
        self._side_query(task, turn, terminal=False)
        return self._result(rid, "accepted", task_ids=tid, status="ok", reason_key="native_fork")

    async def _resolve(self, rid: str, ref: Optional[str], action: str):
        """gateway._apply_task_resolution (2927-3060). No permission is ever pending (function tools have no
 approvals), so every non-cancel action ends in permission_not_pending."""
        from gander_runtime.lean_control import resolve_target

        active, recent = self._views()
        if action == "cancel":
            out = resolve_target("stop", ref, active, recent)
            if out.kind == "no_such_task":
                return self._result(rid, "rejected", status="no_such_task", reason_key="no_such_task")
            if out.kind == "ambiguous":
                return self._result(rid, "clarify", status="ambiguous", candidates=out.candidates)
            if out.kind == "all":
                ids = tuple(a.task_id for a in active)
                for i in ids:
                    self._cancel(self.tasks[i])
                return self._result(rid, "accepted", task_ids=ids, status="ok")
            if out.terminal:
                return self._result(rid, "answered", task_ids=(out.task_id,), status="ok")
            self._cancel(self.tasks[out.task_id])
            return self._result(rid, "accepted", task_ids=(out.task_id,), status="ok")
        out = resolve_target("reply", ref, active, recent)
        if out.kind == "no_such_task":
            return self._result(rid, "rejected", status="no_such_task", reason_key="no_such_task")
        if out.kind == "ambiguous":
            return self._result(rid, "clarify", status="ambiguous", candidates=out.candidates)
        tid = (out.task_id,) if out.task_id and out.kind not in ("start", "all") else ()
        return self._result(rid, "rejected", task_ids=() if (out.kind in ("start", "all") or out.terminal) else tid,
                            status="invalid_action", reason_key="permission_not_pending")

    # ------------------------------------------------------------------ slate (gateway.task_slate 3411-3443)
    def _sync_slate(self, force: bool = False) -> None:
        from gander_runtime.coordination import TaskSlateEntry, coarse_task_status, render_task_slate

        now = time.monotonic()
        mains = [t for t in self.tasks.values() if t.kind == "main"]
        entries = [TaskSlateEntry(t.name, coarse_task_status(t.status)) for t in mains if not t.terminal and t.name]
        rec = sorted((t for t in mains if t.terminal and now - t.finished <= RECENT_WINDOW_S), key=lambda t: -t.finished)
        entries += [TaskSlateEntry(t.name, coarse_task_status(t.status), done=True) for t in rec[:MAX_TERMINAL] if t.name]
        text = render_task_slate(tuple(entries), flat=True)
        if force or text != self.last_slate:
            self.last_slate = text
            self.backend.rt_slate(text)

    # ------------------------------------------------------------------ deliveries (worker_delivery_response)
    def _deliver(self, task: Task, topic: str, content: str, *, status: str = "", interaction: Optional[dict] = None) -> None:
        from gander_runtime.lean_realtime import worker_delivery_response

        d = SimpleNamespace(task_id=task.task_id, topic=topic, speech_hint=content, status=status,
                            interaction_id="i" if interaction else None)
        gw = SimpleNamespace(ledger=SimpleNamespace(
            get_task=lambda _id: SimpleNamespace(name=task.name, title=task.name),
            get_interaction=lambda _id: SimpleNamespace(kind=interaction["kind"],
                                                        choices=tuple(interaction.get("choices") or ()))))
        payload = worker_delivery_response(gw, d)
        self.stats["deliveries"][topic] += 1
        self.host.log("gander_delivery_queued", payload=payload)
        self.backend.rt_delivery(payload)
        self._sync_slate()

    # ------------------------------------------------------------------ scheduling (max_parallel_projects 1)
    def _pump(self) -> None:
        if self.closed:
            return
        if any(t.status in ("running", "blocked") and t.kind == "main" for t in self.tasks.values()):
            return
        while self.queue:
            t = self.queue.pop(0)
            if t.terminal:
                continue
            t.status = "running"
            t.worker = asyncio.ensure_future(self._worker(t, "request"))
            return

    def _finish(self, task: Task, status: str, content: str) -> None:
        if task.terminal:
            return
        task.status = status
        task.result = content
        task.finished = time.monotonic()
        self.stats["tasks_final"][status] += 1
        self._deliver(task, "final", content, status=status)
        self._pump()

    def _cancel(self, task: Task) -> None:
        if task.terminal:
            return
        was_queued = task.status == "queued"
        if task in self.queue:
            self.queue.remove(task)
        w = task.worker
        if w is not None and not w.done():
            w.cancel()
        if task.pending_future is not None and not task.pending_future.done():
            task.pending_future.cancel()
        self._finish(task, "cancelled", "" if was_queued else STOPPED_TEXT)

    def _replace(self, task: Task, turn: Turn) -> None:
        """task_send main on a running task: interrupt, then a new turn on the same thread (codex.py:1063-1102)."""
        task.instruction = turn.text
        task.turn = turn
        old = task.worker
        if old is not None and not old.done():
            old.cancel()
        task.status = "running"
        task.worker = asyncio.ensure_future(self._worker(task, "replace", after=old))

    # ------------------------------------------------------------------ the back brain
    def _snapshot_events(self, turn: Turn) -> list[dict]:
        """gateway._pre_task_realtime_refs (3158-3178): context events up to the task, screen events only inside the
 8 s window before the turn. Frames come from the host ring."""
        now = time.monotonic()
        evs = [dict(e) for e in self.ctx[-MAX_RT_EVENTS:]]
        frames = self.host.recent_frames(since_t=now - SCREEN_WINDOW_S) if hasattr(self.host, "recent_frames") else []
        self.stats["ring_frames_at_task_start"].append(len(frames))
        for i, (t, jpeg) in enumerate(frames):
            self.ctx_seq += 1
            evs.append({"event_id": f"ctx_f{self.ctx_seq}", "seq": self.ctx_seq, "role": "user", "kind": "video_frame",
                        "text": "", "timestamp_ms": int((time.time() - (now - t)) * 1000), "mono": t, "jpeg": jpeg})
        evs.sort(key=lambda e: (e["timestamp_ms"], e["seq"]))
        return evs

    @staticmethod
    def _merge_events(old: list, new: list) -> list:
        seen = {e["event_id"] for e in old}
        return old + [e for e in new if e["event_id"] not in seen]

    def _inventory(self, events: list[dict]) -> dict:
        from gander_runtime.coordination import ContextInventory, ContextInventoryItem

        if not events:
            return dataclasses.asdict(ContextInventory())
        counts: dict[str, int] = {}
        for e in events:
            counts[e["kind"]] = counts.get(e["kind"], 0) + 1
        ts = [e["timestamp_ms"] for e in events]
        return dataclasses.asdict(ContextInventory(
            total=len(events), items=tuple(ContextInventoryItem(k, v) for k, v in sorted(counts.items())),
            media_count=sum(1 for e in events if e.get("jpeg")), earliest_timestamp_ms=min(ts), latest_timestamp_ms=max(ts)))

    def _worker_policy(self) -> dict:
        """codex.py:591 dataclasses.asdict(request.policy); the policy of ContractBody.default at revision 1
 (gateway.py:3286-3291, coordination.py:274-282)."""
        from gander_runtime.coordination import ContractBody, SupervisionContractRevision, WorkerPolicyView

        c = SupervisionContractRevision("t", 1, ContractBody.default(), ("x",))
        return dataclasses.asdict(WorkerPolicyView.from_contract(c))

    def _request_items(self, task: Task, kind: str) -> list[dict]:
        if kind == "replace":
            req = SimpleNamespace(instruction=task.instruction)
            return [_text_item(self.C._pull_replacement_inputs(req))]
        events = self.lineage_events.get(task.lineage, [])
        refs = tuple(f"realtime:{e['event_id']}" for e in task.snapshot_events)
        req = SimpleNamespace(instruction=task.instruction, metadata={
            "worker_policy": self._worker_policy(),
            "context_plan": {"inventory": self._inventory(task.snapshot_events), "event_refs": refs}})
        del events
        return [_text_item(self.C._pull_request_inputs(req))]

    def _lineage_items(self, task: Task) -> list:
        items = self.lineages.get(task.lineage)
        if items is None:
            # Codex reads AGENTS.md from its working directory as a user-role message before the task. The harness's
            # session system prompt plays that role (TR 5.1: "a contract file ... in its working directory").
            agents = {"role": "user", "content": [{"type": "input_text", "text":
                      f"# AGENTS.md instructions for {CWD_LABEL}\n\n<INSTRUCTIONS>\n{self.session_prompt}\n</INSTRUCTIONS>"}]}
            items = self.lineages[task.lineage] = [agents]
        return items

    async def _worker(self, task: Task, kind: str, after: Any = None) -> None:
        if after is not None:
            await asyncio.gather(after, return_exceptions=True)
        try:
            items = self._lineage_items(task)
            items.extend(self._request_items(task, kind))
            text = await self._loop(task, items, self.tools, self.instructions, self.text_format, self.effort, main=True)
            self._finish_from_text(task, text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - "turn failure -> failed with the error text" (spec section 4)
            self.stats["task_errors"] += 1
            self.host.log("gander_task_failed", task=task.name, error=f"{type(exc).__name__}: {exc}"[:400])
            self._finish(task, "failed", f"{type(exc).__name__}: {exc}"[:500])

    def _finish_from_text(self, task: Task, text: str) -> None:
        req = SimpleNamespace(task_id=task.task_id, session_id=task.lineage, work_state=SimpleNamespace(
            provider_state={}, to_dict=lambda: {}))
        res = self.C._parse_result(req, 1, text, "turn")             # codex.py:2217 _parse_result
        status = res.status if res.status in TERMINAL else "failed"  # gateway.py:785-791
        self._finish(task, status, res.full_result)

    async def _loop(self, task: Task, items: list, tools: list, instructions: str, text_format: Optional[dict],
                    effort: str, *, main: bool) -> str:
        """Responses tool loop. Items are appended only after a whole round trip so the list stays consistent when a
 replacement or cancel interrupts the loop."""
        while True:
            reply = await self.brain.create(
                instructions=instructions, input=items, tools=tools, purpose=f"gander:{task.name}:{'main' if main else 'side'}",
                text_format=text_format, effort=effort, extra={"include": ["reasoning.encrypted_content"]})
            if not reply.calls:
                items.extend(_keep_output(reply.output))
                return reply.text
            outs: list[dict] = []
            follow: list[dict] = []
            for c in reply.calls:
                text, images = await self._tool(task, c, main=main)
                outs.append({"type": "function_call_output", "call_id": c["call_id"], "output": text})
                if images:
                    follow.append({"role": "user", "content": [{"type": "input_text", "text": "Media from the tool:"}]
                                   + [_jpeg_part(j) for j in images]})
            items.extend(_keep_output(reply.output))
            items.extend(outs)
            items.extend(follow)

    async def _tool(self, task: Task, call: dict, *, main: bool) -> tuple[str, list[bytes]]:
        name = call["name"]
        try:
            args = json.loads(call.get("arguments") or "{}")
            if not isinstance(args, dict):
                raise ValueError("arguments must be a JSON object")
        except ValueError as e:
            return json.dumps({"status": "error", "error": f"invalid arguments: {e}"}), []
        self.stats["brain_tool_calls"][name] += 1
        task.activity.append(name)
        del task.activity[:-8]
        if name == "share":
            if not main:
                return json.dumps({"status": "error", "error": "share is not available in a read-only side query"}), []
            return self._share(task, args, call["call_id"]), []
        if name == "context_fetch":
            try:
                return self._context_fetch(task, args)
            except (TypeError, ValueError) as e:
                return json.dumps({"status": "error", "error": str(e)}), []
        if name == "request_user_input" and main:
            return await self._ask(task, args), []
        if not main:
            return json.dumps({"status": "error", "error": f"{name} is not available in a read-only side query"}), []
        try:
            fr = await self.host.call_tool(name, args, TOOL_CALL_TIMEOUT_S)
        except asyncio.TimeoutError:
            return "No result: the tool did not answer before the time limit.", []
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            return json.dumps({"status": "error", "error": f"{type(e).__name__}: {e}"[:300]}), []
        images: list[bytes] = []
        for p in fr.get("parts") or []:
            inline = (p or {}).get("inlineData") or {} if isinstance(p, dict) else {}
            if str(inline.get("mimeType", "")).startswith("image/") and inline.get("data"):
                try:
                    images.append(base64.b64decode(inline["data"]))
                except ValueError:
                    pass
        return json.dumps(fr.get("response"), ensure_ascii=False), images

    # ------------------------------------------------------------------ worker tools
    def _share(self, task: Task, args: dict, call_id: str) -> str:
        """worker_tools.validate_tool_arguments, codex.py:1713-1735 reply, lean milestone delivery (gateway 4300-4400)."""
        from gander_runtime.contracts import stable_id

        try:
            norm = self.W.validate_tool_arguments("share", args)
        except (TypeError, ValueError) as e:
            return json.dumps({"status": "error", "error": str(e)})
        task.last_share = norm["text"]
        self._deliver(task, "milestone", norm["text"])
        return json.dumps({"status": "ok", "delivered": True, "share_id": stable_id("share", call_id)})

    def _context_fetch(self, task: Task, raw: dict) -> tuple[str, list[bytes]]:
        """worker_tools.validate_tool_arguments plus gateway.context_fetch (1503-1657) over the bridge's context
 events. Candidates: realtime events of the lineage (frozen at task start) and the lineage's source turns.
 Query scoring is a plain word-overlap count (upstream _context_score is not importable without the gateway)."""
        a = self.W.validate_tool_arguments("context_fetch", raw)
        events = self.lineage_events.get(task.lineage, [])
        cands: list[dict] = []
        for e in events:
            ref = f"realtime:{e['event_id']}"
            item = {"ref": ref, "kind": "realtime", "context_kind": e["kind"], "role": e["role"], "seq": e["seq"],
                    "created_at_ms": e["timestamp_ms"], "timestamp_ms": e["timestamp_ms"], "text": e["text"],
                    "voice_session_id": self.session_id, "metadata": {}, "_aliases": {e["event_id"], ref},
                    "media_summary": {"count": 1} if e.get("jpeg") else {"count": 0}}
            if e.get("start_ms") is not None:
                item["start_ms"], item["end_ms"] = e["start_ms"], e.get("end_ms")
            if a["include_media"] and e.get("jpeg"):
                item["media"] = [{"kind": "video_frame", "path": f"frame:{e['event_id']}",
                                  "timestamp_ms": e["timestamp_ms"], "mime_type": "image/jpeg"}]
                item["_jpeg"] = e["jpeg"]
            cands.append(item)
        for t in self.tasks.values():
            if t.lineage != task.lineage or t.kind != "main":
                continue
            tu = t.turn
            ref = f"turn:{self.session_id}:{tu.turn_id}"
            cands.append({"ref": ref, "kind": "turn", "created_at_ms": tu.timestamp_ms, "text": tu.text,
                          "voice_session_id": self.session_id, "context_revision": tu.envelope.context_revision,
                          "timestamp_ms": tu.timestamp_ms, "start_ms": tu.start_ms, "end_ms": tu.end_ms,
                          "_aliases": {ref, tu.turn_id, f"turn:{tu.turn_id}", tu.envelope.receipt_key}})
        available: dict[str, int] = {}
        for c in cands:
            available[c["kind"]] = available.get(c["kind"], 0) + 1
        kind_filter = set(a["kinds"])
        selection = "refs" if a["refs"] else "search" if a["query"] else "kinds"
        if not a["refs"] and not a["query"] and not kind_filter:
            kind_filter, selection = {"realtime"}, "task_start"
        if kind_filter:
            cands = [c for c in cands if c["kind"] in kind_filter]
        if a["context_kinds"] or a["roles"] or a["last_ms"] is not None:
            cands = [c for c in cands if c["kind"] == "realtime"
                     and (not a["context_kinds"] or c.get("context_kind") in a["context_kinds"])
                     and (not a["roles"] or c.get("role") in a["roles"])
                     and (a["last_ms"] is None or c["created_at_ms"] >= task.created_ms - a["last_ms"])]
        missing: list[str] = []
        if a["refs"]:
            alias: dict[str, list] = {}
            for c in cands:
                for al in c["_aliases"]:
                    alias.setdefault(al, []).append(c)
            sel, seen = [], set()
            for r in a["refs"]:
                m = alias.get(r, ())
                if not m:
                    missing.append(r)
                for c in m:
                    if c["ref"] not in seen:
                        sel.append(c)
                        seen.add(c["ref"])
            cands = sel
        elif a["query"]:
            words = set(re.findall(r"\w+", a["query"].casefold()))
            scored = [(len(words & set(re.findall(r"\w+", c["text"].casefold()))), c) for c in cands]
            cands = [c for s, c in sorted(scored, key=lambda x: (x[0], x[1]["created_at_ms"]), reverse=True) if s > 0]
        else:
            cands.sort(key=lambda c: c["created_at_ms"], reverse=kind_filter != {"realtime"})
        total = len(cands)
        page = cands[a["cursor"]: a["cursor"] + a["limit"]]
        results, chars, trunc_text, media_n, media_trunc = [], 0, False, 0, False
        jpegs: list[bytes] = []
        for c in page:
            item = {k: v for k, v in c.items() if k not in ("_aliases", "_jpeg")}
            text = str(item.get("text") or "")
            remaining = a["max_chars"] - chars
            if remaining <= 0:
                trunc_text = True
                break
            if len(text) > remaining:
                text, trunc_text, item["text_truncated"] = text[:remaining], True, True
            item["text"] = text
            if item.get("media"):
                if MAX_MEDIA_REFS - media_n <= 0:
                    item["media"], item["media_truncated"], media_trunc = [], True, True
                else:
                    jpegs.append(c["_jpeg"])
                    media_n += 1
            chars += len(text)
            results.append(item)
        nxt = a["cursor"] + len(results)
        more = trunc_text or nxt < total
        out = {"status": "ok", "scope": {"owner_id": self.owner, "task_id": task.task_id, "lineage_id": task.lineage},
               "selection": selection, "available_kinds": available, "results": results, "missing_refs": missing,
               "content_chars": chars, "media_refs": media_n, "media_truncated": media_trunc, "truncated": more,
               "next_cursor": nxt if more else None}
        return json.dumps(out, ensure_ascii=False), jpegs

    async def _ask(self, task: Task, args: dict) -> str:
        """Codex request_user_input surfaced as an interaction delivery (codex.py:1756-1890, gateway.py:790-840)."""
        qs = args.get("questions")
        if not isinstance(qs, list) or not qs:
            return json.dumps({"status": "error", "error": "questions must be a non-empty array"})
        answers: dict[str, Any] = {}
        task.status = "blocked"
        try:
            for i, q in enumerate(qs):
                if not isinstance(q, dict) or not str(q.get("id") or "").strip() or not str(q.get("question") or "").strip():
                    return json.dumps({"status": "error", "error": "each question needs id and question"})
                opts = [str(o.get("label") or "").strip() for o in q.get("options") or [] if isinstance(o, dict)]
                opts = [o for o in opts if o]
                qobj = self.C.InteractionQuestion(
                    question_id=str(q["id"]), prompt=str(q["question"]).strip(), header=str(q.get("header") or ""),
                    options=tuple(self.C.InteractionOption(label=str(o["label"]).strip(),
                                                           description=str(o.get("description") or "").strip())
                                  for o in q.get("options") or [] if isinstance(o, dict) and str(o.get("label") or "").strip()))
                prompt = self.C._format_interaction_question(qobj, i, len(qs))
                kind = "choice" if len(opts) >= 2 else "question"
                task.prompt = prompt
                task.pending_future = asyncio.get_running_loop().create_future()
                self._deliver(task, "interaction", prompt,
                              interaction={"kind": kind, "choices": opts if kind == "choice" else []})
                reply = await task.pending_future
                answers[str(q["id"])] = {"answers": [reply]}
        finally:
            task.pending_future = None
            if not task.terminal:
                task.status = "running"
                self._sync_slate()
        return json.dumps({"answers": answers}, ensure_ascii=False)

    # ------------------------------------------------------------------ fork (side query)
    def _side_query(self, parent: Task, turn: Turn, *, terminal: bool) -> None:
        self.stats["side_queries"] += 1
        self._spawn(self._side_run(parent, turn, terminal))

    async def _side_run(self, parent: Task, turn: Turn, terminal: bool) -> None:
        items = list(self.lineages.get(parent.lineage) or self._lineage_items(parent))
        activity = {"task": parent.name, "status": parent.status, "recent_tool_calls": list(parent.activity),
                    "last_share": parent.last_share}
        query = SimpleNamespace(question=turn.text)
        if terminal:
            items.append(_text_item([{"type": "text", "text": "用户对这个已完成的任务提出了一个新的只读问题：\n" + turn.text}]))
            instr = self.C._TERMINAL_SIDE_QUERY_INSTRUCTIONS
        else:
            items.extend([_text_item(self.C._side_query_inputs(query, activity=activity))])
            instr = self.C._SIDE_QUERY_INSTRUCTIONS
        try:
            text = await asyncio.wait_for(self._loop(parent, items, self.side_tools, instr, None, "low", main=False),
                                          SIDE_QUERY_TIMEOUT_S)
            self._deliver(parent, "final", text, status="completed")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._deliver(parent, "final", f"side query failed: {type(exc).__name__}"[:200], status="failed")
