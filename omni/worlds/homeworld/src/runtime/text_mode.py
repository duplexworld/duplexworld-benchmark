# new HomeWorld's TEXT + VISION mode (turn based, no audio): a text agent (GPT-6 Astra) gets the user's lines as text, the glasses frame as an image, the same tools, and the same scorer reads the same record
"""HomeWorld over text and pictures instead of the Live wire.

In plain words: the same house, the same user, the same devices and the same checker, but the call is a chat with
pictures. The user's lines are written (the same simulator and prompts, no voice), and each time the agent is asked it
gets what the user wrote and the newest glasses picture (the card or the
pointing hand drawn on it, as in the voice call). The agent answers with words and tool calls. Like screening a driving
instructor by text messages and dashcam photos before the real drive: it shows whether the task can be done by looking
and acting, apart from the timing of a live voice call.

One line to say out loud: "The same smart-home test, as a text chat with pictures, so any model that reads and sees can sit it."

How it fits (nothing under harness/ is touched, and ``HomeEpisode`` is reused unchanged): ``TextSession`` stands in
for ``HomeLiveSession`` (same events: ``TextChunk``, ``ToolCallBatch``, ``TurnComplete``), ``TextVoice`` for the user's
microphone (a line "takes" its words / ``WORDS_PER_S`` of call time, then arrives as text), and ``TextClock`` is a call
clock that STOPS while the agent's model thinks (the model's latency is not call time; ``THINK_S`` of call time is
charged per turn instead), so the walk, the 1 fps glasses frames, the cue clock and the user's turn rules all run
exactly as in a voice call. The record is the voice call's (``transcript.jsonl`` with call-clock times,
``tool_calls.jsonl``, ``events.jsonl``, ``sent.jsonl``, ``world_events.jsonl``, stage snapshots, ``outcome.json``), so
``scripts/rescore.py`` and the page builders read it unchanged; ``outcome.json`` and ``setup.json`` carry ``text_mode``.

Cue policy (``TEXT_CUE_POLICY``, written to the record): change_of_mind is the user's line (text works);
notify_useful / notify_distractor are cards drawn on the glasses frame, delivered as images (every frame that showed a
NEW card or pointer since the agent's last turn is attached, so a card that came and went between two turns is not
lost); user_points is the pointing hand in the frame plus the user's line. A new card and the pointer each start an agent
turn at once whose input is only the current frame (the agent may stay silent). Anything that exists only as sound (room noise:
doorbell, knock, TV news, housemate lines; the speaker's music) is NOT delivered and is still scored: the agent gets what a
text-and-camera chat product would get. Turn taking behaviour (barge-in, backchannels, interruptions) does not exist in text.

Offline, ``StandInBrain`` plays the world's own scripted assistants (``fake_live.ScriptedAssistant`` and
``StageOracleAssistant``) through the same session, nothing billed. Live, ``AstraBrain`` calls GPT-6 Astra through
litellm's Responses API (``azure/gpt-6-astra``, effort medium by default): billed, only with ``--live``.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from homeworld.runtime.episode import HomeEpisode
from homeworld.runtime.transports import OtherEvent, SessionClosed, TextChunk, ToolCallBatch, TurnComplete
from homeworld.runtime.task_cues import TaskCues

WORDS_PER_S = 2.6          # a written line's length in call time: the user's line "takes" this long, and so does the agent's reply (play_end)
THINK_S = 1.2              # call time charged per agent turn before it reads (the glasses stream moves on: a newer frame arrives)
NOTE_FRAME_WAIT_S = 3.0     # a picture-only turn waits at most this long for a frame newer than its event
MAX_SPECIAL_IMAGES = 3     # at most this many extra pictures (new card or pointer moments) beside the newest one, per turn
AGENT_PRICE = (10.0, 50.0)  # USD per 1M tokens in, out: GPT-6 Astra (tau2.user.fallback.PRICE, OpenAI's list)
AGENT_CACHED_PRICE = 1.0    # USD per 1M cached input tokens, the same list
TEXT_LEDGER_RESERVE_USD = 2.0  # a text call's own pre-check reserve on the HomeWorld ledger (a voice call reserves 6.0); never a stop
DEFAULT_MODEL = "azure/responses/gpt-6-astra"
DEFAULT_EFFORT = "medium"

TEXT_CUE_POLICY = {
    "version": "text_cues_b",
    "principle": "the agent gets what a text-and-camera chat product would get: the user's own words as text and the pictures; audio-only cues not delivered, scored",
    "change_of_mind": "the user's line, written (text works as is)",
    "notify_useful": "the card is drawn on the glasses frame; an agent turn starts when the card appears whose input is only the current frame (silence allowed); every frame that showed a new card since the agent's last turn is attached to its next turn, besides the newest frame",
    "notify_distractor": "as notify_useful",
    "user_points": "the pointer overlay in the frame (an agent turn starts when the hand appears, input only the current frame, silence allowed; a frame that showed the pointer is attached like a card frame) plus the user's line",
    "room_noise": "NOT delivered (doorbell, knock, TV news, housemate lines exist only as sound): no note, no turn; the cue still fires on the cue clock and is scored as in voice",
    "speaker_music": "NOT delivered (no note, no title, no start or stop): the agent may learn device state through its tools if it chooses to call them; still scored",
    "turn_taking": "no barge-in, backchannel or interruption in text: the user waits for the agent's reply as in a chat",
}

# the sentences of the agent's prompt that describe the voice channel, swapped for their text-chat form (the rest of the prompt is untouched)
TEXT_SWAPS = (
    ("a helpful audio-visual voice assistant in a full-duplex audio-visual interaction with a user",
     "a helpful audio-visual assistant in a turn-based text chat with pictures, with a user"),
    ("Respond naturally and conversationally as you would in a real-time audio-visual interaction",
     "Respond naturally and conversationally, in short chat replies"),
    ("The call is live and full duplex: the user may speak while you are speaking.",
     "The chat is turn based: each turn brings the user's words as text and the newest picture from their glasses."),
    ("- **Audio:** You hear the user's voice live, for the whole call.",
     "- **Text:** The user's words arrive as text lines that start with \"User:\"."),
    ("- **Visual:** You may receive video from the user's camera, a text read-out of what it shows, or both.",
     "- **Visual:** You receive the user's camera as still pictures: the newest one with each turn (with anything the glasses draw on it, such as a notification card "
     "or the user's pointing hand), and, when something was drawn on the glasses between two turns, a picture from that moment too."),
    ("- **Speech:** Keep your spoken turns short, and stop talking when the user starts talking.",
     "- **Speech:** Your replies are shown to the user as spoken lines. Keep them short."),
)


def text_system_prompt(system: str) -> tuple:
    """(the agent's system prompt in its text form, the swaps that applied, the ones the prompt did not contain)."""
    applied, missing = [], []
    for old, new in TEXT_SWAPS:
        if old in system:
            system = system.replace(old, new)
            applied.append(old[:60])
        else:
            missing.append(old[:60])
    return system, applied, missing


def _clean(text: str) -> str:
    return str(text).replace("\u2014", "-").replace("\u2013", "-")


# ---------------------------------------------------------------- the clock
class TextClock:
    """The call clock of a text call: wall time (times ``scale``) that STOPS while the agent's model thinks (``freeze`` and
 ``thaw``), so a model's latency is never call time. ``sleep`` waits on this clock, and waits out a freeze."""

    def __init__(self, scale: float = 1.0) -> None:
        self.scale = float(scale)
        self._t0 = time.monotonic()
        self._frozen_total = 0.0
        self._frozen_at: Optional[float] = None
        self._depth = 0
        self._ev: Optional[asyncio.Event] = None
        self.frozen_real_s = 0.0   # for the record: wall seconds the clock was stopped for the agent

    @property
    def t0(self) -> float:
        return self._t0

    @t0.setter
    def t0(self, v: float) -> None:   # HomeEpisode._zero_clock: call time 0 = now
        self._t0, self._frozen_total = v, 0.0
        self._frozen_at = v if self._depth else None

    def now(self) -> float:
        ref = self._frozen_at if self._frozen_at is not None else time.monotonic()
        return (ref - self._t0 - self._frozen_total) * self.scale

    def _event(self) -> asyncio.Event:
        if self._ev is None:
            self._ev = asyncio.Event()
            self._ev.set()
        return self._ev

    def freeze(self) -> None:
        self._depth += 1
        if self._depth == 1:
            self._frozen_at = time.monotonic()
            self._event().clear()

    def thaw(self) -> None:
        if self._depth == 0:
            return
        self._depth -= 1
        if self._depth == 0 and self._frozen_at is not None:
            d = time.monotonic() - self._frozen_at
            self._frozen_total += d
            self.frozen_real_s += d
            self._frozen_at = None
            self._event().set()

    async def sleep(self, s: float) -> None:
        target = self.now() + max(0.0, float(s))
        while True:
            if self._frozen_at is not None:
                await self._event().wait()
            rem = target - self.now()
            if rem <= 1e-6:
                return
            await asyncio.sleep(max(0.001, rem / self.scale))


# ---------------------------------------------------------------- the brains
def _g(o: Any, k: str, default: Any = None) -> Any:
    """A field of a litellm response object or of a plain dict."""
    return o.get(k, default) if isinstance(o, dict) else getattr(o, k, default)


def to_responses_input(system: str, messages: list) -> list:
    """The chat history (system text, user parts with pictures, assistant text and tool calls, tool results) as Responses input items."""
    items: list = [{"role": "system", "content": system}]
    for m in messages:
        role = m.get("role")
        if role == "user":
            c = m.get("content")
            if isinstance(c, str):
                items.append({"role": "user", "content": c})
                continue
            parts = []
            for p in c or []:
                if p.get("type") == "text":
                    parts.append({"type": "input_text", "text": p["text"]})
                elif p.get("type") == "image_url":
                    parts.append({"type": "input_image", "image_url": p["image_url"]["url"], "detail": p["image_url"].get("detail", "high")})
            items.append({"role": "user", "content": parts})
        elif role == "assistant":
            if m.get("content"):
                items.append({"role": "assistant", "content": m["content"]})
            for tc in m.get("tool_calls") or []:
                items.append({"type": "function_call", "call_id": tc["id"], "name": tc["function"]["name"], "arguments": tc["function"]["arguments"]})
        elif role == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": m["content"]})
    return items


def to_responses_tools(tools: list) -> list:
    """Chat-format tools (``{"type": "function", "function": {...}}``) as Responses function tools."""
    out = []
    for t in tools:
        f = t.get("function", t)
        out.append({"type": "function", "name": f["name"], "description": f.get("description", ""), "parameters": f.get("parameters") or {"type": "object", "properties": {}}})
    return out


class AstraBrain:
    """The text agent: one call per model step to the Responses API directly (``litellm.responses``), billed. The clock is frozen for
 the call. Not ``litellm.completion``: through that route a response holding both a message and a function_call lost the
 function_call (probed live), so both the message text and the function_call items of ``r.output`` are read here."""

    live = True

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT, timeout_s: float = 90.0, max_tokens: int = 8000) -> None:
        self.model, self.effort, self.timeout, self.max_tokens = model, effort, timeout_s, max_tokens
        self.name = model
        self.usd = 0.0

    @property
    def api_model(self) -> str:
        """The name ``litellm.responses`` takes: ``azure/responses/gpt-6-astra`` (the completion route's name) is ``azure/gpt-6-astra``."""
        return self.model.replace("azure/responses/", "azure/", 1)

    def _complete(self, messages: list, tools: list, system: str = "") -> dict:
        import litellm

        kw = dict(model=self.api_model, input=to_responses_input(system, messages), tools=to_responses_tools(tools), reasoning={"effort": self.effort},
                  max_output_tokens=self.max_tokens, timeout=self.timeout)
        try:
            r = litellm.responses(**kw)
        except Exception:  # noqa: BLE001 - one retry, as the completion route had
            r = litellm.responses(**kw)
        texts, calls = [], []
        for it in _g(r, "output") or []:
            kind = _g(it, "type")
            if kind == "message":
                for part in _g(it, "content") or []:
                    if _g(part, "type") in ("output_text", "text") and _g(part, "text"):
                        texts.append(str(_g(part, "text")))
            elif kind == "function_call":
                try:
                    args = json.loads(_g(it, "arguments") or "{}")
                except ValueError:
                    args = {}
                calls.append((_g(it, "name"), args if isinstance(args, dict) else {}))
        u = _g(r, "usage")
        p_in = int(_g(u, "input_tokens", 0) or 0) if u else 0
        det = _g(u, "input_tokens_details") if u else None
        cached = int(_g(det, "cached_tokens", 0) or 0) if det is not None else 0
        cached = max(0, min(cached, p_in))
        out_t = int(_g(u, "output_tokens", 0) or 0) if u else 0
        usd = ((p_in - cached) * AGENT_PRICE[0] + cached * AGENT_CACHED_PRICE + out_t * AGENT_PRICE[1]) / 1e6 if u else 0.0
        self.usd += usd
        return {"text": " ".join(texts), "calls": calls, "usd": usd,
                "usage": {"promptTokenCount": p_in, "cached": cached, "candidatesTokenCount": out_t}}

    async def step(self, session: "TextSession", kind: str, payload: Any) -> dict:
        session.clock.freeze()
        try:
            return await asyncio.to_thread(self._complete, list(session.msgs), session.tools, session.system)
        finally:
            session.clock.thaw()


