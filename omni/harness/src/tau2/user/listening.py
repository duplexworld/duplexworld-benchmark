# the shared full-duplex listening layer (VAP-timed backchannels, the auxiliary LLM's backchannel words and "agent is wrong" flag, cut-in timing, the thinking sound, yield), lifted from ComputerUseWorld's lab user for every world
"""Full-duplex listening for any world's user simulator.

Plain version: the user listens while the agent talks, like a person on a call. Her "ears" (a VAP listening model)
say WHEN there is room for a sound; a small helper model, the auxiliary LLM, says WHICH sound fits each sentence the
agent finishes ("mm-hm", "oh, okay", "really?" or nothing), and whether the agent just got something wrong, in which
case she cuts in. If the agent talks over her for long enough, she stops.

Where it comes from: the constants, the regexes, the auxiliary LLM's prompt (``MIND_TASK``, byte for byte), its
parser, ``bc_words`` and the tones, and the backchannel, cut-in and thinking-sound rules were lifted from ``worlds/computeruseworld/src/user/lab_user.py`` (``LabScreenUser``), which imports them back from here and
behaves exactly as before. Its Tau Voice tick hooks stay there. The heard-by-time ``Conversation`` was copied from
a text world's duplex module. The yield thresholds are Tau Voice's
defaults (``DEFAULT_YIELD_THRESHOLD_WHEN_INTERRUPTED_SECONDS`` 1.0, ``..._WHEN_INTERRUPTING_SECONDS`` 5.0).

Two ways to use it:

1. The rules alone (a Tau Voice tick world, ComputerUseWorld): ``split_sentences``, ``flush_due``, ``flush_rest``,
 ``aux_task_text``, ``aux_prompt``, ``parse_aux_reply``, ``cut_in_by``, ``backchannel_due``,
 ``thinking_sound_due``, ``bc_words``, ``bc_tone`` and the VAP calls ``vap_open``, ``vap_cues``, ``vap_close``.
2. ``Listener``, for a world without ticks (HomeWorld, a text world): the world feeds it the agent's audio and words by
 time and the user's own speaking state, calls ``step(now)`` every ~100 ms and gets back at most one action to
 perform (a backchannel to voice now, or a cut-in to start). ``ears`` is a ``VapEars`` (the sidecar, live) or a
 ``StubEars`` (offline); ``aux`` is a callable ``prompt -> reply`` (a model call live, ``StubAux`` offline).

The VAP sidecar is ``harness/duplex_user/listener/vap_sidecar.py`` (127.0.0.1 only): it tails a call's two growing
PCM files (``<dir>/audio/agent_played_24k.pcm``, ``<dir>/audio/user_16k.pcm``, both from call time 0).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

# ------------------------------------------------------------------ thresholds (lab_user.py)
# Sources and exact quotes: harness/duplex_user/listener/THRESHOLDS_FROM_PAPERS.md (only published values).
# Backchannel: fire at p_bc >= 0.5 (Inoue et al., IWSDS 2026, arXiv 2512.14085, Sec. 4.1).
BC_THRESHOLD = float(os.environ.get("LAB_BC_THRESHOLD", "0.5"))
# The agent is yielding: the user's p_now > 0.5 and p_future > 0.5 (Skantze and Irfan, HRI 2025, arXiv 2501.08946, App. A).
TURN_THRESHOLD = float(os.environ.get("LAB_TURN_THRESHOLD", "0.5"))
# Cut-in: the user's p_now > 0.6 and p_future > 0.6 (Skantze and Irfan 2025, Appendix A, transferred to time ours).
CUTIN_THRESHOLD = float(os.environ.get("LAB_CUTIN_THRESHOLD", "0.6"))
CUTIN_DEADLINE_S = float(os.environ.get("LAB_CUTIN_DEADLINE_S", "inf"))  # inf: a cut-in is decided by VAP only; a finite value forces one after that many seconds
# At least 800 ms since the user's last backchannel (Ward and Tsukahara 2000, J. Pragmatics 32, rule P4, English).
BC_REFRACTORY_S = float(os.environ.get("LAB_BC_REFRACTORY_S", "0.8"))
# The agent has been speaking for at least 700 ms before a backchannel (Ward and Tsukahara 2000, rule P3).
BC_MIN_AGENT_SPEECH_S = 0.7
FILLER_AFTER_S = float(os.environ.get("LAB_FILLER_AFTER_S", "0.5"))
# a thinking sound only in this window after the agent's turn ends; later silence re-checks never get one
FILLER_WINDOW_S = float(os.environ.get("LAB_FILLER_WINDOW_S", "2.0"))
SENTENCE_FLUSH_S = 0.8  # the agent quiet this long ends its turn: its last words go to the auxiliary LLM as a sentence
SENTENCE_MAX_WORDS = 25  # a run of words this long without a full stop is sent as a sentence
FLUSH_MIN_WORDS = 3  # a flushed remainder shorter than this is a fragment (logged, not sent)
REACTION_MAX_AGE_S = 8.0
BC_MODEL = os.environ.get("LAB_BC_TTS_MODEL", "eleven_v4_turbo")
BC_KINDS = ("continuer", "reaction", "agreement", "doubt")  # continuer kept for old logs
# Tau Voice's yield thresholds (the user stops when talked over this long)
YIELD_WHEN_TALKED_OVER_S = 1.0  # DEFAULT_YIELD_THRESHOLD_WHEN_INTERRUPTED_SECONDS: the agent started the overlap
YIELD_WHEN_INTERRUPTING_S = 5.0  # DEFAULT_YIELD_THRESHOLD_WHEN_INTERRUPTING_SECONDS: she cut in or started over the agent
VAP_URL = "http://127.0.0.1:8890"
INCOMPLETE = " [CURRENTLY SPEAKING, INCOMPLETE]"  # Tau Voice's mark on the line the agent is still saying

# ------------------------------------------------------------------ regexes (lab_user.py)
# the agent says it is going off to work: she waits quietly, no "um"
_WORKING = re.compile(r"\b(I'll|I will|let me|I'm going to|I am going to|I'm now|I am now|one moment|just a moment|"
                      r"give me a (moment|second)|I'm (adding|creating|hiding|calculating|writing|working|updating|saving|"
                      r"inserting|making|checking|charting|showing|unhiding))\b", re.I)
_PAREN_ONLY = re.compile(r"^\s*\([^)]*\)\s*$")  # "(no words)" is a stage direction, not speech
_FILLER_ONLY = re.compile(r"^\W*((um+|uh+|hmm+|er+|ah+|so)\W*){1,3}$", re.I)  # "okay" alone stays a real reply
_TAG = re.compile(r"\[[^\]]{1,30}\]")
_SENT = re.compile(r"(?<=[.?!])\s+|(?<=[a-z][.?!])(?=[A-Z])")  # Gemini often omits the space after "?"
_GOODBYE = re.compile(r"\b(good ?bye|bye|that'?s all|that is all|have a (good|nice))\b", re.I)
_ACTION = re.compile(r"\b(go ahead|please|can you|could you|now|also|make|save|change|do it|do that|yes,? (do|go)|"
                     r"actually|instead|wait|rename|open|put|add|delete|move|set)\b", re.I)

# ------------------------------------------------------------------ the auxiliary LLM's prompt (lab_user.py, byte for byte)
MIND_TASK = """# Auxiliary Listener Guidelines

