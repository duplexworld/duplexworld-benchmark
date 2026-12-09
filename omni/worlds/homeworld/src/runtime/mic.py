# microphone: the user's open mic with a room sound mixed in (cue A2 room_noise), and the room track for the record
"""``task_mic_class(base)`` is the call's spoken user (``transports.spoken_user_class``) with a second source: a sound
of the room (a TV next door, a doorbell, a knock) mixed into the same 16 kHz stream at a gain set when it starts,
never waited for, as PianoWorld's ``PianoMic`` does (its noise and voice-level parts copied). The user's
voice level as sent (its loud 50 ms chunks) is measured so a sound can sit a stated number of dB under it. Every
chunk that carried the sound is logged with its send time, so the record keeps ``audio/room_16k.wav`` on the call
clock. Only calls use it; older calls keep the plain spoken user.

a third source, the smart speaker's music: ``set_music(samples)`` loops a track (at its final
gain) into the same stream from the next chunk until ``set_music(None)``; its chunks are logged with the room's sounds,
so ``audio/room_16k.wav`` holds the music as the assistant heard it.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

import numpy as np

VOICE_ACTIVE_RMS = 300.0  # a 100 ms chunk of the user's voice louder than this counts toward its level


def task_mic_class(base: type) -> type:
    from tau2.user.spoken_lines import USER_RATE

    class RoomMic(base):
        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            self._noise = np.zeros(0, np.float32)
            self._music: Optional[np.ndarray] = None  # the speaker's track (looped), at its final gain
            self._music_pos = 0
            self.noise_rows: list = []
            self._voice_sq, self._voice_n = 0.0, 0

        async def _mic_loop(self) -> None:
            step = int(USER_RATE * self.chunk_s) * 2
            silence = b"\x00" * step
            t0, n = self.clock.now(), 0
            try:
                while True:
                    chunk = bytes(self._pending[:step])
                    del self._pending[:step]
                    last = bool(chunk) and not self._pending
                    if chunk:
                        v = np.frombuffer(chunk, "<i2").astype(np.float32)
                        rms = float(np.sqrt(np.mean(v ** 2))) if len(v) else 0.0
                        if rms > VOICE_ACTIVE_RMS:
                            self._voice_sq += rms * rms
                            self._voice_n += 1
                    noise = self._noise[: step // 2]
                    self._noise = self._noise[step // 2:]
                    if self._music is not None and len(self._music):  # the speaker's music under everything
                        need, parts = step // 2, []
                        while need > 0:
                            part = self._music[self._music_pos: self._music_pos + need]
                            parts.append(part)
                            need -= len(part)
                            self._music_pos = (self._music_pos + len(part)) % len(self._music)
                        mus = np.concatenate(parts)
                        mus[: len(noise)] += noise
                        noise = mus
                    if len(noise):
                        out = np.frombuffer(chunk + silence[len(chunk):], "<i2").astype(np.float32)
                        out[: len(noise)] += noise
                        payload = np.clip(out, -32768, 32767).astype("<i2").tobytes()
                    else:
                        payload = chunk + silence[len(chunk):]
                    t_send = await self.wire.send_audio(payload)
                    if len(noise):
                        t_send = t_send if isinstance(t_send, (int, float)) else self.clock.now()
                        self.noise_rows.append({"t": t_send, "pcm": np.clip(noise, -32768, 32767).astype("<i2").tobytes()})
                    if last and self._done is not None and not self._done.done():
                        self.speaking = False
                        self._done.set_result(self.clock.now())
                    n += 1
                    ahead = t0 + n * self.chunk_s - self.clock.now()
                    if ahead > 0:
                        if self.pace_with_clock:
                            await self.clock.sleep(ahead)
                        else:
                            await asyncio.sleep(ahead)
                    elif ahead < -1.0:
                        t0, n = self.clock.now(), 0
            except asyncio.CancelledError:
                raise
            except Exception as e:  # socket closed at the end of the call
                if self._done is not None and not self._done.done():
                    self._done.set_exception(ConnectionError(f"mic stopped: {e}"))

        def set_music(self, pcm: Optional[np.ndarray]) -> None:
            """loop ``pcm`` (float samples at their final gain, 16 kHz) into the stream from the next chunk; None
 stops it. Never waits."""
            self._music = None if pcm is None else np.asarray(pcm, np.float32)
            self._music_pos = 0
            if self._music is not None:
                self.start_mic()

        def voice_dbfs(self) -> Optional[float]:
            """The user's voice as sent so far, RMS over its loud chunks, dB re full scale; None before any line."""
            if not self._voice_n:
                return None
            return float(20 * np.log10(np.sqrt(self._voice_sq / self._voice_n) / 32768.0))

        def add_noise(self, pcm: np.ndarray) -> float:
            """Mix a room sound (float samples at their final gain, 16 kHz) in from the next chunk on; returns its length
 in seconds. Never waits."""
            a = np.asarray(pcm, np.float32)
            n = max(len(self._noise), len(a))
            out = np.zeros(n, np.float32)
            out[: len(self._noise)] += self._noise
            out[: len(a)] += a
            self._noise = out
            self.start_mic()
            return len(a) / USER_RATE

        def room_wav(self, path: Any, total_s: float) -> bool:
            """The room's sounds as sent, on the call clock (audio/room_16k.wav); False when there were none."""
            from tau2.user.spoken_lines import _write_wav

            if not self.noise_rows:
                return False
            n = int((total_s + 0.5) * USER_RATE)
            buf = np.zeros(n, np.float32)
            for r in self.noise_rows:
                a = np.frombuffer(r["pcm"], "<i2").astype(np.float32)
                i = int(r["t"] * USER_RATE)
                if 0 <= i < n:
                    buf[i: i + len(a)] += a[: n - i]
            _write_wav(path, buf, USER_RATE)
            return True

    RoomMic.__name__ = f"RoomMic({base.__name__})"
    return RoomMic
