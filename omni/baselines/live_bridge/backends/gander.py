# Portions of this file are copied or adapted from Omni-Interaction-Agent (Gander), https://github.com/Omni-Interaction-Gander/Omni-Interaction-Agent (revision 847ad12f),
# Copyright its authors, licensed under the Apache License, Version 2.0 (see licenses/Apache-2.0.txt).
# Changes: the live server session path is ported to run in-process, one 1 s unit per step, behind the live bridge.
"""Gander (MiniCPM-o 4.5 Thinker + Talker) driven in-process, one 1 s unit per step.

Follows the upstream live server path (gander_runtime cli.build_app plus
online_duplex._build_session) with the released Unit-8/50 profile, except:

- The Talker runs inline on the Thinker's GPU (upstream's detached Talker needs
 a second GPU; this is the same path as upstream's offline duplex CLI).
- The bridge's tools are exposed directly. No task_start/task_send/task_resolve
 and no Codex Brain. max_tool_schemas and max_tool_schema_tokens are raised to
 the measured size of the tool list when it exceeds upstream's 6 and 1024.
- The system prompt is Gander's trained prompt, tools injected at its
 placeholder, with the three task-tool bullets removed (those tools are not
 offered) and the bridge's prompt appended under a "# 场景" heading.
- Tool results longer than max_tool_response_tokens (256) are truncated
 instead of rejected.
- Several calls in one unit are answered with one batched response, in the
 format upstream uses for task-tool batches.

With ``--backend-opt brain=on`` (default off) the above direct-tools mode is replaced by upstream's
Cerebellum plus back brain path: the voice model gets the stock prompt and only task_start/task_send/task_resolve,
the bridge cuts the user's turns and transcribes them (gander_brain.AsrTurnSegmenter, upstream ASR server) and
backends/gander_brain.GanderBrainRuntime runs the tasks on an Azure brain. See live_bridge/FAITHFULNESS.md.
"""

from __future__ import annotations

import collections
import gc
import hashlib
import io
import json
import logging
import sys
import threading
import time
import uuid
from contextlib import contextmanager

from . import lean_cache
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .base import STEP_BYTES, AudioOut, Event, TextOut, ToBrain, ToolCall, TurnEnd

LOG = logging.getLogger("live_bridge.gander")

GANDER_REPO = Path("baselines/Gander")
HUB = Path("var/hf_cache/hub")
BASE_DIR = HUB / "models--openbmb--MiniCPM-o-4_5/snapshots/503e754207c94da6bb26850b4469f367c9ea3582"
GANDER_DIR = HUB / "models--Gander-Omni--Gander/snapshots/24fc4cc8543f95daf99be53b6199403a7732688f"

UPSTREAM_MAX_TOOL_SCHEMAS = 6
UPSTREAM_MAX_TOOL_SCHEMA_TOKENS = 1024
TASK_TOOL_LINES = (
    "- 需要启动新的复杂或持续任务时，使用 `task_start`。\n",
    "- 需要补充、修改、纠正或继续已有任务时，使用 `task_send`。\n",
    "- `task_resolve` 只用于取消任务和处理权限决定。\n",
)
SCENARIO_HEADING = "\n\n# 场景\n\n"
TRUNCATION_MARK = " ...[truncated]"


def _ensure_import_path() -> None:
    path = str(GANDER_REPO / "minicpm_ft")
    if path not in sys.path:
        sys.path.insert(0, path)


def release_duplex_params():
    """The released Unit-8/50 profile (serve.example.yaml, infer.yaml, model card)."""
    _ensure_import_path()
    from mcpmft.infer.online import DuplexParams

    return DuplexParams(
        chunk_ms=1000,
        speak_text_tokens_per_unit=8,
        max_new_speak_tokens_per_chunk=11,
        max_new_tool_tokens=256,
        max_tool_response_tokens=256,
        max_tool_calls_per_unit=4,
        max_tool_schemas=UPSTREAM_MAX_TOOL_SCHEMAS,
        max_tool_schema_tokens=UPSTREAM_MAX_TOOL_SCHEMA_TOKENS,
        decode_mode="sampling",
        generate_audio=True,
        n_timesteps=10,
        temperature=0.7,
        top_p=0.8,
        top_k=20,
        sliding_window_mode="context_slate",
        context_previous_max_tokens=1500,
        context_max_units=128,
        memory_slate_max_tokens=256,
        talker_speech_tokens_per_unit=50,
        talker_final_speech_tokens_max=0,
    )


