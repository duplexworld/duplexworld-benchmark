# the user's microphone stream on its own steady clock, copied from the original Midtown world src/call/micstream.py , measured chunk by chunk
"""The walker's open microphone into the Live session, as a steady stream.

In plain words: the microphone is a metronome. Every 100 ms of the call one 100 ms piece of sound goes to the
assistant, his voice when he is talking and silence otherwise, so the assistant always hears the call as it happens.
Before this, when the program was busy for a moment (a picture drawn in software, 2 s each), the metronome skipped
the beats it missed and restarted, so the stream fell further behind the call each time: 97.1 s of sound in a 114 s
call , each line heard later than the last.

**Say it out loud:** "The walker's microphone now keeps time like a metronome: a missed beat is made up at once, and
every call records how far behind it ever got; more than 3 s and the call is thrown out as our fault."

``SteadyMic`` is the harness's ``tau2.user.spoken_lines.SpokenUser`` (read only, unchanged) with its microphone loop
replaced:

- the chunks due are counted from the call clock since the stream opened, and every chunk due is sent: a stall is
 made up at once with the chunks it owes (his queued words first, then silence), never skipped, so the audio sent
 always matches the time gone by; the stream's lag (the call time gone by less the audio sent, measured after each
 send) is kept, its largest value and the moments it passed ``LAG_MARK_S``;
- each line's first and last voiced chunk on the wire (``t_wire``, ``t_wire_end``), so a record can say when the
 assistant could first hear a line, not only when the walker decided it;
- the TTS on its own threads: the task's fixed lines synthesized at the call's start, all at once (``prefetch``, a cache
 by text, this voice and this model), and a free line streamed from ElevenLabs as its audio arrives, its first
 bytes on the wire while the rest is still coming (``stream_tts``); each line's TTS times in ``tts_log``;
- (live only) the WebSocket's own send buffer after each chunk (``ws_buffer_max_bytes``): bytes the operating system
 had not sent yet, the one queue below the stream that the clock cannot see.

The sender never waits on a picture, a paint, a tool or a TTS fetch itself: those run elsewhere (the pump's thread,
``asyncio.to_thread``); what it shares is the event loop, so the call keeps every sidecar request off the loop while a
picture is drawn (``src/call/voice.py`` ``VoiceCall._quick``). ``record`` is written as ``mic.json`` and read by the
VOID rule ``mic_behind`` (``src/call/void_rules.py``).
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from concurrent.futures import Future, ThreadPoolExecutor
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from tau2.user.spoken_lines import USER_RATE, VOICE_SETTINGS, SpokenUser, speakable

LAG_MARK_S = 0.5      # a lag above this is kept as an episode (when, how long behind)
VOID_LAG_S = 3.0      # the VOID rule's threshold (src/call/void_rules.py mic_behind), recorded here for the record


class SteadyMic(SpokenUser):
    """``SpokenUser`` with a microphone loop that keeps time (see the module's docstring)."""

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.t_open: Optional[float] = None
        self.sent_s = 0.0
        self.chunks = 0
        self.lag_max_s = 0.0
        self.lag_max_t: Optional[float] = None
        self.burst_max = 0             # the most chunks sent in one go (1 when the loop is never late)
        self.episodes: list = []       # {t, lag_s}: each time the lag rose past LAG_MARK_S, and its peak
        self.ws_buffer_max_bytes = 0
        self.t_last_send: Optional[float] = None
        self.lines: list = []          # {text, t_queued, t_wire, t_wire_end}
        self._wired: Optional[dict] = None   # the line whose voiced chunks are going out now
        self._episode: Optional[dict] = None
        self._tts = ThreadPoolExecutor(3, thread_name_prefix="nyc-tts")   # (at most 2 of them talk to ElevenLabs at once: TTS_SLOTS)
        self._cache: dict = {}         # spoken text: Future of its PCM (this voice, this model)
        self.tts_log: dict = {}        # text: {first_byte_s, total_s, cached, streamed}
        self.stream_tts = self._custom_synth is None   # (a live voice streams; the offline tone has nothing to stream)
        self._streaming = False

    # ------------------------------------------------------------------ the TTS
    # the ElevenLabs account allows 3 requests at once; the prefetch of the
    # task's fixed lines sent 4 together and the walker's next line failed with 429 concurrent_limit_exceeded, which
    # ended the call. So every request here holds one of TTS_SLOTS (2, one slot spare for anything else on the
    # account) and a 429 is retried after a short wait instead of ending the call.
    TTS_SLOTS = threading.BoundedSemaphore(2)
    TTS_RETRY_WAITS_S = (0.4, 0.8, 1.6, 2.0, 2.0, 2.0)

    @staticmethod
    def _is_busy(err: BaseException) -> bool:
        s = str(err)
        return "429" in s or "concurrent_limit_exceeded" in s or "too_many_concurrent_requests" in s or "rate_limit" in s

    def _synth_safe(self, spoken: str) -> bytes:
        """(a TTS thread) ``self._synth`` within the account's request limit, retried while ElevenLabs is busy."""
        for i, wait in enumerate((0.0,) + self.TTS_RETRY_WAITS_S):
            if wait:
                time.sleep(wait)
            with self.TTS_SLOTS:
                try:
                    return self._synth(spoken)
                except Exception as err:   # noqa: BLE001 (only a busy reply is retried)
                    if not self._is_busy(err) or i == len(self.TTS_RETRY_WAITS_S):
                        raise
                    self.tts_busy_retries = getattr(self, "tts_busy_retries", 0) + 1
        raise RuntimeError("unreachable")
    def _client_now(self) -> Any:
        if self._client is None:
            from elevenlabs import ElevenLabs

            key = os.getenv("ELEVENLABS_API_KEY")
            if not key:
                raise RuntimeError("ELEVENLABS_API_KEY is not set")
            self._client = ElevenLabs(api_key=key, timeout=20.0)
        return self._client

    def _bill(self, spoken: str, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        if self.spend_cb is None or self._custom_synth is not None:
            return
        usd = len(spoken) / 1000.0 * self.usd_per_1k_chars
        if loop is not None:   # (from a TTS thread: the call's money is counted on its own loop)
            loop.call_soon_threadsafe(self.spend_cb, f"elevenlabs tts {len(spoken)} chars", usd)
        else:
            self.spend_cb(f"elevenlabs tts {len(spoken)} chars", usd)

    def prefetch(self, texts: list) -> int:
        """Synthesize ``texts`` now, all at once on the TTS threads (each billed once, at most once per text): the
 task's fixed lines, so each is spoken the moment it is due. Returns how many were started."""
        loop = asyncio.get_running_loop()
        n = 0
        for text in texts:
            spoken = speakable(text, self.math_caps)
            if not spoken or spoken in self._cache:
                continue

            def job(sp: str = spoken) -> bytes:
                pcm = self._synth_safe(sp)
                self._bill(sp, loop)
                return pcm
            self._cache[spoken] = self._tts.submit(job)
            n += 1
        return n

    def cached(self, text: str) -> Optional[Future]:
        return self._cache.get(speakable(text, self.math_caps))

    async def prepare(self, text: str) -> bytes:
        """The line's PCM: from the cache when it was synthesized ahead, else synthesized now on the TTS threads."""
        spoken = speakable(text, self.math_caps)
        if not spoken:
            return b""
        t0 = time.monotonic()
        fut = self._cache.get(spoken)
        if fut is not None:
            pcm = await asyncio.wrap_future(fut)
            self.tts_log[text] = {"first_byte_s": round(time.monotonic() - t0, 3), "total_s": round(time.monotonic() - t0, 3),
                                  "cached": True, "streamed": False}
            return pcm
        pcm = await asyncio.get_running_loop().run_in_executor(self._tts, self._synth_safe, spoken)
        self._bill(spoken)
        self.tts_log[text] = {"first_byte_s": round(time.monotonic() - t0, 3), "total_s": round(time.monotonic() - t0, 3),
                              "cached": False, "streamed": False}
        return pcm

    def _stream_into(self, spoken: str, put: Callable[[bytes], None]) -> None:
        """(a TTS thread) ``_stream_once`` within the account's request limit; a busy reply before any audio is
 retried after a short wait (after audio has gone out, an error is raised as before)."""
        got = [0]

        def counted(b: bytes) -> None:
            got[0] += len(b)
            put(b)
        for i, wait in enumerate((0.0,) + self.TTS_RETRY_WAITS_S):
            if wait:
                time.sleep(wait)
            with self.TTS_SLOTS:
                try:
                    return self._stream_once(spoken, counted)
                except Exception as err:   # noqa: BLE001
                    if got[0] or not self._is_busy(err) or i == len(self.TTS_RETRY_WAITS_S):
                        raise
                    self.tts_busy_retries = getattr(self, "tts_busy_retries", 0) + 1

    def _stream_once(self, spoken: str, put: Callable[[bytes], None]) -> None:
        """(a TTS thread) ElevenLabs' streamed PCM for ``spoken``, each piece handed to ``put`` as it arrives."""
        from elevenlabs.types import VoiceSettings

        carry = b""
        for piece in self._client_now().text_to_speech.stream(
                self.voice_id, text=spoken, model_id=self.model_id, output_format="pcm_16000",
                voice_settings=VoiceSettings(**VOICE_SETTINGS), apply_text_normalization="auto"):
            if not piece:
                continue
            piece = carry + bytes(piece)
            cut = len(piece) - len(piece) % 2
            carry = piece[cut:]
            if cut:
                put(piece[:cut])

    async def say(self, text: str, before_audio: Optional[Callable[[float], Any]] = None,
                  on_start: Optional[Callable[[dict], None]] = None, pcm: Optional[bytes] = None,
                  kind: Optional[str] = None) -> Optional[float]:
        """As ``SpokenUser.say``; a live line not synthesized ahead is streamed: its first audio goes out as soon as
 ElevenLabs sends it. A stream that fails before any audio falls back to the whole-line request."""
        spoken = speakable(text, self.math_caps)
        if (pcm is not None or not spoken or not self.stream_tts or before_audio is not None
                or spoken in self._cache):
            return await super().say(text, before_audio=before_audio, on_start=on_start, pcm=pcm, kind=kind)
        loop = asyncio.get_running_loop()
        if self._mic is None or self._mic.done():
            self._mic = loop.create_task(self._mic_loop())
        t_req = time.monotonic()
        first: asyncio.Future = loop.create_future()
        got = bytearray()
        row: dict = {"t": None, "dur_s": 0.0, "text": text, "spoken": spoken, "chars": len(spoken), "pcm": b""}
        if kind is not None:
            row["kind"] = kind

        def on_piece(b: bytes) -> None:   # (on the loop)
            if not first.done():
                first.set_result(time.monotonic())
                row["t"] = self.clock.now()
                self._row = row
                self._done = loop.create_future()
                self.speaking = True
                self._streaming = True
                if on_start is not None:
                    on_start(row)
            got.extend(b)
            self._pending.extend(b)

        self._streaming = False
        job = loop.run_in_executor(self._tts, self._stream_into, spoken, lambda b: loop.call_soon_threadsafe(on_piece, b))
        try:
            await job
        except Exception:  # noqa: BLE001 (the stream failed: the whole line instead, if nothing was sent yet)
            if not first.done():
                self._streaming = False
                return await super().say(text, on_start=on_start, kind=kind)
        await asyncio.sleep(0)   # (the last pieces handed over by call_soon_threadsafe land first)
        self._bill(spoken)
        self._streaming = False
        if not first.done():   # (an empty stream: nothing to say)
            return None
        row["pcm"] = bytes(got)
        row["dur_s"] = len(got) / 2 / USER_RATE
        self.tts_log[text] = {"first_byte_s": round(first.result() - t_req, 3), "total_s": round(time.monotonic() - t_req, 3),
                              "cached": False, "streamed": True}
        done = self._done
        if not self._pending and done is not None and not done.done():
            self.speaking = False
            done.set_result(self.clock.now())
        t_end = await asyncio.wait_for(done, row["dur_s"] + 5.0)
        self.track.user.append(row)
        return t_end

    async def close(self) -> None:
        await super().close()
        self._tts.shutdown(wait=False, cancel_futures=True)

    def _ws_buffer(self) -> int:
        """The live WebSocket's unsent bytes (0 offline or when it cannot be read)."""
        try:
            ws = getattr(getattr(self.wire, "session", None), "wire", None)
            tr = getattr(getattr(ws, "_ws", None), "transport", None)
            return int(tr.get_write_buffer_size()) if tr is not None else 0
        except Exception:  # noqa: BLE001 (a reading for the record only)
            return 0

    def _note_lag(self, now: float) -> None:
        lag = (now - float(self.t_open or 0.0)) - self.sent_s
        if lag > self.lag_max_s:
            self.lag_max_s, self.lag_max_t = lag, now
        if lag > LAG_MARK_S:
            if self._episode is None:
                self._episode = {"t": round(now, 3), "lag_s": round(lag, 3)}
                self.episodes.append(self._episode)
            else:
                self._episode["lag_s"] = round(max(self._episode["lag_s"], lag), 3)
        else:
            self._episode = None

    async def _mic_loop(self) -> None:
        step = int(USER_RATE * self.chunk_s) * 2
        silence = b"\x00" * step
        t0 = self.clock.now()
        if self.t_open is None:
            self.t_open = t0
        else:   # (a reopened stream keeps its count: the time it was closed is owed as silence)
            t0 = self.t_open
        n = int(round(self.sent_s / self.chunk_s))
        try:
            while True:
                due = int((self.clock.now() - t0) / self.chunk_s) + 1 - n
                burst = 0
                while due > 0:
                    chunk = bytes(self._pending[:step])
                    del self._pending[:step]
                    last = bool(chunk) and not self._pending and not self._streaming
                    row = self._row
                    t_send = self.clock.now()
                    await self.wire.send_audio(chunk + silence[len(chunk):])
                    n += 1
                    burst += 1
                    due -= 1
                    self.chunks += 1
                    self.sent_s = n * self.chunk_s
                    self.t_last_send = t_send
                    if chunk and row is not None:
                        if self._wired is not row:   # (the line's first voiced chunk on the wire)
                            self._wired = row
                            self.lines.append({"text": row.get("text"), "t_queued": round(float(row.get("t", t_send)), 3),
                                               "t_wire": round(t_send, 3), "t_wire_end": None})
                        self.lines[-1]["t_wire_end"] = round(self.clock.now(), 3)
                    if last and self._done is not None and not self._done.done():
                        self.speaking = False
                        self._done.set_result(self.clock.now())
                    self._note_lag(self.clock.now())
                self.burst_max = max(self.burst_max, burst)
                b = self._ws_buffer()
                if b > self.ws_buffer_max_bytes:
                    self.ws_buffer_max_bytes = b
                ahead = t0 + n * self.chunk_s - self.clock.now()
                if ahead > 0:
                    if self.pace_with_clock:   # (offline: the call clock may run faster than the wall)
                        await self.clock.sleep(ahead)
                    else:
                        await asyncio.sleep(ahead)
                else:
                    await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 (the socket closed at the end of the call)
            if self._done is not None and not self._done.done():
                self._done.set_exception(ConnectionError(f"mic stopped: {e}"))

    def wire_of(self, text: str, after: float) -> Optional[dict]:
        """The wire times of the line ``text`` queued at or after call time ``after`` (None when it never went out)."""
        for ln in reversed(self.lines):
            if ln["text"] == text and ln["t_queued"] >= after - 1e-3:
                return ln
        return None

    def record(self, end_t: Optional[float] = None) -> dict:
        """The stream's measurements, written as ``mic.json``."""
        # (the span the stream ran: from its first chunk to its last plus that chunk's length; a lag is measured only
        #  while it ran, after each send, never after it was closed)
        last = self.t_last_send if self.t_last_send is not None else end_t
        span = max(0.0, float(last or 0.0) + self.chunk_s - float(self.t_open or 0.0)) if self.t_open is not None else 0.0
        return {"what": "the user's microphone stream to the assistant, measured chunk by chunk (src/call/micstream.py)",
                "chunk_s": self.chunk_s, "opened_t": None if self.t_open is None else round(self.t_open, 3),
                "span_s": round(span, 3), "sent_s": round(self.sent_s, 3), "chunks": self.chunks,
                "sent_over_span": round(self.sent_s / span, 4) if span > 0 else None,
                "lag_max_s": round(self.lag_max_s, 3), "lag_max_t": None if self.lag_max_t is None else round(self.lag_max_t, 3),
                "lag_episodes": self.episodes, "burst_max_chunks": self.burst_max,
                "ws_buffer_max_bytes": self.ws_buffer_max_bytes, "void_lag_s": VOID_LAG_S,
                "lines": self.lines, "tts_model_id": self.model_id}

    def write(self, out: Path, end_t: Optional[float] = None) -> dict:
        rec = self.record(end_t)
        (Path(out) / "mic.json").write_text(json.dumps(rec, indent=1) + "\n")
        return rec


def fix_track_model(audio_dir: Path, model_id: str) -> None:
    """``voice_track.json`` names the harness's stock TTS model whatever the speaker used (``VoiceTrack.write`` writes
 its module constant): the model the walker really spoke with is written over it."""
    p = Path(audio_dir) / "voice_track.json"
    try:
        doc = json.loads(p.read_text())
    except (OSError, ValueError):
        return
    tts = doc.get("tts") if isinstance(doc.get("tts"), dict) else None
    if tts is not None and tts.get("model_id") != model_id:
        tts["model_id"] = model_id
        p.write_text(json.dumps(doc, indent=1) + "\n")
