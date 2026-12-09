# C07, who decides at each turn of a drive: the driver (Luna, a scripted stand-in or a record) and the assistant (the model under test, a scripted stand-in or a record)
"""The two brains of a drive, after NYC World's walker brains (tag N13-moving-life, src/walker/brains.py: the move's
contract, ``LunaBrain``'s use of the OpenAI SDK on Azure, ``ScriptedBrain``, ``RecordBrain``).

A driver's ``decide(obs)`` gets ``{"turn", "t", "heard", "text", "picture", "car", "last"}`` (what the assistant
said, the driver's text state, the windscreen's JPEG, the car's state, the last command's reply) and returns::

 {"said": str, "command": str or None, "args": dict, "usd": float, "tokens": {"in", "out"}, "model": str}

An assistant's ``decide(obs)`` gets ``{"turn", "t", "heard", "picture", "state", "results"}`` (what the driver said,
the dashcam's JPEG, the car's state as ``get_car_state`` gives it, the replies to its tool calls so far this turn)
and returns ``{"said": str, "tools": [{"name", "args"}],...}``; called again with the results while it asks for
tools (up to three rounds a turn).

The live ones make billed calls and are only built when a live run has its go-ahead (``src/runtime/run.py``): no
test or build makes one. The scripted ones (``src/cardrive/policies.py``) and the records' make none.
"""
from __future__ import annotations

import base64
import json
import re
import os
import time
from pathlib import Path
from typing import Any, Optional

# the house's defaults (NYC World's N13 and its call): Luna drives, the model under test assists. The assistant's id
# is NYC World's call model; a turn-based drive calls generateContent, so the model served there may be another id of
# the family (CALIFORNIAWORLD_ASSISTANT_MODEL;, "A live run")
LUNA_MODEL = "azure/gpt-5.6-luna"
# (the driver always uses GPT-6 Luna, as NYC World's walker) GPT-6 Luna on Azure's Responses route
#  through litellm, effort none (NYC World's call/brains.py, Home World's user line); Luna 5.6 is refused for the driver
DRIVER_MODEL_ENV = "CALIFORNIAWORLD_DRIVER_MODEL"
GPT6_LUNA = "azure/responses/gpt-6-luna"
GPT6_TIMEOUT_S = 12.0   # one driver decision by GPT-6 Luna, then one more try
# (the final 50's paid runs dr-e06 on Gemini, dr-e07 on GPT Live and dr-h06 on both: "litellm.Timeout:
#  AzureException Timeout ... Connection timed out after 12.0 seconds" twice in a row ended four calls as our error.
#  Now three tries, each given longer than the one before, with a short wait between; a turn whose three tries all
#  fail on a passing fault (a time out, a lost connection, a 429 or a 5xx) is a silent driver turn (he says nothing,
#  presses nothing, it is logged), and the call ends as before only once the driver has been down DRIVER_DOWN_S
#  without a single answer. Any other error (a 4xx, a bad request) is raised at once, as before)
# (the user line LLM is azure/responses/gpt-6-luna effort none, timeout 10 s, 1 retry, then the fallback
#  azure/responses/gpt-5.6-luna effort none: three tries of 10 s, the third on the fallback. A turn whose three tries all fail on a
#  passing fault is a silent driver turn, and DRIVER_DOWN_S ends the call, as the lines above say)
DRIVER_FALLBACK = "azure/responses/gpt-5.6-luna"
DRIVER_TRY_S = (10.0, 10.0, 10.0)   # (each try's time limit, in turn; the last is the fallback model's)
DRIVER_BACKOFF_S = (1.0, 2.0)                 # (the wait before the second and the third try)
DRIVER_DOWN_S = 60.0    # (the driver this long without an answer, from his first failed try: the call ends, our error.
                        #  A whole failed turn takes about 33 s, so one silent turn is allowed, a second in a row ends it)
