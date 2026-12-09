# Portions of this file are copied or adapted from Realtime Venus, https://github.com/inclusionAI/Realtime-Venus (revision e53ae8d5),
# Copyright its authors, licensed under the Apache License, Version 2.0 (see licenses/Apache-2.0.txt).
# Changes: fault messages and the planner wrapper text are copied; the Codex worker is replaced by a different chat model.
"""Realtime Venus's delegation path with the Codex worker replaced only by an Azure GPT-6 brain.

Plain version: the Venus voice model never touches the computer. It says <delegate>task</delegate>; upstream's harness
freezes what the user saw and heard at that moment, hands the task to a Codex worker (one fresh thread per task, run in
parallel), turns the worker's answer into at most three spoken sentences with a second short model call, and releases
it into the conversation only when the user has been quiet for a moment. This module is that path. The one swap is the
worker's model: Codex becomes an Azure GPT-6 model that calls the session's desktop tools (plus Venus's context_fetch).
Upstream is Realtime-Venus/harness (cited as U:<file>:<line>); our host API is live_bridge/server.py.

Everything upstream-defined is imported from the upstream repo (parser, vision, context, result manager, prompts, schema,
parse_result) or copied with a citation (fault messages, the planner wrapper text), because upstream's jobs package needs
Python 3.11 and the bridge runs on 3.10. Nothing in the upstream repo is edited.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import struct
import sys
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

VENUS_REPO = Path("baselines/Realtime-Venus")
if str(VENUS_REPO) not in sys.path:
    sys.path.insert(0, str(VENUS_REPO))

from harness.agents.codex import CONTEXT_TOOL, FINAL_SCHEMA, INSTRUCTIONS, parse_result  # noqa: E402
from harness.agents.context import FrozenAgentContext  # noqa: E402
from harness.agents.contracts import AgentRequest  # noqa: E402
from harness.agents.vision import VisionConfig, constrain_visual_result, prepare_visual  # noqa: E402
from harness.core.config import ResultManagementConfig  # noqa: E402
from harness.core.delegate_parser import DelegateParser  # noqa: E402
from harness.core.errors import ApiNotConfiguredError, ConfigurationError  # noqa: E402
from harness.core.formatter import to_spoken_text  # noqa: E402
from harness.core.frontend import assemble_frontend_message  # noqa: E402
from harness.core.models import AudioChunk, ContextSnapshot, DelegateResult, VideoFrame  # noqa: E402
from harness.core.prompt import build_oralization_prompt, oralization_system_instruction  # noqa: E402
from harness.core.result_manager import DuplexResultManager  # noqa: E402
from harness.core.speech import limit_spoken_sentences  # noqa: E402

from ..brain import flat_tools  # noqa: E402

DEFAULT_WORKSPACE_ROOT = Path("var/tmp")

# U:harness/config.json (release config, read)
EXECUTION_TIMEOUT_S = 1800            # codex.execution_timeout_s (U:config.json:30)
POLISH_TIMEOUT_S = 180                # harness.delegate.oralization_timeout_s (U:config.json:~100)
RESULT_TTL_MS = 300_000               # codex.result_ttl_s 300 (U:config.json:32)
REQUEST_TTL_MS = 600_000              # harness.delegate.result_ttl_ms (U:config.json)
MAX_QUERY_CHARS = 4000                # harness.delegate.max_query_chars
MAX_RESULT_CHARS = 3000               # harness.delegate.max_result_chars
BACKLOG = 16                          # runtime.max_buffered_delegate_results
CONTEXT_WINDOW_S = 12.0               # buffer.context_window_ms 12000
RETENTION_S = 60.0                    # buffer.retention_ms 60000
MAX_VIDEO_FRAMES = 48                 # buffer.max_video_frames 48
PLAYED_TTS_MAX_CHARS = 320            # buffer.played_tts_max_chars 320
INPUT_MODE = "text_multimodal"        # delegate.default_input_mode
LANGUAGE = "en"                       # D13
WORKER_LANGUAGE_LINE = "\nReturn all user-facing result text in English."   # U:agents/codex.py:246-254
RESULT_CONFIG = ResultManagementConfig(   # U:config.json result_management (release values)
    enabled=True, initial_silence_ms=800, min_silence_ms=250, silence_decay=0.05, max_queue_wait_ms=8000,
    frontend_reaction_timeout_ms=2500, max_playback_wait_ms=60000, chars_per_second=4.0,
    speech_rms_threshold=500.0, speech_hold_ms=250, manager_tick_ms=50)

FINAL_FORMAT = {"type": "json_schema", "name": "venus_general_result", "schema": FINAL_SCHEMA, "strict": True}
# U:agents/codex.py:35-48 (a Codex dynamic tool, "inputSchema") as a Responses function tool
CONTEXT_FETCH_TOOL = {"type": "function", "name": CONTEXT_TOOL["name"], "description": CONTEXT_TOOL["description"],
                      "parameters": CONTEXT_TOOL["inputSchema"], "strict": False}

# U:llm/backends.py:35-41 CodexPlannerBackend.complete wrapper text, and :108-109 _planner_request (copied verbatim)
PLANNER_NOTE = ("你正在一个只读的规划后端中工作。不要读取文件、运行命令、修改工作区或调用外部工具；"
                "只根据下面的输入产生约定的 JSON object。")
PLANNER_REQUEST_PREFIX = "请按约定 JSON 格式决策：\n"
# U:llm/delegate.py:69-75
POLISH_JSON_LINE = '\nReturn JSON {"speech":"spoken answer in the requested language"}; no Markdown.'

# U:jobs/messages.py:5-38 ENGLISH table, the entries classify_fault can return
FAULT_TEXT = {
    "NOT_CONFIGURED": "The required backend service is not configured. Configure it or sign in to continue.",
    "AUTH_FAILED": "Backend authentication failed. Check the service credentials or sign-in status.",
    "ACCESS_DENIED": "This account does not have permission to use the required backend capability.",
    "QUOTA_EXHAUSTED": "The backend service quota is exhausted. Please check the available quota.",
    "RATE_LIMITED": "The backend service is temporarily rate limited.",
    "SERVICE_UNAVAILABLE": "The backend service is temporarily unavailable.",
    "TIMEOUT": "This stage timed out; the execution result cannot currently be confirmed.",
    "DISCONNECTED": ("The backend connection was interrupted. The last step is unconfirmed and will not be repeated "
                     "automatically."),
    "RESOURCE_MISSING": "A required file or backend program is missing. Check the task inputs and service configuration.",
    "FILESYSTEM_DENIED": "File permissions do not allow reading the inputs or saving the results.",
    "STORAGE_FULL": "There is not enough storage space to save the task result.",
    "CONFIGURATION_INVALID": "The backend configuration is invalid and must be corrected before processing.",
    "CONTINUATION_UNAVAILABLE": ("The original task cannot currently be continued. Available results were retained; "
                                 "the task was not rerun."),
    "ROUTING_FAILED": "The task handling method could not be determined. Backend execution has not started.",
    "INVALID_DATA": "The task input or backend response has an invalid format; the task could not be completed.",
    "UNKNOWN_INTERNAL": "The task did not finish. You can adjust your request and try again.",
}
POLISH_ERROR_EN = "I couldn't check the progress just now; please try again shortly."   # U:jobs/messages.py:3,6
FAILED_TEXT_EN = "Sorry, I couldn't complete that request just now."                    # U:core/results.py:74-77
FRONTEND_FALLBACK = "抱歉，刚才的问题暂时没能处理完成。"                                      # U:core/frontend.py:19-22


class BackendError(Exception):
    """U:core/errors.py BackendError (status_code carried for classify_fault)."""

    def __init__(self, message: str, status_code: int = 0):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class WorkFault:
    code: str
    stage: str
    message: str
    retryable: bool = False
    certainty: str = "failed"


def classify_fault(exc: BaseException, stage: str = "execution") -> WorkFault:
    """Port of U:jobs/faults.py:19-118 classify_fault, English messages only (D11). Status and type first; raw
 exception text never leaves. Adaptation: our brain raises RuntimeError("... HTTP 429..."), so a status is read
 from that text when the exception carries none."""
    if getattr(exc, "__cause__", None) is not None and not getattr(exc, "status_code", 0):
        return classify_fault(exc.__cause__, stage)
    status = getattr(exc, "status_code", 0) or getattr(getattr(exc, "response", None), "status_code", 0)
    try:
        status = int(status)
    except (TypeError, ValueError):
        status = 0
    text = str(exc).lower()
    if not status:
        m = re.search(r"http (\d{3})", text)
        if m:
            status = int(m.group(1))
    code = str(getattr(exc, "code", "")).lower()
    retryable, certainty = False, "failed"
    timeout = isinstance(exc, (TimeoutError, asyncio.TimeoutError))
    if isinstance(exc, ApiNotConfiguredError):
        kind = "NOT_CONFIGURED"
    elif status == 401 or code in {"invalid_api_key", "authentication_error"}:
        kind = "AUTH_FAILED"
    elif status == 403:
        kind = "ACCESS_DENIED"
    elif code in {"insufficient_quota", "quota_exceeded"} or (status == 429 and "quota" in text):
        kind = "QUOTA_EXHAUSTED"
    elif status == 429:
        kind, retryable = "RATE_LIMITED", True
    elif status and 500 <= status < 600:
        kind, retryable = "SERVICE_UNAVAILABLE", True
    elif timeout:
        kind, certainty = "TIMEOUT", "unknown"
    elif isinstance(exc, (ConnectionError, BrokenPipeError)) or "disconnected" in text:
        kind, certainty = "DISCONNECTED", "unknown"
    elif isinstance(exc, FileNotFoundError):
        kind = "RESOURCE_MISSING"
    elif isinstance(exc, PermissionError):
        kind = "FILESYSTEM_DENIED"
    elif isinstance(exc, OSError) and exc.errno == 28:
        kind = "STORAGE_FULL"
    elif isinstance(exc, ConfigurationError):
        kind = "CONFIGURATION_INVALID"
    elif "continuation" in text or "resume" in text:
        kind = "CONTINUATION_UNAVAILABLE"
    elif stage == "routing":
        kind = "ROUTING_FAILED"
    elif isinstance(exc, (ValueError, TypeError)):
        kind = "INVALID_DATA"
    else:
        kind = "UNKNOWN_INTERNAL"
    message = FAULT_TEXT[kind]
    if kind == "TIMEOUT" and stage in {"queued", "routing", "waiting_agent"}:
        message, certainty = "The wait for backend processing timed out; task execution has not started.", "not_started"
    return WorkFault(kind, stage, message, retryable, certainty)


def _image_part(jpeg: bytes) -> dict:
    return {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
            "detail": "auto"}


def _user_msg(parts: list[dict]) -> dict:
    return {"role": "user", "content": parts}


def _text_part(text: str) -> dict:
    return {"type": "input_text", "text": text}


@dataclass
class Stats:
    delegations: int = 0
    rejected: int = 0
    worker_requests: int = 0
    tool_calls: dict = field(default_factory=dict)
    context_fetches: int = 0
    polish_calls: int = 0
    polish_failures: int = 0
    delivered: int = 0
    dropped_backlog: int = 0
    dropped_stale: int = 0
    outcomes: dict = field(default_factory=dict)
    faults: list = field(default_factory=list)
    durations_s: list = field(default_factory=list)


class VenusBrainRuntime:
    """The runtime ``VenusBackend.make_brain`` returns; the server calls start, on_backend_event, on_delegate, close."""

    def __init__(self, *, host: Any, brain: Any, system_prompt: str, tools: list[dict],
                 workspace_root: Optional[Path] = None, clock: Callable[[], float] = time.monotonic,
                 execution_timeout_s: float = EXECUTION_TIMEOUT_S, polish_timeout_s: float = POLISH_TIMEOUT_S):
        self.host = host
        self.brain = brain
        self.system_prompt = system_prompt or ""
        self.tools = flat_tools(tools or [])
        self.clock = clock
        self.execution_timeout_s = execution_timeout_s
        self.polish_timeout_s = polish_timeout_s
        base = Path(workspace_root or DEFAULT_WORKSPACE_ROOT)
        self.session_id = uuid.uuid4().hex
        self.root = base / f"venus_brain_{self.session_id[:12]}"
        self.parser = DelegateParser(MAX_QUERY_CHARS)             # U:core/delegate_parser.py (D6)
        self.manager = DuplexResultManager(RESULT_CONFIG, max_backlog=BACKLOG)   # U:core/result_manager.py (D10)
        self.stats = Stats()
        self._open_t0: Optional[float] = None
        self._text_log: deque = deque()          # (t, text) of the model's visible text
        self._audio_times: deque = deque()       # arrival time of each user audio unit
        self._tts_total = 0
        self._tts_acked = 0
        self._play_end = 0.0
        self._tasks: set = set()
        self._gate: Optional[asyncio.Task] = None
        self._closed = False

    # ------------------------------------------------------------------ lifecycle
    def _ms(self) -> int:
        return int(self.clock() * 1000)

    def start(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._gate = asyncio.get_running_loop().create_task(self._run_gate())

    async def close(self) -> None:
        self._closed = True
        tasks = list(self._tasks) + ([self._gate] if self._gate else [])
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except BaseException:   # noqa: BLE001 - cancelled or failed, both end here
                pass
        shutil.rmtree(self.root, ignore_errors=True)

    def summary(self) -> dict:
        s = self.stats
        return {
            "kind": "venus_brain", "delegations": s.delegations, "rejected_spans": s.rejected,
            "worker_requests": s.worker_requests, "brain_desktop_tool_calls": sum(s.tool_calls.values()),
            "brain_desktop_tool_calls_by_name": dict(s.tool_calls), "context_fetches": s.context_fetches,
            "results_delivered": s.delivered, "results_dropped": s.dropped_backlog + s.dropped_stale,
            "results_dropped_backlog": s.dropped_backlog, "results_dropped_stale": s.dropped_stale,
            "results_unreleased_at_close": self.manager.backlog_size, "polish_calls": s.polish_calls,
            "polish_failures": s.polish_failures, "outcomes": dict(s.outcomes), "faults": list(s.faults),
            "durations_s": list(s.durations_s), "jobs_running_at_close": sum(1 for t in self._tasks if not t.done()),
            "brain": getattr(getattr(self.brain, "totals", None), "as_dict", lambda: {})()}

    # ------------------------------------------------------------------ events from the backend's step
    def on_backend_event(self, p: dict) -> None:
        kind = p.get("kind")
        now = self._ms()
        t = float(p.get("t", self.clock()))
        if kind == "user_audio":
            self._audio_times.append(t)
            # U:core/result_manager.py:131-146 observe_user_audio takes an AudioChunk; the backend sends the unit's RMS
            # only (the event is logged by the server), so a one-sample chunk carries that RMS.
            rms = max(0, min(32767, int(round(float(p.get("rms", 0.0))))))
            tms = int(t * 1000)
            chunk = AudioChunk(data=struct.pack("<h", rms), start_ms=tms - 1000, end_ms=tms)
            self.manager.observe_user_audio(chunk, tms)
            self._prune(t)
        elif kind == "delegate_open":
            self._open_t0 = t      # T0 (D4): arrival of the step holding the opening tag (U:core/session.py:218-224)
        elif kind == "model_text":
            text = str(p.get("text") or "")
            if text:
                self._text_log.append((t, text))
                self._tts_total += len(text)
                self.manager.observe_tts_text("fg", text, now)       # U:core/delivery.py:131 (also frontend text)
        elif kind == "model_audio":
            start = max(self._play_end, self.clock())
            self._play_end = start + float(p.get("ms", 0)) / 1000.0
        elif kind == "turn_finished":
            step = self.parser.finish_turn()                          # U:core/session.py:267-286
            if step.protocol_error:
                self.host.log("venus_delegate_rejected", reason=step.protocol_error)
            self._open_t0 = None
            self.manager.observe_frontend_turn_finished(now)

    def _prune(self, t: float) -> None:
        while self._text_log and self._text_log[0][0] < t - RETENTION_S:
            self._text_log.popleft()
        while self._audio_times and self._audio_times[0] < t - RETENTION_S:
            self._audio_times.popleft()

    # ------------------------------------------------------------------ delegation
    def on_delegate(self, text: str) -> None:
        """U:core/venus.py:127,154 feed the text parser "<delegate>" then "query</delegate>"; a second span in one
 model turn, an empty or over-long query is rejected (U:core/delegate_parser.py)."""
        t0 = self._open_t0 if self._open_t0 is not None else self.clock()
        self._open_t0 = None
        opened = self.parser.feed("<delegate>")
        closed = self.parser.feed(str(text) + "</delegate>")
        err = opened.protocol_error or closed.protocol_error
        query = closed.delegate_query
        if err or not query:
            self.stats.rejected += 1
            self.host.log("venus_delegate_rejected", reason=err or "no query", text=str(text)[:200])
            return
        self.stats.delegations += 1
        n = self.stats.delegations
        task = asyncio.get_running_loop().create_task(self._job(n, query, t0))   # D5: independent, parallel
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _snapshot(self, t0: float) -> ContextSnapshot:
        """U:core/policy.py:23-65: frozen at T0, last 12 s. Frames from the host ring (D4); audio only counted."""
        cutoff = int(t0 * 1000)
        frames = self.host.recent_frames(since_t=t0 - CONTEXT_WINDOW_S, until_t=t0)
        frames = frames[-MAX_VIDEO_FRAMES:]
        tts = "".join(x for tt, x in self._text_log if tt <= t0)[-PLAYED_TTS_MAX_CHARS:]
        chunks = tuple(AudioChunk(data=b"\0\0", start_ms=int(a * 1000) - 1000, end_ms=int(a * 1000))
                       for a in self._audio_times if t0 - CONTEXT_WINDOW_S < a <= t0)
        return ContextSnapshot(
            session_id=self.session_id, snapshot_id=str(uuid.uuid4()), cutoff_ms=cutoff, cutoff_sequence=0,
            audio_chunks=chunks, video_segments=(),
            video_frames=tuple(VideoFrame(data=j, captured_at_ms=int(tt * 1000)) for tt, j in frames),
            played_tts_text=tts, window_start_ms=cutoff - int(CONTEXT_WINDOW_S * 1000))

    async def _job(self, n: int, query: str, t0: float) -> None:
        t_start = self.clock()
        work_id = str(uuid.uuid4())
        created = self._ms()
        self.host.log("venus_delegate_start", n=n, work_id=work_id, query=query, t0_age_s=round(t_start - t0, 3))
        try:
            snapshot = self._snapshot(t0)
            inputs, pictures, visual = await asyncio.to_thread(prepare_visual, snapshot, INPUT_MODE, VisionConfig())
            try:
                result = await asyncio.wait_for(
                    self._worker(n, work_id, query, snapshot, inputs, pictures, visual), self.execution_timeout_s)
            except asyncio.TimeoutError:
                # a fresh error without __cause__ (the cause would make classify_fault look at CancelledError):
                # the 1800 s limit must speak the TIMEOUT text (D7)
                raise TimeoutError("worker timed out") from None
            result = constrain_visual_result(result, visual, LANGUAGE)     # U:bridge/execution.py:355
            self.stats.outcomes[result.outcome] = self.stats.outcomes.get(result.outcome, 0) + 1
            if result.outcome == "failed":                                  # U:bridge/execution.py:356-358
                raise BackendError(f"General outcome: {result.outcome}")
            source = result.full_result + ("\nUnresolved: " + "; ".join(result.unresolved)
                                           if result.outcome == "partial" else "")      # U:execution.py:359-378
            spoken = await self._polish(n, query, source)
            text = to_spoken_text(spoken.strip(), MAX_RESULT_CHARS)          # U:core/results.py success
            completed = self._ms()
            if not text:
                raise _EmptyResult()
            res = DelegateResult(
                work_id=work_id, session_id=self.session_id, status="completed",
                spoken_text=limit_spoken_sentences(text, 3),                 # U:jobs/feedback.py:253-282 terminal
                raw_text=source, provider="azure-brain", model=self.brain.model, created_at_ms=created,
                completed_at_ms=completed, expires_at_ms=completed + RESULT_TTL_MS,
                metadata={"kind": "final", "outcome": result.outcome})
        except asyncio.CancelledError:
            raise
        except _EmptyResult:
            res = self._failed(work_id, created, FAILED_TEXT_EN, "empty result")
        except Exception as e:   # noqa: BLE001 - every failure becomes a spoken fault, as upstream
            fault = classify_fault(e, "running")
            self.stats.faults.append({"n": n, "code": fault.code, "certainty": fault.certainty,
                                      "error": f"{type(e).__name__}: {e}"[:300]})
            self.host.log("venus_delegate_fault", n=n, code=fault.code, error=f"{type(e).__name__}: {e}"[:500])
            res = self._failed(work_id, created, fault.message, fault.code)
        self.stats.durations_s.append(round(self.clock() - t_start, 3))
        now = self._ms()
        dropped = self.manager.offer(res, now)                               # U:core/delivery.py:publish
        self.host.log("venus_result_offered", n=n, work_id=work_id, status=res.status, text=res.spoken_text,
                      backlog=self.manager.backlog_size)
        if dropped is not None:
            self.stats.dropped_backlog += 1
            self.host.log("venus_result_dropped", work_id=dropped.work_id, reason="result_manager_backlog_full")

    def _failed(self, work_id: str, created: int, message: str, reason: str) -> DelegateResult:
        """U:jobs/feedback.py terminal: a failed Work speaks its fault message, at most three sentences."""
        completed = self._ms()
        return DelegateResult(
            work_id=work_id, session_id=self.session_id, status="failed",
            spoken_text=limit_spoken_sentences(message, 3), raw_text=message, created_at_ms=created,
            completed_at_ms=completed, expires_at_ms=max(created + REQUEST_TTL_MS, completed + RESULT_TTL_MS),
            error=reason, metadata={"kind": "error"})

    # ------------------------------------------------------------------ the worker (Codex replaced by the brain)
    async def _worker(self, n: int, work_id: str, query: str, snapshot: ContextSnapshot, inputs, pictures, visual):
        evidence = {
            "snapshot_id": snapshot.snapshot_id, "cutoff_ms": snapshot.cutoff_ms,
            "window_start_ms": snapshot.window_start_ms, "audio_chunks": len(snapshot.audio_chunks),
            "video_segments": 0, "video_frames": len(snapshot.video_frames), "input_files": [],
            "visual_frame_times_ms": [f.captured_at_ms for f in snapshot.video_frames],
            "played_tts_text": snapshot.played_tts_text}                      # U:bridge/execution.py:1042-1056
        context = {**evidence, "cutoff_sequence": snapshot.cutoff_sequence, "language": LANGUAGE,
                   "arguments": {"input_mode": INPUT_MODE}, "visual_evidence": visual}   # U:execution.py:337-343
        request = AgentRequest(self.session_id, work_id, query, context, tuple(inputs), images=tuple(pictures))
        workspace = self.root / uuid.uuid4().hex                              # U:agents/codex.py:226 per-task dir
        workspace.mkdir(parents=True, exist_ok=True)
        ctx = FrozenAgentContext(request, workspace, revision=uuid.uuid4().hex)
        # U:agents/codex.py:246-254 developerInstructions
        instructions = INSTRUCTIONS + WORKER_LANGUAGE_LINE + "\nConfigured authorized workspace: " + str(self.root)
        items: list[dict] = []
        if self.system_prompt.strip():
            # The benchmark prompt reaches the worker as Codex injects an AGENTS.md from its cwd (contract).
            items.append(_user_msg([_text_part(f"# AGENTS.md instructions for {ctx.workspace}\n\n<INSTRUCTIONS>\n"
                                                f"{self.system_prompt}\n</INSTRUCTIONS>")]))
        parts = [_text_part(query)]                                           # U:agents/codex.py:289-311
        if visual:
            parts.append(_text_part("Current-turn visual evidence: " + json.dumps(visual, ensure_ascii=False)))
        data = {i.name: i.data for i in inputs}
        for pic in pictures:
            label = (f"Frame captured_at_ms={pic.captured_at_ms}; " if pic.captured_at_ms is not None
                     else "Uploaded still image; ")
            parts.append(_text_part(label + "current turn: " + pic.name))
            parts.append(_image_part(data[pic.name]))
        items.append(_user_msg(parts))
        tools = self.tools + [CONTEXT_FETCH_TOOL]
        identity = (self.session_id, work_id)
        while True:
            reply = await self.brain.create(instructions=instructions, input=items, tools=tools,
                                            purpose=f"venus_worker_{n}", text_format=FINAL_FORMAT,
                                            extra={"include": ["reasoning.encrypted_content"]})
            self.stats.worker_requests += 1
            for o in reply.output:
                if o.get("type") == "message":
                    items.append({"role": "assistant", "content": [{"type": "output_text", "text": reply.text}]})
                else:
                    items.append(o)
            if not reply.calls:
                break
            images: list[bytes] = []
            for c in reply.calls:
                out, imgs = await self._call(n, c, ctx, identity)
                items.append({"type": "function_call_output", "call_id": c.get("call_id"), "output": out})
                images += imgs
            if images:     # D4: a tool's own image (zoom crop) goes back with its result; no screen refresh
                content: list[dict] = []
                for j in images:
                    content += [_text_part("Image returned by the tool:"), _image_part(j)]
                items.append(_user_msg(content))
        return parse_result(reply.text, ctx, "", "")                          # U:agents/codex.py:657-682

    async def _call(self, n: int, c: dict, ctx: FrozenAgentContext, identity) -> tuple[str, list[bytes]]:
        name = c.get("name") or ""
        try:
            args = json.loads(c.get("arguments") or "{}")
        except ValueError:
            return "Error: the arguments were not valid JSON.", []
        if not isinstance(args, dict):
            return "Error: the arguments must be a JSON object.", []
        if name == CONTEXT_TOOL["name"]:
            self.stats.context_fetches += 1
            try:
                value = ctx.fetch(identity, args)                             # U:agents/context.py:46-75
            except ValueError as e:
                return json.dumps({"error": str(e)}), []
            self.host.log("venus_context_fetch", n=n, section=args.get("section", "inventory"))
            return json.dumps(value, ensure_ascii=False), []
        self.stats.tool_calls[name] = self.stats.tool_calls.get(name, 0) + 1
        fr = await self.host.call_tool(name, args, self.execution_timeout_s)
        imgs: list[bytes] = []
        for p in fr.get("parts") or []:
            inline = (p or {}).get("inlineData") or {}
            if str(inline.get("mimeType", "")).startswith("image/") and inline.get("data"):
                try:
                    imgs.append(base64.b64decode(inline["data"]))
                except ValueError:
                    pass
        return json.dumps(fr.get("response"), ensure_ascii=False), imgs

    # ------------------------------------------------------------------ polish (U:llm/delegate.py:69-82)
    async def _polish(self, n: int, query: str, source: str) -> str:
        self.stats.polish_calls += 1
        try:
            req = SimpleNamespace(language=LANGUAGE, query=query)
            instruction = oralization_system_instruction(LANGUAGE) + POLISH_JSON_LINE
            planner_input = PLANNER_REQUEST_PREFIX + json.dumps({"input": build_oralization_prompt(req, source)},
                                                                 ensure_ascii=False)
            prompt = f"{instruction}\n\n{PLANNER_NOTE}\n\n{planner_input}"   # U:llm/backends.py:35-41
            reply = await asyncio.wait_for(
                self.brain.create(instructions=None, input=[_user_msg([_text_part(prompt)])], tools=None,
                                  purpose=f"venus_polish_{n}", effort="default"), self.polish_timeout_s)   # the session's Astra effort (medium), as every other Astra request; upstream config.json: low
            speech = json.loads(reply.text)["speech"]
            if not isinstance(speech, str) or not speech.strip():
                raise ValueError("empty polish text")
            speech = limit_spoken_sentences(speech, 3)
            if not speech:
                raise ValueError("nothing speakable")
            return speech
        except asyncio.CancelledError:
            raise
        except Exception as e:   # noqa: BLE001 - U:bridge/execution.py:169-183 polish_fallback
            self.stats.polish_failures += 1
            fault = classify_fault(e, "polish")
            self.host.log("venus_polish_failed", n=n, code=fault.code, error=f"{type(e).__name__}: {e}"[:300])
            return POLISH_ERROR_EN

    # ------------------------------------------------------------------ release gate (U:core/delivery.py:216-253)
    async def _run_gate(self) -> None:
        tick = RESULT_CONFIG.manager_tick_ms / 1000.0
        try:
            while not self._closed:
                now = self._ms()
                self._ack_playback(now)
                dec = self.manager.pop_releasable(now)
                if dec is not None:
                    self._release(dec.result, now)
                    continue
                await asyncio.sleep(tick)
        except asyncio.CancelledError:
            return

    def _ack_playback(self, now: int) -> None:
        """Playback ack = the emitted audio's duration has elapsed (we cannot hear the client's player)."""
        if self._tts_acked < self._tts_total and self.clock() >= self._play_end:
            self._tts_acked = self._tts_total
            self.manager.acknowledge_playback("fg", self._tts_total, now)

    def _release(self, res: DelegateResult, now: int) -> None:
        if res.expires_at_ms and now > res.expires_at_ms:                    # U:bridge/runtime.py:340-364 stale
            self.manager.discard_queued(res.delivery_id, now)
            self.stats.dropped_stale += 1
            self.host.log("venus_result_dropped", work_id=res.work_id, reason="expired")
            return
        self.manager.mark_consumed(res.delivery_id, now)
        msg = assemble_frontend_message(res)                                 # U:core/frontend.py:19
        text = msg["text"] or FRONTEND_FALLBACK
        self.stats.delivered += 1
        self.host.log("venus_result_released", work_id=res.work_id, status=res.status, text=text)
        self.host.inject(text)    # the backend wraps it as <backend>...</backend> (venus.backend_text)


class _EmptyResult(Exception):
    pass