You help the model that writes the user's lines; you never write a line yourself. After each sentence the agent
finishes, prepare the short sound the user makes while the agent keeps talking, so it is ready the moment there is
room for it, and watch for the agent's mistakes. The user's ears (a listening model) decide WHEN the sound is heard;
you decide WHICH.

<sentence>{sentence}</sentence>
Ears (0 to 1): backchannel chance {p_bc:.2f} (fits above {bc_t}); turn end {p_turn:.2f} (the agent hands over above
{turn_t}); cut-in chance {p_cut:.2f} (room to come in above {cut_t}).

## Backchannel
A sound that shows the user follows the agent and how they feel about it. Pick one kind and use exactly its words:
- agreement, "mm-hm" or "okay": the agent explains, works through steps, or repeats the request back correctly.
- reaction, "oh, okay" or "great": the agent reports a result or news.
- doubt, "really?": the agent says something that sounds off or surprising, but not clearly wrong.
- none: a question to the user, the end of the call, or the user made a sound a moment ago.
Never the same sound twice in a row.

## Agent Mistakes
- "wrong" is true only if the agent clearly got the request wrong: a wrong name, number, cell, file, sheet or step.
- A question or a request for clarification is not wrong, even an unhelpful one.
- When wrong: kind "none", and "why" names the mistake in five words. The user may cut in to correct it.

## Output
One line of JSON only:
{{"kind": "agreement|reaction|doubt|none", "words": "<the kind's words, or empty>", "wrong": true|false, "why": "<if wrong: the mistake, in five words>"}}"""
AUX_TASK = MIND_TASK  # the same text under its documented name (the logs and lab_user.py say "mind")

_EXCITED = {"wow", "oh wow", "great", "oh great", "nice", "oh nice", "awesome", "amazing"}
# the only words each backchannel kind may use (the auxiliary LLM picks the kind; code holds the list)
BC_WORDS = {"agreement": ("mm-hm", "okay"), "reaction": ("oh, okay", "great"), "doubt": ("really?",),
            "continuer": ("mm-hm", "okay")}


def bc_words(kind: str, said: str, last: str = "") -> str:
    """The backchannel words for ``kind``: the auxiliary LLM's own pick when it is on the list, else the first listed
 word that is not the user's last sound."""
    opts = BC_WORDS.get(kind, ())
    key = lambda w: re.sub(r"[^a-z]", "", re.sub(r"\[[^\]]*\]", "", w.lower()))  # tags ("[excited]") do not count
    pick = next((o for o in opts if key(o) == key(said or "")), None)
    if pick is None or (key(pick) == key(last or "") and len(opts) > 1):
        pick = next((o for o in opts if key(o) != key(last or "")), opts[0] if opts else "")
    return pick


def bc_tone(kind: str, words: str) -> str:
    """a tone tag on a backchannel: [excited] on a strong reaction, [curious] on doubt (not on
 "hmm?", which v4 Turbo then says twice)."""
    w = words.strip()
    key = re.sub(r"[^a-z ]", "", w.lower()).strip()
    if kind == "reaction" and key in _EXCITED:
        return "[excited] " + w
    if kind == "doubt" and not key.startswith("hm"):
        return "[curious] " + w
    return w


