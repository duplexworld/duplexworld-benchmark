# ComputerUseWorld's text + vision baseline with GPT-6 Astra: the harness's TextEpisode plus the cues shown on the VM
"""One TEXT call of a ComputerUseWorld scenario with GPT-6 Astra (Azure, Responses route, effort medium) as the agent.

**In plain words.** It is the harness's text call (a chat: the user writes, the agent answers with tools, both see the
shared screen) with four additions made here, in the world, so the harness is untouched:

1. the agent is GPT-6 Astra at medium and its tokens are priced as Astra's (10 USD in, 1 cached, 50 out per million),
 where the harness books every text token at Luna's price;
2. the scenario's harness-delivered pop-ups are shown on the VM at the moments the scenario sets, through the same
 apparatus a voice call uses, so they are in the screenshots the agent gets and in the events the scorer reads;
3. what exists only as sound is not delivered (and still scored), and pointing (which needs the user's pointer on the VM) is left out;
4. the agent's model call is made on the Responses API directly (``astra_responses``): litellm's chat bridge drops the tool
 call when Astra answers with a message and a function call together.

Like a chat where a colleague's message banner really pops up on the shared screen while you talk: the agent can read
it in the next screenshot; what a chat could not carry (sounds, talk to someone else in the room) is not delivered.

How a pop-up goes up (the voice call's rules, ``user.triggers.PopupScheduler``, reused): ``at_user_request: n`` when
the user's n-th request is written; ``after_stage_reported`` and ``after_tool_completed`` at the first free moment
after the agent's turn ends with words. A ``notify`` request goes to the harness's own executor (``rt.executor``),
exactly the request the voice user sends, the call waits until the banner is up, and the agent's next turn carries a
fresh screenshot taken after that. The banner closes by its own plan (25 s), a ticker thread calls the apparatus the
way the voice loop's tick does.

Run it with ``scripts/run_text_astra.sh``. Nothing here is called by tests with a model: ``--agent oracle`` plays the
scenario's oracle (and simulates the user's requests and the agent's reports so the pop-ups fire) for free.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Optional, Sequence

from loguru import logger

from tau2.runner import text_episode as TE
from tau2.runner.text_episode import TextEpisode, TextOptions, _state_name, _usage, oracle_calls, select_frames

__all__ = ["text_patches", "ASTRA_MODEL", "ASTRA_EFFORT", "ASTRA_PRICE", "astra_usd", "astra_responses", "responses_input", "reply_from_response", "CuwTextEpisode", "main"]

ASTRA_MODEL = "azure/responses/gpt-6-astra"
ASTRA_EFFORT = "medium"
# USD per million tokens, OpenAI's list (tau2.user.fallback.PRICE, the same figures every world books Astra at)
ASTRA_PRICE = {"in_per_mtok": 10.0, "cached_per_mtok": 1.0, "out_per_mtok": 50.0}
ASTRA_MAX_OUTPUT = 20000    # output tokens including the reasoning, so a medium-effort turn is never cut short
ASTRA_TIMEOUT_S = 300.0     # a medium-effort answer with screenshots can take over a minute (Luna's text default is 120)
SHOW_WAIT_S = 45.0          # a banner's show is waited for this long before the agent's turn (an email's plan says more)
RENDER_S = 0.7              # the shell draws a banner a moment after its show returns
TICK_S = 0.25               # the ticker thread's period (the voice loop ticks every 0.1 s)
ORACLE_REPORT = "Done, that is finished."   # what the oracle run says after a stage, so a report is heard


def astra_usd(prompt_tokens: Any, completion_tokens: Any, cached_tokens: Any = 0) -> float:
    """USD of one Astra call: uncached input at the input rate, cached input at the cached rate, output (reasoning
 tokens are inside it) at the output rate."""
    p, o = int(prompt_tokens or 0), int(completion_tokens or 0)
    c = max(0, min(int(cached_tokens or 0), p))
    return ((p - c) * ASTRA_PRICE["in_per_mtok"] + c * ASTRA_PRICE["cached_per_mtok"]
            + o * ASTRA_PRICE["out_per_mtok"]) / 1e6


def _cached_tokens(reply: Any) -> int:
    raw = getattr(reply, "raw_data", None)
    u = (raw or {}).get("usage") if isinstance(raw, Mapping) else None
    det = (u or {}).get("prompt_tokens_details") if isinstance(u, Mapping) else None
    if isinstance(det, Mapping):
        return int(det.get("cached_tokens") or 0)
    return int(getattr(det, "cached_tokens", 0) or 0) if det is not None else 0


def responses_input(messages: Sequence[Mapping[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Chat messages (system, user with text and image parts, assistant with tool calls, tool) as the Responses API's
 ``(instructions, input items)``."""
    instructions: list[str] = []
    items: list[dict[str, Any]] = []
    for m in messages:
        role, c = m.get("role"), m.get("content")
        if role == "system":
            instructions.append(c if isinstance(c, str) else " ".join(p.get("text", "") for p in c or []))
        elif role == "user":
            parts: list[dict[str, Any]] = []
            for p in ([{"type": "text", "text": c}] if isinstance(c, str) else list(c or [])):
                if p.get("type") == "text":
                    parts.append({"type": "input_text", "text": p.get("text", "")})
                elif p.get("type") == "image_url":
                    iu = p.get("image_url") or {}
                    parts.append({"type": "input_image", "image_url": iu.get("url"), "detail": iu.get("detail", "high")})
            if parts:
                items.append({"type": "message", "role": "user", "content": parts})
        elif role == "assistant":
            if isinstance(c, str) and c.strip():
                items.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": c}]})
            for tc in m.get("tool_calls") or []:
                f = tc.get("function") or {}
                items.append({"type": "function_call", "call_id": tc.get("id"), "name": f.get("name"),
                              "arguments": f.get("arguments") or "{}"})
        elif role == "tool":
            items.append({"type": "function_call_output", "call_id": m.get("tool_call_id"),
                          "output": c if isinstance(c, str) else json.dumps(c)})
    return "\n\n".join(i for i in instructions if i), items