def compose_system_prompt(system_prompt: str, keep_task_tools: bool = False) -> str:
    """keep_task_tools=True (brain=on): the stock prompt unchanged, FT prompts.py:4-60 with the task bullets 42-44."""
    _ensure_import_path()
    from mcpmft.prompts import GANDER_DUPLEX_SYSTEM_PROMPT

    base = GANDER_DUPLEX_SYSTEM_PROMPT
    for line in TASK_TOOL_LINES:
        if line not in base:
            raise RuntimeError(f"Gander prompt changed upstream; missing line {line!r}")
        if not keep_task_tools:
            base = base.replace(line, "")
    extra = (system_prompt or "").strip()
    return base + SCENARIO_HEADING + extra if extra else base


@dataclass
class _Frame:
    frame_id: str
    image: Any


class _LatestFrame:
    """UnitFrameSource: newest frame of the unit, else reuse the last one (omni)."""

    def __init__(self) -> None:
        self._pending: _Frame | None = None
        self._last: _Frame | None = None
        self._seq = 0

    def push(self, image: Any) -> None:
        self._seq += 1
        self._pending = _Frame(frame_id=f"f{self._seq}", image=image)

    def consume_for_unit(self, *, reuse_base: bool = False, captured_not_after_ms=None):
        frame, self._pending = self._pending, None
        if frame is not None:
            self._last = frame
        elif reuse_base:
            frame = self._last
        return (frame,) if frame is not None else ()