_bc_tone = bc_tone  # lab_user.py's name


# ------------------------------------------------------------------ the auxiliary LLM's request and reply
def cue_turn(cue: dict) -> float:
    """The user's p_now and p_future together (both must be high): the turn-end and cut-in cue."""
    return min(cue.get("p_turn_end") or 0.0, cue.get("p_cutin") or 0.0)


def aux_task_text(sentence: str, cue: dict, room: str = "", *, bc_t: Any = None, turn_t: Any = None,
                  cut_t: Any = None) -> str:
    """The task part of the auxiliary LLM's request for one finished sentence (``room``: what a bystander said)."""
    p = cue_turn(cue)
    return (f"Someone in your room just said: {room}\n\n" if room else "") + MIND_TASK.format(
        sentence=sentence, p_bc=cue.get("p_bc") or 0.0, p_turn=p, p_cut=p,
        bc_t=BC_THRESHOLD if bc_t is None else bc_t, turn_t=TURN_THRESHOLD if turn_t is None else turn_t,
        cut_t=CUTIN_THRESHOLD if cut_t is None else cut_t)


def aux_prompt(system_prompt: str, history: str, task: str) -> str:
    """The one user message of the auxiliary LLM's call: the user's own system prompt, the conversation, the task."""
    return f"{system_prompt}\n\n<conversation_history>\n{history}\n</conversation_history>\n\n{task}"


def first_json_object(raw: str) -> dict:
    """The first valid JSON object in ``raw`` ({} when there is no brace). A greedy ``{.*}`` match would take two
    objects on two lines (or text after the object) as one and raise "Extra data"; the first complete object wins.
    Raises ValueError when a brace never starts a valid object."""
    dec = json.JSONDecoder()
    i, last_err = raw.find("{"), None
    while i != -1:
        try:
            obj, _ = dec.raw_decode(raw, i)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError as e:
            last_err = e
        i = raw.find("{", i + 1)
    if last_err is not None:
        raise last_err
    return {}


def parse_aux_reply(raw: Optional[str], *, n: int, sentence: str, t_sentence: Any, t_ready: Any, t0_perf: float,
                    last_kind: str = "") -> dict:
    """The auxiliary LLM's reply as a prepared reaction: ``{n, sentence, kind, words, filler, wrong, why, t_sentence,
 t_ready, latency_s}``. ``t_ready`` may be a callable (read after parsing). Raises on unreadable JSON (the caller
 logs it as an error and keeps no reaction)."""
    raw = (raw or "").strip()
    r = first_json_object(raw)
    kind = str(r.get("kind") or "none").lower()
    if kind not in BC_KINDS:
        kind = "none"
    reaction = {"n": n, "sentence": sentence, "kind": kind, "words": (r.get("words") or "").strip(),
                "filler": (r.get("filler") or "um").strip() or "um", "wrong": bool(r.get("wrong")),
                "why": r.get("why"), "t_sentence": t_sentence, "t_ready": t_ready() if callable(t_ready) else t_ready,
                "latency_s": round(time.perf_counter() - t0_perf, 3)}
    if kind != "none":  # only the listed words for its kind
        reaction["words"] = bc_words(kind, reaction["words"], last_kind or "")
    if len(reaction["filler"].split()) > 3 or "#" in reaction["filler"]:
        reaction["filler"] = "um"
    return reaction


# ------------------------------------------------------------------ the rules, on times and probabilities
def split_sentences(buffer: str, text: str, max_words: int = SENTENCE_MAX_WORDS) -> tuple:
    """(finished sentences, the rest): ``text`` heard after ``buffer``, cut at sentence ends; a rest of
 ``max_words`` words or more is a sentence too."""
    buffer += text
    parts = _SENT.split(buffer)
    done, buffer = parts[:-1], parts[-1]
    if len(buffer.split()) >= max_words:
        done.append(buffer)
        buffer = ""
    return done, buffer


def flush_due(turn_open: bool, quiet_since: Optional[float], now: float, flush_s: Optional[float] = None) -> bool:
    """The agent has been quiet ``SENTENCE_FLUSH_S`` in an open turn: its last words are a sentence of their own."""
    return bool(turn_open and quiet_since is not None and now - quiet_since >= (SENTENCE_FLUSH_S if flush_s is None else flush_s))


def flush_rest(buffer: str, min_words: int = FLUSH_MIN_WORDS) -> tuple:
    """(sentence or None, fragment or None) of a flushed rest: three words or more go on, shorter is a fragment."""
    rest = buffer.strip()
    if len(rest.split()) >= min_words:
        return rest, None
    return None, (rest or None)


def cut_in_by(reaction: Optional[dict], cue: dict, now: float, *, threshold: Optional[float] = None,
              deadline_s: Optional[float] = None, max_age_s: Optional[float] = None) -> tuple:
    """(by, age_s): ``by`` is "vap" (the ears give room: the user's p_now and p_future above the cut-in threshold),
 "deadline" (no room ``CUTIN_DEADLINE_S`` after the flag) or None (no cut-in now). Only for a reaction flagged
 wrong, not yet used, at most ``REACTION_MAX_AGE_S`` old (older: her next turn deals with it)."""
    r = reaction
    if not r or not r.get("wrong") or r.get("cut_used"):
        return None, 0.0
    age = now - (r.get("t_ready") or now)
    if age > (REACTION_MAX_AGE_S if max_age_s is None else max_age_s):
        return None, age  # too old: her next turn deals with it
    p = cue_turn(cue)  # both the user's p_now and p_future
    thr = CUTIN_THRESHOLD if threshold is None else threshold
    dl = CUTIN_DEADLINE_S if deadline_s is None else deadline_s
    by = "vap" if p > thr else ("deadline" if age >= dl else None)
    return by, age