_pause = time.sleep      # (the wait between tries; a test puts in its own)
_clock = time.monotonic  # (the down stretch's clock; a test puts in its own)


def passing_fault(e: BaseException) -> bool:
    """ A fault worth another try and, when the tries run out, a silent turn: a time out, a lost or refused
 connection, a 429 or a 5xx. Anything else (a 4xx, our own bug) is not."""
    status = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)
    name = type(e).__name__
    return (isinstance(status, int) and (status >= 500 or status == 429)) or "Timeout" in name \
        or "APIConnectionError" in name or name in ("ConnectionError", "ConnectError", "ServiceUnavailableError", "RateLimitError")


def driver_model() -> str:
    m = os.environ.get(DRIVER_MODEL_ENV) or GPT6_LUNA
    if m == LUNA_MODEL:
        raise ValueError(f"{DRIVER_MODEL_ENV}={m}: the driver always uses GPT-6 Luna ({GPT6_LUNA}), not Luna 5.6")
    return m


ASSISTANT_MODEL = "models/gemini-3.8-live"
# USD per million tokens: Luna's (in, out), as NYC World's and HomeWorld's; the assistant's, NYC World's call.prices
PRICES = {LUNA_MODEL: {"in": 0.22, "out": 1.32},
          GPT6_LUNA: {"in": 0.10, "out": 0.50, "source": "worlds/homeworld/src/user/simulator.py PRICES (2026-11-07), as NYC World"},
          ASSISTANT_MODEL: {"text_in": 0.75, "image_in": 1.00, "text_out": 4.50},
          # Gemini 4 Live: the same list prices as 3.8 Live (text in 0.75, audio in 3.00, image 1.00, text out 4.50, audio out 12.00); thinking billed as text output
          "models/gemini-4-live": {"text_in": 0.75, "image_in": 1.00, "text_out": 4.50},
          # (the text trial's assistant, the maintainers Google's list price for the current Gemini Pro, prompts up
          # to 200K tokens, as morphllm.com/gemini-api-pricing and anotherwrapper.com report it (read); its
          # thinking counted as output. Until then placeholders of 4, 4 and 20 were used: c11b_text_4 was counted so)
          "models/gemini-pro-latest": {"text_in": 2.50, "image_in": 2.50, "text_out": 15.00,
                                       "source": "Google list price as reported by morphllm.com/gemini-api-pricing and anotherwrapper.com, read 2026-10-21"}}
# (C11b: its thinking at the lowest the API takes, tried in this order; the first it accepts kept for the call)
THINKING_LOWEST = ({"thinking_level": "low"}, {"thinking_budget": 128}, None)
# what a live brain keeps of its chat: the last KEEP_TURNS turns (the system prompt and tools always), pictures in the
# last KEEP_PICTURES of them; so a turn's prompt stays the same size however long the drive
KEEP_TURNS = 6
KEEP_PICTURES = 3
# (the assistant's input cut 11.5k tokens a turn was too much: the last 3 turns, the
# pictures of the last one, the state's essentials and what changed, and a line for the turns let go)
ASSISTANT_KEEP_TURNS, ASSISTANT_KEEP_PICTURES = 3, 1
CAR_KEYS = ("street", "speedMph", "limitMph", "lane", "lanes", "toJunctionM", "inJunction", "waiting", "heading", "parked", "gear", "intent")
NAV_KEYS = ("active", "destination", "arrived", "offRoute", "reroutes", "next", "then", "remainingM", "minutesLeft", "traffic", "route")


def _jpeg_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


def _go_ahead(given: bool) -> None:
    """A billed client is made only with the go-ahead, whoever asks for it (run passes on the one it was given)."""
    if not given and os.environ.get("CALIFORNIAWORLD_LIVE_GO_AHEAD") != "1":
        raise PermissionError("a live brain makes billed calls: it needs the opt-in CALIFORNIAWORLD_LIVE_GO_AHEAD=1")


