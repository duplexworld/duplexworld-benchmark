# the agent opens the call ("Hi! How can I help you today?", as in tau2-bench and
# DuplexWorld; the same harness side for every agent). ON by default in every world.
"""The agent opening: one world setting, one kickoff on the wire, the same for every agent and every world.

Plain version: every call starts the way a phone line does. The agent picks up and says the greeting, the user
answers with a hello and her first request.

Setting, a top-level section of the world's ``config/world.yaml``. Since it is ON by default: a world
config without the section gets the agent opening with the default text, and only ``enabled: false`` turns it off.
Every world's world.yaml still writes the section out, so the setting is visible::

 agent_opening:
 enabled: true
 text: "Hi! How can I help you today?" # the greeting the agent says, word for word
 user_fallback_s: 12.0 # no agent speech by then: the user opens as before

``agent_opening(None)`` (no world config at all: upstream tau2 calls and bare fixtures) stays off, so upstream
behaviour is unchanged.

With it on:
- the agent's system instruction ends with ``instruction_line(text)`` (``with_instruction``; the calc path does it in
 ``arms._build_message``); the line holds the greeting in double quotes in a fixed shape, so a bridge can read it back
 with ``GREETING_IN_INSTRUCTION``;
- the adapter sends ONE ``realtimeInput.text`` equal to ``KICKOFF_TEXT`` (``KICKOFF_MESSAGE``) after the first video
 frame (no later than ``KICKOFF_LATEST_S``, 2 s, tick 10 at 200 ms), before that tick's audio (``agent_kickoff``
 event). Native Gemini Live answers it by speaking the greeting (prompted). A bridge recognises the kickoff by its
 exact text and opens its backend its own way (scripted TTS of the text for cascades and Qwen, prompted for
 GPT-Realtime and GPT Live); docs/AGENT_OPENING.md is the contract;
- the adapter logs the agent's first turn after the kickoff as ``agent_greeting`` (``text``, ``expected``, ``exact``,
 ``matched`` ignoring case and punctuation), so a paraphrase is visible on every call (``GreetingTracker``);
- the user does not open; her prompt's opening bullet says the agent greets and she answers with a hello and her first
 request (``user_prompt_for_opening``); with no agent speech by ``user_fallback_s`` she opens as before and
 ``agent_opening_missed`` is logged (``UserOpeningGate``).
A world with its own runtime uses these helpers, so the text, the kickoff and the regex exist once, here. No tau code is
used; the greeting wording is the project's choice.

Scripted mode (the Tau Voice way; ``mode: scripted``, the default; ``mode: prompted`` keeps the kickoff
path above). Plain version: the agent does not have to decide to pick up. The harness plays the greeting the agent's
own voice recorded once (``harness/assets/agent_greetings/<key>.wav``, PROVENANCE.md there) the moment the call starts,
as the agent's first turn: the user hears it, it is in the agent's audio track and transcript, and it is logged as
``agent_greeting`` with ``source: scripted``. No kickoff is sent, and the agent's instruction says it has already
greeted (``scripted_instruction_line``). A runtime asks ``ao.for_agent(model, voice)``: it returns the opening with the
recording when one exists for that agent's voice, else the prompted opening (``fallback_reason`` says why). Only a
runtime that calls ``for_agent`` and plays the greeting (``ScriptedGreeting``, ``play_scripted_greeting``) runs scripted;
a runtime that has not been wired yet keeps the prompted path unchanged.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import wave
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Optional

SECTION = "agent_opening"
DEFAULT_TEXT = "Hi! How can I help you today?"
KICKOFF_TEXT = "(The call has connected.)"
DEFAULT_USER_FALLBACK_S = 12.0  # was 6.0; GPT Live greeted 6.12 s after the kickoff (gptlive_az_v4_hero_1)
KICKOFF_LATEST_S = 2.0  # no video frame out by then: the kickoff goes anyway (tick 10 at 200 ms, calc_adapter)
_LINE = ('You speak first on this call. When it connects, say exactly "{text}" and nothing else, then wait for the '
         "user to tell you what they need.")
# what a bridge matches in setup.systemInstruction to read the greeting back (docs/AGENT_OPENING.md)
GREETING_IN_INSTRUCTION = re.compile(r'When it connects, say exactly "(?P<greeting>[^"]+)" and nothing else')
# scripted mode: the harness has already played the greeting in the agent's voice
_SCRIPTED_LINE = ('You have already opened this call by saying "{text}". Do not greet again; wait for the user to tell you '
                  "what they need.")
MODES = ("scripted", "prompted")
DEFAULT_MODE = "scripted"
GREETINGS_DIR = Path(__file__).resolve().parents[2] / "assets" / "agent_greetings"  # harness/assets/agent_greetings
GREETING_RATE = 24000  # the recordings are 24 kHz mono PCM16, the Live wire's output rate
# the agent (the setup's model name without "models/") and, for Gemini Live, its voice: the recording that is its voice
# (PROVENANCE.md in GREETINGS_DIR). An agent missing here, or whose file is missing, runs the prompted opening.
GREETING_KEYS: dict = {
    ("gemini-3.8-live", "Kore"): "gemini_live_kore",
    "gpt-live-1-azastra-medium": "gpt_live_marin",  # bridge 8784: gpt-live-1, voice marin (the bridge default)
    "gpt-live-1-astra-medium": "gpt_live_marin",  # bridge 8782
    "gpt-live-1-sol-low": "gpt_live_marin",
    "gpt-realtime-2.1-medium": "gpt_realtime_marin",  # bridge 8781: Azure gpt-realtime-2.1, voice marin (the bridge default)
    "cascade-a2-closed": "cascade_a2_will",  # voice policy: bridge 8775, ElevenLabs eleven_v4_turbo, stock voice Will (was cascade_a2_sarah, eleven_v3)
}
_BANNED = ("—", "–", "--", '"')
# the user's side: the harness user prompt's opening bullet (prompts/*/user/system_prompt.md) and the bullet that replaces
# it when the agent opens (docs/AGENT_OPENING.md section 4; computeruseworld.user.build imports both from here)
USER_OPENS_LINE = ("- When the conversation starts and nobody has spoken yet, your first line opens it: greet the agent and "
                   "say in one sentence what you need help with, for example \"Hi! I'm hoping you can help me with "
                   "something.\" Make your first request in a later line. This greeting is the one pleasantry you always "
                   "say, however terse you are.")
AGENT_OPENS_USER_LINE = ("- The agent opens the conversation with a greeting. Answer it with a brief hello and your first "
                         "request in the same line. This hello is the one pleasantry you always say, however terse you are.")


@dataclass(frozen=True)
class AgentOpening:
    enabled: bool = True
    text: str = DEFAULT_TEXT
    kickoff: str = KICKOFF_TEXT
    user_fallback_s: float = DEFAULT_USER_FALLBACK_S
    mode: str = DEFAULT_MODE  # the setting; the call runs scripted only once for_agent found the agent's recording
    greeting_wav: Optional[str] = field(default=None, compare=False)  # set by for_agent
    greeting_key: Optional[str] = field(default=None, compare=False)
    fallback_reason: Optional[str] = field(default=None, compare=False)

    @property
    def scripted(self) -> bool:
        """The call plays the recorded greeting at t = 0 and sends no kickoff."""
        return self.enabled and self.mode == "scripted" and self.greeting_wav is not None

    @property
    def instruction(self) -> str:
        return scripted_instruction_line(self.text) if self.scripted else instruction_line(self.text)

    def for_agent(self, model: Optional[str], voice: Optional[str] = None, root: Optional[Path] = None) -> "AgentOpening":
        """This opening for one agent: scripted with the agent's recording when the mode is scripted and the recording
 exists, else prompted (``fallback_reason`` set). Unchanged when the opening is off or the mode is prompted."""
        if not self.enabled or self.mode != "scripted":
            return self
        key = greeting_key(model, voice)
        if key is None:
            return replace(self, greeting_wav=None, greeting_key=None,
                           fallback_reason=f"no recorded greeting for agent {model!r} (voice {voice!r}): prompted")
        path = Path(root or GREETINGS_DIR) / f"{key}.wav"
        if not path.is_file():
            return replace(self, greeting_wav=None, greeting_key=key, fallback_reason=f"{path} missing: prompted")
        return replace(self, greeting_wav=str(path), greeting_key=key, fallback_reason=None)

    def as_dict(self) -> dict:
        """For a call's setup record."""
        return {"enabled": self.enabled, "text": self.text, "kickoff": self.kickoff, "user_fallback_s": self.user_fallback_s,
                "mode": self.mode, "effective_mode": ("scripted" if self.scripted else "prompted") if self.enabled else None,
                "greeting_key": self.greeting_key, "greeting_wav": self.greeting_wav, "fallback_reason": self.fallback_reason}


