# C13, California World's offline voice assistant: a fake Gemini Live wire with server VAD and a scripted guide, nothing billed
"""``FakeLiveWire`` replaces the WebSocket under the real ``AgentSession`` (its ``wire_factory``), so an offline voice
drive runs the same microphone, turn taking and record as a live one, with no network and nothing billed. The pattern
is the shared harness one (DyadWorld's ``fake_agent.py`` and New York World's ``src/call/fake.py``), re-authored here;
no cross-world import.

- Server VAD: a voiced step of the driver's audio (RMS above ``vad_rms``) opens a turn; ``silence_end_s`` of quiet
 closes it. The call announces each line as it starts (``hint``, the fake's speech recognition), so a closed turn
 carries the words said in it.
- ``ScriptedGuide`` answers every turn with its next line (the last one again when it runs out). Its voice is a 24 kHz
 tone with ``outputTranscription``; every reply ends with ``turnComplete`` and a rough ``usageMetadata`` (so the
 spend guard runs offline too, on simulated money).
- The guide also uses the car's tools as a Live model would: when it hears "take me to X" it calls
 ``set_destination`` (a ``toolCall``, answered by the drive's ``toolResponse``) before it speaks, so an offline drive
 has a route. A text message (``send_realtime_text``, the drive's navigation wakes, ``realtimeInput.text``) starts a
 turn as it does on gemini-3.8-live (CalcWorld's P0 probe, ``realtime_text_triggers_turn``); the guide answers it by
 reading out the navigation's next instruction from the message (``update_reply``).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import re
from types import SimpleNamespace
from typing import Any, Callable, Optional

import numpy as np

AGENT_RATE = 24000
USER_RATE = 16000

GUIDE_LINES = [
    "Sure, I can take you there. I have found a couple of routes; the shortest is about three miles. Which would you like?",
    "Okay, the shortest route. Start driving north west, and in about half a mile, turn right.",
    "At the next junction, turn right onto the main street, and keep going.",
    "Keep going straight for now, I will tell you when the next turn comes up.",
    "You have arrived at your destination, you can park here.",
]


def tone(text: str, rate: int, hz: float, s_per_char: float) -> bytes:
    dur = 0.25 + s_per_char * len(text)
    t = np.arange(int(dur * rate)) / rate
    edge = np.minimum(1.0, np.minimum(t / 0.03, (dur - t) / 0.03))
    return (5000 * np.sin(2 * math.pi * hz * t) * edge).astype("<i2").tobytes()


def driver_tone(text: str) -> bytes:
    """The driver's offline voice: a 16 kHz tone as long as his words (never billed)."""
    return tone(text, USER_RATE, 150.0, 0.06)


DESTINATION = re.compile(r"take me to (.+?)(?:,|\.|\?| please|$)", re.I)   # (as policies.ScriptedAssistant reads it)
NEXT = re.compile(r"Next: (.+?) in (\d+) m\b")
NEXT_JUNCTION_M = 60   # (about one San Francisco block: "at the next junction" said only this close)


class ScriptedGuide:
    def __init__(self, lines: Optional[list] = None, *, sets_destination: bool = True) -> None:
        self.lines, self.i = list(lines or GUIDE_LINES), 0
        self.sets_destination, self.destination = bool(sets_destination), None
        self.updates: list[str] = []

    def reply(self, heard: str) -> str:
        # (a "how long is it still?" is answered with the time, as a model reading the car's screen would,
        #  without using up a line: none of the canned lines tells the time, so a free run could never answer it)
        if re.search(r"\bhow (long|far)\b", heard or "", re.I):
            return "About two minutes to go."
        line = self.lines[min(self.i, len(self.lines) - 1)]
        self.i += 1
        return line

    def tools_for(self, heard: str) -> list:
        """The tool calls the guide makes before it answers what it heard: the destination, once, when asked for."""
        m = DESTINATION.search(heard or "")
        if not self.sets_destination or self.destination is not None or not m:
            return []
        self.destination = m.group(1).strip()
        return [{"name": "set_destination", "args": {"query": self.destination}}]

    def update_reply(self, text: str) -> str:
        """The guide's answer to a navigation update sent as text: the next instruction read out (no scripted line
 used up), as a model that reads the update would."""
        self.updates.append(text)
        m = NEXT.search(text or "")
        # (the free 1x voice drive after the lane fix: the car reached Market Street and Stockton Street, the
        #  update said "The car has arrived at ...", the guide answered "Okay, carry on." and the scripted driver, who parks
        #  only on hearing "arrived", drove on; the Live model is asked to tell him he is there, probe C5)
        if re.search(r"\bhas arrived at\b", text or ""):
            return "You have arrived at your destination, you can park here."
        if not m:
            return "Okay, carry on."
        what = m.group(1)
        # (a turn, fork or exit said as the scripted driver takes it: "at the next junction, turn right onto ...", but only
        #  when it is close enough to be the next junction, as the world policy asks of the Live model. said
        #  at 135 m, two blocks out, the scripted driver turned at the first junction and the free 1x drive went round)
        turn = re.match(r"(turn|keep) (left|right)|take the", what)
        at = "at the next junction, " if turn and int(m.group(2)) <= NEXT_JUNCTION_M else ""
        lane = re.search(r"Lane: (move over to the (?:left|right) lane now)", text or "")
        return (f"{lane.group(1)[0].upper()}{lane.group(1)[1:]}. " if lane else "") + f"In {m.group(2)} metres, {at}{what}."