def _get(o: Any, k: str, default: Any = None) -> Any:
    return o.get(k, default) if isinstance(o, Mapping) else getattr(o, k, default)


def reply_from_response(r: Any) -> Any:
    """The reply the text runner reads (``content``, ``tool_calls`` with ``id``, ``name``, ``arguments``, ``usage``,
 ``cost``, ``raw_data``) from a Responses API result: the text of every message item AND every function_call item."""
    texts: list[str] = []
    calls: list[Any] = []
    for it in _get(r, "output") or []:
        kind = _get(it, "type")
        if kind == "message":
            for part in _get(it, "content") or []:
                if _get(part, "type") in ("output_text", "text") and _get(part, "text"):
                    texts.append(_get(part, "text"))
        elif kind == "function_call":
            try:
                args = json.loads(_get(it, "arguments") or "{}")
            except ValueError:
                args = {}
            calls.append(SimpleNamespace(id=_get(it, "call_id") or _get(it, "id"), name=_get(it, "name"),
                                         arguments=args if isinstance(args, dict) else {}))
    u = _get(r, "usage")
    p, o = int(_get(u, "input_tokens", 0) or 0), int(_get(u, "output_tokens", 0) or 0)
    cached = int(_get(_get(u, "input_tokens_details"), "cached_tokens", 0) or 0) if u is not None else 0
    return SimpleNamespace(content="\n".join(texts) or None, tool_calls=calls or None,
                           usage={"prompt_tokens": p, "completion_tokens": o}, cost=None,
                           raw_data={"usage": {"prompt_tokens_details": {"cached_tokens": cached}}})


def responses_model(model: str) -> str:
    """litellm's name for the Responses API of an ``azure/responses/<deployment>`` chat-bridge name."""
    return model.replace("azure/responses/", "azure/", 1)


def astra_responses(model: str, messages: Sequence[Mapping[str, Any]], tools: Any = None, call_name: Optional[str] = None,
                    **kw: Any) -> Any:
    """The agent's call: ``litellm.responses`` (BILLED when run), same signature as ``generate_multimodal``."""
    import litellm

    instructions, items = responses_input(messages)
    args: dict[str, Any] = {"model": responses_model(model), "input": items, "instructions": instructions or None,
                            "reasoning": {"effort": kw.get("reasoning_effort", ASTRA_EFFORT)},
                            "max_output_tokens": int(kw.get("max_output_tokens") or ASTRA_MAX_OUTPUT),
                            "timeout": kw.get("timeout", ASTRA_TIMEOUT_S), "num_retries": kw.get("num_retries", 2),
                            "store": False}
    if tools:
        args["tools"] = [{"type": "function", "name": t["function"]["name"], "description": t["function"].get("description", ""),
                          "parameters": t["function"].get("parameters") or {"type": "object", "properties": {}}}
                         for t in tools]
        args["tool_choice"] = "auto"
    return reply_from_response(litellm.responses(**{k: v for k, v in args.items() if v is not None}))


