"""Abstract base classes and factory for audio native adapters.
DiscreteTimeAdapter: Tick-based pattern for discrete-time simulation.
 - run_tick as the primary method
 - Audio time is the primary clock
 - Used by DiscreteTimeAudioNativeAgent

create_adapter: Factory function that validates parameters and constructs
 the appropriate adapter subclass for a given provider.
"""

import asyncio
from abc import ABC, abstractmethod
from pathlib import Path
from typing import (  # Sequence for run_tick video_frames
    TYPE_CHECKING,
    Any,
    Awaitable,
    Callable,
    List,
    Optional,
    Sequence,
    Tuple,
)

from loguru import logger

from tau2.config import (
    DEFAULT_AUDIO_NATIVE_MODELS,
    DEFAULT_AUDIO_NATIVE_REASONING_EFFORT,
    DEFAULT_AUDIO_NATIVE_VOIP_PACKET_INTERVAL_MS,
    DEFAULT_SEND_AUDIO_INSTANT,
    TELEPHONY_ULAW_SILENCE,
)
from tau2.data_model.audio import (  # AudioEncoding for silence_byte_for
    TELEPHONY_AUDIO_FORMAT,
    AudioEncoding,
    AudioFormat,
)
from tau2.data_model.usage import UsageRecord
from tau2.environment.tool import Tool
from tau2.voice.audio_native.tick_result import (
    TickResult,
    UtteranceTranscript,
    buffer_excess_audio,
    get_proportional_transcript,
)

if TYPE_CHECKING:
    from tau2.voice.audio_native.openai.live_config import LiveConfig


# padding byte per external encoding (ADAPTER G11, 5.1: PCM16 pads with 0x00)
def silence_byte_for(audio_format: AudioFormat) -> bytes:
    """One byte that, repeated, is digital silence in ``audio_format``.

 mu-law 0x7f, A-law 0xd5, unsigned 8-bit PCM 0x80, signed PCM 0x00.
 """
    encoding = audio_format.encoding
    if encoding == AudioEncoding.ULAW:
        return TELEPHONY_ULAW_SILENCE
    if encoding == AudioEncoding.ALAW:
        return b"\xd5"
    if encoding == AudioEncoding.PCM_U8:
        return b"\x80"
    return b"\x00"


