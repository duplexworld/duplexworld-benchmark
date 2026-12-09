# the text + vision baseline for the In-car (driving) world: GPT-6 Astra on the Responses API as the turn-based assistant, its text ledger and its cue policy
"""Plain words: the same drive, as a text chat with pictures. The driver's own words reach the assistant as text, with the
dashcam picture and the car's screen each time it is asked, and it answers with words and tool calls. A model that cannot do
live audio can still sit the test. Like screening a driving instructor by text messages and dashcam photos before the real
drive.

**Say it out loud:** "The same drive as a text chat with photos: the assistant reads what the driver says and looks at the
camera, and anything that only exists as sound never reaches it, yet is still scored."

This is ``cardrive.brains.LiveAssistant``'s ``decide(obs)`` contract (``{"said", "tools", "usd", "tokens",...}``, called
again with the results while it asks for tools) on ``litellm.responses`` instead of Gemini's generateContent. The helpers
(``_responses_model``, ``to_responses_tools``, ``to_responses_input``, ``read_responses``) are copied from Pedestrian World's
``src/call/text.py`` (nothing is imported across worlds).

KNOWN BUG, why the Responses API is called directly: ``litellm.completion`` on ``azure/responses/gpt-6-astra`` drops Astra's
function_call when the same reply also has a message. Both parts of ``output`` are read here.

Cue policy (``CUE_POLICY``, the ruling of as Pedestrian and Home World): the assistant gets exactly what a
text-and-camera chat product gets, the driver's words and the pictures. A sound clip (the radio, an advert, a horn, an
overheard voice: a world cue with ``subject.sound``) exists only as sound, so it is not delivered, and it is still scored (the
world's scorers are untouched; a text agent can only miss a useful sound cue, and that is counted at aggregation). On the
text path the drive loop has never delivered a clip (``staged_cues.py``: "the offline text path has no microphone"), and this
class reads only ``heard`` (the driver's line), the pictures, the state, a highway alert and the tool results from the
turn's ``obs``; the stand-in-only keys (``world_cues``, ``cue``, ``stage_oracle``...) are never read. ``withheld_sounds``
lists the clips of a call for the record. The driver's own aside (a ``subject.line`` cue) is his words and is delivered.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

from .brains import CAR_KEYS, NAV_KEYS, LiveAssistant, passing_fault

CUE_POLICY = "audio-only cues not delivered, scored"
MODEL_PREFIX = "azure/gpt-6-astra-"        # the id of CALIFORNIAWORLD_ASSISTANT_MODEL, then the effort: azure/gpt-6-astra-medium
DEFAULT_MODEL = "azure/gpt-6-astra-medium"
API_MODEL = "azure/gpt-6-astra"            # what litellm.responses takes (the deployment)
PRICE_IN, PRICE_OUT, PRICE_CACHED = 10.0, 50.0, 1.0   # USD per 1M tokens: GPT-6 Astra's list (cached input 1)
PRICES = {"in": PRICE_IN, "cached_in": PRICE_CACHED, "out": PRICE_OUT, "source": "OpenAI list price as the other worlds' text modes (tau2.user.fallback.PRICE)"}
TRY_S = (90.0, 120.0, 150.0)               # each try's time limit, in turn
BACKOFF_S = (2.0, 5.0)
MAX_OUTPUT_TOKENS = 8000
KEEP_MIN_TURNS, KEEP_MAX_TURNS = 8, 16     # the chat keeps this many latest turns, cut back to the first in one go (the prompt cache holds between cuts)
TEXT_LEDGER = "text_ledger.jsonl"
TEXT_LEDGER_RESERVE_USD = 2.0              # a text call's reserve on its own ledger; never a stop
# the text drive's wake rate. The world's "events" wake asks the assistant on every approach tick (0.25 s
# near a junction) and on every dashcam picture of a staged task; on the wall clock that is free, here each is a billed
# call. The assistant is asked for those two reasons at most once per this many WORLD seconds since its last request
# (a picture: PICTURE_FAR_S, or PICTURE_NEAR_S while a visual cue is within its read distance). The driver speaking, a
# manoeuvre changing, an alert, a miss, a stop, the arrival and the quiet check wake it at once, as before.
WAKE_GAPS = {"approach": 1.0, "picture_far": 4.0, "picture_near": 1.0}


def is_astra_text(model: Optional[str]) -> bool:
    """A model id of this mode: ``azure/gpt-6-astra-<effort>``."""
    return bool(model) and str(model).startswith(MODEL_PREFIX)


def effort_of(model: str) -> str:
    return str(model)[len(MODEL_PREFIX):] or "medium"


def wake_gaps() -> dict:
    """``WAKE_GAPS``, each overridable by CALIFORNIAWORLD_TEXT_WAKE_<NAME>_S (an experiment's switch; recorded in the call)."""
    out = dict(WAKE_GAPS)
    for k in out:
        v = os.environ.get(f"CALIFORNIAWORLD_TEXT_WAKE_{k.upper()}_S")
        if v:
            out[k] = float(v)
    return out


# ---------------------------------------------------------------- the Responses API (copied from Pedestrian World's src/call/text.py)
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


def read_responses(r: Any) -> dict:
    """Every message text and every function_call of a Responses reply, and its cost (cached input at its own price)."""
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
    usd = ((p_in - cached) * PRICE_IN + cached * PRICE_CACHED + out_t * PRICE_OUT) / 1e6 if u else 0.0
    return {"text": "\n".join(texts), "calls": calls, "usd": usd, "usage": {"in": p_in, "cached": cached, "out": out_t} if u else None}


def _jpeg_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


# ---------------------------------------------------------------- the assistant
class AstraAssistant(LiveAssistant):
    """GPT-6 Astra as the turn-based assistant: each time the drive loop asks, the driver's words, the car's state (what
 changed) and the dashcam picture and the car's screen; its function calls are run by the loop and their replies given back
 (up to ``MAX_ROUNDS`` rounds a turn). Billed: built only for a live run. The chat is kept as chat-completions messages and
 sent as Responses items; only the newest turn keeps its pictures."""

    kind = "astra-text"

    def __init__(self, system: str, tools: list[dict], *, model: str = DEFAULT_MODEL, keep_min: int = KEEP_MIN_TURNS, keep_max: int = KEEP_MAX_TURNS,
                 go_ahead: bool = False, responses_fn: Any = None, log_path: Optional[Path] = None, sleep: Any = time.sleep) -> None:
        # (deliberately not LiveAssistant.__init__: no Gemini client; ``compact`` and the state keys are reused)
        if responses_fn is None:
            if not go_ahead and os.environ.get("CALIFORNIAWORLD_LIVE_GO_AHEAD") != "1":
                raise PermissionError("a live brain makes billed calls: it needs the opt-in (CALIFORNIAWORLD_LIVE_GO_AHEAD=1)")
            from tau2.domains.calc.envfile import load_calc_env

            load_calc_env()  # the harness's key file; nothing printed
        self._responses_fn, self._sleep = responses_fn, sleep
        self.system, self.model, self.effort = system, model, effort_of(model)
        self.priced_as, self.prices = model, PRICES
        self.tools_chat = tools                       # the harness's to_openai_chat output
        self.tools = to_responses_tools(tools)
        self.keep_min, self.keep_max = keep_min, keep_max
        self.msgs: list[dict] = []
        self._open_ids: list = []                     # the last reply's call ids, answered by the next results
        self.last_state: Optional[dict] = None
        self.earlier = {"turns": 0, "driver": [], "said": [], "tools": set()}
        self.thinking = [{"effort": self.effort}]     # (call.json's "thinking")
        self.usd = 0.0
        self.calls_made = 0
        self.tokens = {"in": 0, "cached": 0, "out": 0}
        self.log_path = Path(log_path) if log_path else None

    # ---- the chat
    def _remember(self, dropped: list) -> None:
        for m in dropped:
            if m["role"] == "user":
                self.earlier["turns"] += 1
                mm = re.search(r'The driver said: "(.*?)"', _text_of(m))
                if mm:
                    self.earlier["driver"].append(mm.group(1)[:80])
            elif m["role"] == "assistant":
                if m.get("content"):
                    self.earlier["said"].append(str(m["content"])[:80])
                for tc in m.get("tool_calls") or []:
                    self.earlier["tools"].add(tc["function"]["name"])

    def note_results(self, results: list[dict]) -> None:
        """The replies to the last round's calls when the turn has no rounds left: given back without a new call, so the chat
 never has a function call unanswered."""
        self._answer(results)

    def _answer(self, results: list[dict]) -> None:
        ids, self._open_ids = self._open_ids, []
        by_name: dict = {}
        for r in results:
            by_name.setdefault(r["name"], []).append(r)
        for cid, name in ids:
            r = (by_name.get(name) or [None]).pop(0)
            self.msgs.append({"role": "tool", "tool_call_id": cid, "name": name,
                              "content": json.dumps(r["result"] if r is not None else {"ok": False, "error": "not run"}, default=str)})

    def _turn_text(self, obs: dict) -> str:
        # (the same words as the Gemini text assistant: the driver's line, the time and the car now, what changed)
        return (f"Navigation: {obs['alert']['text']}\n" if obs.get("alert") else "") \
            + (f"The driver said: \"{obs['heard']}\"\n" if obs.get("heard") else "") \
            + f"At {obs.get('t', 0):.0f} s. The car now (what changed): " + json.dumps(self.compact(obs["state"]), separators=(",", ":"))

    def _push_turn(self, obs: dict) -> None:
        for m in self.msgs:   # (only the newest turn keeps its pictures)
            if m["role"] == "user" and isinstance(m["content"], list):
                m["content"] = [c for c in m["content"] if c.get("type") == "text"]
        parts: list = [{"type": "text", "text": self._turn_text(obs)}]
        for b in (obs.get("picture"), obs.get("screen")):   # (Level 2: the dashcam and the car's screen; Level 1 has neither)
            if b:
                parts.append({"type": "image_url", "image_url": {"url": _jpeg_url(b), "detail": "high"}})
        self.msgs.append({"role": "user", "content": parts})
        starts = [i for i, m in enumerate(self.msgs) if m["role"] == "user"]
        if len(starts) > self.keep_max:   # (cut in one go to the last keep_min turns, a turn from its user message on)
            cut = starts[-self.keep_min]
            self._remember(self.msgs[:cut])
            self.msgs = self.msgs[cut:]

    def _context(self) -> list:
        msgs = self.msgs
        if self.earlier["turns"] and msgs and msgs[0]["role"] == "user" and isinstance(msgs[0]["content"], list):
            head = (f"(Earlier in the call, {self.earlier['turns']} turns: the driver said " + "; ".join(f'"{d}"' for d in self.earlier["driver"][-3:])
                    + (f"; you said \"{self.earlier['said'][-1]}\"" if self.earlier["said"] else "")
                    + (f"; you called {', '.join(sorted(self.earlier['tools']))}" if self.earlier["tools"] else "") + ".)\n")
            first = {**msgs[0], "content": [{"type": "text", "text": head + msgs[0]["content"][0]["text"]}, *msgs[0]["content"][1:]]}
            msgs = [first, *msgs[1:]]
        return [{"role": "system", "content": self.system}, *msgs]

    def _call(self, items: list) -> Any:
        """One ``litellm.responses`` call, three tries on a passing fault (a time out, a lost connection, a 429 or a 5xx);
 the last try leaves this turn's pictures out, the words kept."""
        fn = self._responses_fn
        if fn is None:
            import litellm

            fn = litellm.responses
        last = len(TRY_S) - 1
        for attempt, timeout in enumerate(TRY_S):
            try:
                return fn(model=API_MODEL, input=items, tools=self.tools, reasoning={"effort": self.effort},
                          max_output_tokens=MAX_OUTPUT_TOKENS, timeout=timeout)
            except Exception as e:  # noqa: BLE001
                if attempt == last or not passing_fault(e):
                    raise
                if attempt + 1 == last:
                    items = [{**it, "content": [p for p in it["content"] if p.get("type") != "input_image"]}
                             if isinstance(it.get("content"), list) else it for it in items]
                self._sleep(BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)])

    def decide(self, obs: dict) -> dict:
        # (the cue policy, in code: only these keys of ``obs`` are read, see the module's doc)
        if obs.get("results"):
            self._answer(obs["results"])
        else:
            self._push_turn(obs)
        t0 = time.perf_counter()
        r = read_responses(self._call(to_responses_input(self._context())))
        sec = time.perf_counter() - t0
        said, calls = (r["text"] or "").strip(), r["calls"]
        msg: dict = {"role": "assistant", "content": said or None}
        if calls:
            msg["tool_calls"] = [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in calls]
        self.msgs.append(msg)
        self._open_ids = [(c["id"], c["name"]) for c in calls]
        u = r["usage"] or {}
        self.usd += r["usd"]
        self.calls_made += 1
        for k in self.tokens:
            self.tokens[k] += int(u.get(k) or 0)
        if self.log_path is not None:
            with self.log_path.open("a") as fh:
                fh.write(json.dumps({"n": self.calls_made, "t": obs.get("t"), "round_results": bool(obs.get("results")), "seconds": round(sec, 2),
                                     "usage": r["usage"], "usd": round(r["usd"], 6), "said": said, "calls": [{"name": c["name"], "args": c["args"]} for c in calls]}) + "\n")
        return {"said": said, "tools": [{"name": c["name"], "args": c["args"]} for c in calls], "usd": r["usd"],
                "tokens": {"in": int(u.get("in") or 0), "out": int(u.get("out") or 0), "cached": int(u.get("cached") or 0)},
                "priced_as": self.priced_as, "seconds": round(sec, 2), "model": self.model, "thinking": self.thinking[0]}


