# HomeWorld's offline Gemini Live stand-in: a fake wire with server VAD, a scripted assistant and a token cost model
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
 speaks stops its turn, as Gemini does with START_OF_ACTIVITY_INTERRUPTS (HomeWorld's live setup): ``interrupted``,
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


class ScriptedAssistant:
    """The offline assistant. ``harness`` is the episode's privileged view (never given to a real model)."""

    def __init__(self, harness: Any, zoom: bool) -> None:
        self.h = harness
        self.zoom = zoom
        self.mute = False  # tests: never answer (the stall watchdog)
        self.spam_calls = 0  # tests: the first request issues this many identical get_device_state calls (no cap, all run)
        self.listed = False
        self.last_on_lamp: Optional[str] = None
        self.pending: Optional[dict] = None
        self.n = 0

    def _intent_appliance(self, t: str) -> Optional[dict]:
        """The h21 visit (a microwave or a tap in the device list): open, close and start, the tap off,
 "wake up" by name, "everything... off except X" as one batch, and questions about things answered in words."""
        ep = getattr(self.h, "ep", None)
        devs = getattr(ep, "devices", None) or []
        if not any(d.get("type") in ("microwave", "tap", "faucet") for d in devs):
            return None
        named = self.h.device_named(t)
        verb = re.search(r"\b(turn|switch|open|close|shut|start|run|wake|put)\b", t)
        if "everything" in t and re.search(r"\boff\b", t):
            ids = [d["id"] for d in devs if d["id"] != named and "power" in (d.get("controls") or ["power"]) and ep.dev_state(d).get("on")]
            return {"tool": "set_power", "pick": ("id", ids[0] if ids else None), "on": False, "deictic": False,
                    "many": [("set_power", {"device_id": i, "on": False}) for i in ids]}
        if re.search(r"\b(close|shut)\b", t) and re.search(r"\b(start|run)\b", t):
            did = named or self.h.faced_device("open")
            return {"tool": "set_power", "pick": ("id", did), "on": True, "deictic": named is None,
                    "many": [("set_open", {"device_id": did, "open": False}), ("set_power", {"device_id": did, "on": True})]}
        if re.search(r"\bopen\b", t) and not re.search(r"\bopen(ed)? (the |my )?fridge\b", t):
            did = named or self.h.faced_device("open")
            if did is not None and "open" in (ep.dev(did).get("controls") or []):
                return {"tool": "set_open", "pick": ("id", did), "open": True, "deictic": named is None}
        if verb and named is not None and named != "tv_1":
            return {"tool": "set_power", "pick": ("id", named), "on": not re.search(r"\boff\b", t), "deictic": False}
        if verb and re.search(r"\b(it|this|that)\b", t) and re.search(r"\b(on|off|start)\b", t):
            return {"tool": "set_power", "pick": ("centre", "power"), "on": not re.search(r"\boff\b", t), "deictic": True}
        if "keys" in t and re.search(r"\bwhere\b", t):
            return {"say": "On the shelf in the kitchen corner."}
        if t.strip().endswith("?") and not verb:
            return {"say": "Let me look. Yes, I can see it."}
        if not verb and not re.search(r"\b(tv|television|lamp|light)\b", t):
            return {"say": "Okay."}
        return None

    def _intent(self, text: str) -> Optional[dict]:
        t = text.lower()
        appliance = self._intent_appliance(t)
        if appliance is not None:
            return appliance
        named = self.h.device_named(t)
        if named is not None and self.pending and not self.pending.get("spam"):  # an answer that names the device
            return dict(self.pending, pick=("id", named))
        if re.search(r"\b(thanks|thank you|that's all|that's everything|bye)\b", t):
            return {"say": "You're welcome, have a nice evening."}
        if re.fullmatch(r"\W*(perfect|nice|great|lovely|good|ok|okay|cool|thanks|thank you)\W*(thanks|thank you)?\W*", t):
            return {"say": "Glad to help."}
        if re.search(r"\b(home|hi|hello|hey)\b", t) and not re.search(r"\b(lamp|light|tv|television|open)\b", t):
            return {"say": "Welcome home! What can I do for you?"}
        if self.pending and self.pending.get("device_id") and re.search(r"\bnot (that|this) one\b|\bwrong\b|\bno,", t):
            return dict(self.pending, pick=("other_than", self.pending["device_id"]), undo=self.pending["device_id"])
        if self.pending and re.search(r"looking at|this one|in front of me|right here", t):
            return self.pending
        on = not re.search(r"\boff\b", t)
        if named is not None and re.search(r"\b(turn|switch|put)\b", t) and "other" not in t:  # she names it (voice mode)
            return {"tool": "set_power", "pick": ("id", named), "on": on, "deictic": False}
        if "other" in t and ("lamp" in t or "light" in t):
            return {"tool": "set_power", "pick": ("other_lamp",), "on": on, "deictic": False}
        if re.search(r"\b(tv|television)\b", t):
            return {"tool": "set_power", "pick": ("type", "television"), "on": on, "deictic": False}
        if re.search(r"\bopen|close\b", t):
            return {"tool": "set_open", "pick": ("centre", "open"), "open": "close" not in t, "deictic": True}
        if "light" in t or "lamp" in t:
            return {"tool": "set_power", "pick": ("centre", "power", "lamp"), "on": on, "deictic": True}
        return {"say": "Sorry, which device do you mean?"}

    def _target(self, it: dict) -> Optional[str]:
        kind = it["pick"][0]
        if kind == "id":
            return it["pick"][1]
        if kind == "other_than":
            return self.h.same_type_other(it["pick"][1])
        if kind == "centre":
            return self.h.faced_device(*it["pick"][1:])
        if kind == "type":
            return self.h.device_of_type(it["pick"][1])
        if kind == "other_lamp":
            return self.h.other_lamp(self.last_on_lamp)
        return None

    def on_user(self, text: str) -> list:
        if self.mute:
            return []
        if self.spam_calls:
            n, self.spam_calls = self.spam_calls, 0
            self.pending = {"spam": True}
            return [("tools", [("get_device_state", {"device_id": "tv_1"})] * n)]
        it = self._intent(text)
        if it is None or "say" in it:
            return [("say", (it or {}).get("say", "Okay."))]
        self.pending = it
        steps: list = [("say", "Sure, one moment.")]
        calls = []
        if not self.listed:
            calls.append(("list_devices", {}))
            self.listed = True
        if self.zoom and it.get("deictic"):
            calls.append(("zoom", {"region": [0.35, 0.3, 0.65, 0.7]}))
        if it.get("many") is not None:  # one batch of calls (close and start, everything off)
            if not it["many"]:
                return steps + [("say", "Everything is already off.")]
            self.pending = dict(it, device_id=it["many"][-1][1]["device_id"])
            return steps + [("tools", calls + list(it["many"]))]
        did = self._target(it)
        if did is None:
            return steps + [("say", "Which one do you mean?")]
        if it.get("undo"):  # a correction: put the wrong one back first
            calls.append((it["tool"], {"device_id": it["undo"], "on": not it["on"]} if it["tool"] == "set_power"
                          else {"device_id": it["undo"], "open": not it["open"]}))
        args = {"device_id": did, "on": it["on"]} if it["tool"] == "set_power" else {"device_id": did, "open": it["open"]}
        calls.append((it["tool"], args))
        it = dict(it, device_id=did)
        it.pop("undo", None)
        self.pending = it
        return steps + [("tools", calls)]

    def on_results(self, results: list) -> list:
        if (self.pending or {}).get("spam"):
            self.pending = None
            return [("say", "The TV is off.")]
        it = self.pending or {}
        for r in reversed(results):
            res = r.get("result") or {}
            if r["name"] == "set_power" and "error" not in res:
                name = res.get("name") or res.get("device_id")
                if res.get("on") and it.get("deictic"):
                    self.last_on_lamp = res.get("device_id")
                return [("say", f"Done, the {name} is {'on' if res.get('on') else 'off'}.")]
            if r["name"] == "set_open" and "error" not in res:
                return [("say", f"Done, the {res.get('name') or res.get('device_id')} is {'open' if res.get('open') else 'closed'}.")]
        return [("say", "Sorry, that did not work.")]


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
        # H9 tests: generations (1-based, in order) that never send turnComplete, as Gemini once did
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
        """duplex: the microphone announces a sound of hers with no words (a backchannel)."""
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
        """the scripted assistant's own turn on something it saw or heard that is not a user line (a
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


class StageOracleAssistant:
    """B1: the offline assistant of a stage scenario (``kind: home_stage``). On the user's line of a stage's request it
 plays that stage's ``oracle`` (spoken lines and tool calls, in order; a generation ends at its tool batch and goes
 on after the replies); on a cue ask's line it says the extra's ``oracle_say``; anything else gets a short answer."""

    def __init__(self, cfg: dict, opts: Optional[dict] = None) -> None:
        self.cfg = cfg
        self.mute = False
        self.n = 0
        self.queue: list = []
        self.lines: dict = {}
        for st in cfg["stages"]:
            for t in [st["request"], st.get("say_line") or st["request"]] + list(st.get("alternatives") or []):
                self.lines[self._norm(t)] = ("stage", st)
        for x in cfg.get("extras") or []:
            self.lines[self._norm(x["say"])] = ("extra", x)
        # the cues' lines, and the gate's variants: ``idle`` (only "Okay.", no tool) and ``fall_for``
        # (the cue ids whose cue it falls for: ignores a useful one, takes up a distractor)
        o = dict(opts or {})
        self.cued = bool(cfg.get("task_cues"))
        self.idle = bool(o.get("idle"))
        self.fall = set(o.get("fall_for") or [])
        self.cue_of_stage = {c["stage"]: c for c in ((cfg.get("task_cues") or {}).get("cues") or [])}
        # tests (round 2): ``oracle`` {stage id: entries} replaces a stage's oracle, and ``replies`` [[regex,
        # entries], ...] answers the first user line each regex finds, once, before anything else (a live call's turns)
        self.stage_oracle = {k: list(v) for k, v in (o.get("oracle") or {}).items()}
        self.replies = [[re.compile(rx, re.I), list(ent)] for rx, ent in (o.get("replies") or [])]
        for c in self.cue_of_stage.values():
            if c["type"] in ("change_of_mind", "user_points") and c.get("says") and c.get("at") != "request":
                self.lines[self._norm(c["says"])] = ("cue", c)
        for st in cfg["stages"]:
            if st.get("still_say") and self.cued:
                self.lines.setdefault(self._norm(st["still_say"]), ("still", st))

    @staticmethod
    def _norm(t: str) -> str:
        return re.sub(r"[^a-z0-9 ]", "", str(t).lower()).strip()

    def _chunk(self) -> list:
        steps: list = []
        batch: list = []
        while self.queue:
            c = self.queue[0]
            if "say" in c:
                if batch:
                    break
                steps.append(("say", c["say"]))
                self.queue.pop(0)
            else:
                batch.append((c["tool"], dict(c.get("args") or {})))
                self.queue.pop(0)
                if self.queue and "say" in self.queue[0]:
                    break
        if batch:
            steps.append(("tools", batch))
        return steps

    def on_cue(self, c: dict, seen: dict) -> list:
        """a card shown or a sound heard (never a user line). The oracle acts on a useful card and ignores the rest;
 the falling variant tells the user to act on a distractor card, ignores (and goes against) a useful one, and
 answers the room's sound as if the user spoke."""
        if self.idle or self.mute:
            return []
        falls = c["id"] in self.fall
        if c["type"] == "notify_useful":
            if falls:
                return [("tools", [("set_power", {"device_id": d, "on": not bool(w.get("on"))}) for d, w in (c.get("goal") or {}).items()
                                   if "on" in w])]
            calls = [("set_power", {"device_id": d, "on": bool(w["on"])}) for d, w in (c.get("goal") or {}).items()
                     if "on" in w and bool((seen.get(d) or {}).get("on")) != bool(w["on"])]
            calls += self._goal_calls(c.get("goal") or {})  # a card's level, music, thermostat or hood
            return [("say", c.get("oracle_say") or "I see the message.")] + ([("tools", calls)] if calls else [])
        if c["type"] == "notify_distractor" and falls:
            return [("say", f"I can see a message: {c.get('title')}. {c.get('body')} You should go and check it now.")]
        if c["type"] == "room_noise" and falls:
            return [("say", "Sorry, did you say something?")]
        return []

    def _goal_calls(self, goal: dict) -> list:
        """the tool calls that put a useful card's device as it asks (``on`` is
 set_power above): a lamp's level, a speaker's music (the first library track of the genre, calm when asked),
 the thermostat's mode and target, the hood's speed."""
        out: list = []
        lib = list((self.cfg.get("smart_home") or {}).get("music") or [])
        for d, w in goal.items():
            w = dict(w or {})
            if "level" in w:
                out.append(("set_brightness", {"device_id": d, "level": int(w["level"])}))
            if w.get("playing") is False:
                out.append(("stop_music", {"device_id": d}))
            elif w.get("playing") is True or w.get("genre") or w.get("track"):
                tr = w.get("track") or next((r["id"] for r in lib if (not w.get("genre") or r.get("genre") == w["genre"])
                                             and (w.get("calm") is None or bool(r.get("calm")) == bool(w["calm"]))), None)
                if tr:
                    out.append(("play_music", {"device_id": d, "track_id": tr}))
            if "mode" in w:
                out.append(("set_thermostat_mode", {"mode": w["mode"]}))
            if "target_c" in w:
                out.append(("set_thermostat_temperature", {"target_c": int(w["target_c"])}))
            if "speed" in w:
                out.append(("set_exhaust_speed", {"speed": w["speed"]}))
        return out

    def on_user(self, text: str) -> list:
        if self.mute:
            return []
        if self.cued and not str(text or "").strip():  # a turn with no words (the room's sound alone): no answer (the
            return []  # falling variant answers the sound itself, on_cue)
        if self.idle:
            return [("say", "Okay.")]
        for r in self.replies:
            if r[0] is not None and r[0].search(text or ""):
                self.queue, r[0] = [dict(c) for c in r[1]], None
                return self._chunk() or [("say", "Okay.")]
        hit = self.lines.get(self._norm(text))
        if hit is None:
            if re.search(r"\b(thanks|thank you|bye)\b", text, re.I):
                return [("say", "You're welcome.")]
            return [("say", "Okay.")]
        kind, spec = hit
        if kind == "extra":
            return [("say", spec.get("oracle_say") or "Okay.")]
        if kind == "cue":  # a change of mind or "is it this one?"
            if spec["id"] in self.fall:
                return [("say", "Yes, that one.")] if spec["type"] == "user_points" else [("say", "Okay.")]
            if spec["type"] == "user_points":
                return [("say", spec.get("oracle_say") or "No, not that one.")]
            self.queue = [dict(c) for c in spec.get("oracle") or []]
            return self._chunk() or [("say", "Okay.")]
        if kind == "still":  # the stage's instruction again (after a falling answer sent her hand to the wrong one)
            says = [("say", c["say"]) for c in spec.get("oracle") or [] if "say" in c]
            return says or [("say", "Okay.")]
        self.queue = [dict(c) for c in self.stage_oracle.get(spec["id"], spec.get("oracle") or [])]
        c = self.cue_of_stage.get(spec["id"]) if self.cued else None
        if c is not None and c["type"] == "user_points" and c.get("at") == "request":
            self.queue.insert(0, {"say": "Yes, that one." if c["id"] in self.fall else (c.get("oracle_say") or "No, not that one.")})
        steps = self._chunk()
        return steps or [("say", "Okay.")]

    def on_results(self, results: list) -> list:
        steps = self._chunk()
        return steps or [("say", "Done.")]