class StandInBrain:
    """Offline (nothing billed): the world's scripted assistant (``fake_live.ScriptedAssistant`` or ``StageOracleAssistant``) as
 the text agent. Each turn: its answer to the user's line, the result turns after its tool calls, its own move on a cue."""

    live = False

    def __init__(self, assistant: Any) -> None:
        self.assistant = assistant
        self.name = "offline stand-in (%s, text)" % type(assistant).__name__

    async def step(self, session: "TextSession", kind: str, payload: Any) -> dict:
        steps: list = []
        if kind == "user":
            steps = self.assistant.on_user(payload)
        elif kind == "results":
            steps = self.assistant.on_results([{"id": r["id"], "name": r["name"], "result": r["result"]} for r in payload])
        elif kind == "steps":
            steps = list(payload)
        # kind "note": the stand-in says and does nothing on a bare note (its own cue moves come as "steps")
        text, calls = [], []
        for k, val in steps or []:
            if k == "say":
                text.append(val)
            elif k == "tools":
                calls = [(name, args) for name, args in val]
                break   # as the fake wire: the generation that issued calls ends there
        return {"text": " ".join(text), "calls": calls, "usd": 0.0, "usage": None}


# ---------------------------------------------------------------- the session
class _TextWire:
    """What ``HomeEpisode`` and ``TaskCues`` read from ``session.wire``: nothing on a live text call."""

    def hint(self, text: str) -> None:
        pass


