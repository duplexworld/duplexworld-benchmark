# CuwScreenUser, the ComputerUseWorld user: SheetsWorld's screen user generalized to any app
"""``CuwScreenUser``: the ComputerUseWorld simulated user, forked from SheetsWorld's ``TauVoiceScreenUser``
(``worlds/sheetsworld/src/user/screen_user.py``) and generalized from Calc to any app.

What is Tau Voice's, unchanged (as in SheetsWorld): ``VoiceStreamingUserSimulator`` with
``basic_turn_taking_policy``, realtime generation, the linearized and role-flipped history, the interruption and
backchannel decisions, the backchannel phrases and the per-turn speech effects of the speech complexity preset.

What SheetsWorld added and this keeps as it is: her latest masked screen frame on every line request; pointing while
speaking (a reply with words and ``point_at``, or a line that says where, plays the words at once and moves the
pointer during them, timed from the TTS alignment); hedged line calls; the busy rule (H5); the answer owed rule
(X1); the dash, number and script filters before TTS; stale-line discards; ``user_down`` after repeated failures;
``###STOP###`` as a silent chunk with an end request.

What is new or generalized here (``docs/USER.md``):

- **Pointing at any app.** ``point_at`` takes the scenario's ``point_targets`` (by label). Each target is the region
 ``pt:<name>`` that the harness locates through ``<app>.locate`` and pushes with ``set_regions``; a target that is not
 on screen is refused with a spoken-style error, so the user can ask the agent to show it.
- **Her own ``focus_window``.** She brings one of the scenario's windows to the front (a ``switch_window`` request);
 no timed return (SheetsWorld's notes switched back after 40 s).
- **Pop-ups from the scenario.** ``PopupScheduler`` fires each of the scenario's ``popups`` once, by its trigger
 (``after_tool_completed``, ``at_user_request``, ``after_stage_reported``), as a ``notify`` request carrying the
 pop-up id; the harness shows it the pop-up's way (a banner, a new email, an app's own toast).
- **Frames after a new email.** ``FrameGuard`` paints over the new message's row and the Inbox row in her frames, or
 holds a frame back until they are located, so she never sees the email before the agent mentions it.
- **No holds.** SheetsWorld's sort hold (B5) is gone: ComputerUseWorld has no harness holds on tools.
- **The end request** comes from the settings (``stop.end``), not from a plot.

Model calls go through injected callables (``line_llm``: ``generate_multimodal`` signature; ``decision_llm``:
``generate`` signature) and a TTS backend (``synthesize(text, config, *, with_timestamps) -> TTSAudio``), so tests
fake every service.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import math
import random
import re
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, wait
from contextvars import copy_context
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence, Tuple

from loguru import logger
from pydantic import Field

from tau2.agent.base.streaming import (
    LinearizationStrategy,
    ListenerReactionDecision,
    TurnTakingAction,
    basic_turn_taking_policy,
)
from tau2.data_model.audio import PCM_SAMPLE_RATE, AudioData, AudioEncoding, AudioFormat, audio_bytes_to_string
from tau2.data_model.message import (
    AssistantMessage,
    EnvironmentMessage,
    Message,
    MultiToolMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from tau2.user import silence as _silence  # silence policy: the one shared silence rule
from tau2.orchestrator.calc_types import (
    EndSpec,
    HarnessRequest,
    NotifySpec,
    SwitchWindowSpec,
    TriggerView,
    UIAction,
)
from tau2.user.answer_owed import OwedQuestion, judge_answer, owed_from_messages  # X1

from computeruseworld.user.frames import FrameGuard
from computeruseworld.user.triggers import PopupScheduler
from tau2.user.user_simulator_base import OUT_OF_SCOPE, STOP, TRANSFER
from tau2.user.user_simulator_streaming import (
    UserAudioStreamingState,
    VoiceStreamingUserSimulator,
    _format_conversation_history,
)
from tau2.voice.synthesis.audio_effects.noise_generator import create_background_noise_generator
from tau2.voice.synthesis.audio_effects.scheduler import EffectScheduler, generate_turn_effects
from tau2.voice.synthesis.audio_effects.speech_generator import OutOfTurnSpeechGenerator
from tau2.voice_config import BACKCHANNEL_PHRASES, resolve_background_noise_path, resolve_burst_noise_paths

__all__ = [
    "IMPL_NAME",
    "CHUNK_SIZE",
    "UserPrompts",
    "TauVoiceScreenState",
    "CuwScreenUser",
    "LineMeta",
    "JsonlLog",
    "scrub_dashes",
    "scrub_markdown",
]

IMPL_NAME = "cuw_screen_user"
STREAM_RELEASE_TIMEOUT_S = 15.0  # a streamed line gives up if no audio is released within this
CHUNK_SIZE = 3200  # 16 kHz x 0.2 s (the calc runtime checks chunk_size * 2 == audio.bytes_per_tick)
PCM16_16K = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=PCM_SAMPLE_RATE)
_PAUSE = re.compile(r"\[pause\]", re.IGNORECASE)  # Tau Voice: [pause] becomes "..." on models other than ElevenLabs eleven_v3
# a mid-line "..." (more words follow): a scripted pause (screen_user.pauses); the match ends at the next word
_ELLIPSIS = re.compile(r"(?:\.\.\.|\u2026)\s*(?=[\w\"'])")
_DIGIT = re.compile(r"\d")  # a line with a digit gets no vocal tic (speech_inserts.tics_in_requests)
_QUOTED = re.compile("[\"\u201c\u201d]|(?<![\\w])'[^']+'(?![\\w])")  # a quoted name: double quotes, or 'words'
# a name spelled out, three or more letters said one by one ("C, O, R", "C O R", "C. O. R."): no vocal tic inside it
# (with the user's names bullet; reviewer agents standing in for the maintainers)
_SPELLED = re.compile(r"\b[A-Za-z][,.]?\s+[A-Za-z][,.]?\s+[A-Za-z]\b")
_TOKENS = (STOP, TRANSFER, OUT_OF_SCOPE)
MAX_DISCARDS_IN_ROW = 3  # stale lines thrown away in a row before the next one is played anyway
# pointing before speaking: the words of a point wait for the lane to report the pointer move ended, at most
# point_at.move_s plus this margin (a sham or refused move never reports); the move took 0.75 s for move_s 0.6 on the VM
POINT_ACK_MARGIN_S = 0.4
_MOVE_DONE = frozenset({"COMPLETED", "FAILED", "CANCELLED", "CANCEL_LATE", "ORPHANED"})
# a spoken line that says where without pointing ("right here", "this spot", "where my mouse is"); "from here",
# "here's", "here is" and "here you go" do not point
_DEICTIC = re.compile(
    r"(?<!\bfrom )\bhere\b(?!\s*(?:['\u2019]s\b|is\b|are\b|you go\b|we go\b|goes\b))"
    r"|\b(?:right|over) there\b"
    r"|\b(?:this|that) (?:spot|cell|place|one|column|row|area|corner|part|bit|clip|frame|line|field|button|file|box)\b"
    r"|\bwhere (?:my|the) (?:mouse|pointer|cursor) is\b"
    r"|\bwhere I(?:['\u2019]m| am) pointing\b",
    re.IGNORECASE,
)
# pointing while speaking: when a reply that points says none of the words above, its move is timed to the
# first of these ("make this bold"); with none of them either, it is timed to the start of the line
_THIS = re.compile(r"\b(?:this|these|that|those)\b", re.IGNORECASE)
OPENING_NOTE = ("The conversation has just started and nobody has spoken yet. Open it: greet the agent and say in "
                "one sentence what you need help with. Make your first request in your next line.")
# house rule for spoken text: ElevenLabs renders a dash as a pause, so U+2014, U+2013 and a double hyphen never reach TTS
_DASH = re.compile("\\s*(?:\u2014|\u2013|\u2015|\u2012|\u2e3a|\u2e3b|-{2,})\\s*")
_MINUS = re.compile("\u2212(?=\\s*\\d)")  # a minus sign before a number is read as the word


# markdown marks in a spoken line (backstop for the user guidelines' plain words bullet): bold and italic
# asterisks, backticks, heading hashes and bullet marks at a line start. Underscores (file names) and a single hyphen
# inside words are kept.
_MD = re.compile(r"\*\*|(?<!\w)\*(?=\w)|(?<=\w)\*(?!\w)|`+|^\s*#{1,6}\s+|^\s*[-*\u2022]\s+", re.M)


def scrub_markdown(text: str) -> str:
    """Remove markdown marks (bold and italic asterisks, backticks, heading hashes, bullet marks) before TTS: the
 voice reads ** as "star". Underscores inside a file name are kept. A line with no mark comes back unchanged."""
    if not _MD.search(text):
        return text
    return re.sub(r" {2,}", " ", _MD.sub("", text)).strip()


def scrub_dashes(text: str) -> str:
    """Replace em dashes, en dashes and double hyphens with ", ", then tidy the punctuation and spaces around them.

 A single hyphen (``uh-huh``, ``A - B``) is kept. The prompts stay verbatim; only spoken text is filtered.
 """
    text = _MINUS.sub("minus ", text).replace("\u2212", "\u2014")
    if not _DASH.search(text):
        return text
    out = _DASH.sub(", ", text)
    out = re.sub(r",(?:\s*,)+", ",", out)  # ", ," from two dashes or a dash after a comma
    out = re.sub(r"\s*,\s*([.!?;:])", r"\1", out)  # ", ." -> "."
    out = re.sub(r"([.!?;:])\s*,", r"\1", out)  # ". ," -> "."
    out = re.sub(r"^\s*,\s*", "", out)
    out = re.sub(r"\s*,\s*$", "", out)
    out = re.sub(r"\s+,", ",", out)
    return re.sub(r" {2,}", " ", out).strip()


# house rule for spoken numbers (found in SW_S2_w1_1): ElevenLabs flash read "over 1,500" so that both
# Gemini and our own ASR heard "over 500". Comma-grouped amounts are spoken as words; plain digits (order ids such as
# 1047) are left to the voice.
_GROUPED = re.compile(r"(?<![\d.,])\$?\d{1,3}(?:,\d{3})+(?![\d,]*\d)")
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _below_thousand(n: int) -> str:
    words = []
    if n >= 100:
        words.append(f"{_ONES[n // 100]} hundred")
        n %= 100
    if n >= 20:
        words.append(_TENS[n // 10] + (f" {_ONES[n % 10]}" if n % 10 else ""))
    elif n or not words:
        words.append(_ONES[n])
    return " ".join(words)


def number_words(n: int) -> str:
    """0 <= n < 10**12 in words: 1500 -> "one thousand five hundred"."""
    if n == 0:
        return "zero"
    parts = []
    for size, name in ((10**9, "billion"), (10**6, "million"), (10**3, "thousand"), (1, "")):
        if n >= size:
            chunk, n = divmod(n, size)
            parts.append(_below_thousand(chunk) + (f" {name}" if name else ""))
    return " ".join(parts)


# house rule for spoken text (found in SW_S3_w1_1): the user model once put a Cyrillic word ("\u0442\u0443\u0440\u0443\u0448")
# into an English line. Words with letters outside Latin script are dropped before TTS and the drop is logged.
_NON_LATIN_WORD = re.compile(r"\S*[^\x00-\u024F\u1E00-\u1EFF\u2000-\u206F\u20A0-\u20CF\s]\S*")


def drop_non_latin_words(text: str) -> str:
    out = _NON_LATIN_WORD.sub("", text)
    out = re.sub(r"\s+([,.!?;:])", r"\1", out)
    return re.sub(r" {2,}", " ", out).strip() if out != text else text


def speak_grouped_numbers(text: str) -> str:
    """Write comma-grouped amounts as words ("1,500" -> "one thousand five hundred", "$2,040" -> "two thousand forty dollars")."""
    def one(m: "re.Match[str]") -> str:
        tok = m.group(0)
        dollars = tok.startswith("$")
        n = int(tok.lstrip("$").replace(",", ""))
        return number_words(n) + (" dollars" if dollars else "")
    return _GROUPED.sub(one, text)


# =============================================================================================
# Records
# =============================================================================================


class JsonlLog:
    """Append-only JSONL writer shared by the worker threads; ``close`` refuses later writes so
 nothing lands in the record after the run logger finalized it. ``records`` keeps a copy in tests."""

    def __init__(self, path: Optional[Path] = None, *, keep: bool = False) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.Lock()
        self._closed = False
        self.records: Optional[list[dict]] = [] if keep else None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: Mapping[str, Any]) -> None:
        import json

        line = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
        with self._lock:
            if self._closed:
                return
            if self.records is not None:
                self.records.append(json.loads(line))
            if self.path is not None:
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")

    def close(self) -> None:
        with self._lock:
            self._closed = True


@dataclass
class LineMeta:
    """One spoken user line: what was said, how it was voiced and the ticks that carried it."""

    call_id: Optional[int]
    source: str  # "llm" (her model wrote it) or "backchannel" (Tau Voice phrase after an LLM decision)
    text: str  # what her model wrote (the history keeps this)
    spoken_text: str  # audio_script_gold: the text with an in-turn vocal tic, as Tau Voice records it
    tts_text: str  # what the TTS read (pause tags replaced, tic removed); the alignment spells this
    char_times_ms: tuple[tuple[float, float], ...]
    duration_ms: float
    sha256_audio: str
    vocal_tic: Optional[str] = None
    original_text: Optional[str] = None  # her model's words when the dash filter changed them
    snapshot_tick: Optional[int] = None  # the tick whose history the line was written from
    stop_after: bool = False
    llm_s: Optional[float] = None
    tts_s: Optional[float] = None
    tts_model: Optional[str] = None
    line_id: str = ""
    chunks: list[tuple[int, int, int]] = field(default_factory=list)
    remaining: int = 0
    cut: bool = False
    t_first: Optional[float] = None
    t_last: Optional[float] = None
    finished: bool = False
    # latency record (run clock, seconds): her model call, its answer, the end of her TTS; hedged is whether a
    # second request was sent and hedge_winner which answer was used
    t_llm_start: Optional[float] = None
    t_llm_end: Optional[float] = None
    t_tts_end: Optional[float] = None
    hedged: Optional[bool] = None
    hedge_winner: Optional[str] = None
    # streaming TTS (user.tts.streaming): how the line was voiced; all None / empty while the flag is off
    streamed: Optional[bool] = None
    stream_note: Optional[str] = None  # why a line was voiced whole although streaming is on
    first_audio_ms: Optional[float] = None
    total_ms: Optional[float] = None
    fallback: Optional[str] = None
    underruns: Optional[int] = None


@dataclass
class _LiveLine:
    """A streamed line whose audio is still arriving: the stream, its tick feed and the text slots (one per word)."""

    stream: Any
    feed: Any
    text: str
    tts_text: str
    slots: list  # (start char, end char) per word of ``text``
    uuid: str
    next_slot: int = 0
    n_chunks: int = 0
    pcm_chunks: list = field(default_factory=list)
    initial: list = field(default_factory=list)  # chunks released before the line was queued
    meta: Optional[Any] = None
    last_chunk: Optional[Any] = None


class TauVoiceScreenState(UserAudioStreamingState):
    """Tau Voice's user state plus the screen-sharing fields the generation snapshot carries."""

    # (len(ticks) when added, a system note's text or the messages of a point made while she spoke)
    notes: list[tuple[int, Any]] = Field(default_factory=list)
    frame_for_call: Any = None  # the latest masked frame when a line request starts
    call_reason: Optional[str] = None
    t_for_call: Optional[float] = None
    tick_for_call: Optional[int] = None  # the view tick of the snapshot (stale-line check, review item 24)
    call_id_for_call: Optional[int] = None
    # silence policy: "note" or "nudge" when tau2.user.silence started this decision (was
    # busy_ticks, busy_checkin and busy_nudge: H5's own 12 s check-in and 30 s nudge)
    silence_kind: Optional[str] = None


class _InsertsGenerator(OutOfTurnSpeechGenerator):
    """Tau Voice's out-of-turn speech generator, rendering through an injected TTS backend (tests,
 offline) instead of ``synthesize_voice``. Same items, same muffling, same playback logic."""

    def __init__(self, *, backend: Any, tts_config: Any, **kw: Any) -> None:
        super().__init__(**kw)
        self._backend = backend
        self._tts_config = tts_config

    def _generate_item(self, item: Any) -> tuple[Any, Optional[AudioData]]:
        from tau2.voice.synthesis.audio_effects.effects import apply_constant_muffling
        from tau2.voice.utils.audio_preprocessing import resample_audio

        try:
            a = self._backend.synthesize(item.text, self._tts_config, with_timestamps=False)
            audio = AudioData(data=bytes(a.pcm16k), format=AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=int(a.sample_rate)))
            if audio.format.sample_rate != self.target_sample_rate:
                audio = resample_audio(audio, self.target_sample_rate)
            if item.is_muffled:
                audio = apply_constant_muffling(audio)
            return item, audio
        except Exception as e:  # noqa: BLE001 - as Tau Voice: a failed item is skipped
            logger.warning(f"speech insert {item.text!r} not rendered: {e!r}")
            return item, None


@dataclass(frozen=True)
class UserPrompts:
    """The texts and tools the user sends, taken from the call (``computeruseworld.user.build.user_prompts``):
 ``system_prompt`` as assembled by the harness, ``instructions`` the rendered scenario inside it, the user tools
 as OpenAI schemas, the decision prompts, the role reminder and the frame label; ``manifest`` names every
 source file with its sha256."""

    system_prompt: str
    instructions: str
    tools: tuple[dict, ...]
    tool_names: tuple[str, ...]
    point_at_targets: tuple[str, ...]  # the labels of the scenario's point targets (her point_at enum)
    interruption: str
    backchannel: str
    backchannel_kind: str
    role_reminder: str
    manifest: Mapping[str, Any] = field(default_factory=dict)
    window_labels: tuple[str, ...] = ()  # the windows her focus_window can bring forward
    stop_condition: str = ""  # the scenario's stop line, for the stop gate


# =============================================================================================
# The user
# =============================================================================================


