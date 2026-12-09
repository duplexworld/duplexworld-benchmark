# Pedestrian world's text mode: a turn-based screening call, no audio; the agent gets each turn's glasses frame with the HUD as an image, the same tools, the same user simulator in text and the same scoring
"""``TextEpisode`` plays one call turn by turn, with no voices.

In plain words: the same walk, the same city and the same user, but as a chat with pictures. Each time the agent is
asked, it gets what the user said since its last turn, the newest glasses frame (with the HUD) and short notes of what
happened (a card on the glasses; no street sound: the baseline gets only the user's words and the pictures,
so a sound-only cue is not delivered and is still scored), and answers with words, tool calls or nothing.
The city moves on between turns by the time the words would take to say, and while the walker walks the agent is
asked again when he stops (at a corner, a barrier, when told) or every ``WALK_TICK_S`` of walking. Like screening a
driving instructor by text messages and dashcam photos before the real drive: it shows whether the task can be done
with good guidance, apart from the timing of a live voice call (CUW's text screening, the same idea).

The agent model is GPT-6 Astra on Azure (``azure/responses/gpt-6-astra``, effort medium; no text agent was configured
in this world before). Offline, ``ScriptedText`` stands in (the perfect guide of ``standins.py``), nothing billed.
The record is the voice call's (``transcript.jsonl``, ``events.jsonl``, ``tool_calls.jsonl``, ``sent.jsonl``,
``track.jsonl``, ``ops.jsonl``, frames), so the same scorer and page read it; ``outcome.json`` says ``mode: text``.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import re
import time
import traceback
from typing import Any, Optional

from pedestrianworld.call.episode import TICK_HZ, Episode, stop_now

WORDS_PER_S = 2.6          # a spoken line's length in call time (the call clock moves by it)
THINK_S = 1.0              # each agent turn takes this much call time besides its words
WALK_TICK_S = 4.0          # while the walker walks with nobody speaking, the agent is asked again after this long (20 m at 5 m/s)
HISTORY_TURNS = 24         # the agent's context keeps the system text and at least this many latest messages
HISTORY_MAX = 48           # and at most this many: cut back to HISTORY_TURNS in one go, so the cached prefix holds
AGENT_PRICE = (10.0, 50.0) # USD per 1M tokens in, out: GPT-6 Astra (tau2.user.fallback.PRICE, OpenAI's list)
QUIET_STEP_S = 30.0        # (walk_poll_s 0) the city moves on in steps of at most this while nobody speaks
NUDGE_S = 12.0             # and after this long with no words while the walker stands, the user checks in (the silence rule)
NUDGE_AGAIN_S = 30.0       # then at most once per this long (review F9)
PUSH_CORNER_M = 16.0       # (--nav-push) within this of a corner's junction counts as at the corner (a kerb is 10 to 15 m from it)
PUSH_OFF_M = 10.0          # and this far from the route line as off the route
AGENT_CACHED_PRICE = 1.0   # USD per 1M cached input tokens, the same list


class SimClock:
    """The call's clock in text mode: the city's own ticks since the warm-up (the city moves only between turns)."""

    def __init__(self, city: Any, warm: int) -> None:
        self.city, self.warm = city, warm

    def now(self) -> float:
        return (self.city.tick - self.warm) / TICK_HZ

    async def sleep(self, s: float) -> None:
        await asyncio.sleep(0)


class _Quiet:
    """The voice and session stand-ins of a text call: nothing is spoken or streamed."""

    speaking = False
    play_end = 0.0
    track = None
    prices: dict = {}
    spend_tag = "text agent"

    def start_mic(self) -> None:
        pass

    def hint(self, text: str) -> None:
        pass

    def play(self, pcm: Any) -> None:
        pass

    async def close(self) -> None:
        pass

    async def send_tool_responses(self, responses: list) -> float:
        return 0.0


class AstraAgent:
    """The text agent: one Responses call per turn, its tool calls run and answered until it speaks (or says nothing)."""

    def __init__(self, model: str = "azure/responses/gpt-6-astra", effort: str = "medium", timeout_s: float = 90.0) -> None:
        self.model, self.effort, self.timeout = model, effort, timeout_s
        self.usd = 0.0
        self.name = model

    def complete(self, messages: list, tools: list) -> dict:
        # the Responses API itself: litellm.completion on "azure/responses/..." dropped Astra's function_call
        # whenever the same reply also had a message (a live probe: raw output ['message', 'function_call'], completion
        # tool_calls=None), so a call that announced an action lost the action. Both parts are read here.
        import litellm

        r = litellm.responses(model=_responses_model(self.model), input=to_responses_input(messages), tools=to_responses_tools(tools),
                              reasoning={"effort": self.effort}, max_output_tokens=4000, timeout=self.timeout)
        return read_responses(r, self)


def _responses_model(model: str) -> str:
    """``azure/responses/gpt-6-astra`` (the litellm completion route's name) is ``azure/gpt-6-astra`` on the Responses API."""
    return model.replace("/responses/", "/", 1)


def to_responses_tools(tools: list) -> list:
    """Chat-completions tool schemas to Responses function tools."""
    out = []
    for t in tools or []:
        f = t.get("function", t)
        out.append({"type": "function", "name": f["name"], "description": f.get("description", ""), "parameters": f.get("parameters") or {"type": "object", "properties": {}}})
    return out


def to_responses_input(messages: list) -> list:
    """The chat history (system, user with text and image parts, assistant with tool_calls, tool results) as Responses input items."""
    items: list = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": str(m.get("content") or "")})
            continue
        content = m.get("content")
        if role == "assistant":
            if content:
                items.append({"role": "assistant", "content": content if isinstance(content, str) else
                              " ".join(p.get("text", "") for p in content if isinstance(p, dict))})
            for tc in m.get("tool_calls") or []:
                f = tc["function"]
                items.append({"type": "function_call", "call_id": tc["id"], "name": f["name"], "arguments": f.get("arguments") or "{}"})
            continue
        if isinstance(content, list):
            parts = []
            for p in content:
                if p.get("type") == "text":
                    parts.append({"type": "input_text", "text": p["text"]})
                elif p.get("type") == "image_url":
                    iu = p["image_url"]
                    parts.append({"type": "input_image", "image_url": iu["url"] if isinstance(iu, dict) else iu,
                                  "detail": (iu.get("detail") if isinstance(iu, dict) else None) or "auto"})
            items.append({"role": role, "content": parts})
        else:
            items.append({"role": role, "content": str(content or "")})
    return items


def read_responses(r: Any, agent: Any) -> dict:
    """Every message text and every function_call of a Responses reply, and its cost booked on ``agent.usd``."""
    texts, calls = [], []
    for o in getattr(r, "output", None) or []:
        typ = getattr(o, "type", None)
        if typ == "message":
            for c in getattr(o, "content", None) or []:
                t = getattr(c, "text", None)
                if t:
                    texts.append(t)
        elif typ == "function_call":
            try:
                args = json.loads(getattr(o, "arguments", None) or "{}")
            except ValueError:
                args = {}
            calls.append({"id": getattr(o, "call_id", None) or getattr(o, "id", None), "name": o.name, "args": args if isinstance(args, dict) else {}})
    u = getattr(r, "usage", None)
    p_in = int(getattr(u, "input_tokens", 0) or 0) if u else 0
    det = getattr(u, "input_tokens_details", None) if u else None
    cached = int((det.get("cached_tokens") if isinstance(det, dict) else getattr(det, "cached_tokens", 0)) or 0) if det is not None else 0
    cached = max(0, min(cached, p_in))
    out_t = int(getattr(u, "output_tokens", 0) or 0) if u else 0
    usd = ((p_in - cached) * AGENT_PRICE[0] + cached * AGENT_CACHED_PRICE + out_t * AGENT_PRICE[1]) / 1e6 if u else 0.0
    agent.usd += usd
    return {"text": "\n".join(texts), "calls": calls, "usd": usd, "usage": {"in": p_in, "cached": cached, "out": out_t} if u else None}


class ScriptedText:
    """Offline: the perfect guide of ``standins.py`` as a text agent (nothing billed). Each turn: its answer to the user's
 newest line, its own move from the privileged view, the result turns after its tool calls."""

    def __init__(self, guide: Any) -> None:
        self.g = guide
        self.usd = 0.0
        self.name = "offline stand-in (%s, text)" % getattr(guide, "kind", "perfect")   # 
        self._pending: list = []
        self.n = 0

    def complete(self, messages: list, tools: list) -> dict:
        last = messages[-1]
        steps: list = []
        if last.get("role") == "tool":
            results = []
            for m in reversed(messages):
                if m.get("role") != "tool":
                    break
                results.append({"name": m.get("name"), "result": json.loads(m.get("content") or "{}")})
            steps = self.g.on_results(list(reversed(results)))
        else:
            heard = getattr(self.g, "_heard", "")
            steps = self.g.on_user(heard) if heard else []
            self.g._heard = ""
            if not steps or steps == [("say", "We're on our way. I'll tell you when to turn.")]:
                # with no polls the stand-in also drives when it is asked something
                self.g.busy_until, self.g.said_t = 0.0, None
                steps = self.g.drive(self.g.h.now()) or steps
        text, calls = [], []
        for kind, val in steps:
            if kind == "say":
                text.append(val)
            elif kind == "tools":
                for name, args in val:
                    self.n += 1
                    calls.append({"id": f"tx_{self.n}", "name": name, "args": args})
        return {"text": " ".join(text), "calls": calls, "usd": 0.0}


class TextEpisode(Episode):
    """See the module doc."""

    def __init__(self, *, agent: Any, agent_system: str, agent_tools: list, vision: bool = True, nav_push: bool = False,
                 walk_poll_s: float = WALK_TICK_S, **kw: Any) -> None:
        q = _Quiet()
        super().__init__(session=q, voice=q, mic=q, **kw)
        self.agent, self.agent_system = agent, agent_system
        self.vision = vision          # False: text only, no picture ever reaches the agent
        self.nav_push = nav_push
        self.walk_poll_s = float(walk_poll_s)   # 0: no polls while walking (the agent speaks when spoken to)
        from tau2.worlds import to_openai_chat

        self.agent_tools = to_openai_chat(agent_tools)
        self.msgs: list = []                  # the agent's conversation (user-side text, its own turns, tool turns)
        self.inbox: list = []                 # what the agent has not yet been shown: the user's lines and notes
        self.last_ask_t = 0.0

    # ---- the city moves on by call time
    async def _advance(self, seconds: float, stop_on_walk_end: bool = False) -> bool:
        end = self.now() + max(0.0, seconds)
        while self.now() < end - 1e-6 and self.end_reason is None:
            if self.now() >= self.max_call_s:
                self._end("max_call_s", f"the {self.max_call_s:.0f} s call cap")
                return False
            n = max(1, min(24, int(round((end - self.now()) * TICK_HZ))))
            r = await asyncio.to_thread(self.city.run, n)
            for row in r.get("rows") or []:
                tk = row[0]
                self.w_track({"tick": tk, "t": round((tk - self.warm) / TICK_HZ, 4), "x": row[1], "z": row[2], "heading": row[3],
                              "crowd": row[4], "state": row[5], **({"calm": row[6]} if len(row) > 6 and row[6] else {})})
            notes = self.walker.update(r, self.now())
            ended = False
            for n_ in notes:
                self.event("walker_" + n_[0], text=n_[1], **(n_[2] if len(n_) > 2 else {}))
                if n_[0] == "walk_end":
                    self.on_walk_end(n_[1], n_[2] if len(n_) > 2 else {})   # (the note, the walk-on rule, the user's line)
                    ended = True
            self._check_stops(self.now())
            await self._cues(self.now())
            pushed = self._nav_check() if self.nav_push else False
            if stop_on_walk_end and (ended or pushed):
                return True
        return False

    def _nav_check(self) -> bool:
        """(behind ``--nav-push``, off by default) A phone-style navigation notice to the agent when the
 walker starts or stops walking, reaches a corner, or goes more than ``PUSH_OFF_M`` off the route: facts only
 (what happened, the way he walks in street terms, the metres to go and their change), never an instruction.
 It is added to the agent's inbox, and while he walks it gives the agent its turn at once."""
        w = self.walker.where or {}
        if not w:
            return False
        x, z = float(w["x"]), float(w["z"])
        corner, d = self.tools.corners.nearest(x, z)
        st = {"walking": bool(self.walker.walking), "corner": corner if d <= PUSH_CORNER_M else None, "off": False}
        r = self.tools.route
        if r and len(r.get("pts") or []) >= 2:
            from pedestrianworld.call.tools import _dense

            st["off"] = min(math.dist((x, z), tuple(q)) for q in _dense(r["pts"])) > PUSH_OFF_M
        prev = getattr(self, "_nav_state", None)
        self._nav_state = st
        if prev is None or r is None:
            return False
        what = []
        if st["walking"] and not prev["walking"]:
            what.append("the user started walking")
        if prev["walking"] and not st["walking"]:
            what.append("the user stopped")
        if st["corner"] and st["corner"] != prev["corner"]:
            what.append(f"the user is at the corner of {st['corner']}")
        if st["off"] and not prev["off"]:
            what.append(f"the user is more than {PUSH_OFF_M:.0f} m off the route")
        if not what:
            return False
        turn_now = any(not w_.endswith("started walking") for w_ in what)   # (a start is told, but gives no turn of its own)
        keep = (self.tools._last_to_go, self.tools._last_to_go_to)
        nav = self.tools.get_navigation()   # (read only for the notice: the agent's own "since last check" is kept)
        self.tools._last_to_go, self.tools._last_to_go_to = keep
        rt = nav.get("route") or {}
        facts = [s_ for s_ in [nav.get("moving"), f"{rt.get('left_m')} m to go to {rt.get('to')}" if rt.get("left_m") is not None else None,
                               f"{rt.get('off_route_m')} m off the route" if rt.get("off_route_m") else None] if s_]
        text = "(Glasses navigation update: " + "; ".join(what) + ". " + "; ".join(facts) + ".)"
        self.inbox.append(text)
        self.event("nav_push", text=text, what=what)
        return turn_now

    async def _picture(self) -> bytes:
        r = await asyncio.to_thread(self.city.picture, int(self.cfg.get("jpeg_quality") or 95))
        t = self.now()
        k = self.frames_sent
        clean = r["jpeg"]
        self.last_frame_clean = clean
        (self.rec / "frames_clean" / f"{k:05d}.jpg").write_bytes(clean)
        w = self.walker.where or {}
        st = self.hud_state(t, float(w.get("x", 0)), float(w.get("z", 0)), float(w.get("heading", 0)), r.get("camera") or {})
        jpeg, drawn = await asyncio.to_thread(self.hud.draw, clean, st)
        (self.rec / "frames" / f"{k:05d}.jpg").write_bytes(jpeg)
        self.frames_sent += 1
        self.w_sent({"t": round(t, 3), "t_frame": round(t, 4), "tick": r.get("tick"), "kind": "frame", "file": f"frames/{k:05d}.jpg",
                     "clean": f"frames_clean/{k:05d}.jpg", "x": w.get("x"), "z": w.get("z"), "heading": w.get("heading"),
                     "camera": r.get("camera"), "hud": drawn, "cards": [c["id"] for c in st["cards"]], "route": (self.tools.route or {}).get("to"),
                     "via": "text turn"})
        return jpeg

    # ---- cues: the agent gets only what a text-and-camera
    # chat product gets: the user's own words and the pictures. A street sound (a passer-by's speech) exists only as sound, so it
    # is NOT delivered and is still scored (was a "(Heard in the street...)" note to the agent, to).
    CUE_POLICY = "audio-only cues not delivered, scored"

    # ---- one agent turn
    async def _agent_turn(self) -> str:
        jpeg = await self._picture()   # (kept for the record and the page in both modes)
        parts = [{"type": "text", "text": "\n".join(self.inbox) if self.inbox else "(no new words from the user)"}]
        if self.vision:
            parts += [{"type": "text", "text": "(the newest picture from the user's glasses, with what the glasses show drawn on it)"},
                      {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(), "detail": "high"}}]
        elif not getattr(self, "_told_no_pictures", False):
            # (text only) said once: this chat has no pictures
            self._told_no_pictures = True
            parts.insert(0, {"type": "text", "text": "(This chat carries no pictures from the glasses: you get the user's words and your tools' replies only.)"})
        self.inbox = []
        # only the newest picture stays in the context: older ones become a note
        for m in self.msgs:
            if m.get("role") == "user" and isinstance(m.get("content"), list):
                m["content"] = [p for p in m["content"] if p.get("type") == "text"] + [{"type": "text", "text": "(a picture was here)"}]
        self.msgs.append({"role": "user", "content": parts})
        said = []
        for _round in range(6):
            # the history is cut in chunks, not slid one message a turn: the prompt's prefix stays the same
            # for many turns, so the provider's prompt cache holds (the model still sees at least HISTORY_TURNS messages)
            start = getattr(self, "_hist_start", 0)
            if len(self.msgs) - start > HISTORY_MAX:
                start = len(self.msgs) - HISTORY_TURNS
                while start < len(self.msgs) - 1 and self.msgs[start].get("role") == "tool":
                    start += 1
                self._hist_start = start
            ctx = [{"role": "system", "content": self.agent_system}] + self.msgs[start:]
            while len(ctx) > 1 and ctx[1].get("role") == "tool":
                ctx.pop(1)
            t0 = time.time()
            try:
                r = await asyncio.to_thread(self.agent.complete, ctx, self.agent_tools)
            except Exception as e:  # noqa: BLE001 - the agent's provider failed: our side ends the call
                self.event("agent_error", error=f"{type(e).__name__}: {str(e)[:400]}")
                self._end("agent_service_error", f"{type(e).__name__}", fatal=True)
                return ""
            self.usd_agent += float(r.get("usd") or 0.0)
            if r.get("usd") and self.spend is not None:
                self.spend.add("text agent " + self.agent.name, float(r["usd"]))
                if self.stop_usd and self.spend.total > self.stop_usd:
                    self._end("spend_stop", f"void: our spend stop at {self.stop_usd} USD ({self.spend.total:.2f} USD)")
            self.event("agent_turn", latency_s=round(time.time() - t0, 2), usage=r.get("usage"), calls=len(r.get("calls") or []))
            text = (r.get("text") or "").strip()
            calls = r.get("calls") or []
            if text and self.walker.walking and stop_now(text):
                # (review F10) "Stop here." stops the walker as it is said, before the words' time passes
                self.walker.stop()
                self.last_move_t = self.now()
                self.event("user_move", move="stop", args={}, ok=True, text="You stopped.", reflex="stop_now")
            msg: dict = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in calls]
            self.msgs.append(msg)
            if text:
                said.append(text)
            if not calls:
                break
            from types import SimpleNamespace

            await self._tool_calls(SimpleNamespace(t=self.now(), calls=calls))
            for c in calls:
                row = next((x for x in reversed(self._tool_rows) if x["id"] == c["id"]), None)
                self.msgs.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": json.dumps(row["result"] if row else {})})
            if self.end_reason is not None:
                break
        text = " ".join(said).strip()
        if text:
            await self._advance(THINK_S)
            t0 = self.now()
            dur = len(text.split()) / WORDS_PER_S
            # ("walk another eight metres, then stop" was acted on 9 s of speaking later, 16 m past the
            #  door) the user hears the turn at once, as in a chat; its speaking time passes after the user's answer
            #  (``_owed_s``, in ``run``), so a distance or a turn is acted on from where it was meant
            self.agent_t0, self.agent_text = t0, text
            self._turn_t0 = t0
            self.session.play_end = t0 + dur
            self._agent_turn_end(t0 + dur)
            self.moves_allowed_after = t0
            self._owed_s = min(dur, 3.0)   # at most 3 s of speaking time is charged as walking blind
            self._last_words_t = t0 + dur
        else:
            await self._advance(THINK_S)
        self.last_ask_t = self.now()
        return text

    # ---- the user, in text
    async def _user_turn(self, replied: bool) -> None:
        now = self.now()
        notes = list(self.user_notes)
        self.user_notes.clear()
        for n_ in notes:
            self.user.note(n_)
        reply = replied
        if not reply and not notes and self.plot.due({"t": now, "agent_text": "", "reply": False, "opening_t": self.opening_t}) is None:
            return
        view = {"t": now, "agent_text": self.last_agent_turn if reply else "", "reply": reply, "opening_t": self.opening_t,
                "agent_t": getattr(self, "_turn_t0", None) if reply else None, "silence": None, "still_say": None, "errands": self.errands_line(), "frame_jpeg": self.last_frame_clean if not self.fake else None}
        self.reply_owed = False
        d = await asyncio.to_thread(self.user.decide, view)
        await self._act(d, now)

    async def _act(self, d: Any, t_decided: float, follow: bool = False) -> None:
        await super()._act(d, t_decided, follow)
        line = d.say   # after the episode's rules: a line they drop is never heard
        if line:
            # the agent reads it in its next turn; the call clock moves by its length
            self.inbox.append(f"User: {line}")
            self._last_words_t = self.now()
            if self.assistant is not None:
                self.assistant._heard = line
            await self._advance(len(line.split()) / WORDS_PER_S)   # the user's line takes its time

    # (Episode._act speaks through self.voice.say: the quiet stand-in returns at once; the line's length is added here)
    async def run(self) -> dict:
        t_wall0 = time.time()
        self._tool_rows: list = []
        orig_w_tools = self.w_tools

        def keep_tools(row: dict) -> None:
            self._tool_rows.append(row)
            orig_w_tools(row)

        self.w_tools = keep_tools
        self.w_tools.close = orig_w_tools.close  # type: ignore[attr-defined]
        try:
            # the agent opens, as in the voice call (its greeting is the opening's text)
            greet = self.opening.text if self.opening.enabled else "Hi! How can I help you today?"
            self.msgs.append({"role": "assistant", "content": greet})
            self.agent_t0, self.agent_text = 0.0, greet
            await self._advance(len(greet.split()) / WORDS_PER_S)
            self._agent_turn_end(self.now())
            self.gate.heard_agent()
            while self.end_reason is None:
                # the user's turn (a reply to the agent, a plot line, a note about the walk)
                said_before = len([1 for _ in self.user.history])
                await self._user_turn(replied=self.reply_owed)
                owed, self._owed_s = getattr(self, "_owed_s", 0.0), 0.0
                if owed > 0:
                    await self._advance(owed)   # (the agent's words take their time after the user's answer)
                if self.goodbye_t is not None:
                    await self._agent_turn()
                    self._end("user_done", "the user's goodbye")
                    break
                spoke = len(self.user.history) > said_before or bool(self.inbox)
                if self.walk_poll_s <= 0:
                    spoke = bool(self.inbox)   # the user's own notes are not words to the agent
                if self.walk_poll_s > 0:
                    # while the walker walks and nobody speaks, the city moves on until he stops or walk_poll_s passes
                    if self.walker.walking and not spoke:
                        await self._advance(self.walk_poll_s, stop_on_walk_end=True)
                    elif not spoke and not self.walker.walking and not self.user_notes:
                        await self._advance(2.0)
                elif not spoke:
                    # (walk_poll_s 0) as in a live voice call: the agent gets a turn only when the user speaks
                    # or, with --nav-push, a navigation notice comes; the city moves on until then
                    if self.walker.walking:
                        got = await self._advance(QUIET_STEP_S, stop_on_walk_end=True)
                    else:
                        got = False
                        await self._advance(2.0)
                        last = max(getattr(self, "_last_words_t", 0.0), self.opening_t or 0.0)
                        gap = NUDGE_S if not getattr(self, "nudges_said", 0) else NUDGE_AGAIN_S
                        if self.now() - last >= gap and self.stage_k is not None and not self.user_notes:
                            # the shared silence rule's check-in (12 s), said by the user
                            st = self.task.stages[self.stage_k]
                            self.nudges_said = getattr(self, "nudges_said", 0) + 1
                            self.plot.push(f"nudge_{self.nudges_said}", self.check_in_line(st) or "Hello? Are you still there?", t=self.now())   # asks the way when never told a move
                            self._last_words_t = self.now()
                    if self.end_reason is not None:
                        break
                    if not self.inbox:
                        continue   # (a walk end: the user's line comes first, in the next user turn, then the agent's turn)
                if self.end_reason is not None:
                    break
                await self._agent_turn()
        except Exception as e:  # noqa: BLE001 - our side failed: the call is VOID
            self._end("harness_error", f"{type(e).__name__}: {e}", fatal=True)
            self.event("harness_error", error=traceback.format_exc()[-3000:])
        return self._finish(time.time() - t_wall0)


async def _say_text(self_voice: Any, line: str, **kw: Any) -> Optional[float]:
    return None


def _quiet_say_patch() -> None:
    async def say(self: Any, text: str, *a: Any, **kw: Any) -> Optional[float]:
        return None

    _Quiet.say = say  # type: ignore[attr-defined]


_quiet_say_patch()