OFF = AgentOpening(enabled=False)


def instruction_line(text: str) -> str:
    """The line added at the end of the agent's system instruction (prompted mode)."""
    return _LINE.format(text=text)


def scripted_instruction_line(text: str) -> str:
    """The line added at the end of the agent's system instruction in scripted mode: the greeting was already said."""
    return _SCRIPTED_LINE.format(text=text)


def greeting_key(model: Optional[str], voice: Optional[str] = None) -> Optional[str]:
    """The recording key of an agent (``GREETING_KEYS``): by model, and for Gemini Live by model and voice."""
    m = str(model or "").removeprefix("models/")
    return GREETING_KEYS.get((m, voice)) or GREETING_KEYS.get(m)


def agent_opening(world_config: Optional[Mapping[str, Any]]) -> AgentOpening:
    """The world's ``agent_opening`` section: on with the defaults when the section is absent, off only with
 ``enabled: false``. ``None`` (no world config at all) is off.

 Raises:
 ValueError: a malformed section (unknown keys, empty text, a double quote or a dash in the text, a
 non-positive fallback).
 """
    if world_config is None:
        return OFF
    raw = world_config.get(SECTION)
    if raw is None:
        return AgentOpening()
    if not isinstance(raw, Mapping):
        raise ValueError(f"{SECTION} must be a mapping")
    unknown = set(raw) - {"enabled", "text", "user_fallback_s", "mode"}
    if unknown:
        raise ValueError(f"{SECTION}: unknown keys {sorted(unknown)}")
    text = str(raw.get("text", DEFAULT_TEXT)).strip()
    if not text or any(b in text for b in _BANNED):
        raise ValueError(f"{SECTION}.text must be non-empty, without double quotes or dashes: {text!r}")
    fb = float(raw.get("user_fallback_s", DEFAULT_USER_FALLBACK_S))
    if fb <= 0:
        raise ValueError(f"{SECTION}.user_fallback_s must be positive")
    mode = str(raw.get("mode", DEFAULT_MODE))
    if mode not in MODES:
        raise ValueError(f"{SECTION}.mode must be one of {MODES}, got {mode!r}")
    return AgentOpening(enabled=bool(raw.get("enabled", True)), text=text, user_fallback_s=fb, mode=mode)


