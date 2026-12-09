# HomeWorld's user simulator, a Tau Voice style LLM user who sees her own camera frame, follows the plot, checks results and corrects
"""The user simulator.

``build_user_simulator(prompts, config)`` returns a ``UserSimulator``. The runtime calls ``next_line(view)`` whenever
her turn is due (the assistant idle) and ``may_leave(view)`` every tick.

How a line is made (Tau Voice's user, ``VoiceStreamingUserSimulator``, adapted to a turn-based call):
1. ``UserPlot.due(view)`` decides whether she owes anything now (an ask, an answer, a correction, a reaction, a
 check-in, the goodbye). Nothing owed: None, no model call.
2. Her model gets Tau Voice's user messages: the system prompt (the harness's guidelines with the world's,
 ``<scenario>``), the call so far with roles flipped (the assistant's words as ``user``, hers as ``assistant``),
 the notes about her own side as ``system`` lines at the time they happened, her current camera frame (audio-visual
 calls only, no caption), and last the harness's reminder. Model: ``azure/responses/gpt-6-luna`` on our Azure
 resource (was ``openrouter/openai/gpt-6-luna``; config/world.yaml run.user_line_llm sets effort none),
 falling back to ``azure/gpt-5.6-luna`` on a 403 or 5xx.
3. The line is cleaned for TTS (no dashes, no stage directions, no ``[pause]`` tags) and checked against the ask's
 word rules (``must_say_any``, ``must_not_say``, at most ``max_words``). A line that breaks a rule, or an empty
 reply where a line is required (the ask, a correction, the goodbye), becomes the task file's template, logged.

``client="stub"`` makes no network call: each line is the task file's template (``say`` or an alternative, chosen
by the trial seed), so offline runs and tests drive the same plot.

Keys: the OpenRouter key is read by name from ``config/world.yaml`` paths.openrouter_key_file when it is not already
set (``tau2.worlds.load_api_key``, never printed); Azure keys come from the caller's environment.
"""
from __future__ import annotations

import asyncio
import base64
import json
import random
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from homeworld.runtime.prompts import CallPrompts
from homeworld.runtime.settings import draw_s
from homeworld.user.plot import Due, UserPlot

DEFAULT_MODEL = "azure/responses/gpt-6-luna"  # (GPT-6 Luna only via Azure; was openrouter/openai/gpt-6-luna)
FALLBACK_MODEL = "azure/gpt-5.6-luna"
PRICES = {"openrouter/openai/gpt-6-luna": (0.10, 0.50), "azure/gpt-5.6-luna": (0.22, 1.32),  # USD per million tokens (in, out)
          # GPT-6 Luna on a second Azure resource through the Responses route (computer use's user model), booked at
          # the OpenRouter rate as a stand-in,
          "azure/responses/gpt-6-luna": (0.10, 0.50)}
USER_MODEL = "azure/responses/gpt-6-luna"  # tasks' user model (run.py make_user_sim), gpt-5.6-luna its fallback
USER_API_BASES = {USER_MODEL: "${AZURE_LUNA_API_BASE}"}  # GPT-6 Luna's Azure resource, from the environment at call time # the computer use world.yaml screen_user value
STOP_TOKENS = ("###STOP###", "###TRANSFER###", "###OUT-OF-SCOPE###")


@dataclass
class UserSimSettings:
    model: str = DEFAULT_MODEL
    fallback_model: Optional[str] = FALLBACK_MODEL
    reasoning_effort: Optional[str] = "none"
    fallback_reasoning_effort: Optional[str] = "none"  # the fallback model's own effort, sent explicitly
    temperature: Optional[float] = None  # gpt reasoning models accept only the default
    timeout_s: float = 10.0
    num_retries: int = 1
    max_completion_tokens: int = 800
    frame_detail: str = "high"
    max_words: int = 18
    key_file: Optional[str] = None  # None: config/world.yaml paths.openrouter_key_file
    key_name: str = "OPENROUTER_API_KEY"
    seed: Any = 0  # picks the stub's alternatives
    see_frame: bool = True  # her own camera frame goes with each line request (off in voice mode)
    # offline only: the stub waits this long per line it writes (a number or a timing such as {median: 2.8, p90: 3.55},
    # hw21's measured model latency), so free fake calls show what drafting early hides
    stub_latency_s: Any = 0.0
    # model -> api_base, for a model on another Azure resource; GPT-6 Luna's by default (the default model)
    api_bases: Optional[dict] = field(default_factory=lambda: dict(USER_API_BASES))


