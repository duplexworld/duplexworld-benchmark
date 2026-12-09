"""Pydantic models for Gemini Live API events.

Gemini Live API uses a different event structure than OpenAI Realtime.
Key differences:
- Audio comes as raw bytes in response.data
- Text comes in response.text
- Interruptions are signaled via server_content.interrupted = True
- Tool calls come via response.tool_call
- Input transcription via separate events

Reference: https://ai.google.dev/api/live
"""

from typing import Any, Dict, List, Literal, Optional, Union  # List for G9

from pydantic import BaseModel, Field


class BaseGeminiEvent(BaseModel):
    """Base class for all Gemini Live API events."""

    type: str
    event_id: Optional[str] = None


# =============================================================================
# Audio Events
# =============================================================================


class GeminiAudioDeltaEvent(BaseGeminiEvent):
    """Audio chunk received from Gemini.

 In Gemini Live, audio comes as raw bytes in response.data.
 Format: 24kHz PCM16 mono.
 """

    type: Literal["audio.delta"] = "audio.delta"
    data: bytes = Field(
        default=b"",
        description="Raw audio bytes (24kHz PCM16)",
        exclude=True,  # Exclude from serialization due to large size and non-UTF-8
    )
    item_id: Optional[str] = None


class GeminiAudioDoneEvent(BaseGeminiEvent):
    """Audio stream completed for current response."""

    type: Literal["audio.done"] = "audio.done"
    item_id: Optional[str] = None


# =============================================================================
# Text/Transcript Events
# =============================================================================


class GeminiTextDeltaEvent(BaseGeminiEvent):
    """Text chunk received from Gemini (model's response transcript)."""

    type: Literal["text.delta"] = "text.delta"
    text: str = ""
    item_id: Optional[str] = None


class GeminiInputTranscriptionEvent(BaseGeminiEvent):
    """Transcription of user's audio input.

 Gemini Live provides input_audio_transcription events for user speech.
 Note: May degrade in long sessions - periodic flush recommended.
 """

    type: Literal["input_audio_transcription"] = "input_audio_transcription"
    transcript: str = ""
    item_id: Optional[str] = None


# =============================================================================
# Turn/Interruption Events
# =============================================================================


class GeminiInterruptionEvent(BaseGeminiEvent):
    """User interrupted the model's response.

 In Gemini Live, this comes via server_content with interrupted=True.
 Client should immediately clear audio buffer and stop playback.
 """

    type: Literal["interruption"] = "interruption"
    # No audio_start_ms like OpenAI - Gemini doesn't provide this


class GeminiTurnCompleteEvent(BaseGeminiEvent):
    """Model finished its turn (done speaking)."""

    type: Literal["turn.complete"] = "turn.complete"


# =============================================================================
# Tool/Function Call Events
# =============================================================================


class GeminiFunctionCallDoneEvent(BaseGeminiEvent):
    """Function call arguments are complete."""

    type: Literal["function_call.done"] = "function_call.done"
    call_id: str = ""
    name: str = ""
    arguments: Dict[str, Any] = Field(default_factory=dict)


# =============================================================================
# Session/Connection Events
# =============================================================================


class GeminiErrorEvent(BaseGeminiEvent):
    """Error from the Gemini API."""

    type: Literal["error"] = "error"
    code: Optional[str] = None
    message: Optional[str] = None


class GeminiTimeoutEvent(BaseGeminiEvent):
    """Timeout waiting for events (used internally)."""

    type: Literal["timeout"] = "timeout"


class GeminiUnknownEvent(BaseGeminiEvent):
    """Unknown/unrecognized event type."""

    type: str = "unknown"
    raw: Optional[Dict[str, Any]] = None


class GeminiGoAwayEvent(BaseGeminiEvent):
    """Server is about to close the connection.

 The server sends this message to indicate the current connection will
 soon be terminated. The time_left field indicates remaining time before
 disconnection, allowing the client to prepare for reconnection.
 """

    type: Literal["go_away"] = "go_away"
    time_left_seconds: Optional[float] = None


class GeminiUsageEvent(BaseGeminiEvent):
    """Token usage reported by the Live API (LiveServerMessage.usage_metadata).

 Token detail lists are plain dicts of {"modality": str, "token_count": int},
 converted from the SDK's ModalityTokenCount objects.
 """

    type: Literal["usage"] = "usage"
    prompt_token_count: Optional[int] = None
    response_token_count: Optional[int] = None
    cached_content_token_count: Optional[int] = None
    thoughts_token_count: Optional[int] = None
    total_token_count: Optional[int] = None
    prompt_tokens_details: Optional[list] = None
    response_tokens_details: Optional[list] = None


class GeminiSessionResumptionEvent(BaseGeminiEvent):
    """Session resumption update from the server.

 The server periodically sends these updates with a handle that can be
 used to resume the session after a connection drop. The handle should
 be stored and passed to the next connection.
 """

    type: Literal["session_resumption"] = "session_resumption"
    new_handle: Optional[str] = None
    resumable: bool = False


# =============================================================================
# Calc wire-session events (ADAPTER G9): new classes only, produced by
# the calc GeminiWireProvider (G5); the stock SDK provider never emits them.
# =============================================================================

# Close codes per ADAPTER G5 and Section 9: resumable codes reconnect, fatal codes end the run.
GEMINI_RESUMABLE_CLOSE_CODES: frozenset[int] = frozenset({1006, 1011, 1013})
GEMINI_FATAL_CLOSE_CODES: frozenset[int] = frozenset({1007, 1008})
GEMINI_NORMAL_CLOSE_CODE = 1000

DisconnectClassification = Literal["normal", "resumable", "fatal", "unknown"]