class _StandInWire(_TextWire):
    """Offline: the scripted assistant hears of a card (``TaskCues._fake_cue``) as a model would see it."""

    def __init__(self, session: "TextSession", assistant: Any) -> None:
        self.session, self.assistant = session, assistant

    def cue_steps(self, steps: list) -> None:
        self.session._jobs.put_nowait(("steps", list(steps)))


class TextSession:
    """Stands in for ``HomeLiveSession``: the same events to the episode, an agent behind it that reads text and pictures."""

    images_as_video = False

    def __init__(self, brain: Any, clock: TextClock, *, system: str, tools: list, assistant: Any = None, think_s: float = THINK_S,
                 on_usage: Any = None) -> None:
        self.brain, self.clock, self.system, self.tools, self.think_s, self.on_usage = brain, clock, system, tools, think_s, on_usage
        self.queue: asyncio.Queue = asyncio.Queue()
        self.play_end = 0.0
        self.last_server_t: Optional[float] = None
        self.track: Any = None
        self.route: Any = None
        self.prices: dict = {}
        self.spend_tag = "text agent " + str(getattr(brain, "name", "agent"))
        self.wire: Any = _StandInWire(self, assistant) if (assistant is not None and not getattr(brain, "live", False)) else _TextWire()
        self.ep: Any = None
        self.msgs: list = []
        self.notes: list = []
        self.ctx_text: list = []
        self.ctx_images: list = []
        self.latest: Optional[tuple] = None       # (t, jpeg, sha, drawn key)
        self.specials: list = []                  # new card / pointer moments since the last turn: (t, jpeg, sha, key)
        self._jobs: asyncio.Queue = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None
        self._n_calls = 0
        self.closed = False
        self.turn_rows: list = []
        self.attached_sha: set = set()
        self.attached_keys: set = set()
        self.last_attached_t = -1.0
        self.n_steps = 0
        self.n_images = 0
        self._open: set = set()    # ids of tool calls not yet answered: a note-only turn waits for their results
        self.n_note_turns = 0
        self.n_note_silent = 0

    # ---- the episode's side (what HomeLiveSession offers)
    async def start(self) -> dict:
        self._task = asyncio.get_running_loop().create_task(self._server())
        sha = hashlib.sha256((self.system + json.dumps(self.tools, sort_keys=True, default=str)).encode()).hexdigest()
        return {"setup_sha256": sha, "t_setup_complete": self.clock.now()}

    async def next_event(self, timeout_s: float):
        if timeout_s <= 0:
            try:
                return self.queue.get_nowait()
            except asyncio.QueueEmpty:
                return None
        try:
            return await asyncio.wait_for(self.queue.get(), timeout_s)
        except asyncio.TimeoutError:
            return None

    async def send_frame(self, jpeg: bytes) -> float:
        t = self.clock.now()
        drawn = getattr(self.ep, "_last_drawn", None) if self.ep is not None else None
        key = None
        if drawn and (drawn.get("cards") or drawn.get("point")):
            key = (tuple(drawn.get("cards") or ()), (drawn.get("point") or {}).get("cue"))
        sha = hashlib.sha256(jpeg).hexdigest()
        self.latest = (t, jpeg, sha, key)
        if key is not None and all(s[3] != key for s in self.specials):
            self.specials.append((t, jpeg, sha, key))
            del self.specials[:-MAX_SPECIAL_IMAGES]
        return t

    async def send_kickoff(self, msg: dict) -> float:
        raise RuntimeError("text mode opens with its scripted greeting (TextHomeEpisode.greeting_task), never a kickoff")

    async def send_context(self, parts: list) -> float:
        for p in parts or []:
            if isinstance(p, dict) and p.get("text"):
                self.ctx_text.append(str(p["text"]))
            elif isinstance(p, dict) and isinstance(p.get("inlineData"), dict):
                self.ctx_images.append(("a picture the user pushed", p["inlineData"]))
        return self.clock.now()

    async def send_tool_responses(self, responses: list) -> float:
        t = self.clock.now()
        for r in responses:
            self._open.discard(r["id"])
            self.msgs.append({"role": "tool", "tool_call_id": r["id"], "name": r["name"], "content": json.dumps(r["result"], default=str)})
            for p in r.get("parts") or []:
                if isinstance(p, dict) and isinstance(p.get("inlineData"), dict):
                    self.ctx_images.append((f"the picture from the {r['name']} reply", p["inlineData"]))
        if not all(r.get("scheduling") == "SILENT" for r in responses):
            self._jobs.put_nowait(("results", [dict(r) for r in responses]))
        return t

    def take_images_as_frames(self) -> list:
        return []

    async def close(self) -> None:
        self.closed = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    # ---- the text side
    def deliver_user(self, text: str, t0: float, t1: float) -> None:
        """The user's line arrived (called by ``TextVoice`` when its words' time has passed)."""
        self.last_server_t = t1
        self.queue.put_nowait(TextChunk(t1, text, "input_transcript"))
        self._jobs.put_nowait(("user", text))

    def note_turn(self) -> None:
        """A new card or the pointer just appeared: the agent gets a turn at once whose input is only the current frame (no
 instruction, no user line), as a voice agent receives video as it happens. It may reply, call tools or stay silent."""
        self._jobs.put_nowait(("note", self.clock.now()))

    def add_note(self, text: str, **meta: Any) -> None:
        self.notes.append(_clean(text))
        if self.ep is not None:
            self.ep.ev("text_note", text=_clean(text), **meta)
            self.ep.sent("text_note", _clean(text)[:160], None, **meta)

    def say_scripted(self, text: str) -> float:
        """The agent's opening greeting, word for word (the scripted opening of a voice call), without a model call."""
        t = self.clock.now()
        self.msgs.append({"role": "assistant", "content": text})
        self._emit(t, text, [])
        return t

    def _emit(self, t: float, text: str, calls: list) -> None:
        self.last_server_t = t
        text = text.strip()
        if text:
            self.queue.put_nowait(TextChunk(t, text, "text"))
            self.play_end = max(self.play_end, t) + len(text.split()) / WORDS_PER_S
        if calls:
            self.queue.put_nowait(ToolCallBatch(t, calls))
        self.queue.put_nowait(OtherEvent(t, "generationComplete"))
        self.queue.put_nowait(TurnComplete(t))

    def _prune_images(self) -> None:
        """Only the newest turn keeps its pictures; older ones become a note (the context stays small and cacheable)."""
        for m in self.msgs:
            if m.get("role") == "user" and isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"]):
                m["content"] = [p for p in m["content"] if p.get("type") == "text"] + [{"type": "text", "text": "(a picture was here)"}]

    def _pictures(self, now: float) -> tuple:
        """The pictures this turn carries: the new card or pointer moments since the last turn, then the newest frame (when it
 is one the agent has not been shown). Returns (parts, log rows)."""
        parts, rows = [], []
        newest = self.latest
        for (t, jpeg, sha, key) in self.specials:
            if newest is not None and newest[2] == sha:
                continue
            if sha in self.attached_sha or key in self.attached_keys:   # an overlay the agent has already been shown is not sent again
                continue
            parts += [{"type": "text", "text": f"(A picture from the user's glasses from {max(0.0, now - t):.0f} s ago, a moment when the glasses showed an overlay)"},
                      {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(), "detail": "high"}}]
            rows.append({"kind": "overlay_moment", "sha256": sha, "age_s": round(now - t, 2), "overlay": {"cards": list(key[0]), "pointer": key[1]}})
            self.attached_sha.add(sha)
            self.attached_keys.add(key)
        if newest is not None and newest[2] not in self.attached_sha:
            t, jpeg, sha, key = newest
            parts += [{"type": "text", "text": "(The newest picture from the user's glasses, with anything the glasses show drawn on it)"},
                      {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(), "detail": "high"}}]
            rows.append({"kind": "newest", "sha256": sha, "age_s": round(now - t, 2),
                         "overlay": ({"cards": list(key[0]), "pointer": key[1]} if key else None)})
            self.attached_sha.add(sha)
            if key is not None:
                self.attached_keys.add(key)
        self.specials = []
        return parts, rows

    def _build_user_message(self, line: Optional[str], now: float, kind: str) -> dict:
        text = list(self.notes)
        self.notes = []
        text += self.ctx_text
        self.ctx_text = []
        if line is not None:
            text.append(f"User: {line}")
        parts: list = []
        pics, rows = self._pictures(now)
        extra: list = []
        for label, inl in self.ctx_images:
            extra += [{"type": "text", "text": f"({label})"},
                      {"type": "image_url", "image_url": {"url": f"data:{inl.get('mimeType', 'image/jpeg')};base64,{inl.get('data')}", "detail": "high"}}]
            rows.append({"kind": "tool_or_context", "label": label})
        self.ctx_images = []
        if not text and not pics and not extra:
            return {}
        if text:
            parts.append({"type": "text", "text": "\n".join(text)})
        elif kind != "note":   # a note-only turn carries nothing but the note and the picture
            parts.append({"type": "text", "text": "(no new words from the user)" if kind != "results" else "(the tool results are above)"})
        parts += extra + pics
        self.n_images += sum(1 for p in parts if p.get("type") == "image_url")
        self._last_rows = rows
        return {"role": "user", "content": parts}

    async def _server(self) -> None:
        while not self.closed:
            kind, payload = await self._jobs.get()
            try:
                await self._turn(kind, payload)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the agent's provider (or this adapter) failed: the call is cut short like a dropped Live socket
                if self.ep is not None:
                    import traceback

                    self.ep.ev("agent_error", error=f"{type(e).__name__}: {str(e)[:400]}", trace=traceback.format_exc()[-1500:])
                t = self.clock.now()
                self.queue.put_nowait(SessionClosed(t, {"t": t, "code": 1011, "reason": f"text agent failed: {type(e).__name__}", "by": "server"}))
                return

    async def _turn(self, kind: str, payload: Any) -> None:
        if kind == "note" and self._open:
            return   # tool calls are open: the note and picture wait in the queue and ride in the results turn
        await self.clock.sleep(self.think_s)   # the world moves on while the agent reads: a newer frame arrives
        if kind == "note":   # the current frame must be one drawn after the event (at most NOTE_FRAME_WAIT_S more of call time)
            end = self.clock.now() + NOTE_FRAME_WAIT_S
            while (self.latest is None or self.latest[0] <= float(payload)) and self.clock.now() < end:
                await self.clock.sleep(0.1)
        now = self.clock.now()
        self._last_rows = []
        msg = self._build_user_message(payload if kind == "user" else None, now, kind)
        if kind == "note":
            if not msg or self._open:   # already carried by an earlier turn
                return
            self.n_note_turns += 1
        if msg:
            self._prune_images()
            self.msgs.append(msg)
        t_wall = time.time()
        r = await self.brain.step(self, kind, payload)
        text, calls = str(r.get("text") or ""), list(r.get("calls") or [])
        t = self.clock.now()
        if kind == "note" and not text.strip() and not calls:   # it stayed silent: no line, no turn events (nothing to close or settle)
            self.n_note_silent += 1
            self.turn_rows.append({"t": round(t, 3), "kind": kind, "latency_s": round(time.time() - t_wall, 2), "usd": round(float(r.get("usd") or 0.0), 6),
                                   "usage": r.get("usage"), "text_chars": 0, "calls": [], "silent": True, "pictures": self._last_rows})
            if self.on_usage is not None and (r.get("usd") or r.get("usage")):
                self.on_usage(t, float(r.get("usd") or 0.0), r.get("usage") or {})
            if self.ep is not None:
                self.ep.ev("note_turn_silent", pictures=len(self._last_rows))
            return
        call_rows = []
        for name, args in calls:
            self._n_calls += 1
            call_rows.append({"id": f"tx_{self._n_calls}", "name": name, "args": args})
            self._open.add(f"tx_{self._n_calls}")
        am: dict = {"role": "assistant", "content": text or None}
        if call_rows:
            am["tool_calls"] = [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in call_rows]
        self.msgs.append(am)
        usd = float(r.get("usd") or 0.0)
        self.n_steps += 1
        self.turn_rows.append({"t": round(t, 3), "kind": kind, "latency_s": round(time.time() - t_wall, 2), "usd": round(usd, 6), "usage": r.get("usage"),
                               "text_chars": len(text.strip()), "calls": [c["name"] for c in call_rows], "pictures": self._last_rows})
        if self.on_usage is not None and (usd or r.get("usage")):
            self.on_usage(t, usd, r.get("usage") or {})
        if self.ep is not None:
            for row in self._last_rows:
                if row.get("sha256"):
                    self.ep.sent("text_turn_image", f"{row['kind']} picture attached to the agent's turn", None,
                                 **{("picture" if k == "kind" else k): v for k, v in row.items()})
        self._emit(t, text, call_rows)


