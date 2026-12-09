# voice mode for the text worlds (a text world, HomeWorld): speak user lines into Gemini Live, keep both voices
"""Voice mode for the text plus vision worlds.

In text mode a user line reaches Gemini Live as a ``clientContent`` turn. In voice mode the same line is
synthesized with ElevenLabs (``eleven_flash_v2_5`` at ``pcm_16000``, the CalcWorld stock settings) and streamed
as ``realtimeInput.audio`` at real-time pace, then trailing silence and ``audioStreamEnd`` so the server's
voice activity detection closes the turn. Gemini already answers in AUDIO; ``VoiceTrack`` keeps that audio with
its arrival times, laid out as a speaker would play it (an ``interrupted`` drops what was still queued).

The simulated user (Luna) still reads the agent's transcript, not its audio: only the agent's input is spoken.

Billed: ElevenLabs at about 0.05 USD per 1000 characters (web estimate, ``calcworld/config/calc_pilot.yaml``),
logged once per line through ``spend_cb``.
"""
from __future__ import annotations

import asyncio
import time
import json
import os
import re
import wave
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

USER_RATE = 16000
AGENT_RATE = 24000
MODEL_ID = "eleven_flash_v2_5"
VOICE_SETTINGS = {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": False, "speed": 1.0}
TTS_USD_PER_1K_CHARS = 0.05
# the ElevenLabs models a world may pick (SpokenUser model_id) and their USD per 1,000 characters
# (ComputerUseWorld's full runs: eleven_v4_turbo at 0.04, run_full.sh; harness/duplex_user/voice/bench_tts.py)
TTS_MODELS_USD_PER_1K = {"eleven_flash_v2_5": 0.05, "eleven_v4_turbo": 0.04}
# (NYC World's paid pilot, owner-approved harness fix): the ElevenLabs account allows 3 requests at
# once; a 4th returns 429 concurrent_limit_exceeded and ended a call. Every SpokenUser request now holds one of
# TTS_SLOTS (2, one spare for anything else on the account), runs on the TTS pool (not the default thread pool, where a
# slow job elsewhere could hold it up), and a busy reply is retried after a short wait.
import threading as _threading
from concurrent.futures import ThreadPoolExecutor as _ThreadPoolExecutor

TTS_SLOTS = _threading.BoundedSemaphore(2)
MIC_RESET_S = 5.0  # the mic loop catches up below this lag, and only restarts its pace above it
TTS_RETRY_WAITS_S = (0.4, 0.8, 1.6, 2.0, 2.0, 2.0)
_TTS_POOL = _ThreadPoolExecutor(3, thread_name_prefix="tau2-tts")


def _tts_busy(err: BaseException) -> bool:
    s = str(err)
    return "429" in s or "concurrent_limit_exceeded" in s or "too_many_concurrent_requests" in s or "rate_limit" in s

_MATH_SPAN = re.compile(r"[\w()^²³]+(?:\s*[-+=−]\s*[\w()^²³]+)+|\w+\s*(?:\^\s*\d|[²³])")
_CONTROL_TOKEN = re.compile(r"\s*###(?:STOP|TRANSFER|OUT-OF-SCOPE)###.*$", re.S)


def _say_math(span: str) -> str:
    if not re.search(r"[\^+=²³]", span):
        return span  # a hyphenated word, not an expression
    s = re.sub(r"\(([^()]*)\)\s*(?:\^\s*2|²)", r"\1, all squared,", span)
    s = re.sub(r"\s*(?:\^\s*2|²)", " squared", s)
    s = re.sub(r"\s*(?:\^\s*3|³)", " cubed", s)
    s = re.sub(r"\b(\d+)([a-z]{1,3})\b", lambda m: m.group(1) + " " + " ".join(m.group(2)), s)
    s = re.sub(r"\s*\+\s*", " plus ", s)
    s = re.sub(r"\s*=\s*", " equals ", s)
    s = re.sub(r"\s*[-−]\s*", " minus ", s)
    return s.replace("(", "").replace(")", "")


# v2.4: the maths letters a, b, c as capitals for TTS, so the user model never writes capitals itself
# (a text world review fix 2). "b" and "c" alone are always letters; "a" is a letter only next to another
# letter ("a, b and c", "two a b"), before a maths word ("a squared", "a plus"), or after one with no noun following
# ("side a", "plus a."), so "a triangle", "a square" and "half a minute" keep the article.
_LONE_LETTER = re.compile(r"(?<![\w'\u2019^-])([abc])(?![\w'\u2019^-])")
_MATH_AFTER_A = {"squared", "cubed", "plus", "minus", "equals", "times", "over", "is", "was", "and", "or", "divided"}
_MATH_BEFORE_A = {"plus", "minus", "equals", "times", "over", "side", "sides", "leg", "legs", "letter", "letters", "by",
                  "two", "three", "four", "half"}
_NEXT_LETTER = re.compile(r"^\s*,?\s*(?:(?:and|or)\s+)?[abcABC](?![\w'\u2019])")
_PREV_LETTER = re.compile(r"(?:^|[^\w'\u2019])[abcABC]\s*,?\s*(?:(?:and|or)\s+)?$")


def math_letter_caps(text: str) -> str:
    """Capitalise a, b and c where they are maths letters, leave the article "a" alone."""

    def fix(m: re.Match) -> str:
        ch = m.group(1)
        if ch in "bc":
            return ch.upper()
        before, after = text[: m.start()], text[m.end():]
        if _NEXT_LETTER.match(after) or _PREV_LETTER.search(before):
            return "A"
        nxt = re.match(r"^\s*([A-Za-z]+|\d)", after)
        prv = re.search(r"([A-Za-z]+|\d)\s*$", before)
        nxt_w = nxt.group(1).lower() if nxt else ""
        prv_w = prv.group(1).lower() if prv else ""
        if nxt_w in _MATH_AFTER_A:
            return "A"
        noun_follows = bool(nxt) and nxt_w.isalpha() and len(nxt_w) > 1
        if (prv_w in _MATH_BEFORE_A or prv_w.isdigit()) and not noun_follows:
            return "A"
        return ch

    return _LONE_LETTER.sub(fix, text)


def speakable(text: str, math_caps: bool = False) -> str:
    """The line as it should be read aloud: math said in words, and no dashes (ElevenLabs reads a dash as a pause).

 ``math_caps`` (a text world, default off): single letters a, b, c inside maths are said as capitals
 ("two A B", "A squared"), since ElevenLabs reads a lone "a" as "uh" (a text world sample review item 17)."""
    s = _CONTROL_TOKEN.sub("", text)
    s = re.sub(r"\s*(?:[—–]|--)\s*", ", ", s)
    s = _MATH_SPAN.sub(lambda m: _say_math(m.group(0)), s)
    s = re.sub(r"\b(\d+)([abcxyz]{1,3})\b", lambda m: m.group(1) + " " + " ".join(m.group(2)), s)  # 2ab: two a b
    if math_caps:
        s = math_letter_caps(s)
    s = s.replace("°", " degrees")
    s = re.sub(r",\s*([,.?!])", r"\1", s)
    return re.sub(r"\s+", " ", s).replace(" ,", ",").strip()


def _resample(a: np.ndarray, src: int, dst: int) -> np.ndarray:
    from scipy.signal import resample_poly

    g = np.gcd(src, dst)
    return resample_poly(a.astype(np.float32), dst // g, src // g)


def _write_wav(path: Path, pcm16: np.ndarray, rate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.clip(pcm16, -32768, 32767).astype("<i2").tobytes())


class VoiceTrack:
    """Both voices on the episode clock: user lines as sent (16 kHz), agent audio as it arrived (24 kHz)."""

    def __init__(self) -> None:
        self.user: list[dict] = []
        self.agent: list[tuple[float, bytes]] = []
        self.cuts: list[float] = []

    def add_agent(self, t: float, pcm24k: bytes) -> None:
        self.agent.append((t, pcm24k))

    def add_cut(self, t: float) -> None:
        self.cuts.append(t)

    def agent_spans(self) -> list[tuple[float, np.ndarray]]:
        """Agent chunks placed back to back from their arrival; an ``interrupted`` at t drops what would play after t."""
        evs = sorted([(t, 0, p) for t, p in self.agent] + [(t, 1, None) for t in self.cuts], key=lambda e: (e[0], e[1]))
        placed: list[tuple[float, np.ndarray]] = []
        cursor = float("-inf")
        for t, kind, pcm in evs:
            if kind == 1:
                kept = []
                for s, a in placed:
                    if s >= t:
                        continue
                    if s + len(a) / AGENT_RATE > t:
                        a = a[: int((t - s) * AGENT_RATE)]
                    kept.append((s, a))
                placed, cursor = kept, min(cursor, t)
                continue
            a = np.frombuffer(pcm, "<i2").astype(np.float32)
            s = max(t, cursor)
            placed.append((s, a))
            cursor = s + len(a) / AGENT_RATE
        return placed

    def write(self, out_dir: Path | str) -> dict:
        """``user.wav``, ``agent.wav`` and ``conversation.wav`` (both voices, levelled, mono 24 kHz), all starting at
 clock 0, plus ``voice_track.json`` with every span. Returns the json."""
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        spans = self.agent_spans()
        ends = [u["t"] + u["dur_s"] for u in self.user] + [s + len(a) / AGENT_RATE for s, a in spans]
        dur = (max(ends) if ends else 0.0) + 0.5
        n = int(dur * AGENT_RATE)
        user = np.zeros(n, np.float32)
        agent = np.zeros(n, np.float32)
        for u in self.user:
            a = _resample(np.frombuffer(u["pcm"], "<i2"), USER_RATE, AGENT_RATE)
            i = int(u["t"] * AGENT_RATE)
            user[i: i + len(a)] += a[: max(0, n - i)]
        for s, a in spans:
            i = max(0, int(s * AGENT_RATE))
            agent[i: i + len(a)] += a[: max(0, n - i)]

        def level(x: np.ndarray) -> np.ndarray:  # same loudness on voiced samples, about -20 dBFS
            v = np.abs(x) > 300
            rms = float(np.sqrt(np.mean(x[v] ** 2))) if v.any() else 0.0
            return x * (3277.0 / rms) if rms > 0 else x

        mix = level(user) + level(agent)
        peak = float(np.max(np.abs(mix))) if n else 0.0
        if peak > 32000:
            mix *= 32000 / peak
        _write_wav(out / "user.wav", user, AGENT_RATE)
        _write_wav(out / "agent.wav", agent, AGENT_RATE)
        _write_wav(out / "conversation.wav", mix, AGENT_RATE)
        meta = {
            "origin": "episode clock 0", "rate_hz": AGENT_RATE, "duration_s": round(dur, 3),
            "tts": {"provider": "elevenlabs", "model_id": getattr(self, "model_id", None) or MODEL_ID,  # the model used
                    "voice_settings": VOICE_SETTINGS, "output_format": "pcm_16000"},
            "user_lines": [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in u.items() if k != "pcm"} for u in self.user],
            "agent_spans": [[round(s, 3), round(len(a) / AGENT_RATE, 3)] for s, a in spans],
            "interrupted_at": [round(t, 3) for t in self.cuts],
            "agent_playback": "chunks placed back to back from arrival; an interrupted flag drops queued audio after it",
        }
        (out / "voice_track.json").write_text(json.dumps(meta, indent=1))
        return meta


class SpokenUser:
    """An open microphone into the Live session. From the first line on, 100 ms of PCM goes out every 100 ms: the
 line's ElevenLabs audio while it lasts, silence otherwise (as the CalcWorld adapter streams). Live a
 line followed by 1 s of silence and ``audioStreamEnd`` got ACTIVITY_START but never an end of turn."""

    def __init__(self, wire: Any, clock: Any, track: VoiceTrack, *, voice_id: str,
                 spend_cb: Optional[Callable[[str, float], None]] = None, chunk_s: float = 0.1,
                 synth: Optional[Callable[[str], bytes]] = None, pace_with_clock: bool = False,
                 model_id: Optional[str] = None) -> None:
        if not voice_id:
            raise ValueError("voice mode needs an ElevenLabs voice_id")
        if synth is None:  # voice policy: a line reaching ElevenLabs speaks a user persona voice only
            from tau2.user.voices import assert_user_voice

            assert_user_voice(voice_id)
        # the voice model, a world setting (default the CalcWorld stock eleven_flash_v2_5, unchanged)
        self.model_id = model_id or MODEL_ID
        if self.model_id not in TTS_MODELS_USD_PER_1K:
            raise ValueError(f"unknown ElevenLabs model {self.model_id!r}; known: {sorted(TTS_MODELS_USD_PER_1K)}")
        self.usd_per_1k_chars = TTS_MODELS_USD_PER_1K[self.model_id]
        self.wire, self.clock, self.track = wire, clock, track
        track.model_id = self.model_id  # voice_track.json names the model actually used
        self.voice_id, self.spend_cb, self.chunk_s = voice_id, spend_cb, chunk_s
        # a text world offline fake: a local synth (tone or silence, never billed) replaces ElevenLabs, and
        # the mic paces on the episode clock (a sped-up clock in the fake); both off by default
        self._custom_synth = synth
        self.pace_with_clock = pace_with_clock
        self.speaking = False  # True while a line's voiced audio is still queued
        self.math_caps = False  # a text world: speakable(math_caps=True)
        self._client: Any = None
        self._pending = bytearray()
        self._done: Optional[asyncio.Future] = None
        self._mic: Optional[asyncio.Task] = None
        self._row: Optional[dict] = None  # the track row of the line being spoken (for cut)

    def _synth(self, text: str) -> bytes:
        if self._custom_synth is not None:  # offline fake synth
            pcm = bytes(self._custom_synth(text))
            return pcm[: len(pcm) - len(pcm) % 2]
        if self._client is None:
            from elevenlabs import ElevenLabs

            key = os.getenv("ELEVENLABS_API_KEY")
            if not key:
                raise RuntimeError("ELEVENLABS_API_KEY is not set")
            self._client = ElevenLabs(api_key=key, timeout=20.0)
        from elevenlabs.types import VoiceSettings

        for i, wait in enumerate((0.0,) + TTS_RETRY_WAITS_S):  # within the account's limit, retried while busy
            if wait:
                time.sleep(wait)
            with TTS_SLOTS:
                try:
                    audio = self._client.text_to_speech.convert(self.voice_id, text=text, model_id=self.model_id, output_format="pcm_16000",
                                                                 voice_settings=VoiceSettings(**VOICE_SETTINGS), apply_text_normalization="auto")
                    pcm = audio if isinstance(audio, (bytes, bytearray)) else b"".join(audio)
                    break
                except Exception as err:  # noqa: BLE001 (only a busy reply is retried)
                    if not _tts_busy(err) or i == len(TTS_RETRY_WAITS_S):
                        raise
                    self.tts_busy_retries = getattr(self, "tts_busy_retries", 0) + 1
        return bytes(pcm[: len(pcm) - len(pcm) % 2])

    async def _mic_loop(self) -> None:
        step = int(USER_RATE * self.chunk_s) * 2
        silence = b"\x00" * step
        t0, n = self.clock.now(), 0
        try:
            while True:
                chunk = bytes(self._pending[:step])
                del self._pending[:step]
                last = bool(chunk) and not self._pending
                await self.wire.send_audio(chunk + silence[len(chunk):])
                if last and self._done is not None and not self._done.done():
                    self.speaking = False
                    self._done.set_result(self.clock.now())
                n += 1
                ahead = t0 + n * self.chunk_s - self.clock.now()
                if ahead > 0:
                    if self.pace_with_clock:  # offline fake: the episode clock may run faster than the wall
                        await self.clock.sleep(ahead)
                    else:
                        await asyncio.sleep(ahead)
                elif ahead < -MIC_RESET_S:  # a pathological stall: restart the pace, counted
                    self.mic_resets = getattr(self, "mic_resets", 0) + 1
                    self.mic_lag_max_s = max(getattr(self, "mic_lag_max_s", 0.0), -ahead)
                    t0, n = self.clock.now(), 0
                elif ahead < 0:  # behind: send the missed beats at once (no sleep), so the model's
                    # audio timeline stays on the wall clock (it used to restart past 1 s behind, which threw the missed time
                    # away and let the model's VAD drift; NYC World's paid pilot, owner-approved harness fix)
                    self.mic_lag_max_s = max(getattr(self, "mic_lag_max_s", 0.0), -ahead)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # socket closed at the end of the episode
            if self._done is not None and not self._done.done():
                self._done.set_exception(ConnectionError(f"mic stopped: {e}"))

    def start_mic(self) -> None:
        """Open the mic now (silence until the first line), so the stream runs for the whole call."""
        if self._mic is None or self._mic.done():
            self._mic = asyncio.get_running_loop().create_task(self._mic_loop())

    async def prepare(self, text: str) -> bytes:
        """Synthesize ``text`` now (worker thread, billed once), to pass to ``say(pcm=...)`` later: a text world
 v2 synthesizes Leo's next line while the tutor's audio is still playing (shorter turn gaps)."""
        spoken = speakable(text, self.math_caps)
        if not spoken:
            return b""
        pcm = await asyncio.get_running_loop().run_in_executor(_TTS_POOL, self._synth, spoken)  # the TTS pool
        if self.spend_cb is not None and self._custom_synth is None:
            self.spend_cb(f"elevenlabs tts {len(spoken)} chars", len(spoken) / 1000.0 * getattr(self, "usd_per_1k_chars", TTS_USD_PER_1K_CHARS))
        return pcm

    async def say(self, text: str, before_audio: Optional[Callable[[float], Any]] = None,
                  on_start: Optional[Callable[[dict], None]] = None, pcm: Optional[bytes] = None,
                  kind: Optional[str] = None) -> Optional[float]:
        """Speak ``text`` through the open mic; returns the clock time its last voiced chunk was sent.

 a text world, all optional: ``pcm`` from ``prepare(text)`` skips synthesis; ``before_audio(dur_s)``
 is awaited right before the first voiced chunk (the board image and read-out pushes go there); if it returns
 False the line is not spoken and ``say`` returns None. ``on_start(row)`` gets the track row as audio starts.
 ``kind`` (for example "line", "backchannel", "interruption") is kept on the track row when given."""
        spoken = speakable(text, self.math_caps)
        if not spoken:
            t_start = self.clock.now()
            row = {"t": t_start, "dur_s": 0.0, "text": text, "spoken": "", "chars": 0, "pcm": b""}
            if kind is not None:
                row["kind"] = kind
            self.track.user.append(row)
            if on_start is not None:
                on_start(row)
            return t_start
        if pcm is None:
            pcm = await self.prepare(text)
        dur = len(pcm) / 2 / USER_RATE
        if before_audio is not None:
            go = before_audio(dur)
            if asyncio.iscoroutine(go):
                go = await go
            if go is False:
                return None
        loop = asyncio.get_running_loop()
        if self._mic is None or self._mic.done():
            self._mic = loop.create_task(self._mic_loop())
        self._done = loop.create_future()
        t_start = self.clock.now()
        row = {"t": t_start, "dur_s": dur, "text": text, "spoken": spoken, "chars": len(spoken), "pcm": pcm}
        if kind is not None:
            row["kind"] = kind
        self._row = row
        if on_start is not None:
            on_start(row)
        self.speaking = True
        self._pending.extend(pcm)
        timeout = dur + 5.0
        if self.pace_with_clock and getattr(self.clock, "scale", 1.0) > 0:  # fake: wall timeout of a fast clock
            timeout = dur / float(getattr(self.clock, "scale", 1.0)) + 5.0
        t_end = await asyncio.wait_for(self._done, timeout)
        self.track.user.append(row)
        return t_end

    def cut(self) -> Optional[float]:
        """Stop the line being spoken now (the user is talked over): the audio still queued is dropped, the
 track row keeps only what was sent (``cut: True``), and ``say`` returns at once. None when nothing is spoken."""
        done = self._done
        if not self.speaking or done is None or done.done():
            return None
        unsent = len(self._pending)
        self._pending.clear()
        row = self._row
        if row is not None:
            sent = max(0, len(row["pcm"]) - unsent)
            sent -= sent % 2
            row["pcm"], row["dur_s"], row["cut"] = row["pcm"][:sent], sent / 2 / USER_RATE, True
        self.speaking = False
        t = self.clock.now()
        done.set_result(t)
        return t

    async def close(self) -> None:
        if self._mic is not None:
            self._mic.cancel()


def mux_voice(run_dir: Path | str, mp4: Path, origin_s: float, dur_s: float, ff: str) -> Optional[dict]:
    """Demo helper: put ``<run_dir>/voice/conversation.wav`` (clock 0 based) under ``mp4`` (whose 0 is clock
 ``origin_s``). Returns what the page needs, or None for a text-mode run."""
    import subprocess

    vdir = Path(run_dir) / "voice"
    wav = vdir / "conversation.wav"
    if not wav.exists():
        return None
    tmp = mp4.with_name(mp4.stem + ".voice.mp4")
    cmd = [ff, "-y", "-v", "error", "-i", str(mp4)]
    cmd += (["-ss", "%.3f" % origin_s] if origin_s >= 0 else ["-itsoffset", "%.3f" % -origin_s]) + ["-i", str(wav)]
    cmd += ["-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "96k", "-af", "apad",
            "-t", "%.3f" % dur_s, "-movflags", "+faststart", str(tmp)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("voice mux failed: %s" % p.stderr[-600:])
    tmp.replace(mp4)
    meta = json.loads((vdir / "voice_track.json").read_text()) if (vdir / "voice_track.json").exists() else {}
    return {"origin_s": round(origin_s, 3), "n_user_lines": len(meta.get("user_lines") or []),
            "tts": meta.get("tts"), "playback": meta.get("agent_playback")}


VOICE_BANNER = ("<b>Voice run.</b> The user's lines reached Gemini as speech (ElevenLabs voice, streamed as live audio), "
                "and Gemini answered by voice; press play to hear both. The simulated user still reads Gemini's "
                "transcript to decide what to say next. One run, a demonstration, not a measurement.")
