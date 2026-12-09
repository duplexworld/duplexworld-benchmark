# Gemini Live wire provider for the calc adapter: stamped parsing, dispatch on arrival, close classification (ADAPTER G5, G21)
"""``GeminiWireProvider``: server messages of one ``LiveWireSession`` turned into stamped events.

ADAPTER G5 mirrors the SDK provider's receive path (GP:880-1041, GP:1294-1455) without editing it:

- every frame is stamped at arrival by the session (``t_mono``) and parsed into the existing
 ``events.py`` classes: ``toolCall``, ``toolCallCancellation``, ``voiceActivity``,
 ``generationComplete``, ``turnComplete`` (with ``turnCompleteReason`` and ``waitingForInput``),
 ``interrupted``, input and output transcriptions (with ``finished``), ``usageMetadata`` (IMAGE and
 VIDEO counts), ``goAway`` and ``sessionResumptionUpdate``;
- exactly one ``turn.complete`` per server ``turnComplete`` (the stock loop emits a second one at
 the end of every SDK turn iterator, T2 D12);
- a closed socket is classified by ``classify_close_code`` (1006, 1011, 1013 resumable; 1007, 1008
 fatal); a close the client did not ask for makes the provider dead, and ``raise_if_dead`` raises
 it in the next ``run_tick``;
- unknown top-level keys are logged and kept as ``GeminiUnknownEvent``, never fatal.

G21: each parsed event is handed to ``on_event`` from the receive loop at arrival, in message
order, before the next frame is read. A function call's synthetic id is assigned once, here, and is
the ``call_id`` on the event, the ``ToolCall`` and every record. Each callback runs in its own
try/except; a failure goes to ``on_callback_error`` and the remaining events are still delivered.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from loguru import logger

from tau2.voice.audio_native.gemini.events import (
    GeminiAudioDeltaEvent,
    GeminiAudioDoneEvent,
    GeminiDisconnectEvent,
    GeminiExtendedUsageEvent,
    GeminiFunctionCallDoneEvent,
    GeminiGenerationCompleteEvent,
    GeminiGoAwayEvent,
    GeminiInputTranscriptionEvent,
    GeminiInterruptionEvent,
    GeminiSessionResumptionEvent,
    GeminiSetupEvent,
    GeminiTextDeltaEvent,
    GeminiToolCallCancellationEvent,
    GeminiTurnCompleteDetailEvent,
    GeminiUnknownEvent,
    GeminiVoiceActivityEvent,
    classify_close_code,
)
from tau2.voice.audio_native.gemini.live_config import BundleSetup
from tau2.voice.audio_native.gemini.wire_session import (
    LiveWireSession,
    SetupResult,
    parse_duration_s,
)

__all__ = [
    "GeminiSessionError",
    "StampedEvent",
    "GeminiWireProvider",
    "KNOWN_SERVER_FIELDS",
]

# Server envelope fields (R3 Section 1): usageMetadata and voiceActivity ride along with one of the rest.
KNOWN_SERVER_FIELDS: frozenset[str] = frozenset(
    {
        "setupComplete",
        "serverContent",
        "toolCall",
        "toolCallCancellation",
        "goAway",
        "sessionResumptionUpdate",
        "usageMetadata",
        "voiceActivity",
    }
)
_KNOWN_SERVER_CONTENT_FIELDS: frozenset[str] = frozenset(
    {
        "modelTurn",
        "generationComplete",
        "turnComplete",
        "turnCompleteReason",
        "interrupted",
        "waitingForInput",
        "interactionStatus",
        "inputTranscription",
        "interimInputTranscription",
        "outputTranscription",
        "groundingMetadata",
        "urlContextMetadata",
    }
)


class GeminiSessionError(RuntimeError):
    """The Live session ended or failed; raised by the next ``run_tick`` (ADAPTER G5).

 A RuntimeError so the agent's existing ``run_tick`` error path applies (AG:465-468).
 """

    def __init__(
        self,
        message: str,
        *,
        code: Optional[int] = None,
        reason: str = "",
        classification: str = "unknown",
    ):
        super().__init__(message)
        self.code = code
        self.reason = reason
        self.classification = classification


@dataclass(frozen=True)
class StampedEvent:
    """One parsed server event with its arrival stamp and Section 10 record.

 ``kind`` is the ADAPTER Section 10 event name the adapter logs for it, or None for events that
 are not logged on their own (audio deltas, audio done, unknown fields). ``payload`` is the
 JSON-safe record (never audio bytes, never a resumption handle).
 """

    t_mono: float
    session_gen: int
    event: Any
    kind: Optional[str] = None
    payload: Mapping[str, Any] = field(default_factory=dict)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _token_details(details: Any) -> Optional[list[dict[str, Any]]]:
    """Wire ``[{modality, tokenCount}]`` to the stock ``[{modality, token_count}]`` shape."""
    if not details:
        return None
    out = []
    for entry in details:
        if isinstance(entry, Mapping):
            out.append(
                {
                    "modality": entry.get("modality"),
                    "token_count": entry.get("tokenCount"),
                }
            )
    return out or None


def _modality_sum(details: Optional[list[dict[str, Any]]], name: str) -> Optional[int]:
    if not details:
        return None
    total: Optional[int] = None
    for entry in details:
        if str(entry.get("modality", "")).upper() == name:
            total = (total or 0) + int(entry.get("token_count") or 0)
    return total


class GeminiWireProvider:
    """Owns one ``LiveWireSession`` and turns its frames into ``StampedEvent`` (ADAPTER G5, G21).

 Lives on the adapter's event loop: construct, ``connect`` and ``close`` it there.

 Args:
 endpoint, api_key: passed to the session (the key is never logged).
 setup: the bundle setup file (``live_config.load_bundle_setup``).
 clock: EpisodeClock.
 settings, model: the call's settings label and the model, recorded on the ``live_setup`` event.
 on_event: ``on_event(StampedEvent)`` for every parsed event, at arrival, in order.
 on_callback_error: ``on_callback_error(where, exc, context)`` when ``on_event`` raises.
 session_kwargs: timeouts forwarded to ``LiveWireSession``.
 """

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        setup: BundleSetup,
        clock: Any,
        settings: str,
        model: str,
        on_event: Optional[Callable[[StampedEvent], None]] = None,
        on_callback_error: Optional[
            Callable[[str, BaseException, Mapping[str, Any]], None]
        ] = None,
        **session_kwargs: Any,
    ):
        self._setup = setup
        self._clock = clock
        self.settings = settings
        self.model = model
        self.on_event = on_event
        self.on_callback_error = on_callback_error
        self.session = LiveWireSession(
            endpoint,
            api_key,
            setup.message(),
            clock,
            self._on_message,
            self._on_close,
            **session_kwargs,
        )
        self._pending: list[StampedEvent] = []
        self._dead: Optional[GeminiSessionError] = None
        self._item_counter = 0
        self._current_item_id: Optional[str] = None
        self._call_counter = 0
        self._used_call_ids: set[str] = set()
        self._warned_unknown: set[str] = set()
        self.last_setup: Optional[SetupResult] = None

    # ------------------------------------------------------------------ state
    @property
    def session_gen(self) -> int:
        return self.session.session_gen

    @property
    def is_connected(self) -> bool:
        return self.session.is_open and self._dead is None

    @property
    def dead_error(self) -> Optional[GeminiSessionError]:
        return self._dead

    def raise_if_dead(self) -> None:
        """Raise the error that ended the session, if any (G5: death surfaces in the next tick)."""
        if self._dead is not None:
            raise self._dead

    def take_events(self) -> list[StampedEvent]:
        """Every event parsed since the last call, in arrival order."""
        events, self._pending = self._pending, []
        return events

    @property
    def current_item_id(self) -> Optional[str]:
        return self._current_item_id

    # ------------------------------------------------------------------ connect and close
    async def connect(self, resumption_handle: Optional[str] = None) -> SetupResult:
        """Connect (a new generation after the first), then record ``live_setup`` with the echo (G23).

 ``equals_bundle`` is True when the bytes sent are the bundle file's bytes (on a resume: the
 bundle message with exactly the resumption handle injected).
 """
        result = await self.session.connect(resumption_handle)
        self.last_setup = result
        sent = self.session.last_setup_bytes
        # G23: the bytes sent against the bundle file (with the handle injected on a resume)
        equals_bundle: Optional[bool] = (
            None if sent is None else sent == self._setup.bytes_for(resumption_handle)
        )
        if result.accepted:
            self._dead = None
            self._rotate_item()
        t = (
            result.t_setup_complete
            if result.t_setup_complete is not None
            else float(self._clock.now())
        )
        event = GeminiSetupEvent(
            accepted=result.accepted,
            setup_sha256=self.session.setup_sha256 or None,
            equals_bundle=equals_bundle,
            model=self.model,
            settings=self.settings,
            close_code=result.close_code,
            close_reason=result.close_reason,
            t_mono=t,
            session_gen=self.session.session_gen,
        )
        self._deliver(
            StampedEvent(
                t,
                self.session.session_gen,
                event,
                "live_setup",
                {
                    "accepted": result.accepted,
                    "model": self.model,
                    "settings": self.settings,  # the settings label (records before "arm")
                    "setup_sha256": self.session.setup_sha256 or None,
                    "bundle_sha256": self._setup.sha256,
                    "equals_bundle": equals_bundle,
                    "setup_file": self._setup.path.name,
                    "resumed": resumption_handle is not None,
                    "close_code": result.close_code,
                    "close_reason": result.close_reason,
                },
            )
        )
        return result

    async def close(self, code: int = 1000) -> None:
        await self.session.close(code)

    # ------------------------------------------------------------------ callbacks from the session
    def _deliver(self, se: StampedEvent) -> None:
        self._pending.append(se)
        if self.on_event is None:
            return
        try:
            self.on_event(se)
        except Exception as e:  # G21: isolated per event
            logger.error(
                f"GeminiWireProvider on_event failed for {type(se.event).__name__}: {e!r}"
            )
            if self.on_callback_error is not None:
                try:
                    self.on_callback_error(
                        "on_event",
                        e,
                        {"event": type(se.event).__name__, "kind": se.kind},
                    )
                except Exception as e2:
                    logger.error(f"on_callback_error raised: {e2!r}")

    def _on_close(self, info: dict) -> None:
        by = info.get("by", "server")
        code = info.get("code")
        classification = classify_close_code(code) if by == "server" else "normal"
        gen = int(info.get("session_gen", self.session.session_gen))
        t = float(info.get("t", self._clock.now()))
        if by == "server" and self._dead is None:
            self._dead = GeminiSessionError(
                f"Gemini Live session gen {gen} closed by the server "
                f"(code {code}, {classification}): {info.get('reason', '')}",
                code=code,
                reason=str(info.get("reason", "")),
                classification=classification,
            )
        event = GeminiDisconnectEvent(
            code=code,
            reason=str(info.get("reason", "")),
            classification=classification,
            t_mono=t,
            session_gen=gen,
        )
        self._deliver(
            StampedEvent(
                t,
                gen,
                event,
                "disconnect",
                {
                    "code": code,
                    "reason": str(info.get("reason", "")),
                    "classification": classification,
                    "by": by,
                },
            )
        )

    def _on_message(self, t: float, msg: dict) -> None:
        gen = self.session.session_gen
        for se in self._parse(t, gen, msg):
            self._deliver(se)

    # ------------------------------------------------------------------ parsing
    def _rotate_item(self) -> str:
        self._item_counter += 1
        self._current_item_id = f"g{self.session.session_gen}-i{self._item_counter}"
        return self._current_item_id

    def _item(self) -> str:
        return self._current_item_id or self._rotate_item()

    def _assign_call_id(self, gemini_id: str) -> str:
        if gemini_id and gemini_id not in self._used_call_ids:
            call_id = gemini_id
        elif gemini_id:
            n = 2
            while f"{gemini_id}#{n}" in self._used_call_ids:
                n += 1
            call_id = f"{gemini_id}#{n}"
        else:
            self._call_counter += 1
            call_id = f"gemini_g{self.session.session_gen}_{self._call_counter}"
        self._used_call_ids.add(call_id)
        return call_id

    def _parse(self, t: float, gen: int, msg: dict) -> list[StampedEvent]:
        out: list[StampedEvent] = []
        for key, value in msg.items():
            if key == "setupComplete":
                continue  # the session resolves the handshake; nothing to record mid-session
            if key == "serverContent" and isinstance(value, Mapping):
                out.extend(self._parse_server_content(t, gen, value))
            elif key == "toolCall" and isinstance(value, Mapping):
                for index, fc in enumerate(value.get("functionCalls") or []):
                    fc = fc if isinstance(fc, Mapping) else {}
                    gemini_id = str(fc.get("id") or "")
                    args = fc.get("args")
                    args = dict(args) if isinstance(args, Mapping) else {}
                    call_id = self._assign_call_id(gemini_id)
                    event = GeminiFunctionCallDoneEvent(
                        call_id=call_id, name=str(fc.get("name") or ""), arguments=args
                    )
                    out.append(
                        StampedEvent(
                            t,
                            gen,
                            event,
                            None,
                            {"gemini_id": gemini_id, "index": index},
                        )
                    )
            elif key == "toolCallCancellation" and isinstance(value, Mapping):
                ids = [str(i) for i in value.get("ids") or []]
                event = GeminiToolCallCancellationEvent(
                    ids=ids, t_mono=t, session_gen=gen
                )
                out.append(StampedEvent(t, gen, event, None, {"gemini_ids": ids}))
            elif key == "voiceActivity" and isinstance(value, Mapping):
                kind = str(value.get("type") or value.get("voiceActivityType") or "")
                offset_s = parse_duration_s(value.get("audioOffset"))
                offset_ms = None if offset_s is None else offset_s * 1000.0
                event = GeminiVoiceActivityEvent(
                    activity_type=kind,
                    audio_offset_ms=offset_ms,
                    t_mono=t,
                    session_gen=gen,
                )
                out.append(
                    StampedEvent(
                        t,
                        gen,
                        event,
                        "voice_activity",
                        {"type": kind, "audio_offset_ms": offset_ms},
                    )
                )
            elif key == "usageMetadata" and isinstance(value, Mapping):
                out.append(self._parse_usage(t, gen, value))
            elif key == "goAway" and isinstance(value, Mapping):
                left = parse_duration_s(value.get("timeLeft"))
                event = GeminiGoAwayEvent(time_left_seconds=left)
                out.append(
                    StampedEvent(
                        t,
                        gen,
                        event,
                        "go_away",
                        {"time_left": left, "deadline": self.session.go_away_deadline},
                    )
                )
            elif key == "sessionResumptionUpdate" and isinstance(value, Mapping):
                handle = value.get("newHandle") or None
                resumable = bool(value.get("resumable"))
                # the handle itself stays in the session; records carry only its hash
                event = GeminiSessionResumptionEvent(
                    new_handle=None, resumable=resumable
                )
                out.append(
                    StampedEvent(
                        t,
                        gen,
                        event,
                        "resumption_update",
                        {
                            "resumable": resumable,
                            "handle_sha256": _sha256_text(handle) if handle else None,
                        },
                    )
                )
            else:
                if key not in self._warned_unknown:
                    self._warned_unknown.add(key)
                    logger.warning(
                        f"GeminiWireProvider: unknown server field {key!r} ignored"
                    )
                out.append(
                    StampedEvent(
                        t,
                        gen,
                        GeminiUnknownEvent(raw={"field": key}),
                        None,
                        {"field": key},
                    )
                )
        return out

    def _parse_server_content(
        self, t: float, gen: int, sc: Mapping[str, Any]
    ) -> list[StampedEvent]:
        out: list[StampedEvent] = []
        item = self._item()
        model_turn = sc.get("modelTurn")
        if isinstance(model_turn, Mapping):
            for part in model_turn.get("parts") or []:
                inline = (
                    (part or {}).get("inlineData")
                    if isinstance(part, Mapping)
                    else None
                )
                if not isinstance(inline, Mapping):
                    continue
                if not str(inline.get("mimeType", "")).startswith("audio/"):
                    continue
                data = inline.get("data") or ""
                pcm = base64.b64decode(data + "=" * (-len(data) % 4))
                if pcm:
                    out.append(
                        StampedEvent(
                            t, gen, GeminiAudioDeltaEvent(data=pcm, item_id=item)
                        )
                    )
        out_tx = sc.get("outputTranscription")
        if isinstance(out_tx, Mapping):
            text = str(out_tx.get("text") or "")
            finished = out_tx.get("finished")
            if text or finished:
                out.append(
                    StampedEvent(
                        t,
                        gen,
                        GeminiTextDeltaEvent(text=text, item_id=item),
                        "output_transcript",
                        {"text": text, "finished": finished, "item_id": item},
                    )
                )
        in_tx = sc.get("inputTranscription")
        if isinstance(in_tx, Mapping):
            text = str(in_tx.get("text") or "")
            finished = in_tx.get("finished")
            if text or finished:
                out.append(
                    StampedEvent(
                        t,
                        gen,
                        GeminiInputTranscriptionEvent(transcript=text),
                        "input_transcript",
                        {"text": text, "finished": finished},
                    )
                )
        if sc.get("interrupted"):
            out.append(
                StampedEvent(
                    t,
                    gen,
                    GeminiInterruptionEvent(),
                    "server_interrupted",
                    {"item_id": item},
                )
            )
        if sc.get("generationComplete"):
            out.append(
                StampedEvent(
                    t,
                    gen,
                    GeminiGenerationCompleteEvent(t_mono=t, session_gen=gen),
                    "generation_complete",
                    {"item_id": item},
                )
            )
        if sc.get("turnComplete"):
            reason = sc.get("turnCompleteReason")
            waiting = sc.get("waitingForInput")
            out.append(
                StampedEvent(
                    t,
                    gen,
                    GeminiTurnCompleteDetailEvent(
                        turn_complete_reason=reason,
                        waiting_for_input=waiting,
                        t_mono=t,
                        session_gen=gen,
                    ),
                    "turn_complete",
                    {"reason": reason, "waiting_for_input": waiting, "item_id": item, "interaction_status": sc.get("interactionStatus")},
                )
            )
            out.append(StampedEvent(t, gen, GeminiAudioDoneEvent(item_id=item)))
            self._rotate_item()  # one item per server turn
        unknown = sorted(set(sc) - _KNOWN_SERVER_CONTENT_FIELDS)
        for key in unknown:
            if f"serverContent.{key}" not in self._warned_unknown:
                self._warned_unknown.add(f"serverContent.{key}")
                logger.warning(
                    f"GeminiWireProvider: unknown serverContent field {key!r} ignored"
                )
        return out

    def _parse_usage(self, t: float, gen: int, um: Mapping[str, Any]) -> StampedEvent:
        prompt_details = _token_details(um.get("promptTokensDetails"))
        response_details = _token_details(um.get("responseTokensDetails"))
        event = GeminiExtendedUsageEvent(
            prompt_token_count=um.get("promptTokenCount"),
            response_token_count=um.get("responseTokenCount"),
            cached_content_token_count=um.get("cachedContentTokenCount"),
            thoughts_token_count=um.get("thoughtsTokenCount"),
            total_token_count=um.get("totalTokenCount"),
            prompt_tokens_details=prompt_details,
            response_tokens_details=response_details,
            tool_use_prompt_token_count=um.get("toolUsePromptTokenCount"),
            text_tokens=_modality_sum(prompt_details, "TEXT"),
            audio_tokens=_modality_sum(prompt_details, "AUDIO"),
            image_tokens=_modality_sum(prompt_details, "IMAGE"),
            video_tokens=_modality_sum(prompt_details, "VIDEO"),
            t_mono=t,
            session_gen=gen,
        )
        payload = event.model_dump(
            exclude={"type", "event_id", "t_mono", "session_gen"}, exclude_none=True
        )
        return StampedEvent(t, gen, event, "usage", payload)