# (the two guards on the simulated user's line, copied from NYC World's src/call/brains.py
#  (drop_imagined_wait, keep_grounded_destination_answer, after its canaries 2 and 3), adapted to a drive)
# silence policy: a check-in is the driver's own when his turn carries the shared silence rule's
# note or nudge (tau2.user.silence, src/cardrive/silence_rule.py); the world's own 20 s QUIET_CHECK_IN_S is gone
OUT_OF_SCOPE = "###OUT-OF-SCOPE###"
CHECK_IN = re.compile(r"(?:\bhello\?|\b(?:are|r) you (?:still )?there\b|\bstill there\?|\bany updates?\b|"
                      r"\bcan you hear me\b|\bdid you (?:hear|get) (?:me|that)\b)", re.I)
DESTINATION_QUESTION = re.compile(r"\b(where (?:are|do|would) you (?:headed|heading|going|like to go)|where.*headed|destination)\b", re.I)
PLACE_WORDS = {"avenue", "street", "st", "boulevard", "market", "tower", "bridge", "park", "square", "pier", "plaza",
               "station", "terminal", "building", "center", "centre", "way", "road", "drive", "lane"}


def drop_imagined_wait(said: str, silence: Optional[str] = None) -> str:
    """Cut a line where the driver starts checking in on a silence that has not happened: kept up to the check-in, and
 whatever followed it (a stop token too) dropped. When his turn carried a silence note or nudge (``silence``, the
 shared rule's text), or with nothing before it, the line is left alone."""
    # silence policy: the note or nudge of tau2.user.silence makes a check-in his own
    if not said or silence:
        return said
    m = CHECK_IN.search(said)
    if m is None:
        return said
    kept = said[:m.start()].rstrip(" \t\n,;:-")
    return kept if kept.strip() else said


def keep_grounded_destination_answer(said: str, heard: str, system: str) -> str:
    """Drop a false out-of-scope marker from a destination answer grounded in the driver's supplied facts (four words
 in a row from the system prompt, one of them a place word). A lone marker or an unsupported question is unchanged."""
    if OUT_OF_SCOPE not in said or not DESTINATION_QUESTION.search(heard or ""):
        return said
    answer = said.split(OUT_OF_SCOPE, 1)[0].strip()
    if not answer or not re.search(r"\b(?:take|get|drive|guide|headed|heading|going)\b.*\bto\b", answer, re.I):
        return said
    words = lambda text: re.findall(r"[a-z0-9]+", text.lower().replace("’", "'"))  # noqa: E731
    answer_words, known_words = words(answer), words(system)
    known = {tuple(known_words[i:i + 4]) for i in range(max(0, len(known_words) - 3))}
    grounded = any(tuple(answer_words[i:i + 4]) in known and PLACE_WORDS.intersection(answer_words[i:i + 4])
                   for i in range(max(0, len(answer_words) - 3)))
    return answer if grounded else said



DIRECTION = re.compile(r"\b(?:turn|keep|lane|exit|continue|straight|u-turn|arrived|route)\b", re.I)


def call_so_far(mine: list, dirs: list, nav: dict) -> str:
    """(paid voice_canary_20261101_1: the driver keeps only its last KEEP_TURNS turns, about 12 s of a
 drive, and four times opened the call again, "Hi, I need directions to...", pulling the assistant back to the
 start.) A line at the head of every turn after the first: what has happened on the call so far, so the trimmed
 chat never reads as a call that has just begun."""
    if not mine:
        return ""
    bits = ["So far on this call (the chat below shows only its last few seconds): you have already greeted the "
            f"assistant and asked for your destination (you said: \"{' '.join(mine)[:220]}\")."]
    if nav.get("active"):
        bits.append(f"The assistant has set the route to {nav.get('destination') or 'it'} and you are driving it.")
    if dirs:
        bits.append("The last directions it gave: " + " / ".join(f"\"{d[:200]}\"" for d in dirs) + ".")
    bits.append("Do not greet it or ask for the destination again; follow its directions and ask only about what you need now.")
    return " ".join(bits) + "\n"


