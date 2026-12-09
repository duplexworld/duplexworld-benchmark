"""Qwen3-Omni-30B-A3B-Instruct as a turn-based cascade behind the live bridge (A: own talker, B: Fish Drama 3).

Plain version: the model is not full duplex. This backend listens for the end of the user's turn with a small
energy VAD, then asks the model one turn: the user's raw audio, the newest screen frames, the conversation so far,
the tool declarations and any tool results. The model answers with speech text and/or native tool calls.
Speech goes out paced in real time, so the user starting to talk (barge-in) drops what has not been played yet,
and the history keeps only the part the user heard.

Design choices (recorded in README.md as well):

- Sidecar, not in-process: the model runs in ``live_bridge/qwen3omni_sidecar.py`` in the qwen3omni env (HTTP on
 127.0.0.1); this module is a thin client and imports only the standard library and numpy, so it runs in the
 bridge's minicpmo env. The conversation and turn logic live here (testable without a GPU); the sidecar is stateless.
- Tools: native. The bridge's OpenAI-style tools go to Qwen's chat template; ``<tool_call>`` output is parsed by the
 sidecar and becomes ``ToolCall``. The Luna delegate is not used: this backend never emits ``Delegate``, so start the
 bridge with ``--no-delegation``.
- VAD: energy with an adaptive noise floor, 20 ms frames, ``eot_silence_s`` hangover. No Silero in the env.
- Audio in (``audio_in``: "pass the entire audio stream... not be selective"): ``all`` (default)
 hands each model turn ALL the input audio since the previous model turn was asked (speech, the piano, room sound and
 the silences between), newest ``max_turn_audio_s`` (40 s, the detectors' own longest turn) kept; a turn may also be
 started by the end of any sound (``SoundActivity``: energy above the adaptive floor for 0.2 s, then 0.8 s of quiet)
 that the speech detector did not take as speech, e.g. a played phrase. A tool-result turn carries the audio only
 when some sound came in. ``speech`` is the behaviour of every run before only the detector's speech
 segments, and only speech ends a user turn. Barge-in is the speech detector's in both.
- Frames: the newest ``frames_per_turn`` (3) distinct screen frames go with every model turn (user turns and tool
 result turns); older turns keep no images.
- Speech: ``tts=talker`` (the model's own talker, fixed speaker) or ``tts=fish`` (text streamed sentence by sentence to
 Fish Drama 3 on 127.0.0.1:8870, resampled to 24 kHz) or ``tts=elevenlabs`` (the same sentence streaming to ElevenLabs,
 billed).
- Timing: the bridge cuts audio into 1 s units, so an end of turn is known up to 1 s after it happened; the
 per-turn log records the audio-clock end of speech and the wall time the turn started.

Options (--backend-opt): sidecar, tts, speaker, eot_silence_s, frames_per_turn, max_new_tokens, lead_s, metrics_path,
fish_mode (openrouter default, or local), fish_usd_per_char (required for openrouter),
or_url, or_voice, or_ref_voice (clone from <fish_voices_dir>/<name>.wav), or_pcm_rate, fish_url, fish_voice, fish_voices_dir (local Fish), vad_floor_db, vad_margin_db,
el_voice, el_usd_per_char (required for tts=elevenlabs), el_model, el_url, el_output_format.
"""

from __future__ import annotations

import base64
import collections
import http.client
import json
import logging
import os
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from .base import IN_RATE, OUT_RATE, AudioOut, Event, TextOut, ToolCall, TurnEnd, Usage

LOG = logging.getLogger("live_bridge.qwen3omni")

SIDECAR_URL = "http://127.0.0.1:8771"
FISH_URL = "http://127.0.0.1:8870"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
OPENROUTER_KEY_VAR = "OPENROUTER_API_KEY"  # the name the harness embedder uses; the value is never printed or logged
OPENROUTER_FISH_MODEL = "fish-audio/drama-3"
ELEVENLABS_URL = "https://api.elevenlabs.io"
ELEVENLABS_KEY_VAR = "ELEVENLABS_API_KEY"  # the harness's name (tau2.desktop.tts); the value is never printed or logged
ELEVENLABS_MODEL = "eleven_flash_v2_5"  # the user simulator's model in world.yaml
FISH_VOICES_DIR = "baselines/fish_drama3/voices"
FRAME_MS = 20
FRAME_SAMPLES = IN_RATE * FRAME_MS // 1000
SENT_END = re.compile(r"(?<=[.!?])\s+|\n+")
MD_JUNK = re.compile(r"[*_`#>]+")


# ==================== VAD
@dataclass
class VadSignal:
    kind: str  # "start" or "end"
    audio_t: float  # seconds on the input audio clock
    pcm: bytes = b""  # for "end": the user's utterance (pre-roll, speech, a short tail)
    speech_s: float = 0.0
    wall: Optional[float] = None  # backend clock time the speech ended (set by the backend's step from the audio clock)


