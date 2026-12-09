"""Scripted backend for tests: no model, no GPU.

Per session (step index ``k`` counts from 0):

- ``k == speak_at``: one second of a 440 Hz tone, its text, then ``TurnEnd``;
- ``k == tool_at``: one ``ToolCall`` (``tool_name``, else the first declared tool) with ``tool_args``;
- ``k == delegate_at``: one ``Delegate`` with ``delegate_text``;
- the step after a ``tool_result`` or ``inject_backend_text``: a short tone and a text that quotes it, then ``TurnEnd``;
- every other step: nothing (silence is not sent).

``step_delay_s`` sleeps inside each step, to exercise the bridge's lag handling. A negative index switches that
item off. Option values arrive as strings from ``--backend-opt``.
"""

from __future__ import annotations

import json
import math
import struct
import threading
import time
from typing import Any, Optional

from .base import OUT_RATE, STEP_BYTES, AudioOut, Delegate, Event, TextOut, ToolCall, TurnEnd


def tone(seconds: float, freq: float = 440.0, rate: int = OUT_RATE, amp: float = 0.2) -> bytes:
    n = int(rate * seconds)
    return struct.pack(f"<{n}h", *(int(amp * 32767 * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)))


class FakeBackend:
    name = "fake"

    def __init__(
        self,
        model_path: Optional[str] = None,
        speak_at: Any = 1,
        tool_at: Any = 2,
        delegate_at: Any = 3,
        tool_name: Optional[str] = None,
        tool_args: Any = "{}",
        delegate_text: str = "Open the report and tell me its title.",
        step_delay_s: Any = 0.0,
    ):
        self.speak_at = int(speak_at)
        self.tool_at = int(tool_at)
        self.delegate_at = int(delegate_at)
        self.tool_name = tool_name
        self.tool_args = json.loads(tool_args) if isinstance(tool_args, str) else dict(tool_args)
        self.delegate_text = delegate_text
        self.step_delay_s = float(step_delay_s)
        self._lock = threading.Lock()
        self._inbox: list[tuple[str, str]] = []
        self.k = 0
        self.prompt = ""
        self.tools: list[dict] = []
        self.steps_seen: list[tuple[int, int]] = []  # (audio bytes, frame count) per step
        self.results: list[tuple[str, str, str]] = []
        self.backend_texts: list[str] = []
        self.started = 0
        self.closed = 0

    def start(self, system_prompt: str, tools: list[dict]) -> None:
        self.prompt = system_prompt
        self.tools = list(tools)
        self.k = 0
        self.steps_seen = []
        with self._lock:
            self._inbox = []
        self.started += 1

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list[Event]:
        if len(pcm16_16k) != STEP_BYTES:
            raise ValueError(f"step needs {STEP_BYTES} bytes, got {len(pcm16_16k)}")
        if self.step_delay_s > 0:
            time.sleep(self.step_delay_s)
        self.steps_seen.append((len(pcm16_16k), len(frames_jpeg)))
        k, self.k = self.k, self.k + 1
        out: list[Event] = []
        with self._lock:
            inbox, self._inbox = self._inbox, []
        for kind, text in inbox:
            out += [AudioOut(tone(0.4, 660.0)), TextOut(f"{kind}: {text[:200]}"), TurnEnd()]
        if k == self.speak_at:
            out += [AudioOut(tone(1.0)), TextOut("Hello from the fake backend."), TurnEnd()]
        if k == self.tool_at:
            name = self.tool_name or (self.tools[0]["function"]["name"] if self.tools else "echo")
            out.append(ToolCall(call_id=f"fake_call_{k}", name=name, args=dict(self.tool_args)))
        if k == self.delegate_at:
            out.append(Delegate(self.delegate_text))
        return out

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        self.results.append((call_id, name, result))
        with self._lock:
            self._inbox.append(("tool_result", f"{name} {result}"))

    def inject_backend_text(self, text: str) -> None:
        self.backend_texts.append(text)
        with self._lock:
            self._inbox.append(("backend", text))

    def close(self) -> None:
        self.closed += 1


def make_backend(model_path: Optional[str] = None, **opts: Any) -> FakeBackend:
    return FakeBackend(model_path=model_path, **opts)
