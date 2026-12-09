# streaming TTS for the simulated user (ElevenLabs stream-with-timestamps): audio chunks readable while the line is still being synthesized
"""Streaming synthesis of one user line.

``TTSStream`` runs one synthesis on a worker thread and exposes what has arrived so far, so the user's tick loop can
enqueue audio before the whole line is rendered (the wait that used to be ``tts_s``, 0.8 to 4.2 s, shrinks to the
time to first audio). ``PCMChunkFeed`` cuts the arriving audio into the user's fixed tick chunks.

The source is any callable returning an iterator of dicts ``{"audio": bytes, "chars": str, "starts_ms": [..],
"ends_ms": [..]}`` (alignment keys optional). ``elevenlabs_chunks`` adapts the ElevenLabs SDK's
``text_to_speech.stream_with_timestamps`` to that shape; tests pass a fake source, so nothing here needs a network.

Edges:
- ``cancel``: the consumer was interrupted or cut off; the worker stops at the next chunk, closes the source and
 drops what arrives later. No fallback after a cancel.
- an error before any audio was handed to the consumer: one fallback call (the non-streaming synthesis of the same
 line) replaces the stream; ``fallback`` records why. After audio was handed out the played prefix cannot be taken
 back, so the stream ends with ``error`` set and ``truncated`` true, and no fallback runs.
- ``billed_chars``: the characters the provider bills for this line (the text once, twice after a fallback).
"""

from __future__ import annotations

import base64
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, Optional

SAMPLE_RATE = 16000

__all__ = ["TTSStream", "PCMChunkFeed", "elevenlabs_chunks", "StreamCancelled"]


class StreamCancelled(RuntimeError):
    """``result`` of a stream that was cancelled."""