def backchannel_due(r: Optional[dict], *, now: float, cue: dict, agent_talking: bool, agent_speech_s: float,
                    user_talking: bool, line_pending: bool, sent_n: int, turn_first_n: int, bc_sent_n: int,
                    last_sentence: str, last_bc_t: float, bc_threshold: Optional[float] = None,
                    refractory_s: Optional[float] = None, min_agent_speech_s: Optional[float] = None,
                    max_age_s: Optional[float] = None, kinds: tuple = BC_KINDS) -> bool:
    """A prepared backchannel is voiced now: the agent is talking (and has talked ``BC_MIN_AGENT_SPEECH_S`` in this
 turn), the user is quiet and writes no line, the reaction is of a backchannel kind, unused, for the newest or the
 previous sentence of this agent turn (not an older one once the agent has asked something), one per sentence,
 ``BC_REFRACTORY_S`` after her last one, and the ears' ``p_bc`` is at least ``BC_THRESHOLD``."""
    t, c = now, cue
    agent_long_enough = agent_speech_s >= (BC_MIN_AGENT_SPEECH_S if min_agent_speech_s is None else min_agent_speech_s)
    return bool(agent_talking and agent_long_enough and not user_talking and not line_pending
                and r and r["kind"] in kinds and not r.get("used")
                and t - (r.get("t_sentence") or t) <= (REACTION_MAX_AGE_S if max_age_s is None else max_age_s)
                and r["n"] >= max(turn_first_n, sent_n - 1) and bc_sent_n != sent_n
                and (r["n"] == sent_n or not last_sentence.rstrip().endswith("?"))
                and t - last_bc_t >= (BC_REFRACTORY_S if refractory_s is None else refractory_s)
                and (c.get("p_bc") or 0.0) >= (BC_THRESHOLD if bc_threshold is None else bc_threshold))


def thinking_sound_due(*, reply_being_written: bool, new_reply: bool, agent_spoke: bool, turn_open: bool,
                       agent_talking: bool, user_talking: bool, quiet_s: Optional[float], last_sentence: str,
                       after_s: Optional[float] = None, window_s: Optional[float] = None) -> bool:
    """The thinking sound ("um", by rule, no model): she owes a reply that is being written and not ready, once per
 reply, the agent spoke and its turn's last sentence has gone to the auxiliary LLM, nobody talks, the agent has
 been quiet ``FILLER_AFTER_S`` to ``FILLER_WINDOW_S``, and its last sentence asked her something."""
    a = FILLER_AFTER_S if after_s is None else after_s
    w = FILLER_WINDOW_S if window_s is None else window_s
    return bool(reply_being_written and new_reply and agent_spoke and not turn_open and not agent_talking
                and not user_talking and quiet_s is not None and a <= quiet_s <= w
                and last_sentence.rstrip().endswith("?"))


def yield_threshold(started_over_agent: bool, talked_over_s: float = YIELD_WHEN_TALKED_OVER_S,
                    interrupting_s: float = YIELD_WHEN_INTERRUPTING_S) -> float:
    """How long the agent may talk over the user before she stops: Tau Voice's 1 s when the agent started the
 overlap, 5 s when she cut in or started over the agent."""
    return interrupting_s if started_over_agent else talked_over_s


class OverlapClock:
    """The agent's voice over the user's, by time: ``feed(now, agent_audible)`` returns the length of the current
 overlap (0 when the agent is quiet)."""

    def __init__(self) -> None:
        self.since: Optional[float] = None

    def feed(self, now: float, agent_audible: bool) -> float:
        if not agent_audible:
            self.since = None
            return 0.0
        if self.since is None:
            self.since = now
        return now - self.since


# ------------------------------------------------------------------ the ears: the VAP sidecar, or an offline stub
def vap_open(url: str, sid: str, calc_dir: str, timeout: float = 10) -> None:
    """Start a sidecar session on a call's audio folder (raises when the sidecar is not there)."""
    body = json.dumps({"sid": sid, "calc_dir": str(calc_dir)}).encode()
    urllib.request.urlopen(urllib.request.Request(f"{url}/session", data=body, headers={"Content-Type": "application/json"}),
                           timeout=timeout)


def vap_cues(url: str, sid: str, timeout: float = 1.0) -> dict:
    """The newest cue frame of a session: ``p_bc``, ``p_turn_end``, ``p_cutin`` (0 to 1), ``t`` and more."""
    with urllib.request.urlopen(f"{url}/cues?sid={sid}", timeout=timeout) as r:
        return json.loads(r.read())


def vap_close(url: str, sid: str, timeout: float = 5) -> None:
    body = json.dumps({"sid": sid}).encode()
    urllib.request.urlopen(urllib.request.Request(f"{url}/close", data=body, headers={"Content-Type": "application/json"}),
                           timeout=timeout)