class TurnDetector:
    """Energy VAD with an adaptive noise floor and a hangover; finds speech starts and the end of the user's turn."""

    def __init__(self, eot_silence_s: float = 0.8, onset_ms: int = 100, min_speech_s: float = 0.3,
                 preroll_s: float = 0.4, tail_s: float = 0.3, floor_db: float = -48.0, margin_db: float = 10.0,
                 max_turn_s: float = 40.0) -> None:
        self.eot_frames = max(1, round(eot_silence_s * 1000 / FRAME_MS))
        self.onset_frames = max(1, onset_ms // FRAME_MS)
        self.min_speech_s, self.max_turn_s = min_speech_s, max_turn_s
        self.preroll_frames = round(preroll_s * 1000 / FRAME_MS)
        self.tail_frames = round(tail_s * 1000 / FRAME_MS)
        self.abs_floor_db, self.margin_db = floor_db, margin_db
        self.reset()

    def reset(self) -> None:
        self._rem = b""
        self.audio_t = 0.0
        self.noise_db = -70.0
        self.in_speech = False
        self._pending: list[bytes] = []  # speech-like frames while idle, until the onset is confirmed
        self._sil = 0  # consecutive silent frames while in speech
        self._frames: list[bytes] = []
        self._pre: collections.deque = collections.deque(maxlen=self.preroll_frames)
        self._speech_frames = 0

    @staticmethod
    def frame_db(frame: bytes) -> float:
        import numpy as np

        x = np.frombuffer(frame, dtype="<i2").astype(np.float64) / 32768.0
        return float(20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-9)) if x.size else -120.0

    def feed(self, pcm: bytes) -> list[VadSignal]:
        data = self._rem + pcm
        n = len(data) // (FRAME_SAMPLES * 2)
        self._rem = data[n * FRAME_SAMPLES * 2:]
        out: list[VadSignal] = []
        for i in range(n):
            fr = data[i * FRAME_SAMPLES * 2:(i + 1) * FRAME_SAMPLES * 2]
            self.audio_t += FRAME_MS / 1000
            db = self.frame_db(fr)
            speech = db > max(self.abs_floor_db, self.noise_db + self.margin_db)
            if not self.in_speech:
                if not speech:
                    self.noise_db = 0.95 * self.noise_db + 0.05 * max(db, -80.0)
                    for pf in self._pending:
                        self._pre.append(pf)
                    self._pending = []
                    self._pre.append(fr)
                    continue
                self._pending.append(fr)
                if len(self._pending) >= self.onset_frames:
                    self.in_speech = True
                    self._frames = list(self._pre) + self._pending
                    self._speech_frames = len(self._pending)
                    out.append(VadSignal("start", self.audio_t - len(self._pending) * FRAME_MS / 1000))
                    self._pending = []
                    self._sil = 0
                continue
            self._frames.append(fr)
            if speech:
                self._sil = 0
                self._speech_frames += 1
            else:
                self._sil += 1
            too_long = len(self._frames) * FRAME_MS / 1000 >= self.max_turn_s
            if self._sil >= self.eot_frames or too_long:
                keep = len(self._frames) - max(0, self._sil - self.tail_frames)
                seg = b"".join(self._frames[:keep])
                speech_s = self._speech_frames * FRAME_MS / 1000
                end_t = self.audio_t - self._sil * FRAME_MS / 1000
                self.in_speech = False
                self._sil, self._frames, self._speech_frames = 0, [], 0
                self._pre.clear()
                if speech_s >= self.min_speech_s:
                    out.append(VadSignal("end", end_t, seg, speech_s))
                else:
                    out.append(VadSignal("noise", end_t))
        return out


# ==================== audio helpers
def resample_pcm16(pcm: bytes, src: int, dst: int) -> bytes:
    if src == dst or not pcm:
        return pcm
    import numpy as np

    x = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32)
    try:
        from math import gcd

        from scipy.signal import resample_poly

        g = gcd(src, dst)
        y = resample_poly(x, dst // g, src // g)
    except ImportError:
        n = int(round(len(x) * dst / src))
        y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


def split_sentences(buf: str, final: bool, min_chars: int = 24) -> tuple[list[str], str]:
    """Cut complete sentences off the front of ``buf``; the rest waits for more text (all of it if ``final``).

 A sentence shorter than ``min_chars`` is joined to the next one so Fish never gets a one-word request.
 """
    out, start, cur = [], 0, ""
    for m in SENT_END.finditer(buf):
        seg = buf[start:m.start()] + (buf[m.start()] if buf[m.start():m.start() + 1] in (".", "!", "?") else "")
        cur = (cur + " " + seg).strip()
        start = m.end()
        if len(cur) >= min_chars:
            out.append(cur)
            cur = ""
    rest = (cur + " " + buf[start:]).strip() if cur else buf[start:]
    if final and rest.strip():
        out.append(rest.strip())
        rest = ""
    return out, rest


def clean_for_tts(text: str) -> str:
    return re.sub(r"\s+", " ", MD_JUNK.sub("", text)).strip()


def abort_socket(sock: Any) -> None:
    """Shut a request's socket from another thread, so a blocked read in the owning thread returns at once. Callers keep
 the socket itself (``conn.sock`` right after ``request``): http.client drops ``conn.sock`` for a response that
 closes the connection, while the response still reads from it."""
    if sock is None:
        return
    try:
        import socket

        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


# ==================== clients
class SidecarClient:
    def __init__(self, url: str = SIDECAR_URL, timeout_s: float = 300.0) -> None:
        u = urllib.parse.urlparse(url)
        if u.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("the sidecar must be on loopback")
        self.host, self.port, self.timeout_s = u.hostname, u.port or 80, timeout_s
        self._sock: Any = None

    def cancel(self) -> None:
        """Abort the turn in flight (barge-in): the socket is shut, the stream ends at once."""
        abort_socket(self._sock)

    def health(self) -> dict:
        c = http.client.HTTPConnection(self.host, self.port, timeout=5)
        try:
            c.request("GET", "/healthz")
            return json.loads(c.getresponse().read())
        finally:
            c.close()

    def turn(self, payload: dict) -> Iterator[dict]:
        c = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout_s)
        try:
            body = json.dumps(payload).encode()
            c.request("POST", "/v1/turn", body=body, headers={"Content-Type": "application/json"})
            self._sock = c.sock
            r = c.getresponse()
            if r.status != 200:
                raise RuntimeError(f"sidecar HTTP {r.status}")
            for line in r:
                line = line.strip()
                if line:
                    yield json.loads(line)
        finally:
            self._sock = None
            c.close()


class FishClient:
    """Fish Drama 3 on 127.0.0.1 (POST /v1/audio/speech, streamed raw PCM). Returns 24 kHz PCM16."""

    def __init__(self, url: str = FISH_URL, voice: str = "synthetic_male_adult", voices_dir: str = FISH_VOICES_DIR,
                 timeout_s: float = 60.0) -> None:
        u = urllib.parse.urlparse(url)
        if u.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("Fish must be on loopback")
        self.host, self.port, self.timeout_s = u.hostname, u.port or 80, timeout_s
        d = Path(voices_dir)
        wav, txt = d / f"{voice}.wav", d / f"{voice}.txt"
        self.ref = {"audio_path": str(wav), "text": txt.read_text(encoding="utf-8").strip() if txt.is_file() else ""}
        self.voice = voice

    def synth(self, text: str) -> tuple[bytes, float, float]:
        """(pcm 24 kHz, seconds to first audio byte, total seconds)."""
        t0 = time.perf_counter()
        body = json.dumps({"input": text, "references": [self.ref], "stream": True, "response_format": "pcm"}).encode()
        c = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout_s)
        buf, first = bytearray(), None
        try:
            c.request("POST", "/v1/audio/speech", body=body, headers={"Content-Type": "application/json"})
            r = c.getresponse()
            if r.status != 200:
                raise RuntimeError(f"Fish HTTP {r.status}: {r.read()[:200]!r}")
            sr = int(r.getheader("X-Sample-Rate") or 0)
            while True:
                chunk = r.read(8192)
                if not chunk:
                    break
                if first is None:
                    first = time.perf_counter() - t0
                buf += chunk
        finally:
            c.close()
        if not buf or sr <= 0:
            raise RuntimeError(f"Fish returned no audio for {text[:60]!r}")
        pcm = resample_pcm16(bytes(buf[: len(buf) - len(buf) % 2]), sr, OUT_RATE)
        return pcm, first if first is not None else time.perf_counter() - t0, time.perf_counter() - t0