class GanderBackend:
    name = "gander"

    def __init__(
        self,
        *,
        base_dir: Path = BASE_DIR,
        gander_dir: Path = GANDER_DIR,
        warm_first_unit: bool = True,
        batch_vision_feed: bool = False,
        context_max_units: int = 128,
        brain: str = "off",
        asr_url: str = "http://127.0.0.1:8995",
        asr_transcribe: Any = None,
    ) -> None:
        if brain not in ("on", "off"):
            raise ValueError("brain must be on or off")
        self.brain = brain
        self.asr_url = asr_url
        self._asr_transcribe = asr_transcribe       # tests inject a fake; None = upstream's ASR server over HTTP
        self._segmenter = None
        self._asr = None
        self._runtime = None
        self._rt_control: list = []
        self._rt_deliveries: collections.deque = collections.deque()
        self._rt_slate: str | None = None
        self._rt_close_asr = False
        self._awaiting_control = False
        self.delivery_stats = {"fed": 0, "dropped": 0}
        self.base_dir = Path(base_dir)
        self.thinker_dir = Path(gander_dir) / "thinker"
        self.talker_dir = Path(gander_dir) / "talker"
        self.ref_audio_path = str(Path(gander_dir) / "talker/assets/ref_audio.wav")
        self.warm_first_unit = warm_first_unit
        # Upstream config field duplex.vision_batch_feed, default False.
        self.batch_vision_feed = batch_vision_feed
        # Upstream 128; lowered only where the shared GPU cannot hold the window rebuild (talker shares the GPU here).
        self.context_max_units = context_max_units
        self.bundle = None
        self.session = None
        self.params = None
        self.tool_schemas: list[dict] = []
        self.schema_tokens = 0
        self.load_seconds: float | None = None
        self._frames = _LatestFrame()
        self._lock = threading.Lock()
        self._inbox: dict[str, str] = {}
        self._pending_calls: list[tuple[str, str]] = []
        self._auto_response: Any | None = None
        self._turn_open = False
        self.last_metrics: dict[str, Any] = {}
        self._last_prefill: dict[str, Any] = {}
        self._snapshot = None
        self._snapshot_key: str | None = None
        self.prefix_prepare_s: float | None = None

    # weights

    def load(self) -> None:
        if self.bundle is not None:
            return
        _ensure_import_path()
        from mcpmft.args import ModelArguments
        from mcpmft.infer.common import load_for_infer

        started = time.perf_counter()
        args = ModelArguments(
            model_name_or_path=str(self.base_dir),
            processor_name_or_path=str(self.base_dir),
            trust_remote_code=True,
            torch_dtype="bfloat16",
            attn_implementation="sdpa",
            init_vision=True,
            init_audio=True,
            init_tts=True,
            token2wav_dir=str(self.talker_dir / "assets/token2wav"),
            token2wav_n_timesteps=10,
            token2wav_enable_float16=False,  # as_duplex rebuilds Token2wav in fp32 regardless
            low_cpu_mem_usage=True,
            device_map="cuda",
        )
        # as_duplex builds Token2wav itself, so it is not initialized here.
        self.bundle = load_for_infer(
            args,
            checkpoint=str(self.thinker_dir),
            talker_checkpoint=str(self.talker_dir),
            init_token2wav=False,
        )
        if self.warm_first_unit:
            self._open_session("", [])
            self.session.step_silence()
            self._close_session()
        self.load_seconds = time.perf_counter() - started

    def unload(self) -> None:
        self.close()
        self._snapshot, self._snapshot_key = None, None
        self.bundle = None
        _free_cuda()

    # Backend

    def start(self, system_prompt: str, tools: list[dict]) -> None:
        self.load()
        self.close()
        if self.brain == "on":
            self._start_brain_front(system_prompt)
            return
        self._open_session(system_prompt, tools)

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list[Event]:
        if self.session is None:
            raise RuntimeError("start() must be called before step()")
        if len(pcm16_16k) != STEP_BYTES:
            raise ValueError(f"step needs {STEP_BYTES} bytes, got {len(pcm16_16k)}")
        if frames_jpeg:
            self._frames.push(_decode_jpeg(frames_jpeg[-1]))
        if self.brain == "on":
            self._cut_turns(pcm16_16k)
            self._apply_runtime_inbox()
        else:
            self._deliver_tool_response()
        started = time.perf_counter()
        units = self.session.feed_pcm16(pcm16_16k)
        events: list[Event] = []
        for unit in units:
            events.extend(self._convert(unit))
        self.last_metrics = {
            "step_s": time.perf_counter() - started,
            **(units[-1].metrics if units else {}),
            **{f"prefill_{k}": v for k, v in self._last_prefill.items() if k.startswith("cost_")},
        }
        return events

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        with self._lock:
            self._inbox[call_id] = result

    def inject_backend_text(self, text: str) -> None:
        raise NotImplementedError("Gander calls tools itself; it takes no backend text")

    # brain=on: the runtime hooks (server.py _start_brain)

    brain_default_effort = "medium"      # serve.example.yaml codex effort medium (spec section 4)

    def brain_wanted(self) -> bool:
        return self.brain == "on"

    def make_brain(self, *, host: Any, brain: Any, system_prompt: str, tools: list[dict]):
        from .gander_brain import GanderBrainRuntime

        self._runtime = GanderBrainRuntime(host=host, brain=brain, backend=self, system_prompt=system_prompt,
                                           tools=tools)
        return self._runtime

    # thread-safe inbox, written by the runtime on the event loop, read inside step
    def rt_control_response(self, payload: Any) -> None:
        with self._lock:
            self._rt_control.append(payload)

    def rt_delivery(self, payload: dict) -> None:
        with self._lock:
            self._rt_deliveries.append(payload)

    def rt_slate(self, text: str) -> None:
        with self._lock:
            self._rt_slate = text

    def rt_close_asr(self) -> None:
        self._rt_close_asr = True

    def asr_summary(self) -> dict:
        a = self._asr
        return {"turns": a.turns if a else 0, "errors": a.errors if a else 0,
                "history": (a.history[-50:] if a else []), "deliveries": dict(self.delivery_stats),
                "schema_tokens": self.schema_tokens, "front_tools": [t["name"] for t in self.tool_schemas]}

    def _start_brain_front(self, system_prompt: str) -> None:
        """Upstream front: the stock prompt and the full static trio (FT tool_protocol.py:124 LEAN_TASK_TOOL_SCHEMAS),
 upstream limits 6 tools / 1024 schema tokens unchanged. Desktop tools go only to the brain."""
        from . import gander_brain as gb

        gb.ensure_upstream_path()
        from mcpmft.tool_protocol import LEAN_TASK_TOOL_SCHEMAS

        if self._asr_transcribe is None:
            try:
                gb.asr_health(self.asr_url)
            except Exception as e:  # noqa: BLE001
                raise RuntimeError(
                    f"Gander brain=on needs upstream's ASR server at {self.asr_url} ({type(e).__name__}: {e}); "
                    "start it with live_bridge/gander_asr.sh") from e
            url = self.asr_url
            self._asr_transcribe = lambda pcm, start_ms: gb.http_transcribe(url, pcm, start_ms)
        self._segmenter = gb.AsrTurnSegmenter()
        self._asr = gb.AsrPipeline(self._asr_transcribe, self._on_asr_final)
        self._open_session(system_prompt, [dict(t) for t in LEAN_TASK_TOOL_SCHEMAS], front_trio=True)

    def _on_asr_final(self, text: str, start_ms: int, end_ms: int) -> None:
        rt = self._runtime
        if rt is not None:
            rt.turn_final_threadsafe(text, start_ms, end_ms)

    def _cut_turns(self, pcm: bytes) -> None:
        seg, asr = self._segmenter, self._asr
        if self._rt_close_asr:
            self._rt_close_asr = False
            u = seg.close_at_boundary()
            if u:
                asr.submit(u)
        for u in seg.feed(pcm):
            asr.submit(u)

    def _close_asr_turn(self) -> None:
        """app.js closeAsrTurnAtModelBoundary: a tool call or the start of the model's speech ends the user's turn."""
        if self.brain == "on" and self._segmenter is not None:
            u = self._segmenter.close_at_boundary()
            if u:
                self._asr.submit(u)

    def _apply_runtime_inbox(self) -> None:
        """Slate (task_tools_online._sync_slate 874-884), then one control response, else one worker delivery when the
 model is at a safe pause (task_tools_online.py:761-901)."""
        with self._lock:
            slate, self._rt_slate = self._rt_slate, None
        if slate is not None:
            self.session.set_task_slate(slate)
        if self._auto_response is not None:
            self.session.feed_tool_response(self._auto_response)
            self._auto_response = None
            return
        with self._lock:
            ctrl = self._rt_control.pop(0) if self._rt_control else None
        if ctrl is not None:
            self._awaiting_control = False
            self.session.feed_tool_response(self._fit_tool_response(ctrl))
            return
        self._deliver_tool_response()          # external tool results (a hallucinated non-task call)
        busy = (self._awaiting_control or bool(self._pending_calls)
                or getattr(self.session, "_tool_response_pending", False)
                or bool(getattr(self.session, "_queued_tool_responses", ())))
        if busy:
            return
        with self._lock:
            if not self._rt_deliveries:
                return
        state = self.session.talker_state()
        if isinstance(state, dict) and not (bool(state.get("drained", True)) and bool(state.get("turn_ended", True))):
            return
        with self._lock:
            payload = self._rt_deliveries.popleft()
        from types import SimpleNamespace
        from .gander_brain import ensure_upstream_path

        ensure_upstream_path()
        from gander_runtime.duplex_bridge import GanderDuplexSession

        try:
            fitted = GanderDuplexSession._fit_runtime_event(SimpleNamespace(live=SimpleNamespace(runner=self.session.runner)),
                                                            payload)           # duplex_bridge.py:207-255
            self.session.feed_runtime_event(fitted)                             # realtime.py:429-443
            self.delivery_stats["fed"] += 1
        except Exception as e:  # noqa: BLE001
            self.delivery_stats["dropped"] += 1
            LOG.warning("gander worker delivery dropped: %s", e)

    def close(self) -> None:
        if self._asr is not None:
            self._asr.close()
            self._asr = None
        self._segmenter = None
        self._rt_control = []
        self._rt_deliveries.clear()
        self._rt_slate = None
        self._awaiting_control = False
        self._close_session()
        with self._lock:
            self._inbox.clear()
        self._pending_calls = []
        self._auto_response = None
        self._turn_open = False
        self._frames = _LatestFrame()

    # internals

    def _open_session(self, system_prompt: str, tools: list[dict], front_trio: bool = False) -> None:
        from mcpmft.infer.realtime import DuplexLiveConfig, DuplexLiveSession
        from mcpmft.tool_protocol import compact_json, normalize_tool_schema

        schemas = [normalize_tool_schema(tool) for tool in tools]
        rendered = "\n".join(compact_json(tool) for tool in schemas)
        tokenizer = self.bundle.tokenizer
        self.schema_tokens = len(tokenizer.encode(rendered, add_special_tokens=False)) if schemas else 0
        if front_trio:
            self.params = replace(release_duplex_params(), context_max_units=self.context_max_units)
        else:
            self.params = replace(
                release_duplex_params(),
                max_tool_schemas=max(UPSTREAM_MAX_TOOL_SCHEMAS, len(schemas)),
                max_tool_schema_tokens=max(UPSTREAM_MAX_TOOL_SCHEMA_TOKENS, self.schema_tokens),
                context_max_units=self.context_max_units,
            )
        self.tool_schemas = schemas
        composed = compose_system_prompt(system_prompt, keep_task_tools=front_trio)
        key = hashlib.sha256((composed + "\0" + rendered).encode()).hexdigest()
        if key != self._snapshot_key:
            self._snapshot, self._snapshot_key = None, None
            started = time.perf_counter()
            self._snapshot = self._prepare_prefix(composed, schemas)
            self._snapshot_key = key
            self.prefix_prepare_s = time.perf_counter() - started
        self.session = DuplexLiveSession(
            self.bundle,
            params=self.params,
            ref_audio_path=self.ref_audio_path,
            config=DuplexLiveConfig(media_mode="omni", max_slice_nums=1, batch_vision_feed=self.batch_vision_feed),
            detached_talker=None,
            frame_source=self._frames,
            prefix_snapshot=self._snapshot,
        )
        duplex = self.session.runner.duplex
        original_prefill = duplex.streaming_prefill

        def recording_prefill(*args, **kwargs):
            result = original_prefill(*args, **kwargs)
            self._last_prefill = result if isinstance(result, dict) else {}
            return result

        duplex.streaming_prefill = recording_prefill

    def _prepare_prefix(self, composed: str, schemas: list[dict]):
        """Upstream's static-prefix path (online_duplex._prepare_static_prefix), chunk-fed.

 MiniCPMODuplex.prepare feeds the prefix one token per forward pass; with 23
 tools that is about 8.4k passes (minutes on a shared GPU). The same tokens go
 through decoder.feed in chunks instead, which is the multi-token path the
 model already uses for audio and tool responses.
 """
        from mcpmft.infer.online import OnlineRunner

        runner = OnlineRunner(self.bundle, self.params)
        lean_cache.install(type(runner.duplex.decoder))
        with _chunked_prefix_feed(runner.duplex.decoder):
            runner.prepare(system_prompt=composed, ref_audio_path=self.ref_audio_path, tools=schemas)
        snapshot = runner.capture_prefix_snapshot()
        del runner
        self._release_talker_refs()
        return snapshot

    def _release_talker_refs(self) -> None:
        if self.bundle is None:
            return
        # as_duplex builds a fresh Token2wav per runner; drop the old one and the
        # Talker's back reference to the old duplex (and its KV) first.
        tts = getattr(self.bundle.model, "tts", None)
        if tts is not None:
            tts.audio_tokenizer = None
            if hasattr(tts, "_mcpmft_duplex_owner"):
                tts._mcpmft_duplex_owner = None
        _free_cuda()

    def _close_session(self) -> None:
        if self.session is not None:
            self.session.close()
            self.session = None
        self._release_talker_refs()

    def _convert(self, unit) -> list[Event]:
        if self.brain == "on":
            return self._convert_brain(unit)
        return self._convert_plain(unit)

    def _convert_brain(self, unit) -> list[Event]:
        """observe_frontbrain (RT task_tools_online.py:380-480): task calls go to the runtime, never to the harness."""
        if unit.is_tool_call:
            self._close_asr_turn()
            calls = list(unit.tool_calls or [])
            err = unit.tool_error
            if not err and calls and len(calls) > 4:      # MAX_TASK_TOOL_CALLS_PER_UNIT
                err = f"expected 1..4 tool calls, received {len(calls)}"
            if err or not calls:
                if unit.tool_response_expected:
                    self._auto_response = {"status": "invalid_action", "task_ids": [],
                                           "reason": str(err or "no tool calls")[:512]}
                return []
            names = [str(c.get("name") or "") for c in calls]
            task_names = {"task_start", "task_send", "task_resolve"}
            if any(n in task_names for n in names):
                if not all(n in task_names for n in names):
                    self._auto_response = {"status": "invalid_action", "task_ids": [],
                                           "reason": "task tools cannot share a unit with external tools"[:512]}
                    return []
                self._awaiting_control = True
                return [ToBrain({"type": "task_tools", "calls": [
                    {"name": c["name"], "arguments": dict(c["arguments"])} for c in calls]})]
            return self._convert_tool_unit(unit)
        was_open = self._turn_open
        events = self._convert_plain(unit)
        if not unit.is_listen:
            if unit.text:
                if not was_open:
                    self._close_asr_turn()
                events.append(ToBrain({"type": "frontbrain_reply", "text": unit.text}))
            if unit.end_of_turn:
                events.append(ToBrain({"type": "frontbrain_turn_end"}))
        return events

    def _convert_plain(self, unit) -> list[Event]:
        if unit.is_tool_call:
            return self._convert_tool_unit(unit)
        events: list[Event] = []
        if unit.interrupted:
            if self._turn_open:
                events.append(TurnEnd())
            self._turn_open = False
            return events
        if unit.is_listen:
            return events
        self._turn_open = True
        if unit.text:
            events.append(TextOut(unit.text))
        if unit.audio_waveform is not None:
            _ensure_import_path()
            from mcpmft.infer.realtime import waveform_to_pcm16_bytes

            pcm = waveform_to_pcm16_bytes(unit.audio_waveform)
            if pcm:
                events.append(AudioOut(pcm))
        if unit.end_of_turn:
            events.append(TurnEnd())
            self._turn_open = False
        return events

    def _convert_tool_unit(self, unit) -> list[Event]:
        if unit.tool_error or not unit.tool_calls:
            LOG.warning("gander tool unit rejected: %s raw=%r", unit.tool_error, unit.raw_tool_text[:200])
            if unit.tool_response_expected:
                # Upstream task_tools_online._deliver_tool_error payload.
                self._auto_response = {
                    "status": "invalid_action",
                    "task_ids": [],
                    "reason": str(unit.tool_error or "no tool calls")[:512],
                }
            return []
        events: list[Event] = []
        self._pending_calls = []
        for call in unit.tool_calls:
            call_id = f"gander-{uuid.uuid4().hex[:12]}"
            self._pending_calls.append((call_id, call["name"]))
            events.append(ToolCall(call_id=call_id, name=call["name"], args=dict(call["arguments"])))
        return events

    def _deliver_tool_response(self) -> None:
        if self._auto_response is not None:
            self.session.feed_tool_response(self._auto_response)
            self._auto_response = None
            return
        if not self._pending_calls:
            return
        with self._lock:
            if not all(call_id in self._inbox for call_id, _ in self._pending_calls):
                return
            results = [(name, self._inbox.pop(call_id)) for call_id, name in self._pending_calls]
        self._pending_calls = []
        if len(results) == 1:
            response: Any = results[0][1]
        else:
            response = {
                "status": "batch",
                "results": [{"name": name, "result": _maybe_json(text)} for name, text in results],
            }
        self.session.feed_tool_response(self._fit_tool_response(response))

    def _fit_tool_response(self, response: Any) -> Any:
        from mcpmft.tool_protocol import ToolProtocolError, compact_json

        runner = self.session.runner
        try:
            runner.validate_tool_response(response)
            return response
        except ToolProtocolError:
            pass
        text = response if isinstance(response, str) else compact_json(response)
        tokenizer = self.bundle.tokenizer
        ids = tokenizer.encode(text, add_special_tokens=False)
        keep = len(ids)
        while keep > 0:
            keep = max(0, keep - max(8, (keep // 10)))
            candidate = tokenizer.decode(ids[:keep]) + TRUNCATION_MARK
            try:
                runner.validate_tool_response(candidate)
                LOG.warning("gander tool response truncated from %d tokens", len(ids))
                return candidate
            except ToolProtocolError:
                continue
        return TRUNCATION_MARK.strip()


PREFIX_FEED_CHUNK = 1024


@contextmanager
def _chunked_prefix_feed(decoder):
    """Buffer single-token, no-logits feeds and send them as one multi-token feed.

 Flushed before anything reads the cache length or registers the protected
 system-prompt span, so cache positions and registration are unchanged.
 """
    import torch

    pending: list = []
    names = ("feed", "get_cache_length", "register_system_prompt", "register_system_prompt_with_context")
    saved = {name: decoder.__dict__.get(name) for name in names}
    originals = {name: getattr(decoder, name) for name in names}

    def flush() -> None:
        if not pending:
            return
        embeds = torch.cat(pending, dim=0)
        pending.clear()
        for i in range(0, embeds.size(0), PREFIX_FEED_CHUNK):
            originals["feed"](embeds[i:i + PREFIX_FEED_CHUNK])

    def feed(embeds, return_logits=False):
        if not return_logits and embeds.dim() == 2:
            pending.append(embeds)
            return None
        flush()
        return originals["feed"](embeds, return_logits=return_logits)

    def flushing(name):
        def call(*args, **kwargs):
            flush()
            return originals[name](*args, **kwargs)
        return call

    decoder.feed = feed
    for name in names[1:]:
        setattr(decoder, name, flushing(name))
    try:
        yield
        flush()
    finally:
        pending.clear()
        for name in names:
            if saved[name] is None:
                decoder.__dict__.pop(name, None)
            else:
                setattr(decoder, name, saved[name])


def _decode_jpeg(data: bytes):
    from PIL import Image

    with Image.open(io.BytesIO(data)) as source:
        source.load()
        return source.convert("RGB")


def _maybe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def _free_cuda() -> None:
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def _flag(value: Any) -> bool:
    return value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "on")


def make_backend(model_path: str | None = None, **opts: Any) -> GanderBackend:
    """Bridge loader entry (backends.load_backend). Loads the weights before returning.

 model_path: the Gander release snapshot (thinker/ + talker/). Options
 (--backend-opt): base_dir=<MiniCPM-o-4_5 snapshot>, batch_vision_feed=true|false,
 warm_first_unit=true|false, context_max_units=<int>, brain=on|off (default off), asr_url=<upstream ASR server>.
 """
    unknown = set(opts) - {"base_dir", "batch_vision_feed", "warm_first_unit", "context_max_units", "brain", "asr_url"}
    if unknown:
        raise ValueError(f"unknown gander backend options: {sorted(unknown)}")
    backend = GanderBackend(
        base_dir=Path(opts.get("base_dir") or BASE_DIR),
        gander_dir=Path(model_path or GANDER_DIR),
        warm_first_unit=_flag(opts.get("warm_first_unit", True)),
        batch_vision_feed=_flag(opts.get("batch_vision_feed", False)),
        context_max_units=int(opts.get("context_max_units", 128)),
        brain=str(opts.get("brain", "off")).strip().lower(),
        asr_url=str(opts.get("asr_url", "http://127.0.0.1:8995")),
    )
    backend.load()
    return backend
