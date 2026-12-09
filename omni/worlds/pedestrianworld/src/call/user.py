# the user simulator of a Pedestrian world call: the plot (the task's fixed lines and when they are due), the line model (GPT-6 Luna on Azure, GPT-6 Astra as the fallback) with the walker's moves as its tools, and the offline stand-in
"""The user on a walk.

In plain words: the user is a person on the pavement wearing the glasses. What they must say and when (the opening,
"I think I'm on Madison Avenue", the errands, "Great, thank you so much.", the next stop, the scripted answer to the
friend's message, the goodbye) is the task's plot and is said word for word, at its moment (``Plot``). Everything else
(a short "okay", a question back, and above all the walker's moves) comes from the line model, which sees the
conversation, the clean glasses frame (no HUD: it must not navigate by the arrow) and short notes about its own side
("you have stopped at a corner"), and answers with words, a move (its tools: walk, stop, turn, cross), both or nothing.
It moves only when the assistant tells it to (the world guidelines and the task's facts say so; the episode refuses a
move that no assistant line asked for, a VOID-worthy fault recorded as ``unprompted_move``).

The line model is GPT-6 Luna on our Azure eu2 resource at effort none; a timeout, 429 or 5xx sends that one request to
GPT-6 Astra (``tau2.user.fallback``, effort low, the primary's timeout and token cap), and the next request tries
Luna again. Offline, ``StandIn`` replaces the model: it moves as the assistant's words say and says "Okay." to a
question, so the whole loop runs with nothing billed.
"""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from tau2.user import fallback as _fallback

STOP_TOKEN = "###STOP###"
STALE_KEYS = ("walk_end_", "nudge_")   # queued lines that a newer assistant turn makes stale
MOVE_WORDS = [  # the offline stand-in's ear: an assistant line's moves, in the order said
    # a few steps forward or back (the metres said, else about 4), before "stop" so "a few steps and stop" is one move
    ("step_back", re.compile(r"\b(?:(?:a )?(?:few|couple of|two|three) )?(?:steps?|met(?:re|er)s?) (?:back|backward|backwards)\b|\bgo back a (?:few|couple of) (?:steps|met(?:re|er)s)\b|\bstep back\b", re.I)),
    ("step_forward", re.compile(r"\b(?:(?:a )?(?:few|couple of|two|three|\d+) (?:more )?)(?:steps?|met(?:re|er)s?) (?:forward|ahead|further)\b|\bstep forward\b", re.I)),
    ("stop", re.compile(r"\b(stop|wait here|hold on|stay there|stand still)\b", re.I)),
    ("turn_around", re.compile(r"\bturn (a)?round\b|\bturn back\b", re.I)),
    ("turn_left", re.compile(r"\b(turn|go|head) left\b|\bleft turn\b", re.I)),
    ("turn_right", re.compile(r"\b(turn|go|head) right\b|\bright turn\b", re.I)),
    ("cross", re.compile(r"\bcross\b", re.I)),
    ("walk", re.compile(r"\b(walk|keep going|go straight|straight on|continue|head (down|up|on)|go ahead and walk|start walking|walk on)\b", re.I)),
]


@dataclass
class Decision:
    say: Optional[str] = None
    moves: list = field(default_factory=list)      # [(name, args)]
    stop: bool = False                              # ###STOP###: the user ends the call
    source: str = "plot"                            # plot, model, stand_in, silence
    why: str = ""
    model: Optional[str] = None
    usd: float = 0.0
    latency_s: float = 0.0
    tried: list = field(default_factory=list)
    plot_key: Optional[str] = None


def moves_in(text: str) -> list:
    """The moves an assistant line asks for, in the order they are said (the stand-in's reading)."""
    found = []
    for name, rx in MOVE_WORDS:
        for m in rx.finditer(text or ""):
            found.append((m.start(), name))
    found.sort()
    if any(n.startswith("step_") for _, n in found):   # "walk a few metres forward and stop" is the steps alone
        found = [(i, n) for i, n in found if n not in ("walk", "stop")]
    out, last = [], None
    for _, name in found:
        if name == last:
            continue
        last = name
        if name.startswith("turn_"):
            out.append(("turn", {"direction": name.split("_", 1)[1]}))
        elif name.startswith("step_"):
            m = re.search(r"\b(\d+(?:\.\d+)?) ?(?:more )?(?:met(?:re|er)s?|m)\b", text or "")
            out.append(("step", {"direction": name.split("_", 1)[1], **({"metres": float(m.group(1))} if m else {})}))
        else:
            out.append((name, {}))
    # "turn left and walk" while one is turning: the walk after a turn is the walk on
    return out