class OpenRouterFishClient:
    """Fish Audio Drama 3 through OpenRouter (``POST {url}/audio/speech``), a billed service.

 The key is read from ``OPENROUTER_API_KEY`` when the client is built (the bridge has loaded ``--env-file`` by then) and is only
 ever sent in the Authorization header: it is not stored on the object's repr, logged or put in an error. The response is a raw
 byte stream; ``pcm`` is read as it arrives, so ``first`` is the real time to the first audio byte. The sample rate is taken from an
 ``X-Sample-Rate`` header when OpenRouter sends one, else ``pcm_rate`` (OpenRouter's docs give no rate for this model: check it on
 the first call). ``usd_per_char`` is required: a missing rate refuses to start.
 """

    def __init__(self, usd_per_char: float, url: str = OPENROUTER_URL, model: str = OPENROUTER_FISH_MODEL,
                 voice: Optional[str] = None, pcm_rate: int = 44100, timeout_s: float = 60.0,
                 key_var: str = OPENROUTER_KEY_VAR, ref_voice: Optional[str] = None, voices_dir: str = FISH_VOICES_DIR) -> None:
        if not usd_per_char or usd_per_char <= 0:
            raise ValueError("no confirmed OpenRouter rate for fish-audio/drama-3 (set fish_usd_per_char); refusing to start")
        key = os.environ.get(key_var, "")
        if not key:
            raise RuntimeError(f"{key_var} is not set (pass --env-file); refusing to start")
        self._key = key
        u = urllib.parse.urlparse(url)
        self.tls = u.scheme == "https"
        if not self.tls and u.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("plain http is only allowed to loopback (tests)")
        self.host, self.port = u.hostname, u.port or (443 if self.tls else 80)
        self.base_path = u.path.rstrip("/")
        self.model, self.voice, self.pcm_rate, self.timeout_s = model, voice, int(pcm_rate), timeout_s
        self.usd_per_char = float(usd_per_char)
        self.requests = 0
        # ref_voice: clone from a local reference clip, <voices_dir>/<name>.wav plus its.txt transcript, sent
        # as OpenRouter's input_references (one clip; checked live: a female reference gives a female voice, no voice id needed)
        self.ref_voice, self._refs = ref_voice, None
        if ref_voice:
            if voice:
                raise ValueError("give or_voice or or_ref_voice, not both")
            d = Path(voices_dir)
            wav, txt = d / f"{ref_voice}.wav", d / f"{ref_voice}.txt"
            if not wav.is_file():
                raise FileNotFoundError(f"reference clip {wav} not found")
            self._refs = [{"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64," + base64.b64encode(wav.read_bytes()).decode("ascii")}}]
            if txt.is_file():
                self._refs.append({"type": "text", "text": txt.read_text(encoding="utf-8").strip()})

    def __repr__(self) -> str:
        return f"OpenRouterFishClient(model={self.model!r}, voice={self.voice!r}, ref_voice={self.ref_voice!r})"

    def synth(self, text: str) -> tuple[bytes, float, float]:
        """(pcm 24 kHz, seconds to first audio byte, total seconds)."""
        t0 = time.perf_counter()
        body: dict[str, Any] = {"model": self.model, "input": text, "response_format": "pcm"}
        if self.voice:
            body["voice"] = self.voice
        if self._refs:
            body["input_references"] = self._refs
        cls = http.client.HTTPSConnection if self.tls else http.client.HTTPConnection
        c = cls(self.host, self.port, timeout=self.timeout_s)
        buf, first = bytearray(), None
        try:
            c.request("POST", f"{self.base_path}/audio/speech", body=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"})
            r = c.getresponse()
            self.requests += 1
            if r.status != 200:
                raise RuntimeError(f"OpenRouter TTS HTTP {r.status}: {r.read()[:200].decode('utf-8', 'replace').replace(self._key, '***')}")
            # the rate: X-Sample-Rate, else the Content-Type's rate= (OpenRouter sends "audio/pcm;rate=44100;channels=1"), else pcm_rate
            ct_rate = re.search(r"rate=(\d+)", r.getheader("Content-Type") or "")
            sr = int(r.getheader("X-Sample-Rate") or (ct_rate.group(1) if ct_rate else 0) or self.pcm_rate)
            while True:
                chunk = r.read(8192)
                if not chunk:
                    break
                if first is None:
                    first = time.perf_counter() - t0
                buf += chunk
        finally:
            c.close()
        if not buf:
            raise RuntimeError(f"OpenRouter TTS returned no audio for {len(text)} characters")
        pcm = resample_pcm16(bytes(buf[: len(buf) - len(buf) % 2]), sr, OUT_RATE)
        return pcm, first if first is not None else time.perf_counter() - t0, time.perf_counter() - t0


class ElevenLabsClient:
    """ElevenLabs text to speech (``POST {url}/v1/text-to-speech/{voice}/stream``), a billed service.

 Same contract as the Fish clients: ``synth(text)`` returns (pcm 24 kHz, seconds to first audio byte, total seconds).
 The rate is fixed by ``output_format`` (``pcm_<rate>``, default ``pcm_24000``, the bridge's out rate, so no resampling),
 not guessed. The key is read from ``ELEVENLABS_API_KEY`` (the harness's name, loaded by ``--env-file``) when the client is
 built, sent only in the ``xi-api-key`` header and never stored on the repr, logged or put in an error. ``usd_per_char``
 is required (the harness prices ElevenLabs at ``prices.tts.per_kchar_usd``, 0.05 per 1000 characters for Flash v2.5);
 a missing rate, key or voice refuses to start.
 """

    RETRY_WAITS_S = (0.25, 0.5, 1.0, 2.0)  # waits before each retry of a 429 or 5xx

    def __init__(self, usd_per_char: float, voice: Optional[str], url: str = ELEVENLABS_URL, model: str = ELEVENLABS_MODEL,
                 output_format: str = "pcm_24000", timeout_s: float = 60.0, key_var: str = ELEVENLABS_KEY_VAR) -> None:
        if not usd_per_char or usd_per_char <= 0:
            raise ValueError("no ElevenLabs rate (set el_usd_per_char); refusing to start")
        if not voice:
            raise ValueError("ElevenLabs needs a voice id (set el_voice)")
        m = re.fullmatch(r"pcm_(\d+)", output_format)
        if not m:
            raise ValueError("output_format must be pcm_<rate>")
        key = os.environ.get(key_var, "")
        if not key:
            raise RuntimeError(f"{key_var} is not set (pass --env-file); refusing to start")
        self._key = key
        u = urllib.parse.urlparse(url)
        self.tls = u.scheme == "https"
        if not self.tls and u.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("plain http is only allowed to loopback (tests)")
        self.host, self.port = u.hostname, u.port or (443 if self.tls else 80)
        self.base_path = u.path.rstrip("/")
        self.model, self.voice, self.output_format = model, voice, output_format
        self.pcm_rate, self.timeout_s = int(m.group(1)), timeout_s
        self.usd_per_char = float(usd_per_char)
        self.requests = 0
        self.retries = 0

    def __repr__(self) -> str:
        return f"ElevenLabsClient(model={self.model!r}, voice={self.voice!r}, output_format={self.output_format!r})"

    def synth(self, text: str) -> tuple[bytes, float, float]:
        """(pcm 24 kHz, seconds to first audio byte, total seconds)."""
        t0 = time.perf_counter()
        body = {"text": text, "model_id": self.model}
        cls = http.client.HTTPSConnection if self.tls else http.client.HTTPConnection
        # 429 ("maximum of 3 concurrent requests", shared with the user simulator's voice and other calls on
        # the same key) and 5xx are retried after a short wait; the wait counts in the first-audio time
        for attempt in range(len(self.RETRY_WAITS_S) + 1):
            c = cls(self.host, self.port, timeout=self.timeout_s)
            c.request("POST", f"{self.base_path}/v1/text-to-speech/{urllib.parse.quote(self.voice)}/stream?output_format={self.output_format}",
                      body=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", "Accept": "audio/pcm", "xi-api-key": self._key})
            r = c.getresponse()
            self.requests += 1
            if (r.status == 429 or r.status >= 500) and attempt < len(self.RETRY_WAITS_S):
                r.read()
                c.close()
                self.retries += 1
                time.sleep(self.RETRY_WAITS_S[attempt])
                continue
            break
        buf, first = bytearray(), None
        try:
            if r.status != 200:
                raise RuntimeError(f"ElevenLabs TTS HTTP {r.status}: {r.read()[:200].decode('utf-8', 'replace').replace(self._key, '***')}")
            while True:
                chunk = r.read(4096)
                if not chunk:
                    break
                if first is None:
                    first = time.perf_counter() - t0
                buf += chunk
        finally:
            c.close()
        if not buf:
            raise RuntimeError(f"ElevenLabs TTS returned no audio for {len(text)} characters")
        pcm = resample_pcm16(bytes(buf[: len(buf) - len(buf) % 2]), self.pcm_rate, OUT_RATE)
        return pcm, first if first is not None else time.perf_counter() - t0, time.perf_counter() - t0


# ==================== the backend
@dataclass
class _Item:
    text: str
    pcm: bytes
    start_at: Optional[float] = None  # wall time its first byte starts playing, set at release
    released: int = 0  # bytes released

    @property
    def dur(self) -> float:
        return len(self.pcm) / 2 / OUT_RATE


class _Stream:
    """A model turn running in its own thread (stream_play): voiced sentences arrive in order while it runs."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.arrived: list[_Item] = []
        self.done = False
        self.error: Optional[BaseException] = None
        self.result: Optional[tuple] = None
        self.thread: Optional[threading.Thread] = None
        self.cut = False  # the user cut in while it was generated: later sentences are dropped unplayed
        self.heard: Optional[str] = None
        self.dropped_s = 0.0


class SoundActivity:
    """Any sound, speech or not (``audio_in=all``): energy above an adaptive noise floor (as TurnDetector)
 for ``min_active_s``, then ``quiet_s`` of quiet, is one sound. ``feed`` returns the audio clock times at which a
 sound ended; the backend marks a sound during which the speech detector opened a turn as speech (handled there)."""

    def __init__(self, min_active_s: float = 0.2, quiet_s: float = 0.8, floor_db: float = -48.0, margin_db: float = 10.0) -> None:
        self.min_frames = max(1, round(min_active_s * 1000 / FRAME_MS))
        self.quiet_frames = max(1, round(quiet_s * 1000 / FRAME_MS))
        self.floor_db, self.margin_db = floor_db, margin_db
        self.reset()

    def reset(self) -> None:
        self._rem = b""
        self.audio_t = 0.0
        self.noise_db = -70.0
        self.in_sound = False
        self.active = 0
        self.quiet = 0
        self.seen = False  # any sound since the last consume

    def feed(self, pcm: bytes) -> list[float]:
        data = self._rem + pcm
        n = len(data) // (FRAME_SAMPLES * 2)
        self._rem = data[n * FRAME_SAMPLES * 2:]
        ends: list[float] = []
        for i in range(n):
            fr = data[i * FRAME_SAMPLES * 2:(i + 1) * FRAME_SAMPLES * 2]
            self.audio_t += FRAME_MS / 1000
            db = TurnDetector.frame_db(fr)
            loud = db > max(self.floor_db, self.noise_db + self.margin_db)
            if not self.in_sound:
                if loud:
                    self.active += 1
                    if self.active >= self.min_frames:
                        self.in_sound, self.quiet, self.seen = True, 0, True
                else:
                    self.active = 0
                    self.noise_db = 0.95 * self.noise_db + 0.05 * max(db, -80.0)
                continue
            self.quiet = 0 if loud else self.quiet + 1
            if self.quiet >= self.quiet_frames:
                self.in_sound, self.active = False, 0
                ends.append(self.audio_t - self.quiet * FRAME_MS / 1000)
        return ends


class Qwen3OmniBackend:
    name = "qwen3omni"

    def __init__(self, model_path: Optional[str] = None, *, sidecar: str = SIDECAR_URL, tts: str = "talker",
                 speaker: str = "Ethan", eot_silence_s: Any = 0.8, frames_per_turn: Any = 3,
                 max_new_tokens: Any = 512, lead_s: Any = 1.5, metrics_path: Optional[str] = None,
                 fish_url: str = FISH_URL, fish_voice: str = "synthetic_male_adult",
                 fish_voices_dir: str = FISH_VOICES_DIR, fish_mode: str = "openrouter", fish_usd_per_char: Any = None,
                 or_url: str = OPENROUTER_URL, or_voice: Optional[str] = None, or_pcm_rate: Any = 44100,
                 or_ref_voice: Optional[str] = None, vad_floor_db: Any = -48.0, vad_margin_db: Any = 10.0,
                 el_voice: Optional[str] = None, el_usd_per_char: Any = None, el_model: str = ELEVENLABS_MODEL,
                 el_url: str = ELEVENLABS_URL, el_output_format: str = "pcm_24000",
                 client: Any = None, fish: Any = None, clock: Callable[[], float] = time.monotonic,
                 tool_wait_s: Any = 45.0, stream_play: Any = True, turn: str = "energy",
                 audio_in: str = "all", max_turn_audio_s: Any = 40.0, frame_turns: str = "all") -> None:
        if tts not in ("talker", "fish", "elevenlabs"):
            raise ValueError("tts must be talker, fish or elevenlabs")
        # (one frame policy for every model that cannot take video): frame_turns=user sends the newest
        # frames only with turns the user started (the end of a user turn), none with tool-result or sound turns; "all"
        # (the default, every run before this) keeps sending them with every model turn
        if frame_turns not in ("all", "user"):
            raise ValueError("frame_turns must be all or user")
        self.frame_turns = frame_turns
        self.tts, self.speaker = tts, speaker
        # stream_play (default): each voiced sentence plays as soon as it is back, while the model is
        # still generating. false: the turn's audio is queued only after the whole turn and all its sentences are
        # voiced, the behaviour every FP8 run up to used (kept so those runs stay reproducible).
        self.stream_play = str(stream_play).lower() not in ("false", "0", "no", "off")
        self.client = client or SidecarClient(sidecar)
        if fish is None and tts == "fish":
            if fish_mode == "local":
                fish = FishClient(fish_url, fish_voice, fish_voices_dir)
            elif fish_mode == "openrouter":
                fish = OpenRouterFishClient(float(fish_usd_per_char or 0), or_url, voice=or_voice, pcm_rate=int(or_pcm_rate),
                                            ref_voice=or_ref_voice, voices_dir=fish_voices_dir)
            else:
                raise ValueError("fish_mode must be openrouter or local")
        if fish is None and tts == "elevenlabs":  # the same sentence-streaming path as Fish, an ElevenLabs voice instead
            fish = ElevenLabsClient(float(el_usd_per_char or 0), el_voice, el_url, el_model, el_output_format)
        self.fish = fish
        # turn: energy (this file's TurnDetector, the default, every run before), silero, or
        # smart_turn (Silero plus Smart Turn v3, the EVA-Bench / Pipecat approach); see backends/turn_detect.py
        self.turn_mode = turn
        if turn == "energy":
            self.vad = TurnDetector(eot_silence_s=float(eot_silence_s), floor_db=float(vad_floor_db), margin_db=float(vad_margin_db))
        else:
            from .turn_detect import make_detector

            self.vad = make_detector(turn)
        if audio_in not in ("all", "speech"):
            raise ValueError("audio_in must be all or speech")
        self.audio_in, self.max_turn_audio_s = audio_in, float(max_turn_audio_s)
        self.activity = SoundActivity(floor_db=float(vad_floor_db), margin_db=float(vad_margin_db))
        self.frames_per_turn, self.max_new_tokens = int(frames_per_turn), int(max_new_tokens)
        self.lead_s, self.tool_wait_s = float(lead_s), float(tool_wait_s)
        self.metrics_path = Path(metrics_path) if metrics_path else None
        self.clock = clock
        self._lock = threading.Lock()
        self._inbox: list[tuple[str, str, str]] = []
        self.turn_log: list[dict] = []
        self.name = {"talker": "qwen3omni", "fish": "qwen3omni_fish", "elevenlabs": "qwen3omni_el"}[tts]
        self._reset_state()

    def _reset_state(self) -> None:
        self.system = ""
        self.tools: list[dict] = []
        self.messages: list[dict] = []
        self.frames: collections.deque = collections.deque(maxlen=self.frames_per_turn)
        self.pending_users: list[VadSignal] = []
        self.results: dict[str, tuple[str, str]] = {}  # call_id -> (name, result)
        self.outstanding: dict[str, float] = {}  # call_id -> time issued
        self.queue: collections.deque = collections.deque()
        self.played_until = 0.0
        self.assistant: Optional[dict] = None  # the last assistant message, finalised by playback or barge-in
        self.speaking_items: list[_Item] = []
        self.turn_open = False
        self.turn_no = 0
        self._stream: Optional[_Stream] = None
        self._turn: Optional[dict] = None
        self.vad.reset()
        self.activity.reset()
        self.audio_buf = bytearray()  # audio_in=all: every input byte since the last model turn was asked
        self.sound_ends: list[tuple[float, float]] = []  # audio_in=all: (audio_t, wall) of non-speech sound ends
        self._sound_is_speech = False  # the speech detector opened a turn during the current sound

    # Backend interface
    def start(self, system_prompt: str, tools: list[dict]) -> None:
        self._reset_state()
        with self._lock:
            self._inbox = []
        self.system, self.tools = system_prompt, list(tools)
        self._write({"kind": "session_start", "tts": self.tts, "speaker": self.speaker if self.tts == "talker" else None,
                     "fish_voice": getattr(self.fish, "voice", None) or getattr(self.fish, "ref_voice", None), "tools": [t["function"]["name"] for t in tools],
                     "eot_silence_s": self.vad.eot_frames * FRAME_MS / 1000, "frames_per_turn": self.frames_per_turn,
                     "stream_play": self.stream_play, "turn": self.turn_mode, "turn_params": self._turn_params(),
                     "audio_in": self.audio_in, "max_turn_audio_s": self.max_turn_audio_s})

    def _turn_params(self) -> dict:
        if hasattr(self.vad, "params"):
            return self.vad.params()
        v = self.vad
        return {"mode": "energy", "frame_ms": FRAME_MS, "eot_silence_s": v.eot_frames * FRAME_MS / 1000,
                "onset_ms": v.onset_frames * FRAME_MS, "min_speech_s": v.min_speech_s, "floor_db": v.abs_floor_db,
                "margin_db": v.margin_db, "max_turn_s": v.max_turn_s}

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list[Event]:
        now = self.clock()
        for f in frames_jpeg:
            if not self.frames or self.frames[-1] != f:
                self.frames.append(f)
        events: list[Event] = []
        if hasattr(self.vad, "agent_busy"):  # the new detectors filter backchannels only while the agent talks or thinks
            self.vad.agent_busy = bool(self.queue) or self._stream is not None or now < self.played_until
        if self.audio_in == "all":
            self.audio_buf += pcm16_16k
            cap = int(self.max_turn_audio_s * IN_RATE) * 2
            if len(self.audio_buf) > cap:
                del self.audio_buf[:len(self.audio_buf) - cap]  # keep the newest max_turn_audio_s
            for end_t in self.activity.feed(pcm16_16k):
                if not self._sound_is_speech:  # speech ends are the speech detector's; this is another sound
                    self.sound_ends.append((end_t, now - max(0.0, self.activity.audio_t - end_t)))
                    self._write({"kind": "sound_end", "audio_t": round(end_t, 3)})
                self._sound_is_speech = False
        for sig in self.vad.feed(pcm16_16k):
            if sig.kind == "start":
                self._sound_is_speech = True
                self._barge_in(now)
            elif sig.kind == "end":
                sig.wall = now - max(0.0, self.vad.audio_t - sig.audio_t)
                self.pending_users.append(sig)
            # every detector signal, so false starts and dropped backchannels can be counted against the user's timeline
            self._write({"kind": "vad", "sig": sig.kind, "audio_t": round(sig.audio_t, 3), "speech_s": round(sig.speech_s, 2),
                         "agent_busy": bool(getattr(self.vad, "agent_busy", None))})
        for rec in getattr(self.vad, "smart_log", [])[:]:
            self._write({"kind": "smart_turn", **rec})
        if getattr(self.vad, "smart_log", None):
            self.vad.smart_log.clear()
        with self._lock:
            inbox, self._inbox = self._inbox, []
        for cid, name, res in inbox:
            self.outstanding.pop(cid, None)
            self.results[cid] = (name, res)
        events += self._drain_stream()
        if self._ready(now):
            events += self._run_turn(now)
        events += self._release(self.clock())
        self._maybe_write_turn()
        return events

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        with self._lock:
            self._inbox.append((call_id, name, result))

    def inject_backend_text(self, text: str) -> None:  # no Luna delegate for this model
        LOG.warning("ignoring backend text (no delegate): %s", text[:80])

    def close(self) -> None:
        if self._stream is not None:
            self._stream.cut = True
        self._maybe_write_turn(force=True)
        self._write({"kind": "session_end", "turns": self.turn_no})
        self._reset_state()

    # turn logic
    def _ready(self, now: float) -> bool:
        if self.vad.in_speech or self.queue or self._stream is not None:
            return False
        if self.audio_in == "all" and self.activity.in_sound and not self._sound_is_speech:
            return False  # a sound (a played phrase) is still going on
        if self.outstanding:
            if now - min(self.outstanding.values()) > self.tool_wait_s:
                for cid in list(self.outstanding):  # a result that never came: tell the model so
                    self.results[cid] = ("", "(no result was received)")
                    self.outstanding.pop(cid)
            else:
                return False
        return bool(self.pending_users or self.results or (self.audio_in == "all" and self.sound_ends))

    def _finalize_assistant(self, heard: Optional[str]) -> None:
        a = self.assistant
        self.assistant = None
        if a is None:
            return
        if heard is not None:
            a["content"] = heard
        if not a["content"] and not a.get("tool_calls"):
            if a in self.messages:
                self.messages.remove(a)

    def _barge_in(self, now: float) -> None:
        st = self._stream
        if st is not None and not st.cut:  # the user cut in while the model is still generating (stream_play)
            heard = self._heard_text(now)
            dropped = sum(len(i.pcm) - i.released for i in self.queue) / 2 / OUT_RATE
            self.queue.clear()
            self.played_until = min(self.played_until, now)
            self.turn_open = False
            st.cut, st.heard = True, heard
            # cancel on barge-in: abort the model request in flight and the voice requests not yet started,
            # so the next turn does not wait for a generation nobody will hear
            cancel = getattr(self.client, "cancel", None)
            if callable(cancel):
                cancel()
            self._write({"kind": "barge_in", "heard_chars": len(heard), "dropped_audio_s": round(dropped, 2),
                         "while_generating": True, "cancelled": True})
            return
        if not self.queue and not (self.speaking_items and now < self.played_until):
            self._finalize_assistant(None)
            return
        heard = self._heard_text(now)
        dropped = sum(len(i.pcm) - i.released for i in self.queue) / 2 / OUT_RATE
        self.queue.clear()
        self.played_until = now
        self.turn_open = False
        self._finalize_assistant(heard)
        self._write({"kind": "barge_in", "heard_chars": len(heard), "dropped_audio_s": round(dropped, 2)})

    def _heard_text(self, now: float) -> str:
        parts = []
        for it in self.speaking_items:
            if it.start_at is None or not it.text:
                continue
            played = max(0.0, min(it.dur, now - it.start_at))
            frac = played / it.dur if it.dur else 1.0
            if frac >= 0.999:
                parts.append(it.text)
            else:
                cut = int(len(it.text) * frac)
                head = it.text[:cut]
                sp = head.rfind(" ")
                parts.append(head[:sp] if sp > 0 else "")
                break
        return " ".join(p for p in parts if p).strip()

    def _run_turn(self, now: float) -> list[Event]:
        self._maybe_write_turn(force=True)  # the previous turn's record goes out before this one replaces it
        self._finalize_assistant(None)
        t_ready = self.clock()
        user_sigs, self.pending_users = self.pending_users, []
        results, self.results = self.results, {}
        # tool results first (they answer the assistant's last tool_calls), then the user's audio
        for cid, (name, res) in results.items():
            self.messages.append({"role": "tool", "tool_call_id": cid, "name": name, "content": res})
        sound_ends, self.sound_ends = self.sound_ends, []
        if self.audio_in == "all":
            # everything since the last model turn was asked, when any sound came in (a silent stretch alone is not sent)
            buf, self.audio_buf = bytes(self.audio_buf), bytearray()
            heard = self.activity.seen or bool(user_sigs)
            self.activity.seen = self.activity.in_sound
            if heard and buf:
                self.messages.append({"role": "user", "content": [{"type": "audio", "pcm16_16k_b64": base64.b64encode(buf).decode("ascii")}]})
            user_audio = buf if heard else b""
        else:
            if user_sigs:
                content = [{"type": "audio", "pcm16_16k_b64": base64.b64encode(s.pcm).decode("ascii")} for s in user_sigs]
                self.messages.append({"role": "user", "content": content})
            user_audio = b"".join(s.pcm for s in user_sigs)
        frames = list(self.frames)[-self.frames_per_turn:] if (self.frame_turns == "all" or user_sigs) else []
        payload = {"system": self.system, "tools": self.tools, "messages": self.messages,
                   "frames": [base64.b64encode(f).decode("ascii") for f in frames], "speak": self.tts,
                   "speaker": self.speaker, "max_new_tokens": self.max_new_tokens}
        self.turn_no += 1
        m: dict[str, Any] = {"kind": "turn", "turn": self.turn_no,
                             "trigger": "user" if user_sigs else ("sound" if sound_ends else "tool_result"),
                             "audio_in": self.audio_in, "user_audio_s": round(len(user_audio) / 2 / IN_RATE, 2),
                             "eot_audio_t": round(user_sigs[-1].audio_t, 3) if user_sigs else (round(sound_ends[-1][0], 3) if sound_ends else None),
                             "eot_silence_s": self.vad.eot_frames * FRAME_MS / 1000,
                             "audio_clock_now": round(self.vad.audio_t, 3), "n_tool_results": len(results),
                             "frames_sent": len(frames), "stream_play": bool(self.stream_play and self.fish)}
        self._turn = {"m": m, "t_ready": t_ready,
                      "eot_wall": user_sigs[-1].wall if user_sigs else (sound_ends[-1][1] if sound_ends else None),
                      "first_play": None, "finished": False, "written": False}
        if self.stream_play and self.fish:
            # streaming: the model turn runs in its own thread; each sentence is queued when its voice returns and
            # step releases it, so playback starts while the thinker is still generating
            st = _Stream()
            self._stream = st
            self.speaking_items = []

            def on_item(it: "_Item") -> None:
                with st.lock:
                    st.arrived.append(it)

            def work() -> None:
                try:
                    st.result = self._generate(payload, m, on_item, cancelled=lambda: st.cut)
                except BaseException as e:  # surfaced by step, which fails the session as before
                    st.error = e
                finally:
                    st.done = True

            st.thread = threading.Thread(target=work, name=f"qwen3omni-turn-{self.turn_no}", daemon=True)
            st.thread.start()
            return []
        text, tool_calls, items, usage_chars = self._generate(payload, m, None)
        self.speaking_items = items
        self.queue.extend(items)
        return self._finish_turn(text, tool_calls, items, usage_chars, heard=None)

    def _generate(self, payload: dict, m: dict, on_item: Optional[Callable[["_Item"], None]],
                  cancelled: Optional[Callable[[], bool]] = None) -> tuple:
        """One model turn: the sidecar stream, sentences to the voice as they complete. Returns
 (text, tool_calls, items, usage_chars). With ``on_item`` each voiced sentence is handed over, in order,
 as soon as its audio is back (the pool has one worker, so sentences finish in the order sent).
 ``cancelled`` (stream_play): once it returns true (barge-in) the model stream is closed, sentences not yet sent
 to the voice are dropped and voice requests not yet started are cancelled; the turn returns what it had."""
        is_cut = cancelled or (lambda: False)
        speech_parts: list[str] = []
        tool_calls: list[dict] = []
        pool = ThreadPoolExecutor(max_workers=1) if self.fish else None
        futures: list[tuple[str, Any]] = []
        buf, first_text_at, talker_pcm, done = "", None, b"", {}
        t0 = self.clock()
        first_item_at: list[float] = []

        def submit(s: str) -> None:
            c = clean_for_tts(s)
            if not c:
                return
            fut = pool.submit(self.fish.synth, c)
            if on_item is not None:
                def cb(f: Any, c: str = c) -> None:
                    if f.exception() is None:
                        if not first_item_at:
                            first_item_at.append(self.clock())
                        on_item(_Item(c, f.result()[0]))
                fut.add_done_callback(cb)
            futures.append((c, fut))

        gen = self.client.turn(payload)
        try:
            for ev in gen:
                if is_cut():
                    m["cancelled"] = True
                    break
                k = ev.get("ev")
                if k == "first_token":
                    m["first_token_s"] = ev.get("t_s")
                elif k == "text":
                    speech_parts.append(ev["text"])
                    if self.fish:
                        if first_text_at is None:
                            first_text_at = self.clock()
                        buf += ev["text"]
                        sents, buf = split_sentences(buf, False)
                        for s in sents:
                            submit(s)
                elif k == "tool_call":
                    tool_calls.append({"name": ev["name"], "arguments": ev.get("arguments") or {}})
                elif k == "audio":
                    talker_pcm = base64.b64decode(ev["pcm24_b64"])
                    m["talker_s"] = ev.get("talker_s")
                elif k == "done":
                    done = ev
                elif k == "error":
                    raise RuntimeError(ev.get("message", "sidecar error"))
            if self.fish and not is_cut():
                sents, buf = split_sentences(buf, True)
                for s in sents:
                    submit(s)
        except Exception:
            if not is_cut():  # an aborted connection after a barge-in is the cancel, not a failure
                raise
            m["cancelled"] = True
        finally:
            close = getattr(gen, "close", None)
            if callable(close):
                close()
            m["model_full_s"] = round(self.clock() - t0, 3)
        if is_cut():
            m["cancelled"] = True
        text = " ".join("".join(speech_parts).split()) or done.get("text", "")
        m.update({k: v for k, v in (done.get("metrics") or {}).items() if k not in ("first_token_s",)})
        m["parse_errors"] = done.get("parse_errors") or []
        items: list[_Item] = []
        usage_chars = 0
        if self.fish:
            firsts, totals = [], []
            if m.get("cancelled"):  # voice requests not yet started are cancelled; one already running is let finish
                for _, fut in futures:
                    fut.cancel()
                done_futs = []
                for c, fut in futures:
                    if fut.cancelled():
                        continue
                    try:
                        fut.result()
                    except Exception:
                        continue
                    done_futs.append((c, fut))
                m["tts_cancelled"] = len(futures) - len(done_futs)
                futures = done_futs
            tts_errors = []
            for c, fut in futures:
                try:
                    pcm, first, total = fut.result()
                except Exception as e:  # one sentence the voice could not produce is lost, not the call
                    tts_errors.append(f"{type(e).__name__}: {str(e)[:160]}")
                    continue
                firsts.append(round(first, 3))
                totals.append(total)
                items.append(_Item(c, pcm))
            if tts_errors:
                m["tts_errors"] = tts_errors
            pool.shutdown(wait=True)  # the done callbacks have run, so every sentence has been handed over
            m["tts_first_audio_s"] = firsts[0] if firsts else None
            m["tts_firsts_s"] = firsts
            m["tts_total_s"] = [round(t, 3) for t in totals]
            chars = sum(len(i.text) for i in items)
            m["tts_chars"] = chars
            rate = getattr(self.fish, "usd_per_char", None)
            if rate:
                m["tts_usd"] = round(chars * rate, 8)
                usage_chars = chars
            m["tts_sentences"] = len(items)
            if first_text_at is not None and firsts:
                if on_item is not None and first_item_at:  # streaming: the real time from the first text to the first voiced sentence
                    m["text_to_first_audio_s"] = round(first_item_at[0] - first_text_at, 3)
                else:
                    m["text_to_first_audio_s"] = round((self.clock() - first_text_at), 3)  # upper bound, after the last sentence
        elif talker_pcm:
            items.append(_Item(clean_for_tts(text), talker_pcm))
        return text, tool_calls, items, usage_chars

    def _finish_turn(self, text: str, tool_calls: list[dict], items: list["_Item"], usage_chars: int,
                     heard: Optional[str]) -> list[Event]:
        """The assistant message (full text, or only what was heard when the user cut in while it was generated),
 the billed characters and the tool calls."""
        tr = self._turn
        m = tr["m"]
        amsg: dict[str, Any] = {"role": "assistant", "content": text if heard is None else heard}
        if tool_calls:
            amsg["tool_calls"] = [{"id": f"qwen_call_{self.turn_no}_{i}", **c} for i, c in enumerate(tool_calls)]
        self.messages.append(amsg)
        self.assistant = amsg
        if heard is not None:  # already cut: nothing more of it will play
            self._finalize_assistant(None)
        out: list[Event] = []
        if usage_chars:  # a billed voice: characters counted as AUDIO output units (the driver prices one per character)
            out.append(Usage(response={"AUDIO": usage_chars}, note=f"{getattr(self.fish, 'model', 'tts')} characters"))
        for c in amsg.get("tool_calls", []):
            self.outstanding[c["id"]] = self.clock()
            out.append(ToolCall(call_id=c["id"], name=c["name"], args=c["arguments"]))
        m.update({"speech_chars": len(text), "tool_calls": [c["name"] for c in tool_calls],
                  "audio_out_s": round(sum(i.dur for i in items), 2), "turn_wall_s": round(self.clock() - tr["t_ready"], 3)})
        if heard is not None:
            m["cut_while_generating"] = True
        if not self.stream_play or not self.fish:
            self.turn_open = bool(items)
        tr["finished"] = True
        tr["no_audio"] = not items or heard is not None
        self.turn_log.append(m)
        return out

    def _drain_stream(self) -> list[Event]:
        """Called by step: queue the sentences that are back, and finish the turn once the model and voice are done."""
        st = self._stream
        if st is None:
            return []
        with st.lock:
            arrived, st.arrived = st.arrived, []
        for it in arrived:
            if st.cut:
                st.dropped_s += it.dur
                continue
            self.speaking_items.append(it)
            self.queue.append(it)
            self.turn_open = True
        if not st.done:
            return []
        if st.error is not None:
            self._stream = None
            raise st.error
        self._stream = None
        text, tool_calls, items, usage_chars = st.result
        if st.cut and st.dropped_s:
            self._write({"kind": "barge_in_tail", "dropped_audio_s": round(st.dropped_s, 2)})
        return self._finish_turn(text, tool_calls, items, usage_chars, heard=st.heard if st.cut else None)

    def _maybe_write_turn(self, force: bool = False) -> None:
        tr = self._turn
        if not tr or tr["written"] or not tr["finished"]:
            return
        if tr["first_play"] is None and not tr.get("no_audio") and not force:
            return
        m = tr["m"]
        if tr["first_play"] is not None:
            m["ready_to_first_play_s"] = round(tr["first_play"] - tr["t_ready"], 3)
            if tr["eot_wall"] is not None:
                m["first_audio_play_s"] = round(tr["first_play"] - tr["eot_wall"], 3)
        tr["written"] = True
        self._write(m)

    def _release(self, now: float) -> list[Event]:
        out: list[Event] = []
        if not self.queue:
            if self.turn_open and self._stream is None:
                out.append(TurnEnd())
                self.turn_open = False
            return out
        while self.queue and (self.played_until - now) < self.lead_s:
            it = self.queue[0]
            if it.start_at is None:
                it.start_at = max(now, self.played_until)
                if self._turn and self._turn["first_play"] is None:
                    self._turn["first_play"] = it.start_at
                if it.text:
                    out.append(TextOut(it.text))
            take = min(len(it.pcm) - it.released, int(OUT_RATE * 1.0) * 2)
            chunk = it.pcm[it.released:it.released + take]
            it.released += take
            self.played_until = max(now, self.played_until) + len(chunk) / 2 / OUT_RATE
            out.append(AudioOut(chunk))
            if it.released >= len(it.pcm):
                self.queue.popleft()
        # end the spoken turn only when the model and its voice are done too (a gap between sentences is not an end)
        if not self.queue and self.turn_open and self._stream is None:
            out.append(TurnEnd())
            self.turn_open = False
        return out

    def _write(self, rec: dict) -> None:
        rec = {"t": round(time.time(), 3), **rec}
        LOG.info("%s", json.dumps(rec, default=str)[:600])
        if self.metrics_path:
            try:
                self.metrics_path.parent.mkdir(parents=True, exist_ok=True)
                with self.metrics_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, default=str) + "\n")
            except OSError:
                pass


def make_backend(model_path: Optional[str] = None, **opts: Any) -> Qwen3OmniBackend:
    """Bridge loader entry. ``model_path`` is unused (the sidecar owns the weights). Checks the sidecar is up."""
    b = Qwen3OmniBackend(model_path, **opts)
    h = b.client.health()
    if not h.get("ok"):
        raise RuntimeError(f"qwen3omni sidecar not ready: {h}")
    if (b.tts == "talker") != bool(h.get("talker")):
        raise RuntimeError(f"sidecar talker={h.get('talker')} does not match tts={b.tts}")
    if b.tts == "talker":
        b.speaker = h.get("speaker") or b.speaker
    return b