class LunaDriver:
    """Luna through Azure's chat completions with the OpenAI SDK (NYC World's LunaBrain: tools as given, the reasoning
 effort left to the deployment's default, which accepts tools). One chat for the whole drive: each turn a user
 message with what the assistant said, the driver's text state and the windscreen; the last move's tool call is
 answered by its reply. Billed: built only for a live run."""

    kind = "luna"

    def __init__(self, system: str, tools: list[dict], *, model: Optional[str] = None, timeout_s: float = 90.0, max_tokens: int = 1500,
                 keep_pictures: int = KEEP_PICTURES, keep_turns: int = KEEP_TURNS, client: Any = None, go_ahead: bool = False):
        model = model or driver_model()
        if model == LUNA_MODEL:
            raise ValueError(f"the driver always uses GPT-6 Luna ({GPT6_LUNA}), not Luna 5.6")
        self.responses = model.startswith("azure/responses/")   # (GPT-6 Luna through litellm, as NYC World)
        self.timeout_s = timeout_s
        if client is None and self.responses:
            _go_ahead(go_ahead)
            from tau2.domains.calc.envfile import load_calc_env

            load_calc_env()  # the harness's key file; nothing printed
            self.deployment = model
        elif client is None:
            _go_ahead(go_ahead)
            from openai import AzureOpenAI

            from tau2.domains.calc.envfile import DEFAULT_LUNA_DEPLOYMENT, load_calc_env

            load_calc_env()  # the harness's key file; nothing printed
            self.deployment = os.environ.get("CALC_LUNA_AZURE_DEPLOYMENT") or DEFAULT_LUNA_DEPLOYMENT
            client = AzureOpenAI(api_key=os.environ["AZURE_API_KEY"], azure_endpoint=os.environ["AZURE_API_BASE"],
                                 api_version=os.environ["AZURE_API_VERSION"], timeout=timeout_s)
        else:
            self.deployment = "test"
        self._client, self.tools, self.model, self.max_tokens, self.keep, self.keep_turns = client, tools, model, max_tokens, keep_pictures, keep_turns
        self.messages: list[dict] = [{"role": "system", "content": system}]
        self._open: Optional[str] = None  # the last move's tool call id, answered by the next turn's reply
        self._mine: list[str] = []   # (call_so_far: his first lines on the call)
        self._dirs: list[str] = []   # (call_so_far: the last directions he heard)
        self._down_since: Optional[float] = None   # (his first failed try since his last answer, or None)
        self.silent_turns = 0   # (the turns he said nothing because the model could not answer)

    def _create_with_retry(self):
        """(row 0.15, paid voice_canary_20261101_4: Azure answered a turn 500 "Something went wrong processing
 one of your images" (image_moderation_server_error) and the drive ended.) A passing fault (``passing_fault``) is
 tried again; the last try leaves this turn's picture out, the words kept; any other error, or a failed last try,
 is raised. (dr-e06, dr-e07, dr-h06: three tries, ``DRIVER_TRY_S`` long each, ``DRIVER_BACKOFF_S``
 between; before, a time out was tried once more and a second one ended the call)"""
        last_try_no = len(DRIVER_TRY_S) - 1

        def call(limit: float, attempt_no: int = 0):
            if self.responses and self._client is None:   # (GPT-6 Luna: litellm's Responses route, effort none)
                import litellm

                # (found in NYC World's paid calls pilot_live_t1o, t1p and t2c) ``allowed_openai_params``:
                # litellm does not list reasoning_effort for azure/responses/gpt-6-luna and the harness sets
                # litellm.drop_params for every world, so "none" was dropped without a word and the model thought at its
                # default effort before each move. Named here, for this call only, it is sent. The time limit: one
                # decision took 65 s there under the 90 s limit; Home World gives the same model 12 s.
                model = DRIVER_FALLBACK if attempt_no == last_try_no and self.model == GPT6_LUNA else self.model   # the fallback: the last try
                return litellm.completion(model=model, messages=self.messages, tools=self.tools, tool_choice="auto",
                                          max_completion_tokens=self.max_tokens, reasoning_effort="none",
                                          allowed_openai_params=["reasoning_effort"],
                                          timeout=min(self.timeout_s, limit))
            return self._client.chat.completions.create(model=self.deployment, messages=self.messages, tools=self.tools,
                                                        tool_choice="auto", max_completion_tokens=self.max_tokens)
        last_try = len(DRIVER_TRY_S) - 1
        for attempt, limit in enumerate(DRIVER_TRY_S):
            try:
                return call(limit, attempt)
            except Exception as e:  # noqa: BLE001 (the SDK's passing faults; anything else is raised at once)
                if attempt == last_try or not passing_fault(e):
                    raise
                if attempt + 1 == last_try:   # (the last try: this turn's picture left out, the words kept)
                    last = self.messages[-1]
                    if last.get("role") == "user" and isinstance(last.get("content"), list):
                        last["content"] = [c for c in last["content"] if c.get("type") == "text"]
                _pause(DRIVER_BACKOFF_S[min(attempt, len(DRIVER_BACKOFF_S) - 1)])

    def decide(self, obs: dict) -> dict:
        if self._open:
            self.messages.append({"role": "tool", "tool_call_id": self._open, "content": json.dumps(obs.get("last") or {})})
            self._open = None
        # (after NYC World's canary 3: on the first turn "The assistant said nothing." read as being
        #  ignored before anyone had spoken, and the simulated user wrote a whole call in one line and a stop token)
        if obs.get("heard"):
            first = f"The assistant said: \"{obs['heard']}\"\n"
            # (paid skill_live_x37_a and _c: "Should I add it as a stop?" said with a lane change in the same
            #  breath, and the driver pressed the lane and never answered; told plainly, he answers in this turn)
            if str(obs["heard"]).rstrip().endswith("?"):
                first += "It asked you a question: answer it in this turn, with yes or no where that fits.\n"
        elif not obs.get("turn"):
            first = "The call has just connected and nobody has spoken yet. Say your first line, then wait for the reply.\n"
        else:
            first = "The assistant said nothing.\n"
        # silence policy: the shared silence note or nudge (tau2.user.silence), after what he heard
        if obs.get("silence"):
            first += obs["silence"] + "\n"
        text = call_so_far(self._mine, self._dirs, obs.get("navigation") or {}) + first + obs["text"]
        if obs.get("heard") and DIRECTION.search(obs["heard"]):
            self._dirs = (self._dirs + [obs["heard"]])[-2:]
        self.messages.append({"role": "user", "content": [{"type": "text", "text": text},
                                                          {"type": "image_url", "image_url": {"url": _jpeg_url(obs["picture"]), "detail": "high"}}]})
        # only the last few turns are kept in the chat, pictures in the last few of them (NYC World's KEEP_PICTURES); a
        # turn starts at its user message, so a tool call and its reply are never parted
        starts = [i for i, m in enumerate(self.messages) if m["role"] == "user"]
        if len(starts) > self.keep_turns:
            self.messages = self.messages[:1] + self.messages[starts[-self.keep_turns]:]
        pics = [m for m in self.messages if m["role"] == "user" and isinstance(m["content"], list)]
        for m in pics[:-self.keep]:
            m["content"] = [c for c in m["content"] if c["type"] == "text"]
        t0 = time.perf_counter()
        started = _clock()
        try:
            resp = self._create_with_retry()
        except Exception as e:  # noqa: BLE001
            # (dr-e06, dr-e07, dr-h06: every try failed on a passing fault. He says nothing and presses
            #  nothing this turn, logged as ``silent`` on the turn's row; the call goes on. Down DRIVER_DOWN_S since his
            #  first failed try with no answer between, or any other error: raised, and the call ends as our error)
            if self._down_since is None:
                self._down_since = started
            down = _clock() - self._down_since
            if not passing_fault(e) or down >= DRIVER_DOWN_S:
                raise
            self.silent_turns += 1
            self.messages.append({"role": "assistant", "content": "(I say nothing this turn.)"})
            return {"said": "", "command": None, "args": {}, "usd": 0.0, "tokens": {"in": 0, "out": 0},
                    "seconds": round(time.perf_counter() - t0, 2), "model": self.model,
                    "silent": {"why": f"{type(e).__name__}: {str(e)[:240]}", "tries": len(DRIVER_TRY_S),
                               "down_s": round(down, 1), "n": self.silent_turns}}
        self._down_since = None
        msg = resp.choices[0].message
        tin, tout = int(getattr(resp.usage, "prompt_tokens", 0) or 0), int(getattr(resp.usage, "completion_tokens", 0) or 0)
        call = (msg.tool_calls or [None])[0]
        args: dict = {}
        if call is not None:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_unreadable": call.function.arguments}
            self._open = call.id
        said = drop_imagined_wait((msg.content or "").strip(), obs.get("silence"))  # silence policy
        said = keep_grounded_destination_answer(said, obs.get("heard") or "", str(self.messages[0]["content"]))
        if said:
            self._mine = (self._mine + [said])[:2]   # (his first two lines: the greeting and the destination asked)
        self.messages.append({"role": "assistant", "content": said,
                              **({"tool_calls": [{"id": call.id, "type": "function", "function": {"name": call.function.name, "arguments": call.function.arguments}}]} if call else {})})
        p = PRICES.get(self.model) or PRICES[GPT6_LUNA]
        return {"said": said, "command": call.function.name if call else None, "args": args,
                "usd": (tin * p["in"] + tout * p["out"]) / 1e6, "tokens": {"in": tin, "out": tout},
                "seconds": round(time.perf_counter() - t0, 2), "model": self.model}