def with_instruction(system_instruction: str, ao: AgentOpening) -> str:
    """The agent's system instruction with the opening line at its end (unchanged when the opening is off)."""
    if not ao.enabled:
        return system_instruction
    return (system_instruction or "").rstrip() + "\n\n" + ao.instruction


def kickoff_message(ao: AgentOpening) -> dict:
    """The one kickoff message on the Gemini Live wire (docs/AGENT_OPENING.md section 2.1)."""
    return {"realtimeInput": {"text": ao.kickoff}}


KICKOFF_MESSAGE = {"realtimeInput": {"text": KICKOFF_TEXT}}


def is_kickoff(msg_or_text: Any) -> bool:
    """A wire message (or a text) is the kickoff: exact text equality on a ``realtimeInput.text`` (what a bridge and a
 world's fake agent check)."""
    if isinstance(msg_or_text, Mapping):
        ri = msg_or_text.get("realtimeInput")
        msg_or_text = ri.get("text") if isinstance(ri, Mapping) else None
    return msg_or_text == KICKOFF_TEXT


def greeting_from_instruction(system_instruction: str) -> Optional[str]:
    """The greeting an agent opening instruction asks for, or None (what a bridge does on its side)."""
    m = GREETING_IN_INSTRUCTION.search(system_instruction or "")
    return m.group("greeting") if m else None


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", str(text).lower()).split())