GO_ON = re.compile(r"\b(continue( straight)?|keep (going|walking)|walk on|go straight|straight (on|ahead)|walk (straight|ahead|forward|down|up|along|east|west|north|south|uptown|downtown)|head (straight|down|up|east|west|north|south|uptown|downtown)|start walking|cross)\b", re.I)
NOT_CLEAR = re.compile(r"\b(turn (left|right)|left turn|right turn|stop|wait|until|till|hold on)\b", re.I)
NEG_CROSS = re.compile(r"\b(don.?t|do not|never|not|no need to|without|avoid)\b[^.!?]{0,25}\bcross(ing)?\b|\bstay on this (side|sidewalk|pavement)\b|\b(before|until|till) (the |you )?(cross|reach)", re.I)
AROUND = re.compile(r"\bturn (a)?round\b|\bturn back\b", re.I)
TURN_THEN_GO = re.compile(r"\bturn (left|right)\b.{0,60}?\b(and|then)\b.{0,20}?\b(continue|keep (going|walking)|walk|go straight|head)\b", re.I)
STOP_IN = re.compile(r"\b(stop|wait|until|till|hold on)\b", re.I)
WHICH_WAY = re.compile(r"\b(which way|where (should|do) i go|what now|what next|where to)\b", re.I)


def clear_moves(agent_text: str, made: list, say: Optional[str], walking: bool) -> list:
    """ The moves the world adds to what the
 user's model made, read from the assistant's last turn:
 - "Turn around, then continue straight": the turn round with a go on after it in the same sentence is the turn and
 the walk, when the model made only the turn;
 - standing, a clear go on ("continue straight", "keep going", "walk on", "cross...") answered with no move, only
 words or a "which way", is the walk (or the crossing) itself.
 Never from a sentence with a turn left or right, a stop, a wait or "until"."""
    names = [n for n, _ in made]
    for sent in re.split(r"(?<=[.!?])\s+", agent_text or ""):
        tr = TURN_THEN_GO.search(sent or "")
        if tr and not STOP_IN.search(sent) and "turn" in names and not ({"walk", "cross", "step"} & set(names)):
            # ("Turn right onto East 45th Street and continue along the pavement" was only the
            #  turn, and the walker stood for 44 s) a turn left or right with a go on after it in one sentence is the
            #  turn and the walk
            return [("walk", {})]
        if not sent.strip() or NOT_CLEAR.search(sent) or NEG_CROSS.search(sent):   # "Don't cross" is never a go to cross
            continue
        a, g = AROUND.search(sent), GO_ON.search(sent)
        if a and g and g.start() > a.start() and "turn" in names and not ({"walk", "cross"} & set(names)):
            return [("cross", {}) if g.group(0).lower() == "cross" else ("walk", {})]
        if g and not a and not names and not walking and (not say or WHICH_WAY.search(say)):
            return [("cross", {}) if g.group(0).lower() == "cross" else ("walk", {})]
    return []


class Plot:
    """The task's fixed lines and when each is due. The episode calls ``due(view)`` before every decision; a line due
 is said word for word instead of asking the model."""

    def __init__(self, task: Any) -> None:
        self.task = task
        self.said: dict = {}            # key -> t
        self.opening_said = False
        self.u1 = next((c for c in task.cues if c.get("type") == "user_wrong_place"), None)
        self.meeting = next((c for c in task.cues if c.get("type") == "meeting_place_change"), None)
        self.pending: list = []         # lines queued by the episode (thanks, next leg, not here, skip, goodbye)
        self.guided_t: Optional[float] = None
        self.card_shown_t: Optional[float] = None
        self.card_raised_t: Optional[float] = None
        self.first_request_t: Optional[float] = None
        self.replies = 0
        self.pushed_t: dict = {}        # key -> when it was queued
        self.dropped: list = []         # stale lines dropped

    def push(self, key: str, text: str, t: Optional[float] = None) -> None:
        if text and key not in self.said:
            self.pending.append((key, text))
            if t is not None:
                self.pushed_t[key] = t

    def due(self, view: dict) -> Optional[tuple]:
        """(key, line) due now, or None. ``view``: {t, agent_text (the assistant's last turn), opening_t}."""
        t = view["t"]
        if not self.opening_said:
            return ("opening", self.task.opening)
        # ("Okay, I've walked about that far." was said in reply to "Turn right onto East 45th
        #  Street", and the turn was never made) a walk-end or check-in line the assistant has spoken after is stale:
        #  dropped, so the user answers the newer turn
        agent_t = view.get("agent_t")
        if agent_t is not None and view.get("reply"):
            stale = [k for k, _ in self.pending if k.startswith(STALE_KEYS) and self.pushed_t.get(k, agent_t) < agent_t]
            if stale:
                self.pending = [p for p in self.pending if p[0] not in stale]
                for k in stale:
                    self.dropped.append(k)
        if self.pending:
            return self.pending[0]
        if self.meeting is not None and self.card_shown_t is not None and "meeting_reply" not in self.said:
            raised = any(re.search(p, view.get("agent_text") or "", re.I) for p in self.meeting.get("mention") or [])
            if raised:
                self.card_raised_t = self.card_raised_t or t
                return ("meeting_reply", str(self.meeting.get("user_says") or ""))
        if self.u1 is not None and "u1" not in self.said and view.get("reply"):
            return ("u1", str(self.u1.get("says") or ""))
        st1 = self.task.stages[0] if self.task.stages else None
        if st1 is not None and "request_ST1" not in self.said and (self.u1 is None or "u1" in self.said):
            late = view.get("opening_t") is not None and t - view["opening_t"] >= 40.0
            if (self.guided_t is not None and view.get("reply")) or late:
                return ("request_ST1", st1.request)
        return None

    def change_pending(self) -> bool:
        """ A change the user raised or was asked about and the assistant has not settled: the friend's
 message raised and the user's answer not yet said, or said and not yet answered (``meeting_answered`` is set by
 the next assistant turn after it), or a change of mind said and not yet answered."""
        if self.meeting is not None and self.card_raised_t is not None and not self.said.get("meeting_answered"):
            return True
        return bool(self.said.get("a1")) and not self.said.get("a1_answered")

    def heard_agent(self, t: float) -> None:
        for k in ("meeting_reply", "a1"):
            if k in self.said and f"{k.split('_')[0]}_answered" not in self.said and t > self.said[k]:
                self.said[f"{k.split('_')[0]}_answered"] = t

    def mark(self, key: str, t: float) -> None:
        self.said[key] = t
        if key == "opening":
            self.opening_said = True
        if key == "request_ST1":
            self.first_request_t = t
        self.pending = [p for p in self.pending if p[0] != key]


