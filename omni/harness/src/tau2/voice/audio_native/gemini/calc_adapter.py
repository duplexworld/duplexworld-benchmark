# CalcGeminiAdapter, the calc subclass of the Gemini adapter over the raw wire transport (ADAPTER Sections 1 to 5, 8 to 10)
"""``CalcGeminiAdapter``: the subject side of the CalcWorld pilot on tau-Voice.

A subclass of ``DiscreteTimeGeminiAdapter`` used only by the calc builder . It keeps the tick
template of ``DiscreteTimeAdapter`` (core-a seams) and replaces the SDK provider with
``GeminiWireProvider`` over ``LiveWireSession`` . What it adds, by ADAPTER item:

- G11: ``audio_format`` reaches the base initialiser, so ``bytes_per_tick == 6400`` at 16 kHz PCM16
 with 200 ms ticks; ``StreamingPCMConverter`` passes input through and resamples output once;
 PCM16 pads with ``0x00``.
- G4, G23: the setup is the call's built setup (``AgentSetup``, kept in the record as ``setup_sent.json``)
 sent verbatim; ``live_setup`` carries its sha256; ``validate_for`` and the allowlist check run at
 construction.
- G21: every function call is dispatched on arrival from the receive loop, in array order:
 unknown name -> immediate ``error {unknown_tool}``; host tool -> ``HostToolRouter``; perception
 tool -> ``PerceptionExecutor.submit``; action -> ``lane.submit(ActionRecord(...))`` then the
 interim ack. The call still surfaces in ``TickResult.tool_calls`` with ``dispatched=True``.
- G10: a per-call registry (adapter loop only) with the synchronous sending claim
 (``claim_response``), at most one final per call id, a final waiting at most 1 s for its own ack.
- G28, G7: interim ``queued`` ack SILENT with ``willContinue: true``; finals ``willContinue: false``
 with WHEN_IDLE, agent-cancelled closures SILENT (C9); ``ack_policy = "plain"`` sends no ack and no
 ``willContinue``.
- G20: ``cancel_pending`` through the router; the BLOCKING report, then one SILENT closure per
 action in ``cancelled`` (at once) or ``already_applied`` (when it terminates).
- 8.3 rule 4: a server-cancelled id never gets a response (R-17); ``cancel_after_result`` when the
 final was already claimed; ``cancel_late_unannounced`` when it had started.
- G22: a tick-aligned 24 kHz played-audio log, exactly ``24000 * tick_s`` samples per tick, the raw
 24 kHz chunk split where the 16 kHz cap split it; ``playout_flush`` on ``interrupted``.
- 5.2: user audio in 20 ms packets spread over the Pacer window, never faster than ``1 / (1 -
 max_catchup_frac)`` of real time; the receive window ends ``receive_margin_ms`` before
 ``deadline_mono``; ``TickResult.audio_in`` stamps.
- G26: output transcription released in step with played audio as ``output_transcript_released``
 (control layer only; metrics use offline ASR).
- G27: ``ping_rtt_ms()`` and ``reconnect_for_gate()``.
- G29: ``bind`` before ``connect``; ``disconnect()`` sets ``_closed`` under a lock first, after which
 ``deliver_action_result`` records the call ORPHANED(``session_lost``) without touching the loop.
- the ``screen_text`` setting (``AgentSetup.a11y_push``): the screen text read-out from ``bind(a11y=A11yFeed)``
 is pushed next to the video frames as ``clientContent`` with ``turnComplete: false``
 (``LiveWireSession.send_context_text``), logged as ``a11y_sent`` with every fetch as
 ``a11y_fetch``, and each pushed text saved under ``a11y/`` in the record.

Events (G14, ADAPTER Section 10) are posted to the bound ``EventSink`` with ``source="adapter"`` and
every payload carries ``session_gen``; a copy of each tick's events rides on
``TickResult.server_events``.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import os
import threading
from array import array
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, List, Mapping, Optional, Sequence, Tuple

from loguru import logger

from tau2.config import DEFAULT_AUDIO_NATIVE_TICK_TIMEOUT_BUFFER
from tau2.data_model.audio import AudioEncoding, AudioFormat
from tau2.data_model.message import ToolCall
from tau2.data_model.usage import UsageRecord
from tau2.domains.calc import interfaces as calc_if
from tau2.environment.tool import Tool
from tau2.orchestrator.calc_types import Actor
from tau2.voice.audio_native.adapter import DiscreteTimeAdapter, silence_byte_for
from tau2.voice.audio_native.audio_converter import StreamingPCMConverter
from tau2.voice.audio_native.gemini.discrete_time_adapter import (
    DiscreteTimeGeminiAdapter,
)
from tau2.voice.audio_native.gemini.events import (
    GeminiAudioDeltaEvent,
    GeminiFunctionCallDoneEvent,
    GeminiInterruptionEvent,
    GeminiTextDeltaEvent,
    GeminiToolCallCancellationEvent,
    GeminiUsageEvent,
)
from tau2.voice.audio_native.gemini.host_tools import HostToolOutcome, action_target
from tau2.voice.audio_native.gemini.live_config import (
    MEDIA_RESOLUTIONS,
    SCHEDULING_VALUES,
    BundleSetup,
    model_caps,
    validate_for,
)
from tau2.voice.audio_native.gemini.wire_provider import (
    GeminiSessionError,
    GeminiWireProvider,
    StampedEvent,
)
from tau2.voice.audio_native.gemini.wire_session import SendRefused, SetupResult
from tau2.voice.audio_native.tick_result import TickResult, UtteranceTranscript
from tau2.worlds import tool_caps as _tool_caps  # the two tool-call caps

__all__ = [
    "CALC_AUDIO_FORMAT",
    "DEFAULT_ENDPOINT",
    "DEFAULT_MODEL",
    "AGENT_PLAYED_24K_RELPATH",
    "ACK_DETAIL",
    "CANCELLED_DETAIL",
    "ALREADY_APPLIED_DETAIL",
    "FROZEN_DETAIL",
    "ADAPTER_EVENT_KINDS",
    "CONTROL_ONLY_EVENT_KINDS",
    "RegistryState",
    "CallEntry",
    "GeminiSetupRejected",
    "GeminiSessionError",
    "CalcGeminiAdapter",
]

CALC_AUDIO_FORMAT = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=16000)
DEFAULT_ENDPOINT = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
DEFAULT_MODEL = "gemini-3.8-live"
# ArtifactWriter path of the raw 24 kHz played log; the harness wraps it as audio/agent_played_24k.wav
AGENT_PLAYED_24K_RELPATH = "audio/agent_played_24k.pcm"
_GEMINI_INPUT_RATE = 16000
_GEMINI_OUTPUT_RATE = 24000

# Wire texts, verbatim from ADAPTER Sections 8.3 and 11.
ACK_DETAIL = (
    "Queued, not started; the sheet is unchanged. A second result for this call will say "
    "completed, failed or cancelled."
)
CANCELLED_DETAIL = "Cancelled before it started. Nothing was changed."
ALREADY_APPLIED_DETAIL = (
    "This action had already started when you cancelled, so its change is in the sheet. "
    "Nothing was undone."
)
FROZEN_DETAIL = "The call has ended; nothing was changed."
# A world with its own VM-side ops (desktop.app_ops, ComputerUseWorld HARNESS_BRIDGE.md slice 2): the same
# texts with "the app" for "the sheet", since its tools reach many apps. Calc worlds keep the texts above.
WORLD_ACK_DETAIL = (
    "Queued, not started; the app is unchanged. A second result for this call will say "
    "completed, failed or cancelled."
)
WORLD_ALREADY_APPLIED_DETAIL = (
    "This action had already started when you cancelled, so its change is in the app. "
    "Nothing was undone."
)
# calc_ops error codes to a sentence (never a cell value, invariant I-6); 11(d) gives sheet_exists.
_FAILED_SENTENCES: dict[str, str] = {
    "sheet_exists": "A sheet with that name already exists.",
    "bad_argument": "An argument was not valid.",
    "too_large": "The range is too large for one action.",
    "not_found": "The sheet or range was not found.",
    "not_visible": "The target is not visible.",
    "busy": "The spreadsheet was busy.",
    "edit_in_progress": "A cell is being edited in the spreadsheet.",
    "formula syntax error": "A formula could not be parsed.",
    "lane_full": "Too many actions are waiting.",
    "lane_error": "The action could not be queued.",
}
# ComputerUseWorld charts: the fields of a chart op's calc_ops reply that its completed result carries
#. Cell values never travel (I-6): list_charts drops categories,
# series names and point labels, set_data_point_color its label. Other ops keep the four-key body.
CHART_RESULT_KEYS: dict[str, tuple[str, ...]] = {
    "insert_chart": ("chart_name",),
    "set_chart_title": ("chart_name", "title"),
    "set_chart_type": ("chart_name", "chart_type"),
    "set_series_color": ("chart_name", "series_index", "color"),
    "set_data_point_color": ("chart_name", "series_index", "point_index", "color"),
    "set_axis_titles": ("chart_name", "x_title", "y_title"),
    "delete_chart": ("chart_name",),
    "list_charts": ("charts",),
}
_CHART_CELL_VALUE_KEYS = ("categories", "label")


def _strip_cell_values(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {k: _strip_cell_values(v) for k, v in obj.items() if k not in _CHART_CELL_VALUE_KEYS}
        if "values" in out and "index" in out:  # a series: keep its range and colour, not its header text
            out.pop("name", None)
        return out
    if isinstance(obj, list):
        return [_strip_cell_values(v) for v in obj]
    return obj


def chart_result_fields(name: str, args: Any, result: Any) -> dict[str, Any]:
    """The extra completed-result fields of a chart op (sheet from its arguments)."""
    out: dict[str, Any] = {"sheet": (args or {}).get("sheet")}
    res = result if isinstance(result, dict) else {}
    for key in CHART_RESULT_KEYS.get(name, ()):
        if key in res:
            out[key] = _strip_cell_values(res[key])
    return out


# agent.tool_error_detail: calc_ops messages without a stable prefix, to a code
_UNPREFIXED_ERROR_CODES: tuple[tuple[str, str], ...] = (
    ("no sheet named", "not_found"),
    ("already exists", "sheet_exists"),
    ("not open; open spreadsheets", "not_found"),
    ("unknown op", "bad_argument"),
)
A11Y_TOOL_RESPONSE_QUIET_S = 2.0  # no read-out push within 2 s of a tool response 
TOOL_ERROR_TEXT_MAX = 300  # characters of calc_ops's own message kept in a failed reply

# ADAPTER Section 10 event kinds this adapter posts (plus callback_error and no_server_id).
ADAPTER_EVENT_KINDS: frozenset[str] = frozenset(
    {
        "live_setup",
        "frame_sent",
        "tool_call",
        "tool_ack_sent",
        "tool_result_sent",
        "tool_result_suppressed",
        "tool_call_cancellation",
        "cancel_late_unannounced",
        "cancel_pending",
        "cancel_after_result",
        "cancel_unknown_id",
        "perception",
        "perception_image_orphaned",
        "server_interrupted",
        "playout_flush",
        "voice_activity",
        "generation_complete",
        "turn_complete",
        "input_transcript",
        "output_transcript",
        "output_transcript_released",
        "usage",
        "go_away",
        "resumption_update",
        "disconnect",
        "session.reconnect",
        "ping_rtt",
        "tool_unknown",
        "callback_error",
        "no_server_id",
        # ComputerUseWorld S3, S4 screen text read-out
        "a11y_fetch",
        "a11y_sent",
        "a11y_skipped",
        # Live context compression seen in usageMetadata
        "context_compressed",
        # the agent opens the call (tau2.opening)
        "agent_kickoff",
        "agent_greeting",
    }
)
# Gemini's own transcripts: logged, and the released one feeds control decisions only (R-5).
# Metrics never read these kinds (METRICS Section 1.2; test_metrics_ignore_transcription).
CONTROL_ONLY_EVENT_KINDS: frozenset[str] = frozenset(
    {"input_transcript", "output_transcript", "output_transcript_released"}
)

_FROM_SETUP: Any = object()  # sentinel: take the value from the agent setup
_PENDING = frozenset({"QUEUED", "STARTED"})
_EFFECT_STATES = frozenset({"COMPLETED", "FAILED", "CANCEL_LATE"})
_REQUIRED_SETUP_FIELDS = (
    "label",
    "bundle_setup",
    "frames_enabled",
    "perception_tools",
    "action_tools",
    "host_tools",
    "ack_policy",
    "delivery_path",
    "path_f_variant",
    "perception_behavior",
    "perception_scheduling",
)


def _name(value: Any) -> Optional[str]:
    """Enum or str to its plain value (lane states, actors, cancel sources)."""
    if value is None:
        return None
    return value.value if isinstance(value, Enum) else str(value)


# the agent-opens kickoff waits for the first frame, but no later than this tick (2 s at 200 ms)
KICKOFF_LATEST_TICK = 10

class RegistryState(str, Enum):
    """Per-call registry states (ADAPTER 8.1); values equal names.

 ``ISSUED -> ACK_SENDING -> ACKED -> FINAL_PENDING -> FINAL_SENDING -> FINAL_SENT``, or terminal
 ``SERVER_CANCELLED``, ``ORPHANED``, ``SUPPRESSED{reason}``. FINAL_PENDING: a final is owed and
 waiting (for its ack, or reserved by the ``cancel_pending`` that will send its closure); the
 claim moves it to FINAL_SENDING. ``CANCEL_AFTER_RESULT`` is an event, not a state.
 """

    ISSUED = "ISSUED"
    ACK_SENDING = "ACK_SENDING"
    ACKED = "ACKED"
    FINAL_PENDING = "FINAL_PENDING"
    FINAL_SENDING = "FINAL_SENDING"
    FINAL_SENT = "FINAL_SENT"
    SERVER_CANCELLED = "SERVER_CANCELLED"
    ORPHANED = "ORPHANED"
    SUPPRESSED = "SUPPRESSED"


_NO_RESPONSE_STATES = frozenset(
    {RegistryState.SERVER_CANCELLED, RegistryState.ORPHANED, RegistryState.SUPPRESSED}
)
_FINAL_STATES = frozenset(
    {RegistryState.FINAL_PENDING, RegistryState.FINAL_SENDING, RegistryState.FINAL_SENT}
)


@dataclass(eq=False)
class CallEntry:
    """One function call in the registry (ADAPTER 8.1, 8.2). Touched on the adapter loop only."""

    call_id: str
    gemini_id: str
    name: str
    args: dict
    tool_class: str  # action | host | perception | unknown
    behavior: Optional[str]
    t_issued: float
    session_gen: int
    state: RegistryState = RegistryState.ISSUED
    reason: Optional[str] = None
    lane_rec: Any = None
    action_id: Optional[str] = None
    ack_state: Optional[str] = None  # sending | sent | refused | failed
    ack_done: Optional[asyncio.Event] = None
    t_ack_claim: Optional[float] = None
    t_result_sent: Optional[float] = None
    t_send_return: Optional[float] = None
    final_status: Optional[str] = None
    closure_mode: Optional[str] = None  # cancelled | already_applied
    closure_owner: Optional[str] = None
    duplicate_of: Optional[str] = None
    image_on_wire: bool = False
    image_frame: Any = None
    suppressed_kinds: set = field(default_factory=set)  # "ack" / "final" already logged
    cancel_late_logged: bool = False


class NoSDKProvider(AttributeError, RuntimeError):
    """``CalcGeminiAdapter.provider`` does not exist . An AttributeError too, so the vendor
 ``hasattr(adapter, "provider")`` probe in ``FullDuplexOrchestrator._finalize`` reads it as absent."""


class GeminiSetupRejected(RuntimeError):
    """The Live server did not accept the setup (P0 failure on this machine)."""

    def __init__(self, result: SetupResult):
        super().__init__(
            f"Gemini Live rejected the setup (code {result.close_code}): {result.close_reason}"
        )
        self.result = result


@dataclass
class _PerceptionResult:
    call_id: str
    name: str
    response: dict
    image_jpeg: Optional[bytes]
    image_slot_t: Optional[float]
    path: str
    timings: dict = field(default_factory=dict)


class CalcGeminiAdapter(DiscreteTimeGeminiAdapter):
    """Gemini 3.8 Live for the calc domain over ``LiveWireSession`` (ADAPTER Sections 1 to 5, 8 to 10).

 Construction (ADAPTER Section 2 step 3)::

 adapter = CalcGeminiAdapter(tick_duration_ms=200, audio_format=AudioFormat(PCM_S16LE, 16000),
 agent_setup=agent_setup, send_audio_instant=False, transport="wire")
 adapter.bind(lane=lane, router=HostToolRouter(lane, agent_setup.host_tools), perception=executor,
 sender=frame_sender, clock=clock, sink=inbox)
 agent = DiscreteTimeAudioNativeAgent(..., adapter=adapter, owns_adapter=True)

 Args:
 tick_duration_ms: tick length (200 in the pilot).
 audio_format: the external format; must be 16 kHz mono PCM16 (G11).
 agent_setup: an ``AgentSetup`` (ADAPTER Section 4); read through the attributes in
 ``_REQUIRED_SETUP_FIELDS``; its ``bundle_setup()`` is the setup sent.
 send_audio_instant: False paces 20 ms packets (the pilot); True sends one packet per tick.
 transport: only ``"wire"``.
 endpoint, model, api_key, api_key_env: the Live endpoint and model; the key comes from
 ``api_key`` or the environment variable ``api_key_env`` at ``connect`` (never logged).
 chunk_ms: user audio packet length (``live.chunk_ms``).
 receive_margin_ms, max_catchup_frac: ``pacing.receive_margin_ms`` and
 ``pacing.max_catchup_frac`` (ADAPTER 5.2).
 open_timeout_s, setup_timeout_s, ping_interval_s, ping_timeout_s, close_timeout_s: transport.
 ack_wait_s: how long a final waits for its own ack (ADAPTER 8.2: 1 s).
 perception_media_resolution: per-message ``mediaResolution`` on path V images (7.5), or
 None when PV1 shows the override is ignored. Default: the agent setup's
 ``perception_media_resolution`` if it has one, else ``MEDIA_RESOLUTION_HIGH``.
 mirror_scheduling_in_response: also write ``scheduling`` inside ``response`` (decisions.json
 ``mirror_scheduling_in_response``, probe P3; ADAPTER 12.1). Default: FunctionResponse
 level only.
 tool_error_detail: ``agent.tool_error_detail``: a failed action's reply maps calc_ops messages
 without a prefix to a reason code ("no sheet named" is ``not_found``) and quotes calc_ops's own
 message in ``detail``. False keeps the fixed sentences.
 """

    def __init__(
        self,
        tick_duration_ms: int = 200,
        audio_format: Optional[AudioFormat] = None,
        agent_setup: Any = None,
        send_audio_instant: bool = False,
        transport: str = "wire",
        *,
        endpoint: str = DEFAULT_ENDPOINT,
        model: str = DEFAULT_MODEL,
        api_key: Optional[str] = None,
        api_key_env: str = "GEMINI_API_KEY",
        chunk_ms: int = 20,
        receive_margin_ms: float = 5.0,
        max_catchup_frac: float = 0.05,
        open_timeout_s: float = 20.0,
        setup_timeout_s: float = 10.0,
        ping_interval_s: float = 20.0,
        ping_timeout_s: float = 20.0,
        close_timeout_s: float = 5.0,
        ack_wait_s: float = 1.0,
        perception_media_resolution: Any = _FROM_SETUP,
        mirror_scheduling_in_response: bool = False,
        tool_error_detail: bool = False,
        repeat_guard: str = "off",  # X4: off | heard_note (agent.repeat_guard)
        world_ops: Any = None,  # the compiler's world ops (desktop.app_ops): receipts and neutral texts
        tool_caps: Any = None,  # a tool_caps.ToolCapLimits; None: no tool-call caps (tests)
    ):
        if transport != "wire":
            raise ValueError(
                f"CalcGeminiAdapter supports only transport='wire', got {transport!r}"
            )
        if agent_setup is None:
            raise ValueError("CalcGeminiAdapter needs agent_setup= (an AgentSetup)")
        audio_format = audio_format or CALC_AUDIO_FORMAT
        if (
            audio_format.encoding != AudioEncoding.PCM_S16LE
            or audio_format.channels != 1
            or audio_format.sample_rate != _GEMINI_INPUT_RATE
        ):
            raise ValueError(
                f"CalcGeminiAdapter needs 16 kHz mono PCM16 (ADAPTER G11), got {audio_format}"
            )
        if chunk_ms <= 0 or receive_margin_ms < 0 or not 0 <= max_catchup_frac < 1:
            raise ValueError(
                "chunk_ms > 0, receive_margin_ms >= 0, 0 <= max_catchup_frac < 1"
            )
        if perception_media_resolution is _FROM_SETUP:
            # AgentSetup.perception_media_resolution (decisions.json, PV1); HIGH by default (7.5)
            perception_media_resolution = getattr(
                agent_setup, "perception_media_resolution", "MEDIA_RESOLUTION_HIGH"
            )
        if perception_media_resolution is not None and (
            perception_media_resolution not in MEDIA_RESOLUTIONS
        ):
            raise ValueError(f"unknown mediaResolution {perception_media_resolution!r}")
        missing = [f for f in _REQUIRED_SETUP_FIELDS if not hasattr(agent_setup, f)]
        if missing:
            raise TypeError(f"agent_setup lacks AgentSetup fields {missing}")

        # [ADAPTER G11] the base initialiser must receive the format; vendor GA:127 does not forward it
        ga_params = inspect.signature(DiscreteTimeGeminiAdapter.__init__).parameters
        ga_kwargs: dict[str, Any] = dict(
            send_audio_instant=send_audio_instant,
            model=model,
            reasoning_effort=None,  # 3.8 rejects thinkingConfig (ADAPTER G2)
            input_sample_rate=_GEMINI_INPUT_RATE,
        )
        if "audio_format" in ga_params:
            super().__init__(tick_duration_ms, audio_format=audio_format, **ga_kwargs)
        else:
            super().__init__(tick_duration_ms, **ga_kwargs)
            DiscreteTimeAdapter.__init__(
                self,
                tick_duration_ms,
                audio_format=audio_format,
                send_audio_instant=send_audio_instant,
            )
        # the harness Pacer owns pacing (R-15, ADAPTER 5.2)
        self.realtime_pacing = False
        self._audio_converter = StreamingPCMConverter(
            input_sample_rate=_GEMINI_INPUT_RATE,
            output_sample_rate=_GEMINI_OUTPUT_RATE,
            external_sample_rate=audio_format.sample_rate,
        )
        self._chunk_ms = chunk_ms
        self._chunk_size = int(_GEMINI_INPUT_RATE * 2 * chunk_ms / 1000)
        self._receive_margin_s = receive_margin_ms / 1000.0
        self._max_catchup_frac = max_catchup_frac
        samples24 = _GEMINI_OUTPUT_RATE * tick_duration_ms / 1000
        if samples24 != int(samples24):
            raise ValueError(
                f"tick_duration_ms {tick_duration_ms} gives no whole 24 kHz sample count"
            )
        self.played_samples_per_tick = int(samples24)

        # the agent setup, the setup sent and the allowlist (G4, G19, G23)
        self._agent = agent_setup
        self._setup: BundleSetup = agent_setup.bundle_setup()
        validate_for(
            self._setup.message(),
            model_caps(model),
            expected_model=model,
            video_enabled=bool(agent_setup.frames_enabled),
        )
        self._action_tools = frozenset(agent_setup.action_tools)
        self._host_tools = frozenset(agent_setup.host_tools)
        self._perception_tools = frozenset(agent_setup.perception_tools)
        allowlist = self._action_tools | self._host_tools | self._perception_tools
        declared = self._setup.tool_names()
        if declared != allowlist:
            raise ValueError(
                f"{agent_setup.label}: allowlist differs from {self._setup.path.name}: "
                f"only in the allowlist {sorted(allowlist - declared)}, only in the setup {sorted(declared - allowlist)}"
            )
        self._behaviors = self._setup.behaviors()
        for tool in self._host_tools | self._perception_tools:
            if self._behaviors.get(tool) != agent_setup.perception_behavior:
                raise ValueError(
                    f"{tool} is declared {self._behaviors.get(tool)} in {self._setup.path.name} but "
                    f"agent_setup.perception_behavior is {agent_setup.perception_behavior} (ADAPTER 7.6)"
                )
        self._send_scheduling = model_caps(model).scheduling  # False: scheduling is never put on the wire
        if agent_setup.perception_behavior == "NON_BLOCKING" and self._send_scheduling and (
            agent_setup.perception_scheduling not in SCHEDULING_VALUES
        ):
            raise ValueError(
                "NON_BLOCKING perception needs agent_setup.perception_scheduling (ADAPTER 7.6)"
            )
        if agent_setup.ack_policy not in ("interim_ack", "plain"):
            raise ValueError(f"unknown ack_policy {agent_setup.ack_policy!r}")
        if agent_setup.delivery_path not in ("V", "F") or agent_setup.path_f_variant not in (
            "plain",
            "ref",
        ):
            raise ValueError(
                "delivery_path must be V or F and path_f_variant plain or ref"
            )

        self._endpoint = endpoint
        self._api_key = api_key
        self._api_key_env = api_key_env
        self._session_kwargs = dict(
            open_timeout_s=open_timeout_s,
            setup_timeout_s=setup_timeout_s,
            ping_interval_s=ping_interval_s,
            ping_timeout_s=ping_timeout_s,
            close_timeout_s=close_timeout_s,
            mirror_scheduling=mirror_scheduling_in_response,
            allow_scheduling=model_caps(model).scheduling,
        )
        self._close_timeout_s = close_timeout_s
        self._ack_wait_s = ack_wait_s
        self._perception_media_resolution = perception_media_resolution
        self._tool_error_detail = bool(tool_error_detail)
        self._world_ops = world_ops  # None for calc_ops worlds: every reply stays as it was
        # X4: with heard_note, a tool reply that makes the model speak carries what the user already heard
        from tau2.domains.calc.repeats import REPEAT_GUARDS

        if repeat_guard not in REPEAT_GUARDS:
            raise ValueError(f"repeat_guard must be one of {REPEAT_GUARDS}, got {repeat_guard!r}")
        self._repeat_guard = repeat_guard
        self._heard_text = ""  # the agent's output transcript since the user last spoke

        # binding (G29)
        self._bound = False
        self._lane: Any = None
        self._router: Any = None
        self._perception: Any = None
        self._sender: Any = None
        self._clock: Any = None
        self._sink: Any = None
        self._artifacts: Any = None
        self._record_factory: Optional[Callable[..., Any]] = None

        # lifecycle
        self.wire: Optional[GeminiWireProvider] = None
        self._closed = False
        self._closed_lock = threading.Lock()
        self._orphaned_after_close: list[dict[str, Any]] = []
        self._flags: set[str] = set()
        self.setup_result: Optional[SetupResult] = None

        # registry (G10), loop thread only
        self._registry: dict[str, CallEntry] = {}
        self._by_gemini: dict[tuple[int, str], str] = {}
        self._tasks: set[asyncio.Task] = set()
        self.server_epoch = 0

        # per-tick records, attached to the next TickResult
        self._events_since_tick: list[dict[str, Any]] = []
        self._cancellations_since_tick: list[dict[str, Any]] = []
        self._frames_since_tick: list[dict[str, Any]] = []
        self._perception_since_tick: list[dict[str, Any]] = []

        # played-audio log (G22) and transcript release (G26)
        self._buffered_raw24: List[Tuple[bytes, Optional[str]]] = []
        self._tick_raw24: List[Tuple[bytes, Optional[str]]] = []
        self._played_carry24 = b""
        self._played24_total = 0
        self.last_played_24k = b""
        self._tick_interrupt: Optional[tuple[float, Optional[str]]] = None
        self._tick_skipped24 = 0
        self._tick_discarded24 = 0
        self._release_snapshot: dict[str, int] = {}
        self._release_t: Optional[float] = None

        # the two tool-call caps (tau2.worlds.tool_caps), counted at toolCall arrival
        self._tool_caps: Optional[_tool_caps.ToolCapCounter] = (
            _tool_caps.ToolCapCounter(tool_caps) if tool_caps is not None else None
        )
        self._tool_cap_end: Optional[dict[str, Any]] = None

        # the agent opens the call (tau2.opening): kickoff once after the first frame, then its greeting is logged
        self._kickoff_text: Optional[str] = getattr(agent_setup, "kickoff_text", None)
        self._greeting_expected: Optional[str] = getattr(agent_setup, "greeting_expected", None)
        self._kickoff_t: Optional[float] = None
        self._any_frame_sent = False
        self._greeting_done = self._kickoff_text is None
        self._greeting_text = ""
        self._greeting_first_audio: Optional[float] = None
        # scripted opening (tau2.opening.ScriptedGreeting): the agent's recorded greeting is
        # fed in at the first tick as its first turn, through the wire's own message path; no kickoff is sent
        self._scripted: Any = None
        self._scripted_t0: Optional[float] = None
        if getattr(agent_setup, "greeting_mode", None) == "scripted":
            from tau2.opening import ScriptedGreeting

            self._scripted = ScriptedGreeting(self._greeting_expected or "", getattr(agent_setup, "greeting_wav"))

        # the screen_text setting: the screen text read-out push
        self._a11y_on = bool(getattr(agent_setup, "a11y_push", False))
        from tau2.domains.calc.a11y import DEFAULT_PUSH_POLICY, PUSH_POLICIES

        self._a11y_policy = str(getattr(agent_setup, "a11y_push_policy", None) or DEFAULT_PUSH_POLICY)
        if self._a11y_policy not in PUSH_POLICIES:
            raise ValueError(
                f"a11y_push_policy must be one of {PUSH_POLICIES}, got {self._a11y_policy!r}"
            )
        self._a11y: Any = None
        self._a11y_started = False
        self._a11y_seq = 0
        self._user_speaking = False  # server voiceActivity START..END
        self._agent_turn_open = False  # model audio since the last turn end
        # per_user_turn gates (fix after froze): one push per user turn, none once the
        # model has started its reply, none while a call is pending or within 2 s of a tool response
        self._user_turn = 0
        self._a11y_turn_pushed = False
        self._reply_started = False
        self._t_last_tool_response: Optional[float] = None
        self._a11y_last_skip: Optional[tuple] = None
        # context compression watch, from the setup sent
        cwc = dict(self._setup.message()["setup"].get("contextWindowCompression") or {})
        self._cwc_trigger = cwc.get("triggerTokens")
        self._cwc_target = (cwc.get("slidingWindow") or {}).get("targetTokens")
        self._ctx_peak: Optional[int] = None

    # ================================================================== configuration helpers
    @staticmethod
    def config_kwargs(cfg: Any) -> dict[str, Any]:
        """Constructor keyword arguments from a loaded ``CalcConfig`` (``live``, ``pacing``, ``agent``).

 Raises:
 ValueError: ``live.transport`` is not ``wire`` or ``live.reasoning_effort`` is set (3.8
 rejects thinkingConfig, ADAPTER G2).
 """
        live = cfg.calc.live
        pacing = cfg.calc.pacing
        if live.transport != "wire":
            raise ValueError(f"live.transport must be 'wire', got {live.transport!r}")
        _caps = model_caps(live.model)  # 3.8 rejects thinkingConfig; gemini-4-live needs a level
        if _caps.thinking == "omit" and live.reasoning_effort is not None:
            raise ValueError(
                "live.reasoning_effort must be null for gemini-3.8-live (ADAPTER G2)"
            )
        if _caps.thinking == "level" and live.reasoning_effort not in _caps.thinking_levels:
            raise ValueError(
                f"live.reasoning_effort must be one of {list(_caps.thinking_levels)} for {live.model} (sent as thinkingLevel)"
            )
        return dict(
            endpoint=live.endpoint,
            model=live.model,
            api_key_env=live.api_key_env,
            chunk_ms=live.chunk_ms,
            open_timeout_s=live.open_timeout_s,
            setup_timeout_s=live.setup_timeout_s,
            ping_interval_s=live.ping_interval_s,
            ping_timeout_s=live.ping_timeout_s,
            close_timeout_s=live.close_timeout_s,
            receive_margin_ms=pacing.receive_margin_ms,
            max_catchup_frac=pacing.max_catchup_frac,
            tool_error_detail=bool(cfg.calc.agent.tool_error_detail),
            repeat_guard=str(cfg.calc.agent.repeat_guard),  # X4
            tool_caps=CalcGeminiAdapter.tool_cap_limits(cfg),
        )

    @staticmethod
    def tool_cap_limits(cfg: Any) -> Any:
        """the call's tool-call caps, from the ``tool_caps`` block of the world.yaml the
 config was loaded from (the harness defaults when the block is absent or the config has no source file)."""
        from pathlib import Path

        src = getattr(cfg, "source_path", None)
        if src is None:
            return _tool_caps.limits_from(None)
        return _tool_caps.limits_for_world(Path(src).resolve().parents[1])

    # ================================================================== tool-call caps
    @property
    def tool_cap_end(self) -> Optional[dict[str, Any]]:
        """The overall cap's firing (``{cap, tool, limit, n, t}``) once the call must end, else None. The runtime
 reads it every tick and ends the call with end reason ``tool_cap``."""
        return self._tool_cap_end

    def tool_caps_snapshot(self) -> Optional[dict[str, Any]]:
        """Per-tool counts, refusals and each cap's firing, for the call's records (None without caps)."""
        return self._tool_caps.snapshot() if self._tool_caps is not None else None

    def _admit_tool_call(self, entry: "CallEntry", se: "StampedEvent") -> bool:
        """Count one agent tool call against the caps; True when it may run. A refused call is answered with the
 refusal receipt; the call over the overall cap is not executed or answered, and the call ends."""
        counter = self._tool_caps
        if counter is None:
            return True
        verdict = counter.admit(entry.name, se.t_mono)
        if verdict in (_tool_caps.RUN, _tool_caps.UNCOUNTED):
            return True
        entry.ack_done.set()
        if verdict == _tool_caps.REFUSE:
            limit = counter.limits.limit_for(entry.name)
            self._emit(
                "tool_cap_refused",
                se.t_mono,
                {"call_id": entry.call_id, "name": entry.name, "limit": limit, "n": counter.counts[entry.name]},
                session_gen=se.session_gen,
            )
            self._spawn(
                self._send_response(
                    entry,
                    "error",
                    {
                        "status": "failed",
                        "action": entry.name,
                        "reason": "tool_limit",
                        "detail": _tool_caps.refusal_text(entry.name, limit),
                    },
                    will_continue=None,
                    scheduling=None,
                    path="error",
                )
            )
            return False
        # END: the overall cap; the call ends at the runtime's next tick, as at the time cap
        entry.state = RegistryState.SUPPRESSED
        entry.reason = "tool_cap"
        first = self._tool_cap_end is None
        if first:
            self._tool_cap_end = dict(counter.ended or {})
            self._emit(
                "tool_cap_reached",
                se.t_mono,
                {"call_id": entry.call_id, **self._tool_cap_end, "snapshot": counter.snapshot()},
                session_gen=se.session_gen,
            )
        return False

    # ================================================================== state
    @property
    def provider(self) -> Any:
        """The SDK provider is never used for calc ; the transport is ``self.wire``."""
        raise NoSDKProvider(
            "CalcGeminiAdapter has no SDK provider; use .wire (GeminiWireProvider)"
        )

    @property
    def agent_setup(self) -> Any:
        return self._agent

    @property
    def setup(self) -> BundleSetup:
        return self._setup

    @property
    def is_bound(self) -> bool:
        return self._bound

    @property
    def is_connected(self) -> bool:
        return (
            self._connected
            and not self._closed
            and self._bg_loop.is_running
            and self.wire is not None
            and self.wire.is_connected
        )

    @property
    def session_gen(self) -> int:
        return self.wire.session_gen if self.wire is not None else 0

    @property
    def setup_sha256(self) -> Optional[str]:
        return self.wire.session.setup_sha256 if self.wire is not None else None

    @property
    def episode_flags(self) -> frozenset[str]:
        """Episode-level flags (``no_server_id`` when 3.8 sent a call without an id, 8.3 rule 7)."""
        return frozenset(self._flags)

    @property
    def orphaned_after_close(self) -> list[dict[str, Any]]:
        """Lane results that arrived after ``disconnect()`` (ORPHANED ``session_lost``), oldest first."""
        with self._closed_lock:
            return list(self._orphaned_after_close)

    def registry_state(self, call_id: str) -> Optional[str]:
        """Registry state of a call (``RegistryState`` value), or None. Read it from the adapter loop."""
        entry = self._registry.get(call_id)
        return None if entry is None else entry.state.value

    def _now(self) -> float:
        return float(self._clock.now())

    # ================================================================== bind (G29)
    def bind(
        self,
        *,
        lane: Any,
        router: Any,
        perception: Any,
        sender: Any,
        clock: Any,
        sink: Any,
        record_factory: Optional[Callable[..., Any]] = None,
        artifacts: Any = None,
        a11y: Any = None,
    ) -> None:
        """Late binding of the harness parts (ADAPTER Section 2 step 4, harness B7).

 Registers ``deliver_action_result`` and the sender's ``notify_completed`` with
 ``lane.on_terminal``, in that order; the harness registers its inbox post before calling
 ``bind`` and its geometry and region refreshes after it (C-7 order).

 Args:
 lane, router, clock, sink: InputLane, HostToolRouter, EpisodeClock, EventSink.
 perception: PerceptionExecutor; None only for a call without perception tools.
 sender: AgentFrameSender; None only for a call without frames and without path V images.
 record_factory: builds the lane's ``ActionRecord`` from keyword arguments; defaults to
 ``tau2.orchestrator.action_executor.ActionRecord``.
 artifacts: ArtifactWriter that receives every tick's played 24 kHz samples
 (``AGENT_PLAYED_24K_RELPATH``, mode ``pcm_append``); None keeps them only on
 ``last_played_24k``.
 a11y: ``tau2.domains.calc.a11y.A11yFeed`` for a call with the ``screen_text`` setting;
 required there and refused on every other call.

 Raises:
 RuntimeError: already bound or connected, or no ActionRecord class available.
 TypeError: a part does not satisfy its ``interfaces.py`` protocol, or the router's tool
 names differ from the call's host tools.
 """
        if self._bound or self._connected:
            raise RuntimeError("bind() runs once, before connect()")
        problems = []
        checks = [
            ("lane", lane, calc_if.InputLane),
            ("router", router, calc_if.HostToolRouter),
            ("clock", clock, calc_if.EpisodeClock),
            ("sink", sink, calc_if.EventSink),
        ]
        needs_perception = bool(self._perception_tools)
        # only path V images need the sender; AOR's text read_cells does not (the runtime refuses a sender there)
        from tau2.voice.audio_native.gemini.arms import IMAGE_PERCEPTION_TOOLS

        needs_sender = bool(self._agent.frames_enabled) or (
            bool(frozenset(self._perception_tools) & IMAGE_PERCEPTION_TOOLS)
            and self._agent.delivery_path == "V"
        )
        if perception is not None or needs_perception:
            checks.append(("perception", perception, calc_if.PerceptionExecutor))
        if sender is not None or needs_sender:
            checks.append(("sender", sender, calc_if.AgentFrameSender))
        if artifacts is not None:
            checks.append(("artifacts", artifacts, calc_if.ArtifactWriter))
        for label, obj, proto in checks:
            if obj is None or not isinstance(obj, proto):
                problems.append(f"{label} does not satisfy interfaces.{proto.__name__}")
        if router is not None and isinstance(router, calc_if.HostToolRouter):
            if frozenset(router.names) != self._host_tools:
                problems.append(
                    f"router names {sorted(router.names)} differ from the host tools {sorted(self._host_tools)}"
                )
        # the read-out feed exactly when the call pushes it
        if self._a11y_on and a11y is None:
            problems.append(f"{self._agent.label} has screen_text on; pass bind(a11y=A11yFeed)")
        if a11y is not None and not self._a11y_on:
            problems.append(f"{self._agent.label} has screen_text off; refusing an a11y feed")
        if a11y is not None:
            missing_api = [
                m
                for m in ("start", "stop", "take_new", "mark_sent", "drain_fetches")
                if not callable(getattr(a11y, m, None))
            ]
            if missing_api:
                problems.append(f"a11y feed lacks {missing_api}")
        if problems:
            raise TypeError("CalcGeminiAdapter.bind: " + "; ".join(problems))
        if record_factory is None:
            try:
                from tau2.orchestrator.action_executor import ActionRecord
            except ImportError as e:
                raise RuntimeError(
                    "tau2.orchestrator.action_executor.ActionRecord is not importable; "
                    "pass record_factory= to bind()"
                ) from e
            record_factory = ActionRecord
        self._lane = lane
        self._router = router
        self._perception = perception
        self._sender = sender
        self._clock = clock
        self._sink = sink
        self._artifacts = artifacts
        self._record_factory = record_factory
        self._a11y = a11y
        lane.on_terminal(
            self.deliver_action_result, name="adapter.deliver_action_result"
        )
        if sender is not None:
            lane.on_terminal(self._notify_sender, name="sender.notify_completed")
        self._bound = True

    # ================================================================== connect, disconnect (G4, G23, G29)
    def connect(
        self,
        system_prompt: str,
        tools: List[Tool],
        vad_config: Any = None,
        modality: str = "audio",
    ) -> None:
        """Open the Live session with the call's built setup, verbatim (G4).

 ``system_prompt`` and ``tools`` from the agent are not sent: the setup carries the call's prompt and
 declarations, so nothing can drift from the bytes the record keeps.

 Raises:
 RuntimeError: not bound, closed, already connected, or no API key.
 GeminiSetupRejected: the server closed the socket instead of ``setupComplete``.
 """
        if self._closed:
            raise RuntimeError(
                "CalcGeminiAdapter is closed; build a new one per episode"
            )
        if not self._bound:
            raise RuntimeError(
                "bind() the adapter before connect() (ADAPTER Section 2)"
            )
        if self._connected:
            raise RuntimeError("CalcGeminiAdapter is already connected")
        if modality != "audio":
            raise ValueError(
                f"gemini-3.8-live supports only AUDIO output, got modality={modality!r}"
            )
        names = {getattr(t, "name", None) for t in tools or []}
        if names and names != set(self._setup.tool_names()):
            logger.warning(
                f"CalcGeminiAdapter: the agent's tools {sorted(n for n in names if n)} differ from "
                f"{self._setup.path.name}; the setup file is sent as is"
            )
        if getattr(self._agent, "setup_go", True) is False:
            # 12.1: no Stage 0 go for this setup; the pre-loop gate (P6) decides, the adapter warns
            logger.warning(f"{self._agent.label}: decisions.json gives no go for this setup")
        api_key = self._api_key or os.environ.get(self._api_key_env)
        if not api_key:
            raise RuntimeError(
                f"no Gemini API key: set {self._api_key_env} or pass api_key="
            )
        self._bg_loop.start()
        try:
            budget = sum(
                self._session_kwargs[k]
                for k in ("open_timeout_s", "setup_timeout_s", "close_timeout_s")
            )
            result = self._bg_loop.run_coroutine(
                self._async_connect_wire(api_key), timeout=budget + 5.0
            )
        except Exception as e:
            self._bg_loop.stop()
            raise RuntimeError(f"Failed to connect to Gemini Live: {e}") from e
        self.setup_result = result
        if not result.accepted:
            if self._bg_loop.is_running:
                try:
                    self._bg_loop.run_coroutine(
                        self.wire.close(1000), timeout=self._close_timeout_s + 2
                    )
                except Exception as e:
                    logger.warning(f"close after rejected setup failed: {e!r}")
            self._bg_loop.stop()
            raise GeminiSetupRejected(result)
        self._connected = True
        logger.info(
            f"CalcGeminiAdapter connected ({self._agent.label}, setup {self._setup.path.name}, "
            f"tick {self.tick_duration_ms} ms, bytes_per_tick {self.bytes_per_tick})"
        )

    async def _async_connect_wire(self, api_key: str) -> SetupResult:
        self.wire = GeminiWireProvider(
            endpoint=self._endpoint,
            api_key=api_key,
            setup=self._setup,
            clock=self._clock,
            settings=str(self._agent.label),  # the live_setup event's "settings"
            model=self.model,
            on_event=self._on_wire_event,
            on_callback_error=self._on_callback_error,
            **self._session_kwargs,
        )
        # the read-out channel (clientContent, turnComplete false) is switched on only with the
        # screen_text setting; every other call keeps G24
        self.wire.session.allow_context_text = self._a11y_on
        return await self.wire.connect(None)

    def disconnect(self) -> None:
        """Close Live; idempotent. ``_closed`` is set under the lock before anything else (G29)."""
        with self._closed_lock:
            already = self._closed
            self._closed = True
        if already:
            return
        if self._a11y is not None:  # ComputerUseWorld: stop fetching before the socket closes
            try:
                self._a11y.stop(1.0)
            except Exception as e:
                logger.warning(f"a11y feed stop: {e!r}")
        if self._bg_loop.is_running:
            try:
                self._bg_loop.run_coroutine(
                    self._async_shutdown(), timeout=2 * self._close_timeout_s + 5.0
                )
            except Exception as e:
                logger.warning(f"CalcGeminiAdapter shutdown: {e!r}")
            self._bg_loop.stop()
        self._connected = False
        self.clear_buffers()
        self._audio_converter.reset()
        logger.info("CalcGeminiAdapter disconnected")

    def close(self) -> None:
        """Idempotent close for ``runtime.abort`` (ADAPTER Section 2 step 6); same as ``disconnect``."""
        self.disconnect()

    async def _async_shutdown(self) -> None:
        # hops queued before _closed was set still run first (FIFO); let them create their tasks,
        # then deliver what they owe while the socket is open (quiesce before stopping the agent)
        await asyncio.sleep(0)
        pending = [t for t in self._tasks if not t.done()]
        if pending:
            done, still = await asyncio.wait(pending, timeout=self._close_timeout_s)
            for task in still:
                task.cancel()
        for entry in self._registry.values():
            if (
                entry.state not in _NO_RESPONSE_STATES
                and entry.state != RegistryState.FINAL_SENT
            ):
                entry.state = RegistryState.ORPHANED
                entry.reason = "session_lost"
        if self.wire is not None:
            await self.wire.close(1000)

    def clear_buffers(self) -> None:
        super().clear_buffers()
        self._buffered_raw24 = []
        self._tick_raw24 = []
        self._played_carry24 = b""

    # ================================================================== tick
    def run_tick(
        self,
        user_audio: bytes,
        tick_number: Optional[int] = None,
        video_frames: Optional[Sequence[Any]] = None,
        deadline_mono: Optional[float] = None,
    ) -> TickResult:
        """One tick: frames, paced audio, receive until ``deadline_mono - margin``, cap, release."""
        if not self.is_connected:
            if self.wire is not None:
                self.wire.raise_if_dead()
            raise RuntimeError("CalcGeminiAdapter is not connected")
        if tick_number is None:
            tick_number = self._tick_count
        self._tick_count = tick_number + 1
        frames = tuple(video_frames) if video_frames else ()
        if frames and not self._agent.frames_enabled:
            raise AssertionError(
                f"{self._agent.label} sends no frames, got {len(frames)} (ADAPTER Section 6 rule 7)"
            )
        span = self.tick_duration_ms / 1000
        if deadline_mono is not None:
            span = max(span, deadline_mono - self._now())
        return self._bg_loop.run_coroutine(
            self._run_tick_coro(user_audio, tick_number, frames, deadline_mono),
            timeout=span + DEFAULT_AUDIO_NATIVE_TICK_TIMEOUT_BUFFER,
        )

    async def _run_tick_coro(
        self,
        user_audio: bytes,
        tick_number: int,
        frames: tuple,
        deadline_mono: Optional[float],
    ) -> TickResult:
        result = await self._async_run_tick(
            user_audio, tick_number, video_frames=frames, deadline_mono=deadline_mono
        )
        self._release_transcripts(result)
        result.server_events.extend(self._events_since_tick)
        result.tool_call_cancellations.extend(self._cancellations_since_tick)
        result.video_frames_sent.extend(self._frames_since_tick)
        result.perception_calls.extend(self._perception_since_tick)
        self._events_since_tick = []
        self._cancellations_since_tick = []
        self._frames_since_tick = []
        self._perception_since_tick = []
        return result

    async def _before_tick_io(self, tick_number: int) -> None:
        """Receive-loop death raises here, before any I/O of the tick (ADAPTER G5)."""
        if self._closed:
            raise RuntimeError("CalcGeminiAdapter is closed")
        if self.wire is None:
            raise RuntimeError("CalcGeminiAdapter is not connected")
        self.wire.raise_if_dead()

    async def _flush_pending_tool_results(self) -> None:
        """Nothing to flush: calc results go out on lane completion, never at tick start."""
        if self._pending_tool_results:
            raise RuntimeError("calc tool results must not be queued on the adapter")

    def send_tool_result(
        self,
        call_id: str,
        result: str,
        request_response: bool = True,
        is_error: bool = False,
    ) -> None:
        """Refused: the orchestrator never executes calc calls (C-1 record-only, ADAPTER 8.3)."""
        raise RuntimeError(
            "calc tool results are sent by CalcGeminiAdapter when the lane finishes the action; "
            "the orchestrator only records dispatched calls"
        )

    def _tick_silence_byte(self) -> bytes:
        return silence_byte_for(self.audio_format)

    def _episode_now(self) -> Optional[float]:
        return None if self._clock is None else self._now()

    async def _execute_tick(
        self,
        user_audio: bytes,
        tick_number: int,
        result: TickResult,
        tick_start: float,
    ) -> None:
        assert self.wire is not None
        session = self.wire.session
        loop = asyncio.get_running_loop()
        now = self._now()
        if self._tick_deadline_mono is not None:
            window_end = self._tick_deadline_mono - self._receive_margin_s
        else:
            elapsed = loop.time() - tick_start
            window_end = now + max(0.01, self.tick_duration_ms / 1000 - elapsed)

        # the base moved last tick's buffered 16 kHz excess into result; its raw 24 kHz twin follows
        self._tick_raw24 = self._buffered_raw24
        self._buffered_raw24 = []
        if len(self._tick_raw24) != len(result.agent_audio_chunks):
            raise RuntimeError("played-audio log lost alignment with the 16 kHz buffer")
        self._tick_interrupt = None
        self._tick_skipped24 = 0
        self._tick_discarded24 = 0

        try:
            for frame in self._tick_video_frames:
                await self._send_passive_frame(session, frame)
                self._any_frame_sent = True
            if self._kickoff_text and self._kickoff_t is None and (self._any_frame_sent or tick_number >= KICKOFF_LATEST_TICK):
                await self._send_kickoff(session, tick_number)
            if self._a11y is not None:  # ComputerUseWorld S3, S4: next to the frames
                await self._a11y_tick(session)
            pcm = self._audio_converter.convert_input(user_audio)
            audio_in, _ = await asyncio.gather(
                self._send_audio_paced(session, pcm, window_end),
                self._sleep_until(window_end),
            )
        except ConnectionError:
            self.wire.raise_if_dead()
            raise
        result.audio_in = audio_in
        result.session_gen = self.session_gen
        if self._scripted is not None and not self._scripted.done:
            self._feed_scripted_greeting(tick_number)
        for se in self.wire.take_events():
            self._process_tick_event(result, se)
            if not self._greeting_done:
                self._track_greeting(se)

    async def _send_kickoff(self, session: Any, tick_number: int) -> None:
        """The agent opens the call: one ``realtimeInput.text`` that starts its first turn (tau2.opening)."""
        t = await session.send_text(self._kickoff_text)
        self._kickoff_t = t
        self._emit("agent_kickoff", t, {"text": self._kickoff_text, "via": "realtimeInput.text", "tick": tick_number,
                                        "after_frame": self._any_frame_sent})

    def _feed_scripted_greeting(self, tick_number: int) -> None:
        """the recorded greeting's server messages that are due, delivered as if the agent had sent
 them (so the user hears it and it lands in the agent's audio, transcript and records like any agent turn); once
 its turnComplete is out, ``agent_greeting`` is logged with ``source: scripted``."""
        now = self._now()
        if self._scripted_t0 is None:
            self._scripted_t0 = now
        for msg in self._scripted.due(now - self._scripted_t0):
            self.wire._on_message(self._now(), msg)
        if self._scripted.done:
            row = self._scripted.row(self._scripted_t0)
            row["tick"] = tick_number
            self._emit("agent_greeting", self._now(), row)

    def _track_greeting(self, se: StampedEvent) -> None:
        """The words of the agent's first turn after the kickoff, logged once as ``agent_greeting`` when
 that turn ends, with ``exact`` and ``matched`` (case and punctuation aside) against the expected line."""
        if self._kickoff_t is None:
            return
        if isinstance(se.event, GeminiAudioDeltaEvent) and self._greeting_first_audio is None:
            self._greeting_first_audio = float(se.t_mono)
        if se.kind == "output_transcript":
            self._greeting_text += str(se.payload.get("text") or "")
        elif se.kind in ("turn_complete", "server_interrupted"):
            from tau2.opening import greeting_matches

            self._greeting_done = True
            text = " ".join(self._greeting_text.split())
            exp = self._greeting_expected or ""
            fa = self._greeting_first_audio
            self._emit("agent_greeting", se.t_mono, {
                "text": text, "expected": exp, "exact": text == exp, "matched": greeting_matches(text, exp),
                "ended_by": se.kind, "kickoff_t": self._kickoff_t,
                "first_audio_s_after_kickoff": None if fa is None else round(fa - self._kickoff_t, 3)})

    async def _sleep_until(self, t_mono: float) -> None:
        delay = t_mono - self._now()
        if delay > 0:
            await asyncio.sleep(delay)

    async def _send_audio_paced(
        self, session: Any, pcm: bytes, window_end: float
    ) -> Optional[dict[str, Any]]:
        """20 ms packets spread over the window, never faster than 1/(1 - max_catchup_frac) (5.2)."""
        if not pcm:
            return None
        if self.send_audio_instant:
            packets = [pcm]
        else:
            packets = [
                pcm[i : i + self._chunk_size]
                for i in range(0, len(pcm), self._chunk_size)
            ]
        n = len(packets)
        t0 = self._now()
        chunk_s = self._chunk_ms / 1000.0
        if self._tick_deadline_mono is not None:
            interval = max(
                (window_end - t0) / n, chunk_s * (1.0 - self._max_catchup_frac)
            )
        else:
            interval = self._voip_interval_ms / 1000.0
        first = last = None
        for i, packet in enumerate(packets):
            await self._sleep_until(t0 + i * interval)
            t = await session.send_audio(packet)
            first = t if first is None else first
            last = t
        return {"t_first_send": first, "t_last_send": last, "n_packets": n}

    async def _send_passive_frame(self, session: Any, frame: Any) -> None:
        jpeg = getattr(frame, "agent_jpeg", None)
        if not jpeg:
            raise ValueError(
                f"frame {getattr(frame, 'seq', None)} has no agent_jpeg; the frame sender must "
                "return encoded frames (ADAPTER Section 6)"
            )
        # no mediaResolution override on passive frames (Section 6 rule 7)
        t = await session.send_video(jpeg)
        record_sent = getattr(self._sender, "record_sent", None)
        if record_sent is not None:
            # the sender owns the decision (trigger, slot, duplicates): it posts frame_sent and
            # keeps the keyframe; the adapter only copies the record into the tick
            try:
                payload = dict(record_sent(frame, t, len(jpeg)))
            except Exception as e:
                self._on_callback_error(
                    "sender.record_sent", e, {"capture_id": getattr(frame, "seq", None)}
                )
            else:
                self._frames_since_tick.append({"t_mono": t, **payload})
                self._record_local("frame_sent", t, payload)
                return
        t_capture = getattr(frame, "t_resp", None)
        record = {
            "capture_id": getattr(frame, "seq", None),
            "kind": "passive",
            "trigger": getattr(frame, "trigger", None),
            "slot": getattr(frame, "slot", None),
            "t_capture": t_capture,
            "age_ms": None if t_capture is None else round((t - t_capture) * 1000.0, 3),
            "bytes": len(jpeg),
            "long_side": getattr(frame, "long_side", None),
            "media_resolution": None,
            "same_pixels_as": getattr(frame, "same_pixels_as", None),
        }
        self._frames_since_tick.append({"t_mono": t, **record})
        self._emit("frame_sent", t, record)

    # ================================================================== ComputerUseWorld read-out (S3, S4)
    def _track_turns(self, se: StampedEvent) -> None:
        """User speech from server voiceActivity; the agent's turn from its audio and turn ends."""
        ev = se.event
        if isinstance(ev, (GeminiAudioDeltaEvent, GeminiFunctionCallDoneEvent)) or (
            se.kind == "output_transcript"
        ):
            self._reply_started = True  # the model has started answering the current user turn
        if isinstance(ev, GeminiAudioDeltaEvent):
            self._agent_turn_open = True
        elif se.kind == "voice_activity":
            kind = str(se.payload.get("type") or "")
            if kind.endswith("START"):
                self._user_speaking = True
                self._user_turn += 1
                self._a11y_turn_pushed = False
                self._reply_started = False
            elif kind.endswith("END"):
                self._user_speaking = False
        elif se.kind in ("turn_complete", "server_interrupted"):
            self._agent_turn_open = False

    def _track_heard(self, se: StampedEvent) -> None:
        """X4: the agent's words since the user last spoke (her speech start or its transcript resets it)."""
        if se.kind == "output_transcript":
            self._heard_text += str(se.payload.get("text") or "")
        elif se.kind == "input_transcript" or (
            se.kind == "voice_activity" and str(se.payload.get("type") or "").endswith("START")
        ):
            self._heard_text = ""

    def heard_note_fields(self, body_key: str, scheduling: Optional[str]) -> dict[str, Any]:
        """X4: the fields ``repeat_guard: heard_note`` adds to a tool reply, or {} (off, an error reply, a
 reply that does not make the model speak, or nothing said yet). a text world's heard note (F9), same cap."""
        from tau2.domains.calc.repeats import HEARD_NOTE, HEARD_NOTE_CHARS

        said = " ".join(self._heard_text.split())
        if self._repeat_guard != "heard_note" or body_key != "output" or scheduling != "WHEN_IDLE" or not said:
            return {}
        if len(said) > HEARD_NOTE_CHARS:
            said = "..." + said[-HEARD_NOTE_CHARS:].split(" ", 1)[-1]
        return {"already_said_to_user": said, "note": HEARD_NOTE}

    def _track_context(self, se: StampedEvent) -> None:
        """Emit ``context_compressed`` when the prompt size falls well below its peak near the trigger.

 Live sends no compression message; the sliding window shows as a drop in
 ``promptTokenCount`` from about ``triggerTokens`` to about ``targetTokens``. A drop counts
 when the peak was at least half the trigger (100,000 when the setup sets none) and the new
 count is lower by at least 5,000 tokens and 20 percent, so a one-off doubled usage report
 early in a call is not mistaken for it.
 """
        n = se.payload.get("prompt_token_count")
        if not isinstance(n, int) or isinstance(n, bool):
            return
        peak = self._ctx_peak
        trigger = self._cwc_trigger if isinstance(self._cwc_trigger, int) else 100_000
        if (
            peak is not None
            and peak >= trigger // 2
            and n < peak - max(5_000, int(0.2 * peak))
        ):
            self._emit(
                "context_compressed",
                se.t_mono,
                {
                    "prompt_tokens_before": peak,
                    "prompt_tokens_after": n,
                    "dropped_tokens": peak - n,
                    "trigger_tokens": self._cwc_trigger,
                    "target_tokens": self._cwc_target,
                    "text_tokens_after": se.payload.get("text_tokens"),
                    "audio_tokens_after": se.payload.get("audio_tokens"),
                    "image_tokens_after": se.payload.get("image_tokens"),
                },
                session_gen=se.session_gen,
            )
            self._ctx_peak = n
            return
        self._ctx_peak = n if peak is None else max(peak, n)

    def _pending_call_count(self) -> int:
        return sum(
            1
            for e in self._registry.values()
            if e.state
            in (
                RegistryState.ISSUED,
                RegistryState.ACK_SENDING,
                RegistryState.ACKED,
                RegistryState.FINAL_PENDING,
                RegistryState.FINAL_SENDING,
            )
        )

    async def _a11y_tick(self, session: Any) -> None:
        """Log new fetches, then send what the policy calls for (never waits on the VM).

 The feed fetches on its own thread; this only reads its results under a short lock and
 sends ``clientContent`` (``turnComplete: false``) messages, at most once per
 ``min_push_interval_s``. ``per_user_turn`` (default) sends only while the server reports
 user speech: the notification read-outs she has not been shown, then the newest read-out
 if it changed. ``on_change`` sends every changed read-out at once.
 """
        feed = self._a11y
        if not self._a11y_started:
            self._a11y_started = True
            feed.start()
        for row in feed.drain_fetches():
            t_row = row.get("t_resp")
            self._emit("a11y_fetch", t_row if t_row is not None else self._now(), row)
        if self._a11y_policy == "per_user_turn":
            if not self._user_speaking:
                return
            now = self._now()
            readout = feed.take_turn_readout(now)
            if readout is None:
                return
            skip = None
            if self._a11y_turn_pushed:
                skip = "already_pushed_this_turn"
            elif self._reply_started:
                skip = "reply_started"
            elif self._pending_call_count():
                skip = "pending_calls"
            elif (
                self._t_last_tool_response is not None
                and now - self._t_last_tool_response < A11Y_TOOL_RESPONSE_QUIET_S
            ):
                skip = "recent_tool_response"
            if skip is not None:
                key = (self._user_turn, skip, readout.signature)
                if key != self._a11y_last_skip:  # one row per turn, reason and read-out
                    self._a11y_last_skip = key
                    self._emit(
                        "a11y_skipped",
                        now,
                        {
                            "reason": skip,
                            "user_turn": self._user_turn,
                            "signature": readout.signature,
                            "chars": readout.chars,
                            "pending_calls": self._pending_call_count(),
                            "since_tool_response_ms": (
                                None
                                if self._t_last_tool_response is None
                                else round((now - self._t_last_tool_response) * 1000.0, 1)
                            ),
                        },
                    )
                return
            t_sent = await session.send_context_text(readout.text)
            feed.mark_turn_sent(readout, t_sent)
            self._a11y_turn_pushed = True
            reason = "latest+notification" if readout.base is not None else "latest"
            self._a11y_record(readout, t_sent, 0, 1, reason)
            return
        readout = feed.take_new(self._now())
        if readout is None:
            return
        t_sent = await session.send_context_text(readout.text)
        feed.mark_sent(readout, t_sent)
        self._a11y_record(readout, t_sent, 0, 1, "latest")

    def _a11y_record(
        self, readout: Any, t_sent: float, index: int, size: int, reason: str
    ) -> None:
        self._a11y_seq += 1
        seq = self._a11y_seq
        relpath = f"a11y/{seq:04d}.txt"
        payload: dict[str, Any] = {
            "a11y_seq": seq,
            "channel": "clientContent.turnComplete=false",
            "policy": self._a11y_policy,
            "reason": reason,  # latest | notification (a pop-up the newest read-out no longer shows)
            "batch_index": index,
            "batch_size": size,
            **readout.summary(),
            "age_ms": (
                None
                if readout.t_resp is None
                else round((t_sent - readout.t_resp) * 1000.0, 1)
            ),
            "age_from_fetch_start_ms": (
                None
                if readout.t_req is None
                else round((t_sent - readout.t_req) * 1000.0, 1)
            ),
            "user_speaking": self._user_speaking,
            "user_turn": self._user_turn,
            "agent_turn_open": self._agent_turn_open,
            "pending_calls": self._pending_call_count(),
            "text_relpath": relpath if self._artifacts is not None else None,
        }
        self._emit("a11y_sent", t_sent, payload)
        self._a11y_save(seq, relpath, readout, t_sent, payload)

    def _a11y_save(
        self, seq: int, relpath: str, readout: Any, t_sent: float, payload: Mapping[str, Any]
    ) -> None:
        """The exact pushed text, its index row and the raw XML (gzipped) for the record."""
        if self._artifacts is None:
            return
        try:
            from tau2.domains.calc.a11y import gzip_xml

            self._artifacts.put(relpath, readout.text.encode("utf-8"), "file")
            row = {"t_sent": t_sent, **dict(payload)}
            if readout.xml is not None:
                xml_rel = f"a11y/{seq:04d}.xml.gz"
                self._artifacts.put(xml_rel, gzip_xml(readout.xml), "file")
                row["xml_relpath"] = xml_rel
            self._artifacts.put("a11y/index.jsonl", row, "jsonl")
        except Exception as e:  # the record must never stop the call
            self._on_callback_error("a11y.save", e, {"seq": seq})

    def _process_tick_event(self, result: TickResult, se: StampedEvent) -> None:
        ev = se.event
        result.events.append(ev)
        if isinstance(ev, GeminiAudioDeltaEvent):
            item = ev.item_id
            if result.skip_item_id is not None and item == result.skip_item_id:
                result.truncated_audio_bytes += int(len(ev.data) * 2 / 3)
                self._tick_skipped24 += len(ev.data) // 2
                return
            conv = self._audio_converter.convert_output(ev.data)
            result.agent_audio_chunks.append((conv, item))
            self._tick_raw24.append((ev.data, item))
            if item:
                self._current_item_id = item
                ut = self._utterance_transcripts.setdefault(
                    item, UtteranceTranscript(item_id=item)
                )
                ut.add_audio(len(conv))
        elif isinstance(ev, GeminiTextDeltaEvent):
            item = ev.item_id or self._current_item_id
            if item and ev.text:
                ut = self._utterance_transcripts.setdefault(
                    item, UtteranceTranscript(item_id=item)
                )
                ut.add_transcript(ev.text)
        elif isinstance(ev, GeminiInterruptionEvent):
            item = se.payload.get("item_id") or self._current_item_id
            result.vad_events.append("interrupted")
            result.was_truncated = True
            result.skip_item_id = item
            self._audio_converter.reset()
            if self._tick_interrupt is None:
                self._tick_interrupt = (se.t_mono, item)
            # 5.3: the unreleased tail of the interrupted item (carried from earlier ticks or
            # received this tick) is discarded, not played; later chunks are skipped above
            keep16: List[Tuple[bytes, Optional[str]]] = []
            keep24: List[Tuple[bytes, Optional[str]]] = []
            for (c16, it), (r24, it24) in zip(
                result.agent_audio_chunks, self._tick_raw24
            ):
                if it == item:
                    result.truncated_audio_bytes += len(c16)
                    self._tick_discarded24 += len(r24) // 2
                else:
                    keep16.append((c16, it))
                    keep24.append((r24, it24))
            result.agent_audio_chunks = keep16
            self._tick_raw24 = keep24
        elif isinstance(ev, GeminiFunctionCallDoneEvent):
            result.tool_calls.append(
                ToolCall(
                    id=ev.call_id,
                    name=ev.name,
                    arguments=dict(ev.arguments),
                    dispatched=True,
                )
            )
        elif isinstance(ev, GeminiUsageEvent):
            self.record_usage(
                UsageRecord.from_gemini_usage_metadata(
                    model=self.model,
                    prompt_token_count=ev.prompt_token_count,
                    response_token_count=ev.response_token_count,
                    cached_content_token_count=ev.cached_content_token_count,
                    thoughts_token_count=ev.thoughts_token_count,
                    prompt_tokens_details=ev.prompt_tokens_details,
                    response_tokens_details=ev.response_tokens_details,
                    raw=ev.model_dump(
                        exclude={"type", "event_id", "t_mono", "session_gen"},
                        exclude_none=True,
                    ),
                )
            )

    # ================================================================== played audio (G22) and transcript (G26)
    def _cap_tick_audio(self, result: TickResult) -> List[Tuple[bytes, Optional[str]]]:
        """Cap to bytes_per_tick and split the raw 24 kHz twin where the 16 kHz cap split (5.3)."""
        cap = self.bytes_per_tick
        keep16: List[Tuple[bytes, Optional[str]]] = []
        keep24: list[bytes] = []
        excess16: List[Tuple[bytes, Optional[str]]] = []
        excess24: List[Tuple[bytes, Optional[str]]] = []
        total = 0
        for (c16, item), (r24, _) in zip(result.agent_audio_chunks, self._tick_raw24):
            if total >= cap:
                excess16.append((c16, item))
                excess24.append((r24, item))
            elif total + len(c16) <= cap:
                keep16.append((c16, item))
                keep24.append(r24)
                total += len(c16)
            else:
                space = cap - total
                split24 = min(len(r24), round(space / 2 * 1.5) * 2)
                keep16.append((c16[:space], item))
                keep24.append(r24[:split24])
                excess16.append((c16[space:], item))
                excess24.append((r24[split24:], item))
                total = cap

        n_bytes = 2 * self.played_samples_per_tick
        played = self._played_carry24 + b"".join(keep24)
        carry = played[n_bytes:]
        played = played[:n_bytes]
        if result.was_truncated:
            # the interrupted item's chunks were dropped at the interruption and later ones are
            # skipped, so any excess or carry left here belongs to other items and stays queued
            discarded = self._tick_discarded24 + self._tick_skipped24
            t_int, item = self._tick_interrupt or (self._now(), result.skip_item_id)
            self._emit(
                "playout_flush",
                t_int,
                {"item_id": item, "discarded_samples": discarded},
            )
        played = played + b"\x00" * (n_bytes - len(played))
        self._played_carry24 = carry
        self._buffered_raw24 = excess24
        result.agent_audio_chunks = keep16

        samples = array("h")
        samples.frombytes(played)
        result.agent_played_24k = {
            "sample_start": self._played24_total,
            "n_samples": self.played_samples_per_tick,
            "n_nonzero": sum(1 for s in samples if s),
        }
        self._played24_total += self.played_samples_per_tick
        self.last_played_24k = played
        if self._artifacts is not None:
            try:
                self._artifacts.put(AGENT_PLAYED_24K_RELPATH, played, "pcm_append")
            except Exception as e:
                self._on_callback_error(
                    "artifacts.put", e, {"tick": result.tick_number}
                )

        # transcript release snapshot, taken before the base computes the proportional transcript
        self._release_t = self._now()
        self._release_snapshot = {}
        for _, item in keep16:
            if (
                item
                and item in self._utterance_transcripts
                and item not in self._release_snapshot
            ):
                self._release_snapshot[item] = self._utterance_transcripts[
                    item
                ].transcript_chars_shown
        return excess16

    def _release_transcripts(self, result: TickResult) -> None:
        t = self._release_t if self._release_t is not None else self._now()
        for item, before in self._release_snapshot.items():
            ut = self._utterance_transcripts.get(item)
            if ut is None or ut.transcript_chars_shown <= before:
                continue
            text = ut.transcript_received[before : ut.transcript_chars_shown]
            self._emit("output_transcript_released", t, {"text": text, "item_id": item})
        self._release_snapshot = {}

    # ================================================================== events (G14)
    def _emit(
        self,
        kind: str,
        t_mono: Optional[float],
        payload: Mapping[str, Any],
        *,
        session_gen: Optional[int] = None,
    ) -> None:
        record = dict(payload)
        if kind in ("tool_ack_sent", "tool_result_sent") and self._a11y_on:
            # ComputerUseWorld read-out gate: when a tool response last went out
            t_tool = record.get("t_send_return") or (self._now() if t_mono is None else t_mono)
            prev = self._t_last_tool_response
            self._t_last_tool_response = t_tool if prev is None else max(prev, t_tool)
        gen = self.session_gen if session_gen is None else session_gen
        record["session_gen"] = gen
        t = self._now() if t_mono is None else t_mono
        # same shape as an events.jsonl row (C-26): payload fields never shadow the kind
        self._events_since_tick.append(
            {"kind": kind, "t_mono": t, "session_gen": gen, "payload": record}
        )
        self._post(t, kind, record)

    def _record_local(
        self, kind: str, t_mono: float, payload: Mapping[str, Any]
    ) -> None:
        """Copy into the tick record an event another component posted to the sink itself."""
        record = dict(payload)
        record.setdefault("session_gen", self.session_gen)
        self._events_since_tick.append(
            {
                "kind": kind,
                "t_mono": t_mono,
                "session_gen": record["session_gen"],
                "payload": record,
                "posted_by": "other",
            }
        )

    def _post(self, t_mono: float, kind: str, payload: dict[str, Any]) -> None:
        if self._sink is None:
            return
        try:
            self._sink.post(t_mono, kind, payload, source="adapter")
        except Exception as e:
            logger.error(f"EventSink.post({kind}) failed: {e!r}")

    def _on_callback_error(
        self, where: str, exc: BaseException, context: Mapping[str, Any]
    ) -> None:
        logger.error(f"CalcGeminiAdapter callback {where} failed: {exc!r}")
        payload = {"callback": where, "error": repr(exc), **dict(context)}
        if self._on_adapter_loop():
            self._emit("callback_error", None, payload)
        elif self._clock is not None:
            # another thread (the lane worker): post only, the per-tick buffer is loop-owned
            payload["session_gen"] = self.session_gen
            self._post(self._now(), "callback_error", payload)

    def _on_adapter_loop(self) -> bool:
        try:
            return asyncio.get_running_loop() is self._bg_loop.loop
        except RuntimeError:
            return False

    def _spawn(self, coro: Any) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self._on_callback_error(
                "adapter_task", exc, {"task": task.get_coro().__qualname__}
            )

    # ================================================================== arrival (G21)
    def _tool_class(self, name: str) -> str:
        if name in self._action_tools:
            return "action"
        if name in self._host_tools:
            return "host"
        if name in self._perception_tools:
            return "perception"
        return "unknown"

    def _on_wire_event(self, se: StampedEvent) -> None:
        ev = se.event
        if se.kind == "usage":  # log context compression
            self._track_context(se)
        if self._a11y_on:  # ComputerUseWorld: who is talking, for the read-out push and its log
            self._track_turns(se)
        if self._repeat_guard == "heard_note":  # X4
            self._track_heard(se)
        if isinstance(ev, GeminiFunctionCallDoneEvent):
            self._dispatch_call(se)
            return
        if isinstance(ev, GeminiToolCallCancellationEvent):
            self._on_server_cancellation(se)
            return
        if se.kind is None:
            return
        payload = dict(se.payload)
        if isinstance(ev, GeminiInterruptionEvent):
            self.server_epoch += (
                1  # C-10: on each server cancellation and on interrupted
            )
            payload["server_epoch"] = self.server_epoch
        self._emit(se.kind, se.t_mono, payload, session_gen=se.session_gen)

    def _dispatch_call(self, se: StampedEvent) -> None:
        ev = se.event
        gemini_id = str(se.payload.get("gemini_id") or "")
        name = ev.name
        args = dict(ev.arguments)
        tool_class = self._tool_class(name)
        entry = CallEntry(
            call_id=ev.call_id,
            gemini_id=gemini_id,
            name=name,
            args=args,
            tool_class=tool_class,
            behavior=self._behaviors.get(name),
            t_issued=se.t_mono,
            session_gen=se.session_gen,
            ack_done=asyncio.Event(),
        )
        self._registry[entry.call_id] = entry
        if gemini_id:
            self._by_gemini[(se.session_gen, gemini_id)] = entry.call_id
        if tool_class == "action":
            entry.duplicate_of = self._find_duplicate(entry)
        self._emit(
            "tool_call",
            se.t_mono,
            {
                "call_id": entry.call_id,
                "gemini_id": gemini_id,
                "name": name,
                "args": args,
                "behavior": entry.behavior,
                "class": tool_class,
                "duplicate_of": entry.duplicate_of,
            },
            session_gen=se.session_gen,
        )
        if not self._admit_tool_call(entry, se):  # the tool-call caps
            return
        if not gemini_id:
            # 8.3 rule 7: executed, results suppressed, episode flagged
            entry.state = RegistryState.SUPPRESSED
            entry.reason = "no_server_id"
            self._flags.add("no_server_id")
            logger.error(
                f"Gemini sent {name} without an id; it runs but is never answered"
            )
            self._emit(
                "no_server_id", se.t_mono, {"call_id": entry.call_id, "name": name}
            )
        if tool_class == "unknown":
            entry.ack_done.set()
            self._emit(
                "tool_unknown",
                se.t_mono,
                {"call_id": entry.call_id, "name": name, "args": args},
            )
            self._spawn(
                self._send_response(
                    entry,
                    "error",
                    {
                        "status": "failed",
                        "reason": "unknown_tool",
                        "detail": f"There is no tool named {name}. Nothing was changed.",
                    },
                    will_continue=None,
                    scheduling=None,
                    path="error",
                )
            )
        elif tool_class == "host":
            entry.ack_done.set()
            self._dispatch_host(entry)
        elif tool_class == "perception":
            entry.ack_done.set()
            try:
                self._perception.submit(entry.call_id, name, args, entry.t_issued)
            except Exception as e:
                self._on_callback_error(
                    "perception.submit", e, {"call_id": entry.call_id}
                )
                self._spawn(
                    self._send_response(
                        entry,
                        "error",
                        {
                            "status": "failed",
                            "reason": "perception_error",
                            "detail": "The view could not be produced.",
                        },
                        will_continue=None,
                        scheduling=self._host_scheduling(entry),
                        path="error",
                    )
                )
        else:
            self._dispatch_action(entry)

    def _find_duplicate(self, entry: CallEntry) -> Optional[str]:
        key = json.dumps(entry.args, sort_keys=True, default=str)
        for other in reversed(list(self._registry.values())):
            if (
                other is entry
                or other.tool_class != "action"
                or other.name != entry.name
            ):
                continue
            if (
                other.state in (RegistryState.FINAL_SENT,)
                or other.state in _NO_RESPONSE_STATES
            ):
                continue
            if json.dumps(other.args, sort_keys=True, default=str) == key:
                return other.call_id
        return None

    def _dispatch_action(self, entry: CallEntry) -> None:
        kwargs: dict[str, Any] = dict(
            action_id=entry.call_id,
            actor=Actor.AGENT,
            call_id=entry.call_id,
            name=entry.name,
            args=dict(entry.args),
            source="gemini",
            t_issued=entry.t_issued,
            session_gen=entry.session_gen,
        )
        if entry.duplicate_of is not None:
            kwargs["duplicate_of"] = entry.duplicate_of
        try:
            rec = self._record_factory(**kwargs)
            lane_rec = self._lane.submit(rec)
        except Exception as e:
            self._on_callback_error("lane.submit", e, {"call_id": entry.call_id})
            entry.ack_done.set()
            entry.state = RegistryState.FINAL_PENDING
            self._spawn(
                self._send_response(
                    entry,
                    "error",
                    self._failed_body(entry.name, "lane_error", effect_unknown=False),
                    will_continue=False
                    if self._agent.ack_policy == "interim_ack"
                    else None,
                    scheduling="WHEN_IDLE",
                    path="lane",
                )
            )
            return
        entry.lane_rec = lane_rec if lane_rec is not None else rec
        entry.action_id = getattr(entry.lane_rec, "action_id", None) or entry.call_id
        lane_state = _name(getattr(entry.lane_rec, "state", None))
        if (
            self._agent.ack_policy == "interim_ack"
            and lane_state in _PENDING
            and entry.state == RegistryState.ISSUED
            and self.claim_response(entry.call_id, "ack")
        ):
            self._spawn(self._send_ack(entry))
        else:
            entry.ack_done.set()  # no ack owed: plain policy, frozen (answered once), no server id

    def _host_scheduling(self, entry: CallEntry) -> Optional[str]:
        """BLOCKING host and perception results carry no scheduling; under 7.6 they get the call's."""
        if entry.behavior == "NON_BLOCKING":
            return self._agent.perception_scheduling
        return None

    # ------------------------------------------------------------------ sending claim (G10)
    def claim_response(self, call_id: str, kind: str) -> bool:
        """Take the sending claim for ``kind`` ``"ack"`` or ``"final"``; synchronous, before any await.

 Returns False and logs ``tool_result_suppressed{reason}`` if the call is SERVER_CANCELLED,
 ORPHANED or SUPPRESSED (``server_cancelled``, ``orphaned``, ``no_server_id``), if a final is
 already FINAL_SENDING or FINAL_SENT, or if an ack is asked for after the final was claimed
 or reserved (``claim_refused``). Stamps ``t_ack_claim`` or ``t_result_sent`` (8.2).
 """
        if kind not in ("ack", "final"):
            raise ValueError(f"claim kind must be 'ack' or 'final', got {kind!r}")
        entry = self._registry.get(call_id)
        if entry is None:
            self._emit(
                "tool_result_suppressed",
                None,
                {
                    "call_id": call_id,
                    "reason": "claim_refused",
                    "kind": kind,
                    "detail": "unknown call",
                },
            )
            return False
        reason: Optional[str] = None
        if entry.state == RegistryState.SERVER_CANCELLED:
            reason = "server_cancelled"
        elif entry.state == RegistryState.ORPHANED:
            reason = "orphaned"
        elif entry.state == RegistryState.SUPPRESSED or not entry.gemini_id:
            reason = entry.reason or "no_server_id"
        elif kind == "ack" and (
            entry.ack_state is not None or entry.state in _FINAL_STATES
        ):
            reason = "claim_refused"
        elif kind == "final" and entry.state in (
            RegistryState.FINAL_SENDING,
            RegistryState.FINAL_SENT,
        ):
            reason = "claim_refused"
        if reason is not None:
            self._log_suppressed(
                entry, reason, kind=kind, force=reason == "claim_refused"
            )
            return False
        now = self._now()
        if kind == "ack":
            entry.ack_state = "sending"
            entry.state = RegistryState.ACK_SENDING
            entry.t_ack_claim = now
        else:
            entry.state = RegistryState.FINAL_SENDING
            entry.t_result_sent = now
            # C-7: the lane must know the final is claimed, or cancel_pending would list this delivered
            # action as already_applied and a later cancel would move it to CANCEL_LATE
            note = getattr(self._lane, "note_final_claimed", None)
            if callable(note) and entry.tool_class == "action":
                try:
                    note(call_id, now)
                except Exception as e:  # never raise on the sending path
                    self._on_callback_error("lane.note_final_claimed", e, {"call_id": call_id})
        return True

    def _log_suppressed(
        self, entry: CallEntry, reason: str, *, kind: str = "final", force: bool = False
    ) -> None:
        if kind in entry.suppressed_kinds and not force:
            return
        entry.suppressed_kinds.add(kind)
        payload = {"call_id": entry.call_id, "reason": reason, "kind": kind}
        if reason == "orphaned" and entry.reason:
            payload["orphan_reason"] = entry.reason
        self._emit("tool_result_suppressed", None, payload)

    def _no_response_reason(self, entry: CallEntry) -> str:
        if entry.state == RegistryState.SERVER_CANCELLED:
            return "server_cancelled"
        if entry.state == RegistryState.ORPHANED:
            return "orphaned"
        return entry.reason or "no_server_id"

    # ------------------------------------------------------------------ sends
    async def _send_ack(self, entry: CallEntry) -> None:
        ack = {
            "status": "queued",
            "started": False,
            "action_id": entry.action_id,
            "detail": ACK_DETAIL if self._world_ops is None else WORLD_ACK_DETAIL,  # neutral for a world
        }
        try:
            t_ret = await self.wire.session.send_tool_response(
                entry.gemini_id,
                entry.name,
                {"output": ack},
                will_continue=True,
                scheduling="SILENT",
                guard=lambda: entry.state not in _NO_RESPONSE_STATES,
            )
        except SendRefused:
            entry.ack_state = "refused"
            self._log_suppressed(entry, self._no_response_reason(entry), kind="ack")
            return
        except Exception as e:
            entry.ack_state = "failed"
            self._on_send_failure(entry, "ack", e)
            return
        finally:
            entry.ack_done.set()
        entry.ack_state = "sent"
        if entry.state == RegistryState.ACK_SENDING:
            entry.state = RegistryState.ACKED
        self._emit(
            "tool_ack_sent",
            entry.t_ack_claim,
            {
                "call_id": entry.call_id,
                "action": entry.name,
                "action_id": entry.action_id,
                "t_send_return": t_ret,
            },
        )

    async def _send_response(
        self,
        entry: CallEntry,
        body_key: str,
        body: dict[str, Any],
        *,
        will_continue: Optional[bool],
        scheduling: Optional[str],
        path: str,
        parts: Optional[list[dict[str, Any]]] = None,
    ) -> bool:
        """Claim and send the one final response of ``entry``; True when it was written."""
        if not self.claim_response(entry.call_id, "final"):
            return False
        scheduling_requested = scheduling
        if not getattr(self, "_send_scheduling", True):  # the model rejects any scheduling field (close 1007)
            scheduling = None
        heard = self.heard_note_fields(body_key, scheduling)  # X4, {} unless repeat_guard is heard_note
        if heard:
            body = {**body, **heard}
        t_claim = entry.t_result_sent
        try:
            t_ret = await self.wire.session.send_tool_response(
                entry.gemini_id,
                entry.name,
                {body_key: body},
                will_continue=will_continue,
                scheduling=scheduling,
                parts=parts,
            )
        except Exception as e:
            self._on_send_failure(entry, "final", e)
            return False
        entry.state = RegistryState.FINAL_SENT
        entry.t_send_return = t_ret
        entry.final_status = body.get("status")
        self._emit(
            "tool_result_sent",
            t_claim,
            {
                "call_id": entry.call_id,
                "action_id": entry.action_id,
                "status": body.get("status"),
                "is_error": body_key == "error",
                "scheduling": scheduling,
                **({"scheduling_requested_not_sent": scheduling_requested} if scheduling_requested != scheduling else {}),
                "will_continue": will_continue,
                "path": path,
                "t_send_return": t_ret,
            },
        )
        return True

    def _on_send_failure(self, entry: CallEntry, kind: str, exc: BaseException) -> None:
        logger.error(f"send of {kind} for {entry.call_id} failed: {exc!r}")
        if kind == "final":
            entry.state = RegistryState.ORPHANED
            entry.reason = "session_lost"
        self._emit(
            "tool_result_suppressed",
            None,
            {
                "call_id": entry.call_id,
                "reason": "orphaned",
                "orphan_reason": "session_lost",
                "kind": kind,
                "detail": f"send failed: {type(exc).__name__}",
            },
        )

    def _failed_body(
        self,
        action: str,
        reason: Optional[str],
        *,
        effect_unknown: bool,
        error_text: Optional[str] = None,
    ) -> dict[str, Any]:
        text = " ".join(str(error_text).split()) if error_text else ""
        if self._world_ops is not None:  # the world's code, its sentence and the dispatcher's own message
            return self._world_failed_body(action, reason, effect_unknown=effect_unknown, text=text)
        if not reason and self._tool_error_detail and text:
            # ComputerUseWorld: calc_ops messages without a stable prefix get a code
            low = text.lower()
            reason = next((c for k, c in _UNPREFIXED_ERROR_CODES if k in low), None)
        code = reason or ("effect_unknown" if effect_unknown else "unspecified")
        sentence = _FAILED_SENTENCES.get(code, "The action failed.")
        tail = (
            " It is not known whether the sheet changed."
            if effect_unknown
            else " Nothing was changed."
        )
        if self._tool_error_detail and text:
            # ComputerUseWorld: the tool's own words (they name the valid sheets, never a cell value)
            if len(text) > TOOL_ERROR_TEXT_MAX:
                text = text[: TOOL_ERROR_TEXT_MAX - 3].rstrip() + "..."
            said = text if text.endswith(".") else text + "."
            sentence = f"{sentence} The spreadsheet tool said: {said}"
        return {
            "status": "failed",
            "action": action,
            "reason": code,
            "detail": sentence + tail,
        }

    def _world_failed_body(self, action: str, reason: Optional[str], *, effect_unknown: bool,
                           text: str) -> dict[str, Any]:
        """A failed world tool: the error code, the op table's sentence for it (the lane's own codes keep
 theirs), the dispatcher's message, and whether anything may have changed, with no app named."""
        code = reason or ("effect_unknown" if effect_unknown else "unspecified")
        sentence = self._world_ops.error_sentence(code) or _FAILED_SENTENCES.get(code, "The action failed.")
        if text:
            if len(text) > TOOL_ERROR_TEXT_MAX:
                text = text[: TOOL_ERROR_TEXT_MAX - 3].rstrip() + "..."
            sentence = f"{sentence} The tool said: {text if text.endswith('.') else text + '.'}"
        tail = " It is not known whether the app changed." if effect_unknown else " Nothing was changed."
        return {"status": "failed", "action": action, "reason": code, "detail": sentence + tail}

    def _compose_final(
        self, entry: CallEntry
    ) -> Optional[tuple[str, dict[str, Any], str]]:
        """``(body_key, body, scheduling)`` of the one final owed now (ADAPTER 8.4), or None.

 Re-reads the lane record and the registry at claim time, never a callback snapshot (8.2).
 A None result records why no response is due.
 """
        if entry.state in _NO_RESPONSE_STATES:
            self._log_suppressed(entry, self._no_response_reason(entry))
            return None
        if entry.closure_mode == "cancelled":
            return (
                "output",
                {"status": "cancelled", "detail": CANCELLED_DETAIL},
                "SILENT",
            )
        lane = entry.lane_rec = self._fresh_lane_rec(entry, entry.lane_rec)
        state = _name(getattr(lane, "state", None))
        source = _name(getattr(lane, "cancel_source", None))
        sheet, rng = action_target(entry.name, entry.args)
        already = entry.closure_mode == "already_applied"
        applied = {
            "status": "already_applied",
            "action": entry.name,
            "sheet": sheet,
            "range": rng,
            "detail": ALREADY_APPLIED_DETAIL,
        }
        failed = self._failed_body(
            entry.name,
            getattr(lane, "error_code", None),
            effect_unknown=bool(getattr(lane, "effect_unknown", False)),
            error_text=getattr(lane, "error", None),  # used only with tool_error_detail
        )
        if self._world_ops is not None:  # a world tool: its receipt, no sheet or range
            applied = {"status": "already_applied", "action": entry.name, "detail": WORLD_ALREADY_APPLIED_DETAIL}
        if state == "COMPLETED":
            if already:
                return "output", applied, "SILENT"
            if self._world_ops is not None:  # the dispatcher's receipt, the only part an agent may see
                result = getattr(lane, "result", None)
                agent_receipt = getattr(self._world_ops, "agent_receipt", None)
                if callable(agent_receipt):  # output and exit_code for an app with output_passthrough only
                    receipt = agent_receipt(entry.name, result if isinstance(result, dict) else None)
                else:
                    receipt = result.get("receipt") if isinstance(result, dict) else None
                return "output", {"status": "completed", "action": entry.name, "receipt": receipt}, "WHEN_IDLE"
            body = {
                "status": "completed",
                "action": entry.name,
                "sheet": sheet,
                "range": rng,
            }
            if entry.name in CHART_RESULT_KEYS:  # ComputerUseWorld charts (chart_api.md Section 2)
                body.update(chart_result_fields(entry.name, entry.args, getattr(lane, "result", None)))
            return "output", body, "WHEN_IDLE"
        if state == "FAILED":
            return "error", failed, "SILENT" if already else "WHEN_IDLE"
        if state == "CANCEL_LATE":
            if source == "server":
                entry.state = RegistryState.SERVER_CANCELLED
            elif source == "agent_tool" or already:
                if getattr(lane, "error_code", None):
                    return "error", failed, "SILENT"
                return "output", applied, "SILENT"
            else:
                entry.state = RegistryState.ORPHANED
                entry.reason = source or "session_lost"
        elif state == "CANCELLED":
            if source == "agent_tool":
                return (
                    "output",
                    {"status": "cancelled", "detail": CANCELLED_DETAIL},
                    "SILENT",
                )
            if source == "server":
                entry.state = RegistryState.SERVER_CANCELLED
            else:
                entry.state = RegistryState.ORPHANED
                entry.reason = source or "session_lost"
        elif state == "ORPHANED":
            if source == "frozen":
                body = {"status": "failed", "reason": "frozen", "detail": FROZEN_DETAIL}
                return "error", body, "WHEN_IDLE"
            entry.state = RegistryState.ORPHANED
            entry.reason = (
                getattr(lane, "orphan_reason", None) or source or "session_lost"
            )
        else:
            logger.warning(f"{entry.call_id}: no final for lane state {state!r}")
            return None
        self._log_suppressed(entry, self._no_response_reason(entry))
        return None

    async def _send_final(self, entry: CallEntry) -> None:
        """A lane final or an agent-cancel closure; waits up to ``ack_wait_s`` for its own ack (8.2)."""
        if entry.ack_done is not None and not entry.ack_done.is_set():
            try:
                await asyncio.wait_for(entry.ack_done.wait(), self._ack_wait_s)
            except asyncio.TimeoutError:
                logger.warning(
                    f"{entry.call_id}: ack not confirmed within {self._ack_wait_s} s"
                )
        spec = self._compose_final(entry)
        if spec is None:
            return
        body_key, body, scheduling = spec
        await self._send_response(
            entry,
            body_key,
            body,
            will_continue=False if self._agent.ack_policy == "interim_ack" else None,
            scheduling=scheduling,
            path="lane",
        )

    # ------------------------------------------------------------------ host tools (G20)
    def _dispatch_host(self, entry: CallEntry) -> None:
        try:
            outcome = self._router.handle(
                entry.call_id, entry.name, dict(entry.args), entry.t_issued
            )
        except Exception as e:
            self._on_callback_error("router.handle", e, {"call_id": entry.call_id})
            outcome = HostToolOutcome(
                output={
                    "status": "failed",
                    "reason": "host_tool_error",
                    "detail": "The request could not be completed.",
                },
                is_error=True,
            )
        reserved = self._apply_cancel_report(entry, outcome.report)
        self._spawn(self._answer_host_tool(entry, outcome, reserved))

    def _apply_cancel_report(self, cp_entry: CallEntry, report: Any) -> list[CallEntry]:
        """Reserve one SILENT closure per cancelled action; mark already-applied ones (8.3 rule 5)."""
        if report is None:
            return []
        reserved: list[CallEntry] = []
        for rec in getattr(report, "cancelled", None) or []:
            entry = self._registry.get(getattr(rec, "call_id", None) or "")
            if entry is None:
                logger.warning(
                    f"cancel_pending listed unknown call {getattr(rec, 'call_id', None)}"
                )
                continue
            entry.lane_rec = rec  # the report's snapshot is newer than the one held since submit
            if entry.state in _NO_RESPONSE_STATES or entry.state in _FINAL_STATES:
                continue  # its one response is already owed, sent, or not due
            entry.closure_mode = "cancelled"
            entry.closure_owner = cp_entry.call_id
            entry.state = RegistryState.FINAL_PENDING
            reserved.append(entry)
        for rec in getattr(report, "already_applied", None) or []:
            entry = self._registry.get(getattr(rec, "call_id", None) or "")
            if entry is None:
                logger.warning(
                    f"cancel_pending listed unknown call {getattr(rec, 'call_id', None)}"
                )
                continue
            if entry.state not in _NO_RESPONSE_STATES and entry.state not in (
                RegistryState.FINAL_SENDING,
                RegistryState.FINAL_SENT,
            ):
                entry.closure_mode = "already_applied"
                entry.closure_owner = cp_entry.call_id
        return reserved

    async def _answer_host_tool(
        self, entry: CallEntry, outcome: HostToolOutcome, reserved: list[CallEntry]
    ) -> None:
        body_key = "error" if outcome.is_error else "output"
        await self._send_response(
            entry,
            body_key,
            dict(outcome.output),
            will_continue=None,
            scheduling=self._host_scheduling(entry),
            path="host",
        )
        if outcome.report is not None:
            output = outcome.output
            self._emit(
                "cancel_pending",
                entry.t_result_sent
                if entry.t_result_sent is not None
                else entry.t_issued,
                {
                    "call_id": entry.call_id,
                    "cancelled": list(output.get("cancelled", [])),
                    "cancelled_by_server": list(output.get("cancelled_by_server", [])),
                    "already_applied": list(output.get("already_applied", [])),
                    "response_sent": entry.state == RegistryState.FINAL_SENT,
                },
            )
        for closure in reserved:  # after the report (Section 11 (e))
            await self._send_final(closure)

    # ------------------------------------------------------------------ server cancellation (8.3 rule 4)
    def _on_server_cancellation(self, se: StampedEvent) -> None:
        self.server_epoch += 1
        t = se.t_mono
        gemini_ids = list(se.event.ids)
        call_ids: list[str] = []
        lane_states: dict[str, Optional[str]] = {}
        registry_states: dict[str, str] = {}
        unknown: list[str] = []
        after_result: list[str] = []
        for gid in gemini_ids:
            call_id = self._by_gemini.get((se.session_gen, gid))
            entry = self._registry.get(call_id) if call_id else None
            if entry is None:
                unknown.append(gid)
                continue
            call_ids.append(entry.call_id)
            registry_states[entry.call_id] = entry.state.value
            if entry.state in (RegistryState.FINAL_SENDING, RegistryState.FINAL_SENT):
                after_result.append(entry.call_id)  # the response was on the wire
                continue
            if entry.state in (RegistryState.SERVER_CANCELLED, RegistryState.ORPHANED):
                continue
            if entry.state != RegistryState.SUPPRESSED:
                entry.state = RegistryState.SERVER_CANCELLED
            if entry.tool_class == "action":
                try:
                    recs = self._lane.cancel([entry.call_id], "server", t)
                except Exception as e:
                    self._on_callback_error(
                        "lane.cancel", e, {"call_id": entry.call_id}
                    )
                    recs = []
                for rec in recs or []:
                    if getattr(rec, "call_id", None) == entry.call_id:
                        lane_states[entry.call_id] = _name(rec.state)
                if entry.call_id not in lane_states and entry.lane_rec is not None:
                    lane_states[entry.call_id] = _name(entry.lane_rec.state)
            elif entry.tool_class == "perception":
                try:
                    self._perception.cancel(entry.call_id, t)
                except Exception as e:
                    self._on_callback_error(
                        "perception.cancel", e, {"call_id": entry.call_id}
                    )
                if entry.image_on_wire and not self._perception_reports_itself():
                    # (an executor with on_delivered posts it from the reported send times)
                    self._emit(
                        "perception_image_orphaned",
                        t,
                        {"call_id": entry.call_id, "frame": entry.image_frame},
                    )
        record = {
            "gemini_ids": gemini_ids,
            "call_ids": call_ids,
            "lane_states": lane_states,
            "registry_states": registry_states,
            "server_epoch": self.server_epoch,
        }
        self._cancellations_since_tick.append({"t_mono": t, **record})
        self._emit("tool_call_cancellation", t, record, session_gen=se.session_gen)
        if after_result:
            self._emit(
                "cancel_after_result",
                t,
                {"ids": after_result},
                session_gen=se.session_gen,
            )
        if unknown:
            self._emit(
                "cancel_unknown_id", t, {"ids": unknown}, session_gen=se.session_gen
            )

    # ================================================================== lane results (C-7, C-9, G29)
    def deliver_action_result(self, rec: Any) -> None:
        """``lane.on_terminal`` callback (any thread, never blocks, never raises into the lane).

 AGENT records hop to the adapter loop, which re-reads lane and registry state there. After
 ``disconnect()`` the call is recorded ORPHANED(``session_lost``) here, synchronously, and the
 loop is not touched (G29).
 """
        try:
            if _name(getattr(rec, "actor", None)) != Actor.AGENT.value or not getattr(
                rec, "call_id", None
            ):
                return
            if not self._hop(self._on_lane_terminal, rec):
                self._record_orphaned_after_close(rec)
        except Exception as e:
            self._on_callback_error(
                "deliver_action_result", e, {"call_id": getattr(rec, "call_id", None)}
            )

    def _hop(self, fn: Callable[..., None], *args: Any) -> bool:
        with self._closed_lock:
            if self._closed:
                return False
            loop = self._bg_loop.loop
            if loop is None:
                return False
            loop.call_soon_threadsafe(fn, *args)
            return True

    def _fresh_lane_rec(self, entry: CallEntry, fallback: Any) -> Any:
        """The lane's current record for this call (``InputLane.record`` returns a snapshot), else
 ``fallback``. The real lane never mutates a record it handed out (C-7 snapshots)."""
        getter = getattr(self._lane, "record", None)
        action_id = getattr(entry, "action_id", None)
        if callable(getter) and action_id:
            try:
                cur = getter(action_id)
            except Exception as e:  # never raise on the delivery path
                self._on_callback_error("lane.record", e, {"call_id": entry.call_id})
                cur = None
            if cur is not None:
                return cur
        return fallback if fallback is not None else entry.lane_rec

    def _record_orphaned_after_close(self, rec: Any) -> None:
        t = self._now() if self._clock is not None else None
        item = {
            "call_id": getattr(rec, "call_id", None),
            "action_id": getattr(rec, "action_id", None),
            "lane_state": _name(getattr(rec, "state", None)),
            "orphan_reason": "session_lost",
            "t_mono": t,
        }
        with self._closed_lock:
            self._orphaned_after_close.append(item)
        if t is not None:
            self._post(
                t,
                "tool_result_suppressed",
                {
                    "call_id": item["call_id"],
                    "reason": "orphaned",
                    "orphan_reason": "session_lost",
                    "kind": "final",
                    "lane_state": item["lane_state"],
                    "session_gen": self.session_gen,
                },
            )

    def _on_lane_terminal(self, rec: Any) -> None:
        try:
            entry = self._registry.get(rec.call_id)
            if entry is None:
                logger.warning(f"lane result for unknown agent call {rec.call_id}")
                return
            # the InputLane hands out snapshots, so the record held since submit is stale: re-read it
            entry.lane_rec = self._fresh_lane_rec(entry, rec)
            lane = entry.lane_rec
            state = _name(lane.state)
            if state in _PENDING:
                return
            if (
                state == "CANCEL_LATE"
                and _name(getattr(lane, "cancel_source", None)) == "server"
                and not entry.cancel_late_logged
            ):
                entry.cancel_late_logged = True
                self._emit(
                    "cancel_late_unannounced",
                    getattr(lane, "t_completed", None),
                    {"call_id": entry.call_id, "settings_label": self._agent.label},
                )
            if entry.state in _NO_RESPONSE_STATES:
                self._log_suppressed(entry, self._no_response_reason(entry))
                return
            if entry.state in _FINAL_STATES:
                return  # one final per id
            entry.state = RegistryState.FINAL_PENDING
            self._spawn(self._send_final(entry))
        except Exception as e:
            self._on_callback_error(
                "on_lane_terminal", e, {"call_id": getattr(rec, "call_id", None)}
            )

    def _notify_sender(self, rec: Any) -> None:
        """``sender.notify_completed`` for actions whose effect may be on screen (E1)."""
        try:
            if _name(getattr(rec, "state", None)) not in _EFFECT_STATES:
                return
            t = getattr(rec, "t_completed", None)
            if t is None:
                t = self._now()
            self._sender.notify_completed(t, _name(rec.actor), rec.action_id)
        except Exception as e:
            self._on_callback_error(
                "sender.notify_completed",
                e,
                {"action_id": getattr(rec, "action_id", None)},
            )

    # ================================================================== perception results (7.5)
    def deliver_perception_result(
        self,
        call_id: str,
        name: str,
        response: Mapping[str, Any],
        *,
        image_jpeg: Optional[bytes],
        image_slot_t: Optional[float],
        path: str,
        timings: Mapping[str, float],
    ) -> None:
        """``PerceptionResultSink`` port (any thread, never blocks).

 ``response`` is the output mapping (``{status, frame,...}``), or a mapping with exactly an
 ``output`` or an ``error`` key. Path V sends the image at ``image_slot_t`` with the
 perception ``mediaResolution``, then the response, then ``request_live_refresh`` (E4);
 path F puts the image in ``parts`` (plain, or with ``displayName`` and ``$ref`` for
 ``path_f_variant = "ref"``).
 """
        result = _PerceptionResult(
            call_id=call_id,
            name=name,
            response=dict(response),
            image_jpeg=image_jpeg,
            image_slot_t=image_slot_t,
            path=path,
            timings=dict(timings or {}),
        )
        try:
            if not self._hop(self._on_perception_result, result):
                self._record_orphaned_after_close(
                    _SimpleRecord(call_id=call_id, action_id=None, state="ORPHANED")
                )
        except Exception as e:
            self._on_callback_error(
                "deliver_perception_result", e, {"call_id": call_id}
            )

    def _on_perception_result(self, res: _PerceptionResult) -> None:
        entry = self._registry.get(res.call_id)
        if entry is None or entry.tool_class != "perception":
            logger.warning(f"perception result for unknown call {res.call_id}")
            return
        if entry.state in _NO_RESPONSE_STATES:
            self._log_suppressed(entry, self._no_response_reason(entry))
            self._report_perception(entry, None, None)
            return
        if entry.state in _FINAL_STATES:
            logger.warning(f"second perception result for {res.call_id} dropped")
            return
        entry.state = RegistryState.FINAL_PENDING
        self._spawn(self._send_perception(entry, res))

    def _perception_reports_itself(self) -> bool:
        """True when the executor posts frame_sent, perception and perception_image_orphaned itself
 from the send times the adapter reports (``on_delivered``), so the adapter must not."""
        return callable(getattr(self._perception, "on_delivered", None))

    def _report_perception(
        self,
        entry: CallEntry,
        t_image: Optional[float],
        t_response: Optional[float],
    ) -> None:
        if not self._perception_reports_itself():
            return
        try:
            self._perception.on_delivered(
                entry.call_id, t_image_sent=t_image, t_response_sent=t_response
            )
        except Exception as e:
            self._on_callback_error(
                "perception.on_delivered", e, {"call_id": entry.call_id}
            )

    def _record_or_emit(
        self, kind: str, t_mono: float, payload: dict[str, Any]
    ) -> None:
        if self._perception_reports_itself():
            self._record_local(kind, t_mono, payload)
        else:
            self._emit(kind, t_mono, payload)

    async def _send_perception(self, entry: CallEntry, res: _PerceptionResult) -> None:
        response = res.response
        if set(response) in ({"output"}, {"error"}):
            body_key = next(iter(response))
            body = dict(response[body_key])
        else:
            body_key, body = "output", dict(response)
        parts = None
        t_image: Optional[float] = None
        slot_wait_ms: Optional[float] = None
        delivered = res.path if res.image_jpeg else "text"
        if res.image_jpeg and res.path == "V":
            t_ready = self._now()
            if res.image_slot_t is not None:
                await self._sleep_until(res.image_slot_t)
            slot_wait_ms = (self._now() - t_ready) * 1000.0
            if entry.state != RegistryState.FINAL_PENDING:
                # cancelled while waiting for the slot: no image, no response
                self._log_suppressed(entry, self._no_response_reason(entry))
                self._report_perception(entry, None, None)
                return
            entry.image_on_wire = True
            entry.image_frame = body.get("frame")
            try:
                t_image = await self.wire.session.send_video(
                    res.image_jpeg, resolution=self._perception_media_resolution
                )
            except Exception as e:
                self._on_send_failure(entry, "final", e)
                self._report_perception(entry, None, None)
                return
            frame = {
                "capture_id": body.get("frame"),
                "kind": "perception",
                "tool": entry.name,
                "call_id": entry.call_id,
                "trigger": None,
                "slot": res.image_slot_t,
                "t_capture": None,
                "age_ms": body.get("age_ms"),
                "bytes": len(res.image_jpeg),
                "long_side": None,
                "media_resolution": self._perception_media_resolution,
                "same_pixels_as": None,
            }
            self._frames_since_tick.append({"t_mono": t_image, **frame})
            self._record_or_emit("frame_sent", t_image, frame)
        elif res.image_jpeg and res.path == "F":
            inline: dict[str, Any] = {
                "mimeType": "image/jpeg",
                "data": base64.b64encode(res.image_jpeg).decode("ascii"),
            }
            if self._agent.path_f_variant == "ref":
                ref = f"{entry.name}_{body.get('frame')}.jpg"
                inline["displayName"] = ref
                body["image"] = {"$ref": ref}
            parts = [{"inlineData": inline}]
        sent = await self._send_response(
            entry,
            body_key,
            body,
            will_continue=None,
            scheduling=self._host_scheduling(entry),
            path=delivered,
            parts=parts,
        )
        t_resp = entry.t_send_return if sent else None
        if parts is not None and sent:
            frame = {
                "capture_id": body.get("frame"),
                "kind": "perception",
                "tool": entry.name,
                "call_id": entry.call_id,
                "path": "F",
                "bytes": len(res.image_jpeg or b""),
                "media_resolution": None,
            }
            self._frames_since_tick.append({"t_mono": t_resp, **frame})
            self._record_or_emit("frame_sent", t_resp, frame)
        # path F: the image travels with the response, so its send time is the response's
        self._report_perception(entry, t_image if parts is None else t_resp, t_resp)
        if not sent:
            return
        record = {
            "call_id": entry.call_id,
            "tool": entry.name,
            "t_call": entry.t_issued,
            **res.timings,
            "t_image_sent": t_image,
            "t_response_sent": t_resp,
            "total_ms": (t_resp - entry.t_issued) * 1000.0,
            "path": delivered,
            "outcome": body.get("status"),
            "frame": body.get("frame"),
            "crop_rect": body.get("crop_rect"),
        }
        if slot_wait_ms is not None:
            record["slot_wait_ms"] = (
                slot_wait_ms  # actual wait; else the executor's own value
            )
        self._perception_since_tick.append(dict(record))
        self._record_or_emit("perception", t_resp, record)
        if t_image is not None and self._sender is not None:
            try:
                self._sender.request_live_refresh(t_image, entry.call_id)
            except Exception as e:
                self._on_callback_error(
                    "sender.request_live_refresh", e, {"call_id": entry.call_id}
                )

    # ================================================================== RTT and the gate (G27)
    def ping_rtt_ms(self, timeout_s: float = 1.0) -> float:
        """Native WebSocket ping RTT in ms (1000.0 on timeout), run on the adapter loop (ALP:86-104)."""
        if not self.is_connected:
            raise RuntimeError("CalcGeminiAdapter is not connected")
        return self._bg_loop.run_coroutine(
            self._async_ping(timeout_s), timeout=timeout_s + 5.0
        )

    async def _async_ping(self, timeout_s: float) -> float:
        rtt = await self.wire.session.ping_rtt_ms(timeout_s)
        self._emit("ping_rtt", None, {"rtt_ms": rtt, "timeout_s": timeout_s})
        return rtt

    def reconnect_for_gate(self) -> SetupResult:
        """Close and reconnect with the same setup and its echo (pre-loop RTT gate, harness C-27).

 Raises:
 RuntimeError: not connected, or a call is still in flight (the gate runs before the
 loop, so nothing can be orphaned by it).
 """
        if self._closed or not self._connected or self.wire is None:
            raise RuntimeError("CalcGeminiAdapter is not connected")
        budget = sum(
            self._session_kwargs[k]
            for k in ("open_timeout_s", "setup_timeout_s", "close_timeout_s")
        )
        result = self._bg_loop.run_coroutine(
            self._async_reconnect_for_gate(), timeout=budget + 5.0
        )
        self.setup_result = result
        if not result.accepted:
            self._connected = False
        return result

    async def _async_reconnect_for_gate(self) -> SetupResult:
        busy = [
            e.call_id
            for e in self._registry.values()
            if e.state not in _NO_RESPONSE_STATES
            and e.state != RegistryState.FINAL_SENT
        ]
        if busy or any(not t.done() for t in self._tasks):
            raise RuntimeError(
                f"reconnect_for_gate with calls in flight {busy}; it is pre-loop only"
            )
        t0 = self._now()
        self._emit("session.reconnect", t0, {"phase": "start", "reason": "rtt_gate"})
        await self.wire.close(1000)
        result = await self.wire.connect(None)
        gap_ms = (self._now() - t0) * 1000.0
        self._emit(
            "session.reconnect",
            None,
            {
                "phase": "ok" if result.accepted else "failed",
                "reason": "rtt_gate",
                "gap_ms": gap_ms,
                "error": None if result.accepted else result.close_reason,
            },
        )
        return result


@dataclass
class _SimpleRecord:
    """Stand-in record for a perception result orphaned after close."""

    call_id: str
    action_id: Optional[str]
    state: str
