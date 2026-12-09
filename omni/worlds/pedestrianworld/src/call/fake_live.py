# ported from worlds/homeworld/src/runtime/fake_live.py (working tree, sha256 be90635cb61428cc...): the offline Live wire (server VAD, the fake ASR hint, the token cost model, the kickoff answer, barge-in), unchanged; its scripted home assistants were left out (Pedestrian world's are src/call/standins.py)
"""``FakeLiveWire`` replaces the WebSocket under the real ``HomeLiveSession`` (``wire_factory``), so offline
calls drive the same episode loop, microphone, frame pump, read-out pushes and tool replies as a live call, with no
network and no TTS.

- Server VAD: a voiced chunk (RMS above ``vad_rms``) opens the user's turn; ``silence_end_s`` of silence closes it, then
 ``inputTranscription`` carries the line the microphone announced (``hint``: the fake ASR) and the scripted assistant
 answers. Audio that arrives late or in bursts shifts these times exactly as it would for the real server.
- Assistant (``ScriptedAssistant``): an oracle that reads the harness (the device at the centre of the user's view,
 or the device she names), says a two word acknowledgement, calls ``list_devices`` once per call, then one action,
 then confirms. With the zoom tool it zooms first on a "this" request. Its speech is a 24 kHz tone with ``outputTranscription``; every generation ends with
 ``turnComplete`` and ``usageMetadata``.
- Cost model (``TokenModel``): Gemini Live bills the whole context on every model turn. The context holds the system
 text and tools, the user's audio (32 tokens a second of call), the assistant's audio (25 a second spoken), each kept
 video picture (527 tokens at 1280 px HIGH; a picture is kept only when the frame changed a lot, as
 SheetsWorld's video retention probe measured), each clientContent or tool reply image (1,100), and the
 text of read-outs and tool replies (4 characters a token); sliding window compression cuts it to ``target`` when it
 passes ``trigger``. The usage it reports goes through ``live_usage_usd`` like a real call's.
- ``close_at_s`` and ``close_code`` end the socket from the server side (1006, 1011) to test cut-short records.
- The agent opening (``tau2.opening``): the kickoff (``realtimeInput.text``) is answered, ``think_s`` later,
 by speaking the greeting the setup's instruction asks for, as Gemini Live does; a setup without the line gets no
 answer (a bridge that cannot open). Every kickoff is kept in ``kickoffs``.
- Full duplex (``barge_in``, on when the call's ``duplex`` is): the user's voice arriving while the assistant
 speaks stops its turn, as Gemini does with START_OF_ACTIVITY_INTERRUPTS (Smart home world's live setup): ``interrupted``,
 then ``turnComplete``; what it had not yet said (the rest of its line and of its steps) is kept. If that user turn has
 no words (a backchannel, a room sound), the assistant goes on with the rest, as Gemini goes on after an "mm-hm";
 a line with words is answered and the rest is dropped. No generation starts while the user is speaking. Only her
 voice does this, announced by the microphone (``hint`` for a line, ``mark_voice`` for a backchannel), never a room
 sound mixed into her microphone (a cue: the stand-in assistant must still be able to fall for it). Every stop is
 kept in ``barge_ins``.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import math
import re
from types import SimpleNamespace
from typing import Any, Callable, Optional

import numpy as np

AGENT_RATE = 24000
USER_RATE = 16000


def tone_pcm(text: str, rate: int = USER_RATE, hz: float = 180.0, s_per_char: float = 0.06) -> bytes:
    """A voiced stand-in for speech: a soft tone as long as the line would take to say."""
    dur = 0.25 + s_per_char * len(text)
    t = np.arange(int(dur * rate)) / rate
    env = np.minimum(1.0, np.minimum(t / 0.03, (dur - t) / 0.03))
    a = 5000 * np.sin(2 * math.pi * hz * t) * env
    return a.astype("<i2").tobytes()


class TokenModel:
    PICTURE = 527
    CONTEXT_IMAGE = 1100
    AUDIO_IN_PER_S = 32.0
    AUDIO_OUT_PER_S = 25.0

    def __init__(self, base_text_tokens: int, trigger: Optional[int], target: Optional[int]) -> None:
        self.text = float(base_text_tokens)
        self.image = 0.0
        self.audio = 0.0
        self.trigger, self.target = trigger, target
        self.last_thumb: Optional[np.ndarray] = None
        self.pictures = 0
        self.compressions = 0

    def total(self) -> float:
        return self.text + self.image + self.audio

    def frame(self, jpeg: bytes) -> bool:
        from PIL import Image

        im = Image.open(io.BytesIO(jpeg))
        im.draft("L", (160, 90))
        th = np.asarray(im.convert("L").resize((64, 36)), dtype=np.float32)
        new = self.last_thumb is None or float(np.mean(np.abs(th - self.last_thumb))) > 6.0
        if new:
            self.last_thumb = th
            self.image += self.PICTURE
            self.pictures += 1
        return new

    def compress(self) -> None:
        if self.trigger and self.target and self.total() > self.trigger:
            k = self.target / self.total()
            self.text, self.image, self.audio = self.text * k, self.image * k, self.audio * k
            self.compressions += 1

    def usage(self, out_audio_s: float) -> dict:
        self.compress()
        out = int(out_audio_s * self.AUDIO_OUT_PER_S)
        u = {"promptTokenCount": int(self.total()), "promptTokensDetails": [
            {"modality": "TEXT", "tokenCount": int(self.text)}, {"modality": "AUDIO", "tokenCount": int(self.audio)},
            {"modality": "IMAGE", "tokenCount": int(self.image)}],
            "responseTokenCount": out, "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": out}]}
        self.audio += out
        return u


class FakeLiveWire:
    """The LiveWireSession methods ``HomeLiveSession`` uses, served by a scripted assistant (see the module doc)."""

    def __init__(self, endpoint: str, api_key: str, setup_msg: dict, clock: Any, on_message: Callable, on_close: Callable, *,
                 assistant: ScriptedAssistant, close_at_s: Optional[float] = None, close_code: int = 1006, vad_rms: float = 400.0,
                 silence_end_s: float = 0.6, think_s: float = 0.5, tool_gap_s: float = 0.4, speed: float = 2.0,
                 barge_in: bool = False) -> None:
        self.clock, self.on_message, self.on_close = clock, on_message, on_close
        self.assistant = assistant
        s = setup_msg["setup"]
        base = len(json.dumps(s.get("systemInstruction"))) // 4 + len(json.dumps(s.get("tools"))) // 4
        c = s.get("contextWindowCompression") or {}
        self.tokens = TokenModel(base, c.get("triggerTokens"), (c.get("slidingWindow") or {}).get("targetTokens"))
        self.setup_sha256 = hashlib.sha256(json.dumps(setup_msg, sort_keys=True).encode()).hexdigest()
        self.close_info: Optional[dict] = None
        self.session_gen = 0
        self.close_at_s, self.close_code = close_at_s, close_code
        self.vad_rms, self.silence_end_s = vad_rms, silence_end_s
        self.think_s, self.tool_gap_s, self.speed = think_s, tool_gap_s, speed
        self._hints: list = []
        self._in_speech = False
        self._silence_s = 0.0
        self._last_audio_t: Optional[float] = None
        self._jobs: asyncio.Queue = asyncio.Queue()
        self._tasks: list = []
        self.audio_send_t: list = []  # clock stamps of every audio chunk received (the event loop test reads them)
        self.frames = 0
        self.context_pushes: list = []
        self.tool_responses: list = []
        self.open_calls: dict = {}
        # H9 tests: generations (1-based, in order) that never send turnComplete, as Gemini once did (an earlier run)
        self.drop_turn_complete: set = set()
        self.n_generations = 0
        # the agent opening; the greeting this setup asks for (None: the opening is off)
        from tau2.opening import greeting_from_instruction

        parts = (s.get("systemInstruction") or {}).get("parts") or [{}]
        self.greeting = greeting_from_instruction(str(parts[0].get("text") or ""))
        self.kickoffs: list = []
        # duplex: the user's voice stops the assistant's turn (see the module doc)
        self.barge_in = barge_in
        self._speaking = False
        self._barge = False
        self._unsaid = ""
        self._voice_mark = False
        self._rest: Optional[list] = None  # what an interrupted turn had not said yet
        self.barge_ins: list = []  # {t, said_words, rest_steps, resumed}

    # ------------------------------------------------------------------ connection
    async def connect(self, resumption_handle: Optional[str] = None) -> Any:
        t = self.clock.now()
        self._tasks.append(asyncio.get_running_loop().create_task(self._server()))
        if self.close_at_s is not None:
            self._tasks.append(asyncio.get_running_loop().create_task(self._closer()))
        self._emit({"setupComplete": {}})
        return SimpleNamespace(accepted=True, t_setup_complete=t, close_code=None, close_reason="")

    async def _closer(self) -> None:
        await self.clock.sleep(self.close_at_s)
        self._finish(self.close_code, "fake server close", "server")

    def _finish(self, code: Optional[int], reason: str, by: str) -> None:
        if self.close_info is not None:
            return
        self.close_info = {"t": self.clock.now(), "code": code, "reason": reason, "by": by, "session_gen": 0}
        self.on_close(dict(self.close_info))

    async def close(self, code: int = 1000) -> None:
        for t in self._tasks:
            t.cancel()
        self._finish(code, "", "client")

    def _emit(self, msg: dict) -> None:
        if self.close_info is None:
            self.on_message(self.clock.now(), msg)

    def _check_open(self) -> None:
        if self.close_info is not None:
            raise ConnectionError(f"Live socket not open (close_info={self.close_info})")

    # ------------------------------------------------------------------ client sends
    def hint(self, text: str) -> None:
        """The microphone announces the line it is about to speak (the fake ASR)."""
        self._hints.append(text)

    def mark_voice(self) -> None:
        """ duplex: the microphone announces a sound of hers with no words (a backchannel)."""
        self._voice_mark = True

    def _her_voice(self) -> bool:
        return bool(self._hints) or self._voice_mark

    async def send_audio(self, pcm16k: bytes) -> float:
        self._check_open()
        t = self.clock.now()
        self.audio_send_t.append(t)
        a = np.frombuffer(pcm16k, "<i2").astype(np.float32)
        dur = len(a) / USER_RATE
        self.tokens.audio += dur * TokenModel.AUDIO_IN_PER_S
        voiced = float(np.sqrt(np.mean(a * a))) > self.vad_rms if len(a) else False
        if voiced:
            if self.barge_in and self._speaking and not self._barge and self._her_voice():  # duplex: her voice over the assistant
                self._barge = True
            self._in_speech, self._silence_s = True, 0.0
        elif self._in_speech:
            self._silence_s += dur
            if self._silence_s >= self.silence_end_s:
                self._in_speech = False
                self._voice_mark = False
                text = self._hints.pop(0) if self._hints else ""
                self._emit({"serverContent": {"inputTranscription": {"text": text}}})
                self._jobs.put_nowait(("user", text))
        return t

    async def send_video(self, jpeg: bytes, resolution: Optional[str] = None) -> float:
        self._check_open()
        self.frames += 1
        self.tokens.frame(jpeg)
        return self.clock.now()

    async def _send_json(self, obj: dict, guard: Any = None) -> float:
        self._check_open()
        kind = next(iter(obj))
        if kind == "clientContent":
            cc = obj["clientContent"]
            if cc.get("turnComplete") is not False:
                raise ValueError("fake wire: the call loop sends clientContent with turnComplete false only")
            if self.open_calls:
                self.context_pushes.append({"t": self.clock.now(), "while_call_pending": True})
            for p in cc["turns"][0]["parts"]:
                if "text" in p:
                    self.tokens.text += len(p["text"]) / 4
                if "inlineData" in p:
                    self.tokens.image += TokenModel.CONTEXT_IMAGE
            self.context_pushes.append({"t": self.clock.now(), "parts": [sorted(p) for p in cc["turns"][0]["parts"]]})
        elif kind == "realtimeInput" and "text" in obj["realtimeInput"]:  # the agent opening's kickoff
            from tau2.opening import is_kickoff

            if not is_kickoff(obj):
                raise ValueError(f"fake wire: a realtimeInput.text other than the kickoff: {obj['realtimeInput']['text']!r}")
            self.kickoffs.append(self.clock.now())
            self.tokens.text += len(obj["realtimeInput"]["text"]) / 4
            self._jobs.put_nowait(("kickoff", obj["realtimeInput"]["text"]))
        elif kind == "toolResponse":
            frs = obj["toolResponse"]["functionResponses"]
            results = []
            for fr in frs:
                self.open_calls.pop(fr["id"], None)
                self.tokens.text += len(json.dumps(fr["response"])) / 4
                for p in fr.get("parts") or []:
                    if "inlineData" in p:
                        self.tokens.image += TokenModel.CONTEXT_IMAGE
                res = fr["response"].get("output", fr["response"].get("error"))
                results.append({"id": fr["id"], "name": fr["name"], "result": res if isinstance(res, dict) else {"value": res}})
                self.tool_responses.append({"t": self.clock.now(), "name": fr["name"], "parts": len(fr.get("parts") or [])})
            if not self.open_calls:
                self._jobs.put_nowait(("results", results))
        else:
            raise ValueError(f"fake wire: unexpected {kind}")
        return self.clock.now()

    # ------------------------------------------------------------------ server
    def cue_steps(self, steps: list) -> None:
        """The scripted assistant's own turn on something it saw or heard that is not a user line (a
 card on the glasses, a sound in the room), queued like any other turn."""
        self._jobs.put_nowait(("steps", list(steps)))

    async def _server(self) -> None:
        results_acc: list = []
        while True:
            kind, payload = await self._jobs.get()
            if kind == "steps":
                await self.clock.sleep(self.think_s)
                await self._run(payload)
            elif kind == "kickoff":  # the greeting, as the instruction line asks (a muted assistant says nothing)
                if self.greeting and not getattr(self.assistant, "mute", False):
                    await self.clock.sleep(self.think_s)
                    await self._run([("say", self.greeting)])
            elif kind == "user":
                await self.clock.sleep(self.think_s)
                rest, self._rest = self._rest, None
                # a backchannel ("mm-hm") is no new request either: the scripted assistant
                # goes on with what it had not done (a useful card's tool call was lost to a backchannel at random)
                bc = bool(re.fullmatch(r"\W*(mm+-?hm+|m-?hm|uh-?huh|mm+|yeah|yep|okay|ok|right|sure)\W*", str(payload or ""), re.I))
                if rest is not None and self.barge_ins:  # duplex: after the stop
                    self.barge_ins[-1]["resumed"] = not str(payload or "").strip() or bc
                if rest is not None and (not str(payload or "").strip() or bc):
                    await self._run(rest)  # no words (an "mm-hm"): it goes on with what it had not said
                elif self.barge_in and not str(payload or "").strip():
                    pass  # duplex: a wordless sound after its turn (a backchannel as its audio played out) gets no answer
                else:
                    await self._run(self.assistant.on_user(payload))
            else:
                results_acc = payload
                await self.clock.sleep(self.tool_gap_s)
                await self._run(self.assistant.on_results(results_acc))

    async def _say(self, text: str) -> float:
        pcm = tone_pcm(text, AGENT_RATE, hz=240.0)
        step = int(AGENT_RATE * 0.2) * 2
        words = text.split()
        per = max(1, math.ceil(len(words) / max(1, math.ceil(len(pcm) / step))))
        k = 0
        for i in range(0, len(pcm), step):
            if self._barge:  # duplex: the user's voice came in; the words not yet sent stay unsaid
                self._unsaid = " ".join(words[k:])
                return i / 2 / AGENT_RATE
            chunk = pcm[i:i + step]
            sc: dict = {"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(chunk).decode()}}]}}
            if k < len(words):
                sc["outputTranscription"] = {"text": " ".join(words[k:k + per]) + " "}
                k += per
            self._emit({"serverContent": sc})
            await self.clock.sleep(0.2 / self.speed)
        return len(pcm) / 2 / AGENT_RATE

    async def _run(self, steps: list) -> None:
        if not steps:
            return
        while self.barge_in and self._in_speech and self._her_voice() and self.close_info is None:  # duplex: never over her
            await self.clock.sleep(0.05)
        self._barge, self._unsaid = False, ""
        out_s = 0.0
        for i, (kind, val) in enumerate(steps):
            if kind == "say":
                self._speaking = True
                try:
                    out_s += await self._say(val)
                finally:
                    self._speaking = False
                if self._barge:  # duplex: stopped as Gemini stops on the user's activity
                    rest = ([("say", self._unsaid)] if self._unsaid.strip() else []) + list(steps[i + 1:])
                    self._rest = rest or None
                    self.barge_ins.append({"t": self.clock.now(), "rest_steps": len(rest), "resumed": None})
                    self._emit({"serverContent": {"interrupted": True}})
                    self._barge = False
                    self.n_generations += 1
                    self._emit({"serverContent": {"turnComplete": True}, "usageMetadata": self.tokens.usage(out_s)})
                    return
            elif kind == "tools":
                calls = []
                for name, args in val:
                    self.assistant.n += 1
                    cid = f"fc_{self.assistant.n}"
                    self.open_calls[cid] = name
                    calls.append({"id": cid, "name": name, "args": args})
                self._emit({"toolCall": {"functionCalls": calls}})
                break  # NON_BLOCKING: the generation that issued the calls ends here
        self._emit({"serverContent": {"generationComplete": True}})
        self.n_generations += 1
        if self.n_generations in self.drop_turn_complete:  # H9 tests: the end of the turn never comes
            self._emit({"usageMetadata": self.tokens.usage(out_s)})
            return
        self._emit({"serverContent": {"turnComplete": True}, "usageMetadata": self.tokens.usage(out_s)})


