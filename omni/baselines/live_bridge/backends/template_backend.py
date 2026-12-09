"""Template for a new live-bridge backend: copy this file, rename it, fill in the TODO blocks.

Plain version. The benchmark harness phones "Gemini Live" over a websocket. The live bridge answers that phone line
and hands the call to your model. This file is the thin adapter between the two: the bridge gives you one second of
the user's voice (plus the screen pictures of that second) and you give back what your model said, did and cost during
that second. It runs no model by itself and costs nothing: with ``demo=on`` it speaks one tone, otherwise it stays
silent, so it is safe to import, to unit test and to start behind the bridge before any model is wired in.

One line to say out loud: "an adapter turns our model's output into the same events every other model produces, so
the test is the same test."

What to do (the whole guide is docs/EVALUATE_YOUR_MODEL.md, section "A new live-bridge backend"):

1. Copy this file to ``backends/<yourname>.py`` (lowercase, letters and digits). The module name is the backend name.
2. Rename the class to ``<Yourname>Backend`` (first letter upper case, the rest as in the module name) or keep
   ``make_backend`` at the bottom, which the loader prefers.
3. Fill in ``_load_model``, ``_reset_session`` and ``_run_model`` (marked TODO). Leave the rest as it is until it works.
4. Add the module name to ``BACKENDS`` in ``backends/__init__.py`` so ``--backend <yourname>`` is accepted.
5. Smoke test with no model and no money: ``tools/evaluate/smoke_backend.py --module <yourname>``.

The contract (the bridge's side, see ``base.py`` for the authority):

- The bridge owns the socket and the clock; this class owns the model. ``start``, ``step`` and ``close`` all run on the
  bridge's one worker thread, one session at a time. ``tool_result`` and ``inject_backend_text`` may be called from the
  socket thread between steps, so they only queue; ``step`` consumes the queue (the lock below).
- ``step`` gets exactly ``STEP_BYTES`` (32000 bytes) of mono little-endian PCM16 at 16 kHz (1.0 s of the user) and the
  JPEG frames that arrived during that second (newest last, at most 4; if none arrived, the latest earlier frame is
  repeated once; empty only before the first frame). It returns the events for that second, in order. It may take
  longer than 1.0 s: the bridge queues the next seconds and never drops audio, but a model slower than real time makes
  the call drift, so measure your seconds-per-step.
- Events: ``AudioOut`` (mono PCM16 at 24 kHz, any length), ``TextOut`` (what is being said, sent as the output
  transcript; send it, the harness logs it), ``TurnEnd`` (the model finished its spoken turn; send it, the harness
  needs it to take turns), ``ToolCall`` (a function call by the model, with a stable ``call_id``), ``Usage`` (what the
  step cost), ``Interrupted`` (tell the client to drop unplayed model audio), ``Delegate`` (hand a plain-English task
  to the bridge's back-end agent; needs Azure keys; leave it out unless your model is designed to delegate) and
  ``ToBrain`` (for the bridge's brain runtime; not needed).
- Silence is not sent: return ``[]`` when the model says nothing in that second.
- Tools arrive once, in ``start``, as OpenAI-style function tools: ``{"type": "function", "function": {"name",
  "description", "parameters"}}`` with a JSON-schema ``parameters`` whose types are lowercase. Put them in your model's
  prompt or tool format. A tool call you return is forwarded to the harness; the result comes back later through
  ``tool_result`` (a JSON string, ``{"output": ...}``) and must reach your model as input on a following step. The
  harness runs the tools; this class never executes one.
- Prices. The harness books the spend of every call in its ledger from the ``Usage`` events (see ``_bill``). A local
  model that costs nothing emits none. A paid model reports its own cost in micro-dollars as AUDIO response units and
  the run is started with ``prices.gemini_live.audio_out_per_mtok=1.0`` and every other agent price 0, exactly as the
  cascade backends do; the guide's section on costs has the flags.
"""

from __future__ import annotations

import itertools
import logging
import math
import struct
import threading
from typing import Any, Optional

from .base import (
    IN_RATE,
    OUT_RATE,
    STEP_BYTES,
    AudioOut,
    Backend,
    Event,
    Interrupted,
    TextOut,
    ToolCall,
    TurnEnd,
    Usage,
)

LOG = logging.getLogger("live_bridge.template")


# ----------------------------------------------------------------------------------------------- small helpers
def pcm16_to_floats(pcm: bytes) -> list[float]:
    """Mono little-endian PCM16 to floats in [-1, 1]. Use numpy (``np.frombuffer(pcm, '<i2') / 32768.0``) if you have it."""
    n = len(pcm) // 2
    return [s / 32768.0 for s in struct.unpack(f"<{n}h", pcm[: 2 * n])]