class VapEars:
    """The VAP sidecar's cues for one call: a poller thread keeps the newest frame (every 40 ms, as lab_user.py)."""

    def __init__(self, url: Optional[str] = None, poll_s: float = 0.04) -> None:
        self.url = url or os.environ.get("LAB_VAP_URL", VAP_URL)
        self.poll_s = poll_s
        self.sid: Optional[str] = None
        self.errors = 0
        self._cue: dict = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def open(self, sid: str, audio_dir: str) -> None:
        vap_open(self.url, sid, audio_dir)
        self.sid = sid
        threading.Thread(target=self._poll, daemon=True, name="listen-ears").start()

    def _poll(self) -> None:
        while not self._stop.is_set() and self.sid:
            try:
                c = vap_cues(self.url, self.sid)
                with self._lock:
                    self._cue = c
            except Exception:  # noqa: BLE001 - counted; the last cue stays
                self.errors += 1
            time.sleep(self.poll_s)

    def cue(self, now: Optional[float] = None) -> dict:
        with self._lock:
            return dict(self._cue)

    def close(self) -> None:
        self._stop.set()
        if self.sid:
            vap_close(self.url, self.sid)


class StubEars:
    """Offline ears, deterministic, no network: a phrase boundary is room. For ``window_s`` after the agent finished a
 sentence (while it keeps talking), ``p_bc`` is ``high`` and the user's turn cues are ``high``; otherwise ``low``.
 ``listener`` is the ``Listener`` it serves (set by the listener)."""

    def __init__(self, window_s: float = 1.2, high: float = 0.8, low: float = 0.1) -> None:
        self.window_s, self.high, self.low = window_s, high, low
        self.listener: Any = None

    def cue(self, now: Optional[float] = None) -> dict:
        lst = self.listener
        t_end = getattr(lst, "last_sentence_t", None)
        room = (lst is not None and now is not None and t_end is not None and 0.0 <= now - t_end <= self.window_s
                and lst.agent_talking)
        p = self.high if room else self.low
        return {"t": now, "p_bc": p, "p_turn_end": p, "p_cutin": p, "stub": True}

    def close(self) -> None:
        pass


class StubAux:
    """The offline auxiliary LLM, deterministic, no network: it reads the ``<sentence>`` of the request and answers
 agreement ("mm-hm", then "okay": never the same twice) for a statement of at least ``min_words`` words, none for a
 question or a goodbye, and ``wrong`` for a sentence ``wrong`` (a regex) finds. Same JSON as the model's."""

    model = "stub"

    def __init__(self, wrong: Optional[str] = None, min_words: int = 3) -> None:
        self.wrong = re.compile(wrong, re.I) if wrong else None
        self.min_words = min_words
        self.calls = 0

    def __call__(self, prompt: str) -> dict:
        self.calls += 1
        m = re.search(r"<sentence>(.*?)</sentence>", prompt, re.S)
        s = (m.group(1) if m else "").strip()
        if self.wrong is not None and self.wrong.search(s):
            out = {"kind": "none", "words": "", "wrong": True, "why": "stub: the wrong step"}
        elif s.endswith("?") or _GOODBYE.search(s) or len(s.split()) < self.min_words:
            out = {"kind": "none", "words": "", "wrong": False, "why": ""}
        else:
            out = {"kind": "agreement", "words": "mm-hm", "wrong": False, "why": ""}
        return {"text": json.dumps(out), "model": "stub", "usd": 0.0}


# ------------------------------------------------------------------ the conversation by time (a text world's duplex.py)
AGENT, USER = "ASSISTANT", "USER"  # Tau Voice's roles in the decision history
HISTORY_MESSAGES = 100             # Tau Voice keeps the last 100 messages


@dataclass
class Chunk:
    t: float          # arrival
    heard_t: float    # the user has heard it by then
    text: str
    dropped: bool = False  # its audio was cut before it played


@dataclass
class Said:
    t0: float
    t1: float
    text: str
    kind: str = "line"  # line, interruption or backchannel