class TTSStream:
    def __init__(
        self,
        source: Callable[[], Iterator[dict]],
        text: str,
        *,
        model_id: str = "",
        voice_id: Optional[str] = None,
        seed: Optional[int] = None,
        fallback: Optional[Callable[[], Any]] = None,
        with_timestamps: bool = True,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.text = text
        self.model_id, self.voice_id, self.seed = model_id, voice_id, seed
        self._source, self._fallback, self._with_ts, self._clock = source, fallback, with_timestamps, clock
        self._cv = threading.Condition()
        self._buf = bytearray()
        self._read = 0
        self._chars: list[str] = []
        self._starts: list[float] = []
        self._ends: list[float] = []
        self._done = False
        self._cancelled = False
        self.error: Optional[str] = None
        self.fallback: Optional[str] = None  # why the non-streaming call replaced the stream, else None
        self.truncated = False
        self.first_audio_ms: Optional[float] = None
        self.total_ms: Optional[float] = None
        self.n_chunks = 0
        self._fallback_audio: Any = None
        self._t0 = self._clock()
        self._thread = threading.Thread(target=self._run, name="tts-stream", daemon=True)
        self._thread.start()

    # ---- worker
    def _push(self, ev: dict) -> bool:
        pcm = ev.get("audio") or b""
        with self._cv:
            if self._cancelled:
                return False
            if pcm:
                if self.first_audio_ms is None:
                    self.first_audio_ms = (self._clock() - self._t0) * 1000.0
                self._buf.extend(pcm)  # chunks may split a sample; the feed cuts on even sizes
                self.n_chunks += 1
            if self._with_ts and ev.get("chars"):
                self._chars.append(ev["chars"] if isinstance(ev["chars"], str) else "".join(ev["chars"]))
                self._starts.extend(float(x) for x in ev.get("starts_ms", ()))
                self._ends.extend(float(x) for x in ev.get("ends_ms", ()))
            self._cv.notify_all()
        return True

    def _run(self) -> None:
        it = None
        try:
            it = iter(self._source())
            for ev in it:
                if not self._push(ev):
                    break
        except Exception as e:  # noqa: BLE001 - any provider failure takes the fallback path
            self._on_error(f"{type(e).__name__}: {e}")
        finally:
            close = getattr(it, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass
            with self._cv:
                if self.total_ms is None:
                    self.total_ms = (self._clock() - self._t0) * 1000.0
                if self.error is None and not self._cancelled and not self._buf:
                    self.error = "stream ended with no audio"
                    self.truncated = False
                self._done = True
                self._cv.notify_all()

    def _on_error(self, why: str) -> None:
        with self._cv:
            if self._cancelled:
                return
            handed_out = self._read > 0
        if not handed_out and self._fallback is not None:
            try:
                audio = self._fallback()
            except Exception as e2:  # noqa: BLE001
                with self._cv:
                    self.error = f"{why}; fallback failed: {type(e2).__name__}: {e2}"
                return
            with self._cv:
                if self._cancelled:
                    return
                self._buf = bytearray(audio.pcm16k)
                self._chars = [audio.text]
                self._starts = [float(x) for x in audio.char_start_ms]
                self._ends = [float(x) for x in audio.char_end_ms]
                self._fallback_audio = audio
                self.fallback = why
                self.first_audio_ms = (self._clock() - self._t0) * 1000.0
                self.n_chunks = 1
                self._cv.notify_all()
            return
        with self._cv:
            self.error = why
            self.truncated = handed_out

    # ---- consumer
    @property
    def done(self) -> bool:
        return self._done

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def billed_chars(self) -> int:
        return len(self.text) * (2 if self.fallback else 1)

    def buffered_bytes(self) -> int:
        with self._cv:
            return len(self._buf) - self._read

    def read(self) -> bytes:
        """The audio that arrived since the last call; never blocks."""
        with self._cv:
            out = bytes(self._buf[self._read:])
            self._read = len(self._buf)
            return out

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Block until the stream is done; True when it is."""
        with self._cv:
            return self._cv.wait_for(lambda: self._done, timeout)

    def wait_first_audio(self, timeout: Optional[float] = None) -> bool:
        with self._cv:
            return self._cv.wait_for(lambda: self._buf or self._done, timeout) and bool(self._buf)

    def cancel(self) -> None:
        """Interrupted or cut off: stop at the next chunk and drop what arrives later."""
        with self._cv:
            self._cancelled = True
            self._cv.notify_all()

    def alignment(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        """Character times so far, empty when the streamed characters are not the line's text (same rule as the
 non-streaming consumer: one pair per character or none)."""
        with self._cv:
            if "".join(self._chars) != self.text or len(self._starts) != len(self.text) or len(self._ends) != len(self.text):
                return (), ()
            return tuple(self._starts), tuple(self._ends)

    def partial_alignment(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        """Character start and end times of the prefix of the text that has arrived so far (empty when the arrived
 characters are not a prefix of the text)."""
        with self._cv:
            got = "".join(self._chars)
            if not self.text.startswith(got) or len(self._starts) != len(got) or len(self._ends) != len(got):
                return (), ()
            return tuple(self._starts), tuple(self._ends)

    def result(self, timeout: Optional[float] = None) -> Any:
        """Wait for the end and return the whole line as ``TTSAudio`` (what ``synthesize`` returns)."""
        from tau2.desktop.tts import StockPrerenderError, TTSAudio

        if not self.wait(timeout):
            raise TimeoutError("TTS stream did not finish")
        if self._cancelled:
            raise StreamCancelled(self.text)
        if self.error is not None and not self._buf:
            raise StockPrerenderError(f"TTS stream failed: {self.error}")
        starts, ends = self.alignment()
        return TTSAudio(
            self.text, bytes(self._buf), SAMPLE_RATE, starts, ends,
            self.first_audio_ms if self.first_audio_ms is not None else (self.total_ms or 0.0),
            self.total_ms or 0.0, self.model_id, self.voice_id, self.seed,
            streamed=True, fallback=self.fallback,
        )


class PCMChunkFeed:
    """Cuts a ``TTSStream`` into the user's tick chunks (``chunk_samples`` PCM16 samples each).

 ``poll`` returns the full chunks ready now; once the stream is done the last partial chunk is zero padded.
 ``preroll_ms`` holds the first chunk back until that much audio is buffered (or the stream is done), the guard
 against running dry mid-line when synthesis is slower than real time; 0 releases at the first audio.
 ``underruns`` counts polls after release where the stream was not done and nothing was ready.
 """

    def __init__(self, stream: TTSStream, chunk_samples: int, *, preroll_ms: float = 0.0) -> None:
        self.stream = stream
        self.chunk_bytes = int(chunk_samples) * 2
        self.preroll_bytes = int(SAMPLE_RATE * preroll_ms / 1000.0) * 2
        self._pending = bytearray()
        self._released = False
        self._flushed = False
        self.chunks_out = 0
        self.underruns = 0

    @property
    def finished(self) -> bool:
        """Every chunk was handed out (or the stream was cancelled)."""
        return self._flushed or (self.stream.cancelled and not self._pending)

    def poll(self) -> list[bytes]:
        if self.stream.cancelled:
            self._pending.clear()
            return []
        done_before = self.stream.done  # read before draining: audio that lands after this stays for the next poll
        self._pending.extend(self.stream.read())
        if not self._released:
            if len(self._pending) < max(self.preroll_bytes, 1) and not done_before:
                return []
            if not self._pending and done_before:
                self._flushed = True
                return []
            self._released = True
        out = []
        while len(self._pending) >= self.chunk_bytes:
            out.append(bytes(self._pending[: self.chunk_bytes]))
            del self._pending[: self.chunk_bytes]
        if done_before and self._pending and not self.stream.buffered_bytes():
            out.append(bytes(self._pending) + b"\x00" * (self.chunk_bytes - len(self._pending)))
            self._pending.clear()
        if done_before and not self._pending and not self.stream.buffered_bytes():
            self._flushed = True
        if not out and not done_before:
            self.underruns += 1
        self.chunks_out += len(out)
        return out


def elevenlabs_chunks(client: Any, text: str, config: Any, *, output_format: str, apply_text_normalization: str) -> Callable[[], Iterator[dict]]:
    """A ``TTSStream`` source over ``text_to_speech.stream_with_timestamps`` (pcm_16000)."""

    def source() -> Iterator[dict]:
        from elevenlabs.types import VoiceSettings as ElevenLabsVoiceSettings

        vs = config.voice_settings
        if isinstance(vs, dict) or (vs is not None and hasattr(vs, "keys") and not hasattr(vs, "stability")):
            vs = ElevenLabsVoiceSettings(**vs)
        for item in client.text_to_speech.stream_with_timestamps(
            config.voice_id,
            text=text,
            model_id=config.model_id,
            output_format=output_format,
            voice_settings=vs,
            seed=config.seed,
            apply_text_normalization=apply_text_normalization,
        ):
            al = getattr(item, "alignment", None)
            yield {
                "audio": base64.b64decode(item.audio_base_64) if getattr(item, "audio_base_64", None) else b"",
                "chars": "".join(al.characters) if al else "",
                "starts_ms": [float(s) * 1000.0 for s in al.character_start_times_seconds] if al else [],
                "ends_ms": [float(s) * 1000.0 for s in al.character_end_times_seconds] if al else [],
            }

    return source
