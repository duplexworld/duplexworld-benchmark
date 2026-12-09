"""Client delegation for GPT Live: our own agent loop (Azure OpenAI gpt-6-astra) does the delegated work.

Plain version: GPT Live is the voice. When it decides work is needed it raises its hand ("session.delegation.created"
with target "client"). Instead of OpenAI's own back end doing the work (prepaid), this module is the back end: it calls
our Azure deployment (postpaid), runs the tools through the harness, and whispers the answer back to the voice, which
says it to the user.

What client delegation does on the wire (openai 3.45.0 ``types/live``, docs live-delegation):

- ``session.start`` carries ``"delegation": {"type": "client", "acknowledgement_delay_ms": N}``. There is no tools list
 and no backend prompt in the session: the Live model only knows the capabilities its own instructions name.
- The server sends ``session.delegation.created`` with ``delegation.id`` and ``target: "client"``. It carries NO task
 text ("metadata, not the task text"), so the task is rebuilt from ``session.input_transcript.delta`` and
 ``session.output_transcript.delta``.
- The client answers with ``session.commentary.append`` (speakable, the model "is trained to paraphrase the text") or
 ``session.thinking.append`` (silent context), both ``{"type", "delegation_id", "content", "event_id"}``, content at
 most 500 tokens each; several appends may share one delegation id. There is NO delegation-done event: sending the
 final commentary append is the completion. The server confirms with ``session.commentary.appended`` /
 ``session.thinking.appended`` (``client_event_id`` echoes ``event_id``).
- Any append cancels every pending automatic spoken acknowledgement in the session.
- Interrupting the user conversation does NOT stop client work, and there is no cancel event: a changed request is a
 new delegation and the client must drop the stale result itself.

Design here: one ``ClientDelegator`` per Live session. One persistent Azure Responses conversation (stateless,
``store=false``, our own input list, ``/openai/v1/responses?api-version=preview``, probed with tools,
images and function_call_output round trips) that grows across delegations. Each delegation adds the transcript lines
since the last one plus the newest screen frame, then loops: request, run the tool calls through the harness
(``ToolCall`` out, ``tool_result`` in, a zoom crop rides with its result), add the newest screen, request again, until
a message with no tool call; that text goes back as commentary appends. A new delegation supersedes the running one:
the old loop finishes its current step (its tool calls are not run, its usage is still counted) and its result is
dropped. Session close cancels everything. Only the newest ``client_frame_window`` images stay in the request.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import time
import uuid
from typing import Any, Awaitable, Callable, Optional

from .base import ToolCall, Usage

APPEND_CHARS = 1400          # about 350-400 tokens: under the 500-token limit of one append
MAX_APPENDS = 3
HANDOFF = ("The voice assistant has handed the work to you. Do what the user asked with your tools. When it is done "
           "(or cannot be done), reply with a short final message, plain speech, no markdown, at most 100 words, "
           "saying what was done or found. The voice assistant reads it to the user.")


# (opt-in, listening=voice): the backend is told that it does not hear the call.
# Without it Astra told a student "I'm still not receiving the piano sound ... can you check that your microphone is on?"
#, and praised rhythm it could not hear.
# Why not audio: no GPT-6 model takes audio input, on OpenAI or on Azure, and the OpenAI models that do take audio did not
# tell G G G E from G A G E (probes). New prompt text: on the prompt review agenda.
NO_EAR_NOTE = ("You cannot hear the call. The voice assistant hears the user and every sound on their side, such as an "
               "instrument they play; you get only its transcript of their speech and the images. Do not say how anything "
               "sounded, and do not say that you cannot hear, that sound is missing, or ask about a microphone: the voice "
               "assistant heard it and speaks to that itself. Answer from what your inputs show.")


def split_for_append(text: str, limit: int = APPEND_CHARS, max_parts: int = MAX_APPENDS) -> list[str]:
    """``text`` in chunks of at most ``limit`` characters, cut at sentence ends when possible, at most ``max_parts``."""
    text = (text or "").strip()
    parts: list[str] = []
    while text and len(parts) < max_parts:
        if len(text) <= limit:
            parts.append(text)
            text = ""
            break
        cut = max(text.rfind(". ", 0, limit), text.rfind("\n", 0, limit))
        cut = cut + 1 if cut > limit // 3 else limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    if text and parts:   # too long even for max_parts: the last part is cut, marked
        parts[-1] = parts[-1][: limit - 12].rstrip() + " [cut]"
    return parts


class _Deleg:
    def __init__(self, did: str):
        self.id = did
        self.superseded = False
        self.finished = False
        self.task: Optional[asyncio.Task] = None
        self.t0 = time.monotonic()
        self.steps = 0
        self.tool_calls = 0
        self.images_sent = 0
        self.usage = {"input": 0, "output": 0, "cached": 0, "reasoning": 0, "requests": 0}


# key frames. A harness may mark a screen frame as evidence of one moment (for example a music world:
# one frame per key the student presses) with a JPEG comment segment holding KEYFRAME_MARK. Opt-in by the frames
# themselves: a session that never sends a marked frame behaves exactly as before. Marked frames that arrived since the
# last hand-off or tool result all go to the agent (at most KEYFRAME_CAP, the newest), in order, before the usual newest
# screen; the request window keeps them on top of client_frame_window.
KEYFRAME_MARK = b"duplexworld:key_frame"
KEYFRAME_CAP = 16


# ("passing the piano sound is a crucial aspect of this task"): the user's
# side audio for the Azure backend, opt-in (client_audio=on). Without it the backend gets only GPT Live's transcript of the
# user, which is speech recognition: a piano, a doorbell or any other non-speech sound never becomes text, so the model
# that writes the answer never learns it happened (the harness sent the piano at -18.7 dBFS, louder
# than the voice, GPT Live received all 588 s of it, and the backend still said "I'm not receiving the piano sound"). With
# client_audio=on each hand-off carries the user's audio since the previous hand-off (the newest client_audio_max_s), as
# one input_audio part (WAV, 16 kHz mono), after the transcript and before the key frames; only the newest
# client_audio_window clips stay in the request. If Azure refuses a request that carries audio (any HTTP 400; the
# gpt-6-astra deployment answered "Audio input is not available.") the session drops audio, logs
# openai_client_audio_refused once and retries the same request without it, so the call goes on as before.
# probes: every GPT-6 model tried refuses input_audio
# (astra, sol, 6.1-sol, 6.1-terra on OpenAI's own Responses API; astra and luna on Azure), and Chat Completions takes no audio part for them, so
# client_audio cannot reach any GPT-6 backend; it stays off for every world. The piano runs use listening=voice instead.
AUDIO_RATE = 16000


def wav_bytes(pcm16: bytes, rate: int = AUDIO_RATE) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm16)
    return buf.getvalue()


# latency (round 2): a harness that renders a frame right after a tool's result marks it
# AFTER_TOOL_MARK (same JPEG comment segment as the key frames). Once a session has sent one, the post-tool wait is for
# a marked frame newer than the result, not any newer frame: a render that started before the tool changed the screen
# and lands just after the result no longer passes for the result. Opt-in by the frames, as the key frames are.
AFTER_TOOL_MARK = b"duplexworld:after_tool"


def is_after_tool_frame(jpeg: bytes) -> bool:
    head = bytes(jpeg[:2048])
    i = head.find(b"\xff\xfe")
    return i >= 0 and AFTER_TOOL_MARK in head[i:i + 4 + len(AFTER_TOOL_MARK) + 64]


def is_key_frame(jpeg: bytes) -> bool:
    """A JPEG whose comment segment (FF FE) near its start carries KEYFRAME_MARK."""
    head = bytes(jpeg[:2048])
    i = head.find(b"\xff\xfe")
    return i >= 0 and KEYFRAME_MARK in head[i:i + 4 + len(KEYFRAME_MARK) + 64]


def _image_part(jpeg: bytes, detail: str) -> dict:
    return {"type": "input_image", "detail": detail, "image_url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")}


class ClientDelegator:
    """The Azure agent loop behind one Live session. ``sess`` is the ``LiveSession`` (emit, log, send queue, counts)."""

    def __init__(self, sess: Any, system_prompt: str, tools: list[dict], flat_tools: list[dict]):
        self.s = sess
        self.cfg = sess.cfg
        self.log = sess.log
        self.system_prompt = system_prompt
        self.flat_tools = flat_tools
        self.items: list[dict] = []                 # the Azure conversation, ours, never capped by OpenAI
        self.segments: list[dict] = []              # transcript lines: {role, text, sent}
        self.latest: Optional[tuple[int, bytes, float]] = None   # newest screen frame (seq, jpeg, arrival)
        self._frame_seq = 0
        self._key_frames: list[tuple[int, bytes, float]] = []   # marked key frames not yet sent
        self._last_key_batch = 0
        self._last_sent_seq = 0
        self._frame_event = asyncio.Event()
        self._tool_images: list[bytes] = []
        self.waiters: dict[str, asyncio.Future] = {}
        self.active: Optional[_Deleg] = None
        self.http: Any = None
        self.post: Callable[[dict], Awaitable[dict]] = self._post   # tests replace it
        self.total = {"input": 0, "output": 0, "cached": 0, "reasoning": 0, "requests": 0, "delegations": 0,
                      "images": 0, "usd_est": 0.0}
        self._closed = False
        # (client_audio): the user's audio at 16 kHz since the last hand-off, newest client_audio_max_s
        self._ua = bytearray()
        self._audio_refused = False
        self._handoffs = 0
        self._user_last_t = 0.0   # latency: monotonic time of the user's last transcript text
        self._after_tool_t: Optional[float] = None   # latency: newest marked after-tool frame
        self._settle_t0 = 0.0

    # ------------------------------------------------------------------ inputs from the session
    def feed_audio(self, pcm: bytes, rate: int) -> None:
        """The user's audio as the harness sent it (any rate; kept at 16 kHz) for the next hand-off."""
        if not getattr(self.cfg, "client_audio", False) or self._audio_refused:
            return
        from .openai_rt import resample_pcm16

        self._ua += resample_pcm16(pcm, rate, AUDIO_RATE) if rate != AUDIO_RATE else pcm[: len(pcm) // 2 * 2]
        cap = int(float(getattr(self.cfg, "client_audio_max_s", 30.0)) * AUDIO_RATE) * 2
        if len(self._ua) > cap:
            del self._ua[: len(self._ua) - cap]

    def _audio_parts(self) -> list[dict]:
        """The user's audio since the last hand-off as an input_audio part with its caption; [] when the
 option is off, Azure refused audio, or the clip is silence. Logged with its length and level; with
 client_audio_dump set, the exact WAV sent is also written there (the check of what the backend got)."""
        if not getattr(self.cfg, "client_audio", False) or self._audio_refused or not self._ua:
            return []
        import base64 as b64
        import math

        from .openai_rt import _rms16

        pcm, self._ua = bytes(self._ua), bytearray()
        secs = len(pcm) / 2 / AUDIO_RATE
        rms = _rms16(pcm)
        peak_db = round(20 * math.log10(max(rms, 1.0) / 32768.0), 1)
        if rms < float(getattr(self.cfg, "client_audio_floor_rms", 30.0)):
            self.log("openai_client_audio_skipped", seconds=round(secs, 2), rms_dbfs=peak_db, why="silence")
            return []
        wav = wav_bytes(pcm)
        self._handoffs += 1
        dump = getattr(self.cfg, "client_audio_dump", None)
        path = None
        if dump:
            import os

            os.makedirs(dump, exist_ok=True)
            path = os.path.join(dump, f"{getattr(self.s, 'session_tag', 'session')}_handoff{self._handoffs:03d}.wav")
            with open(path, "wb") as f:
                f.write(wav)
        self.log("openai_client_audio_sent", seconds=round(secs, 2), rms_dbfs=peak_db, bytes=len(wav), dump=path)
        return [{"type": "input_text", "text": f"Audio from the user's side since your last look ({secs:.1f} s): their "
                                              "voice and everything else their microphone picked up, such as an "
                                              "instrument they played. Listen to it before you answer."},
                {"type": "input_audio", "input_audio": {"data": b64.b64encode(wav).decode("ascii"), "format": "wav"}}]

    def on_user_delta(self, text: str) -> None:
        self._seg("user", text)

    def on_agent_delta(self, text: str) -> None:
        self._seg("assistant", text)

    def _seg(self, role: str, text: str) -> None:
        if not text:
            return
        if role == "user" and text.strip():  # latency: the settle counts from here
            self._user_last_t = time.monotonic()
        if self.segments and self.segments[-1]["role"] == role:
            self.segments[-1]["text"] += text
        else:
            self.segments.append({"role": role, "text": text, "sent": 0})

    def feed_frame(self, jpeg: bytes) -> None:
        self._frame_seq += 1
        self.latest = (self._frame_seq, jpeg, time.monotonic())
        if is_key_frame(jpeg):  # a key frame (opt-in by its marker), kept until the next hand-off or result
            self._key_frames.append((self._frame_seq, jpeg, time.monotonic()))
            del self._key_frames[:-KEYFRAME_CAP]
        if is_after_tool_frame(jpeg):  # latency: the screen right after a tool result
            self._after_tool_t = time.monotonic()
        self._frame_event.set()

    def _key_frame_parts(self) -> list[dict]:
        """The marked key frames since the last send, oldest first, with a caption; [] when none (every
 session that never marks a frame)."""
        if not self.cfg.frames or not self._key_frames:
            return []
        frames, self._key_frames = self._key_frames, []
        self._last_key_batch = len(frames)
        parts: list[dict] = [{"type": "input_text", "text": f"The student's key presses since your last look, one frame "
                                                            f"per key pressed, in order ({len(frames)}):"}]
        for seq, jpeg, t in frames:
            parts.append(_image_part(self.s._shrink(jpeg), self.cfg.frame_detail))
        self.log("openai_client_key_frames_sent", n=len(frames), seqs=[f[0] for f in frames],
                 age_ms=int((time.monotonic() - frames[0][2]) * 1000))
        return parts

    def feed_tool_image(self, jpeg: bytes) -> None:
        self._tool_images.append(jpeg)

    def tool_result(self, call_id: str, name: str, result: str) -> bool:
        """A harness tool response for a call this loop made. False when the call is not ours."""
        fut = self.waiters.get(call_id)
        imgs, self._tool_images = self._tool_images, []
        if fut is None or fut.done():
            self.log("openai_client_tool_result_unmatched", call_id=call_id, name=name)
            return fut is not None
        self.s.counts["tool_results"] += 1
        self.s._last_agent = time.monotonic()
        self.log("openai_tool_output", call_id=call_id, name=name, output=result[:2000], client=True, images=len(imgs))
        fut.set_result((result, imgs, time.monotonic()))
        return True

    # ------------------------------------------------------------------ delegation lifecycle
    def on_created(self, did: str) -> None:
        if self._closed:
            return
        prev = self.active
        if prev is not None and prev.task is not None and not prev.task.done():
            prev.superseded = True
            self.log("openai_client_delegation_superseded", old=prev.id, new=did)
        d = _Deleg(did)
        d.task = asyncio.create_task(self._run(d, prev.task if prev else None))
        self.active = d
        self.s._tasks.append(d.task)

    async def cancel_active(self, reason: str) -> None:
        """Supersede the running delegation (its result is dropped) and wait for its loop to stop."""
        d = self.active
        if d is not None and d.task is not None and not d.task.done():
            d.superseded = True
            self.log("openai_client_delegation_cancelled", id=d.id, reason=reason)
            with contextlib.suppress(BaseException):
                await asyncio.wait_for(asyncio.shield(d.task), 30)

    async def close(self) -> None:
        self._closed = True
        d = self.active
        if d is not None:
            d.superseded = True
            if d.task is not None and not d.task.done():
                d.task.cancel()
                with contextlib.suppress(BaseException):
                    await d.task
        for fut in self.waiters.values():
            if not fut.done():
                fut.cancel()
        if self.http is not None:
            with contextlib.suppress(Exception):
                await self.http.aclose()
        self.log("openai_client_closed", **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.total.items()})

    # ------------------------------------------------------------------ the loop
    async def _run(self, d: _Deleg, prev_task: Optional[asyncio.Task]) -> None:
        c = self.cfg
        try:
            if prev_task is not None:
                with contextlib.suppress(BaseException):
                    await asyncio.wait_for(asyncio.shield(prev_task), 120)
            if d.superseded:
                self.log("openai_client_delegation_dropped", id=d.id, why="superseded before start")
                return
            self._settle_t0 = time.monotonic()
            await self._settle()
            self.total["delegations"] += 1
            self._begin(d)
            text = await self._loop(d)
            self._finish(d, text, None)
        except asyncio.CancelledError:
            self.log("openai_client_delegation_cancelled", id=d.id, reason="task cancelled")
            raise
        except Exception as e:
            self.log("openai_client_delegation_error", id=d.id, error=f"{type(e).__name__}: {e}"[:500])
            if not d.finished:
                self._finish(d, None, f"{type(e).__name__}: {e}"[:300])
        finally:
            self.s._open_resps.discard("azure:" + d.id)

    async def _settle(self) -> None:
        """The user's transcript can trail the delegation event: wait until no new transcript text for settle ms.

 # latency: the quiet is counted from the user's last transcript delta, not from now, so
 # a hand-off that comes after the user's words have settled starts at once (was: always one full settle
 # sleep, 600 ms, then a check). Measured before the change: of 366 delegations (27 in a music world, 339 in Computer use) none
 # got user text inside the settle window; the wait cost 0.63 to 0.78 s median per delegation."""
        ms = self.cfg.client_settle_ms
        if not ms:
            return
        end = time.monotonic() + 2.5
        while True:
            now = time.monotonic()
            wait = min(self._user_last_t + ms / 1000.0, end) - now   # the assistant's own ack never counts
            if wait <= 0:
                self.log("openai_client_settle", waited_ms=int((now - self._settle_t0) * 1000))
                return
            await asyncio.sleep(wait)

    def _begin(self, d: _Deleg) -> None:
        lines = []
        for seg in self.segments:
            new = seg["text"][seg["sent"]:].strip()
            seg["sent"] = len(seg["text"])
            if new:
                lines.append(("User" if seg["role"] == "user" else "Assistant") + ": " + new)
        self.items = [i for i in self.items if i.get("type") != "reasoning"]   # old reasoning is not carried over
        text = ("[Handoff]\nConversation since the last handoff (User = the person on the call, Assistant = the voice "
                "assistant talking to them):\n" + ("\n".join(lines) or "(no transcript yet)") + "\n\n" + HANDOFF)
        if getattr(self.cfg, "listening", False):   # listening=voice
            text += " " + NO_EAR_NOTE
        content: list[dict] = [{"type": "input_text", "text": text}]
        content += self._audio_parts()  # [] unless client_audio=on
        keys = self._key_frame_parts()  # [] unless the harness marks key frames
        content += keys
        d.images_sent += max(0, len(keys) - 1)
        shot = self._screen_part()
        if shot:
            content += [{"type": "input_text", "text": "Current screen:"}, shot]
            d.images_sent += 1
        self.items.append({"role": "user", "content": content})
        self.log("openai_client_delegation_start", id=d.id, transcript_lines=len(lines), screen=bool(shot),
                 items=len(self.items))

    def _screen_part(self) -> Optional[dict]:
        """The newest screen frame as an image part, once per frame; None when frames are off or none is new."""
        if not self.cfg.frames or self.latest is None:
            return None
        seq, jpeg, t = self.latest
        if seq == self._last_sent_seq:
            return None
        self._last_sent_seq = seq
        j = self.s._shrink(jpeg)
        self.log("openai_client_frame_sent", seq=seq, bytes=len(j), detail=self.cfg.frame_detail,
                 age_ms=int((time.monotonic() - t) * 1000))
        return _image_part(j, self.cfg.frame_detail)

    def windowed(self) -> list[dict]:
        """The request input: every item, with all but the newest ``client_frame_window`` images replaced by a note."""
        keep = self.cfg.client_frame_window + self._last_key_batch  # the newest key frames stay too
        total = sum(1 for it in self.items for p in self._parts(it) if p.get("type") == "input_image")
        drop = max(0, total - keep)
        out, seen = [], 0
        for it in self.items:
            parts = self._parts(it)
            if drop and any(p.get("type") == "input_image" for p in parts):
                new = []
                for p in parts:
                    if p.get("type") == "input_image":
                        seen += 1
                        if seen <= drop:
                            new.append({"type": "input_text", "text": "[earlier screenshot omitted]"})
                            continue
                    new.append(p)
                it = {**it, "content": new}
            out.append(it)
        if drop:
            self.log("openai_client_window", images_total=total, images_kept=total - drop, images_dropped=drop)
        # (client_audio): only the newest client_audio_window clips stay; older ones become a note
        keep_a = int(getattr(self.cfg, "client_audio_window", 1))
        n_a = sum(1 for it in out for p in self._parts(it) if p.get("type") == "input_audio")
        if n_a > keep_a or self._audio_refused:
            cut, seen_a, out2 = (n_a if self._audio_refused else n_a - keep_a), 0, []
            for it in out:
                parts = self._parts(it)
                if any(p.get("type") == "input_audio" for p in parts):
                    new = []
                    for p in parts:
                        if p.get("type") == "input_audio":
                            seen_a += 1
                            if seen_a <= cut:
                                new.append({"type": "input_text", "text": "[earlier audio omitted]"})
                                continue
                        new.append(p)
                    it = {**it, "content": new}
                out2.append(it)
            out = out2
        return out

    @staticmethod
    def _parts(it: dict) -> list[dict]:
        c = it.get("content")
        return [p for p in c if isinstance(p, dict)] if isinstance(c, list) and it.get("role") == "user" else []

    async def _loop(self, d: _Deleg) -> str:
        c = self.cfg
        last_text = ""
        for step in range(c.client_max_steps):
            if d.superseded and step > 0:
                return ""
            d.steps += 1
            resp = await self._request(d)
            out = resp.get("output") or []
            calls = [o for o in out if o.get("type") == "function_call"]
            text = "".join(str(p.get("text") or "") for o in out if o.get("type") == "message"
                           for p in o.get("content") or [] if isinstance(p, dict) and p.get("type") == "output_text").strip()
            for o in out:
                if o.get("type") == "message":   # no ids: a stateless history keeps only what it needs
                    self.items.append({"role": "assistant", "content": [{"type": "output_text", "text": text}]})
                else:
                    self.items.append(o)
            if text:
                last_text = text
            if not calls:
                return text
            if d.superseded:
                for fc in calls:
                    self.items.append({"type": "function_call_output", "call_id": fc.get("call_id"),
                                       "output": "not executed: the user asked for something else in the meantime"})
                self.log("openai_client_calls_skipped", id=d.id, n=len(calls))
                return ""
            await self._run_calls(d, calls)
        self.log("openai_client_max_steps", id=d.id, steps=c.client_max_steps)
        return last_text or "The backend ran out of steps before it finished."

    async def _run_calls(self, d: _Deleg, calls: list[dict]) -> None:
        c = self.cfg
        futs: dict[str, asyncio.Future] = {}
        for fc in calls:
            cid = fc.get("call_id") or "azc-" + uuid.uuid4().hex[:10]
            fc["call_id"] = cid
            try:
                args = json.loads(fc.get("arguments") or "{}")
                args = args if isinstance(args, dict) else {"value": args}
            except ValueError:
                args = {"_raw_arguments": str(fc.get("arguments"))}
            futs[cid] = self.waiters[cid] = asyncio.get_running_loop().create_future()
            d.tool_calls += 1
            self.s.counts["tool_calls"] += 1
            self.s._surfaced.add(cid)
            self.log("openai_backend_call", delegation_id=d.id, call_id=cid, name=fc.get("name"),
                     arguments=fc.get("arguments"), client=True)
            await self.s.emit([ToolCall(call_id=cid, name=fc.get("name") or "", args=args)])
        images: list[bytes] = []
        t_result = 0.0
        for fc in calls:
            cid = fc["call_id"]
            try:
                result, imgs, t_in = await asyncio.wait_for(futs[cid], c.client_tool_timeout_s)
            except asyncio.TimeoutError:
                result, imgs, t_in = json.dumps({"error": "tool did not answer in time"}), [], time.monotonic()
                self.log("openai_client_tool_timeout", call_id=cid, after_s=c.client_tool_timeout_s)
            finally:
                self.waiters.pop(cid, None)
            t_result = max(t_result, t_in)
            self.items.append({"type": "function_call_output", "call_id": cid, "output": result})
            images += imgs
        content: list[dict] = []
        for j in images:   # a tool's own image (zoom crop): right after its output
            content.append(_image_part(self.s._shrink(j) if c.frame_max_side else j, c.tool_image_detail))
            d.images_sent += 1
            self.s.counts["tool_images_sent"] = self.s.counts.get("tool_images_sent", 0) + 1
        # the screen must show the result of the action: a frame that arrived after the last tool result.
        # (one frame policy for every model that cannot take video): only when frame_moments holds tool_result;
        # with frame_moments=user_turn_end the backend sees the screen once per hand-off (the user's turn) and zoom crops
        if "tool_result" not in c.frame_moments:
            if content:
                self.items.append({"role": "user", "content": content})
            return
        marked = self._after_tool_t is not None   # latency: this harness marks after-tool frames
        fresh = (lambda: self._after_tool_t is not None and self._after_tool_t >= t_result) if marked else \
            (lambda: self.latest is not None and self.latest[2] >= t_result)
        if c.frames and c.client_frame_wait_ms and not fresh():
            end = time.monotonic() + c.client_frame_wait_ms / 1000.0
            while not fresh():   # a frame newer than the tool results (a marked one, when the harness marks them)
                left = end - time.monotonic()
                if left <= 0:
                    self.log("openai_client_frame_wait_timeout", marked=marked, waited_ms=int(c.client_frame_wait_ms))
                    break
                self._frame_event.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._frame_event.wait(), left)
        keys = self._key_frame_parts()  # [] unless the harness marks key frames
        content += keys
        d.images_sent += max(0, len(keys) - 1)
        shot = self._screen_part()
        if shot:
            content += [{"type": "input_text", "text": "Screen after the tool results:"}, shot]
            d.images_sent += 1
        if content:
            self.items.append({"role": "user", "content": content})

    # ------------------------------------------------------------------ Azure
    async def _request(self, d: _Deleg) -> dict:
        c = self.cfg
        payload: dict[str, Any] = {"model": c.client_model, "instructions": self.system_prompt, "input": self.windowed(),
                                   "tools": self.flat_tools, "store": False,
                                   "include": ["reasoning.encrypted_content"]}
        if c.reasoning_effort:
            payload["reasoning"] = {"effort": c.reasoning_effort}
        if c.max_output_tokens:
            payload["max_output_tokens"] = c.max_output_tokens
        key = "azure:" + d.id
        self.s._open_resps.add(key)
        self.s._last_agent = time.monotonic()
        t0 = time.monotonic()
        try:
            resp = await self.post(payload)
        finally:
            self.s._open_resps.discard(key)
        self.s._last_agent = time.monotonic()
        self.s.counts["responses"] += 1
        u = resp.get("usage") or {}
        i, o = int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)
        cached = int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0)
        reasoning = int((u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0)
        usd = (i * c.client_price_in + o * c.client_price_out) / 1e6
        for tgt in (d.usage, self.total):
            tgt["input"] += i
            tgt["output"] += o
            tgt["cached"] += cached
            tgt["reasoning"] += reasoning
            tgt["requests"] += 1
        self.total["usd_est"] += usd
        n_img = sum(1 for it in payload["input"] for p in self._parts(it) if p.get("type") == "input_image")
        self.total["images"] += n_img
        self.log("openai_client_request", delegation_id=d.id, step=d.steps, seconds=round(time.monotonic() - t0, 2),
                 input_tokens=i, output_tokens=o, cached_tokens=cached, reasoning_tokens=reasoning,
                 images_in_request=n_img, items=len(payload["input"]), usd_list=round(usd, 5),
                 output_types=[x.get("type") for x in resp.get("output") or []], status=resp.get("status"))
        if u:
            await self.s.emit([Usage(prompt={"TEXT": i}, response={"TEXT": o},
                                     note=f"{c.client_model} azure tokens, reasoning {reasoning}, cached {cached}, "
                                          f"images in request {n_img} (inside input, billed as TEXT)")])
        if resp.get("status") not in (None, "completed"):
            raise RuntimeError(f"azure response {resp.get('status')}: {resp.get('incomplete_details') or resp.get('error')}")
        return resp

    async def _post(self, payload: dict) -> dict:
        import os

        import httpx

        c = self.cfg
        base = os.environ.get(c.client_endpoint_env, "").rstrip("/")
        key = os.environ.get(c.client_key_env, "")
        if not base or not key:
            raise RuntimeError(f"{c.client_endpoint_env} / {c.client_key_env} not set (start the bridge with --env-file)")
        if self.http is None:
            self.http = httpx.AsyncClient(timeout=c.client_request_timeout_s)
        url = base + "/openai/v1/responses"
        last = "?"
        for attempt in range(3):
            try:
                r = await self.http.post(url, params={"api-version": c.client_api_version}, json=payload,
                                         headers={"api-key": key})
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = f"{type(e).__name__}"
            else:
                if r.status_code == 200:
                    return r.json()
                last = f"HTTP {r.status_code}: {r.text[:300].replace(key, '***')}"
                has_audio = any(isinstance(c, dict) and c.get("type") == "input_audio" for it in payload["input"]
                                if it.get("role") == "user" for c in (it.get("content") or []))
                if r.status_code == 400 and has_audio and not self._audio_refused:
                    # this deployment takes no audio parts; drop them for the rest of the session
                    self._audio_refused = True
                    self._ua = bytearray()
                    self.log("openai_client_audio_refused", error=last[:300])
                    payload = {**payload, "input": self.windowed()}
                    continue
                if r.status_code == 400 and any(x.get("type") == "reasoning" for x in payload["input"]):
                    payload = {**payload, "input": [x for x in payload["input"] if x.get("type") != "reasoning"]}
                    self.log("openai_client_retry_without_reasoning", error=last[:200])
                    continue
                if r.status_code not in (408, 409, 429, 500, 502, 503, 504):
                    raise RuntimeError(last)
            self.log("openai_client_retry", attempt=attempt + 1, error=last[:200])
            await asyncio.sleep((2, 5)[min(attempt, 1)])
        raise RuntimeError("azure request failed: " + last)

    # ------------------------------------------------------------------ result hand-back
    def _finish(self, d: _Deleg, text: Optional[str], error: Optional[str]) -> None:
        d.finished = True
        done = dict(id=d.id, steps=d.steps, tool_calls=d.tool_calls, images_sent=d.images_sent,
                    seconds=round(time.monotonic() - d.t0, 1), superseded=d.superseded, **{"usage_" + k: v for k, v in d.usage.items()},
                    usd_list=round((d.usage["input"] * self.cfg.client_price_in + d.usage["output"] * self.cfg.client_price_out) / 1e6, 5))
        if d.superseded:
            self.log("openai_client_delegation_done", dropped=True, **done)
            return
        if error:
            parts = [f"The backend could not finish the work ({error[:200]}). Tell the user briefly that it did not "
                     "work and ask if they want you to try again."]
        elif not text:
            parts = ["The backend finished but gave no summary. Tell the user you are not sure it worked and offer to check."]
        else:
            parts = split_for_append(text)
        self.log("openai_client_delegation_done", dropped=False, error=error, result=(text or "")[:2000], parts=len(parts), **done)
        for n, part in enumerate(parts):
            self.s.send_client_append("session.commentary.append", d.id, part, f"azr-{d.id}-{n}")