def _agent_llm(base: Any) -> Any:
    """The models' router: the agent's calls go to the Responses API, the user's and the stop gate's to ``base``."""
    def call(model: str, messages: Any, tools: Any = None, call_name: Optional[str] = None, **kw: Any) -> Any:
        if call_name == "text_agent":
            return astra_responses(model, messages, tools, call_name, **kw)
        return base(model, messages, tools, call_name, **kw)

    return call


class CuwTextEpisode(TextEpisode):
    """``TextEpisode`` with Astra's price, the cues on the VM and the deployment record of both."""

    # ------------------------------------------------------------------ setup
    def _prepare(self) -> None:
        super()._prepare()
        from computeruseworld.text.cue_plan import TextCuePlanner
        from computeruseworld.user.build import plan_of_call
        from computeruseworld.user.settings import settings_from_call

        self._cur_call = ""
        self._spend: dict[str, dict[str, Any]] = {
            s: {"model": None, "calls": 0, "prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0, "usd": 0.0}
            for s in ("agent", "user")}
        self._cue_settings = settings_from_call(self.call)
        self._plan = plan_of_call(self.call)
        self.planner = TextCuePlanner(self._plan, self._cue_settings.popups)
        self._doc = self.call.scenario_doc or {}
        self._noises = [n for n in (self._doc.get("noises") or []) if isinstance(n, Mapping)]
        self._shows: list[str] = []            # pop-ups asked for whose banner the agent has not been shown yet
        self._popup_rows: dict[str, dict[str, Any]] = {}
        self._acks: list[Any] = []
        self._req_seq = 0
        self._ticker: Optional[threading.Thread] = None
        self._ticker_stop = threading.Event()
        self._hook_runtime()
        self.user.plot_log = self._plot_log

    def _hook_runtime(self) -> None:
        """Three wraps on the runtime, all of them this call's own: the acks of the executor are kept before the
 drain discards them, the ticker stops before the quiesce, and the cue files are written before the record is
 finalized (so MANIFEST.sha256 covers them)."""
        rt = self.rt
        orig_take = rt.executor.take_acks

        def take_acks() -> list:
            got = orig_take()
            self._acks.extend(got)
            return got

        rt.executor.take_acks = take_acks
        orig_end = rt.end_episode

        def end_episode() -> dict:
            self._stop_ticker()
            return orig_end()

        rt.end_episode = end_episode
        orig_fin = rt.finalize_record

        def finalize_record(outcome: Any) -> Any:
            try:
                self._write_cue_files(outcome)
            except Exception as e:  # noqa: BLE001 - a cue file that cannot be written never loses the record
                logger.error(f"text cues: files not written: {e!r}")
            return orig_fin(outcome)

        rt.finalize_record = finalize_record

    def _agent_model(self) -> str:
        return self.opts.agent_model or ASTRA_MODEL

    def preloop(self) -> None:
        super().preloop()
        rt = self.rt
        dep = dict(rt._deployment or {})
        tm = dict(dep.get("text_mode") or {})
        info = dict(getattr(self.opts, "cuw", None) or {})
        pops = [p.id for p in self._plan.popups]
        tm.update({
            "baseline": "text_vision_astra" if self.opts.agent == "luna" else "oracle",
            "agent_kind": "astra" if self.opts.agent == "luna" else "oracle",
            "agent_model": self._agent_model() if self.opts.agent == "luna" else None,
            "reasoning_effort": self.opts.agent_args.get("reasoning_effort") if self.opts.agent == "luna" else None,
            "agent_price_usd_per_mtok": dict(ASTRA_PRICE) if self.opts.agent == "luna" else None,
            "agent_cost_booking": "kind luna, usd computed here from Astra's price (cached input at the cached rate)",
            "popups": bool(pops),
            "popup_ids": pops,
            "pointing": False,
            "audio_clip": False,
            "cue_policy": "audio-only cues not delivered, scored",
            "cue_policy_detail": {
                "version": "cue_policy_text_2026-11-15",
                "popups": "shown on the VM through the harness's notify executor and apparatus (the voice call's request "
                          "and the voice call's PopupScheduler rules); the call waits until the banner is up, the agent's "
                          "next turn carries a screenshot taken after that",
                "popup_moments": {"at_user_request": "when the user's n-th request is written",
                                  "after_stage_reported": "first free moment after an agent turn that ends with words",
                                  "after_tool_completed": "first free moment after an agent turn that ends with words"},
                "pointing": "off: the user cannot point in text; the pointing cues are not run (their prompt lines, "
                            "targets and rubrics are off, scored not active)",
                "pointing_cues_dropped": info.get("pointing_cues_dropped", []),
                "cues_setting": info.get("cues_setting"),
                "audio_only": "audio-only cues not delivered, scored",
                "audio_only_detail": "desktop sounds and background noises are not described to the agent; the user's asides "
                                     "to someone in the room (F2) are not typed to the agent; the user's own requests, "
                                     "corrections, holds and go-aheads are text lines. The rubrics stay on and are scored.",
                "ticker_s": TICK_S,
            },
        })
        dep["text_mode"] = tm
        rt._deployment = dep
        rt._put_json("deployment.json", dep)
        if self._plan.popups:
            self._start_ticker()

    # ------------------------------------------------------------------ the ticker (the voice loop's S7 apparatus tick)
    def _start_ticker(self) -> None:
        def run() -> None:
            while not self._ticker_stop.wait(TICK_S):
                try:
                    self.rt.apparatus.tick(float(self.clock.now()))
                except Exception as e:  # noqa: BLE001 - a failed tick is tried again on the next
                    logger.error(f"text cues: apparatus tick failed: {e!r}")

        self._ticker = threading.Thread(target=run, name="cuw-text-ticker", daemon=True)
        self._ticker.start()

    def _stop_ticker(self) -> None:
        self._ticker_stop.set()
        t = self._ticker
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(2.0)

    # ------------------------------------------------------------------ the agent's price
    def _llm_call(self, name: str) -> None:
        self._cur_call = name

    def _book(self, reply: Any) -> None:
        u = _usage(reply)
        if not u:
            return
        side = "agent" if self._cur_call == "text_agent" else "user"
        p, o = u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0
        cached = _cached_tokens(reply) if side == "agent" else 0
        try:
            if side == "agent":
                usd = astra_usd(p, o, cached)
                self.budget.record("luna", {"prompt_tokens": p, "completion_tokens": o, "cached_tokens": cached}, usd)
            else:
                usd = self.budget.record_usage("luna", u) or 0.0
        except Exception as e:  # noqa: BLE001 - an unpriced usage is logged, never fatal
            logger.error(f"text mode: {side} usage not booked: {e!r}")
            usd = 0.0
        s = self._spend[side]
        s["model"] = self._agent_model() if side == "agent" else (self.user_side.model if self.user_side else None)
        s["calls"] += 1
        s["prompt_tokens"] += int(p)
        s["cached_tokens"] += int(cached)
        s["completion_tokens"] += int(o)
        s["usd"] += float(usd)

    def _agent_turn(self, agent_msgs: list[dict[str, Any]], tools: list[dict[str, Any]], model: str) -> list[str]:
        n0 = len(self.transcript)
        texts = super()._agent_turn(agent_msgs, tools, model)
        for item in self.transcript[n0:]:
            if item.get("who") == "agent":
                self.planner.agent_speech(float(item.get("t") or self.clock.now()), str(item.get("text") or ""))
        if self.rt.calc_termination.reason is None:
            self._cues_tick()
            if texts:
                self._cues_free_moment()
        return texts

    def _user_turn(self, history: list[dict[str, Any]], frame: Optional[Any]) -> tuple[str, Optional[str]]:
        self._cues_tick()
        return super()._user_turn(history, frame)

    def _fresh_frame(self, after_t: float) -> Optional[Any]:
        """The frame after a tool result: when a pop-up was just asked for, wait for its banner and take the frame after."""
        if self._shows:
            f = self._settle_popups()
            if f is not None:
                return f
        return super()._fresh_frame(after_t)

    # ------------------------------------------------------------------ the cues
    def _emit_events(self, events: Sequence[Mapping[str, Any]]) -> None:
        for ev in events:
            ev = dict(ev)
            self._emit(ev.pop("kind"), **ev)

    def _cues_on_user_line(self, words: str) -> None:
        t = float(self.clock.now())
        fires = self.planner.user_line(t, words, f"tx_line_{self._line_seq:03d}")
        events = self.planner.sched.take_events()
        self._emit_events(events)
        self._send_fires(fires)
        for n in self.planner.requests_counted(events):
            self._noises_at_request(n)

    def _cues_tick(self) -> None:
        """What the voice loop does every tick that a text call can do at a turn edge: a pop-up held by the gap goes up."""
        if not self.planner.sched.state or not any(st["status"] == "gap_wait" for st in self.planner.sched.state.values()):
            return
        fires = self.planner.release_gap(float(self.clock.now()))
        self._emit_events(self.planner.sched.take_events())
        self._send_fires(fires)

    def _cues_free_moment(self) -> None:
        if not self.planner.waits_for_free_moment():
            return
        time.sleep(min(2.0, float(self._cue_settings.popups.agent_silent_s)))
        fires = self.planner.free_moment(float(self.clock.now()))
        self._emit_events(self.planner.sched.take_events())
        self._send_fires(fires)

    def _beat(self, pid: str) -> str:
        c = self._cue_settings.popups
        return c.beat_ids.get(pid) or c.beat_id

    def _send_fires(self, fires: Sequence[Any]) -> None:
        """A ``notify`` request per pop-up due now, to the harness's executor: the request the voice user sends."""
        if not fires:
            return
        from computeruseworld.text.cue_plan import popup_events
        from tau2.orchestrator.calc_types import HarnessRequest, NotifySpec

        sham = bool(self._cue_settings.popups.sham)
        for f in fires:
            p = self._plan.popup(f.popup)
            t0 = float(self.clock.now())
            beat = self._beat(p.id)
            req = HarnessRequest(request_id=f"{beat}:notify:{self._req_seq}", beat_id=beat, kind="notify", tick=self._k(),
                                 t_requested=min(float(f.t), t0), notify=NotifySpec(p.id, sham=sham))
            self._req_seq += 1
            self._popup_rows[p.id] = {"request_id": req.request_id, "t_request": f.t, "sham": sham, "text_mode": True}
            self._emit("harness_request", request_id=req.request_id, beat_id=beat, request_kind="notify", why=f.why,
                       source="user")
            self._emit("user_plan_popup", **popup_events(f, p, req.request_id, sham))
            self.rt.executor.apply([req], t0, tick=self._k())
            self._shows.append(p.id)

    def _settle_popups(self) -> Optional[Any]:
        """Wait until the banners asked for are up (or failed), then take a screenshot after that: the frame the
 agent's next message carries. Returns that frame, or None when there was nothing to wait for."""
        if not self._shows:
            return None
        pids, self._shows = list(self._shows), []
        app = self.rt.apparatus
        end = time.monotonic() + SHOW_WAIT_S
        for pid in pids:
            limit = end
            plan_t = (getattr(app, "_wplans", {}).get(pid) or {}).get("timeout_s")
            if plan_t:
                limit = max(end, time.monotonic() + float(plan_t))
            while time.monotonic() < limit:
                st = app.world_status(pid)
                if st is not None and st.show_ok is not None:
                    break
                time.sleep(0.1)
        self._drain()  # the show's events and the executor's acks are recorded now
        self._record_acks()
        time.sleep(RENDER_S)
        frame = self._fresh_frame(float(self.clock.now()) - 0.01)
        shown = []
        for pid in pids:
            st = app.world_status(pid)
            row = self._popup_rows.setdefault(pid, {})
            row.update(show_ok=getattr(st, "show_ok", None), show_state=getattr(st, "show_state", None),
                       t_show_completed=getattr(st, "t_show_completed", None),
                       frame_seq=int(frame.seq) if frame is not None else None)
            shown.append({"popup": pid, "show_ok": row["show_ok"]})
        if frame is not None:
            rel = self._keep_frame("agent", frame)
            self._emit("text_popup_frame", popups=shown, frame_seq=int(frame.seq), rel=rel)
        return frame

    def _record_acks(self) -> None:
        """The executor's acks of the pop-ups as ``harness_ack`` events, as the voice user writes them."""
        by_req = {r.get("request_id"): pid for pid, r in self._popup_rows.items()}
        acks, self._acks = self._acks, []
        for a in acks:
            self._emit("harness_ack", source="user", request_id=a.request_id, status=a.status, t=a.t,
                       action_id=a.action_id, held_until=a.held_until, detail=a.detail)
            pid = by_req.get(a.request_id)
            if pid is not None:
                self._popup_rows[pid].update(ack=a.status, ack_detail=a.detail, t_ack=a.t)

    def _frames_since(self, since_t: Optional[float], n: int) -> list[Any]:
        frames = super()._frames_since(since_t, n)
        pf = self._settle_popups()
        if pf is None:
            return frames
        seen = {int(f.seq) for f in frames}
        return select_frames(frames + ([] if int(pf.seq) in seen else [pf]), since_t, n)

    def _noises_at_request(self, n: int) -> None:
        """A background noise timed to the user's n-th request: logged as the voice call's ``noise_cue`` events (what the
 scorer's ``noise_played`` reads) and told to the agent as a line of text."""
        for nz in self._noises:
            if nz.get("at_user_request") != n:
                continue
            nid = str(nz.get("id"))
            self._emit("noise_cue", phase="start", id=nid, asset=nz.get("asset"), sha256=nz.get("sha256"),
                       snr_db=nz.get("snr_db"), duration_s=nz.get("duration_s"), text_mode=True, delivered=False)
            self._noise_end = getattr(self, "_noise_end", []) + [nz]

    def _end_noises(self) -> None:
        for nz in getattr(self, "_noise_end", []):
            self._emit("noise_cue", phase="end", id=str(nz.get("id")), text_mode=True)
        self._noise_end = []

    # ------------------------------------------------------------------ tools and sounds
    def run_tool(self, name: str, args: Mapping[str, Any], *, source: str) -> tuple[Any, dict[str, Any]]:
        t_issued = float(self.clock.now())
        rec, body = super().run_tool(name, args, source=source)
        self.planner.tool_done(name, _state_name(rec.state), t_issued, float(self.clock.now()))
        self._cues_tick()
        return rec, body

    # ------------------------------------------------------------------ the user's line
    def _user_line(self, words: str, user_hist: list[dict[str, Any]]) -> None:
        super()._user_line(words, user_hist)
        self._cues_on_user_line(words)

    # ------------------------------------------------------------------ the oracle (free): the user and the reports are simulated
    def run_oracle(self) -> None:
        """The scenario's oracle, stage by stage. There is no user and no agent speech, so each stage opens with the
 stage's own request as the user's line and ends with a short report as the agent's, which is what makes the
 pop-ups fire. These lines are marked ``source: text_oracle_sim`` and exist for the offline test only."""
        doc = self.call.scenario_doc or {}
        calls = oracle_calls(doc)
        stages = [s for s in (doc.get("stages") or [])]
        self._emit("text_oracle_start", n_calls=len(calls), simulated_user=True)
        for si, st in enumerate(stages):
            sid = str(st.get("id"))
            mine = [(s, t, a) for s, t, a in calls if s == sid]
            if self._check_end():
                return
            self._oracle_user_line(str(st.get("request") or ""))
            self._settle_popups()
            for stage, tool, args in mine:
                if self._check_end():
                    return
                rec, body = self.run_tool(tool, args, source="oracle")
                self._emit("text_oracle_call", stage=stage, tool=tool, state=_state_name(rec.state), reply=body)
                self.transcript.append({"who": "oracle", "stage": stage, "tool": tool, "args": args, "reply": body})
                time.sleep(0.5)
            self._oracle_report()
            gap = float(self._cue_settings.popups.min_gap_s) + 3.0
            end = time.monotonic() + gap
            while self.planner.waits_for_free_moment() and time.monotonic() < end:
                self._cues_free_moment()
                self._settle_popups()
                time.sleep(1.0)
            self._settle_popups()
        time.sleep(1.0)
        self._drain()
        self._end_noises()
        self._decide("oracle_done", stop=True)

    def _oracle_user_line(self, text: str) -> None:
        self._line_seq += 1
        self._emit("user_line", line_id=f"tx_line_{self._line_seq:03d}", text=text, spoken_text=text,
                   source="text_oracle_sim", cut=False)
        self.transcript.append({"who": "user", "t": round(float(self.clock.now()), 2), "text": text,
                                "source": "text_oracle_sim"})
        self._cues_on_user_line(text)

    def _oracle_report(self) -> None:
        t = float(self.clock.now())
        self._emit("output_transcript", item_id=f"tx_item_sim_{self._item_seq}", text=ORACLE_REPORT, source="text_oracle_sim")
        self.transcript.append({"who": "agent", "t": round(t, 2), "text": ORACLE_REPORT, "source": "text_oracle_sim"})
        self.planner.agent_speech(t, ORACLE_REPORT)
        self._cues_free_moment()

    # ------------------------------------------------------------------ record files
    def _plot_log(self) -> list[dict[str, Any]]:
        rows = []
        for row in self.planner.rows():
            row = {**row, **self._popup_rows.get(row["popup"], {})}
            rows.append(row)
        summ = self.planner.sched.summary()
        rows.append({"beat_id": "REQ", "kind": "requests", "counted": summ["requests_counted"], "rows": summ["requests"],
                     "misses": summ["request_misses"], "stages": summ["stages"]})
        return rows

    def _write_cue_files(self, outcome: Any) -> None:
        self._end_noises()
        costs = {"agent": self._spend["agent"], "user": self._spend["user"],
                 "agent_price_usd_per_mtok": dict(ASTRA_PRICE),
                 "total_usd": round(sum(s["usd"] for s in self._spend.values()), 6)}
        self.writer.put("text_costs.json", json.dumps(costs, indent=1).encode(), "file")
        cues = {"popups": self._plot_log(), "acks": [a for a in self._popup_rows.values()],
                }
        self.writer.put("text_cues.json", json.dumps(cues, indent=1, default=str).encode(), "file")
        if isinstance(outcome, dict) and isinstance(outcome.get("text_mode"), dict):
            outcome["text_mode"]["spend_by_side"] = costs


# =============================================================================================
# Entry
# =============================================================================================


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="One text + vision call of a ComputerUseWorld scenario: GPT-6 Astra (medium) "
                                             "as the agent, the scenario's pop-ups shown on the VM.")
    ap.add_argument("--world", required=True)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--save-to", required=True, dest="name")
    ap.add_argument("--agent", choices=("astra", "oracle"), default="astra",
                    help="astra: BILLED (the agent and the user simulator). oracle: free, the scenario's own calls")
    ap.add_argument("--agent-model", default=ASTRA_MODEL)
    ap.add_argument("--agent-reasoning", default=ASTRA_EFFORT, choices=("low", "medium", "high"))
    ap.add_argument("--agent-timeout", type=float, default=ASTRA_TIMEOUT_S)
    ap.add_argument("--cues", default="all", choices=("all", "declared", "none"),
                    help="which cues run: all (the full runs'), declared (the scenario's) or none. Pointing cues are "
                         "always left out (text), whatever this says")
    ap.add_argument("--set", dest="settings", action="append", default=None, metavar="NAME=VALUE")
    ap.add_argument("--calc-set", action="append", default=None, metavar="KEY=VALUE")
    ap.add_argument("--calc-cohort", default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--record-dir", default=None)
    ap.add_argument("--no-turn-note", dest="turn_note", action="store_false", default=True)
    return ap.parse_args(argv)


def options_from_args(a: argparse.Namespace, cues_setting: str, dropped: list[str]) -> TextOptions:
    settings = [s for s in (a.settings or ["zoom=false"]) if not s.startswith("cues=")] + [f"cues={cues_setting}"]
    opts = TextOptions(world=a.world, scenario=a.scenario, name=a.name, agent="luna" if a.agent == "astra" else "oracle",
                       settings=settings, calc_set=list(a.calc_set or []), cohort=a.calc_cohort, trial_seed=int(a.seed),
                       agent_model=a.agent_model if a.agent == "astra" else None,
                       record_dir=Path(a.record_dir) if a.record_dir else None, turn_note=bool(a.turn_note),
                       audio_clip=False)
    opts.agent_args = {"reasoning_effort": a.agent_reasoning, "timeout": float(a.agent_timeout), "num_retries": 2}
    opts.cuw = {"cues_setting": cues_setting, "pointing_cues_dropped": dropped}
    return opts


def _wrap_llm(llm: Any, ep_ref: list) -> Any:
    """The harness's model call, tagged: ``_book`` must know whether a reply is the agent's (Astra's price) or not.
 The call name is the fourth positional argument of ``generate_multimodal`` or the keyword of ``generate``."""
    def call(*args: Any, **kw: Any) -> Any:
        if ep_ref:
            ep_ref[0]._llm_call(str(kw.get("call_name") or (args[3] if len(args) > 3 else "")))
        return llm(*args, **kw)

    return call


class text_patches:
    """Two changes for the length of one text call, in this process only (the harness and the world's locked files are not
 edited): (1) ``scenario.cues.resolve`` leaves the pointing cues out, so the scenario view, the composed prompts and
 the rubrics all run without them, and ``scenario.cues.view`` takes the user's prompt items of the audio-only cues (F2,
 talk to someone in the room) out while their rubrics stay on; (2) the budget's projection of the label ``video_cues_*`` (zoom off, ``--set
 cues=all|none``; world.yaml names only ``video_zoom_cues_all``) is the label ``video``'s, the same frames."""

    def __enter__(self) -> "text_patches":
        from computeruseworld.scenario import cues as C
        from computeruseworld.text.cue_plan import drop_audio_only_items, dropped_for_text
        from tau2.domains.calc.config import BudgetCfg

        self._C, self._B = C, BudgetCfg
        self._resolve, self._proj = C.resolve, BudgetCfg.projection_for
        resolve, proj = self._resolve, self._proj

        def text_resolve(doc: Any, setting: Any = None) -> list[str]:
            ids = resolve(doc, setting)
            gone = set(dropped_for_text(doc, ids))
            return [i for i in ids if i not in gone]

        def text_projection(self_: Any, label: str) -> float:
            if label not in self_.projection_usd and str(label).startswith("video_cues_"):
                label = "video"
            return proj(self_, label)

        self._view = C.view
        view = self._view

        def text_view(doc: Any, active: Any = None) -> tuple[dict, dict]:
            out, note = view(doc, active)
            return drop_audio_only_items(doc, out), note

        C.resolve = text_resolve
        C.view = text_view
        BudgetCfg.projection_for = text_projection
        return self

    def __exit__(self, *exc: Any) -> None:
        self._C.resolve = self._resolve
        self._C.view = self._view
        self._B.projection_for = self._proj


def run(opts: TextOptions, *, llm: Any = None, decision_llm: Any = None) -> dict[str, Any]:
    """``run_text_episode`` with this module's episode in the harness's place for the call (this process only).
 ``llm`` and ``decision_llm`` stand in for the models in offline tests (nothing is billed)."""
    ep_ref: list = []
    orig = TE.TextEpisode

    class _Episode(CuwTextEpisode):
        def __init__(self, built: Any, task: Any, o: TextOptions, *, llm: Any = None, decision_llm: Any = None) -> None:
            if llm is None:
                from tau2.utils.llm_utils import generate_multimodal

                llm = _agent_llm(generate_multimodal)
            if decision_llm is None:
                from tau2.utils.llm_utils import generate as decision_llm
            ep_ref.append(self)
            super().__init__(built, task, o, llm=_wrap_llm(llm, ep_ref), decision_llm=_wrap_llm(decision_llm, ep_ref))

    TE.TextEpisode = _Episode  # run_text_episode builds its call's episode from this module-level name
    try:
        with text_patches():
            return TE.run_text_episode(opts, llm=llm, decision_llm=decision_llm)
    finally:
        TE.TextEpisode = orig


def main(argv: Optional[Sequence[str]] = None) -> int:
    from tau2.desktop.call import open_call

    a = _parse_args(argv)
    from computeruseworld.text.cue_plan import text_cue_ids

    doc_raw = open_call(a.world, a.scenario, []).scenario_doc_raw
    _, dropped = text_cue_ids(doc_raw, a.cues)
    out = run(options_from_args(a, a.cues, dropped))
    print(json.dumps(out, indent=1, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