class DiscreteTimeAdapter(ABC):
    """Abstract base class for discrete-time audio native adapters.

 This adapter pattern is designed for discrete-time simulation where:
 - Audio time is the primary clock (not wall-clock time)
 - Interaction happens in fixed-duration "ticks"
 - Each tick: send user audio, receive agent audio (capped to tick duration)

 The primary method is run_tick, which handles one tick of the simulation.

 Attributes:
 tick_duration_ms: Duration of each tick in milliseconds.
 audio_format: Audio format for the external interface (user audio in,
 agent audio out). Defaults to telephony (8kHz μ-law).
 bytes_per_tick: Maximum agent audio bytes per tick, derived from
 tick_duration_ms and audio_format.

 Usage:
 adapter = SomeAdapter(tick_duration_ms=200)
 adapter.connect(system_prompt, tools, vad_config, modality="audio")

 for tick in range(max_ticks):
 result = adapter.run_tick(user_audio_bytes, tick_number=tick)
 # result.get_played_agent_audio - padded to exactly bytes_per_tick
 # result.agent_audio_data - raw audio (for speech detection)
 # result.proportional_transcript - text for this tick
 # result.events - all API events received

 adapter.disconnect
 """

    def __init__(
        self,
        tick_duration_ms: int,
        audio_format: Optional[AudioFormat] = None,
        send_audio_instant: bool = DEFAULT_SEND_AUDIO_INSTANT,
    ):
        """Initialize the adapter.

 Args:
 tick_duration_ms: Duration of each tick in milliseconds. Must be > 0.
 audio_format: Audio format for the external interface. Defaults to
 telephony (8kHz μ-law). Subclasses may pass a different format
 if their provider uses a non-telephony external format.
 send_audio_instant: If True, send all audio in one call per tick.
 If False, send in VoIP-style 20ms chunks with sleeps.

 Raises:
 ValueError: If tick_duration_ms is <= 0.
 """
        if tick_duration_ms <= 0:
            raise ValueError(f"tick_duration_ms must be > 0, got {tick_duration_ms}")

        self.tick_duration_ms = tick_duration_ms
        self.audio_format = audio_format or TELEPHONY_AUDIO_FORMAT
        self.bytes_per_tick = int(
            self.audio_format.bytes_per_second * tick_duration_ms / 1000
        )
        self.send_audio_instant = send_audio_instant
        self.realtime_pacing = False
        self._next_tick_start: float | None = None
        self._voip_interval_ms = DEFAULT_AUDIO_NATIVE_VOIP_PACKET_INTERVAL_MS

        # Shared tick state (managed by _async_run_tick template)
        self._tick_count: int = 0
        self._cumulative_user_audio_ms: int = 0
        self._buffered_agent_audio: List[Tuple[bytes, Optional[str]]] = []
        self._utterance_transcripts: dict[str, UtteranceTranscript] = {}
        self._current_item_id: Optional[str] = None
        self._skip_item_id: Optional[str] = None
        self._pending_tool_results: List[Tuple] = []

        # Optional item-ID mapping (used by Nova where audio and text have
        # different content IDs). Subclasses that need it should populate this
        # dict; get_proportional_transcript will forward it automatically.
        self._item_id_map: Optional[dict[str, str]] = None

        # Usage ledger. Survives disconnect (which only clears tick buffers)
        # so the orchestrator can collect usage after the agent is stopped.
        self._usage_records: List[UsageRecord] = []
        self._tick_usage_buffer: List[UsageRecord] = []
        self._current_tick_number: Optional[int] = None

        # per-tick calc inputs for _execute_tick (C-1 row 9); stock adapters ignore them
        self._tick_video_frames: Sequence[Any] = ()
        self._tick_deadline_mono: Optional[float] = None
        self._warned_deadline_without_clock = False

    @abstractmethod
    def connect(
        self,
        system_prompt: str,
        tools: List[Tool],
        vad_config: Any,
        modality: str = "audio",
    ) -> None:
        """Connect to the API and configure the session.

 Args:
 system_prompt: System prompt for the agent.
 tools: List of tools the agent can use.
 vad_config: VAD configuration (e.g., OpenAIVADConfig).
 modality: "audio" for full audio, "audio_in_text_out" for audio input only.
 """
        raise NotImplementedError

    @abstractmethod
    def disconnect(self) -> None:
        """Disconnect from the API and clean up resources."""
        raise NotImplementedError

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Check if the adapter is connected to the API."""
        raise NotImplementedError

    @abstractmethod
    def run_tick(
        self,
        user_audio: bytes,
        tick_number: Optional[int] = None,
        video_frames: Optional[Sequence[Any]] = None,  # C-1 row 9
        deadline_mono: Optional[float] = None,  # C-1 row 9, C-4
    ) -> TickResult:
        """Run one tick of the simulation.

 Subclasses implement this to bridge sync/async (e.g., via BackgroundAsyncLoop).
 The async work should delegate to _async_run_tick which provides the
 shared tick lifecycle (buffering, transcript, etc.).

 Args:
 user_audio: User audio bytes for this tick (in audio_format encoding).
 tick_number: Optional tick number for logging/tracking.
 video_frames: Frames to send before this tick's audio (calc adapters
 only). Stock adapters do not accept it, and the agent forwards it
 only when it is not None.
 deadline_mono: EpisodeClock deadline of this tick from the harness
 Pacer (calc adapters only; same forwarding rule).

 Returns:
 TickResult with capped audio, proportional transcript, events.
 """
        raise NotImplementedError

    def send_tool_result(
        self,
        call_id: str,
        result: str,
        request_response: bool = True,
        is_error: bool = False,
    ) -> None:
        """Queue a tool result to be sent in the next tick."""
        self._pending_tool_results.append((call_id, result, request_response, is_error))
        logger.debug(f"Queued tool result for call_id={call_id}")

    def clear_buffers(self) -> None:
        """Reset all internal tick state.

 Note: the usage ledger is deliberately NOT cleared — usage must
 survive disconnect so it can be collected at simulation end.
 """
        self._buffered_agent_audio.clear()
        self._next_tick_start = None
        self._utterance_transcripts.clear()
        self._pending_tool_results.clear()
        self._skip_item_id = None

    # -----------------------------------------------------------------------
    # Usage tracking
    # -----------------------------------------------------------------------

    def record_usage(self, record: UsageRecord) -> None:
        """Record a usage observation from the provider.

 Appends to the session ledger (returned by get_usage_records) and to
 the current tick's buffer (drained into TickResult.usage_records).
 """
        if record.tick_number is None:
            record.tick_number = self._current_tick_number
        self._usage_records.append(record)
        self._tick_usage_buffer.append(record)

    def get_usage_records(self) -> List[UsageRecord]:
        """All usage records collected over the adapter's lifetime.

 Safe to call after disconnect. Subclasses may override to append
 live counters (e.g. LiveKit's cumulative STT audio meter).
 """
        return list(self._usage_records)

    # -----------------------------------------------------------------------
    # Tick lifecycle template
    # -----------------------------------------------------------------------

    async def _async_run_tick(
        self,
        user_audio: bytes,
        tick_number: int,
        video_frames: Optional[Sequence[Any]] = (),  # C-1 row 9
        deadline_mono: Optional[float] = None,  # C-1 row 9, C-4
    ) -> TickResult:
        """Template method for the tick lifecycle.

 Handles shared pre/post processing around _execute_tick:
 - Run the _before_tick_io hook (no-op unless overridden) - Flush pending tool results
 - Create TickResult with timing info
 - Prepend buffered audio from previous tick
 - Call _execute_tick for provider-specific work
 - Cap audio to bytes_per_tick, buffer excess
 - Compute proportional transcript
 - Update cumulative state

 Subclasses implement _execute_tick and _flush_pending_tool_results.
 With the defaults (no frames, no deadline) the lifecycle is unchanged; a
 calc adapter reads ``self._tick_video_frames`` and ``self._tick_deadline_mono``
 inside _execute_tick.
 """
        tick_start = asyncio.get_running_loop().time()
        if self.realtime_pacing:
            if self._next_tick_start is not None:
                tick_start = self._next_tick_start
            self._next_tick_start = tick_start + self.tick_duration_ms / 1000
        self._current_tick_number = tick_number
        # expose this tick's calc inputs to _execute_tick (C-1 row 9)
        self._tick_video_frames = (
            tuple(video_frames) if video_frames is not None else ()
        )
        self._tick_deadline_mono = deadline_mono

        # reconnect ordering hook before the result flush (ADAPTER G8, Section 9)
        await self._before_tick_io(tick_number)

        # 1. Flush pending tool results
        await self._flush_pending_tool_results()

        # 2. Create tick result
        result = TickResult(
            tick_number=tick_number,
            audio_sent_bytes=len(user_audio),
            audio_sent_duration_ms=(
                len(user_audio) / self.audio_format.bytes_per_second
            )
            * 1000,
            user_audio_data=user_audio,
            cumulative_user_audio_at_tick_start_ms=self._cumulative_user_audio_ms,
            bytes_per_tick=self.bytes_per_tick,
            bytes_per_second=self.audio_format.bytes_per_second,
            silence_byte=self._tick_silence_byte(),  # G11: format-aware via override
        )

        # 3. Prepend buffered audio from previous tick
        result.agent_audio_chunks = self._buffered_agent_audio
        self._buffered_agent_audio = []

        # 4. Carry over skip state
        result.skip_item_id = self._skip_item_id

        # 5. Provider-specific: send audio, receive events, process events
        await self._execute_tick(user_audio, tick_number, result, tick_start)

        # 6. Record simulation timing
        result.tick_sim_duration_ms = result.audio_sent_duration_ms

        # 7. Cap audio to bytes_per_tick, buffer excess for next tick
        self._buffered_agent_audio = self._cap_tick_audio(result)  # G22 seam

        # 8. Compute proportional transcript
        result.proportional_transcript = get_proportional_transcript(
            result.agent_audio_chunks,
            self._utterance_transcripts,
            item_id_map=self._item_id_map,
        )

        # 9. Update skip state for next tick
        self._skip_item_id = result.skip_item_id

        # 9b. Drain usage records reported during this tick
        if self._tick_usage_buffer:
            result.usage_records.extend(self._tick_usage_buffer)
            self._tick_usage_buffer.clear()

        # 10. Update cumulative user audio tracking
        self._cumulative_user_audio_ms += int(result.audio_sent_duration_ms)

        # 11. Enforce minimum tick duration (safety net)
        elapsed = asyncio.get_running_loop().time() - tick_start
        remaining = (self.tick_duration_ms / 1000) - elapsed
        # with a Pacer deadline and an episode clock the floor ends at deadline_mono (C-4, ADAPTER 5.2)
        if deadline_mono is not None:
            remaining = self._remaining_until_deadline(deadline_mono, remaining)
        if remaining > 0:
            await asyncio.sleep(remaining)

        logger.info(f"Tick {tick_number} completed:\n{result.summary()}")
        return result

    # -----------------------------------------------------------------------
    # Overridable seams; the defaults reproduce vendor behaviour
    # -----------------------------------------------------------------------

    async def _before_tick_io(self, tick_number: int) -> None:
        """Run before any session I/O of a tick, ahead of the tool-result flush.

 No-op here. The calc adapter overrides it to perform a pending reconnect
 so nothing is flushed to a socket that is about to be replaced (ADAPTER G8,
 Section 9).
 """
        return None

    def _tick_silence_byte(self) -> bytes:
        """Padding byte for TickResult.get_played_agent_audio.

 Vendor behaviour pads with mu-law silence whatever the format; an adapter
 with a PCM16 external format overrides this with
 ``silence_byte_for(self.audio_format)`` (ADAPTER G11, 5.1).
 """
        return TELEPHONY_ULAW_SILENCE

    def _cap_tick_audio(self, result: TickResult) -> List[Tuple[bytes, Optional[str]]]:
        """Cap ``result.agent_audio_chunks`` to bytes_per_tick and return the excess.

 Default is buffer_excess_audio; the calc adapter overrides it to keep the
 24 kHz played-audio log aligned with what the cap releases (ADAPTER G22, 5.3).
 """
        return buffer_excess_audio(result, self.bytes_per_tick)

    def _episode_now(self) -> Optional[float]:
        """EpisodeClock time in seconds, or None when no episode clock is bound.

 deadline_mono is an EpisodeClock time; stock adapters have no such clock.
 The calc adapter returns its bound clock's now (harness C-3, C-4).
 """
        return None

    def _remaining_until_deadline(
        self, deadline_mono: float, default_remaining: float
    ) -> float:
        """Seconds the tick floor should still sleep for a Pacer deadline."""
        now_mono = self._episode_now()
        if now_mono is None:
            if not self._warned_deadline_without_clock:
                logger.warning(
                    f"{type(self).__name__}: deadline_mono given without an episode "
                    "clock; the tick floor falls back to tick_duration_ms"
                )
                self._warned_deadline_without_clock = True
            return default_remaining
        return deadline_mono - now_mono

    @abstractmethod
    async def _execute_tick(
        self,
        user_audio: bytes,
        tick_number: int,
        result: TickResult,
        tick_start: float,
    ) -> None:
        """Provider-specific tick execution. Mutate result in place.

 Args:
 user_audio: User audio bytes (in external format).
 tick_number: Current tick number.
 result: TickResult to populate with events, audio, etc.
 tick_start: asyncio loop time when the tick started. Use this
 to compute remaining time for receive_events_for_duration.

 Responsibilities:
 - Convert audio format if needed
 - Send audio to provider API
 - Receive events for the remaining tick duration
 - Process events (append to result.agent_audio_chunks,
 result.tool_calls, result.vad_events, result.events)
 - Track utterance transcripts via self._utterance_transcripts
 - Set result.was_truncated and result.skip_item_id on barge-in
 """
        raise NotImplementedError

    @abstractmethod
    async def _flush_pending_tool_results(self) -> None:
        """Send all pending tool results to the provider.

 Called at the start of each tick. Provider-specific because each
 API has different batching semantics (e.g., Gemini batches all
 results in one call, others send individually).

 After sending, clear self._pending_tool_results.
 """
        raise NotImplementedError

    # -----------------------------------------------------------------------
    # Shared helpers
    # -----------------------------------------------------------------------

    async def _send_audio_chunked(
        self,
        audio: bytes,
        send_fn: Callable[[bytes], Awaitable[None]],
        chunk_size: int,
    ) -> None:
        """Send audio either instantly or in VoIP-style chunks.

 Args:
 audio: Audio bytes to send (in provider's format).
 send_fn: Async callable that sends a chunk to the provider.
 chunk_size: Bytes per chunk when using VoIP-style sending.
 """
        if len(audio) == 0:
            return
        if self.send_audio_instant:
            await send_fn(audio)
        else:
            offset = 0
            while offset < len(audio):
                chunk = audio[offset : offset + chunk_size]
                await send_fn(chunk)
                offset += len(chunk)
                await asyncio.sleep(self._voip_interval_ms / 1000)


# ---------------------------------------------------------------------------
# Adapter factory
# ---------------------------------------------------------------------------

# Providers where the model is determined by the endpoint, not a parameter
_PROVIDERS_WITH_ENDPOINT_DETERMINED_MODEL: tuple[str, ...] = ()


def create_adapter(
    provider: str,
    tick_duration_ms: int,
    send_audio_instant: bool = DEFAULT_SEND_AUDIO_INSTANT,
    model: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    audio_format: Optional[AudioFormat] = None,
    cascaded_config: Any = None,
    live_config: Optional["LiveConfig"] = None,
    trace_path: Optional[Path] = None,
) -> Tuple[DiscreteTimeAdapter, str]:
    """Create a discrete-time adapter for the given provider.

 Validates parameter/provider compatibility, resolves the model default,
 constructs the appropriate adapter subclass, and returns both the adapter
 and the resolved model name.

 Args:
 provider: Provider identifier (openai, gemini, xai, nova, qwen,
 livekit).
 tick_duration_ms: Duration of each tick in milliseconds.
 send_audio_instant: If True, send audio in one call per tick.
 model: Model identifier. If None, uses the provider's default.
 audio_format: Audio format for external communication. Defaults to
 telephony (8kHz μ-law).
 cascaded_config: Configuration for cascaded providers (livekit).
 live_config: Frontend and delegated backend configuration for OpenAI Live.
 trace_path: Optional private protocol trace for OpenAI Live.

 Returns:
 Tuple of (adapter, resolved_model).

 Raises:
 ValueError: If the provider is unknown.
 """
    # --- Resolve reasoning_effort default ---
    if reasoning_effort is None:
        reasoning_effort = DEFAULT_AUDIO_NATIVE_REASONING_EFFORT.get(provider)

    # --- Resolve model default ---
    if model is None:
        if provider == "livekit":
            from tau2.voice.audio_native.livekit.config import CascadedConfig

            config = cascaded_config or CascadedConfig()
            model = config.llm.model
        else:
            model = DEFAULT_AUDIO_NATIVE_MODELS[provider]
        logger.debug(
            f"No model provided, using default model for provider {provider}: {model}"
        )
    elif provider in _PROVIDERS_WITH_ENDPOINT_DETERMINED_MODEL:
        logger.warning(
            f"model='{model}' was provided but the '{provider}' provider's model "
            f"is determined by its endpoint — the provided model will be ignored."
        )

    # --- Construct adapter ---
    adapter: DiscreteTimeAdapter
    if provider == "openai":
        from tau2.voice.audio_native.openai.discrete_time_adapter import (
            DiscreteTimeOpenAIAdapter,
        )

        adapter = DiscreteTimeOpenAIAdapter(
            tick_duration_ms=tick_duration_ms,
            send_audio_instant=send_audio_instant,
            model=model,
            reasoning_effort=reasoning_effort,
            audio_format=audio_format,
        )
    elif provider == "openai_live":
        from tau2.voice.audio_native.openai.live_adapter import (
            DiscreteTimeOpenAILiveAdapter,
        )

        if live_config is None:
            raise ValueError("openai_live requires live_config with a backend model")
        adapter = DiscreteTimeOpenAILiveAdapter(
            tick_duration_ms=tick_duration_ms,
            model=model,
            config=live_config,
            reasoning_effort=reasoning_effort,
            send_audio_instant=send_audio_instant,
            audio_format=audio_format,
            trace_path=trace_path,
        )
    elif provider == "gemini":
        from tau2.voice.audio_native.gemini.discrete_time_adapter import (
            DiscreteTimeGeminiAdapter,
        )

        # forward audio_format only when a non-telephony format is given (ADAPTER G11)
        gemini_kwargs: dict[str, Any] = {}
        if audio_format is not None and audio_format != TELEPHONY_AUDIO_FORMAT:
            gemini_kwargs["audio_format"] = audio_format
        adapter = DiscreteTimeGeminiAdapter(
            tick_duration_ms=tick_duration_ms,
            send_audio_instant=send_audio_instant,
            model=model,
            reasoning_effort=reasoning_effort,
            **gemini_kwargs,
        )
    elif provider == "xai":
        from tau2.voice.audio_native.xai.discrete_time_adapter import (
            DiscreteTimeXAIAdapter,
        )

        adapter = DiscreteTimeXAIAdapter(
            tick_duration_ms=tick_duration_ms,
            send_audio_instant=send_audio_instant,
            model=model,
            reasoning_effort=reasoning_effort,
        )
    elif provider == "nova":
        from tau2.voice.audio_native.nova.discrete_time_adapter import (
            DiscreteTimeNovaAdapter,
        )

        adapter = DiscreteTimeNovaAdapter(
            tick_duration_ms=tick_duration_ms,
            send_audio_instant=send_audio_instant,
            model=model,
            reasoning_effort=reasoning_effort,
        )
    elif provider == "qwen":
        from tau2.voice.audio_native.qwen.discrete_time_adapter import (
            DiscreteTimeQwenAdapter,
        )

        adapter = DiscreteTimeQwenAdapter(
            tick_duration_ms=tick_duration_ms,
            send_audio_instant=send_audio_instant,
            model=model,
            reasoning_effort=reasoning_effort,
        )
    elif provider == "livekit":
        from tau2.voice.audio_native.livekit.config import CascadedConfig
        from tau2.voice.audio_native.livekit.discrete_time_adapter import (
            LiveKitCascadedAdapter,
        )

        config = cascaded_config or CascadedConfig()
        adapter = LiveKitCascadedAdapter(
            tick_duration_ms=tick_duration_ms,
            cascaded_config=config,
            send_audio_instant=send_audio_instant,
            audio_format=audio_format,
        )
    else:
        raise ValueError(f"Unknown provider: {provider}")

    return adapter, model