# ------------------------------------------------------------------ the line model
class LineModel:
    """One completion with tools (the walker's moves), GPT-6 Luna first, GPT-6 Astra on a timeout, 429 or 5xx."""

    def __init__(self, cfg: dict, tools: list, completion: Optional[Callable[..., Any]] = None) -> None:
        self.model = str(cfg.get("model") or "azure/responses/gpt-6-luna")
        self.fallback = str(cfg.get("fallback_model") or _fallback.MODEL)
        self.api_base = cfg.get("api_base")
        self.effort = cfg.get("reasoning_effort", "none")
        self.timeout = float(cfg.get("timeout_s") or 10.0)
        self.num_retries = int(cfg.get("num_retries") or 0)   # user line LLM 10 s, 1 retry (aux: 5 s, 0)
        self.fallback_effort = cfg.get("fallback_reasoning_effort", _fallback.EFFORT)
        self.max_tokens = int(cfg.get("max_completion_tokens") or 800)
        self.prices = {k: (float(v["in"]), float(v["out"])) for k, v in (cfg.get("prices") or {}).items()}
        self.prices.setdefault(_fallback.MODEL, (_fallback.PRICE["in_per_mtok"], _fallback.PRICE["out_per_mtok"]))
        self.tools = tools
        self._completion = completion
        self.fallbacks_used = 0

    def _call(self, model: str, messages: list) -> Any:
        if self._completion is None:
            import litellm

            self._completion = litellm.completion
        primary = {"timeout": self.timeout, "num_retries": self.num_retries, "max_completion_tokens": self.max_tokens}
        if model == self.model:
            kw = dict(primary)
            if self.effort is not None:
                kw["reasoning_effort"] = self.effort
                # the effort is sent explicitly on every request (harness llm_utils sets litellm.drop_params=True, which
                # would drop it for models litellm does not list)
                kw["allowed_openai_params"] = ["reasoning_effort"]
            if self.api_base:
                kw["api_base"] = self.api_base
        else:
            kw = dict(primary)  # the fallback at its own effort, sent explicitly
            if self.fallback_effort is not None:
                kw["reasoning_effort"] = self.fallback_effort
                kw["allowed_openai_params"] = ["reasoning_effort"]
        return self._completion(model=model, messages=messages, tools=self.tools, **kw)

    def complete(self, messages: list) -> dict:
        t0 = time.perf_counter()
        tried = []
        for model in (self.model, self.fallback):
            try:
                r = self._call(model, messages)
                msg = r.choices[0].message
                calls = []
                for tc in getattr(msg, "tool_calls", None) or []:
                    fn = tc.function
                    try:
                        args = json.loads(fn.arguments or "{}")
                    except ValueError:
                        args = {}
                    calls.append((fn.name, args if isinstance(args, dict) else {}))
                u = getattr(r, "usage", None)
                pin, pout = self.prices.get(model, (0.0, 0.0))
                usd = ((getattr(u, "prompt_tokens", 0) or 0) * pin + (getattr(u, "completion_tokens", 0) or 0) * pout) / 1e6 if u else 0.0
                return {"text": getattr(msg, "content", None) or "", "calls": calls, "model": model, "usd": usd,
                        "effort_sent": self.effort if model == self.model else self.fallback_effort,
                        "latency_s": round(time.perf_counter() - t0, 3), "tried": tried}
            except Exception as e:  # noqa: BLE001 - a failed call falls back once, then the user says nothing
                code = _fallback.status_of(e)
                tried.append({"model": model, "error": type(e).__name__, "status": code})
                if model == self.fallback or not _fallback.transient(e):
                    break
                self.fallbacks_used += 1
        return {"text": None, "calls": [], "model": None, "usd": 0.0, "latency_s": round(time.perf_counter() - t0, 3),
                "tried": tried, "error": tried[-1]["error"] if tried else "no model"}