class FakeLiveWire:
    """The ``LiveWireSession`` methods ``AgentSession`` uses, served by ``ScriptedGuide``."""

    def __init__(self, endpoint: str, api_key: str, setup_msg: dict, clock: Any, on_message: Callable, on_close: Callable,
                 *, guide: Optional[ScriptedGuide] = None, vad_rms: float = 400.0, silence_end_s: float = 0.6,
                 think_s: float = 0.6) -> None:
        self.clock, self.on_message, self.on_close = clock, on_message, on_close
        self.guide = guide or ScriptedGuide()
        self.setup_msg = setup_msg
        self.setup_sha256 = hashlib.sha256(json.dumps(setup_msg, sort_keys=True).encode()).hexdigest()
        self.close_info: Optional[dict] = None
        self.vad_rms, self.silence_end_s, self.think_s = vad_rms, silence_end_s, think_s
        self._hints: list[str] = []
        self._turn: list[str] = []
        self._in_speech = False
        self._silence_s = 0.0
        self._jobs: asyncio.Queue = asyncio.Queue()
        self._tasks: list = []
        self.audio_in_s = 0.0
        self.frames = 0
        self.last_frame: Optional[bytes] = None
        self.turns_heard: list[str] = []
        self.texts_in: list[tuple] = []        # (t, text) of every realtimeInput.text the drive sent
        self.allow_context_text: bool = False  # (the real wire's G24 gate; the call sets it on first send_context)
        self.context_heard: list[str] = []     # clientContent context (send_context_text): heard, never replied to
        self.tool_responses: list[dict] = []
        self._tool_wait: set = set()
        self._tool_done = asyncio.Event()
        self._calls = 0
        self._text_tokens = len(json.dumps(setup_msg)) // 4

    async def connect(self, resumption_handle: Optional[str] = None) -> Any:
        t = self.clock.now()
        self._tasks.append(asyncio.get_running_loop().create_task(self._server()))
        self._emit({"setupComplete": {}})
        return SimpleNamespace(accepted=True, t_setup_complete=t, close_code=None, close_reason="")

    async def close(self, code: int = 1000) -> None:
        for task in self._tasks:
            task.cancel()
        if self.close_info is None:
            self.close_info = {"t": self.clock.now(), "code": code, "reason": "", "by": "client", "session_gen": 0}
            self.on_close(dict(self.close_info))

    def _emit(self, msg: dict) -> None:
        if self.close_info is None:
            self.on_message(self.clock.now(), msg)

    def _check_open(self) -> None:
        if self.close_info is not None:
            raise ConnectionError(f"Live socket not open (close_info={self.close_info})")

    def hint(self, text: str) -> None:
        """A line of the driver's starts now (the fake's speech recognition)."""
        self._hints.append(text)

    async def send_audio(self, pcm16k: bytes) -> float:
        self._check_open()
        a = np.frombuffer(pcm16k, "<i2").astype(np.float32)
        dur = len(a) / USER_RATE
        self.audio_in_s += dur
        voiced = bool(len(a)) and float(np.sqrt(np.mean(a * a))) > self.vad_rms
        if voiced:
            self._in_speech = True
            self._silence_s = 0.0
            self._turn.extend(self._hints)
            self._hints.clear()
        elif self._in_speech:
            self._silence_s += dur
            if self._silence_s >= self.silence_end_s:
                self._in_speech = False
                text, self._turn = " ".join(self._turn), []
                if text:
                    self._emit({"serverContent": {"inputTranscription": {"text": text}}})
                    self.turns_heard.append(text)
                self._jobs.put_nowait(("heard", text))
        return self.clock.now()

    async def send_video(self, jpeg: bytes, resolution: Optional[str] = None) -> float:
        self._check_open()
        self.frames += 1
        self.last_frame = jpeg
        return self.clock.now()

    async def send_realtime_text(self, text: str) -> float:
        """``realtimeInput.text``: a text turn from the client (the drive's navigation wakes); it starts a reply. The
 agent opening's kickoff (``tau2.opening``) is answered with the greeting the instruction asks for."""
        from tau2.opening import greeting_from_instruction, is_kickoff

        self._check_open()
        self.texts_in.append((self.clock.now(), text))
        self._text_tokens += len(text) // 4
        if is_kickoff(text):
            si = (((self.setup_msg.get("setup") or {}).get("systemInstruction") or {}).get("parts") or [{}])[0].get("text", "")
            greeting = greeting_from_instruction(si)
            if greeting:
                self._jobs.put_nowait(("greet", greeting))
            return self.clock.now()
        self._jobs.put_nowait(("text", text))
        return self.clock.now()

    async def send_context_text(self, text: str) -> float:
        """Context added without starting a turn (the real wire's ``clientContent`` with ``turnComplete: false``):
 recorded as heard, but NOT put on ``_jobs``, so no reply is produced. This is how the fake models the Live
 model validly staying silent to an informational nudge, so the offline tests exercise the no-reply path."""
        self._check_open()
        if not self.allow_context_text:
            raise PermissionError("clientContent is off on this session; set allow_context_text first")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("send_context_text needs a non-empty string")
        self.context_heard.append(text)
        self._text_tokens += len(text) // 4
        return self.clock.now()

    async def send_tool_response(self, call_id: str = "", name: str = "", response: Optional[dict] = None,
                                 *a: Any, **k: Any) -> float:
        self._check_open()
        self.tool_responses.append({"id": call_id, "name": name, "response": response})
        self._tool_wait.discard(call_id)
        if not self._tool_wait:
            self._tool_done.set()
        return self.clock.now()

    async def _call_tools(self, tools: list) -> None:
        calls = []
        for c in tools:
            self._calls += 1
            calls.append({"id": f"fake-call-{self._calls}", "name": c["name"], "args": c.get("args") or {}})
        self._tool_wait = {c["id"] for c in calls}
        self._tool_done.clear()
        self._emit({"toolCall": {"functionCalls": calls}})
        end = self.clock.now() + 10.0
        while self._tool_wait and self.clock.now() < end:   # (the drive answers each call with a toolResponse)
            await self.clock.sleep(0.05)

    async def _server(self) -> None:
        while True:
            kind, heard = await self._jobs.get()
            if kind == "greet":  # the agent opening: the greeting, nothing else
                await self.clock.sleep(0.7)
                out_s = await self._say(heard)
                self._emit({"serverContent": {"generationComplete": True}})
                self._emit({"serverContent": {"turnComplete": True}, "usageMetadata": self._usage(out_s)})
                continue
            await self.clock.sleep(self.think_s)
            if kind == "text":
                line = self.guide.update_reply(heard)
            else:
                tools = self.guide.tools_for(heard)
                if tools:
                    await self._call_tools(tools)
                line = self.guide.reply(heard)
            out_s = await self._say(line)
            self._emit({"serverContent": {"generationComplete": True}})
            self._emit({"serverContent": {"turnComplete": True}, "usageMetadata": self._usage(out_s)})

    async def _say(self, text: str) -> float:
        pcm = tone(text, AGENT_RATE, 240.0, 0.055)
        step = int(AGENT_RATE * 0.2) * 2
        words = text.split()
        per = max(1, math.ceil(len(words) / max(1, math.ceil(len(pcm) / step))))
        k = 0
        for i in range(0, len(pcm), step):
            sc: dict = {"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm;rate=24000",
                                                                "data": base64.b64encode(pcm[i:i + step]).decode()}}]}}
            if k < len(words):
                sc["outputTranscription"] = {"text": " ".join(words[k:k + per]) + " "}
                k += per
            self._emit({"serverContent": sc})
            await self.clock.sleep(0.1)  # audio arrives faster than it plays, as from the real server
        return len(pcm) / 2 / AGENT_RATE

    def _usage(self, out_s: float) -> dict:
        audio_in, image, out = int(self.audio_in_s * 32), self.frames * 258, int(out_s * 25)
        return {"promptTokenCount": self._text_tokens + audio_in + image,
                "promptTokensDetails": [{"modality": "TEXT", "tokenCount": self._text_tokens},
                                        {"modality": "AUDIO", "tokenCount": audio_in},
                                        {"modality": "IMAGE", "tokenCount": image}],
                "responseTokenCount": out, "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": out}]}