def greeting_matches(text: str, expected: str = DEFAULT_TEXT) -> bool:
    """The spoken greeting is the expected line, case and punctuation aside."""
    return bool(expected) and _norm(text) == _norm(expected)


def user_prompt_for_opening(system: str, ao: AgentOpening) -> tuple:
    """The user's system prompt with the agent-opens bullet in place of the user-opens one, and a note of the swap.
 Unchanged with no note when the opening is off or the prompt has no opening bullet (a world prompt of its own)."""
    if not ao.enabled or system.count(USER_OPENS_LINE) != 1:
        return system, []
    return (system.replace(USER_OPENS_LINE, AGENT_OPENS_USER_LINE),
            ["opening agent: the opening bullet says the agent greets first and she answers with her first request"])


class ScriptedGreeting:
    """The recorded greeting as the Live server messages a runtime feeds into its own receive path, as if the agent had
 sent them (scripted mode). ``messages`` are ``(offset_s, message)`` pairs from the call start: the audio in
 ``chunk_s`` pieces (``inlineData`` at 24 kHz) streamed ``lead_s`` ahead of real time, as a Live server does, so the
 playout never runs dry; the words as one ``outputTranscription`` with the first piece; then ``generationComplete``
 and ``turnComplete`` when the last piece is sent. ``due(elapsed_s)`` hands out the ones whose time has come, once."""

    def __init__(self, text: str, wav_path: Any, chunk_s: float = 0.1, lead_s: float = 0.4) -> None:
        with wave.open(str(wav_path), "rb") as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != GREETING_RATE:
                raise ValueError(f"{wav_path}: need 24 kHz mono PCM16")
            self.pcm = w.readframes(w.getnframes())
        self.text, self.wav = str(text), str(wav_path)
        self.key = Path(wav_path).stem
        self.sha256 = hashlib.sha256(self.pcm).hexdigest()
        self.duration_s = len(self.pcm) / 2 / GREETING_RATE
        step = int(chunk_s * GREETING_RATE) * 2
        self.messages: list = []
        for i, a in enumerate(range(0, len(self.pcm), step)):
            sc: dict = {"modelTurn": {"parts": [{"inlineData": {"mimeType": f"audio/pcm;rate={GREETING_RATE}",
                                                                "data": base64.b64encode(self.pcm[a:a + step]).decode("ascii")}}]}}
            if i == 0:
                sc["outputTranscription"] = {"text": self.text}
            self.messages.append((max(0.0, a / 2 / GREETING_RATE - lead_s), {"serverContent": sc}))
        end = self.messages[-1][0] if self.messages else 0.0
        self.messages.append((end, {"serverContent": {"generationComplete": True}}))
        self.messages.append((end, {"serverContent": {"turnComplete": True}}))
        self._next = 0

    @property
    def done(self) -> bool:
        return self._next >= len(self.messages)

    def due(self, elapsed_s: float) -> list:
        out = []
        while self._next < len(self.messages) and self.messages[self._next][0] <= elapsed_s + 1e-9:
            out.append(self.messages[self._next][1])
            self._next += 1
        return out

    def row(self, t_start: float, call_t0: Optional[float] = None) -> dict:
        """The ``agent_greeting`` fields of the played greeting (``t_start`` its first audio, on the runtime's clock)."""
        return {"text": self.text, "expected": self.text, "exact": True, "matched": True, "ended_by": "turn_complete",
                "source": "scripted", "recording": self.key, "sha256": self.sha256, "duration_s": round(self.duration_s, 3),
                "t_start": round(float(t_start), 3), "t_end": round(float(t_start) + self.duration_s, 3),
                "start_s_after_call_start": None if call_t0 is None else round(float(t_start) - float(call_t0), 3)}