def _text_of(m: dict) -> str:
    c = m.get("content")
    return c if isinstance(c, str) else " ".join(p.get("text", "") for p in c or [] if isinstance(p, dict))


# ---------------------------------------------------------------- the cue policy, for the record
def withheld_sounds(record_dir: Path) -> list:
    """The sound clips of a call (``staged.json`` ``heard.sounds``): audio-only world cues the text assistant was not given."""
    f = Path(record_dir) / "staged.json"
    if not f.is_file():
        return []
    sounds = ((json.loads(f.read_text()).get("heard") or {}).get("sounds")) or []
    return [{"id": s.get("id"), "kind": s.get("kind"), "t0": s.get("t0"), "file": s.get("file"), "words": s.get("words"), "delivered": False} for s in sounds]


def cue_record(record_dir: Optional[Path] = None) -> dict:
    return {"cue_policy": CUE_POLICY, **({"audio_only_cues": withheld_sounds(record_dir)} if record_dir is not None else {})}


# ---------------------------------------------------------------- the text ledger (its own: the live ledger and its go-ahead caps are untouched)
def ledger_path(root: Path) -> Path:
    """The text ledger in the world's experiments folder (config/world.yaml paths.experiments, CALIFORNIAWORLD_EXPERIMENTS)."""
    import yaml

    cfg = yaml.safe_load((Path(root) / "config/world.yaml").read_text())
    return (Path(root) / (os.environ.get("CALIFORNIAWORLD_EXPERIMENTS") or cfg["paths"]["experiments"])).resolve() / TEXT_LEDGER