# ------------------------------------------------------------------ line cleaning and checks
_TAGS = re.compile(r"\[[^\]]{0,40}\]")
_STAGE = re.compile(r"\*[^*]{0,80}\*|\((?:[^()]{0,60})\)")
_DASH = re.compile(r"\s*(?:\u2014|\u2013|--|\s-\s)\s*")
_NO_DASH = re.compile(r"\s*(?:\u2014|\u2013|--)\s*")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


def clean_line(text: Optional[str], names: tuple = ()) -> tuple[str, bool]:
    """(the line as it should be spoken, whether she ended the call). Tau Voice's tokens are removed, and a speaker
 tag the model put first ("User:", or one of ``names``, the persona's first name)."""
    s = (text or "").strip()
    stop = any(tok in s for tok in STOP_TOKENS)
    for tok in STOP_TOKENS:
        s = s.replace(tok, " ")
    s = s.strip()
    head, sep, rest = s.partition(":")
    if sep and head.strip().lower() in ("user", "me") + tuple(n.lower() for n in names):
        s = rest
    s = s.strip().strip("\"'“”").strip()
    s = _TAGS.sub(", ", s)
    s = _STAGE.sub(" ", s)
    s = _DASH.sub(", ", s)
    s = _EMOJI.sub("", s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s+([,.?!])", r"\1", s)
    s = re.sub(r",\s*,+", ",", s)
    s = re.sub(r"^[,.\s]+", "", s)
    s = re.sub(r",\s*([.?!])", r"\1", s).strip(" ,")
    return s, stop


def _words(text: str) -> list:
    return re.findall(r"[a-z']+", text.lower())


REACT_MAX_WORDS = 4  # "a word or two, or nothing at all"


def check_line(text: str, due: Due, *, named_ok: bool, max_words: int, later_words: frozenset = frozenset()) -> Optional[str]:
    """None when the line keeps the rules, else the reason."""
    w = _words(text)
    if len(w) > max_words:
        return f"too long ({len(w)} words)"
    if due.kind == "react" and len(w) > REACT_MAX_WORDS:
        return f"reaction too long ({len(w)} words)"
    if due.kind == "accept" and (not w or w[0] == "no"):  # H2: never a no to the right offer
        return "refuses a right offer"
    early = sorted(set(w) & set(later_words))
    if early:
        return f"carries a later request early: {early}"
    a = due.ask
    if a is None:
        return None
    if due.kind == "react" and a.kind in ("perception", "memory_answer"):
        return None  # after a right answer she may echo it ("two, right")
    if a.must_not_say and not named_ok and due.rule != "clarify2":
        bad = sorted(set(w) & {x.lower() for x in a.must_not_say})
        if bad:
            return f"names or places it: {bad}"
    if due.kind == "ask" and a.must_say_any and not set(w) & {x.lower() for x in a.must_say_any}:
        return f"missing one of {list(a.must_say_any)}"
    return None


CUT_IN_TEMPLATE = "Wait, that's not right."  # duplex: the stub's line when she cuts in
CUT_IN_INCOMPLETE = " [CURRENTLY SPEAKING, INCOMPLETE]"  # Tau Voice's mark on the line the assistant is still saying
HOLD_LINE = "Hang on, not yet."  # (was "Yes, one sec."); what she says instead of voicing an ask before its station


def join_reaction(reaction: str, line: str) -> str:
    """pacing: her reaction to the beat just done, then the next ask, as one line. When her model's line
 already opens with a short acknowledgement of its own ("Great. Can you..."), the line is kept as it is."""
    reaction, line = (reaction or "").strip(), (line or "").strip()
    if not reaction or not line or line.lower().startswith(reaction.lower()):
        return line
    parts = re.split(r"(?<=[.!])\s+", line, maxsplit=1)
    if len(parts) > 1 and "?" not in parts[0] and len(parts[0].split()) <= 3:
        return line
    return f"{reaction} {line}"


def _free_carries_pending(text: str, due: Due, plot: Any) -> Optional[str]:
    """a free answer (rule ``free``: "anything else?", an offer between asks, a question
 after a change) that voices an ask not yet made, before she stands at its station. None when it does not."""
    if getattr(due, "rule", None) != "free" or not hasattr(plot, "pending_request_words"):
        return None
    hit = sorted(set(_words(text)) & plot.pending_request_words())
    return f"voices an ask before its station: {hit}" if hit else None


# ------------------------------------------------------------------ model clients
def _status(e: BaseException) -> Optional[int]:
    for attr in ("status_code", "code", "http_status"):
        v = getattr(e, attr, None)
        if isinstance(v, int):
            return v
    m = re.search(r"\b(403|5\d\d)\b", str(e)[:300])
    return int(m.group(1)) if m else None


def _usd(model: str, usage: Any) -> float:
    pin, pout = PRICES.get(model, (0.0, 0.0))
    if usage is None:
        return 0.0
    get = (lambda k: usage.get(k)) if isinstance(usage, dict) else (lambda k: getattr(usage, k, None))
    return (int(get("prompt_tokens") or 0) * pin + int(get("completion_tokens") or 0) * pout) / 1e6


class LiteLLMClient:
    """One completion with the primary model, then the fallback model on a 403 or a 5xx (or a timeout)."""

    def __init__(self, model: str, fallback: Optional[str], *, effort: Optional[str], settings: UserSimSettings,
                 completion: Optional[Callable[..., Any]] = None) -> None:
        self.model, self.fallback, self.effort, self.s = model, fallback, effort, settings
        self._completion = completion
        self.fallbacks_used = 0

    def _call(self, model: str, messages: list, max_tokens: int) -> Any:
        if self._completion is None:
            import litellm

            self._completion = litellm.completion
        kw: dict = {"model": model, "messages": messages, "timeout": self.s.timeout_s, "num_retries": self.s.num_retries,
                    "max_completion_tokens": max_tokens}
        effort = self.s.fallback_reasoning_effort if (model == self.fallback and model != self.model) else self.effort
        if effort is not None:
            kw["reasoning_effort"] = effort
            # sent explicitly on every request: litellm.drop_params (harness llm_utils) would otherwise drop it for
            # models litellm does not list
            kw["allowed_openai_params"] = ["reasoning_effort"]
        if self.s.temperature is not None:
            kw["temperature"] = self.s.temperature
        base = __import__("os").path.expandvars((self.s.api_bases or {}).get(model) or "")  # ${AZURE_LUNA_API_BASE}
        if base and "$" not in base:  # unset: no api_base, so the key's own AZURE_API_BASE
            kw["api_base"] = base
        return self._completion(**kw)

    def complete(self, messages: list, max_tokens: Optional[int] = None) -> dict:
        max_tokens = max_tokens or self.s.max_completion_tokens
        t0 = time.perf_counter()
        tried = []
        for model in [self.model] + ([self.fallback] if self.fallback and self.fallback != self.model else []):
            try:
                resp = self._call(model, messages, max_tokens)
                msg = resp.choices[0].message
                usage = getattr(resp, "usage", None)
                return {"text": getattr(msg, "content", None) or "", "model": model, "usage": _usage_dict(usage),
                        "usd": _usd(model, usage), "latency_s": round(time.perf_counter() - t0, 3), "tried": tried}
            except Exception as e:  # noqa: BLE001 - a failed call becomes a fallback or a template line
                code = _status(e)
                tried.append({"model": model, "error": type(e).__name__, "status": code})
                retry = code == 403 or (code is not None and code >= 500) or "Timeout" in type(e).__name__
                if not retry:
                    break
                self.fallbacks_used += 1
        return {"text": None, "model": None, "usage": None, "usd": 0.0, "latency_s": round(time.perf_counter() - t0, 3),
                "tried": tried, "error": tried[-1]["error"] if tried else "no model"}


def _usage_dict(usage: Any) -> Optional[dict]:
    if usage is None:
        return None
    if isinstance(usage, dict):
        return {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
    return {k: getattr(usage, k, None) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}


class StubClient:
    """No network: the line is the template the plot hands over (see ``UserSimulator._line``)."""

    model = "stub"

    def complete(self, messages: list, max_tokens: Optional[int] = None) -> dict:
        return {"text": None, "model": "stub", "usage": None, "usd": 0.0, "latency_s": 0.0, "tried": [], "stub": True}


# ------------------------------------------------------------------ the user simulator
@dataclass
class _Log:
    path: Optional[Path]
    lock: threading.Lock = field(default_factory=threading.Lock)

    def write(self, row: dict) -> None:
        if self.path is None:
            return
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(row, default=str) + "\n")


class UserSimulator:
    def __init__(self, prompts: CallPrompts, *, client: Any, settings: UserSimSettings,
                 spend_cb: Optional[Callable[[str, float], None]] = None, run_dir: Optional[Path] = None) -> None:
        self.prompts = prompts
        self.task = prompts.task
        self.plot = UserPlot(prompts.task)
        self.client = client
        self.s = settings
        self.spend_cb = spend_cb
        self.rng = random.Random(str(settings.seed))
        self._lock = threading.Lock()
        self._prompt_log = _Log(Path(run_dir) / "user_prompts.jsonl" if run_dir else None)
        self._plot_log = _Log(Path(run_dir) / "user_plot.jsonl" if run_dir else None)
        self.lines: list = []
        self.spent_usd = 0.0
        self._used_templates: set = set()

    # -------------------------------------------------------------- runtime API
    @property
    def model_name(self) -> str:
        return getattr(self.client, "model", None) or "stub"

    def stations(self) -> list:
        return [s.as_dict() for s in self.task.stations]

    def may_leave(self, view: dict) -> bool:
        with self._lock:
            return self.plot.may_leave(view)

    # silence policy: the runtime asks whether a silence note is due (to ask the user while it would
    # otherwise hold the user for an owed reply), and writes the clock's notes and nudges into the record
    def silence_peek(self, view: dict) -> Optional[str]:
        """The clock fed with ``view`` first (so a stale state never decides), then what is due at ``view["t"]``."""
        with self._lock:
            t = float(view.get("t") or 0.0)
            self.plot._feed_silence(view, t)
            return self.plot.silence.due(t)

    def silence_rows(self) -> list:
        with self._lock:
            return list(self.plot.silence.events)

    def silence_record(self) -> dict:
        with self._lock:
            return self.plot.silence.record()

    def draft(self, view: dict) -> tuple:
        """H1 remainder: write a line on a copy of her plot and line state (the live state is untouched), so a
 draft from words the assistant then changes can be dropped while a newer draft is already being written.
 Returns (line, copy); ``commit(copy)`` makes it hers. Spend is counted either way."""
        import copy

        with self._lock:
            c = UserSimulator.__new__(UserSimulator)
            c.__dict__.update(self.__dict__)
            c.plot = copy.copy(self.plot)
            for k, v in vars(self.plot).items():
                if k not in ("task", "asks"):
                    setattr(c.plot, k, copy.deepcopy(v))
            c.rng = random.Random()
            c.rng.setstate(self.rng.getstate())
            c._used_templates, c.lines, c._lock, c.spent_usd = set(self._used_templates), list(self.lines), threading.Lock(), 0.0
        line = c.next_line(view)
        with self._lock:
            self.spent_usd += c.spent_usd
        return line, c

    def commit(self, c: "UserSimulator") -> None:
        with self._lock:
            self.plot, self.rng, self._used_templates, self.lines = c.plot, c.rng, c._used_templates, c.lines

    def discard(self, c: Optional["UserSimulator"], why: str = "") -> None:
        """A draft that will not be spoken (its plot log row stays, marked here)."""
        self._plot_log.write({"event": "draft_discarded", "why": why, "lines": (c.lines[len(self.lines):] if c is not None else [])})

    async def anext_line(self, view: dict) -> Optional[dict]:
        return await asyncio.to_thread(self.next_line, view)

    def next_line(self, view: dict) -> Optional[dict]:
        """None (nothing owed now) or {"text", "ask", "about", "end", "kind", "meta"} (see the module docstring)."""
        with self._lock:
            due = self.plot.due(view)
            if due is None:
                return None
            t = float(view.get("t") or 0.0)
            text, end, meta = self._line(due, view)
            if text and _NO_DASH.search(text):  # never an em dash, an en dash or a double hyphen to TTS
                text = _NO_DASH.sub(", ", text).strip(" ,")
            if getattr(due, "prefix", "") and text:  # pacing: "Perfect. Can you put the TV on?"
                text, meta["reaction"] = join_reaction(due.prefix, text), due.prefix
            self.plot.spoke(due, t, text, end=end)
            row = {"t": t, "kind": due.kind, "ask": due.ask.id if due.ask else None, "why": due.why, "rule": due.rule,
                   "notes": due.notes, "text": text, "end": end, **{k: meta.get(k) for k in ("source", "reason", "model", "usd", "latency_s")}}
            self._plot_log.write(row)
            if not text and not end and due.kind != "act":  # a silent act still carries its action
                return None
            if due.kind == "act":  # her own action; the runtime applies it when the line plays (at once if text is "")
                out = {"text": text, "ask": due.ask.id, "about": due.ask.id, "end": False, "kind": "act",
                       "action": dict(due.ask.user_action), "meta": meta}
                self.lines.append({"t": t, **{k: out[k] for k in ("text", "ask", "about", "end", "kind")}, "action": out["action"]})
                return out
            out = {"text": text, "ask": due.ask.id if (due.ask and due.kind in ("ask", "opener", "accept")) else None,  # H2
                   "about": due.ask.id if due.ask else None, "end": bool(end), "kind": due.kind, "meta": meta}
            if getattr(due, "cue", None):  # which cue this line voices
                out["cue"] = due.cue
            self.lines.append({"t": t, **{k: out[k] for k in ("text", "ask", "about", "end", "kind")}})
            return out

    def cut_in_line(self, view: dict, heard: str) -> Optional[dict]:
        """duplex: her line when she cuts in (the auxiliary LLM flagged the assistant as wrong while it
 talks, src/runtime/duplex_user.py). Her usual request (system prompt, the call so far, her frame, the reminder)
 with the assistant's words heard so far last, marked as Tau Voice marks a line still being said; no added
 instruction. The stub says ``CUT_IN_TEMPLATE``. Her plot is not moved (the line is no request and no cue).
 None when her model gives nothing."""
        with self._lock:
            t = float(view.get("t") or 0.0)
            if isinstance(self.client, StubClient):
                text, meta = CUT_IN_TEMPLATE, {"source": "stub", "model": "stub"}
            else:
                v = dict(view, transcript=list(view.get("transcript") or [])
                         + ([{"t0": t, "speaker": "assistant", "text": heard.strip() + CUT_IN_INCOMPLETE}] if heard.strip() else []))
                msgs, frame_ref = self.build_messages(None, v)
                rep = self.client.complete(msgs)
                self._prompt_log.write({"t": t, "kind": "interruption", "ask": None, "request": _redact(msgs, frame_ref),
                                        "response": rep.get("text"), "model": rep.get("model"), "usage": rep.get("usage"),
                                        "usd": rep.get("usd"), "latency_s": rep.get("latency_s"), "tried": rep.get("tried")})
                if rep.get("usd"):
                    self.spent_usd += rep["usd"]
                    if self.spend_cb:
                        self.spend_cb("user line interruption", float(rep["usd"]))
                text, _ = clean_line(rep.get("text"))
                meta = {"source": "model", "model": rep.get("model"), "usd": rep.get("usd"), "latency_s": rep.get("latency_s")}
                w = _words(text)
                if len(w) > self.s.max_words:
                    meta.update(reason=f"too long ({len(w)} words)", rejected=text)
                    text = ""
            if text and _NO_DASH.search(text):
                text = _NO_DASH.sub(", ", text).strip(" ,")
            self._plot_log.write({"t": t, "kind": "interruption", "ask": None, "why": "duplex cut-in", "text": text,
                                  **{k: meta.get(k) for k in ("source", "reason", "model", "usd", "latency_s")}})
            if not text:
                return None
            out = {"text": text, "ask": None, "about": None, "end": False, "kind": "interruption", "meta": meta}
            self.lines.append({"t": t, **{k: out[k] for k in ("text", "ask", "about", "end", "kind")}})
            return out

    # the cue controller (src/runtime/task_cues.py) talks to her plot through these, under her lock
    def push_line(self, text: str, note: str = "", cue: Optional[str] = None) -> None:
        with self._lock:
            self.plot.push_line(text, note, cue)

    def set_goal(self, ask_id: str, goal: dict) -> None:
        with self._lock:
            self.plot.set_goal(ask_id, goal)

    def set_hold(self, ids: list) -> None:
        with self._lock:
            self.plot.set_hold(ids)

    def set_world(self, world: Any) -> None:
        with self._lock:
            self.plot.set_world(world)

    def outcomes(self) -> dict:
        with self._lock:
            return {"task": self.task.id, "variant": self.task.variant, "seed": self.prompts.seed, "model": self.model_name,
                    "spent_usd": round(self.spent_usd, 6), "asks": self.plot.outcomes(), "log": list(self.plot.log),
                    "silence": self.plot.silence.counts(),  # silence policy
                    "notes": list(self.plot.notes), "lines": list(self.lines)}

    def finish(self, run_dir: Optional[Path] = None) -> dict:
        """Write ``user_outcomes.json`` (per-ask outcomes, her notes and lines) to ``run_dir`` (or the build's); call it
 once when the call ends. Returns the same dict."""
        out = self.outcomes()
        target = Path(run_dir) if run_dir else (self._plot_log.path.parent if self._plot_log.path else None)
        if target is not None:
            target.mkdir(parents=True, exist_ok=True)
            (target / "user_outcomes.json").write_text(json.dumps(out, indent=1, default=str))
        return out

    # -------------------------------------------------------------- one line
    def _template(self, due: Due) -> str:
        a = due.ask
        if due.kind in ("ask", "opener", "close", "act") and a is not None and due.template == a.say:  # act
            options = [a.say] + list(a.alternatives)
            fresh = [o for o in options if o not in self._used_templates] or options
            pick = fresh[self.rng.randrange(len(fresh))]
            self._used_templates.add(pick)
            return pick
        return due.template

    def build_messages(self, due: Due, view: dict) -> tuple[list, Optional[str]]:
        """Tau Voice's user request: system prompt, flipped history with notes, her frame, the reminder."""
        rows = []
        for r in view.get("transcript") or []:
            text = (r.get("text") or "").strip()
            if not text:
                continue
            role = "user" if r.get("speaker") == "assistant" else "assistant"
            rows.append((float(r.get("t0", 0.0)), 1, {"role": role, "content": text}))
        for t, note in self.plot.notes:
            rows.append((float(t), 0, {"role": "system", "content": note}))
        rows.sort(key=lambda x: (x[0], x[1]))
        msgs = [{"role": "system", "content": self.prompts.user_system_prompt}]
        # merge consecutive turns of one speaker (the transcript may split a turn)
        for _, _, m in rows:
            if msgs and msgs[-1]["role"] == m["role"] and m["role"] != "system":
                msgs[-1] = {"role": m["role"], "content": msgs[-1]["content"] + " " + m["content"]}
            else:
                msgs.append(dict(m))
        frame_ref = None
        fp = view.get("frame_path") if self.s.see_frame else None
        if fp and Path(fp).is_file():
            data = Path(fp).read_bytes()
            mime = "image/png" if str(fp).lower().endswith(".png") else "image/jpeg"
            msgs.append({"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64," + base64.b64encode(data).decode("ascii"),
                                                    "detail": self.s.frame_detail}}]})
            frame_ref = str(fp)
        msgs.append({"role": "system", "content": self.prompts.reminder})
        return msgs, frame_ref

    def _line(self, due: Due, view: dict) -> tuple[str, bool, dict]:
        tmpl = self._template(due)
        meta: dict = {"source": "template"}
        named_ok = self.task.voice or bool(due.ask and self.plot.state[due.ask.id].named)  # voice: she names it from the start
        if isinstance(self.client, StubClient):
            # offline stand-in for her model's latency, only where a live line calls her model
            model_line = due.kind not in ("opener", "act") and not (due.kind == "accept" and view.get("accept_offer", "template") != "model")
            lat = self._stub_latency() if model_line else 0.0
            if lat > 0:
                time.sleep(lat)
            text, stop = clean_line(tmpl)
            return text, stop or due.kind == "close", {"source": "stub", "model": "stub", "latency_s": round(lat, 3)}
        if due.kind == "accept" and view.get("accept_offer", "template") != "model":  # H2: the plot's own line
            text, _ = clean_line(tmpl)
            return text, False, {"source": "plot_template", "reason": "accepted the assistant's offer of her next ask"}
        if due.kind == "cue":  # a cue line (a change of mind, "is it this one?") is spoken exactly as the task writes it
            text, _ = clean_line(tmpl)
            return text, False, {"source": "task_file", "reason": "cue line"}
        if due.kind == "answer" and due.rule == "look":  # asked to look round, she moves on and says so
            text, _ = clean_line(tmpl)
            return text, False, {"source": "plot_template", "reason": "she looks round in the next room"}
        if due.kind == "correct" and due.rule == "follow_up":  # her one follow-up, as the task writes it
            text, _ = clean_line(tmpl)
            return text, False, {"source": "task_file", "reason": "her one follow-up for the stage (still_say), word for word"}
        if due.kind == "correct" and due.rule == "help":  # "what should I do?", never naming a cause
            text, _ = clean_line(tmpl)
            return text, False, {"source": "plot_template", "reason": "help ask before giving up"}
        if due.kind == "answer" and due.rule == "check":  # what she sees when asked to check, in plain words
            text, _ = clean_line(tmpl)
            return text, False, {"source": "plot_template", "reason": "check answer: what she can see"}
        if due.kind in ("ask", "opener") and due.ask is not None and due.ask.verbatim and due.template == due.ask.say:
            text, _ = clean_line(tmpl)  # B1 cues: a cue line is spoken exactly as the scenario writes it
            return text, False, {"source": "task_file", "reason": "verbatim cue line"}
        if due.kind in ("opener", "act"):  # the hello and her own action come from the task file, no model call
            text, _ = clean_line(tmpl)
            return text, False, {"source": "task_file", "reason": f"{due.kind} spoken from the task file"}
        msgs, frame_ref = self.build_messages(due, view)
        rep = self.client.complete(msgs)
        logged = _redact(msgs, frame_ref)
        self._prompt_log.write({"t": view.get("t"), "kind": due.kind, "ask": due.ask.id if due.ask else None, "request": logged,
                                "response": rep.get("text"), "model": rep.get("model"), "usage": rep.get("usage"),
                                "usd": rep.get("usd"), "latency_s": rep.get("latency_s"), "tried": rep.get("tried")})
        if rep.get("usd"):
            self.spent_usd += rep["usd"]
            if self.spend_cb:
                self.spend_cb(f"user line {due.kind} {due.ask.id if due.ask else ''}".strip(), float(rep["usd"]))
        meta.update(model=rep.get("model"), usd=rep.get("usd"), latency_s=rep.get("latency_s"), tried=rep.get("tried"))
        if rep.get("text") is None:
            text, stop = clean_line(tmpl)
            meta.update(source="template_fallback", reason=f"model failed: {rep.get('error')}")
            return text, stop or due.kind == "close", meta
        text, stop = clean_line(rep["text"])  # the scenario names no persona, so only "User:" and "Me:" tags
        if stop and due.kind not in ("close", "checkin"):
            # review (daily-user lens): "Anything else?" answered with "Bye. ###STOP###" mid-plan would lose every
            # later ask; the plot ends the call, her model only at the goodbye or after her check-ins
            meta["stop_ignored"] = True
            stop = False
        if stop and due.kind == "checkin" and self.plot.state[due.ask.id].checkins + 1 < self.plot.MAX_CHECKINS:
            meta["stop_ignored"] = True
            stop = False
        if not text and not stop:
            # silence policy: the nudge owes a check-in; a note may be answered with silence
            if due.kind in ("ask", "opener", "close", "correct", "giveup") or (due.kind == "silence" and due.rule == "nudge"):
                text, _ = clean_line(tmpl)
                meta.update(source="template_fallback", reason="empty reply where a line is owed")
            else:
                meta.update(source="model", reason="silence")
            return text, due.kind == "close", meta
        bad = check_line(text, due, named_ok=named_ok, max_words=self.s.max_words,
                         later_words=frozenset(self.plot.later_words(due.ask))) if text else None
        early = _free_carries_pending(text, due, self.plot) if text and not bad else None
        if text and not bad and due.kind == "silence" and hasattr(self.plot, "pending_request_words"):
            # silence policy: a check-in on a silence note never voices a request before its station
            hit = sorted(set(_words(text)) & self.plot.pending_request_words())
            if hit:
                meta.update(source="template_fallback", reason=f"silence line voices an ask early: {hit}", rejected=text)
                text, _ = clean_line(tmpl)
                return text, False, meta
        if early:
            meta.update(source="template_fallback", reason=early, rejected=text)
            return HOLD_LINE, False, meta
        if bad:
            meta.update(source="template_fallback", reason=bad, rejected=text)
            text, _ = clean_line(tmpl)
        else:
            meta["source"] = "model"
        return text, stop or due.kind == "close", meta

    def _stub_latency(self) -> float:
        spec = self.s.stub_latency_s
        if not spec:
            return 0.0
        r = self.__dict__.setdefault("_lat_rng", random.Random(f"{self.s.seed}:stub_latency"))
        return draw_s(spec, r, "stub_latency_s")