async def play_scripted_greeting(g: ScriptedGreeting, on_message: Callable[[float, dict], Any],
                                 now: Callable[[], float], sleep: Callable[[float], Awaitable[Any]],
                                 t0: Optional[float] = None) -> float:
    """Feed ``g``'s messages into ``on_message(t, msg)`` (the runtime's own handler of a Live server message) on time
 from ``t0`` (default now). Returns ``t0``. For a runtime with an asyncio clock; a tick loop calls ``g.due`` itself."""
    t0 = now() if t0 is None else float(t0)
    while not g.done:
        for msg in g.due(now() - t0):
            r = on_message(now(), msg)
            if asyncio.iscoroutine(r):
                await r
        if not g.done:
            nxt = g.messages[g._next][0]
            await sleep(max(0.0, t0 + nxt - now()))
    return t0


@dataclass
class GreetingTracker:
    """The agent's first turn after the kickoff, for the ``agent_greeting`` event (the calc adapter's ``_track_greeting``
 for a world with its own runtime). Feed it the kickoff time, the agent's audio and transcript, and the end of that
 turn; ``finish`` returns the event's fields once."""
    expected: str = DEFAULT_TEXT
    source: str = "agent"  # "scripted": the harness played the recording (kicked at the call start)
    kickoff_t: Optional[float] = None
    first_audio_t: Optional[float] = None
    parts: list = field(default_factory=list)
    done: bool = False
    row: Optional[dict] = None

    def kicked(self, t: float) -> None:
        if self.kickoff_t is None:
            self.kickoff_t = float(t)

    def audio(self, t: float) -> None:
        if self.kickoff_t is not None and not self.done and self.first_audio_t is None:
            self.first_audio_t = float(t)

    def text(self, text: str) -> None:
        if self.kickoff_t is not None and not self.done and text:
            self.parts.append(str(text))

    @property
    def started(self) -> bool:
        return self.first_audio_t is not None or bool(self.parts)

    def finish(self, t: float, ended_by: str = "turn_complete", text: Optional[str] = None) -> Optional[dict]:
        """The ``agent_greeting`` fields at the end of the first turn after the kickoff (None before the kickoff, after
 the first call, or for a turn with no words and no audio). ``text`` replaces the collected pieces (a runtime that
 already joined the turn's words)."""
        if self.done or self.kickoff_t is None:
            return None
        said = " ".join(("".join(self.parts) if text is None else str(text)).split())
        if not said and self.first_audio_t is None:
            return None
        self.done = True
        fa = self.first_audio_t
        self.row = {"text": said, "expected": self.expected, "exact": said == self.expected,
                    "matched": greeting_matches(said, self.expected), "ended_by": ended_by,
                    "source": self.source, "kickoff_t": round(self.kickoff_t, 3), "t_end": round(float(t), 3),
                    "first_audio_s_after_kickoff": None if fa is None else round(fa - self.kickoff_t, 3)}
        return self.row


@dataclass
class UserOpeningGate:
    """The user's side of the opening: she stays silent until the agent has spoken, at most ``user_fallback_s`` from the
 call start (``t0``). The world's own turn policy then makes her wait for the greeting to end. ``held`` is False
 from the agent's first speech on, and also after the fallback; the first time the fallback lets her open,
 ``missed`` holds the ``agent_opening_missed`` fields (take them once with ``take_missed``)."""
    ao: AgentOpening
    t0: float = 0.0
    agent_spoke: bool = False
    missed: Optional[dict] = None
    _missed_taken: bool = False

    def heard_agent(self) -> None:
        self.agent_spoke = True

    def held(self, now: float) -> bool:
        if not self.ao.enabled or self.agent_spoke:
            return False
        if now - self.t0 < self.ao.user_fallback_s:
            return True
        if self.missed is None:
            self.missed = {"wait_s": float(self.ao.user_fallback_s), "t": round(float(now), 3)}
        return False

    def take_missed(self) -> Optional[dict]:
        """Call when her first line starts: the missed fields once, or None (the agent had spoken by then)."""
        if self.missed is None or self._missed_taken or self.agent_spoke:
            return None
        self._missed_taken = True
        return dict(self.missed)