def ledger_rows(path: Path) -> list:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.is_file() else []


def ledger_spent(rows: list) -> float:
    """The measured spend of the ended calls, and the reserve of a call that began and never ended (a call that broke off counts in full)."""
    final = {(r["scenario"], r["name"]): r["usd"] for r in rows if "usd" in r}
    return sum(final.values()) + sum(r["reserved_usd"] for r in rows if "reserved_usd" in r and (r["scenario"], r["name"]) not in final)


def text_gate(root: Path, scenario: str, name: str, model: str) -> dict:
    """The check before a billed text call. No per-call money stop. An optional cap on this ledger alone,
 CALIFORNIAWORLD_TEXT_LEDGER_CAP_USD (unset: none); it is never read from, or added to, the live ledger's go-ahead caps."""
    from tau2.worlds.call_caps import assert_call_caps   # the one 10 minute cap, checked before any billed call, as live_gate

    assert_call_caps()
    path = ledger_path(root)
    spent = ledger_spent(ledger_rows(path))
    cap = float(os.environ.get("CALIFORNIAWORLD_TEXT_LEDGER_CAP_USD") or 0.0)
    if cap and spent + TEXT_LEDGER_RESERVE_USD > cap + 1e-9:
        raise SystemExit(f"the text ledger is at {spent:.2f} USD; a {TEXT_LEDGER_RESERVE_USD} USD reserve would pass its {cap:.2f} USD cap")
    return {"ledger": str(path), "spent_usd": round(spent, 4), "reserve_usd": TEXT_LEDGER_RESERVE_USD, "cap_usd": cap or None}


def text_reserve(gate: dict, scenario: str, name: str, model: str) -> None:
    """The reserve row, written once the call's record folder is made (a refused call leaves no reserve on the ledger)."""
    Path(gate["ledger"]).parent.mkdir(parents=True, exist_ok=True)
    with open(gate["ledger"], "a") as fh:
        fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "scenario": scenario, "name": name, "model": model,
                             "reserved_usd": gate["reserve_usd"]}) + "\n")


def text_settle(gate: dict, scenario: str, name: str, model: str, usd: float, agent_usd: float) -> None:
    with open(gate["ledger"], "a") as fh:
        fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "scenario": scenario, "name": name, "model": model,
                             "usd": round(usd, 5), "assistant_usd": round(agent_usd, 5)}) + "\n")