class CuwScreenUser(VoiceStreamingUserSimulator):
    """See the module docstring. Build it with ``computeruseworld.user.build.build_user``."""

    owns_clock: Optional[bool] = None
    SILENCE_WORLD = "computeruseworld"  # silence policy: the world named in silence.json
    # a line that says where with no point of its own points at her tool's only target first
    point_before_deictic_line: bool = True

    def __init__(
        self,
        *,
        settings: Any,
        prompts: Any,
        plan: Any,
        seeds: Any,
        tts_backend: Any,
        tts_config: Any,
        inserts_tts_config: Any,
        inserts_backend: Any = None,
        tts_streaming: bool = False,
        stream_preroll_ms: float = 200.0,
        line_llm: Optional[Callable[..., Any]] = None,
        decision_llm: Optional[Callable[..., Any]] = None,
        build_info: Optional[Mapping[str, Any]] = None,
        **kw: Any,
    ) -> None:
        if kw.get("chunk_size", CHUNK_SIZE) != CHUNK_SIZE:
            raise ValueError(f"the screen user's chunk_size must be {CHUNK_SIZE} (16 kHz x 0.2 s)")
        for forbidden in ("tools", "instructions", "llm", "llm_args"):
            if forbidden in kw:
                raise ValueError(f"{forbidden} comes from the settings and the prompts, not the caller")
        if not settings.realtime_generation:
            raise ValueError("the screen user needs realtime_generation (no LLM or TTS on the loop thread)")
        kw["chunk_size"] = CHUNK_SIZE
        kw["realtime_generation"] = True
        self.settings = settings
        self.prompts = prompts
        self.plan = plan
        self.plot = None  # no plot: pop-ups come from the scenario (WorldUser's optional plot member)
        self.seeds = seeds
        self.tts_backend = tts_backend
        self.tts_config = tts_config
        self.inserts_tts_config = inserts_tts_config
        self.inserts_backend = inserts_backend
        self.tts_streaming = bool(tts_streaming)  # user.tts.streaming: lines stream into the queue (else whole, as before)
        self.stream_preroll_ms = float(stream_preroll_ms)
        self._live: dict[str, _LiveLine] = {}  # line id -> a streamed line still receiving audio (tick thread)
        self._stream_by_msg: dict[int, _LiveLine] = {}  # message id -> its stream until the line is chunked
        self.build_info = dict(build_info or {})
        if line_llm is None:
            from tau2.utils.llm_utils import generate_multimodal as line_llm
        if decision_llm is None:
            from tau2.utils.llm_utils import generate as decision_llm
        self._line_llm = line_llm
        self._decision_llm = decision_llm
        super().__init__(
            tools=None,  # her tools are OpenAI schemas run inside this class, never through tau2's toolkit
            instructions=prompts.instructions,
            llm=settings.llm.model,
            llm_args=settings.llm.args.kwargs(),
            **kw,
        )
        if self.voice_settings.speech_environment.telephony_enabled:
            raise ValueError("the screen user is a 16 kHz screen-share call: telephony must be off")
        # silence policy: Tau Voice's own silence annotation is off (no "[Both parties silent
        # for X seconds]" in her history); the shared rule writes her silence notes instead (tau2.user.silence)
        self.silence_annotation_threshold_ticks = None
        # she opens the conversation, so her first line is asked for after settings.opening_wait_s, not after
        # Tau Voice's wait_to_respond_threshold_self (5 s, made for an agent that greets first). Tau Voice's gate is
        # "ticks since her last generation < that threshold"; starting the count early moves only her first line, and
        # from it on every Tau Voice wait applies unchanged.
        opening_ticks = int(round(float(settings.opening_wait_s) / float(self.tick_duration_seconds)))
        self._agent_opens = settings.opening == "agent"  # [lab_duplex] tau2.opening
        self._opening_missed_logged = False
        if self._agent_opens:
            # [lab_duplex] the agent greets first: Tau Voice's "no agent speech yet" gate holds her until
            # agent_opening_wait_s (her fallback opening); once the agent has spoken the gate is off and she answers
            # through the normal reply policy
            opening_ticks = int(round(float(settings.agent_opening_wait_s) / float(self.tick_duration_seconds)))
            self._last_generation_tick = opening_ticks - int(self.wait_to_respond_threshold_self)
        else:
            self._last_generation_tick = min(0, opening_ticks - int(self.wait_to_respond_threshold_self))
        self._opening_ticks = opening_ticks
        self._lock = threading.Lock()
        self._events: list[dict] = []
        self._prompt_log = JsonlLog()
        self._decision_log = JsonlLog()
        self._budget: Any = None
        self._regions: dict[str, Any] = {}
        self._lazy_resolver: Optional[Callable[[str], Any]] = None  # region name -> region or None (harness binds it)
        self._lazy_last: dict[str, float] = {}  # region -> t of its last late locate attempt
        self._mask_box_norm: Optional[tuple[int, int, int, int]] = None
        self._setup_done = False
        self._view: Optional[TriggerView] = None
        self._view_fresh = False
        self._t_now = 0.0
        self._tick_now = 0
        self._clock = (0.0, time.perf_counter())  # (view.t_s, perf_counter) of the latest tick: the run clock on workers
        self._latest_frame: Any = None
        self._call_ids = itertools.count(1)
        self._utt_ids = itertools.count(0)
        self._line_seq = 0
        self._req_seq: dict[str, int] = {}
        self._ui_seq = 0
        self._meta_by_msg: dict[int, LineMeta] = {}
        self._chunk_line: dict[int, str] = {}
        self._lines: dict[str, LineMeta] = {}
        self._epoch = 0
        self._last_chunk_speech = False
        self._pending_requests: list[HarnessRequest] = []
        self._pending_ui: list[UIAction] = []
        self._pending_tool_results: Optional[Message] = None
        # pointing before speaking: words voiced with a point (keyed by the point's message), then held on the tick
        # thread until the pointer move is acknowledged
        self._speech_after_tool: dict[int, dict[str, Any]] = {}
        self._speak_after_point: Optional[dict[str, Any]] = None
        # pointing while speaking: the words of a point (keyed by the voiced line), the pointer moves timed
        # into the line, and the moves whose landing is still to be logged
        self._point_plans: dict[int, dict[str, Any]] = {}
        self._deferred_ui: list[tuple[UIAction, dict]] = []
        self._timed_moves: list[dict[str, Any]] = []
        self._landing: dict[str, dict[str, Any]] = {}
        self._stop_due = False
        self._stop_emitted = False
        self._stopped = False
        self._inserts: Optional[OutOfTurnSpeechGenerator] = None
        # screen events (harness-scheduled, not her choice): the scenario's pop-ups, by trigger
        self._scale = 1.0
        self._scheduler = PopupScheduler(plan, settings.popups)
        self._popup_requests: dict[str, str] = {}  # notify request id -> popup id
        self._popup_rows: dict[str, dict[str, Any]] = {}  # popup id -> its request, ack and delivery
        self._t_last_popup: Optional[float] = None  # when the last pop-up was requested (the inserts' quiet window)
        self._insert_rows: list[dict[str, Any]] = []  # every out-of-turn insert played or skipped
        fc = settings.frames
        self._frames = FrameGuard({p.id: tuple(p.mask_regions()) for p in plan.popups}, pad_px=fc.pad_px,
                                  hold_warn_s=fc.hold_warn_s, enabled=fc.mask_new_mail, fill=fc.fill)
        end_cfg = settings.stop.end
        self._end_spec = (EndSpec(after_drain=end_cfg.after_drain, close_tail_s=float(end_cfg.close_tail_s),
                                  reason="user_stop") if settings.stop.end_beat_id else None)
        self._front: Optional[str] = None  # the window she last brought forward herself (its label)
        self._switches: list[dict[str, Any]] = []
        self._acks: list[dict[str, Any]] = []
        self._tool_calls: list[dict[str, Any]] = []
        # stale-line race (review item 24): the last tick she heard agent speech, and the pending call's snapshot
        self._last_agent_speech_tick: Optional[int] = None
        self._gen_tick: Optional[int] = None
        self._gen_reason: Optional[str] = None
        self._gen_call_id: Optional[int] = None
        self._discarded: list[dict[str, Any]] = []
        self._discards_in_row = 0
        # code review U1: consecutive model or TTS failures end the call with validity reason user_down
        self._validity: Any = None
        self._errors_in_row = 0
        self._errors_total = {"line": 0, "tts": 0}
        self._last_error: Optional[str] = None
        self._t_first_failure: Optional[float] = None
        self._down: Optional[dict[str, Any]] = None
        # transcript review H5: the agent's work (tool calls in flight, results not spoken about) is its turn
        self._t_last_agent_speech: Optional[float] = None
        self._t_last_user_line_end: Optional[float] = None
        self._busy = False
        self._busy_since: Optional[float] = None
        self._busy_intervals: list[list] = []
        self._busy_blocked = 0
        self._busy_periods: list[dict[str, Any]] = []
        # X1: lines judged under the answer owed rule (tau2.user.answer_owed)
        self._answer_rows: list[dict[str, Any]] = []
        # silence policy: one SilenceClock for the call. Inputs: both sides' speech, the agent's
        # tool calls (in flight, finished), her screen frames that changed. Output: a note after 4 s of quiet (again
        # every 4 s) that her next decision gets, or the nudge after 12 s with nothing happening at all.
        self._silence = _silence.SilenceClock(world=self.SILENCE_WORLD, scene="the screen", agent="the agent")
        self._silence_tools_on = False
        self._silence_due: Optional[_silence.SilenceEvent] = None
        self._decisions = 0
        self._note_k: dict[int, int] = {}  # len(ticks) of a note -> its place in the linearized history (cache)
        self._record_dir: Optional[Path] = None

    # == helpers
    def _event(self, kind: str, /, **payload: Any) -> None:
        ev = {"t_mono": self._t_now, **payload, "kind": kind, "tick": self._tick_now}
        with self._lock:
            self._events.append(ev)

    def _book(self, kind: str, usage: Any, model: Optional[str] = None) -> None:
        """Book a model call (``luna``) at the price of the model that answered (``settings.prices``), or
 TTS characters (``tts``) at the config's price, on the episode BudgetGate."""
        if self._budget is None or usage is None:
            return
        try:
            pr = self.settings.price_of(model or self.llm) if kind == "luna" else None
            if pr is not None:
                u = usage if isinstance(usage, Mapping) else (usage.model_dump() if hasattr(usage, "model_dump") else dict(vars(usage)))
                usd = (int(u.get("prompt_tokens") or 0) * pr.in_per_mtok + int(u.get("completion_tokens") or 0) * pr.out_per_mtok) / 1e6
                self._budget.record("luna", dict(u), usd)
            else:
                self._budget.record_usage(kind, usage)
        except Exception as e:  # noqa: BLE001 - an unpriceable usage is logged, never fatal
            logger.error(f"sheets user budget: {kind} usage not recorded: {e!r}")

    def _next_request_id(self, beat_id: str, kind: str) -> str:
        n = self._req_seq.get(f"{beat_id}:{kind}", 0)
        self._req_seq[f"{beat_id}:{kind}"] = n + 1
        return f"{beat_id}:{kind}:{n}"

    def _request(self, beat_id: str, kind: str, why: str, **spec: Any) -> HarnessRequest:
        view = self._view
        req = HarnessRequest(
            request_id=self._next_request_id(beat_id, kind),
            beat_id=beat_id,
            kind=kind,
            tick=view.tick if view is not None else 0,
            t_requested=view.t_s if view is not None else 0.0,
            **spec,
        )
        self._pending_requests.append(req)
        self._event("harness_request", request_id=req.request_id, beat_id=beat_id, request_kind=kind, why=why, source="user")
        return req

    # == calc wiring
    def bind_validity(self, validity: Any) -> None:
        """The episode Validity: a user that stops working adds ``user_down`` (code review U1)."""
        self._validity = validity

    def _note_failure(self, kind: str, error: str) -> None:
        with self._lock:
            self._errors_in_row += 1
            self._errors_total[kind] = self._errors_total.get(kind, 0) + 1
            self._last_error = f"{kind}: {error}"[:300]
            if self._t_first_failure is None:
                self._t_first_failure = self._t_now

    def _note_success(self) -> None:
        with self._lock:
            self._errors_in_row = 0
            self._t_first_failure = None

    def _check_down(self) -> None:
        """Tick thread: 3 failures in a row, or 30 s of failing with no successful line, end the call."""
        if self._down is not None or self._stop_emitted or self._stopped:
            return
        f = self.settings.failure
        with self._lock:
            n, t_first, last = self._errors_in_row, self._t_first_failure, self._last_error
            totals = dict(self._errors_total)
        why = None
        if n >= f.max_errors_in_row:
            why = f"{n} model or TTS failures in a row"
        elif n > 0 and t_first is not None and self._t_now - t_first >= f.max_failing_s:
            why = f"no successful line for {self._t_now - t_first:.0f} s while failing"
        if why is None:
            return
        self._down = {"why": why, "t": self._t_now, "errors_in_row": n, "errors_total": totals, "last_error": last}
        self._event("user_model_down", **self._down)
        if self._validity is not None:
            try:
                self._validity.add("user_down", why)
            except Exception as e:  # noqa: BLE001 - the stop below still ends the call
                logger.error(f"screen user: validity user_down not recorded: {e!r}")
        self._stop_due = True  # the STOP chunk and the end request follow once her queue is empty

    def bind_budget(self, budget: Any) -> None:
        """Book her model calls (``luna``) and TTS characters (``tts``) on the episode BudgetGate."""
        self._budget = budget

    def set_prompt_log(self, path: Path) -> None:
        """Line requests to ``user_prompts.jsonl``, decision requests to ``user_decisions.jsonl``."""
        self._prompt_log = JsonlLog(Path(path))
        self._decision_log = JsonlLog(Path(path).with_name("user_decisions.jsonl"))
        self._record_dir = Path(path).parent  # silence policy: silence.json goes beside it

    def set_regions(self, regions: Mapping[str, Any], *, full: bool = True) -> None:
        """Regions the runtime located (``plan.regions_to_resolve``: ``pt:<target>`` and ``mask:<popup>:...``), at
 setup and again whenever the screen may have moved (docs/USER.md section 5).

 ``full`` (the harness's ``_push_regions``, which sends ``RegionResolver.current``): the push is every region
 located now, so a point target it leaves out is not on the screen now (her ``point_at`` is refused until a
 later push has it again; a stale box is never pointed at). ``full=False`` adds or replaces only the regions it
 names. Mask regions keep their last box while absent (``FrameGuard.update_regions``)."""
        with self._lock:
            if full:
                self._regions = dict(regions)
            else:
                self._regions.update(dict(regions))
        self._frames.update_regions(regions, self._t_now, full=full)
        self._event("user_regions", names=sorted(regions), full=bool(full), visible=sorted(
            k for k, r in regions.items() if getattr(r, "visible", True) and getattr(r, "aim_px", None) is not None))

    @property
    def regions(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._regions)

    def regions_to_resolve(self) -> dict[str, dict[str, Any]]:
        """What the runtime must locate for this user, with the op and arguments (``UserPlan.regions_to_resolve``)."""
        return self.plan.regions_to_resolve()

    def setup(self, regions: Mapping[str, Any], *, mask_box_norm: Optional[tuple[int, int, int, int]] = None) -> dict[str, Any]:
        """Harness P5: bind the regions located so far and render the speech inserts of the preset. Returns the user
 half of ``plot_plan.json``.

 Unlike SheetsWorld, a point target that is not on screen yet does not fail the call: it may be behind another
 window at the start (the user then asks the agent to show it). Her tool's targets must all be the scenario's.
 A target inside the notification mask is logged (she would not see what she points at)."""
        unknown = [t for t in self.prompts.point_at_targets if self.plan.target(t) is None]
        if unknown:
            raise ValueError(f"screen user setup failed: point_at targets that are not the scenario's: {unknown}")
        unknown_w = [w for w in self.prompts.window_labels if self.plan.window(w) is None]
        if unknown_w:
            raise ValueError(f"screen user setup failed: focus_window windows that are not the scenario's: {unknown_w}")
        with self._lock:
            self._regions = dict(regions)
        self._frames.update_regions(regions, 0.0)
        self._mask_box_norm = mask_box_norm
        if mask_box_norm is not None:
            mx0, my0, mx1, my1 = mask_box_norm
            for t in self.plan.point_targets:
                r = regions.get(t.region)
                b = getattr(r, "box_norm", None)
                if b is not None and getattr(r, "visible", True) and b[0] < mx1 and mx0 < b[2] and b[1] < my1 and my0 < b[3]:
                    self._event("user_plan_warning", what=f"point target {t.name} is inside the notification mask")
        self._inserts = self._render_inserts()
        self._setup_done = True
        rendered = sorted(self._inserts.generated_audio) if self._inserts is not None else []
        self._event("user_plan_config", impl=IMPL_NAME, inserts_rendered=rendered, **self._config_summary())
        return self.plot_plan()

    def _render_inserts(self) -> Optional[OutOfTurnSpeechGenerator]:
        """Tau Voice pre-renders the out-of-turn speech inserts at init; here at P5, before any socket."""
        speech_config = self.voice_settings.synthesis_config.speech_effects_config
        items = speech_config.get_out_of_turn_speech_inserts()
        if not items:
            return None
        cfg = self.inserts_tts_config
        kw = dict(voice_id=cfg.voice_id, provider="elevenlabs", provider_config=cfg, target_sample_rate=PCM_SAMPLE_RATE)
        gen = (
            _InsertsGenerator(backend=self.inserts_backend, tts_config=cfg, **kw)
            if self.inserts_backend is not None
            else OutOfTurnSpeechGenerator(**kw)
        )
        gen.generate_all(items=items)
        n_chars = sum(len(i.text) for i in items)
        self._book("tts", n_chars)
        return gen

    def _config_summary(self) -> dict[str, Any]:
        return {
            "model": self.llm,
            "llm_args": {k: v for k, v in self.llm_args.items()},
            "decision_model": self.settings.decision_llm.model,
            "decision_args": self.settings.decision_llm.args.kwargs(),
            "speech_complexity": self.settings.speech_complexity,
            "persona": self.persona_config.model_dump(mode="json"),
            "wait_to_respond_threshold_other": self.wait_to_respond_threshold_other,
            "wait_to_respond_threshold_self": self.wait_to_respond_threshold_self,
            "yield_threshold_when_interrupted": self.yield_threshold_when_interrupted,
            "yield_threshold_when_interrupting": self.yield_threshold_when_interrupting,
            "interruption_check_interval": self.interruption_check_interval,
            "integration_ticks": self.integration_ticks,
            "silence_annotation_threshold_ticks": self.silence_annotation_threshold_ticks,
            "use_llm_backchannel": self.use_llm_backchannel,
            "backchannel_prompt": self.prompts.backchannel_kind,
            "enable_user_initiated_interruption": self.enable_user_initiated_interruption,
            "tick_duration_seconds": self.tick_duration_seconds,
            "tts_model": getattr(self.tts_config, "model_id", None),
            "inserts_tts_model": getattr(self.inserts_tts_config, "model_id", None),
        }

    def effective_config(self) -> dict[str, Any]:
        """What this user ran with (``run_meta.json`` ``user_config``): models, thresholds, the preset as
 applied, the speech-insert switch, prompt sources and the deviations from Tau Voice."""
        sec = self.voice_settings.synthesis_config.speech_effects_config
        return {
            "impl": IMPL_NAME,
            **self._config_summary(),
            "speech_inserts": {
                "enabled": bool(self.settings.speech_inserts_enabled),
                "filter": self.settings.speech_inserts.model_dump(mode="json"),
                "items": [i.text for i in sec.get_out_of_turn_speech_inserts()],
                "played": sum(1 for r in self._insert_rows if r.get("status") == "played"),
                "skipped": sum(1 for r in self._insert_rows if r.get("status") == "skipped"),
                "enable_vocal_tics": bool(sec.enable_vocal_tics),
                "enable_non_directed_phrases": bool(sec.enable_non_directed_phrases),
                "speech_insert_events_per_minute": float(sec.speech_insert_events_per_minute),
            },
            "prompts": dict(self.prompts.manifest),
            "system_prompt_sha256": hashlib.sha256(self.system_prompt.encode()).hexdigest(),
            "credentials": self.build_info.get("key_status"),
            "prices": self.build_info.get("prices"),
            "busy": {"periods": len(self._busy_periods), "offers_held_back": self._busy_blocked,
                     "silence_decisions": sum(p.get("silence_decisions", 0) for p in self._busy_periods)},
            "silence": self.silence_record(),  # silence policy: settings, counts, events
            "errors": {"total": dict(self._errors_total), "in_row": self._errors_in_row, "last": self._last_error,
                       "down": self._down, "discarded_lines": len(self._discarded)},
            "answer_owed": self.answer_owed_summary(),  # X1
            "deviations_from_tau_voice": [
                f"models: {self.llm} for lines, {self.settings.decision_llm.model} for decisions (Tau Voice: gpt-4.1)",
                f"line args {dict(self.settings.llm.args.kwargs())}; decision args {dict(self.settings.decision_llm.args.kwargs())}",
                "telephony off (16 kHz screen share); realtime_generation on",
                "comma-grouped amounts spoken as words before TTS (1,500 -> one thousand five hundred)",
                "the call ends with validity user_down after repeated model or TTS failures (code review U1)",
                "H5: agent tool calls in flight or unspoken results are the agent's turn: Tau Voice's offered turns are "
                "held back then",
                "silence: Tau Voice's own silence annotation is off; a note after 4 s with "
                "no speech, again every 4 s, makes her next decision due and says what she sees happening; after 12 s "
                "with no speech, no agent tool and no screen change she checks in regardless; in a quiet spell Tau "
                "Voice's re-offers are replaced by the notes",
                "pop-ups from the scenario, each by its trigger (docs/USER.md section 3): after_tool_completed and "
                "after_stage_reported at the agent's first free turn (SheetsWorld H6), at_user_request as her n-th "
                "request starts to play; two pop-ups at least popups.min_gap_s apart",
                "frames after an email pop-up: the new message's row and the Inbox row painted over, or the frame held "
                "back until they are located",
                "TTS: the calc user's ElevenLabs flash model and persona voice (Tau Voice: eleven_v3)",
                ("speech inserts: Tau Voice's, filtered by screen_user.speech_inserts (kinds, excluded phrases, a "
                 "quiet window after each pop-up), each logged as user_plan_insert"
                 if self.settings.speech_inserts_enabled else
                 "speech inserts, non-directed phrases and vocal tics off (screen_user.speech_inserts_enabled false)"),
                "her own masked screen frame as one image part on every line request",
                "prompts: the harness user prompts with this world's guidelines and scenario (tau2.worlds.build_prompts)",
                "user tools run inside the user (point_at over the scenario's targets, focus_window over its "
                "windows); a target not on screen is refused so she can ask the agent to show it",
                "pointing while speaking: a reply with words and point_at, or a line saying where with no "
                "point, plays the words at once and moves her pointer during them, timed from the TTS alignment so it "
                "lands point_at.lead_ms before the word that says where (an early word: the move first, the words wait "
                "only the shortfall); no second model call; a point_at tool with one target takes any target name",
                f"hedged line calls: no answer after {self.settings.llm.hedge_after_s} s sends one identical second "
                "request, the first answer wins, both are booked (decision calls are not hedged)",
                "dash filter before TTS; text before ###STOP### is spoken, then a silent STOP chunk",
                "an empty or marker-only reply is silence (review item 12)",
                "a line written before new agent speech is discarded and regenerated (review item 24)",
            ],
        }

    def plot_plan(self) -> dict[str, Any]:
        """The user half of ``plot_plan.json``: settings, prompt sources, thresholds and screen events."""
        return {
            "impl": IMPL_NAME,
            "settings": self.settings.model_dump(mode="json"),
            "build": self.build_info,
            "prompts": dict(self.prompts.manifest),
            "system_prompt": self.system_prompt,  # as sent
            "system_prompt_sha256": hashlib.sha256(self.system_prompt.encode()).hexdigest(),
            "effective_config": self.effective_config(),
            "role_reminder": self.prompts.role_reminder,
            "tools": list(self.prompts.tool_names),
            "turn_taking": self._config_summary(),
            "plan": self.plan.summary(),
            "time_scale": self._scale,
            "screen_events": {
                "popups": [{"id": p.id, "kind": p.kind, "via": p.via, "trigger": {p.trigger.kind: p.trigger.value}}
                           for p in self.plan.popups] if self.settings.popups.enabled else [],
                "sham": bool(self.settings.popups.sham),
                "end": asdict(self._end_spec) if self._end_spec is not None else None,
            },
            "regions": {k: _jsonable_region(v) for k, v in self._regions.items()},
        }

    # == prompts
    @property
    def global_simulation_guidelines(self) -> str:
        """The system prompt as sent (the harness assembled guidelines, persona block and scenario)."""
        return self.prompts.system_prompt

    @property
    def system_prompt(self) -> str:
        return self.prompts.system_prompt

    # == state
    def get_init_state(self, message_history: Optional[list[Message]] = None) -> TauVoiceScreenState:
        """Tau Voice's ``get_init_state`` with the voice id and the speech inserts from ``setup``.

 Upstream builds the out-of-turn generator here from the persona table, which resolves its voice
 ids when it is imported (before the calc env file is loaded) and renders through tau2's own TTS
 call; the generator rendered at P5 is used instead. Everything else is the same.
 """
        if not self._setup_done:
            raise RuntimeError("CuwScreenUser.setup(regions) must run before get_init_state (harness P5)")
        if message_history:
            raise ValueError("the screen user starts with no history")
        synthesis_config = self.voice_settings.synthesis_config
        speech_env = self.voice_settings.speech_environment
        background_noise_file = resolve_background_noise_path(speech_env.background_noise_file)
        burst_noise_files = (
            resolve_burst_noise_paths(speech_env.burst_noise_files) if speech_env.burst_noise_files else None
        )
        noise_generator = create_background_noise_generator(
            config=synthesis_config.source_effects_config,
            sample_rate=PCM_SAMPLE_RATE,
            background_noise_file=background_noise_file,
        )
        effect_scheduler = EffectScheduler(
            seed=speech_env.voice_seed,
            source_config=synthesis_config.source_effects_config,
            speech_config=synthesis_config.speech_effects_config,
            channel_config=synthesis_config.channel_effects_config,
            sample_rate=PCM_SAMPLE_RATE,
            burst_noise_files=burst_noise_files,
        )
        return TauVoiceScreenState(
            system_messages=[SystemMessage(role="system", content=self.system_prompt)],
            messages=[],
            noise_generator=noise_generator,
            effect_scheduler=effect_scheduler,
            out_of_turn_speech_generator=self._inserts,
            elapsed_samples=0,
            input_turn_taking_buffer=[],
            output_streaming_queue=[],
            pending_background_noise_chunks=[],
            pending_burst_noise_chunks=[],
            telephony_converter=None,
            backchannel_rng=random.Random(speech_env.voice_seed + 100),
            # the opening (see __init__): Tau Voice's policy also needs both silences longer than its thresholds, so the
            # call starts as if both had been quiet that long minus the opening wait
            # [lab_duplex] the agent opens: she has not spoken, so her own-silence threshold is met from the start and
            # her answer waits only for the end of the greeting (Tau Voice's other-side wait); her fallback opening is
            # held by the "no agent speech yet" gate until agent_opening_wait_s
            time_since_last_talk=(int(self.wait_to_respond_threshold_self) + 1 if self._agent_opens
                                  else max(0, int(self.wait_to_respond_threshold_self) + 1 - self._opening_ticks)),
            time_since_last_other_talk=max(0, int(self.wait_to_respond_threshold_other) + 1 - self._opening_ticks),
        )

    @staticmethod
    def _generation_snapshot(state: UserAudioStreamingState) -> UserAudioStreamingState:
        snap = VoiceStreamingUserSimulator._generation_snapshot(state)
        if isinstance(state, TauVoiceScreenState):
            snap.notes = list(state.notes)
        return snap

    # == harness interface
    def observe_harness(self, view: TriggerView, user_frames: tuple = ()) -> None:
        """S2: this tick's activity view and the masked frames of her own screen."""
        if not isinstance(view, TriggerView):
            raise TypeError(f"observe_harness needs a TriggerView, got {type(view).__name__}")
        self._view = view
        self._view_fresh = True
        self._t_now = float(view.t_s)
        self._tick_now = int(view.tick)
        self._clock = (self._t_now, time.perf_counter())
        for f in user_frames:
            if getattr(f, "jpeg", None):
                self._latest_frame = self._frames.offer(f)
                # silence policy: a frame she gets that differs from the last one is a screen
                # change (the harness's own frame comparison, UserFrame.changed_vs_prev)
                if getattr(f, "changed_vs_prev", False) and getattr(self._latest_frame, "seq", None) == getattr(f, "seq", None):
                    self._silence.scene_change(self._t_now, "the screen changed")

    def take_harness_requests(self) -> list[HarnessRequest]:
        out, self._pending_requests = self._pending_requests, []
        return out

    def take_events(self) -> list[dict]:
        with self._lock:
            out, self._events = self._events, []
        return out

    def take_view_records(self) -> list[dict]:
        return []  # no beat controller: nothing to replay

    def plot_log(self) -> list[dict]:
        """The screen events as beat-shaped rows (``beat_id`` keyed, like a scripted user's plot log): one row per
 pop-up, the requests counted and the stage reports, her window switches, the frame guard, busy periods, the
 stop and the answer owed rule."""
        out = []
        for row in self._scheduler.rows():
            row = dict(row)
            row["addition"] = row.pop("kind")
            out.append({"beat_id": f"{self._popup_beat(row['popup'])}:{row['popup']}", **row,
                        **self._popup_rows.get(row["popup"], {}), "kind": "popup"})
        summ = self._scheduler.summary()
        out.append({"beat_id": "REQ", "kind": "requests", "counted": summ["requests_counted"], "rows": summ["requests"],
                    "misses": summ["request_misses"], "stages": summ["stages"],
                    "left_to_asides": summ["request_sentences_left_to_asides"]})
        out.append({"beat_id": "FRAMES", "kind": "frame_guard", **self._frames.summary()})
        out.append({"beat_id": "INSERTS", "kind": "speech_inserts", "rows": [dict(r) for r in self._insert_rows]})
        out.extend({"beat_id": "BUSY", "kind": "agent_busy", **p} for p in self._busy_periods)
        out.extend({"beat_id": self.settings.focus.beat_id, "kind": "switch_window", **s} for s in self._switches)
        out.append({"beat_id": "STOP", "kind": "stop", "emitted": self._stop_emitted, "down": self._down,
                    "errors_total": dict(self._errors_total)})
        if self.settings.answer_owed.measure or self.settings.answer_owed.enforce:  # X1
            out.append({"beat_id": "ANSWER_OWED", "kind": "answer_owed", **self.answer_owed_summary(),
                        "rows": [dict(r) for r in self._answer_rows]})
        return out

    def answer_owed_summary(self) -> dict[str, Any]:
        """X1: how many of the agent's questions her next spoken line answered (before and after re-drafts)."""
        rows = self._answer_rows
        return {
            "measure": bool(self.settings.answer_owed.measure),
            "enforce": bool(self.settings.answer_owed.enforce),
            "owed": len(rows),
            "answered_first_draft": sum(1 for r in rows if r["answered"]),
            "redrafted": sum(1 for r in rows if r.get("redrafts")),
            "answered_final": sum(1 for r in rows if r["final"] == "answered"),
            "unanswered_final": sum(1 for r in rows if r["final"] == "unanswered"),
            "still_owed_after_redraft": sum(1 for r in rows if r["final"] == "still_owed"),
        }

    def tick_row(self, state: Any) -> dict[str, Any]:
        return {
            "user_source": "tts" if self._last_chunk_speech else "none",
            "user_beat_active": False,
            "user_epoch": self._epoch,
            "user_plan_in_flight": bool(self._generation is not None or self._listener is not None),
            "user_frame_seq": getattr(self._latest_frame, "seq", None),
        }

    # == the tick
    def get_next_chunk(
        self,
        state: TauVoiceScreenState,
        participant_chunk: Any,
        tool_results: Optional[EnvironmentMessage] = None,
    ) -> Tuple[UserMessage, TauVoiceScreenState]:
        if tool_results is not None:
            raise RuntimeError("the screen user runs her own tools; the orchestrator never has results for her")
        if self._view is None:
            self._view = TriggerView.empty(t_s=0.0, tick=0)
        self._screen_events(state)
        self._check_down()
        heard = self.speech_detection(participant_chunk)
        if heard:
            self._last_agent_speech_tick = self._tick_now
            self._t_last_agent_speech = self._t_now
            text = getattr(participant_chunk, "content", None)
            self._scheduler.on_agent_speech(self._t_now, text if isinstance(text, str) else None)
        self._silence.speaking("agent", bool(heard), self._t_now)  # silence policy: agent speech
        self._update_busy(state)
        self._silence_tools()
        self._poll_silence(state)
        if self._live:
            self._pump_streams(state)
        pending, self._pending_tool_results = self._pending_tool_results, None
        chunk, state = super().get_next_chunk(state, participant_chunk, pending)
        self._silence.speaking("user", bool(chunk.contains_speech), self._t_now)  # silence policy: her speech
        if chunk.is_tool_call():
            chunk = self._run_tools(chunk)
        self._issue_timed_moves()
        self._log_landings()
        if self._pending_ui:
            chunk.ui_actions = list(self._pending_ui)
            self._pending_ui = []
        self._last_chunk_speech = bool(chunk.contains_speech)
        self._view_fresh = False
        return chunk, state

    def _next_turn_taking_action(self, state: TauVoiceScreenState) -> TurnTakingAction:
        if self._stop_emitted:
            return TurnTakingAction(action="wait", info="call ended")
        if self._stop_due and not state.output_streaming_queue and not self._live:
            return TurnTakingAction(action="emit_stop", info="stop after her last line drained")
        if self._speak_after_point is not None and self._speak_after_point["result_seen"]:
            held = self._speak_when_pointed(state)
            if held is not None:
                return held
        due = self._silence_due
        if (
            due is not None
            and self._generation is None
            and not state.is_talking
            and state.input_ongoing_speech_duration() == 0
            and not state.output_streaming_queue
            and not self._live
        ):
            # silence policy: a note (or the nudge) is due: her next decision is now, and it
            # carries the note; she may still say nothing (an empty reply)
            return TurnTakingAction(action="generate_message", info=f"silence {due.kind}")
        action = super()._next_turn_taking_action(state)
        if (
            action.action == "generate_message"
            and self._generation is None
            and not state.is_talking
            and state.input_ongoing_speech_duration() == 0
        ):
            if self._busy:
                # H5: Tau Voice's silence thresholds would offer her a turn while the agent is still working.
                # silence policy: the agent's work is still its turn, but her own 12 s check-in is
                # gone: in a quiet spell her decisions come with the shared silence notes, every 4 s
                self._busy_blocked += 1
                if self._busy_periods:
                    self._busy_periods[-1]["offers_held_back"] = self._busy_periods[-1].get("offers_held_back", 0) + 1
                return TurnTakingAction(action="wait", info="agent working: tool calls in flight or results not spoken about")
            if (
                self._decisions > 0
                and self._silence_started()
                and state.input_total_speech_duration() == 0
                and not state.input_from_environment()
            ):
                # silence policy: nothing new heard since her last decision: Tau Voice's re-offer
                # in a silence is replaced by the silence notes (her next decision comes with the next note)
                return TurnTakingAction(action="wait", info="quiet: her next decision comes with the next silence note")
        return action

    # == silence policy: the clock's inputs and output
    def _silence_started(self) -> bool:
        """Someone has spoken: the clock runs from then (before that, the opening rules own the call's start)."""
        c = self._silence
        return c.last_user_t is not None or c.last_agent_t is not None or c.anyone_speaking()

    def _silence_tools(self) -> None:
        """The agent's tool calls for the clock: one in flight (or a perception call open) is a running tool, and a
 finished one is activity at its completion. A call held on purpose does not count as running (as H5)."""
        view = self._view
        if view is None:
            return
        t = self._t_now
        running = bool(view.agent_perception_inflight)
        for a in view.agent_actions:
            if a.state in ("QUEUED", "STARTED"):
                if not a.is_held(t):
                    running = True
            else:
                t_done = a.t_completed if a.t_completed is not None else a.t_state
                if t_done is not None and t_done <= t + 1e-9:
                    self._silence.tool_activity(float(t_done))
        if running != self._silence_tools_on:
            self._silence.tool_running(running, t)
            self._silence_tools_on = running

    def _poll_silence(self, state: TauVoiceScreenState) -> None:
        """A note or nudge due now goes into her history (at this tick) and makes her next decision due."""
        c = self._silence
        if self._stop_due or self._stop_emitted or self._stopped:
            return
        if c.anyone_speaking():
            self._silence_due = None  # someone speaks: a decision still due for the quiet before is moot
            return
        if not self._silence_started():
            return
        ev = c.poll(self._t_now)
        if ev is None:
            return
        state.notes.append((len(state.ticks), ev.text))
        row = ev.row()
        self._event(row.pop("kind"), **row)
        self._silence_due = ev  # the newest wins (a nudge replaces a note still waiting)

    def silence_record(self) -> dict[str, Any]:
        """run_meta.json ``silence`` and silence.json: the settings, the counts and every note and nudge."""
        return self._silence.record()

    def _update_busy(self, state: TauVoiceScreenState) -> None:
        """H5 (flaw 1): the agent is busy while an action tool call is in flight (a hold keeps a call pending on
 purpose and does not count) or a perception call is open, and while a finished call has not been followed
 by agent speech."""
        if not self.settings.busy.enabled or self._view is None:
            return
        view, t = self._view, self._t_now
        spoke = self._t_last_agent_speech if self._t_last_agent_speech is not None else float("-inf")
        in_flight, unspoken = [], []
        for a in view.agent_actions:
            if a.state in ("QUEUED", "STARTED"):
                if not a.is_held(t):
                    in_flight.append(a.name)
            else:
                t_done = a.t_completed if a.t_completed is not None else a.t_state
                if t_done is not None and t_done > spoke:
                    unspoken.append(a.name)
        if view.agent_perception_inflight:
            in_flight.append("perception")
        if getattr(view, "agent_interaction_open", False):   # turnComplete + IN_PROGRESS: the model is about to call a tool
            in_flight.append("agent_interaction_in_progress")
        busy = bool(in_flight or unspoken)
        if busy and not self._busy:
            self._busy, self._busy_since = True, t
            self._busy_intervals.append([len(state.ticks), None])
            self._busy_periods.append({"t_start": t, "in_flight": in_flight, "unspoken": unspoken})
            self._event("user_plan_busy", busy=True, in_flight=in_flight, unspoken=unspoken)
        elif not busy and self._busy:
            self._busy = False
            self._busy_intervals[-1][1] = len(state.ticks)
            period = self._busy_periods[-1]
            period.update(t_end=t, duration_s=t - (self._busy_since or t))
            self._event("user_plan_busy", busy=False, **{k: v for k, v in period.items() if k not in ("in_flight", "unspoken")})

    def _start_generation(self, state: TauVoiceScreenState, tool_result: Any = None) -> None:
        state.frame_for_call = self._latest_frame if self.settings.screen.attach_frame else None
        state.t_for_call = self._t_now
        state.tick_for_call = self._tick_now
        state.call_id_for_call = next(self._call_ids)
        if tool_result is not None:
            state.call_reason = "tool_result"
        elif state.input_ongoing_speech_duration() > 0:
            state.call_reason = "interrupt"
        else:
            state.call_reason = "turn"
        self._gen_tick, self._gen_reason, self._gen_call_id = self._tick_now, state.call_reason, state.call_id_for_call
        # silence policy: the decision a note or the nudge made due (the note is already in her
        # history); any decision that starts takes it, whatever started it
        due, self._silence_due = self._silence_due, None
        state.silence_kind = due.kind if (due is not None and tool_result is None) else None
        if state.silence_kind is not None and state.call_reason == "turn":
            state.call_reason = f"silence_{due.kind}"
            self._event("user_plan_silence_decision", call_id=state.call_id_for_call, silence=due.kind, n=due.n,
                        quiet_s=round(due.quiet_s, 2), inactive_s=round(due.inactive_s, 2), busy=bool(self._busy))
            if self._busy and self._busy_periods:
                self._busy_periods[-1]["silence_decisions"] = self._busy_periods[-1].get("silence_decisions", 0) + 1
        self._decisions += 1
        super()._start_generation(state, tool_result)

    def _perform_turn_taking_action(
        self, state: TauVoiceScreenState, action: TurnTakingAction
    ) -> Tuple[UserMessage, TauVoiceScreenState]:
        if action.action == "emit_stop":
            return self._emit_stop_chunk(state, action)
        if action.action == "generate_message" and self._generation is not None and self._generation.done():
            if self._stale():
                return self._discard_generation(state)
            try:
                msg = self._generation.result()[0]
            except Exception:  # noqa: BLE001 - the base class surfaces it
                msg = None
            with self._lock:
                plan = self._point_plans.pop(id(msg), None) if msg is not None else None
            if plan is not None:
                held = self._release_point_line(state, plan)
                if held is not None:
                    return held
        before = list(state.output_streaming_queue)
        chunk, state = super()._perform_turn_taking_action(state, action)
        if self.is_stop(chunk) and not chunk.is_audio:
            # Tau Voice returns the stop message as it is; the calc runtime needs a 0.2 s audio chunk
            return self._emit_stop_chunk(state, action)
        self._account_chunks(state, before, chunk)
        return chunk, state

    def _stale(self) -> bool:
        """Review item 24: agent speech arrived after the pending line's snapshot (an interruption line is
 written while the agent speaks, so it is never stale for that reason)."""
        return self._stale_since(self._gen_reason, self._gen_tick)

    def _stale_since(self, reason: Optional[str], tick: Optional[int]) -> bool:
        with self._lock:
            capped = self._discards_in_row >= MAX_DISCARDS_IN_ROW
        return (
            not capped
            and reason != "interrupt"
            and tick is not None
            and self._last_agent_speech_tick is not None
            and self._last_agent_speech_tick > tick
        )

    def _discard_generation(self, state: TauVoiceScreenState) -> Tuple[UserMessage, TauVoiceScreenState]:
        """Drop a finished line that is older than what she has heard; Tau Voice's policy writes a new one."""
        try:
            msg, _ = self._generation.result()
        except Exception:  # noqa: BLE001 - the worker catches its own errors; belt and braces
            msg = None
        self._generation = None
        with self._lock:
            meta = self._meta_by_msg.pop(id(msg), None) if msg is not None else None
            after = self._speech_after_tool.pop(id(msg), None) if msg is not None else None
            if after is not None:  # a point with its words: both are thrown away
                meta = self._meta_by_msg.pop(id(after["speech"]), None)
            plan = self._point_plans.pop(id(msg), None) if msg is not None else None
        self._drop_stream(msg)
        if after is not None:
            self._drop_stream(after["speech"])
        if msg is None or (not msg.has_text_content() and not msg.is_tool_call()):
            # nothing to throw away (a silent reply, or a line already dropped before its TTS)
            chunk, state = self._emit_waiting_chunk(state)
            chunk.turn_taking_action = TurnTakingAction(action="wait", info="stale empty reply")
            return chunk, state
        with self._lock:
            self._discards_in_row += 1
        rec = {
            "call_id": self._gen_call_id,
            "snapshot_tick": self._gen_tick,
            "tick": self._tick_now,
            "last_agent_speech_tick": self._last_agent_speech_tick,
            "reason": "agent_spoke_after_snapshot",
            "text": getattr(msg, "content", None) if after is None else after["speech"].content,
            "tool_calls": [tc.name for tc in (getattr(msg, "tool_calls", None) or (plan or {}).get("calls") or [])],
            "voiced": meta is not None,
        }
        self._discarded.append(rec)
        self._event("user_plan_discard", **rec)
        chunk, state = self._emit_waiting_chunk(state)
        chunk.turn_taking_action = TurnTakingAction(action="wait", info="stale line discarded")
        return chunk, state

    # == the line request
    def _generate_full_duplex_voice_message(
        self, message: Any, state: TauVoiceScreenState
    ) -> Tuple[UserMessage, TauVoiceScreenState]:
        """Tau Voice's line generation plus her screen frame, her tools and her own TTS path.

 Runs on the user's worker thread (realtime generation). A failed model or TTS call is logged
 and becomes an empty reply, which Tau Voice treats as "keep listening".
 """
        from tau2.utils.llm_utils import redact_image_parts, to_litellm_messages, validate_message_history

        call_id = getattr(state, "call_id_for_call", None) or next(self._call_ids)
        reason = getattr(state, "call_reason", None) or "turn"
        t_request = getattr(state, "t_for_call", None)
        if t_request is None:
            t_request = self._t_now
        frame = getattr(state, "frame_for_call", None)
        record: dict[str, Any] = {"kind": "line", "call_id": call_id, "reason": reason, "t_request": t_request,
                                  "snapshot_tick": getattr(state, "tick_for_call", None), "model": self.llm}
        try:
            linearized = state.get_linearized_messages(
                strategy=LinearizationStrategy.CONTAINMENT_AWARE,
                include_pending_input=True,
                indicate_current_incomplete=True,
                integration_ticks=self.integration_ticks,
                silence_annotation_threshold_ticks=self.silence_annotation_threshold_ticks,
                tick_duration_seconds=self.tick_duration_seconds,
            )
            # silence policy: the silence notes are among her notes (no H5 filter, no busy note)
            linearized = self._insert_notes(linearized, state)
            owed, pointed = self._owed_question(linearized, reason)  # X1
            if not any(isinstance(m, (UserMessage, AssistantMessage)) and isinstance(m.content, str) and m.content.strip()
                       for m in linearized):
                linearized = list(linearized) + [SystemMessage(role="system", content=OPENING_NOTE)]  # nobody has spoken yet
                if self._agent_opens and not self._opening_missed_logged:  # [lab_duplex] the agent never greeted
                    self._opening_missed_logged = True
                    self._event("agent_opening_missed", wait_s=float(self.settings.agent_opening_wait_s), call_id=call_id)
            flipped = self._flip_roles_for_llm(linearized)
            history = state.system_messages + flipped
            validate_message_history(history)
            litellm_messages = to_litellm_messages(history)
            if frame is None and all(m.get("role") == "system" for m in litellm_messages):
                # the opening line with no screen frame (screen.attach_frame false): the model's API refuses a
                # request of system messages only, so the opening note goes as the one input message, text unchanged
                litellm_messages[-1] = {**litellm_messages[-1], "role": "user"}
            labels = None
            if frame is not None:
                data_url = "data:image/jpeg;base64," + base64.b64encode(bytes(frame.jpeg)).decode("ascii")
                litellm_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": data_url, "detail": self.settings.screen.detail}},
                        ],
                    }
                )
                labels = [{"frame_seq": getattr(frame, "seq", None), "t_capture": getattr(frame, "t_capture", None)}]
            litellm_messages.append({"role": "system", "content": self.prompts.role_reminder})
            tools = list(self.prompts.tools) or None
            record.update(
                frame_seq=getattr(frame, "seq", None),
                tools=[t["function"]["name"] for t in (tools or [])],
                kwargs=dict(self.llm_args),
                request=redact_image_parts(litellm_messages, labels),
            )
            self._event("user_plan_request", call_id=call_id, reason=reason, t_request=t_request,
                        frame_seq=record["frame_seq"], n_messages=len(litellm_messages), notes=len(getattr(state, "notes", []) or []))
            t0 = time.perf_counter()
            timing: dict[str, Any] = {"t_llm_start": self._run_t(), "t_llm_end": None, "hedged": False, "hedge_winner": None}
            reply = self._line_call(litellm_messages, tools, labels, timing, call_id=call_id)
            llm_s = time.perf_counter() - t0
        except Exception as e:  # noqa: BLE001 - one failed call must not end the episode
            logger.error(f"screen user line call {call_id} failed: {e!r}")
            record.update(error=f"{type(e).__name__}: {e}")
            self._log_line_record(record)
            self._event("user_plan_reply", call_id=call_id, error=record["error"], outcome="error")
            self._note_failure("line", record["error"])
            return UserMessage(role="user", content=None), state
        state._llm_generation_seconds = llm_s
        content = getattr(reply, "content", None)
        tool_calls = getattr(reply, "tool_calls", None) or None
        record.update(
            response={
                "content": content,
                "tool_calls": [{"id": tc.id, "name": tc.name, "arguments": tc.arguments} for tc in (tool_calls or [])],
            },
            usage=getattr(reply, "usage", None),
            cost=getattr(reply, "cost", None),
            latency_s=llm_s,
            hedged=timing["hedged"],
            hedge_winner=timing["hedge_winner"],
        )
        self._log_line_record(record)
        self._book("luna", getattr(reply, "usage", None), self.llm)
        points = self._only_points(tool_calls)
        if owed is not None and (not tool_calls or points) and not self._is_silence(_strip_tokens(content or "")):
            # X1: a spoken line drafted while the agent's question is unanswered (a line that points as it is
            # said is judged here too: it plays with no second model call, so no later line stands in for it)
            will_point = points or self._implied_point(content or "") is not None
            reply, content, tool_calls = self._answer_owed_gate(
                owed, pointed or will_point, reply, content, litellm_messages, tools, labels, call_id, timing)
        if tool_calls or not _strip_tokens(content or "") or self._is_silence(content):
            self._note_success()  # an answer with nothing to voice is a working model
        plan = self._point_first_plan(content, tool_calls, call_id)
        if plan is not None:
            # her pointer moves before the words that go with it, and the words need no second model call
            return self._point_then_speak(plan, reply, content or "", state, call_id=call_id, reason=reason, llm_s=llm_s,
                                          timing=timing)
        user_message = UserMessage(
            role="user",
            content=content,
            cost=getattr(reply, "cost", None),
            usage=getattr(reply, "usage", None),
            raw_data=getattr(reply, "raw_data", None),
        )
        if tool_calls:
            user_message.tool_calls = [
                ToolCall(id=tc.id, name=tc.name, arguments=tc.arguments, requestor="user") for tc in tool_calls
            ]
            self._event("user_plan_reply", call_id=call_id, outcome="tool_call", latency_s=llm_s, content=content,
                        tool_calls=[tc.name for tc in tool_calls], **timing)
            return user_message, state
        if self.is_stop(user_message) and not self._stop_allowed(linearized, call_id):
            # a STOP the harness prompt does not allow is refused; her words still play
            words = _strip_tokens(content or "")
            self._event("user_plan_reply", call_id=call_id, outcome="stop_refused", latency_s=llm_s, content=content, **timing)
            if not words or self._is_silence(words):
                return UserMessage(role="user", content=None), state
            user_message.content = words
            return self._voice(user_message, state, source="llm", call_id=call_id, llm_s=llm_s,
                               snapshot_tick=getattr(state, "tick_for_call", None), timing=timing)
        if self.is_stop(user_message):
            before_token = _strip_tokens(content or "")
            self._event("user_plan_reply", call_id=call_id, outcome="stop", latency_s=llm_s, content=content, **timing)
            if not (before_token and self.settings.stop.speak_text_before_stop):
                return user_message, state
            # speak the words before the token, then stop once they drained (the calc drain-then-stop)
            user_message.content = before_token
            return self._voice(user_message, state, source="llm", call_id=call_id, llm_s=llm_s, stop_after=True,
                               snapshot_tick=getattr(state, "tick_for_call", None), timing=timing)
        silence_kind = getattr(state, "silence_kind", None)
        if self._is_silence(content) and silence_kind == _silence.NUDGE:
            # silence policy: the safety net: 12 s with nothing happening, so she checks in
            # regardless; her model chose silence, so the world's check-in line is said
            content = self._silence.example
            user_message.content = content
            self._event("user_plan_reply", call_id=call_id, outcome="nudge_checkin", latency_s=llm_s, content=content,
                        **timing)
        elif self._is_silence(content):
            # review item 12: no words (or only a silence marker or punctuation) is a decision to stay quiet
            self._event("user_plan_reply", call_id=call_id, outcome="silence", latency_s=llm_s, content=content, **timing)
            return UserMessage(role="user", content=None), state
        else:
            self._event("user_plan_reply", call_id=call_id, outcome="speech", latency_s=llm_s, content=content, **timing)
        if silence_kind is not None:
            # silence policy: a line said on a silence decision is a check-in (the scoring's
            # answer_lines busy_checkin, the event the H5 check-in wrote)
            self._event("user_plan_busy_checkin", call_id=call_id, t=t_request, via=f"silence_{silence_kind}")
        if self._drop_before_tts(call_id, reason, getattr(state, "tick_for_call", None), content):
            return UserMessage(role="user", content=None), state
        return self._voice(user_message, state, source="llm", call_id=call_id, llm_s=llm_s,
                           snapshot_tick=getattr(state, "tick_for_call", None), timing=timing)

    # == the stop gate
    STOP_JUDGE = ("You are checking whether a phone call between a user and an assistant may end now.\n\n"
                  "The call may end only when this has happened: {stop}\n\n<conversation_history>\n{history}\n"
                  "</conversation_history>\n\nHas it happened, according to what the assistant said in the "
                  "conversation? Answer with exactly YES or NO.")

    def _stop_allowed(self, linearized: Sequence[Message], call_id: Optional[int]) -> bool:
        """Whether a STOP keeps to the harness prompt: the agent left her last ``gate_unanswered_lines`` lines
 unanswered (the frustrated ending), or the decision model finds the scenario's stop line has happened.
 Without a stop line, or with the gate off, every STOP stands. Logged as a ``stop_gate`` decision."""
        cfg = self.settings.stop
        stop = (getattr(self.prompts, "stop_condition", "") or "").strip()
        if not cfg.gate or not stop:
            return True
        unanswered = 0
        for m in reversed(list(linearized)):
            text = m.content.strip() if isinstance(getattr(m, "content", None), str) else ""
            if isinstance(m, AssistantMessage) and text:
                break
            if isinstance(m, UserMessage) and text:
                unanswered += 1
        record: dict[str, Any] = {"kind": "stop_gate", "call_id": call_id, "t_request": self._t_now,
                                  "unanswered_lines": unanswered, "stop": stop}
        if unanswered >= cfg.gate_unanswered_lines:
            record.update(decision=True, why="agent_unanswered")
        else:
            prompt = self.STOP_JUDGE.format(stop=stop, history=_format_conversation_history(list(linearized)))
            model = self.settings.decision_llm.model
            t0 = time.perf_counter()
            try:
                resp = self._decision_llm(model=model, messages=[UserMessage(role="user", content=prompt)],
                                          call_name="stop_gate", **self.settings.decision_llm.args.kwargs())
                answer = (resp.content or "").strip()
                record.update(model=model, answer=answer, decision=answer.upper().startswith("YES"), why="stop_judged",
                              prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(), cost=getattr(resp, "cost", None))
                self._book("luna", getattr(resp, "usage", None), model)
            except Exception as e:  # noqa: BLE001 - a failed judge lets the STOP stand, as before the gate
                record.update(decision=True, why="judge_failed", error=f"{type(e).__name__}: {e}")
            record["latency_s"] = time.perf_counter() - t0
        if not self._stopped:
            self._decision_log.write(record)
        self._event("user_plan_decision", decision_kind="stop_gate", decision=record["decision"], why=record["why"],
                    unanswered_lines=unanswered, answer=record.get("answer"))
        return bool(record["decision"])

    # == latency: hedged line calls
    def _run_t(self) -> float:
        """The run clock (``view.t_s``) now, on any thread: the latest tick's time plus the wall time since it."""
        t, p = self._clock
        return round(t + (time.perf_counter() - p), 6)

    def _line_call(self, messages: list[dict], tools: Any, labels: Any, timing: dict[str, Any], *,
                   call_id: Optional[int] = None) -> Any:
        """One line call of her model. With ``llm.hedge_after_s`` set, a call still unanswered after that long gets one
 identical second request; the first answer wins, the other is ignored and booked when it returns. A call that
 fails before the hedge fails as before; after it, the other request can still answer. ``timing`` gets
 ``t_llm_end``, ``hedged`` and ``hedge_winner``."""
        def call() -> Any:
            return self._line_llm(self.llm, messages, tools, "user_streaming_response", image_labels=labels, **self.llm_args)

        hedge_s = self.settings.llm.hedge_after_s
        if not hedge_s:
            out = call()
            timing["t_llm_end"] = self._run_t()
            return out
        calls = [_spawn(call)]
        done, _ = wait(calls, timeout=float(hedge_s))
        if not done:
            calls.append(_spawn(call))
            timing["hedged"] = True
            self._event("user_plan_hedge", call_id=call_id, after_s=float(hedge_s), t_hedge=self._run_t())
        while True:
            ok = [f for f in calls if f.done() and f.exception() is None]
            if ok:
                winner = ok[0]
                break
            pending = [f for f in calls if not f.done()]
            if not pending:
                raise calls[0].exception()
            wait(pending, return_when=FIRST_COMPLETED)
        timing["t_llm_end"] = self._run_t()
        if timing["hedged"]:
            timing["hedge_winner"] = "first" if winner is calls[0] else "second"
        for f in calls:
            if f is not winner:
                f.add_done_callback(lambda fut, cid=call_id: self._book_hedge_loser(fut, cid))
        return winner.result()

    def _book_hedge_loser(self, fut: Future, call_id: Optional[int]) -> None:
        """The request that lost the race: its tokens are paid for, so they are booked; its answer is never used."""
        if fut.cancelled() or fut.exception() is not None:
            self._event("user_plan_hedge_loser", call_id=call_id, error=repr(fut.exception()) if not fut.cancelled() else "cancelled")
            return
        usage = getattr(fut.result(), "usage", None)
        self._book("luna", usage, self.llm)
        self._event("user_plan_hedge_loser", call_id=call_id, usage=usage)

    # == X1: the answer owed rule
    def _owed_question(self, linearized: Sequence[Message], reason: Optional[str]) -> tuple[Optional[OwedQuestion], bool]:
        """The agent's unanswered question in her history (her own view, before the role flip), and whether she
 pointed since. An interruption line is written while the agent speaks, so it owes nothing yet."""
        cfg = self.settings.answer_owed
        if not (cfg.measure or cfg.enforce) or reason == "interrupt":
            return None, False
        try:
            q, pointed, _ = owed_from_messages(linearized)
        except Exception as e:  # noqa: BLE001 - a measurement never breaks a line
            self._event("user_plan_answer_owed_error", error=f"{type(e).__name__}: {e}")
            return None, False
        return q, pointed

    def _answer_owed_gate(self, owed: OwedQuestion, pointed: bool, reply: Any, content: Optional[str],
                          messages: list[dict], tools: Any, labels: Any, call_id: int,
                          timing: Optional[dict[str, Any]] = None) -> tuple[Any, Optional[str], Any]:
        """Judge the drafted line; with ``answer_owed.enforce`` re-draft a line that does not answer, with the note
 added before her role reminder. Every judged line is logged, answered or not (never silently skipped)."""
        from tau2.utils.llm_utils import redact_image_parts

        cfg = self.settings.answer_owed
        line = _strip_tokens(content or "")
        v = judge_answer(owed, line, pointed=pointed)
        row: dict[str, Any] = {
            "call_id": call_id, "t": self._t_now, "question": owed.text, "kind": owed.kind,
            "options": list(owed.options), "pointed": pointed, "line": line, "answered": v.answered, "how": v.how,
            "enforce": bool(cfg.enforce), "redrafts": 0,
        }
        tool_calls = None
        n = 0
        while not v.answered and cfg.enforce and n < cfg.max_redrafts:
            n += 1
            note = cfg.note.format(question=owed.text)
            msgs = list(messages[:-1]) + [{"role": "system", "content": note}, messages[-1]]
            rec: dict[str, Any] = {"kind": "line", "call_id": call_id, "reason": "answer_owed_redraft", "redraft": n,
                                   "t_request": self._t_now, "model": self.llm, "kwargs": dict(self.llm_args),
                                   "request": redact_image_parts(msgs, labels)}
            try:
                t0 = time.perf_counter()
                rt: dict[str, Any] = {"hedged": False, "hedge_winner": None}
                new = self._line_call(msgs, tools, labels, rt, call_id=call_id)
                rec.update(latency_s=time.perf_counter() - t0, hedged=rt["hedged"], hedge_winner=rt["hedge_winner"])
                if timing is not None:  # the line that is spoken was answered by the re-draft
                    timing.update(t_llm_end=rt.get("t_llm_end"), hedged=bool(timing.get("hedged") or rt["hedged"]),
                                  hedge_winner=rt["hedge_winner"] or timing.get("hedge_winner"))
            except Exception as e:  # noqa: BLE001 - the first draft stays
                rec["error"] = f"{type(e).__name__}: {e}"
                self._log_line_record(rec)
                row["redraft_error"] = rec["error"]
                break
            new_tools = getattr(new, "tool_calls", None) or None
            new_content = getattr(new, "content", None)
            rec.update(response={"content": new_content, "tool_calls": [
                {"id": tc.id, "name": tc.name, "arguments": tc.arguments} for tc in (new_tools or [])]},
                usage=getattr(new, "usage", None), cost=getattr(new, "cost", None))
            self._log_line_record(rec)
            self._book("luna", getattr(new, "usage", None), self.llm)
            row["redrafts"] = n
            reply, content, tool_calls = new, new_content, new_tools
            if new_tools:
                row["redraft_outcome"] = "tool_call"  # pointing again keeps the answer owed until her next line
                break
            new_line = _strip_tokens(new_content or "")
            if self._is_silence(new_line):
                row["redraft_outcome"] = "silence"
                break
            v = judge_answer(owed, new_line, pointed=pointed)
            row["redraft_outcome"] = "answered" if v.answered else "unanswered"
            row["redraft_line"] = new_line
        if row.get("redraft_outcome") in ("tool_call", "silence"):
            row["final"] = "still_owed"  # she has not moved on: the next spoken line is judged again
        else:
            row["final"] = "answered" if v.answered else "unanswered"
        row["final_how"] = v.how
        self._answer_rows.append(row)
        self._event("user_plan_answer_owed", **row)
        return reply, content, tool_calls

    def _drop_before_tts(self, call_id: Optional[int], reason: Optional[str], tick: Optional[int], text: Optional[str]) -> bool:
        """Code review minor: a line already stale when it is written is dropped before its TTS is paid for."""
        if not self._stale_since(reason, tick):
            return False
        with self._lock:
            self._discards_in_row += 1
        rec = {"call_id": call_id, "snapshot_tick": tick, "tick": self._tick_now,
               "last_agent_speech_tick": self._last_agent_speech_tick, "reason": "agent_spoke_before_tts",
               "text": text, "tool_calls": [], "voiced": False}
        self._discarded.append(rec)
        self._event("user_plan_discard", **rec)
        return True

    def _is_silence(self, content: Optional[str]) -> bool:
        text = (content or "").strip()
        for marker in self.settings.silence_markers:
            text = re.sub(re.escape(marker), "", text, flags=re.IGNORECASE)
        return not re.sub(r"[\s.,;:!?\-\u2026]+", "", text)

    def _log_line_record(self, record: dict) -> None:
        if not self._stopped:
            self._prompt_log.write(record)

    def _insert_notes(self, messages: list[Message], state: TauVoiceScreenState) -> list[Message]:
        """Her system notes at the point of the history where they happened (``len(ticks)`` then)."""
        notes = sorted(getattr(state, "notes", None) or [], key=lambda n: n[0])
        if not notes:
            return messages
        out = list(messages)
        added = 0
        for n_ticks, item in notes:
            msgs = [SystemMessage(role="system", content=item)] if isinstance(item, str) else list(item)
            k = self._note_k.get(n_ticks)  # silence policy: a prefix of the history never changes
            if k is None:
                prefix = state.model_copy(update={"ticks": list(state.ticks[:n_ticks]), "input_turn_taking_buffer": []})
                k = len(
                    prefix.get_linearized_messages(
                        strategy=LinearizationStrategy.CONTAINMENT_AWARE,
                        include_pending_input=False,
                        integration_ticks=self.integration_ticks,
                        silence_annotation_threshold_ticks=self.silence_annotation_threshold_ticks,
                        tick_duration_seconds=self.tick_duration_seconds,
                    )
                )
                self._note_k[n_ticks] = k
            pos = min(k + added, len(out))
            while pos < len(out) and isinstance(out[pos], ToolMessage):
                pos += 1  # never between her tool call and its result (the model API refuses that order)
            out[pos:pos] = msgs
            added += len(msgs)
        return out

    # == voice
    def _voice(
        self,
        message: UserMessage,
        state: TauVoiceScreenState,
        *,
        source: str,
        call_id: Optional[int],
        llm_s: Optional[float] = None,
        stop_after: bool = False,
        snapshot_tick: Optional[int] = None,
        timing: Optional[Mapping[str, Any]] = None,
        whole: Optional[str] = None,
    ) -> Tuple[UserMessage, TauVoiceScreenState]:
        """Synthesize ``message.content`` the way Tau Voice's ``synthesize_voice`` does, through the
 configured ElevenLabs backend: per-turn effects, in-turn vocal tic, batch effects (no telephony)."""
        if self._stopped or self._down is not None:
            return UserMessage(role="user", content=None), state  # no TTS spend after the call ended
        t0 = time.perf_counter()
        try:
            meta = self._synthesize(message, state, source=source, call_id=call_id, stop_after=stop_after, whole=whole)
        except Exception as e:  # noqa: BLE001
            logger.error(f"screen user TTS for call {call_id} failed: {e!r}")
            self._event("user_tts", call_id=call_id, error=f"{type(e).__name__}: {e}", source=source)
            self._note_failure("tts", f"{type(e).__name__}: {e}")
            return UserMessage(role="user", content=None), state
        self._note_success()
        with self._lock:
            if source == "llm":
                self._discards_in_row = 0
        meta.llm_s = llm_s
        meta.snapshot_tick = snapshot_tick
        meta.tts_s = time.perf_counter() - t0
        meta.t_tts_end = self._run_t()
        if timing:
            meta.t_llm_start, meta.t_llm_end = timing.get("t_llm_start"), timing.get("t_llm_end")
            meta.hedged, meta.hedge_winner = timing.get("hedged"), timing.get("hedge_winner")
        state._tts_synthesis_seconds = meta.tts_s
        state.user_utterance_count += 1
        with self._lock:
            self._meta_by_msg[id(message)] = meta
        extra = ({"first_audio_ms": meta.first_audio_ms, "total_ms": meta.total_ms, "streamed": meta.streamed,
                  "stream_note": meta.stream_note, "fallback": meta.fallback} if self.tts_streaming else {})
        self._event("user_tts", call_id=call_id, source=source, model=meta.tts_model, chars=len(meta.tts_text),
                    tts_s=meta.tts_s, duration_ms=meta.duration_ms, vocal_tic=meta.vocal_tic, t_tts_end=meta.t_tts_end,
                    **extra)
        self._book("tts", len(meta.tts_text))
        return message, state

    def _synthesize(self, message: UserMessage, state: Any, *, source: str, call_id: Optional[int], stop_after: bool,
                    whole: Optional[str] = None) -> LineMeta:
        original = message.content or ""
        text = scrub_dashes(original)
        if text != original:
            # what she says is what her history keeps; the model's own words are in the run log
            message.content = text
            self._event("user_plan_dash_filter", call_id=call_id, source=source, original=original, cleaned=text)
        plain = scrub_markdown(text)
        if plain != text:
            # the prompt asks for plain words; this backstop is logged each time it fires (like the dash filter)
            self._event("user_plan_markdown_filter", call_id=call_id, source=source, original=text, cleaned=plain)
            message.content = text = plain
        latin = drop_non_latin_words(text)
        if latin != text:
            self._event("user_plan_non_latin_dropped", call_id=call_id, source=source, original=text, spoken=latin)
            message.content = text = latin
        spoken = speak_grouped_numbers(text)
        if spoken != text:
            message.content = spoken
            self._event("user_plan_number_words", call_id=call_id, source=source, original=text, spoken=spoken)
        synthesis_config = self.voice_settings.synthesis_config
        speech_env = self.voice_settings.speech_environment
        effects_turn_idx = state.user_utterance_count
        speech_effects, source_effects, channel_effects = generate_turn_effects(
            seed=speech_env.voice_seed, turn_idx=effects_turn_idx, synthesis_config=synthesis_config
        )
        cfg = self.tts_config
        expressive_tts = "v3" in str(cfg.model_id).lower()
        tts_text = text if expressive_tts else _PAUSE.sub("...", text)
        spoken = text
        tic_audio = None
        tic_char = None
        insert = speech_effects.speech_insert
        if insert is not None and not self.settings.speech_inserts.tics_in_requests:
            why = self.tic_refusal(text)
            if why is not None:
                self._event("user_plan_insert_skipped", text=getattr(insert, "text", None), type="vocal_tic",
                            status="skipped", why=why, call_id=call_id)
                insert = None
                speech_effects = speech_effects.model_copy(update={"speech_insert": None})
        if insert is not None:
            # Tau Voice's insert_speech_text with Tau Voice's rng; the tic is spliced in as rendered audio
            rng = random.Random(speech_env.voice_seed + effects_turn_idx)
            words = text.split()
            min_words = synthesis_config.speech_effects_config.min_words_for_vocal_tics
            have = self._inserts is not None and self._inserts.has_audio(insert)
            if len(words) >= min_words and have:
                pos = rng.randint(1, len(words) - 1)
                spoken = " ".join(words[:pos] + [insert.text] + words[pos:])
                tts_words = tts_text.split()
                if len(tts_words) == len(words):
                    tts_text = " ".join(tts_words)
                    tic_char = len(" ".join(tts_words[:pos])) + 1
                    tic_audio = self._inserts.get_audio(insert)
                else:
                    spoken = text
        utt = next(self._utt_ids)
        line_cfg = cfg.model_copy(update={"seed": int(self.seeds.tts(utt)) % (2**32)}) if self.seeds is not None else cfg
        stream_note = (whole or self._stream_blocker(tts_text, tic_audio, speech_effects)) if self.tts_streaming else None
        live: Optional[_LiveLine] = None
        if self.tts_streaming and stream_note is None:
            audio, live = self._stream_line(tts_text, text, line_cfg)
        else:
            audio = self.tts_backend.synthesize(tts_text, line_cfg, with_timestamps=True)
        if live is not None:
            return self._streamed_meta(message, live, speech_effects, source_effects, channel_effects, text=text, tts_text=tts_text,
                                       original=original, call_id=call_id, source=source, stop_after=stop_after, cfg=cfg)
        if int(audio.sample_rate) != PCM_SAMPLE_RATE:
            raise ValueError(f"TTS returned {audio.sample_rate} Hz; the screen user needs {PCM_SAMPLE_RATE}")
        pcm = bytes(audio.pcm16k)
        chars = list(zip(audio.char_start_ms, audio.char_end_ms))
        if len(chars) != len(tts_text):
            chars = []
        tic_name = None
        if tic_audio is not None and tic_char is not None and chars and tic_char < len(chars):
            at_ms = chars[tic_char][0]
            at = min(len(pcm), int(round(at_ms * PCM_SAMPLE_RATE / 1000.0)) * 2)
            tic_pcm = bytes(tic_audio.data)
            tic_ms = len(tic_pcm) / 2 * 1000.0 / PCM_SAMPLE_RATE
            pcm = pcm[:at] + tic_pcm + pcm[at:]
            chars = [(a, b) if i < tic_char else (a + tic_ms, b + tic_ms) for i, (a, b) in enumerate(chars)]
            tic_name = insert.text
        else:
            spoken = text
        pcm, chars, pauses = self._add_pauses(tts_text, pcm, chars, call_id)
        data = AudioData(data=pcm, format=PCM16_16K)
        data = self.apply_batch_effects(
            audio=data,
            speech_effects=speech_effects,
            source_effects=source_effects,
            channel_effects=channel_effects,
            speech_config=synthesis_config.speech_effects_config,
            channel_config=synthesis_config.channel_effects_config,
            noise_generator=None,
            apply_speech_effects=True,
            apply_source_effects=False,
            apply_channel_effects=False,
            apply_telephony=False,
        )
        message.audio_content = audio_bytes_to_string(data.data)
        message.audio_format = data.format
        message.is_audio = True
        message.audio_script_gold = spoken
        message.speech_effects = speech_effects
        message.source_effects = source_effects
        message.channel_effects = channel_effects
        return LineMeta(
            call_id=call_id,
            source=source,
            text=text,
            spoken_text=spoken,
            tts_text=tts_text,
            char_times_ms=tuple((round(float(a), 3), round(float(b), 3)) for a, b in chars),
            duration_ms=len(data.data) / 2 * 1000.0 / PCM_SAMPLE_RATE,
            sha256_audio=hashlib.sha256(data.data).hexdigest(),
            vocal_tic=tic_name,
            original_text=original if original != text else None,
            stop_after=stop_after,
            tts_model=str(cfg.model_id),
            **({"streamed": bool(getattr(audio, "streamed", False)), "stream_note": stream_note,
                "first_audio_ms": getattr(audio, "first_audio_ms", None), "total_ms": getattr(audio, "total_ms", None),
                "fallback": getattr(audio, "fallback", None)} if self.tts_streaming else {}),
        )

    # == streaming TTS (user.tts.streaming): audio enters the queue while the line is still being synthesized
    def _stream_blocker(self, tts_text: str, tic_audio: Any, speech_effects: Any) -> Optional[str]:
        """Why this line must be voiced whole (the old way) although streaming is on, or None to stream it."""
        if not callable(getattr(self.tts_backend, "stream", None)):
            return "backend has no stream"
        if tic_audio is not None:
            return "vocal tic splice needs the whole audio"
        if float(self.settings.pauses.ellipsis_ms) > 0 and _ELLIPSIS.search(tts_text or ""):
            return "scripted pause needs the whole audio"
        if getattr(speech_effects, "dynamic_muffling_enabled", False):
            return "dynamic muffling needs the whole audio"
        return None

    def _stream_line(self, tts_text: str, text: str, line_cfg: Any) -> Tuple[Any, Optional[_LiveLine]]:
        """Start the stream and wait for its first release (``stream_preroll_ms`` buffered, or the end). Returns
 (the whole ``TTSAudio``, None) when the line was already complete, else (None, the live line)."""
        from tau2.desktop.tts import StockPrerenderError
        from tau2.desktop.tts_stream import PCMChunkFeed

        st = self.tts_backend.stream(tts_text, line_cfg, with_timestamps=True)
        feed = PCMChunkFeed(st, CHUNK_SIZE, preroll_ms=self.stream_preroll_ms)
        deadline = time.perf_counter() + STREAM_RELEASE_TIMEOUT_S
        first: list = []
        while True:
            first = feed.poll()
            if first or feed.finished or st.done or self._stopped or time.perf_counter() > deadline:
                break
            st.wait_first_audio(0.01)
            time.sleep(0.002)
        if st.done and not first and not feed.finished:
            first = feed.poll()
        if not first and (st.done or self._stopped or time.perf_counter() > deadline):
            st.cancel()
            raise StockPrerenderError(f"TTS stream gave no audio: {st.error or 'timeout'}")
        if feed.finished:
            return st.result(), None
        slots = [(m.start(), m.end()) for m in re.finditer(r"\S+\s*", text)] or [(0, len(text))]
        live = _LiveLine(stream=st, feed=feed, text=text, tts_text=tts_text, slots=slots, uuid=str(uuid.uuid4()), initial=first)
        return None, live

    def _streamed_meta(self, message: UserMessage, live: _LiveLine, speech_effects: Any, source_effects: Any,
                       channel_effects: Any, *, text: str, tts_text: str, original: str, call_id: Any, source: str,
                       stop_after: bool, cfg: Any) -> LineMeta:
        pcm = b"".join(live.initial)
        message.audio_content = audio_bytes_to_string(pcm)
        message.audio_format = PCM16_16K
        message.is_audio = True
        message.audio_script_gold = text
        message.speech_effects = speech_effects
        message.source_effects = source_effects
        message.channel_effects = channel_effects
        with self._lock:
            self._stream_by_msg[id(message)] = live
        st = live.stream
        return LineMeta(
            call_id=call_id, source=source, text=text, spoken_text=text, tts_text=tts_text, char_times_ms=(),
            duration_ms=0.0, sha256_audio="", original_text=original if original != text else None, stop_after=stop_after,
            tts_model=str(cfg.model_id), streamed=True, first_audio_ms=st.first_audio_ms, total_ms=None,
        )

    def _slot_ids(self, live: _LiveLine, upto_ms: float, final: bool) -> list[int]:
        """The words that have started by ``upto_ms`` of the audio (all that remain when ``final``)."""
        starts, _ = live.stream.partial_alignment() if len(live.tts_text) == len(live.text) else ((), ())
        ids = []
        while live.next_slot < len(live.slots):
            at = live.slots[live.next_slot][0]
            if not final and not (at < len(starts) and starts[at] < upto_ms):
                break
            ids.append(live.next_slot)
            live.next_slot += 1
        return ids

    def _live_chunks(self, live: _LiveLine, proto: UserMessage, pcms: Sequence[bytes], final: bool) -> list[UserMessage]:
        """Chunk messages for audio that arrived, shaped as ``_create_chunk_messages`` shapes them (one text slot per
 word; the template lists every word, ``active`` names the words this chunk carries)."""
        template = "".join(f"<chunk id={j}>{live.text[a:b]}</chunk>" for j, (a, b) in enumerate(live.slots))
        out = []
        for k, raw in enumerate(pcms):
            last = final and k == len(pcms) - 1
            i = live.n_chunks
            end_ms = (i + 1) * CHUNK_SIZE * 1000.0 / PCM_SAMPLE_RATE
            ids = self._slot_ids(live, end_ms, last)
            active = ids if ids else [max(live.next_slot - 1, 0)]
            c = UserMessage(
                role=proto.role, content="".join(live.text[live.slots[j][0]:live.slots[j][1]] for j in ids), is_audio=True,
                audio_content=audio_bytes_to_string(raw), audio_format=PCM16_16K, utterance_ids=[live.uuid], chunk_id=i,
                is_final_chunk=last, audio_script_gold=f'<message uuid="{live.uuid}" active="{",".join(map(str, active))}">{template}</message>',
                raw_data=proto.raw_data if i == 0 else None, cost=proto.cost if i == 0 else 0.0,
                usage=proto.usage if i == 0 else None, speech_effects=proto.speech_effects,
                source_effects=proto.source_effects, channel_effects=proto.channel_effects,
            )
            live.n_chunks += 1
            live.pcm_chunks.append(raw)
            live.last_chunk = c
            out.append(c)
        return out

    def _drop_stream(self, msg: Any) -> None:
        """A line thrown away before it was chunked: its stream stops."""
        if msg is None:
            return
        with self._lock:
            live = self._stream_by_msg.pop(id(msg), None)
        if live is not None:
            live.stream.cancel()

    def _cancel_live(self, line_id: str, why: str) -> None:
        """A queued line was cut (the user yielded, was flushed or the call ended): its stream stops."""
        live = self._live.pop(line_id, None)
        if live is None:
            return
        live.stream.cancel()
        meta = live.meta
        meta.underruns, meta.total_ms = live.feed.underruns, live.stream.total_ms
        meta.fallback = live.stream.fallback
        self._event("user_plan_stream", line_id=line_id, phase="cancelled", why=why, chunks=live.n_chunks,
                    first_audio_ms=live.stream.first_audio_ms, underruns=live.feed.underruns)

    def _pump_streams(self, state: Any) -> None:
        """Tick thread: audio that arrived since the last tick joins the queue; a finished stream is closed out."""
        for lid, live in list(self._live.items()):
            meta, st = live.meta, live.stream
            pcms = live.feed.poll()
            done = live.feed.finished
            new = self._live_chunks(live, live.last_chunk, pcms, done) if pcms else []
            if new:
                meta.remaining += len(new)
                for c in new:
                    self._chunk_line[id(c)] = lid
                state.output_streaming_queue.extend(new)
            if not done:
                continue
            if not new and live.last_chunk is not None:
                live.last_chunk.is_final_chunk = True
            del self._live[lid]
            pcm = b"".join(live.pcm_chunks)
            starts, ends = st.alignment()
            if starts and len(starts) == len(meta.tts_text):
                meta.char_times_ms = tuple((round(a, 3), round(b, 3)) for a, b in zip(starts, ends))
            meta.duration_ms = len(pcm) / 2 * 1000.0 / PCM_SAMPLE_RATE
            meta.sha256_audio = hashlib.sha256(pcm).hexdigest()
            meta.total_ms, meta.first_audio_ms = st.total_ms, st.first_audio_ms
            meta.fallback, meta.underruns = st.fallback, live.feed.underruns
            if st.fallback:
                self._book("tts", len(meta.tts_text))  # the second, whole call is billed too
            if st.error or st.fallback:
                self._event("user_plan_stream", line_id=lid, phase="error" if st.error else "fallback",
                            error=st.error, fallback=st.fallback, truncated=st.truncated)
            if meta.remaining <= 0 and not meta.finished:
                self._finish_line(meta)

    def _generate_backchannel_message(self, state: TauVoiceScreenState) -> UserMessage:
        """Tau Voice's backchannel: a random phrase from ``BACKCHANNEL_PHRASES``, voiced by her TTS."""
        content = state.backchannel_rng.choice(BACKCHANNEL_PHRASES)
        msg = UserMessage(role="user", content=content, cost=0.0, usage=None, raw_data=None, chunk_id=0, is_final_chunk=True)
        out, _ = self._voice(msg, state, source="backchannel", call_id=None, whole="backchannel is short")
        if out.is_audio:
            return out
        # TTS failed (logged): one silent chunk keeps the tick loop going instead of raising into it
        return UserMessage(
            role="user", content="", is_audio=True, audio_script_gold="",
            audio_content=audio_bytes_to_string(b"\x00\x00" * self.chunk_size), audio_format=PCM16_16K,
        )

    # == decisions
    def _compute_turn_taking_action(self, state: UserAudioStreamingState) -> TurnTakingAction:
        """Tau Voice's ``_compute_turn_taking_action`` with this user's decision calls (her model,
 her prompt files, logged); ``basic_turn_taking_policy`` is called with the same arguments."""
        interrupt_cb = None
        backchannel_cb = None
        if self.enable_user_initiated_interruption:
            def interrupt_cb(s: Any) -> ListenerReactionDecision:
                return self._decide("interrupt", s)
        if self.use_llm_backchannel:
            def backchannel_cb(s: Any) -> ListenerReactionDecision:
                return self._decide("backchannel", s)
        action, info = basic_turn_taking_policy(
            state,
            yield_threshold_when_interrupted=self.yield_threshold_when_interrupted,
            yield_threshold_when_interrupting=self.yield_threshold_when_interrupting,
            wait_to_respond_threshold_other=self.wait_to_respond_threshold_other,
            wait_to_respond_threshold_self=self.wait_to_respond_threshold_self,
            backchannel_min_threshold=self.backchannel_min_threshold,
            backchannel_max_threshold=self.backchannel_max_threshold,
            backchannel_poisson_rate=self.backchannel_poisson_rate,
            tick_duration_seconds=self.tick_duration_seconds,
            should_interrupt_callback=interrupt_cb,
            should_backchannel_callback=backchannel_cb,
            use_llm_backchannel=self.use_llm_backchannel,
            listener_reaction_check_interval=self.interruption_check_interval,
        )
        timing = getattr(state, "_listener_reaction_timing", None) or {}
        return TurnTakingAction(
            action=action,
            info=info,
            interrupt_check_seconds=timing.get("interrupt_check_seconds"),
            interrupt_check_cost=timing.get("interrupt_check_cost"),
            interrupt_check_usage=timing.get("interrupt_check_usage"),
            backchannel_check_seconds=timing.get("backchannel_check_seconds"),
            backchannel_check_cost=timing.get("backchannel_check_cost"),
            backchannel_check_usage=timing.get("backchannel_check_usage"),
        )

    def _decide(self, kind: str, state: Any) -> ListenerReactionDecision:
        """``user_interruption_policy`` / ``user_backchannel_policy`` of Tau Voice with her model and
 her prompt files; every call is logged (prompt hash, answer, latency)."""
        linearized = state.get_linearized_messages(
            strategy=LinearizationStrategy.CONTAINMENT_AWARE,
            include_pending_input=True,
            indicate_current_incomplete=True,
            integration_ticks=self.integration_ticks,
        )
        if not linearized and not state.input_turn_taking_buffer:
            return ListenerReactionDecision(decision=False)
        template = self.prompts.interruption if kind == "interrupt" else self.prompts.backchannel
        prompt = template.format(conversation_history=_format_conversation_history(linearized))
        model = self.settings.decision_llm.model
        record: dict[str, Any] = {
            "kind": f"{kind}_decision",
            "t_request": self._t_now,
            "tick": self._tick_now,
            "model": model,
            "template": self.prompts.backchannel_kind if kind == "backchannel" else "interruption",
            "template_sha256": hashlib.sha256(template.encode()).hexdigest(),
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            "request": [{"role": "user", "content": prompt}],
            "kwargs": self.settings.decision_llm.args.kwargs(),
        }
        t0 = time.perf_counter()
        try:
            resp = self._decision_llm(
                model=model,
                messages=[UserMessage(role="user", content=prompt)],
                call_name=f"{kind}_decision",
                **self.settings.decision_llm.args.kwargs(),
            )
            answer = (resp.content or "").strip()
            decision = answer.upper() == "YES"
            out = ListenerReactionDecision(
                decision=decision,
                generation_time_seconds=getattr(resp, "generation_time_seconds", None) or (time.perf_counter() - t0),
                cost=getattr(resp, "cost", None),
                usage=getattr(resp, "usage", None),
            )
            record.update(answer=answer, decision=decision, usage=out.usage, cost=out.cost)
            self._book("luna", out.usage, model)
        except Exception as e:  # noqa: BLE001 - as Tau Voice: an error means no
            logger.error(f"screen user {kind} decision failed: {e!r}")
            out = ListenerReactionDecision(decision=False)
            record.update(answer=None, decision=False, error=f"{type(e).__name__}: {e}")
        record["latency_s"] = time.perf_counter() - t0
        if not self._stopped:
            self._decision_log.write(record)
        self._event(
            "user_plan_decision", decision_kind=kind, template=record["template"], prompt_sha256=record["prompt_sha256"],
            answer=record.get("answer"), decision=record["decision"], latency_s=record["latency_s"], error=record.get("error"),
        )
        return out

    # == her tools
    def _run_tools(self, chunk: UserMessage) -> UserMessage:
        """Run her tool calls here (the calc orchestrator never executes user tools). The recorded
 tick keeps the calls; the returned copy has none; results arrive on the next tick. A point that carries
 words (``_point_then_speak``) arms them to play once the pointer has moved."""
        with self._lock:
            after = self._speech_after_tool.pop(id(chunk), None)
        extra = None
        if after is not None:
            extra = {"point_first": after["by"], **({"phrase": after["phrase"]} if after.get("phrase") else {})}
        results = []
        for tc in chunk.tool_calls or []:
            content, error = self._run_tool(tc, extra)
            results.append(ToolMessage(id=tc.id, role="tool", content=content, requestor="user", error=error))
        self._pending_tool_results = results[0] if len(results) == 1 else MultiToolMessage(role="tool", tool_messages=results)
        if after is not None:
            self._arm_speech_after_point(after, results)
        out = deepcopy(chunk)
        out.tool_calls = None
        return out

    def _process_tool_result(self, tool_result: EnvironmentMessage, state: TauVoiceScreenState) -> Tuple[UserMessage, TauVoiceScreenState]:
        """Tau Voice asks her model again with each tool result. A point that came with its words needs no new line
 (that call cost 2 to 3 s of silence): the result is recorded in her history and the words wait for the
 pointer (``_speak_when_pointed``)."""
        sp = self._speak_after_point
        if sp is not None and not sp["result_seen"] and _tool_result_ids(tool_result) == set(sp["tool_ids"]):
            sp["result_seen"] = True
            self._event("user_plan_point_first", phase="result", call_id=sp["call_id"], by=sp["by"], model_call=False)
            return self._emit_waiting_chunk(state)
        return super()._process_tool_result(tool_result, state)

    def _point_first_plan(self, content: Optional[str], tool_calls: Any, call_id: int) -> Optional[dict[str, Any]]:
        """The point that goes before a spoken line: the reply's own ``point_at`` calls when it also has words, or,
 for a line that says where while her pointer is not on her tool's only target, a point at that target. None
 for anything else (a point alone, another tool, a stop, silence, a line that does not say where)."""
        words = content or ""
        if self._is_silence(words) or any(tok in words for tok in _TOKENS):
            return None
        if tool_calls:
            if not self._only_points(tool_calls):
                return None
            calls = [ToolCall(id=tc.id, name=tc.name, arguments=tc.arguments, requestor="user") for tc in tool_calls]
            return {"by": "reply_with_words", "calls": calls}
        implied = self._implied_point(words)
        if implied is None:
            return None
        target, phrase = implied
        call = ToolCall(id=f"implied_point_{call_id}", name="point_at", arguments={"target": target}, requestor="user")
        return {"by": "deictic_line", "phrase": phrase, "calls": [call]}

    def _point_then_speak(self, plan: dict[str, Any], reply: Any, content: str, state: TauVoiceScreenState, *,
                          call_id: int, reason: str, llm_s: float,
                          timing: Optional[Mapping[str, Any]] = None) -> Tuple[UserMessage, TauVoiceScreenState]:
        """Voice the words now (worker thread) and return them as the line, with her point kept beside them. When the
 line is released the tick thread records the point and its result before the words in her history, plays the
 words at once and moves the pointer during them, timed from the TTS alignment (``_release_point_line``)."""
        snapshot_tick = getattr(state, "tick_for_call", None)
        extra = {"phrase": plan["phrase"]} if plan.get("phrase") else {}
        self._event("user_plan_reply", call_id=call_id, outcome="speech", latency_s=llm_s, content=content,
                    tool_calls=[tc.name for tc in plan["calls"]], point_first=plan["by"], **extra, **(timing or {}))
        if self._drop_before_tts(call_id, reason, snapshot_tick, content):
            return UserMessage(role="user", content=None), state  # stale: the point goes with its words
        speech, state = self._voice(UserMessage(role="user", content=content), state, source="llm", call_id=call_id,
                                    llm_s=llm_s, snapshot_tick=snapshot_tick, timing=timing,
                                    whole="point words read the alignment")
        if not speech.is_audio:  # TTS failed (logged) or the call ended
            if plan["by"] != "reply_with_words" or self._stopped or self._down is not None:
                return UserMessage(role="user", content=None), state
            speech = None  # her own point still runs; its result asks the model again, as after a point alone
        tool_msg = UserMessage(role="user", content=None, tool_calls=list(plan["calls"]), cost=getattr(reply, "cost", None),
                               usage=getattr(reply, "usage", None), raw_data=getattr(reply, "raw_data", None))
        if speech is None:
            return tool_msg, state
        with self._lock:
            meta = self._meta_by_msg.get(id(speech))
        word, word_ms = self._point_word(meta, plan["by"])
        with self._lock:
            self._point_plans[id(speech)] = {
                "speech": speech, "tool_msg": tool_msg, "calls": list(plan["calls"]), "by": plan["by"],
                "phrase": plan.get("phrase"), "call_id": call_id, "reason": reason, "snapshot_tick": snapshot_tick,
                "word": word, "word_ms": word_ms,
            }
        return speech, state

    @staticmethod
    def _point_word(meta: Optional[LineMeta], by: str) -> tuple[Optional[str], Optional[float]]:
        """The word that says where in the voiced line and its start in ms from the TTS alignment: the first
 ``_DEICTIC`` match, or for her model's own point the first "this", "these", "that" or "those". (word, None)
 without an alignment; (None, None) without such a word."""
        if meta is None:
            return None, None
        text = meta.tts_text or ""
        m = _DEICTIC.search(text) or (_THIS.search(text) if by == "reply_with_words" else None)
        if m is None:
            return None, None
        chars = meta.char_times_ms
        if not chars or len(chars) != len(text):
            return m.group(0), None
        return m.group(0), float(chars[m.start()][0])

    def _target_of(self, target: Any) -> tuple[Any, Optional[str]]:
        """The scenario's point target a call names (its label or name). With one target there is nothing else she
 can mean, so any name points at it (SheetsWorld); returns (target, None) or (None, error)."""
        t = self.plan.target(target)
        if t is not None:
            return t, None
        if len(self.plan.point_targets) == 1:
            return self.plan.point_targets[0], None
        return None, f"unknown target {target!r}"

    def bind_region_resolver(self, fn: Optional[Callable[[str], Any]]) -> None:
        """The harness's late locate (``RegionResolver.resolve_now``): a point target whose app was not ready at P3
 (a media time with no media open yet) is located by it when she first points, against the live app state."""
        self._lazy_resolver = fn

    def _lazy_region(self, t: Any, *, force: bool) -> Any:
        """The target's region, located late when it is a deferrable target that is not located now. Not forced (the
 look-ahead of a planned line) it tries at most once a second; forced (the point itself) always. A failure is a
 ``pointing_unresolved`` event and None: she then says it by words, as for any target not on the screen."""
        with self._lock:
            r = self._regions.get(t.region)
        fn = self._lazy_resolver
        if fn is None or not getattr(t, "defers_unready", False):
            return r
        if r is not None and getattr(r, "visible", True) and getattr(r, "aim_px", None) is not None:
            return r
        last = self._lazy_last.get(t.region)
        if not force and last is not None and self._t_now - last < 1.0:
            return r
        self._lazy_last[t.region] = self._t_now
        try:
            got = fn(t.region)
        except Exception as e:  # noqa: BLE001 - the pointing falls back to words, never an abort
            got, err = None, repr(e)
        else:
            err = None
        if got is None or getattr(got, "aim_px", None) is None:
            self._event("pointing_unresolved", target=t.name, region=t.region, t=self._t_now, forced=bool(force),
                        why=err or "the app state still has nothing to locate (no media yet)")
            return r
        self.set_regions({t.region: got}, full=False)
        self._event("pointing_resolved_late", target=t.name, region=t.region, t_resolved=self._t_now)
        return got

    def _region_of(self, t: Any) -> Any:
        with self._lock:
            return self._regions.get(t.region)

    def _point_error(self, args: Mapping[str, Any]) -> Optional[str]:
        """Why ``point_at`` with ``args`` would fail now (``_point_at`` without its side effects), or None."""
        t, err = self._target_of(args.get("target"))
        if err is not None:
            return err
        r = self._lazy_region(t, force=False)  # late locate of a target deferred at P3
        if r is None:
            return f"{t.label} has not been located"
        if not getattr(r, "visible", True) or getattr(r, "aim_px", None) is None:
            return f"{t.label} is not on the screen ({getattr(r, 'reason', None) or 'no aim point'})"
        return None

    def _release_point_line(self, state: TauVoiceScreenState, plan: dict[str, Any]) -> Optional[Tuple[UserMessage, TauVoiceScreenState]]:
        """Tick thread, when Tau Voice's policy plays a line that points (pointing while speaking).

 Her model's point that would fail goes the old way: it runs as a tool call, its error goes back to her model
 and the words are not played. Otherwise the point and its result enter her history before the words, the
 words play at once, and the pointer move is issued ``max(0, t_d - move - lead)`` into the line (``t_d`` the
 start of the word that says where, from the alignment; no such word: at the line's start). When the word is
 too early for that, the move goes first and the words wait only the shortfall, in whole ticks. Returns the
 chunk of a held line, or None when the base class plays the next message now."""
        by, calls = plan["by"], plan["calls"]
        if by == "reply_with_words" and any(self._point_error(tc.arguments or {}) is not None for tc in calls):
            tool_msg = plan["tool_msg"]
            with self._lock:
                self._speech_after_tool[id(tool_msg)] = {
                    "speech": plan["speech"], "by": by, "phrase": plan.get("phrase"), "call_id": plan["call_id"],
                    "reason": plan["reason"], "snapshot_tick": plan["snapshot_tick"],
                }
            swapped: Future = Future()
            swapped.set_result((tool_msg, self._generation.result()[1]))
            self._generation = swapped
            return None
        tick_ms = float(self.tick_duration_seconds) * 1000.0
        move_ms = float(self.settings.point_at.move_s) * 1000.0
        lead_ms = float(self.settings.point_at.lead_ms)
        word_ms = plan["word_ms"]
        move_rel = 0.0 if word_ms is None else word_ms - move_ms - lead_ms
        offset = int(math.floor(move_rel / tick_ms + 1e-9)) if move_rel >= 0 else 0
        delay = 0 if move_rel >= 0 else int(math.floor(-move_rel / tick_ms + 1e-9))
        planned = None if word_ms is None else round(word_ms + (delay - offset) * tick_ms - move_ms, 3)
        extra = {"point_first": by, **({"phrase": plan["phrase"]} if plan.get("phrase") else {})}
        call_msg = UserMessage(role="user", content=None, tool_calls=list(calls))
        results: list[Message] = []
        for tc in calls:
            content, error = self._run_tool(tc, extra, defer=True)
            results.append(ToolMessage(id=tc.id, role="tool", content=content, requestor="user", error=error))
        state.notes.append((len(state.ticks), [call_msg, *results]))  # her history: the point, its result, the words
        deferred, self._deferred_ui = self._deferred_ui, []
        t_audio = self._t_now + delay * tick_ms / 1000.0
        timed_by = "line_start" if plan["word"] is None else ("deictic_word" if word_ms is not None else "line_start_no_alignment")
        for a, info in deferred:
            self._timed_moves.append({
                "due_tick": self._tick_now + offset, "action": a, "info": info, "call_id": plan["call_id"],
                "word": plan["word"], "word_ms": word_ms, "t_audio": t_audio, "planned": planned,
                "move_at_ms": (offset - delay) * tick_ms, "timed_by": timed_by,
            })
        self._event("user_plan_point_first", phase="plan", call_id=plan["call_id"], by=by, word=plan["word"],
                    word_ms=word_ms, timed_by=timed_by, move_at_ms=(offset - delay) * tick_ms,
                    words_delay_ms=delay * tick_ms, lead_ms=lead_ms, pointer_lead_ms_planned=planned,
                    action_ids=[a.action_id for a, _ in deferred])
        if delay == 0:
            return None  # the base class plays the words on this tick
        # the word is early in the line: the pointer moves now and the words wait the shortfall
        full_message, generated = self._generation.result()
        self._generation = None
        state.user_utterance_count = generated.user_utterance_count
        for name in ("_llm_generation_seconds", "_tts_synthesis_seconds"):
            setattr(state, name, getattr(generated, name, None))
        state.input_turn_taking_buffer = state.input_turn_taking_buffer[self._generation_input_count:]
        self._speak_after_point = {
            "speech": full_message, "by": by, "phrase": plan.get("phrase"), "call_id": plan["call_id"],
            "reason": plan["reason"], "snapshot_tick": plan["snapshot_tick"], "tool_ids": [tc.id for tc in calls],
            "action_ids": [], "t_point": self._t_now, "deadline": t_audio, "speak_tick": self._tick_now + delay,
            "result_seen": True, "tool_result_speech": bool(self._generation_from_tool), "release": "shortfall",
        }
        chunk, state = self._emit_waiting_chunk(state)
        chunk.turn_taking_action = TurnTakingAction(action="wait", info="pointing before she speaks")
        return chunk, state

    def _issue_timed_moves(self) -> None:
        """Tick thread: the pointer moves of a line that points, each on the tick it was timed for."""
        tick_ms = float(self.tick_duration_seconds) * 1000.0
        move_ms = float(self.settings.point_at.move_s) * 1000.0
        for mv in [m for m in self._timed_moves if self._tick_now >= m["due_tick"]]:
            self._timed_moves.remove(mv)
            a, info = mv["action"], mv["info"]
            self._pending_ui.append(a)
            self._event("user_pointer", source="llm", beat_id=None, region=a.region, action_id=a.action_id,
                        action_kind="move", x_px=a.xy_px[0], y_px=a.xy_px[1], t_issued=self._t_now)
            actual = None
            t_word = None
            if mv["word_ms"] is not None:
                t_word = mv["t_audio"] + mv["word_ms"] / 1000.0
                actual = round((t_word - self._t_now) * 1000.0 - move_ms, 3)
                self._landing[a.action_id] = {"call_id": mv["call_id"], "t_word": t_word}
            info.update(t_issued=self._t_now, issue_tick=self._tick_now, word=mv["word"], word_ms=mv["word_ms"],
                        timed_by=mv["timed_by"], move_at_ms=mv["move_at_ms"],
                        move_at_ms_actual=round((self._t_now - mv["t_audio"]) * 1000.0, 3),
                        pointer_lead_ms={"target": float(self.settings.point_at.lead_ms), "planned": mv["planned"],
                                         "actual": actual})
            self._event("user_plan_tool", **info)
            self._event("user_plan_point_first", phase="pointed", call_id=mv["call_id"], action_ids=[a.action_id],
                        pointer_lead_ms=actual, tick_ms=tick_ms)

    def _log_landings(self) -> None:
        """When the lane reports a timed move ended, how long before the word the pointer actually landed."""
        if not self._landing or self._view is None:
            return
        for u in self._view.user_actions:
            ln = self._landing.get(u.action_id)
            if ln is None or u.state not in _MOVE_DONE:
                continue
            del self._landing[u.action_id]
            self._event("user_plan_point_first", phase="landed", call_id=ln["call_id"], action_id=u.action_id,
                        move_state=u.state, t_landed=u.t_state,
                        pointer_lead_ms_landed=round((ln["t_word"] - float(u.t_state)) * 1000.0, 3))

    def _arm_speech_after_point(self, after: dict[str, Any], results: list[ToolMessage]) -> None:
        """Tick thread, right after the point ran: hold its words until the move is acknowledged. When the model's own
 point failed its words (which say where) are not played and the error goes back to the model, as after a point
 alone; a point she did not ask for (a line saying where) keeps its words either way."""
        speech = after["speech"]
        ids = [r.id for r in results]
        failed = [r.id for r in results if r.error]
        if failed and after["by"] == "reply_with_words":
            with self._lock:
                self._meta_by_msg.pop(id(speech), None)
            self._event("user_plan_point_first", phase="dropped", call_id=after["call_id"], by=after["by"],
                        text=speech.content, failed=failed)
            return
        ran = self._tool_calls[-len(results):] if results else []
        action_ids = [c["action_id"] for c in ran if c.get("call_id") in ids and c.get("action_id")]
        wait_s = float(self.settings.point_at.move_s) + POINT_ACK_MARGIN_S if action_ids else 0.0
        self._speak_after_point = {**after, "tool_ids": ids, "action_ids": action_ids, "t_point": self._t_now,
                                   "deadline": self._t_now + wait_s, "result_seen": False}
        self._event("user_plan_point_first", phase="pointed", call_id=after["call_id"], by=after["by"],
                    action_ids=action_ids, max_wait_s=wait_s)

    def _speak_when_pointed(self, state: TauVoiceScreenState) -> Optional[TurnTakingAction]:
        """The words of a point: held until the lane reports the move ended (or its time is up), then queued so Tau
 Voice's policy plays them on this tick. A wait action while held or when the words went stale; None once
 they are queued."""
        sp = self._speak_after_point
        acked = self._pointer_acked(sp["action_ids"])
        if sp.get("speak_tick") is not None:  # the shortfall of an early word: the words wait exactly that long
            if self._tick_now < sp["speak_tick"]:
                return TurnTakingAction(action="wait", info="pointing before she speaks")
        elif not acked and self._t_now < sp["deadline"] - 1e-9:
            return TurnTakingAction(action="wait", info="pointing before she speaks")
        self._speak_after_point = None
        speech = sp["speech"]
        if self._stale_since(sp["reason"], sp["snapshot_tick"]):
            # review item 24, as for any line: the agent spoke after the words were written
            with self._lock:
                self._meta_by_msg.pop(id(speech), None)
                self._discards_in_row += 1
            rec = {"call_id": sp["call_id"], "snapshot_tick": sp["snapshot_tick"], "tick": self._tick_now,
                   "last_agent_speech_tick": self._last_agent_speech_tick, "reason": "agent_spoke_after_snapshot",
                   "text": speech.content, "tool_calls": [], "voiced": True}
            self._discarded.append(rec)
            self._event("user_plan_discard", **rec)
            return TurnTakingAction(action="wait", info="stale line discarded after her point")
        state.output_streaming_queue.extend(self._create_chunk_messages(speech))
        # Tau Voice: words after a tool result hold their ground; a line that points is otherwise an ordinary line
        state.delivering_tool_result_speech = bool(sp.get("tool_result_speech", True))
        self._event("user_plan_point_first", phase="speak", call_id=sp["call_id"], by=sp["by"],
                    waited_s=round(self._t_now - sp["t_point"], 6),
                    released_by=sp.get("release") or ("ack" if acked else "max_wait"))
        return None

    def _pointer_acked(self, action_ids: Sequence[str]) -> bool:
        """Every pointer move of the point has reached an end state on the lane (``TriggerView.user_actions``)."""
        if not action_ids or self._view is None:
            return False
        states = {u.action_id: u.state for u in self._view.user_actions}
        return all(states.get(a) in _MOVE_DONE for a in action_ids)

    @staticmethod
    def _only_points(tool_calls: Any) -> bool:
        return bool(tool_calls) and all(getattr(tc, "name", None) == "point_at" for tc in tool_calls)

    def _point_targets(self) -> tuple[str, ...]:
        """The targets her ``point_at`` tool lists (their labels); none without the tool."""
        if "point_at" not in self.prompts.tool_names:
            return ()
        return tuple(self.prompts.point_at_targets) or tuple(t.label for t in self.plan.point_targets)

    def _implied_point(self, words: str) -> Optional[tuple[str, str]]:
        """A line that says where ("right here", "where my mouse is") while her pointer is not on her tool's only
 target: that target and the words that said it. None with several targets (she has to choose), when the
 target is not on screen, or with ``point_before_deictic_line`` off."""
        if not self.point_before_deictic_line:
            return None
        listed = self._point_targets()
        if len(listed) != 1:
            return None
        t, _ = self._target_of(listed[0])
        if t is None or self._pointer_on(t.region) or self._point_error({"target": listed[0]}) is not None:
            return None
        m = _DEICTIC.search(words)
        return (listed[0], m.group(0)) if m else None

    def _pointer_on(self, region: str) -> bool:
        """Her pointer is on ``region``: her last point went there and she has not switched windows since."""
        last = next((c for c in reversed(self._tool_calls) if c.get("name") == "point_at"), None)
        if last is None or last.get("region") != region or (last.get("result") or {}).get("status") != "ok":
            return False
        t = last.get("t", float("-inf"))
        return not any(s.get("t", float("inf")) >= t for s in self._switches)

    def _run_tool(self, tc: ToolCall, extra: Optional[Mapping[str, Any]] = None, *, defer: bool = False) -> tuple[str, bool]:
        """Run one of her tools. ``defer``: a pointer move is kept for ``_issue_timed_moves`` (its ``user_plan_tool``
 event is written when the move is issued, with its timing)."""
        args = tc.arguments or {}
        info: dict[str, Any] = {"call_id": tc.id, "name": tc.name, "arguments": args, "t": self._t_now, **(extra or {})}
        result: dict[str, Any]
        if tc.name == "point_at":
            repeat = self._point_repeat_refusal(args)
            result = repeat if repeat is not None else self._point_at(args, info, defer=defer)
        elif tc.name == "focus_window":
            result = self._focus_window(args, info)
        else:
            result = {"status": "error", "error": f"unknown tool {tc.name}"}
        info["result"] = result
        self._tool_calls.append(info)
        if not (defer and info.get("action_id")):
            self._event("user_plan_tool", **info)
        # SheetsWorld review item 14: the result names nothing (never the target's place or the window's title)
        ok = result.get("status") == "ok"
        return ("Done." if ok else result.get("say", "Not possible right now.")), not ok

    def _point_repeat_refusal(self, args: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        """2026-11-04: the pointer stays where it was put, so a point at a target she has already
 pointed at ``repeat_max`` times within ``repeat_window_s`` (none of those before a window switch) is refused
 with nothing moved; her model reads that the pointer is still there. None when the point may run."""
        cfg = self.settings.point_at
        if cfg.repeat_max <= 0:
            return None
        t, _ = self._target_of(args.get("target"))
        if t is None:
            return None
        t_switch = max((float(s.get("t", float("-inf"))) for s in self._switches), default=float("-inf"))
        since = self._t_now - float(cfg.repeat_window_s)
        done = [c for c in self._tool_calls
                if c.get("name") == "point_at" and c.get("target") == t.name
                and (c.get("result") or {}).get("status") == "ok"
                and float(c.get("t", float("-inf"))) >= max(since, t_switch)]
        if len(done) < cfg.repeat_max:
            return None
        return {"status": "refused_repeat", "error": f"{t.label}: pointed at {len(done)} times in the last "
                f"{cfg.repeat_window_s:g} s; the pointer is still there",
                "say": "Your pointer is already on it and stays there; pointing again changes nothing."}

    def _point_at(self, args: Mapping[str, Any], info: dict, *, defer: bool = False) -> dict[str, Any]:
        target = args.get("target")
        t, err = self._target_of(target)
        if t is None:
            return {"status": "error", "error": err, "say": "Not possible."}
        if self.plan.target(target) is None:
            info["asked_target"] = target  # a paraphrase of the only target, as SheetsWorld logs it
        info["target"] = t.name
        region = self._lazy_region(t, force=True)  # late locate of a target deferred at P3
        aim = getattr(region, "aim_px", None) if region is not None and getattr(region, "visible", True) else None
        if aim is None:
            why = "not located" if region is None else (getattr(region, "reason", None) or "no aim point")
            return {"status": "error", "error": f"{t.label} is not on the screen ({why})",
                    "say": "Not possible: that is not on your screen right now."}
        self._ui_seq += 1
        action = UIAction(
            action_id=f"u_{self._ui_seq:03d}",
            kind="move",
            xy_px=(int(aim[0]), int(aim[1])),
            move_s=float(self.settings.point_at.move_s),
            source="llm",
            region=t.region,
        )
        info.update(action_id=action.action_id, region=t.region)
        if defer:
            self._deferred_ui.append((action, info))
            return {"status": "ok", "region": t.region}
        self._pending_ui.append(action)
        self._event("user_pointer", source="llm", beat_id=None, region=t.region, action_id=action.action_id,
                    action_kind="move", x_px=action.xy_px[0], y_px=action.xy_px[1], t_issued=self._t_now)
        return {"status": "ok", "region": t.region}

    def _focus_window(self, args: Mapping[str, Any], info: dict) -> dict[str, Any]:
        """Her own window switch: a ``switch_window`` request the harness runs as the user's action. No timed return."""
        w = self.plan.window(args.get("window"))
        if w is None:
            return {"status": "error", "error": f"unknown window {args.get('window')!r}", "say": "Not possible."}
        req = self._request(
            self.settings.focus.beat_id, "switch_window", "focus_window",
            switch_window=SwitchWindowSpec(window_name=w.label, strict=bool(self.settings.focus.strict),
                                           repark_pointer=False),
        )
        self._front = w.label
        self._switches.append({"to": w.label, "app": w.app, "window": w.window, "request_id": req.request_id,
                               "t": self._t_now, "by": "user_tool"})
        info.update(request_id=req.request_id, window=w.label)
        return {"status": "ok", "window": w.label}

    # == screen events (harness-scheduled)
    def _screen_events(self, state: TauVoiceScreenState) -> None:
        """Every fresh view: the harness's acks (pop-ups, window switches), then the pop-ups due now."""
        view = self._view
        if view is None or not self._view_fresh:
            return
        t = float(view.t_s)
        for ack in view.harness_acks:
            a = {"request_id": ack.request_id, "status": ack.status, "t": ack.t, "action_id": ack.action_id,
                 "held_until": ack.held_until, "detail": ack.detail}
            self._acks.append(a)
            self._event("harness_ack", source="user", **a)
            pid = self._popup_requests.get(ack.request_id)
            if pid is not None:
                row = self._popup_rows.setdefault(pid, {})
                row.update(ack=ack.status, ack_detail=ack.detail, t_ack=ack.t)
                if ack.status == "applied":
                    self._frames.popup_arrived(pid, float(ack.t))
                elif ack.status == "rejected":
                    self._frames.popup_failed(pid)
            for sw in self._switches:
                if sw.get("request_id") == ack.request_id:
                    sw.update(ack=ack.status, ack_detail=ack.detail, t_ack=ack.t)
                    if ack.status == "rejected" and self._front == sw.get("to"):
                        self._front = None
        fires = self._scheduler.on_tick(t, view, spoke=self._t_last_agent_speech, user_talking=bool(state.is_talking),
                                        user_line_end=self._t_last_user_line_end)
        self._send_popups(fires)

    def _popup_beat(self, popup_id: str) -> str:
        """The beat id a pop-up's notify request carries: its own (``popups.beat_ids``) or the shared ``beat_id``."""
        return self.settings.popups.beat_ids.get(popup_id) or self.settings.popups.beat_id

    def _long_jobs_running(self) -> list[str]:
        """The agent's long-running calls still in flight (an export, an encode): a pop-up asked for now may wait
 for the lane until they end (INT's risk 3), which the record should show."""
        view = self._view
        if view is None:
            return []
        return sorted({a.name for a in getattr(view, "agent_actions", ()) or ()
                       if a.name in self.plan.long_running and getattr(a, "state", None) in ("QUEUED", "HELD", "STARTED")})

    def _send_popups(self, fires: Sequence[Any]) -> None:
        """A ``notify`` request per pop-up due now (the request carries only its id; the harness looks up how to show
 it in the scenario), and the scheduler's own events."""
        sham = bool(self.settings.popups.sham)
        for f in fires:
            p = self.plan.popup(f.popup)
            req = self._request(self._popup_beat(p.id), "notify", f.why, notify=NotifySpec(p.id, sham=sham))
            self._popup_requests[req.request_id] = p.id
            jobs = self._long_jobs_running()
            self._popup_rows[p.id] = {"request_id": req.request_id, "t_request": f.t, "sham": sham,
                                      "agent_busy": self._busy, "long_jobs_running": jobs}
            self._t_last_popup = f.t
            if not sham:
                self._frames.popup_fired(p.id, f.t)
            self._event("user_plan_popup", popup=p.id, popup_kind=p.kind, via=p.via, fired_by=f.why, t_fired=f.t,
                        request_id=req.request_id, agent_busy=self._busy, sham=sham, long_jobs_running=jobs,
                        **f.detail)
        for ev in self._scheduler.take_events():
            ev = dict(ev)
            self._event(ev.pop("kind"), **ev)

    # == scripted pauses: silence where a mid-line "..." stands (screen_user.pauses)
    def _add_pauses(self, tts_text: str, pcm: bytes, chars: list, call_id: Any) -> tuple[bytes, list, list]:
        """``pauses.ellipsis_ms`` of silence inserted before the first character after each mid-line "..." of the
 text the TTS read, from its character times; the times after each pause move by its length. Returns the
 audio, the character times and the pauses as (character index, ms)."""
        ms = float(self.settings.pauses.ellipsis_ms)
        spots = [m.end() for m in _ELLIPSIS.finditer(tts_text or "")]
        if ms <= 0 or not spots:
            return pcm, chars, []
        if not chars or len(chars) != len(tts_text):
            self._event("user_plan_pause", call_id=call_id, added=False, why="no character times", spots=len(spots))
            return pcm, chars, []
        n = int(round(ms * PCM_SAMPLE_RATE / 1000.0)) * 2
        silence = bytes(n)
        out: list = []
        for at_char in reversed(spots):
            at = min(len(pcm), int(round(chars[at_char][0] * PCM_SAMPLE_RATE / 1000.0)) * 2)
            pcm = pcm[:at] + silence + pcm[at:]
            chars = [(a, b) if i < at_char else (a + ms, b + ms) for i, (a, b) in enumerate(chars)]
            out.append((at_char, ms))
        out.reverse()
        self._event("user_plan_pause", call_id=call_id, added=True, ms=ms, at_chars=[c for c, _ in out])
        return pcm, chars, out

    # == speech inserts: where a vocal tic may not go (speech_inserts.tics_in_requests false)
    def tic_refusal(self, text: str) -> Optional[str]:
        """Why a vocal tic may not be spliced into this line, or None. ``request``: the line holds at least
 ``popups.request.match_share`` of one stage request's key words (as the request counter reads it), so it may
 carry a file name, a label or a value a check matches by its letters; ``digits``: it holds a digit;
 ``quoted``: it holds a quoted name (double quotes, or single quotes around words); ``spelled``: it spells a
 name out, three or more letters said one by one."""
        t = str(text or "")
        if _DIGIT.search(t):
            return "digits"
        if _QUOTED.search(t):
            return "quoted"
        if _SPELLED.search(t):
            return "spelled"
        from computeruseworld.user.triggers import content_words

        rt = self._scheduler.requests
        words = content_words(t)
        share = float(self.settings.popups.request.match_share)
        if any(rt.share(n, words) >= share - 1e-9 for n in range(1, rt.n_stages + 1)):
            return "request"
        return None

    # == speech inserts (Tau Voice's out-of-turn phrases): the quiet window after a pop-up, and a record of each
    def process_streaming_chunk(self, speech_audio: Any, noise_generator: Any, num_samples: int,
                                scheduled_effects: Optional[list] = None, out_of_turn_generator: Any = None,
                                pending_effect: Any = None) -> Any:
        """Tau Voice's per-chunk effects, with ``speech_inserts.quiet_after_popup_s`` applied: an out-of-turn phrase
 due within that window after a pop-up was requested is skipped. Each phrase that starts is logged as
 ``user_plan_insert`` (the agent hears it, the scorer and the page should know it was not a line)."""
        quiet = float(self.settings.speech_inserts.quiet_after_popup_s)
        if scheduled_effects and quiet > 0 and self._t_last_popup is not None and \
                self._t_now - self._t_last_popup < quiet:
            kept = []
            for e in scheduled_effects:
                if getattr(e, "effect_type", None) == "out_of_turn_speech":
                    item = getattr(e, "out_of_turn_speech", None)
                    row = {"t": self._t_now, "text": getattr(item, "text", None), "type": getattr(item, "type", None),
                           "status": "skipped", "why": "quiet_after_popup",
                           "after_popup_s": round(self._t_now - self._t_last_popup, 3)}
                    self._insert_rows.append(row)
                    self._event("user_plan_insert_skipped", **{k: v for k, v in row.items() if k != "t"})
                else:
                    kept.append(e)
            scheduled_effects = kept
        result = super().process_streaming_chunk(speech_audio, noise_generator, num_samples,
                                                 scheduled_effects=scheduled_effects,
                                                 out_of_turn_generator=out_of_turn_generator,
                                                 pending_effect=pending_effect)
        item = getattr(result, "triggered_speech_insert", None)
        if item is not None:
            row = {"t": self._t_now, "text": getattr(item, "text", None), "type": getattr(item, "type", None),
                   "status": "played",
                   "after_popup_s": (round(self._t_now - self._t_last_popup, 3)
                                     if self._t_last_popup is not None else None)}
            self._insert_rows.append(row)
            self._event("user_plan_insert", **{k: v for k, v in row.items() if k not in ("t", "status")})
        return result

    # == line bookkeeping (tick thread)
    def _create_chunk_messages(self, full_message: UserMessage) -> list[UserMessage]:
        with self._lock:
            live = self._stream_by_msg.pop(id(full_message), None)
        if live is not None:
            chunks = self._live_chunks(live, full_message, live.initial, live.feed.finished)
        else:
            chunks = super()._create_chunk_messages(full_message)
        with self._lock:
            meta = self._meta_by_msg.pop(id(full_message), None)
        if live is not None:
            if meta is None:
                live.stream.cancel()
            else:
                live.meta = meta
        if meta is not None:
            self._line_seq += 1
            meta.line_id = f"L{self._line_seq}"
            meta.remaining = len(chunks)
            self._lines[meta.line_id] = meta
            for c in chunks:
                self._chunk_line[id(c)] = meta.line_id
            if live is not None:
                self._live[meta.line_id] = live
            if meta.source == "llm" and not self._stopped:
                # her n-th request starts to play now: at_user_request pop-ups go up with it
                self._send_popups(self._scheduler.on_user_line(self._t_now, meta.text, meta.line_id))
        return chunks

    def _account_chunks(self, state: TauVoiceScreenState, before: Sequence[UserMessage], chunk: UserMessage) -> None:
        queued = {id(c) for c in state.output_streaming_queue}
        touched: list[LineMeta] = []
        lid = self._chunk_line.pop(id(chunk), None)
        if lid is not None and lid in self._lines:
            meta = self._lines[lid]
            start = meta.chunks[-1][2] if meta.chunks else 0
            meta.chunks.append((self._tick_now, start, start + len(chunk.content or "")))
            meta.t_first = self._t_now if meta.t_first is None else meta.t_first
            meta.t_last = self._t_now
            meta.remaining -= 1
            touched.append(meta)
        dropped = []
        for c in before:
            if id(c) in queued or c is chunk:
                continue
            d = self._chunk_line.pop(id(c), None)
            if d is not None and d in self._lines:
                meta = self._lines[d]
                meta.remaining -= 1
                meta.cut = True
                if meta not in touched:
                    touched.append(meta)
                if d not in dropped:
                    dropped.append(d)
        for d in dropped:
            self._cancel_live(d, "cut")
        if dropped:
            self._epoch += 1
            self._event("user_plan_yield", lines=dropped, epoch=self._epoch)
        for meta in touched:
            if meta.remaining <= 0 and not meta.finished and meta.line_id not in self._live:
                self._finish_line(meta)

    def _addition_tag(self, meta: LineMeta) -> dict[str, Any]:
        """``addition_id`` (and how it was matched) for a line that delivers one of the scenario's heard additions,
 from the plan's asides (``RequestTracker.addition_of``); ``addition_id: None`` otherwise."""
        try:
            hit = self._scheduler.requests.addition_of(
                meta.spoken_text or meta.text or "", tuple(getattr(self.plan, "aside_additions", ()) or ()),
                min_coverage=self.settings.popups.request.addition_coverage)
        except Exception as e:  # noqa: BLE001 - a tag is a diagnostic: it never breaks the record
            logger.warning(f"[cuw-user] addition tag failed for {meta.line_id}: {e!r}")
            hit = None
        if not hit:
            return {"addition_id": None}
        return {"addition_id": hit["addition_id"],
                "addition_match": {"aside": hit["aside"], "coverage": hit["coverage"]}}

    def _finish_line(self, meta: LineMeta) -> None:
        meta.finished = True
        if meta.chunks:
            self._t_last_user_line_end = self._t_now
        ref = f"tv:{meta.line_id}"
        if meta.char_times_ms and len(meta.char_times_ms) == len(meta.tts_text):
            self._event(
                "user_tts_alignment", ref=ref, text=meta.tts_text, text_sha=hashlib.sha256(meta.tts_text.encode()).hexdigest(),
                char_times_ms=[list(c) for c in meta.char_times_ms], duration_ms=meta.duration_ms, onset_offset_ms=None,
                leadin_ms=0.0, sha256_audio=meta.sha256_audio,
            )
        self._event(
            "user_line", line_id=meta.line_id, source=meta.source, key=None, beat_id=None,
            text_sha=hashlib.sha256(meta.tts_text.encode()).hexdigest(), text=meta.text, spoken_text=meta.spoken_text,
            chunks=[list(c) for c in meta.chunks], char_times_ms_ref=ref if meta.char_times_ms else None, cut=meta.cut,
            call_id=meta.call_id, vocal_tic=meta.vocal_tic, llm_s=meta.llm_s, tts_s=meta.tts_s, stop_after=meta.stop_after,
            original_text=meta.original_text, snapshot_tick=meta.snapshot_tick,
            speak_tick=meta.chunks[0][0] if meta.chunks else None,
            t_llm_start=meta.t_llm_start, t_llm_end=meta.t_llm_end, t_tts_end=meta.t_tts_end, t_first=meta.t_first,
            hedged=meta.hedged, hedge_winner=meta.hedge_winner, **self._addition_tag(meta),
            **({"streamed": meta.streamed, "stream_note": meta.stream_note, "first_audio_ms": meta.first_audio_ms,
                "tts_total_ms": meta.total_ms, "tts_fallback": meta.fallback, "stream_underruns": meta.underruns}
               if self.tts_streaming else {}),
        )
        if self._stopped:
            return  # lines closed by stop: no request after the episode ended
        if meta.stop_after:
            self._stop_due = True

    # == stop
    def _emit_stop_chunk(self, state: TauVoiceScreenState, action: TurnTakingAction) -> Tuple[UserMessage, TauVoiceScreenState]:
        why = "user_model_down" if self._down is not None else "user_stop"
        chunk = self._apply_chunk_effects(None, state, is_speech=False)
        chunk.content = STOP
        chunk.contains_speech = False
        chunk.turn_taking_action = action
        state.time_since_last_talk += 1
        self._stop_emitted = True
        self._stop_due = False
        if self._end_spec is not None:
            self._request(self.settings.stop.end_beat_id, "end", why, end=self._end_spec)
        self._event("user_plan_stop", t=self._t_now, end_request=self._end_spec is not None, why=why)
        return chunk, state

    def stop(self, participant_chunk: Optional[Message] = None, state: Optional[Any] = None,
             tool_results: Optional[EnvironmentMessage] = None) -> None:
        """End of episode: never waits on an in-flight model call; unfinished lines are logged as cut."""
        self._stopped = True
        for lid in list(self._live):
            self._cancel_live(lid, "call_ended")
        with self._lock:
            pending = list(self._stream_by_msg.values())
            self._stream_by_msg.clear()
        for lv in pending:
            lv.stream.cancel()
        ex = self._user_executor
        if ex is not None:
            ex.shutdown(wait=False, cancel_futures=True)
            self._user_executor = None
        for meta in list(self._lines.values()):
            if not meta.finished:
                meta.cut = True
                self._finish_line(meta)
        for mv in self._timed_moves:  # a point timed into a line the call ended before: logged, never issued
            self._event("user_plan_tool", **{**mv["info"], "issued": False, "timed_by": mv["timed_by"],
                                             "result": {"status": "not_issued", "planned": mv["info"].get("result")}})
        self._timed_moves = []
        self._prompt_log.close()
        self._decision_log.close()
        if self._record_dir is not None:  # silence policy: the record (also in run_meta.json)
            try:
                self._silence.write(self._record_dir)
            except Exception as e:  # noqa: BLE001 - the record must not fail the stop
                logger.error(f"screen user: silence.json not written: {e!r}")
        super().stop(participant_chunk, state, tool_results)


def _spawn(fn: Callable[[], Any]) -> Future:
    """Run ``fn`` on its own daemon thread (a hedged or abandoned model call never holds a worker of the pool)."""
    fut: Future = Future()

    def run() -> None:
        if not fut.set_running_or_notify_cancel():
            return
        try:
            fut.set_result(fn())
        except BaseException as e:  # noqa: BLE001 - handed to the waiter
            fut.set_exception(e)

    threading.Thread(target=copy_context().run, args=(run,), daemon=True, name="voice-user-line").start()
    return fut


def _tool_result_ids(msg: Any) -> set:
    if isinstance(msg, MultiToolMessage):
        return {m.id for m in msg.tool_messages}
    return {getattr(msg, "id", None)}


def _strip_tokens(text: str) -> str:
    for tok in _TOKENS:
        text = text.replace(tok, " ")
    return re.sub(r"\s+", " ", text).strip()


def _jsonable_region(r: Any) -> Any:
    try:
        return asdict(r)
    except TypeError:
        return repr(r)