def floats_to_pcm16(x: list[float]) -> bytes:
    """Floats in [-1, 1] to PCM16, clipped (never wrapped)."""
    return struct.pack(f"<{len(x)}h", *(max(-32768, min(32767, int(round(v * 32767)))) for v in x))


def rms(pcm: bytes) -> float:
    """Root-mean-square level of PCM16 audio, 0 to 1. A cheap 'is the user speaking' signal (about 0.01 and up is speech)."""
    x = pcm16_to_floats(pcm)
    return math.sqrt(sum(v * v for v in x) / len(x)) if x else 0.0


def resample_pcm16(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Linear resampling of mono PCM16. Good enough for a template; use soxr or torchaudio for a real model's output."""
    if src_rate == dst_rate or not pcm:
        return pcm
    x = pcm16_to_floats(pcm)
    n_out = int(len(x) * dst_rate / src_rate)
    out = []
    for i in range(n_out):
        pos = i * src_rate / dst_rate
        j = int(pos)
        frac = pos - j
        a = x[j]
        b = x[j + 1] if j + 1 < len(x) else a
        out.append(a + (b - a) * frac)
    return floats_to_pcm16(out)


def tone(seconds: float, freq: float = 440.0, rate: int = OUT_RATE, amp: float = 0.2) -> bytes:
    """A sine tone as PCM16 at ``rate``: a stand-in for speech that proves the audio path works."""
    n = int(rate * seconds)
    return floats_to_pcm16([amp * math.sin(2 * math.pi * freq * i / rate) for i in range(n)])


# ----------------------------------------------------------------------------------------------- the backend
class TemplateBackend(Backend):
    """A stepped backend: the bridge calls ``step`` once per second of user audio (see the module docstring).

    Options (``--backend-opt KEY=VALUE``; every value arrives as a string):

    - ``demo=on``: speak one 0.4 s tone with a line of text at step 1 and, when tools are declared, call the first one
      at step 2. Off by default: the backend is then silent, which is also what an unfinished adapter should do.
    - ``interrupt=on``: when the user speaks while model audio from an earlier step may still be playing, emit
      ``Interrupted`` so the client drops what it has not played. Turn it on only if your model also stops talking.
    - ``cost_per_step_usd``: bill this much per step (micro-USD AUDIO response units). 0 (default) bills nothing.
    """

    name = "template"

    def __init__(
        self,
        model_path: Optional[str] = None,
        demo: Any = "off",
        interrupt: Any = "off",
        cost_per_step_usd: Any = 0.0,
    ):
        self.model_path = model_path
        self.demo = str(demo).lower() in ("on", "1", "true", "yes")
        self.interrupt = str(interrupt).lower() in ("on", "1", "true", "yes")
        self.cost_per_step_usd = float(cost_per_step_usd)
        self._lock = threading.Lock()
        self._inbox: list[tuple[str, str]] = []  # (kind, text): "tool_result" or "backend", queued from the socket thread
        self._call_seq = itertools.count(1)
        self.system_prompt = ""
        self.tools: list[dict] = []
        self.k = 0  # the step index of the current session, from 0
        self._model_audio_open = False  # model audio was sent and the turn has not ended: the client may still be playing it
        self._load_model()

    # ------------------------------------------------------------------ TODO 1: load the weights, once
    def _load_model(self) -> None:
        """Load weights and start any servers here. Called once, before the bridge reports ready (``/healthz``).

        Keep the weights on ``self`` so they survive from one session to the next; ``start`` only resets per-call state.
        TODO: replace this body, for example ``self.model = MyModel.from_pretrained(self.model_path).cuda().eval()``.
        """
        self.model = None  # no model: the template does nothing paid

    # ------------------------------------------------------------------ TODO 2: per-call state
    def _reset_session(self) -> None:
        """Forget the previous call: conversation history, KV cache, queued audio. The weights stay loaded.

        TODO: build your model's session here from ``self.system_prompt`` and ``self.tools`` (the tool list in your
        model's own prompt or tool format).
        """

    # ------------------------------------------------------------------ the Backend contract
    def start(self, system_prompt: str, tools: list[dict]) -> None:
        self.system_prompt = system_prompt
        self.tools = list(tools)
        self.k = 0
        self._model_audio_open = False
        with self._lock:
            self._inbox = []
        self._reset_session()

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list[Event]:
        if len(pcm16_16k) != STEP_BYTES:
            raise ValueError(f"step needs {STEP_BYTES} bytes ({IN_RATE} Hz, 1.0 s), got {len(pcm16_16k)}")
        k, self.k = self.k, self.k + 1
        with self._lock:
            inbox, self._inbox = self._inbox, []

        events: list[Event] = []
        # a user who starts talking over the model: tell the client to drop the audio it has not played yet
        if self.interrupt and self._model_audio_open and rms(pcm16_16k) > 0.02:
            events.append(Interrupted())
            self._model_audio_open = False

        # what the harness answered to a tool call, and what the bridge wants shown to the model, go to the model
        # as input on this step: {"output": ...} JSON for a tool result, plain text for backend text
        events += self._run_model(k, pcm16_16k, frames_jpeg, inbox)

        if self.cost_per_step_usd > 0:
            events.append(self._bill(self.cost_per_step_usd))
        for ev in events:
            if isinstance(ev, AudioOut):
                self._model_audio_open = True
            elif isinstance(ev, TurnEnd):
                self._model_audio_open = False
        return events

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        # socket thread: queue only. The final result of a call arrives once; the bridge swallows interim acks.
        with self._lock:
            self._inbox.append(("tool_result", f"{name} {result}"))

    def inject_backend_text(self, text: str) -> None:
        # socket thread: queue only (text from the bridge's back-end agent; unused unless your model emits Delegate)
        with self._lock:
            self._inbox.append(("backend", text))

    def close(self) -> None:
        # the call ended. Release per-call state; a following start() may reuse this object with the weights loaded.
        self._reset_session()

    # ------------------------------------------------------------------ TODO 3: one second of model
    def _run_model(self, k: int, pcm16_16k: bytes, frames_jpeg: list[bytes], inbox: list[tuple[str, str]]) -> list[Event]:
        """Feed one second of the user (and the pending tool results) to the model, return what it produced.

        ``pcm16_16k``    1.0 s of the user, PCM16 mono 16 kHz.
        ``frames_jpeg``  the JPEG frames of that second (decode with PIL: ``Image.open(io.BytesIO(b))``).
        ``inbox``        ``("tool_result", "<tool name> <result json>")`` and ``("backend", text)`` items to show the model.

        Build events with the helpers below:

            self._say(pcm_24k, "what was said")           -> [AudioOut, TextOut]
            self._end_turn()                              -> [TurnEnd]
            self._tool_call("tool_name", {"arg": 1})      -> [ToolCall] with a fresh call id

        Order inside a step: audio and its text first, then ``TurnEnd`` when the model finished speaking, tool calls
        where the model made them. A model that streams audio in pieces returns the pieces over several steps and sends
        one ``TurnEnd`` after the last. Return ``[]`` for a silent second.
        """
        events: list[Event] = []
        for kind, text in inbox:  # TODO: give these to your model; the demo just acknowledges them aloud
            if self.demo:
                events += self._say(tone(0.3, 660.0), f"{kind}: {text[:120]}") + self._end_turn()
        if not self.demo:
            return events
        if k == 1:
            events += self._say(tone(0.4), "Hello from the template backend.") + self._end_turn()
        if k == 2 and self.tools:
            events += self._tool_call(self.tools[0]["function"]["name"], {})
        return events

    # ------------------------------------------------------------------ event builders
    @staticmethod
    def _say(pcm16_24k: bytes, text: str = "") -> list[Event]:
        """Model speech: PCM16 mono at 24 kHz (resample with ``resample_pcm16(pcm, your_rate, OUT_RATE)``) and its text."""
        out: list[Event] = [AudioOut(pcm16_24k)]
        if text:
            out.append(TextOut(text))
        return out

    @staticmethod
    def _end_turn() -> list[Event]:
        return [TurnEnd()]

    def _tool_call(self, name: str, args: dict) -> list[Event]:
        """A function call for the harness to run. The id must be unique within the session."""
        declared = {t["function"]["name"] for t in self.tools}
        if name not in declared:
            LOG.warning("the model called %r, which is not declared (%s); the harness will refuse it", name, sorted(declared))
        return [ToolCall(call_id=f"{self.name}_call_{next(self._call_seq)}", name=name, args=dict(args))]

    @staticmethod
    def _bill(usd: float) -> Usage:
        """Report a cost for the harness's spend ledger: micro-dollars as AUDIO response units.

        Run the harness with ``prices.gemini_live.audio_out_per_mtok=1.0`` and every other agent price 0, so one unit is
        one micro-dollar and the call's agent spend equals the sum of these. Token-priced models report real token
        counts instead: ``Usage(prompt={"TEXT": n_in, "AUDIO": n_audio_in, "IMAGE": n_img}, response={"TEXT": n_out})``
        and set the per-million prices of the run to the model's list prices.
        """
        return Usage(response={"AUDIO": int(round(usd * 1_000_000))}, note=f"agent cost {usd:.6f} USD")


def make_backend(model_path: Optional[str] = None, **opts: Any) -> TemplateBackend:
    """The loader's entry (``backends.load_backend``): weights load here, once, before the server reports ready."""
    return TemplateBackend(model_path=model_path, **opts)