def classify_close_code(code: Optional[int]) -> DisconnectClassification:
    """Classify a websocket close code by the ADAPTER G5 table."""
    if code is None:
        return "unknown"
    if code == GEMINI_NORMAL_CLOSE_CODE:
        return "normal"
    if code in GEMINI_RESUMABLE_CLOSE_CODES:
        return "resumable"
    if code in GEMINI_FATAL_CLOSE_CODES:
        return "fatal"
    return "unknown"


class BaseGeminiWireEvent(BaseGeminiEvent):
    """Base for the calc wire events: every one carries its arrival stamp (ADAPTER Section 10)."""

    t_mono: Optional[float] = Field(
        default=None,
        description="EpisodeClock seconds: frame arrival for server events, "
        "send return for client actions",
    )
    session_gen: Optional[int] = Field(
        default=None, description="Live session generation the event belongs to"
    )


class GeminiToolCallCancellationEvent(BaseGeminiWireEvent):
    """Server cancelled pending function calls (toolCallCancellation.ids)."""

    type: Literal["tool_call.cancellation"] = "tool_call.cancellation"
    ids: List[str] = Field(
        default_factory=list,
        description="Gemini function-call ids the server cancelled",
    )


class GeminiVoiceActivityEvent(BaseGeminiWireEvent):
    """Server voice activity signal (voiceActivity)."""

    type: Literal["voice_activity"] = "voice_activity"
    activity_type: str = Field(
        default="",
        description='voiceActivityType, e.g. "ACTIVITY_START", "ACTIVITY_END"',
    )
    audio_offset_ms: Optional[float] = Field(
        default=None, description="audioOffset converted to milliseconds, when present"
    )


class GeminiGenerationCompleteEvent(BaseGeminiWireEvent):
    """Model finished generating the current response (serverContent.generationComplete)."""

    type: Literal["generation.complete"] = "generation.complete"


class GeminiTurnCompleteDetailEvent(GeminiTurnCompleteEvent):
    """turnComplete with the fields the stock event drops (ADAPTER G5).

 Subclasses GeminiTurnCompleteEvent so isinstance checks in existing code still match.
 """

    turn_complete_reason: Optional[str] = Field(
        default=None, description="serverContent.turnCompleteReason"
    )
    waiting_for_input: Optional[bool] = Field(
        default=None, description="serverContent.waitingForInput"
    )
    t_mono: Optional[float] = Field(
        default=None, description="EpisodeClock arrival time"
    )
    session_gen: Optional[int] = Field(
        default=None, description="Live session generation"
    )


class GeminiDisconnectEvent(BaseGeminiWireEvent):
    """The websocket closed; classification follows classify_close_code."""

    type: Literal["disconnect"] = "disconnect"
    code: Optional[int] = None
    reason: str = ""
    classification: DisconnectClassification = "unknown"


class GeminiReconnectEvent(BaseGeminiWireEvent):
    """A reconnect attempt on a new session generation (ADAPTER Section 9)."""

    type: Literal["session.reconnect"] = "session.reconnect"
    phase: Literal["start", "ok", "failed"] = "start"
    gap_ms: Optional[float] = Field(
        default=None, description="Time without a live session, in ms"
    )
    resumption_handle_sha256: Optional[str] = Field(
        default=None,
        description="sha256 of the handle used; the handle itself is never logged",
    )
    error: Optional[str] = None


class GeminiSetupEvent(BaseGeminiWireEvent):
    """Setup handshake outcome (setupComplete, or the rejecting close) with the setup echo (G23)."""

    type: Literal["setup"] = "setup"
    accepted: bool = False
    setup_sha256: Optional[str] = Field(
        default=None, description="sha256 of the exact setup bytes sent"
    )
    equals_bundle: Optional[bool] = Field(
        default=None, description="True when the bytes sent equal the bundle setup file"
    )
    model: Optional[str] = None
    settings: Optional[str] = None  # the call's settings label (was arm)
    close_code: Optional[int] = None
    close_reason: str = ""


class GeminiExtendedUsageEvent(GeminiUsageEvent):
    """usageMetadata with per-modality prompt counts, incl. IMAGE and VIDEO (ADAPTER Section 10).

 Subclasses GeminiUsageEvent so the stock usage accounting still applies.
 """

    tool_use_prompt_token_count: Optional[int] = None
    text_tokens: Optional[int] = None
    audio_tokens: Optional[int] = None
    image_tokens: Optional[int] = None
    video_tokens: Optional[int] = None
    t_mono: Optional[float] = Field(
        default=None, description="EpisodeClock arrival time"
    )
    session_gen: Optional[int] = Field(
        default=None, description="Live session generation"
    )


# =============================================================================
# Type Aliases
# =============================================================================

GeminiEvent = Union[
    GeminiAudioDeltaEvent,
    GeminiAudioDoneEvent,
    GeminiTextDeltaEvent,
    GeminiInputTranscriptionEvent,
    GeminiInterruptionEvent,
    GeminiTurnCompleteEvent,
    GeminiFunctionCallDoneEvent,
    GeminiErrorEvent,
    GeminiTimeoutEvent,
    GeminiUnknownEvent,
    GeminiGoAwayEvent,
    GeminiUsageEvent,
    GeminiSessionResumptionEvent,
]

# every event the calc wire provider may emit: the stock set plus the G9 classes
GeminiWireEvent = Union[
    GeminiEvent,
    GeminiToolCallCancellationEvent,
    GeminiVoiceActivityEvent,
    GeminiGenerationCompleteEvent,
    GeminiTurnCompleteDetailEvent,
    GeminiDisconnectEvent,
    GeminiReconnectEvent,
    GeminiSetupEvent,
    GeminiExtendedUsageEvent,
]