@dataclass
class Conversation:
    """Who said what when (copied from a text world's duplex module, "tutor" renamed "agent"): the agent's
 transcript chunks with the time each is heard (an interruption drops the words whose audio had not played), the
 user's lines and backchannels. ``history_text`` is Tau Voice's ``conversation_history``: the containment rule (a
 sound said entirely inside the agent's turn is inserted where it ended; otherwise whoever started first goes
 first), roles ``ASSISTANT`` and ``USER``, the agent's line in progress marked ``[CURRENTLY SPEAKING, INCOMPLETE]``."""

    agent: dict = field(default_factory=dict)   # agent turn number -> [Chunk]
    user: list = field(default_factory=list)    # [Said]

    def agent_chunk(self, turn: int, t: float, heard_t: Optional[float], text: str) -> None:
        if text:
            self.agent.setdefault(turn, []).append(Chunk(t, max(t, heard_t if heard_t is not None else t), text))

    def cut(self, turn: int, t: float) -> int:
        """The agent's audio was cut at ``t``: words that had arrived but not yet played are never heard."""
        n = 0
        for c in self.agent.get(turn, []):
            if c.t <= t < c.heard_t and not c.dropped:
                c.dropped = True
                n += 1
        return n

    def user_said(self, t0: float, t1: float, text: str, kind: str = "line") -> None:
        if text:
            self.user.append(Said(t0, max(t0, t1), text, kind))

    def _heard(self, turn: int, until: Optional[float]) -> list:
        return [c for c in self.agent.get(turn, []) if not c.dropped and (until is None or c.heard_t <= until)]

    def heard_text(self, turn: int, until: Optional[float] = None) -> str:
        return _join(c.text for c in self._heard(turn, until))

    def _span(self, turn: int, until: Optional[float], current: bool) -> Optional[tuple]:
        chunks = self._heard(turn, until)
        if not chunks:
            return None
        t1 = max(chunks[-1].heard_t, until) if (current and until is not None) else chunks[-1].heard_t
        return chunks, chunks[0].heard_t, t1

    def _pieces(self, turn: int, until: Optional[float], current: bool) -> tuple:
        span = self._span(turn, until, current)
        if span is None:
            return [], set()
        chunks, t0, t1 = span
        inside = sorted((s for s in self.user if s.kind == "backchannel" and t0 <= s.t0 and s.t1 <= t1
                         and (until is None or s.t0 <= until)), key=lambda s: s.t1)
        rest, pieces = list(chunks), []
        for u in inside:
            before = [c for c in rest if c.heard_t <= u.t1]
            rest = [c for c in rest if c.heard_t > u.t1]
            if before:
                pieces.append({"who": "agent", "text": _join(c.text for c in before)})
            pieces.append({"who": "user", "text": u.text})
        if rest:
            pieces.append({"who": "agent", "text": _join(c.text for c in rest)})
        if current and pieces and pieces[-1]["who"] == "agent":
            pieces[-1] = {"who": "agent", "text": pieces[-1]["text"] + INCOMPLETE}
        elif current:
            pieces.append({"who": "agent", "text": INCOMPLETE.strip()})
        return pieces, {id(u) for u in inside}

    def linearize(self, until: Optional[float] = None, current_turn: Optional[int] = None) -> list:
        out: list = []
        used: set = set()
        for n in sorted(self.agent):
            span = self._span(n, until, n == current_turn)
            if span is None:
                continue
            pieces, inside = self._pieces(n, until, n == current_turn)
            used |= inside
            for p in pieces:
                out.append((span[1], 0, len(out), p))
        for s in self.user:
            if id(s) in used or (until is not None and s.t0 > until):
                continue
            out.append((s.t0, 1, len(out), {"who": "user", "text": s.text}))
        out.sort(key=lambda x: (x[0], x[1], x[2]))
        return [p for _, _, _, p in out]

    def history_text(self, until: Optional[float] = None, current_turn: Optional[int] = None) -> str:
        rows = self.linearize(until, current_turn)[-HISTORY_MESSAGES:]
        return "\n".join(f"{AGENT if r['who'] == 'agent' else USER}: {r['text']}" for r in rows if r["text"])


def _join(parts: Any) -> str:
    out = ""
    for p in parts:
        if out and p and not out.endswith(" ") and not p.startswith(" "):
            out += " "
        out += p
    return " ".join(out.split())


# ------------------------------------------------------------------ the listener, for a world without ticks
@dataclass
class ListenSettings:
    backchannel: bool = True
    cut_in: bool = True  # the "agent is wrong" cut-in
    bc_threshold: float = BC_THRESHOLD
    turn_threshold: float = TURN_THRESHOLD
    cutin_threshold: float = CUTIN_THRESHOLD
    cutin_deadline_s: float = CUTIN_DEADLINE_S
    bc_refractory_s: float = BC_REFRACTORY_S
    bc_min_agent_speech_s: float = BC_MIN_AGENT_SPEECH_S
    reaction_max_age_s: float = REACTION_MAX_AGE_S
    sentence_flush_s: float = SENTENCE_FLUSH_S
    sentence_max_words: int = SENTENCE_MAX_WORDS
    yield_when_talked_over_s: float = YIELD_WHEN_TALKED_OVER_S
    yield_when_interrupting_s: float = YIELD_WHEN_INTERRUPTING_S

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "ListenSettings":
        d = dict(d or {})
        unknown = sorted(set(d) - set(cls.__dataclass_fields__))
        if unknown:
            raise ValueError(f"unknown listening settings {unknown}")
        return cls(**d)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


