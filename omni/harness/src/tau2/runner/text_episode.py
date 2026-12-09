# text mode for a desktop-VM world: a half-duplex text call (Luna agent or the scenario's oracle) on the calc runtime's VM stack
"""Text mode: one call of a desktop-VM world with no voice and no audio, both sides seeing the screen.

Plain version: the same VM, the same setup and gates, the same action lane and screen capture as a voice call, but
the agent and the user take turns in text, like a chat. The agent (GPT-5.6 Luna on Azure, or the scenario's oracle)
sees the conversation and the newest screen frames; every tool call runs through the lane in real time; the user
simulator sees the agent's text and the newest frame. It is a screening run: when an agent cannot pass a scenario in
text, the fault is the agent's difficulty or the infrastructure, not the voice channel.

Lifecycle (reusing ``runner/build_calc`` and ``domains/calc/runtime``):

- BUILD B1 to B8 (``build_calc_orchestrator(..., stop_after="B8")``): config, seeds, lease, clock, inbox, logger,
 lane, capturer, probe, apparatus, the (never connected) Gemini adapter (its world receipts), budget and runtime;
- PRE-LOOP P1 to P5, P7, P8 of ``CalcRuntime`` (budget pre-authorisation, reset and the world's setup, first frame,
 geometry and probe, the infra gate, deployment.json); P6 and its RTT gate are Gemini's and are skipped;
- the turn loop (wall clock, half duplex): user turn, then agent turn until the agent answers with text;
- POST-LOOP ``end_episode`` (quiesce, final capture and probe, the world's collect hook) and ``finalize_record``
 (outcome.json, MANIFEST.sha256, run_meta.json).

Ends: the user's stop (the world's stop gate), the horizon (``run.horizon_s``), a budget halt, a fatal lane error,
the runaway safety when ``RUNAWAY_TOOL_CALLS`` is set (None no limit), or, for the oracle,
``oracle_done``. Text mode has no tool call cap (``run.max_agent_tool_calls`` is not applied). Pop-ups and pointing
are off. The record has the voice call's layout under ``<world>/experiments/scenarios/<id>/text/<name>/record``.

 python -m tau2.runner.text_episode --world computeruseworld --scenario pro_single_1 --save-to NAME [--agent oracle]
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

from loguru import logger

__all__ = [
    "TEXT_LABEL",
    "RUNAWAY_TOOL_CALLS",
    "TEXT_AGENT_NOTE",
    "TEXT_USER_NOTE",
    "TEXT_AGENT_TURN_NOTE",
    "keep_newest_images",
    "AGENT_KINDS",
    "TextOptions",
    "text_record_dir",
    "select_frames",
    "text_tool_reply",
    "agent_tools_for_text",
    "oracle_calls",
    "split_stop",
    "run_text_episode",
    "main",
]

TEXT_LABEL = "text"  # the settings label folder of a text call
RUNAWAY_TOOL_CALLS: Optional[int] = None  # no tool call limit at all; the call ends at run.horizon_s (was 300)
AGENT_KINDS = ("luna", "oracle")


class _UncappedLedger:
    """The budget config with no ledger caps (text calls; the per-call cap and prices are the voice config's)."""

    ledger_cap_runs = None
    ledger_cap_usd = float("inf")

    def __init__(self, b: Any) -> None:
        self._inner = b

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
# New prompt texts (for the prompt review agenda): the only lines text mode adds to the composed prompts.
TEXT_AGENT_NOTE = ("This conversation is a text chat, not a voice call: the user's messages and your replies are "
                   "text, and images of the user's shared screen come with each user message and after each tool "
                   "result.")
# The text channel's turn rule, which the voice prompt cannot say (approved by the reviewer agents standing in for
# on by default, --no-turn-note leaves it out). Text calls before ran without it: the
# manifest's text_mode.turn_note says which condition a call ran in, so the two are never pooled unmarked.
TEXT_AGENT_TURN_NOTE = ("Your turn ends when you reply without a tool call, so when you say you will do something, "
                        "make the call for it in that same reply.")
TEXT_USER_NOTE = ("This conversation is a text chat, not a voice call: you type your messages and you read the "
                  "agent's replies.")
_STOP_TOKENS = ("###STOP###", "###TRANSFER###", "###OUT-OF-SCOPE###")
_DEFAULT_LUNA = "azure/gpt-5.6-luna"


@dataclass
class TextOptions:
    """One text call. ``agent`` is ``luna`` (billed) or ``oracle`` (free: the scenario's oracle, no user)."""

    world: str
    scenario: Optional[str]
    name: str
    agent: str = "luna"
    settings: list[str] = field(default_factory=lambda: ["zoom=false"])
    calc_set: list[str] = field(default_factory=list)
    cohort: Optional[str] = None
    trial_seed: int = 0
    agent_model: Optional[str] = None  # default: the user simulator's model (the world's screen_user.llm.model)
    agent_args: dict[str, Any] = field(default_factory=lambda: {"reasoning_effort": "low", "timeout": 120.0,
                                                                 "num_retries": 2})
    frames_per_turn: int = 3  # the newest frame plus at most 2 earlier ones since the agent's last turn
    max_images: int = 12  # images kept in the agent's history per request (the newest; Azure allows 50)
    turn_note: bool = True  # add TEXT_AGENT_TURN_NOTE to the agent's prompt (on by default)
    max_model_errors: int = 3  # consecutive failed model calls of one side end the call (fatal, infrastructure)
    runaway: Optional[int] = RUNAWAY_TOOL_CALLS
    record_dir: Optional[Path] = None  # default: text_record_dir(call, name)
    audio_clip: Optional[bool] = None  # None: the world's desktop.desktop_audio.text_clip.enabled; True/False overrides
    action_timeout_s: float = 180.0  # one tool call's wait for its lane record (beyond: a failed reply)

    def __post_init__(self) -> None:
        if self.agent not in AGENT_KINDS:
            raise ValueError(f"agent must be one of {AGENT_KINDS}, got {self.agent!r}")
        if not self.name or "/" in self.name or self.name in (".", ".."):
            raise ValueError(f"bad call name {self.name!r}")


def text_record_dir(call: Any, name: str) -> Path:
    """``<world>/experiments/scenarios/<scenario>/text/<name>/record``."""
    return Path(call.world.path("experiments", "scenarios", call.scenario, TEXT_LABEL, name, "record"))


# =============================================================================================
# Pure helpers (tested offline)
# =============================================================================================


def select_frames(frames: Sequence[Any], since_t: Optional[float], n: int = 3) -> list[Any]:
    """The newest frame plus at most ``n - 1`` earlier ones captured after ``since_t``, oldest first, spread evenly.

 ``frames`` are ScreenFrames (``seq``, ``t_resp``) in any order; the newest frame is always kept, even when it is
 older than ``since_t`` (the screen has not changed since)."""
    if not frames or n < 1:
        return []
    ordered = sorted(frames, key=lambda f: (f.t_resp, f.seq))
    newest = ordered[-1]
    earlier = [f for f in ordered[:-1] if since_t is None or f.t_resp > since_t]
    k = min(n - 1, len(earlier))
    if k <= 0:
        return [newest]
    if k == len(earlier):
        picked = earlier
    else:
        step = len(earlier) / k
        picked = [earlier[min(len(earlier) - 1, int(math.floor(i * step + step / 2)))] for i in range(k)]
    return picked + [newest]


def _state_name(state: Any) -> str:
    return str(getattr(state, "value", state) or "")


def text_tool_reply(rec: Any, *, world_ops: Any = None, failed_body: Optional[Callable[..., dict]] = None) -> dict[str, Any]:
    """The tool reply a text agent gets for a lane record: the voice adapter's body (receipt only, no hints).

 COMPLETED: ``{"status": "completed", "action", "receipt"}`` with the world's agent receipt; FAILED: the adapter's
 failed body (the world's sentence for the code); anything else (cancelled, orphaned, still running at the wait
 bound): a failed body with the lane's code, or ``timeout`` with the effect unknown."""
    name = getattr(rec, "name", "")
    state = _state_name(getattr(rec, "state", None))
    if state == "COMPLETED":
        result = getattr(rec, "result", None)
        agent_receipt = getattr(world_ops, "agent_receipt", None) if world_ops is not None else None
        if callable(agent_receipt):
            receipt = agent_receipt(name, result if isinstance(result, dict) else None)
        else:
            receipt = result.get("receipt") if isinstance(result, dict) else None
        return {"status": "completed", "action": name, "receipt": receipt}
    if state in ("FAILED", "CANCELLED", "CANCEL_LATE", "ORPHANED"):
        code = getattr(rec, "error_code", None) or (None if state == "FAILED" else state.lower())
        unknown = bool(getattr(rec, "effect_unknown", False))
        text = getattr(rec, "error", None)
    else:  # not terminal within the wait bound
        code, unknown, text = "timeout", True, None
    if failed_body is not None:
        return failed_body(name, code, effect_unknown=unknown, error_text=text)
    return {"status": "failed", "action": name, "reason": code or "unspecified",
            "detail": ("The action failed." + (" It is not known whether the app changed." if unknown else
                                               " Nothing was changed."))}


def agent_tools_for_text(tools: Sequence[Mapping[str, Any]], allowed: Callable[[str], bool],
                         routes: Callable[[str], Optional[str]]) -> list[dict[str, Any]]:
    """The call's agent tools a text agent gets: the action tools, with their texts unchanged. The host tool
 (``cancel_pending``) is left out, since a text agent waits for each result before it goes on, and so are the
 perception tools (their images ride the Live session; text mode sends frames itself)."""
    return [dict(t) for t in tools if allowed(t["name"]) and routes(t["name"]) == "action"]


def oracle_calls(scenario_doc: Mapping[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """``(stage id, tool, args)`` of every oracle call of the scenario's stages, in order."""
    out = []
    for st in scenario_doc.get("stages") or []:
        for c in st.get("oracle") or []:
            out.append((str(st.get("id")), str(c["tool"]), dict(c.get("args") or {})))
    return out


def split_stop(content: Optional[str]) -> tuple[str, Optional[str]]:
    """``(words, token)``: the text with the first stop token removed (and everything after it), and the token."""
    text = content or ""
    for tok in _STOP_TOKENS:
        i = text.find(tok)
        if i >= 0:
            return text[:i].strip(), tok
    return text.strip(), None


def _image_part(jpeg: bytes, detail: str = "high") -> dict[str, Any]:
    return {"type": "image_url",
            "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(bytes(jpeg)).decode("ascii"),
                          "detail": detail}}


def _redact(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            c = [p if p.get("type") != "image_url" else {"type": "image_ref", "label": p.get("_label")} for p in c]
            c = [p if p.get("type") != "input_audio" else {"type": "audio_ref", "rel": p.get("_rel")} for p in c]
        out.append({**{k: v for k, v in m.items() if k != "content"}, "content": c})
    return out


def keep_newest_audio(messages: Sequence[Mapping[str, Any]], max_clips: int) -> list[dict[str, Any]]:
    """The messages with only the newest ``max_clips`` audio parts kept (older clips are dropped, the rest untouched)."""
    out: list[dict[str, Any]] = []
    left = int(max_clips)
    for m in reversed(list(messages)):
        c = m.get("content")
        if isinstance(c, list) and any(p.get("type") == "input_audio" for p in c):
            parts = []
            for p in reversed(c):
                if p.get("type") == "input_audio":
                    if left <= 0:
                        continue
                    left -= 1
                parts.append(p)
            parts.reverse()
            if not parts:
                continue
            m = {**m, "content": parts}
        out.append(dict(m))
    out.reverse()
    return out


def wav_bytes(pcm: bytes, rate: int = 16000) -> bytes:
    """A mono 16-bit WAV of raw little-endian PCM."""
    import io
    import wave

    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return b.getvalue()


def keep_newest_images(messages: Sequence[Mapping[str, Any]], max_images: int) -> list[dict[str, Any]]:
    """The messages with only the newest ``max_images`` image parts kept (Azure refuses more than 50 images in one
 request; the agent's history grows by frames every turn). A message left with no content is dropped; text parts
 are never touched."""
    out: list[dict[str, Any]] = []
    left = int(max_images)
    for m in reversed(list(messages)):
        c = m.get("content")
        if isinstance(c, list):
            parts = []
            for p in reversed(c):
                if p.get("type") == "image_url":
                    if left <= 0:
                        continue
                    left -= 1
                parts.append(p)
            parts.reverse()
            if not parts:
                continue
            m = {**m, "content": parts}
        out.append(dict(m))
    out.reverse()
    return out


def _usage(reply: Any) -> dict[str, Any]:
    u = getattr(reply, "usage", None)
    if u is None:
        return {}
    if isinstance(u, Mapping):
        return dict(u)
    return {k: getattr(u, k, None) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}


# =============================================================================================
# The world's user side
# =============================================================================================


@dataclass
class UserSide:
    system: str
    reminder: str
    stop: str
    model: str
    args: dict[str, Any]
    decision_model: str
    decision_args: dict[str, Any]
    gate: bool = True
    gate_unanswered_lines: int = 2
    opening_note: str = ("The conversation has just started and nobody has spoken yet. Open it: greet the agent and "
                         "say in one sentence what you need help with. Make your first request in your next line.")
    stop_judge: Optional[str] = None
    manifest: dict[str, Any] = field(default_factory=dict)


def world_user_side(call: Any) -> UserSide:
    """The user's texts and models: the world's own composer when its user builder module offers
 ``user_prompts(call, settings)`` and ``settings_from_call(call)`` (ComputerUseWorld), else the call's prompts."""
    builder = call.hook("builder", required=False)
    mod = sys.modules.get(getattr(builder, "__module__", "") or "") if builder is not None else None
    up, sfc = getattr(mod, "user_prompts", None), getattr(mod, "settings_from_call", None)
    model = os.environ.get("USER_LLM_MODEL") or _DEFAULT_LUNA
    if callable(up) and callable(sfc):
        settings = sfc(call)
        p = up(call, settings)
        sm = sys.modules.get(type(p).__module__)
        su = sys.modules.get("computeruseworld.user.screen_user") or sm
        judge = getattr(getattr(su, "CuwScreenUser", None), "STOP_JUDGE", None)
        opening = getattr(su, "OPENING_NOTE", None)
        side = UserSide(system=p.system_prompt, reminder=p.role_reminder, stop=p.stop_condition,
                        model=settings.llm.model, args=dict(settings.llm.args.kwargs()),
                        decision_model=settings.decision_llm.model,
                        decision_args=dict(settings.decision_llm.args.kwargs()),
                        gate=bool(settings.stop.gate), gate_unanswered_lines=int(settings.stop.gate_unanswered_lines),
                        stop_judge=judge, manifest=dict(p.manifest))
        if opening:
            side.opening_note = opening
        return side
    pr = call.prompts
    doc = call.scenario_doc or {}
    values = (doc.get("user_prompt") or {}).get(call.mode) if isinstance(doc.get("user_prompt"), Mapping) else None
    stop = str((values or {}).get("stop") or "") if isinstance(values, Mapping) else ""
    return UserSide(system=pr.user_system or "", reminder=(pr.reminder or "").strip(), stop=stop, model=model,
                    args={"reasoning_effort": "low", "timeout": 30.0, "num_retries": 1}, decision_model=model,
                    decision_args={"reasoning_effort": "none", "timeout": 10.0, "num_retries": 0})


# =============================================================================================
# Stubs the runtime's pre-loop and post-loop call
# =============================================================================================


class _TextUser:
    """The runtime's user interface at P5, P7 and end_episode; the real text user lives in the loop."""

    owns_clock = True

    def __init__(self, info: Mapping[str, Any]) -> None:
        self._info = dict(info)

    def setup(self, regions: Any, *, mask_box_norm: Any = None) -> dict[str, Any]:
        return {"impl": "text_user", **self._info}

    def observe_harness(self, view: Any, frames: Any = ()) -> None:
        return None

    def take_harness_requests(self) -> list:
        return []

    def take_events(self) -> list:
        return []

    def take_view_records(self) -> list:
        return []

    def tick_row(self, state: Any = None) -> dict:
        return {}

    def plot_log(self) -> list:
        return []

    def is_stop(self, message: Any) -> bool:
        return False

    def stop(self, *args: Any, **kwargs: Any) -> None:
        return None

    def effective_config(self) -> dict[str, Any]:
        return {"impl": "text_user", **self._info}


class _TextAgent:
    owns_clock = True

    def stop(self, *args: Any, **kwargs: Any) -> None:
        return None


# =============================================================================================
# The episode
# =============================================================================================


class TextEpisode:
    """One text call on a built calc runtime (``BuiltEpisode`` of ``build_calc_orchestrator(stop_after="B8")``)."""

    def __init__(self, built: Any, task: Any, opts: TextOptions, *, llm: Optional[Callable[..., Any]] = None,
                 decision_llm: Optional[Callable[..., Any]] = None) -> None:
        self.built = built
        self.rt = built.runtime
        self.task = task
        self.opts = opts
        self.cfg = built.cfg
        self.call = self.cfg.call
        self.clock = built.clock
        self.lane = built.lane
        self.inbox = built.inbox
        self.writer = built.writer
        self.budget = built.budget
        self.agent_setup = built.agent_setup
        self.adapter = built.adapter
        self.world_ops = getattr(built.compiler, "world_ops", None)
        if llm is None:
            from tau2.utils.llm_utils import generate_multimodal as llm
        if decision_llm is None:
            from tau2.utils.llm_utils import generate as decision_llm
        self._llm = llm
        self._decision_llm = decision_llm
        self.n_tool_calls = 0
        self.n_agent_turns = 0
        self.n_user_turns = 0
        self._call_seq = 0
        self._item_seq = 0
        self._line_seq = 0
        self.transcript: list[dict[str, Any]] = []
        self.frames_sent = {"agent": 0, "user": 0}
        self.user_side: Optional[UserSide] = None
        self._errors: dict[str, int] = {"agent": 0, "user": 0}
        self._prepare()

    # ------------------------------------------------------------------ setup of the runtime for text
    def _prepare(self) -> None:
        rt = self.rt
        c = self.cfg.calc
        rt._agent_tool_call_cap = None  # text mode: no tool call cap; the runaway safety is the loop's
        rt.label = TEXT_LABEL
        # the never-connected Gemini adapter answers nothing: drop its lane callbacks so no record is orphaned
        self.lane._callbacks = tuple((n, cb) for n, cb in self.lane._callbacks
                                     if n not in ("adapter.deliver_action_result", "sender.notify_completed"))
        if self.opts.agent == "oracle":
            # the oracle calls no model: no pre-authorisation and no settle line, so it never takes one of the
            # ledger's runs (budget.ledger_cap_runs) or holds a reservation
            self.budget.require_episode_preauthorisation = lambda: 0.0
            self.budget.settle = lambda: {"type": "settle", "skipped": "oracle"}
        else:
            # text calls are cents ("text runs [do not] even need to be budgeted"): they book their
            # own ledger beside the voice one, with no run or USD cap; the per-call cap still halts a runaway call
            vp = Path(self.budget.ledger_path)
            self.budget.ledger_path = vp.with_name(vp.stem + "_text" + vp.suffix)
            self.budget._b = _UncappedLedger(self.budget._b)
        info = {"agent": self.opts.agent, "mode": "text"}
        if self.opts.agent == "luna":
            # a world's user composer may tell a text call from a live one (ComputerUseWorld skips spell_names)
            cache = getattr(self.call, "_cache", None)
            if isinstance(cache, dict):
                cache["channel"] = "text"
            self.user_side = world_user_side(self.call)
            info.update(model=self.user_side.model, llm_args=self.user_side.args)
        self.user = _TextUser(info)
        max_steps = int(math.ceil(c.run.horizon_s / c.run.tick_s) + c.run.max_ticks_margin)
        self.orch = SimpleNamespace(
            agent=_TextAgent(), user=self.user, task=self.task, timeout=None, max_steps=max_steps, ticks=[],
            user_state=None, agent_state=None, pending_user_tool_results=None, pending_agent_tool_results=None,
            termination_reason=None, _participants_stopped=False, tick_duration_seconds=float(c.run.tick_s),
            current_user_chunk=None, current_agent_chunk=None)
        rt.attach(self.orch)

    def _k(self) -> int:
        return int(max(0.0, self.clock.now()) / float(self.cfg.calc.run.tick_s))

    def _emit(self, kind: str, **payload: Any) -> None:
        self.rt._emit(kind, self._k(), float(self.clock.now()), **payload)

    def _drain(self) -> None:
        self.rt._drain_all(self._k())

    def _log_prompt(self, row: Mapping[str, Any]) -> None:
        from tau2.domains.calc.runlog import to_jsonable

        self.writer.put("text_prompts.jsonl", dict(to_jsonable(dict(row))), "jsonl")

    # ------------------------------------------------------------------ pre-loop
    def preloop(self) -> None:
        rt = self.rt
        for step in ("P1", "P2", "P3", "P4", "P5"):
            rt.preloop(step)
        rt._phase("P6_skipped", reason="text mode: no Live session and no RTT gate")
        rt.preloop("P7")
        rt.preloop("P8")
        dep = dict(rt._deployment or {})
        dep["settings_label"] = TEXT_LABEL
        dep["text_mode"] = {
            "agent": self.opts.agent,
            "agent_model": self._agent_model() if self.opts.agent == "luna" else None,
            "agent_args": dict(self.opts.agent_args) if self.opts.agent == "luna" else None,
            "user_model": self.user_side.model if self.user_side else None,
            "user_args": dict(self.user_side.args) if self.user_side else None,
            "frames_per_turn": self.opts.frames_per_turn,
            "runaway_tool_calls": self.opts.runaway,
            "tool_call_cap": None,
            "popups": False,
            "pointing": False,
            "turn_note": bool(self.opts.turn_note),  # a condition: off in every text call before
            "agent_note": TEXT_AGENT_NOTE + (" " + TEXT_AGENT_TURN_NOTE if self.opts.turn_note else ""),
            "user_note": TEXT_USER_NOTE,
            "voice_settings_label": self.call.label,
        }
        rt._deployment = dep
        rt._put_json("deployment.json", dep)

    def _agent_model(self) -> str:
        if self.opts.agent_model:
            return self.opts.agent_model
        if self.user_side is not None:
            return self.user_side.model
        return os.environ.get("USER_LLM_MODEL") or _DEFAULT_LUNA

    # ------------------------------------------------------------------ termination
    def _model_failed(self, who: str, error: str) -> None:
        """``max_model_errors`` failed calls in a row of one side's model end the call as an infrastructure fault."""
        self._errors[who] = self._errors.get(who, 0) + 1
        if self._errors[who] >= self.opts.max_model_errors:
            self._emit("fatal", source=f"text_{who}_model", error=error[:2000], errors_in_row=self._errors[who])
            self.rt.calc_termination.note_fatal(f"{who}_model_down: {error[:300]}")


    def _check_end(self) -> bool:
        self._drain()
        t = float(self.clock.now())
        return self.rt.calc_termination.check(t, tick=self._k()) is not None

    def _decide(self, end_reason: str, *, stop: bool = False) -> None:
        from tau2.data_model.simulation import TerminationReason

        term = self.rt.calc_termination
        if term.reason is not None:
            return
        reason = TerminationReason.USER_STOP if stop else TerminationReason.MAX_STEPS
        term._decide(reason, end_reason, float(self.clock.now()), self._k())

    # ------------------------------------------------------------------ one tool call through the lane
    def run_tool(self, name: str, args: Mapping[str, Any], *, source: str) -> tuple[Any, dict[str, Any]]:
        from tau2.orchestrator.action_executor import ActionRecord, Actor
        from tau2.orchestrator.calc_types import TERMINAL_STATES

        self._call_seq += 1
        call_id = f"tx_{self._call_seq:03d}"
        t = float(self.clock.now())
        self.inbox.post(t, "tool_call", {"call_id": call_id, "name": name, "args": dict(args), "class": "action",
                                         "source": source, "text_mode": True}, source="adapter")
        rec = ActionRecord(action_id=call_id, actor=Actor.AGENT, call_id=call_id, name=name, args=dict(args),
                           source=source, t_issued=t)
        snap = self.lane.submit(rec)
        aid = getattr(snap, "action_id", None) or call_id
        terminal = {s.value for s in TERMINAL_STATES}
        end = time.monotonic() + float(self.opts.action_timeout_s)
        cur = snap
        while time.monotonic() < end:
            cur = self.lane.record(aid) or cur
            if _state_name(cur.state) in terminal:
                break
            time.sleep(0.05)
        body = text_tool_reply(cur, world_ops=self.world_ops,
                               failed_body=getattr(self.adapter, "_failed_body", None))
        self.inbox.post(float(self.clock.now()), "tool_result_sent",
                        {"call_id": call_id, "action_id": aid, "status": body.get("status"),
                         "is_error": body.get("status") != "completed", "path": "text"}, source="adapter")
        self.n_tool_calls += 1
        return cur, body

    # ------------------------------------------------------------------ frames
    def _frames_since(self, since_t: Optional[float], n: int) -> list[Any]:
        ring = self.built.ring
        return select_frames(list(ring.frames()), since_t, n)

    def _fresh_frame(self, after_t: float) -> Optional[Any]:
        c = self.cfg.calc
        f = self.built.capturer.capture_now(timeout_s=max(2.0, 2.0 * c.screen.capture_now_timeout_s), after_t=after_t)
        return f if f is not None else self.built.ring.newest()

    def _keep_frame(self, who: str, f: Any) -> Optional[str]:
        data = f.agent_jpeg if who == "agent" else f.user_jpeg
        if data is None:
            return None
        rel = f"frames/text/{who}_{int(f.seq):05d}.jpg"
        self.writer.put(rel, bytes(data), "file")
        self.frames_sent[who] += 1
        return rel

    def _image_parts(self, who: str, frames: Sequence[Any]) -> tuple[list[dict], list[int]]:
        parts, seqs = [], []
        for f in frames:
            data = f.agent_jpeg if who == "agent" else f.user_jpeg
            if data is None:
                continue
            p = _image_part(data, "high")
            p["_label"] = {"frame_seq": int(f.seq), "t_capture": float(f.t_resp)}
            parts.append(p)
            seqs.append(int(f.seq))
            self._keep_frame(who, f)
        if seqs:
            self._emit("text_frames", to=who, seqs=seqs)
        return parts, seqs

    @staticmethod
    def _strip_labels(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for m in messages:
            c = m.get("content")
            if isinstance(c, list):
                c = [{k: v for k, v in p.items() if k not in ("_label", "_rel")} for p in c]
            out.append({**m, "content": c})
        return out

    def _book(self, reply: Any) -> None:
        u = _usage(reply)
        if u:
            try:
                self.budget.record_usage("luna", u)
            except Exception as e:  # noqa: BLE001 - an unpriced usage is logged, never fatal
                logger.error(f"text mode: luna usage not booked: {e!r}")

    # ------------------------------------------------------------------ the oracle
    def run_oracle(self) -> None:
        calls = oracle_calls(self.call.scenario_doc or {})
        self._emit("text_oracle_start", n_calls=len(calls))
        for stage, tool, args in calls:
            if self._check_end():
                return
            rec, body = self.run_tool(tool, args, source="oracle")
            self._emit("text_oracle_call", stage=stage, tool=tool, state=_state_name(rec.state), reply=body)
            self.transcript.append({"who": "oracle", "stage": stage, "tool": tool, "args": args, "reply": body})
            time.sleep(0.5)  # let the screen settle, as an agent reading the result would
        time.sleep(1.0)
        self._drain()
        self._decide("oracle_done", stop=True)

    # ------------------------------------------------------------------ Luna: the user turn
    def _user_turn(self, history: list[dict[str, Any]], frame: Optional[Any]) -> tuple[str, Optional[str]]:
        side = self.user_side
        assert side is not None
        msgs: list[dict[str, Any]] = [{"role": "system", "content": side.system + "\n\n" + TEXT_USER_NOTE}]
        msgs += history
        if not any(m.get("content") for m in history if m["role"] in ("user", "assistant")):
            msgs.append({"role": "system", "content": side.opening_note})
        if all(m["role"] == "system" for m in msgs) and frame is None:
            msgs[-1] = {**msgs[-1], "role": "user"}
        seqs: list[int] = []
        if frame is not None:
            parts, seqs = self._image_parts("user", [frame])
            if parts:
                msgs.append({"role": "user", "content": parts})
        msgs.append({"role": "system", "content": side.reminder})
        t0 = time.perf_counter()
        row: dict[str, Any] = {"who": "user", "turn": self.n_user_turns, "model": side.model, "frame_seqs": seqs,
                               "request": _redact(msgs), "t_request": float(self.clock.now())}
        try:
            reply = self._llm(side.model, self._strip_labels(msgs), None, "text_user",
                              image_labels=[{"frame_seq": s} for s in seqs] or None, **side.args)
        except Exception as e:  # noqa: BLE001 - a failed user line is silence, as the voice user
            row.update(error=f"{type(e).__name__}: {e}", latency_s=time.perf_counter() - t0)
            self._log_prompt(row)
            self._emit("user_plan_reply", outcome="error", error=row["error"])
            self._model_failed("user", row["error"])
            return "", None
        self._errors["user"] = 0
        self._book(reply)
        content = getattr(reply, "content", None) or ""
        row.update(response={"content": content}, usage=_usage(reply), cost=getattr(reply, "cost", None),
                   latency_s=time.perf_counter() - t0)
        self._log_prompt(row)
        self.n_user_turns += 1
        words, token = split_stop(content)
        return words, token

    def _stop_allowed(self, history: list[dict[str, Any]], words: str) -> bool:
        """The world's stop gate: the agent left the user's last lines unanswered, or the decision model finds the
 scenario's stop line has happened (the voice user's prompt, ``STOP_JUDGE``)."""
        side = self.user_side
        if side is None or not side.gate or not side.stop or not side.stop_judge:
            return True
        unanswered = 0
        for m in reversed(history):
            text = m.get("content") if isinstance(m.get("content"), str) else ""
            if m["role"] == "user" and text.strip():  # the agent's line in the user's own (flipped) history
                break
            if m["role"] == "assistant" and text.strip():
                unanswered += 1
        if words:
            unanswered += 1
        record: dict[str, Any] = {"kind": "stop_gate", "unanswered_lines": unanswered, "stop": side.stop}
        if unanswered >= side.gate_unanswered_lines:
            record.update(decision=True, why="agent_unanswered")
        else:
            from tau2.data_model.message import UserMessage

            lines = []
            for m in history:
                text = m.get("content") if isinstance(m.get("content"), str) else ""
                if not text.strip():
                    continue
                lines.append(("user" if m["role"] == "assistant" else "assistant", text))
            if words:
                lines.append(("user", words))
            hist = "\n".join(f"{who}: {text}" for who, text in lines)
            prompt = side.stop_judge.format(stop=side.stop, history=hist)
            try:
                resp = self._decision_llm(model=side.decision_model, messages=[UserMessage(role="user", content=prompt)],
                                          call_name="stop_gate", **side.decision_args)
                self._book(resp)
                answer = (getattr(resp, "content", "") or "").strip()
                record.update(answer=answer, decision=answer.upper().startswith("YES"), why="stop_judged")
            except Exception as e:  # noqa: BLE001 - a failed judge lets the STOP stand, as in the voice user
                record.update(decision=True, why="judge_failed", error=f"{type(e).__name__}: {e}")
        self._emit("user_plan_decision", decision_kind="stop_gate", decision=record["decision"], why=record["why"],
                   unanswered_lines=unanswered, answer=record.get("answer"))
        self._log_prompt({"who": "stop_gate", **record})
        return bool(record["decision"])

    # ------------------------------------------------------------------ Luna: the agent turn
    def _agent_turn(self, agent_msgs: list[dict[str, Any]], tools: list[dict[str, Any]], model: str) -> list[str]:
        """Luna answers until it replies with text and no tool call; returns its texts of this turn."""
        texts: list[str] = []
        while True:
            if self._check_end():
                return texts
            t0 = time.perf_counter()
            row: dict[str, Any] = {"who": "agent", "turn": self.n_agent_turns, "model": model,
                                   "t_request": float(self.clock.now()), "n_messages": len(agent_msgs)}
            try:
                sent = keep_newest_audio(keep_newest_images(agent_msgs, self.opts.max_images), 3)
                row["n_images"] = sum(1 for m in sent if isinstance(m.get("content"), list)
                                      for p in m["content"] if p.get("type") == "image_url")
                reply = self._llm(model, self._strip_labels(sent), tools or None, "text_agent",
                                  **self.opts.agent_args)
            except Exception as e:  # noqa: BLE001 - the agent's model failed: the turn ends with nothing said
                row.update(error=f"{type(e).__name__}: {e}", latency_s=time.perf_counter() - t0)
                self._log_prompt(row)
                self._emit("agent_model_error", error=row["error"])
                self._model_failed("agent", row["error"])
                return texts
            self._errors["agent"] = 0
            self._book(reply)
            content = (getattr(reply, "content", None) or "").strip()
            tcs = list(getattr(reply, "tool_calls", None) or [])
            row.update(response={"content": content, "tool_calls": [{"id": tc.id, "name": tc.name,
                                                                     "arguments": tc.arguments} for tc in tcs]},
                       usage=_usage(reply), cost=getattr(reply, "cost", None), latency_s=time.perf_counter() - t0)
            self._log_prompt(row)
            if content:
                self._item_seq += 1
                item = f"tx_item_{self._item_seq:03d}"
                self._emit("output_transcript", item_id=item, text=content, source="text")
                self._emit("turn_complete", item_id=item, source="text")
                texts.append(content)
                self.transcript.append({"who": "agent", "t": round(float(self.clock.now()), 2), "text": content})
            msg: dict[str, Any] = {"role": "assistant", "content": content or None}
            if tcs:
                msg["tool_calls"] = [{"id": tc.id, "type": "function",
                                      "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)}}
                                     for tc in tcs]
            agent_msgs.append(msg)
            if not tcs:
                return texts
            t_last = float(self.clock.now())
            clip_parts: list[dict[str, Any]] = []
            for tc in tcs:
                if self.opts.runaway is not None and self.n_tool_calls >= self.opts.runaway:
                    self._decide("runaway_tool_calls")
                    body = {"status": "failed", "action": tc.name, "reason": "call_ended",
                            "detail": "The call has ended. Nothing was changed."}
                elif self._check_end():
                    body = {"status": "failed", "action": tc.name, "reason": "call_ended",
                            "detail": "The call has ended. Nothing was changed."}
                elif not self.agent_setup.is_allowed(tc.name) or self.agent_setup.route(tc.name) != "action":
                    body = self.agent_setup.unknown_tool_error(tc.name)
                else:
                    tap = self._clip_tap(tc.name)
                    if tap is not None:
                        tap.clip_begin()
                    rec, body = self.run_tool(tc.name, tc.arguments or {}, source="luna")
                    if getattr(rec, "t_completed", None) is not None:
                        t_last = max(t_last, float(rec.t_completed))
                    if tap is not None:
                        clip_parts.extend(self._clip_parts(tap, tc.name))
                self.transcript.append({"who": "agent_tool", "t": round(float(self.clock.now()), 2),
                                        "tool": tc.name, "args": tc.arguments, "reply": body})
                agent_msgs.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(body)})
            if self.rt.calc_termination.reason is not None:
                return texts
            frame = self._fresh_frame(t_last)
            if frame is not None:
                parts, _ = self._image_parts("agent", [frame])
                if parts or clip_parts:
                    agent_msgs.append({"role": "user", "content": parts + clip_parts})
            elif clip_parts:
                agent_msgs.append({"role": "user", "content": clip_parts})
            self._last_agent_frame_t = float(frame.t_resp) if frame is not None else self._last_agent_frame_t

    # ------------------------------------------------------------------ desktop sound clips (text mode)
    def _clip_cfg(self) -> Mapping[str, Any]:
        try:
            spec = self.call.desktop_audio_spec()
        except Exception:  # noqa: BLE001
            return {}
        cfg = dict(spec.text_clip or {})
        if self.opts.audio_clip is not None:
            cfg["enabled"] = bool(self.opts.audio_clip)
        return cfg if cfg.get("enabled") else {}

    def _clip_tap(self, tool: str) -> Any:
        """The desktop sound tap when ``tool`` is one whose result is followed by a clip (text_clip.tools), else None."""
        cfg = self._clip_cfg()
        da = getattr(self.rt, "desktop_audio", None)
        if not cfg or da is None or tool not in (cfg.get("tools") or []):
            return None
        return da.tap

    def _clip_parts(self, tap: Any, tool: str) -> list[dict[str, Any]]:
        """Wait for the clip's length, then the VM's sound since the tool began, as one audio part (a WAV). Receipt
 only: the clip, no description of it. The clip is kept in the record under audio/text_clips/."""
        secs = float(self._clip_cfg().get("seconds", 6.0))
        time.sleep(secs)
        pcm = tap.clip_end()
        if not pcm:
            return []
        wav = wav_bytes(pcm)
        self._clip_seq = getattr(self, "_clip_seq", 0) + 1
        rel = f"audio/text_clips/clip_{self._clip_seq:03d}_{tool}.wav"
        self.writer.put(rel, wav, "file")
        self._emit("text_audio_clip", tool=tool, rel=rel, seconds=round(len(pcm) / 32000.0, 2))
        return [{"type": "input_audio", "input_audio": {"data": base64.b64encode(wav).decode("ascii"), "format": "wav"},
                 "_rel": rel}]

    def run_luna(self) -> None:
        side = self.user_side
        assert side is not None
        model = self._agent_model()
        tools_src = agent_tools_for_text(self.call.tools.agent, self.agent_setup.is_allowed, self.agent_setup.route)
        from tau2.worlds import to_openai_chat

        tools = list(to_openai_chat(tools_src))
        system = self.call.agent_prompt().rstrip() + "\n\n" + TEXT_AGENT_NOTE
        if self.opts.turn_note:
            system += " " + TEXT_AGENT_TURN_NOTE
        agent_msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
        user_hist: list[dict[str, Any]] = []  # the user's own view: her lines as assistant, the agent's as user
        self._last_agent_frame_t: Optional[float] = None
        self._emit("text_call_start", agent_model=model, user_model=side.model,
                   agent_tools=[t["function"]["name"] for t in tools])
        while not self._check_end():
            # the user's turn, with the newest frame
            frame = self.built.ring.newest() or self._fresh_frame(float(self.clock.now()))
            words, token = self._user_turn(user_hist, frame)
            if token is not None and self._stop_allowed(user_hist, words):
                if words:
                    self._user_line(words, user_hist)
                self.transcript.append({"who": "user_stop", "t": round(float(self.clock.now()), 2), "token": token})
                self._emit("user_plan_stop", why="user_stop", token=token)
                term = self.rt.calc_termination
                term.note_stop(float(self.clock.now()), self._k())
                self._decide("user_stop", stop=True)
                return
            new_parts: list[dict[str, Any]] = []
            if words:
                self._user_line(words, user_hist)
                new_parts.append({"type": "text", "text": words})
            else:
                self._emit("user_plan_reply", outcome="silence")
                self.transcript.append({"who": "user_silent", "t": round(float(self.clock.now()), 2)})
            if self._check_end():
                return
            # the agent's turn: the user's words (if any) and the newest frames since its last turn
            frames = self._frames_since(self._last_agent_frame_t, self.opts.frames_per_turn)
            if not frames:
                fresh = self._fresh_frame(float(self.clock.now()))
                frames = [fresh] if fresh is not None else []
            parts, _ = self._image_parts("agent", frames)
            if frames:
                self._last_agent_frame_t = float(max(f.t_resp for f in frames))
            agent_msgs.append({"role": "user", "content": new_parts + parts})
            texts = self._agent_turn(agent_msgs, tools, model)
            self.n_agent_turns += 1
            said = " ".join(texts).strip()
            if said:  # an agent turn with no words leaves the user's history as it was
                user_hist.append({"role": "user", "content": said})

    def _user_line(self, words: str, user_hist: list[dict[str, Any]]) -> None:
        self._line_seq += 1
        self._emit("user_line", line_id=f"tx_line_{self._line_seq:03d}", text=words, spoken_text=words,
                   source="text", cut=False)
        user_hist.append({"role": "assistant", "content": words})
        self.transcript.append({"who": "user", "t": round(float(self.clock.now()), 2), "text": words})

    # ------------------------------------------------------------------ the whole call
    def run(self) -> dict[str, Any]:
        """PRE-LOOP, the loop, POST-LOOP and FINALIZE. Returns a summary (never raises after the build)."""
        from tau2.domains.calc.errors import CalcPreloopError

        rt = self.rt
        stage = "P1"
        try:
            self.preloop()
        except CalcPreloopError as e:
            rep = rt.abort(e.stage, e)
            return {"ok": False, "status": rep.status, "stage": rep.stage, "error": rep.error,
                    "calc_dir": str(rt.calc_dir)}
        except BaseException as e:  # noqa: BLE001
            rep = rt.abort(stage, e)
            return {"ok": False, "status": rep.status, "stage": rep.stage, "error": rep.error,
                    "calc_dir": str(rt.calc_dir)}
        try:
            if self.opts.agent == "oracle":
                self.run_oracle()
            else:
                self.run_luna()
            if rt.calc_termination.reason is None:
                self._check_end()
        except BaseException as e:  # noqa: BLE001 - a loop failure is recorded; post-loop still runs
            rt.on_loop_failure(e, tick=self._k())
        info = rt.end_episode()
        info["text_mode"] = {"agent": self.opts.agent, "tool_calls": self.n_tool_calls,
                             "agent_turns": self.n_agent_turns, "user_turns": self.n_user_turns,
                             "frames_sent": dict(self.frames_sent)}
        from tau2.domains.calc.register import build_outcome

        sim = SimpleNamespace(info={"calc": info}, reward_info=None, trial=0)
        outcome = build_outcome(sim, self.task, calc=info)
        outcome["text_mode"] = info["text_mode"]
        self.writer.put("text_transcript.json", json.dumps(self.transcript, indent=1, default=str).encode(), "file")
        meta = rt.finalize_record(outcome)
        return {"ok": info.get("status") in ("complete", "capped"), "status": info.get("status"),
                "end_reason": info.get("end_reason"), "calc_dir": str(rt.calc_dir),
                "spend_by_kind": info.get("spend_by_kind"), "tool_calls": self.n_tool_calls,
                "agent_turns": self.n_agent_turns, "user_turns": self.n_user_turns,
                "frames_sent": dict(self.frames_sent), "run_meta_status": (meta or {}).get("status")}


# =============================================================================================
# Entry
# =============================================================================================


def run_text_episode(opts: TextOptions, *, llm: Optional[Callable[..., Any]] = None,
                     decision_llm: Optional[Callable[..., Any]] = None) -> dict[str, Any]:
    """Open the call, build B1 to B8, run the text call and finalize the record. Returns the summary."""
    from tau2.desktop.call import activate_call, open_call
    from tau2.domains.calc.environment import task_id_for_seed
    from tau2.domains.calc.envfile import load_calc_env
    from tau2.domains.calc.errors import CalcPreloopError
    from tau2.runner.build_calc import build_calc_orchestrator

    load_calc_env()
    scenario = opts.scenario or open_call(opts.world).desktop_value("pilot_scenario")
    call = open_call(opts.world, scenario, list(opts.settings))
    activate_call(call)
    if not call.audio_visual:
        raise ValueError("text mode composes the audio-visual prompts: audio_visual must be on")
    record = Path(opts.record_dir) if opts.record_dir is not None else text_record_dir(call, opts.name)
    if record.exists() and any(record.iterdir()):
        raise FileExistsError(f"the record {record} exists already: pick another name")
    record.mkdir(parents=True, exist_ok=True)
    task_id = task_id_for_seed(call.seed, call)
    # only this call's task (expanding every scenario's task would read every scenario's files)
    from tau2.domains.calc.environment import expand_task, get_sidecar, load_base_task

    task = expand_task(load_base_task(call), call.seed, get_sidecar(call.seed, call=call), call)
    if task.id != task_id:
        raise ValueError(f"the expanded task {task.id} is not the call's task {task_id}")
    calc_set = list(opts.calc_set)
    config = SimpleNamespace(
        calc_options={"world": str(call.root), "scenario": call.scenario, "settings": list(call.overrides),
                      "calc_cohort": opts.cohort, "calc_set": calc_set},
        seed=int(opts.trial_seed), save_to=str(record), timeout=None, max_errors=10, audio_native_config=None)
    sim_id = str(uuid.uuid4())
    try:
        built = build_calc_orchestrator(config, task, seed=int(opts.trial_seed), simulation_id=sim_id,
                                        save_dir=record, stop_after="B8")
    except CalcPreloopError as e:
        return {"ok": False, "status": e.status, "stage": e.stage, "error": e.detail, "record": str(record)}
    ep = TextEpisode(built, task, opts, llm=llm, decision_llm=decision_llm)
    out = ep.run()
    out["record"] = str(record)
    return out


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="One text call of a desktop-VM world (no voice).")
    ap.add_argument("--world", required=True)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--save-to", required=True, dest="name")
    ap.add_argument("--agent", choices=AGENT_KINDS, default="luna")
    ap.add_argument("--set", dest="settings", action="append", default=None, metavar="NAME=VALUE")
    ap.add_argument("--calc-set", action="append", default=None, metavar="KEY=VALUE")
    ap.add_argument("--calc-cohort", default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--agent-model", default=None)
    ap.add_argument("--agent-reasoning", default="low")
    ap.add_argument("--record-dir", default=None)
    ap.add_argument("--audio-clip", choices=("on", "off"), default=None,
                    help="play tools' results carry a clip of the VM's sound (default: desktop.desktop_audio.text_clip)")
    ap.add_argument("--turn-note", dest="turn_note", action="store_true", default=True,
                    help="kept so older commands still work: the turn rule line is on by default")
    ap.add_argument("--no-turn-note", dest="turn_note", action="store_false",
                    help="leave the turn rule line out of the agent's prompt (the older condition of text calls)")
    return ap.parse_args(argv)


def options_from_args(a: argparse.Namespace) -> TextOptions:
    opts = TextOptions(world=a.world, scenario=a.scenario, name=a.name, agent=a.agent,
                       settings=list(a.settings) if a.settings else ["zoom=false"], calc_set=list(a.calc_set or []),
                       cohort=a.calc_cohort, trial_seed=int(a.seed), agent_model=a.agent_model,
                       record_dir=Path(a.record_dir) if a.record_dir else None, turn_note=bool(a.turn_note),
                       audio_clip=None if a.audio_clip is None else a.audio_clip == "on")
    opts.agent_args["reasoning_effort"] = a.agent_reasoning
    return opts


def main(argv: Optional[Sequence[str]] = None) -> int:
    out = run_text_episode(options_from_args(_parse_args(argv)))
    print(json.dumps(out, indent=1, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
