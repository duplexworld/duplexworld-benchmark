"""
Gemini Live API implementation for audio native adapters.
"""

from tau2.voice.audio_native.gemini.discrete_time_adapter import (
    DiscreteTimeGeminiAdapter,
)

# this block also imports the calc wire-session events (ADAPTER G9)
from tau2.voice.audio_native.gemini.events import (
    BaseGeminiEvent,
    BaseGeminiWireEvent,
    GeminiAudioDeltaEvent,
    GeminiAudioDoneEvent,
    GeminiDisconnectEvent,
    GeminiErrorEvent,
    GeminiEvent,
    GeminiExtendedUsageEvent,
    GeminiFunctionCallDoneEvent,
    GeminiGenerationCompleteEvent,
    GeminiInputTranscriptionEvent,
    GeminiInterruptionEvent,
    GeminiReconnectEvent,
    GeminiSetupEvent,
    GeminiTextDeltaEvent,
    GeminiTimeoutEvent,
    GeminiToolCallCancellationEvent,
    GeminiTurnCompleteDetailEvent,
    GeminiTurnCompleteEvent,
    GeminiUnknownEvent,
    GeminiVoiceActivityEvent,
    GeminiWireEvent,
    classify_close_code,
)
from tau2.voice.audio_native.gemini.provider import (
    GeminiLiveProvider,
    GeminiVADConfig,
    GeminiVADMode,
)

__all__ = [
    # Events
    "BaseGeminiEvent",
    "GeminiEvent",
    "GeminiAudioDeltaEvent",
    "GeminiAudioDoneEvent",
    "GeminiTextDeltaEvent",
    "GeminiInputTranscriptionEvent",
    "GeminiInterruptionEvent",
    "GeminiTurnCompleteEvent",
    "GeminiFunctionCallDoneEvent",
    "GeminiErrorEvent",
    "GeminiTimeoutEvent",
    "GeminiUnknownEvent",
    # calc wire-session events (ADAPTER G9)
    "BaseGeminiWireEvent",
    "GeminiWireEvent",
    "GeminiToolCallCancellationEvent",
    "GeminiVoiceActivityEvent",
    "GeminiGenerationCompleteEvent",
    "GeminiTurnCompleteDetailEvent",
    "GeminiDisconnectEvent",
    "GeminiReconnectEvent",
    "GeminiSetupEvent",
    "GeminiExtendedUsageEvent",
    "classify_close_code",
    # Provider
    "GeminiLiveProvider",
    "GeminiVADConfig",
    "GeminiVADMode",
    # Adapter
    "DiscreteTimeGeminiAdapter",
]