class Listener:
    """The user's listening for one call, driven by time (no ticks). The world feeds:

 - ``agent_audio(t, dur_s)``: agent audio arrived at ``t`` (played back to back: the playback cursor moves on);
 - ``agent_interrupted(t)``: the agent's queued audio was dropped at ``t``;
 - ``agent_text(text, heard_t, turn)``: transcript words, heard at ``heard_t`` (usually the cursor right after their
 audio); ``turn`` numbers the agent's turns (generations);
 - ``mute_turn(turn)``: never react to this turn (the agent's opening greeting);
 - ``user_said(t0, t1, text, kind)``: the user's lines, cut-ins and backchannels, for the history;

 then calls ``step(now, user_talking=..., line_pending=..., may_react=...)`` every ~100 ms. ``step`` releases the
 words heard by ``now``, cuts them into sentences, sends each finished sentence to the auxiliary LLM (a worker
 thread, off the call's path) and returns at most one action: ``{"do": "backchannel", "words", "spoken", "kind",
 "n"}`` (voice ``spoken`` now, then report it with ``user_said``) or ``{"do": "cut_in", "why", "by", "n"}`` (start
 her line now, over the agent). Every decision is logged through ``log(event, row)``.
 """

    def __init__(self, settings: ListenSettings, *, ears: Any, aux: Callable[[str], Any], system_prompt: str,
                 log: Callable[[str, dict], None], room: Optional[Callable[[float], str]] = None, workers: int = 2,
                 clock: Optional[Callable[[], float]] = None) -> None:
        self.s = settings
        self._clock_now = clock  # the call clock, read when a reaction is ready (its t_ready)
        self.ears, self.aux, self.system_prompt, self.log = ears, aux, system_prompt, log
        if hasattr(ears, "listener"):
            ears.listener = self
        self.room = room
        self.convo = Conversation()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="listen-aux")
        self._lock = threading.Lock()
        self.cursor = 0.0  # when the agent audio received so far ends, played back to back
        self._pending: list = []  # (heard_t, text, turn) not yet heard
        self.heard = ""
        self.sent_n = 0
        self.turn: Optional[int] = None  # the agent turn of the newest words
        self.muted: set = set()
        self.reaction: Optional[dict] = None
        self.last_bc_t = -1e9
        self.last_kind = ""
        self.bc_sent_n = -1
        self.turn_speech_s = 0.0
        self.turn_first_n = 1
        self.turn_open = False
        self.quiet_since: Optional[float] = None
        self.agent_talking = False
        self.last_sentence = ""
        self.last_sentence_t: Optional[float] = None
        self._last_step_t: Optional[float] = None
        self.counts = {"aux_calls": 0, "aux_errors": 0, "aux_usd": 0.0, "sentences": 0, "sentences_muted": 0,
                       "fragments": 0, "backchannels": 0, "cut_ins": 0, "cut_ins_dropped": 0}

    # -------------------------------------------------------------- feeding
    def agent_audio(self, t: float, dur_s: float) -> float:
        self.cursor = max(self.cursor, t) + max(0.0, dur_s)
        return self.cursor

    def agent_interrupted(self, t: float) -> int:
        self.cursor = min(self.cursor, t)
        with self._lock:
            dropped = [p for p in self._pending if p[0] > t]
            self._pending = [p for p in self._pending if p[0] <= t]
        n = 0
        if self.turn is not None:
            n = self.convo.cut(self.turn, t)
        return max(n, len(dropped))

    def agent_text(self, text: str, heard_t: float, turn: int) -> None:
        if not text:
            return
        with self._lock:
            self._pending.append((heard_t, text, turn))
        self.convo.agent_chunk(turn, heard_t, heard_t, text)

    def mute_turn(self, turn: int) -> None:
        self.muted.add(turn)

    def user_said(self, t0: float, t1: float, text: str, kind: str = "line") -> None:
        self.convo.user_said(t0, t1, text, kind)

    def audible(self, now: float) -> bool:
        return now < self.cursor

    # -------------------------------------------------------------- one step
    def step(self, now: float, *, user_talking: bool = False, line_pending: bool = False, may_react: bool = True) -> Optional[dict]:
        dt = 0.0 if self._last_step_t is None else max(0.0, min(0.5, now - self._last_step_t))
        self._last_step_t = now
        talking = self.audible(now)
        self.agent_talking = talking
        if talking:
            if not self.turn_open:  # a new agent turn (or a stretch after a pause of SENTENCE_FLUSH_S)
                self.turn_speech_s = 0.0
                self.turn_first_n = self.sent_n + 1
            self.turn_speech_s += dt
            self.quiet_since = None
            self.turn_open = True
        elif self.quiet_since is None:
            self.quiet_since = now
        with self._lock:
            ready = [p for p in self._pending if p[0] <= now]
            self._pending = [p for p in self._pending if p[0] > now]
        done: list = []
        for _, text, turn in ready:
            if self.turn is not None and turn != self.turn and self.heard.strip():  # a new turn: the old rest goes first
                s, frag = flush_rest(self.heard)
                self.heard = ""
                self._flushed(s, frag, done)
            self.turn = turn
            d, self.heard = split_sentences(self.heard, text, self.s.sentence_max_words)
            done += [(x, turn) for x in d]
        if flush_due(self.turn_open, self.quiet_since, now, self.s.sentence_flush_s):
            self.turn_open = False
            s, frag = flush_rest(self.heard)
            self.heard = ""
            self._flushed(s, frag, done)
        for sentence, turn in done:
            if sentence.strip():
                self._submit(sentence.strip(), turn, now)
        if not may_react:
            return None
        return self._decide(now, user_talking, line_pending)

    def _flushed(self, s: Optional[str], frag: Optional[str], done: list) -> None:
        if s:
            done.append((s, self.turn))
        elif frag:
            self.counts["fragments"] += 1
            self.log("fragment_dropped", {"text": frag})

    def _history(self, now: float, turn: Optional[int]) -> str:
        return self.convo.history_text(now, current_turn=turn if self.agent_talking else None)

    def _submit(self, sentence: str, turn: Optional[int], now: float) -> None:
        self.last_sentence, self.last_sentence_t = sentence, now
        if turn in self.muted:  # the greeting: no reaction
            self.counts["sentences_muted"] += 1
            self.log("sentence_muted", {"turn": turn, "sentence": sentence})
            return
        self.sent_n += 1
        self.counts["sentences"] += 1
        n = self.sent_n
        cue = self.ears.cue(now)
        room = self.room(now) if self.room is not None else ""
        task = aux_task_text(sentence, cue, room, bc_t=self.s.bc_threshold, turn_t=self.s.turn_threshold,
                             cut_t=self.s.cutin_threshold)
        prompt = aux_prompt(self.system_prompt, self._history(now, turn), task)
        last_kind = self.last_kind

        def job() -> None:
            t0 = time.perf_counter()
            try:
                self.counts["aux_calls"] += 1
                rep = self.aux(prompt)
                raw = rep.get("text") if isinstance(rep, dict) else rep
                if isinstance(rep, dict) and rep.get("text") is None and rep.get("error"):
                    raise RuntimeError(str(rep.get("error")))
                r = parse_aux_reply(raw, n=n, sentence=sentence, t_sentence=now, t_ready=self._now_after, t0_perf=t0,
                                    last_kind=last_kind)
                usd = float(rep.get("usd") or 0.0) if isinstance(rep, dict) else 0.0
                self.counts["aux_usd"] += usd
                r["turn"] = turn
                self.reaction = r
                self.log("aux", dict(r, cue=cue, model=rep.get("model") if isinstance(rep, dict) else None, usd=usd))
            except Exception as e:  # noqa: BLE001 - a failed call keeps no reaction (a NO)
                self.counts["aux_errors"] += 1
                self.log("aux_error", {"n": n, "error": repr(e)[:300]})

        self._pool.submit(job)

    def _now_after(self) -> Any:
        return self._clock_now() if self._clock_now is not None else self._last_step_t

    def _decide(self, now: float, user_talking: bool, line_pending: bool) -> Optional[dict]:
        r = self.reaction
        cue = self.ears.cue(now)
        if self.s.cut_in and r and r.get("wrong") and not r.get("cut_used"):
            if not self.agent_talking or user_talking or line_pending:
                if not self.agent_talking and not r.get("cut_dropped"):  # Tau Voice: only while the agent speaks
                    r["cut_dropped"] = True
                    self.counts["cut_ins_dropped"] += 1
                    self.log("cut_in_dropped", {"n": r["n"], "why": r.get("why"), "reason": "the agent went quiet first"})
            else:
                by, age = cut_in_by(r, cue, now, threshold=self.s.cutin_threshold, deadline_s=self.s.cutin_deadline_s,
                                    max_age_s=self.s.reaction_max_age_s)
                if by:
                    r["cut_used"] = True
                    self.counts["cut_ins"] += 1
                    row = {"n": r["n"], "why": r.get("why"), "cue": cue, "by": by, "wait_s": round(age, 2)}
                    self.log("cut_in", row)
                    return {"do": "cut_in", **row}
        if self.s.backchannel and backchannel_due(
                r, now=now, cue=cue, agent_talking=self.agent_talking, agent_speech_s=self.turn_speech_s,
                user_talking=user_talking, line_pending=line_pending, sent_n=self.sent_n, turn_first_n=self.turn_first_n,
                bc_sent_n=self.bc_sent_n, last_sentence=self.last_sentence, last_bc_t=self.last_bc_t,
                bc_threshold=self.s.bc_threshold, refractory_s=self.s.bc_refractory_s,
                min_agent_speech_s=self.s.bc_min_agent_speech_s, max_age_s=self.s.reaction_max_age_s):
            r["used"] = True
            self.last_bc_t = now
            self.bc_sent_n = self.sent_n
            self.counts["backchannels"] += 1
            spoken = bc_tone(r["kind"], r["words"])
            self.last_kind = spoken.strip().lower()
            row = {"n": r["n"], "kind": r["kind"], "words": r["words"], "spoken": spoken, "cue": cue, "t_fire": round(now, 3)}
            self.log("backchannel", row)
            return {"do": "backchannel", **row}
        return None

    def close(self) -> dict:
        self._pool.shutdown(wait=False, cancel_futures=True)
        try:
            self.ears.close()
        except Exception as e:  # noqa: BLE001
            self.log("ears_close_error", {"error": repr(e)[:200]})
        return dict(self.counts)


__all__ = [
    "BC_THRESHOLD", "TURN_THRESHOLD", "CUTIN_THRESHOLD", "CUTIN_DEADLINE_S", "BC_REFRACTORY_S", "BC_MIN_AGENT_SPEECH_S",
    "FILLER_AFTER_S", "FILLER_WINDOW_S", "SENTENCE_FLUSH_S", "REACTION_MAX_AGE_S", "BC_MODEL", "BC_KINDS", "MIND_TASK",
    "AUX_TASK", "BC_WORDS", "bc_words", "bc_tone", "aux_task_text", "aux_prompt", "parse_aux_reply", "split_sentences",
    "flush_due", "flush_rest", "cut_in_by", "backchannel_due", "thinking_sound_due", "yield_threshold", "OverlapClock",
    "vap_open", "vap_cues", "vap_close", "VapEars", "StubEars", "StubAux", "Conversation", "ListenSettings", "Listener",
    "INCOMPLETE", "YIELD_WHEN_TALKED_OVER_S", "YIELD_WHEN_INTERRUPTING_S",
]