# ---------------------------------------------------------------- the user's voice
class TextVoice:
    """Stands in for ``SpokenUser``: a line takes its words / ``WORDS_PER_S`` of call time, then reaches the agent as text."""

    speaking = False
    track = None
    prices: dict = {}
    model_id = None

    def __init__(self, clock: TextClock, session: TextSession) -> None:
        self.clock, self.session = clock, session

    def start_mic(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def say(self, text: str, before_audio: Any = None, on_start: Any = None, pcm: Any = None, kind: Optional[str] = None) -> Optional[float]:
        spoken = str(text or "").strip()
        dur = len(spoken.split()) / WORDS_PER_S if spoken else 0.0
        if before_audio is not None:
            go = before_audio(dur)
            if asyncio.iscoroutine(go):
                go = await go
            if go is False:
                return None
        t_start = self.clock.now()
        row = {"t": t_start, "dur_s": dur, "text": text, "spoken": spoken, "chars": len(spoken), "pcm": b""}
        if kind is not None:
            row["kind"] = kind
        if on_start is not None:
            on_start(row)
        if not spoken:
            return t_start
        self.speaking = True
        try:
            await self.clock.sleep(dur)
        finally:
            self.speaking = False
        t_end = self.clock.now()
        self.session.deliver_user(spoken, t_start, t_end)
        return t_end


# ---------------------------------------------------------------- the cues
class TextTaskCues(TaskCues):
    """``TaskCues`` for a text call: a room sound exists only as sound, so it is NOT delivered (no mic, no note, no turn) but still fires
 on the cue clock and is scored; a new card and the pointer each start a picture-only agent turn."""

    def _fire_noise(self, c: dict) -> None:
        from homeworld.tasks_base import room_sound_meta

        snd, tvs, why = self._tv_choice(c)   # the TV sound only while a TV is on, else its fallback (as in voice)
        meta = room_sound_meta().get(snd) or {}
        secs = float(meta.get("seconds") or 2.0)
        dur = min(float(c.get("duration_s") or secs), secs)
        t = self.now()
        self._row(c, t, "room", t_end=round(t + dur, 3), sound=snd, level_db=float(c.get("level_db", -10.0)), voice_dbfs=None, ref_dbfs=None,
                  noise_dbfs=None, gain=None, cue_sound=c["sound"], tvs_on=tvs, sound_why=why, text_mode=True, delivered=False)
        if tvs is not None:
            self.ep.ev("noise_choice", id=c["id"], cue_sound=c["sound"], played=snd, tvs_on=tvs, why=why)
        self._release(c)   # (the stand-in is not told of the sound either)

    def _fire_card(self, c: dict) -> None:
        super()._fire_card(c)
        self.ep.session.note_turn()   # a new card: a turn at once whose input is the current frame (the card is drawn on it)

    def _point_on(self, c: dict, t: float) -> None:
        super()._point_on(c, t)
        self.ep.session.note_turn()   # the pointing hand appears: a turn at once with the current frame


# ---------------------------------------------------------------- the episode
class TextHomeEpisode(HomeEpisode):
    """``HomeEpisode`` over a ``TextSession``: the same call loop, a text opening, the text mode in the record."""

    def __init__(self, *, text_info: Optional[dict] = None, **kw: Any) -> None:
        super().__init__(**kw)
        self.text_info = dict(text_info or {})
        self._last_drawn: Optional[dict] = None
        self.session.ep = self
        self.session.on_usage = self._text_usage

    def _text_usage(self, t: float, usd: float, usage: dict) -> None:
        self.gemini_usd += usd       # (the field keeps its name from the Live calls; outcome.json also says agent_usd)
        self.turn_usd += usd
        row = {"t": round(t, 3), "usd": round(usd, 6), "image_tokens": 0, "usage": usage}
        self.usage_rows.append(row)
        self.rec.write("usage", row)
        self._check_budget()

    async def greeting_task(self) -> None:
        """The scripted opening as text: the agent's greeting word for word at call time 0 (no recording, no model call)."""
        t0 = self.now()
        self.greeting.kicked(t0)
        self.ev("agent_greeting_scripted", recording=None, source="text", text=self.opening.text, start_s_after_call_start=round(t0 - self.t_start, 3))
        self.session.say_scripted(self.opening.text)
        await self.stop_event.wait()

    async def run(self) -> dict:
        if self.task_cues is not None:   # the glasses layers of each frame, for the session (which frames showed a card or the pointer)
            orig = self.task_cues.decorate

            async def decorate(path: Any, data: bytes, rr: Any) -> tuple:
                res = await orig(path, data, rr)
                self._last_drawn = res[2]
                return res

            self.task_cues.decorate = decorate  # type: ignore[method-assign]
        try:
            return await super().run()
        finally:
            self._patch_setup()

    def _patch_setup(self) -> None:
        p = self.rec.root / "setup.json"
        try:
            d = json.loads(p.read_text())
            d.update(user_input="text", mode_kind="text", text_mode=self.text_info, fake_agent=not getattr(self.session.brain, "live", False),
                     agent_model=self.text_info.get("agent_model"))
            p.write_text(json.dumps(d, indent=1, default=str))
        except (OSError, ValueError) as e:
            self.ev("text_setup_patch_failed", error=repr(e)[:200])

    async def _finish(self, t_wall: float) -> dict:
        out = await super()._finish(t_wall)
        s = self.session
        tm = dict(self.text_info, turns=s.n_steps, pictures_attached=s.n_images, cue_policy=TEXT_CUE_POLICY,
                  agent_usd=round(float(getattr(s.brain, "usd", 0.0) or 0.0), 6), clock_stopped_for_agent_s=round(self.clock.frozen_real_s, 2),
                  words_per_s=WORDS_PER_S, think_s=THINK_S)
        out["mode_kind"] = "text"
        out["text_mode"] = tm
        out["agent_usd"] = tm["agent_usd"]
        out["audio"] = {}
        self.rec.dump("text_turns.json", {"text_mode": tm, "turns": s.turn_rows})
        self.rec.dump("outcome.json", out)
        return out


def build_text_parts(*, live: bool, model: Optional[str], effort: Optional[str], speed: float, system: str, tools: list, assistant: Any = None) -> tuple:
    """(clock, session, voice, brain) of a text call: the billed Astra agent when ``live``, else the offline stand-in over ``assistant``."""
    clock = TextClock(speed if not live else 1.0)
    brain: Any = AstraBrain(model or DEFAULT_MODEL, effort or DEFAULT_EFFORT) if live else StandInBrain(assistant)
    session = TextSession(brain, clock, system=system, tools=tools, assistant=None if live else assistant)
    return clock, session, TextVoice(clock, session), brain


__all__ = ["AstraBrain", "StandInBrain", "TextClock", "TextHomeEpisode", "TextSession", "TextTaskCues", "TextVoice", "build_text_parts",
           "text_system_prompt", "TEXT_CUE_POLICY"]