def _redact(msgs: list, frame_ref: Optional[str]) -> list:
    out = []
    for m in msgs:
        c = m.get("content")
        if isinstance(c, list):
            c = [p if p.get("type") != "image_url" else {"type": "image_ref", "path": frame_ref, "detail": p["image_url"].get("detail")}
                 for p in c]
        out.append({"role": m["role"], "content": c})
    return out


def build_user_simulator(prompts: CallPrompts, config: Optional[dict] = None, *,
                         completion: Optional[Callable[..., Any]] = None) -> UserSimulator:
    """``config``: ``client`` ("luna" or "stub", default stub), ``spend_cb(what, usd)``, ``run_dir``, and any
 ``UserSimSettings`` field (``model``, ``seed``, ``stub_latency_s``,...). ``completion`` replaces
 ``litellm.completion`` (tests). In voice mode she does not see her own frame."""
    cfg = dict(config or {})
    settings = UserSimSettings(**{k: cfg[k] for k in UserSimSettings.__dataclass_fields__ if k in cfg})
    if prompts.mode != "audio_visual":
        settings.see_frame = False
    kind = cfg.get("client", "stub")
    if kind == "stub":
        client: Any = StubClient()
    elif kind == "luna":
        if settings.model.startswith("openrouter/"):
            from homeworld.sim.world_paths import machine_path
            from tau2.worlds import load_api_key

            load_api_key(settings.key_file or machine_path("openrouter_key_file"), settings.key_name)  # status only
        client = LiteLLMClient(settings.model, settings.fallback_model, effort=settings.reasoning_effort, settings=settings,
                               completion=completion)
    else:
        raise ValueError(f"client must be luna or stub, got {kind!r}")
    return UserSimulator(prompts, client=client, settings=settings, spend_cb=cfg.get("spend_cb"), run_dir=cfg.get("run_dir"))


__all__ = ["UserSimSettings", "UserSimulator", "build_user_simulator", "clean_line", "check_line", "LiteLLMClient", "StubClient"]