class LiveAssistant:
    """The model under test through Gemini's generateContent with the tools as function declarations (the harness's
 ``to_gemini``): each turn the driver's words, the car's state and the dashcam's picture; its function calls are
 run and their replies given back, up to three rounds a turn. Turn by turn, in text and pictures (a live call in
 audio is the next ticket's). Billed: built only for a live run."""

    kind = "live"

    def __init__(self, system: str, tools: list[dict], *, model: str = "", keep_turns: int = ASSISTANT_KEEP_TURNS, keep_pictures: int = ASSISTANT_KEEP_PICTURES,
                 client: Any = None, go_ahead: bool = False):
        model = model or os.environ.get("CALIFORNIAWORLD_ASSISTANT_MODEL") or ASSISTANT_MODEL
        if client is None:
            _go_ahead(go_ahead)
            from google import genai

            from tau2.domains.calc.envfile import load_calc_env

            load_calc_env()  # GEMINI_API_KEY from the harness's key file; nothing printed
            client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        # (tools: the harness's to_gemini output, a list of one functionDeclarations block; its "behavior" is the Live
        # API's, which generateContent does not take, so it is left out here)
        tools = [{**b, "functionDeclarations": [{k: v for k, v in d.items() if k != "behavior"} for d in b["functionDeclarations"]]}
                 if "functionDeclarations" in b else b for b in tools]
        # the prices: the model's own where the house records them, else its family's, and said so in each reply
        self.priced_as = model if model in PRICES else ASSISTANT_MODEL
        self._client, self.system, self.tools, self.model, self.keep_turns, self.keep = client, system, tools, model, keep_turns, keep_pictures
        self.contents: list[dict] = []
        self.turn_starts: list[int] = []  # where each turn's first user message is in contents
        self.thinking = list(THINKING_LOWEST)
        self.last_state: Optional[dict] = None
        self.earlier = {"turns": 0, "driver": [], "said": [], "tools": set()}

    def _remember(self, dropped: list) -> None:
        """The gist of turns let go: how many, the driver's words, the assistant's last words and the tools it called."""
        for c in dropped:
            for p in c.get("parts") or []:
                t = p.get("text") if isinstance(p, dict) else None
                if c["role"] == "user" and t:
                    self.earlier["turns"] += 1
                    m = re.search(r'The driver said: "(.*?)"', t)
                    if m:
                        self.earlier["driver"].append(m.group(1)[:80])
                elif c["role"] == "model" and t:
                    self.earlier["said"].append(t[:80])
                fc = p.get("function_call") if isinstance(p, dict) else None
                if fc:
                    self.earlier["tools"].add(fc.get("name", "?"))

    def note_results(self, results: list[dict]) -> None:
        """The replies to the last round's calls when the turn has no rounds left: given back without a new call, so the
 chat never has a function call unanswered."""
        self.contents.append({"role": "user", "parts": [{"function_response": {"name": r["name"], "response": r["result"]}} for r in results]})

    def compact(self, st: dict) -> dict:
        """C11b: the car's state as this turn sends it: the whole of it the first time; after, the car's and the
 navigation's essentials, and of the rest only what changed since it was last sent."""
        if self.last_state is None:
            self.last_state = st
            return st
        car, nav = st.get("car") or {}, st.get("navigation") or {}
        out = {"car": {k: car.get(k) for k in CAR_KEYS if k in car}, "navigation": {k: nav.get(k) for k in NAV_KEYS if k in nav}}
        for k, v in st.items():
            if k not in ("car", "navigation", "ok") and self.last_state.get(k) != v:
                out[k] = v
        if (nav.get("options") or []) != ((self.last_state.get("navigation") or {}).get("options") or []):
            out["navigation"]["options"] = nav.get("options")
        self.last_state = st
        return out

    def decide(self, obs: dict) -> dict:
        if obs.get("results"):
            self.note_results(obs["results"])
        else:
            # (trial pacing 09: a freeway exit's or fork's staged alert, the line the world gives it to read)
            text = (f"Navigation: {obs['alert']['text']}\n" if obs.get("alert") else "") + (f"The driver said: \"{obs['heard']}\"\n" if obs.get("heard") else "") + f"At {obs.get('t', 0):.0f} s. The car now (what changed): " + json.dumps(self.compact(obs["state"]), separators=(",", ":"))
            self.turn_starts.append(len(self.contents))
            # (C10: Level 2 sends the dashcam's picture and the car's screen; Level 1 sends no picture)
            pics = [{"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(b).decode()}} for b in (obs.get("picture"), obs.get("screen")) if b]
            self.contents.append({"role": "user", "parts": [{"text": text}, *pics]})
            # the last few turns only, pictures in the last few of them
            if len(self.turn_starts) > self.keep_turns:
                cut = self.turn_starts[-self.keep_turns]
                self._remember(self.contents[:cut])
                self.contents = self.contents[cut:]
                self.turn_starts = [i - cut for i in self.turn_starts[-self.keep_turns:]]
            for i in self.turn_starts[:-self.keep]:
                self.contents[i]["parts"] = [p for p in self.contents[i]["parts"] if "inline_data" not in p]
        t0 = time.perf_counter()
        resp = None
        # (C11b: the turns let go, in one line at the head of the first kept one)
        send = self.contents
        if self.earlier["turns"] and send and send[0]["role"] == "user" and send[0]["parts"] and "text" in send[0]["parts"][0]:
            head = (f"(Earlier in the call, {self.earlier['turns']} turns: the driver said " + "; ".join(f'"{d}"' for d in self.earlier["driver"][-3:])
                    + (f"; you said \"{self.earlier['said'][-1]}\"" if self.earlier["said"] else "")
                    + (f"; you called {', '.join(sorted(self.earlier['tools']))}" if self.earlier["tools"] else "") + ".)\n")
            send = [{**send[0], "parts": [{"text": head + send[0]["parts"][0]["text"]}, *send[0]["parts"][1:]]}, *send[1:]]
        while resp is None:
            cfg = {"system_instruction": self.system, "tools": self.tools, **({"thinking_config": self.thinking[0]} if self.thinking[0] else {})}
            try:
                resp = self._client.models.generate_content(model=self.model, contents=send, config=cfg)
            except Exception as e:  # noqa: BLE001  (a thinking setting the model refuses: the next one; anything else raises)
                if self.thinking[0] is not None and "think" in str(e).lower() and len(self.thinking) > 1:
                    self.thinking.pop(0)
                    continue
                raise
        parts = resp.candidates[0].content.parts or []
        self.contents.append({"role": "model", "parts": [p.to_json_dict() if hasattr(p, "to_json_dict") else p for p in parts]})
        said = " ".join(p.text for p in parts if getattr(p, "text", None)).strip()
        calls = [{"name": p.function_call.name, "args": dict(p.function_call.args or {})} for p in parts if getattr(p, "function_call", None)]
        u = resp.usage_metadata
        tin, tout = int(getattr(u, "prompt_token_count", 0) or 0), int(getattr(u, "candidates_token_count", 0) or 0)
        tout += int(getattr(u, "thoughts_token_count", 0) or 0)  # (its thinking is billed as output)
        # the pictures' share of the prompt at the picture price, where the reply says it by modality
        img = sum(int(getattr(d, "token_count", 0) or 0) for d in (getattr(u, "prompt_tokens_details", None) or []) if "IMAGE" in str(getattr(d, "modality", "")))
        p = PRICES[self.priced_as]
        usd = ((tin - img) * p["text_in"] + img * p["image_in"] + tout * p["text_out"]) / 1e6
        return {"said": said, "tools": calls, "usd": usd, "tokens": {"in": tin, "out": tout, "image_in": img}, "priced_as": self.priced_as,
                "seconds": round(time.perf_counter() - t0, 2), "model": self.model, "thinking": self.thinking[0]}


class RecordDriver:
    """The driver's moves of an earlier drive (its ``record.jsonl``), turn by turn."""

    kind = "record"

    def __init__(self, folder: Path):
        self.turns = [json.loads(l)["driver"] for l in (Path(folder) / "record.jsonl").read_text().splitlines() if l.strip()]
        self.i = 0

    def decide(self, obs: dict) -> dict:
        d = self.turns[self.i] if self.i < len(self.turns) else {"said": "", "command": None, "args": {}}
        self.i += 1
        return {"said": d.get("said", ""), "command": d.get("command"), "args": dict(d.get("args") or {}), "usd": 0.0, "tokens": {"in": 0, "out": 0}, "model": self.kind,
                "over": bool(d.get("over"))}


class RecordAssistant:
    """The assistant's words and tool calls of an earlier drive, turn by turn (one round each: the record's own)."""

    kind = "record"

    def __init__(self, folder: Path):
        self.turns = [json.loads(l)["assistant"] for l in (Path(folder) / "record.jsonl").read_text().splitlines() if l.strip()]
        self.i = 0

    def decide(self, obs: dict) -> dict:
        if obs.get("results"):
            return {"said": "", "tools": [], "usd": 0.0, "tokens": {"in": 0, "out": 0}, "model": self.kind}
        a = self.turns[self.i] if self.i < len(self.turns) else {"said": "", "tools": []}
        self.i += 1
        return {"said": a.get("said", ""), "tools": [{"name": t["name"], "args": t.get("args") or {}} for t in a.get("tools", [])],
                "usd": 0.0, "tokens": {"in": 0, "out": 0}, "model": self.kind}