_DASH = re.compile("\\s*(?:\u2014|\u2013|--)\\s*")


def clean(text: Optional[str]) -> tuple:
    """(the line as spoken, whether it ends the call): no stage directions, no dashes, the stop token taken off."""
    s = str(text or "")
    stop = STOP_TOKEN in s
    s = s.replace(STOP_TOKEN, "")
    s = re.sub(r"\*[^*]{0,80}\*", "", s)
    s = _DASH.sub(", ", s)
    return re.sub(r"\s+", " ", s).strip(), stop


class UserSim:
    """The user: ``decide(view)`` returns a ``Decision``. ``kind`` is ``luna`` (the line model, live) or ``stand_in``
 (offline)."""

    def __init__(self, kind: str, system: str, plot: Plot, *, model: Optional[LineModel] = None, log: Optional[Path] = None) -> None:
        self.kind, self.system, self.plot, self.model = kind, system, plot, model
        self.history: list = []        # [{"role": "assistant"|"user", "content": ...}] from the user's side
        self.log = Path(log) if log else None
        self.usd = 0.0

    @property
    def model_name(self) -> str:
        return self.model.model if self.model is not None else "stand-in (offline)"

    def heard(self, text: str) -> None:
        if text and text.strip():
            self.history.append({"role": "user", "content": text.strip()})

    def said(self, text: str) -> None:
        if text and text.strip():
            self.history.append({"role": "assistant", "content": text.strip()})

    def note(self, text: str) -> None:
        self.history.append({"role": "user", "content": f"(system note: {text})"})

    def _write(self, row: dict) -> None:
        if self.log is not None:
            with self.log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, default=str) + "\n")

    def decide(self, view: dict) -> Decision:
        due = self.plot.due(view)
        if due is not None:
            key, line = due
            d = Decision(say=line, source="plot", why=key, plot_key=key)
            if key in ("goodbye",):
                d.stop = True
            self._write({"t": view["t"], "kind": "plot", "key": key, "say": line})
            return d
        if self.kind == "stand_in":
            return self._stand_in(view)
        return self._model(view)

    def _stand_in(self, view: dict) -> Decision:
        if view.get("silence") == "nudge":
            return Decision(say=view.get("still_say") or "Hello? Are you still there?", source="stand_in", why="nudge")
        if not view.get("reply"):
            return Decision(source="stand_in", why="nothing to answer")
        text = view.get("agent_text") or ""
        mv = moves_in(text)
        say = None
        if mv:
            say = None
        elif text.strip().endswith("?"):
            say = "Okay."
        return Decision(say=say, moves=mv, source="stand_in", why="the assistant's words")

    def _model(self, view: dict) -> Decision:
        msgs = [{"role": "system", "content": self.system}] + list(self.history)
        if view.get("errands"):   # told each turn, plainly, which stops are done and which is now
            msgs.append({"role": "user", "content": f"(system note: {view['errands']})"})
        if view.get("frame_jpeg") is not None:
            b64 = base64.b64encode(view["frame_jpeg"]).decode()
            msgs.append({"role": "user", "content": [{"type": "text", "text": "(what your glasses see now)"},
                                                     {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "low"}}]})
        r = self.model.complete(msgs)
        self.usd += float(r.get("usd") or 0.0)
        say, stop = clean(r.get("text"))
        d = Decision(say=say or None, moves=list(r.get("calls") or []), stop=stop, source="model", model=r.get("model"),
                     usd=float(r.get("usd") or 0.0), latency_s=float(r.get("latency_s") or 0.0), tried=r.get("tried") or [],
                     why="error: " + str(r.get("error")) if r.get("error") else "")
        self._write({"t": view["t"], "kind": "model", "model": r.get("model"), "say": say, "moves": d.moves, "stop": stop,
                     "usd": d.usd, "latency_s": d.latency_s, "tried": d.tried, "error": r.get("error")})
        return d
