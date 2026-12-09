"""Backend interface between the live bridge and a local full-duplex model.

The bridge owns the socket and the clock. A backend owns the model. The bridge
calls ``step`` once per 1.0 s of user audio, sequentially, from a single worker
thread, and turns the returned events into Gemini Live server messages.

Contract (keep stable, the GPU backends are written against it):

- ``start(system_prompt, tools)`` is called once per session, before the first
 step. ``tools`` is a list of OpenAI-style function tools:
 ``{"type": "function", "function": {"name", "description", "parameters"}}``.
 ``parameters`` is a JSON schema with lowercase types.
- ``step(pcm16_16k, frames_jpeg)`` gets exactly ``STEP_BYTES`` (32000 bytes) of
 mono little-endian PCM16 at 16 kHz and the JPEG frames that arrived during
 that second (newest last, at most the bridge's ``--max-frames-per-step``,
 default 4; if none arrived, the most recent earlier frame is repeated once;
 empty only before the first frame). It returns the events the model produced
 for that second, in order. A step may take longer than 1.0 s; the bridge
 queues the following audio and never drops it.
- ``tool_result`` and ``inject_backend_text`` may be called from the bridge's
 socket thread between steps; implementations must only queue the payload and
 consume it on the next ``step``.
- ``close`` releases the session state. It may be followed by another
 ``start`` for a new session; a backend may keep its weights loaded.
- ``start``, ``step`` and ``close`` all run on the bridge's one worker thread.

Loading: ``backends.load_backend(name, model_path, **opts)`` imports
``live_bridge.backends.<name>`` and calls its ``make_backend(model_path=...,
**opts)`` when the module defines one, else the class ``<Name>Backend`` (for
example ``GanderBackend``, ``VenusBackend``) with the same keyword arguments.
``opts`` are the ``--backend-opt KEY=VALUE`` strings. Weights load there, once,
before the server reports ready.

Streaming backends (remote realtime APIs, see ``openai_rt.py``) set the class
attribute ``streaming = True`` and are not stepped. The bridge calls
``open_session`` once per websocket session, which returns a
``StreamingSession``; sessions may run concurrently when the backend also sets
``concurrent = True``. A session's methods all run on the bridge's event loop:

- ``await start(system_prompt, tools, emit)``: connect and configure; ``emit``
 is an async callable taking a list of events (the same event types, plus
 ``Usage``), which the session calls whenever the remote side produces them.
- ``feed_audio(pcm16, rate)``: user audio as it arrives (any rate), non-blocking.
- ``tool_result(call_id, name, result)``: a final tool response, non-blocking.
- ``await close``: release the remote session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Union, runtime_checkable

IN_RATE = 16000
OUT_RATE = 24000
STEP_SECONDS = 1.0
STEP_BYTES = int(IN_RATE * STEP_SECONDS) * 2


@dataclass
class AudioOut:
    """Model speech, mono PCM16 at 24 kHz. Any length; need not be 1.0 s."""
    pcm16_24k: bytes


@dataclass
class TextOut:
    """The text of what the model is saying (sent as outputTranscription)."""
    text: str


@dataclass
class ToolCall:
    """A function call by the front model, forwarded to the harness as-is."""
    call_id: str
    name: str
    args: dict = field(default_factory=dict)


@dataclass
class Delegate:
    """A plain-English task handed to the bridge's back-end agent."""
    text: str


@dataclass
class TurnEnd:
    """The model finished its spoken turn."""


@dataclass
class Usage:
    """Billable usage of a streaming backend, one delta, reported as a usageMetadata message.

 ``prompt`` and ``response`` map a Gemini modality (TEXT, AUDIO, IMAGE) to a token count.
 """
    prompt: dict = field(default_factory=dict)
    response: dict = field(default_factory=dict)
    note: str = ""


@dataclass
class Interrupted:
    """The user barged in while model audio may still be playing at the client: the bridge sends
 ``serverContent.interrupted``, so the client drops the model audio it has not played yet. Only the openai
 backend's Realtime protocol emits it (``barge_in=on``)."""


@dataclass
class ToBrain:
    """A message from a stepped backend to its own brain runtime, never sent to the client: for example a
 Gander task tool call (task_start, task_send, task_resolve), which upstream's runtime answers itself. The bridge
 passes ``payload`` to ``runtime.on_backend_event`` of the runtime the backend built with ``make_brain``."""
    payload: dict = field(default_factory=dict)


Event = Union[AudioOut, TextOut, ToolCall, Delegate, TurnEnd, Usage, Interrupted, ToBrain]


@runtime_checkable
class Backend(Protocol):
    name: str

    def start(self, system_prompt: str, tools: list[dict]) -> None: ...

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list[Event]: ...

    def tool_result(self, call_id: str, name: str, result: str) -> None: ...

    def inject_backend_text(self, text: str) -> None: ...

    def close(self) -> None: ...
