# the user's speech for desktop-VM worlds: stock line files, persona voice ids and the TTS backends
"""Speech the simulated user of a desktop-VM world plays:

- ``load_stock_spec``: a stock line file (``stock_utterances.yaml``, schema version 3): one render config (voice,
 model, post-processing) and the lines, read from a path or from its text;
- ``user_voice_id``: the voice id the user's lines are spoken with: for live ElevenLabs TTS the persona's own id
 (``tau2.worlds.persona_voice_id``, read from ``TAU2_VOICE_ID_<PERSONA>`` at call time; a missing id stops the call
 while it is built, never upstream's default ids, which are Sierra's voices), for a fake or tone backend a
 placeholder;
- ``ElevenLabsTTSBackend`` (billed: only in a live run with ``ELEVENLABS_API_KEY`` set), ``FishLocalTTSBackend``
 (Fish Audio Drama 3 on the local SGLang-Omni server, not billed; character times estimated by
 ``estimate_char_times``) and ``FakeTTS`` (offline, deterministic, for tests and the offline stack). All return
 ``TTSAudio`` at 16 kHz PCM16 mono.
"""

from __future__ import annotations

import base64
import hashlib
import io
import math
import os
import re
import time
import wave
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from math import gcd
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, Optional, Union

import numpy as np
import yaml

from tau2.data_model.voice import ElevenLabsTTSConfig
from tau2.worlds.keys import persona_voice_id

__all__ = [
    "SAMPLE_RATE",
    "StockPrerenderError",
    "PostprocessSpec",
    "StockRenderConfig",
    "StockLine",
    "StockSpec",
    "load_stock_spec",
    "TTSAudio",
    "FakeTTS",
    "ElevenLabsTTSBackend",
    "FishLocalTTSBackend",
    "fish_local_chunks",
    "split_stream_pieces",
    "estimate_char_times",
    "persona_voice_id",
    "user_voice_id",
]

SAMPLE_RATE = 16000  # pcm_16000: 16 kHz PCM16 mono end to end


def user_voice_id(persona_voice: Optional[str], *, live: bool) -> str:
    """The voice id the user's TTS speaks with. voice policy: ``persona_voice`` is a user persona
 name (jessica, sarah or roger; None or "" for the default, jessica) and the id comes from ``tau2.user.voices``; an
 old per-world name (matt_delaney, maya, leo) or a raw id raises ``VoicePolicyError`` before any socket opens.
 Offline (a fake or tone backend) the id is the placeholder ``offline-<persona>``."""
    from tau2.user import voices as _voices

    p = _voices.persona(persona_voice)
    return p.voice_id if live else f"offline-{p.name}"


class StockPrerenderError(RuntimeError):
    """A stock file or a synthesis failed closed: a setup error, no episode runs."""


# =============================================================================================
# stock_utterances.yaml model
# =============================================================================================


@dataclass(frozen=True)
class PostprocessSpec:
    version: str
    trim_leading_silence_to_ms: int
    trim_trailing_silence_to_ms: int
    silence_threshold_dbfs: float
    loudness_normalization: str


@dataclass(frozen=True)
class StockRenderConfig:
    """stock_utterances.yaml ``render``: one voice, one model and one post-processing for every line."""

    provider: str
    model_id: str
    voice_persona: str
    voice_settings: Mapping[str, Any]
    output_format: str
    apply_text_normalization: str
    insert_audio_tags: bool
    postprocess: PostprocessSpec


@dataclass(frozen=True)
class StockLine:
    key: str
    text: str  # may hold ${slot} placeholders (per_seed lines)
    label_as: Literal["backchannel", "generate_message"]
    allow: frozenset[str]
    enabled_in: tuple[str, ...]
    fast_path: bool = False
    fact: Optional[str] = None
    used_by: tuple[str, ...] = ()
    est_s: Optional[float] = None
    per_seed: bool = False
    rendered: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class StockSpec:
    render: StockRenderConfig
    lines: Mapping[str, StockLine]

    def keys_enabled_in(self, conditions: Iterable[str]) -> list[str]:
        """Keys whose ``enabled_in`` contains ``all`` or one of ``conditions``."""
        wanted = {"all", *conditions}
        return [k for k, line in self.lines.items() if wanted & set(line.enabled_in)]


def load_stock_spec(path: Optional[Union[str, Path]] = None, *, text: Optional[str] = None) -> StockSpec:
    """Parse a stock line file (schema_version 3) from ``path`` or its ``text``; unknown line keys fail closed."""
    if (path is None) == (text is None):
        raise ValueError("load_stock_spec needs exactly one of path and text")
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8") if text is None else text)
    if raw.get("schema_version") != 3:
        raise StockPrerenderError(f"unsupported stock schema_version {raw.get('schema_version')!r}")
    r = raw["render"]
    pp = r["postprocess"]
    render = StockRenderConfig(
        provider=str(r["provider"]),
        model_id=str(r["model_id"]),
        voice_persona=str(r["voice_persona"]),
        voice_settings=MappingProxyType(dict(r["voice_settings"])),
        output_format=str(r["output_format"]),
        apply_text_normalization=str(r["apply_text_normalization"]),
        insert_audio_tags=bool(r["insert_audio_tags"]),
        postprocess=PostprocessSpec(
            version=str(pp["version"]),
            trim_leading_silence_to_ms=int(pp["trim_leading_silence_to_ms"]),
            trim_trailing_silence_to_ms=int(pp["trim_trailing_silence_to_ms"]),
            silence_threshold_dbfs=float(pp["silence_threshold_dbfs"]),
            loudness_normalization=str(pp["loudness_normalization"]),
        ),
    )
    if render.output_format != "pcm_16000":
        raise StockPrerenderError(f"stock output_format must be pcm_16000, got {render.output_format!r}")
    if render.postprocess.loudness_normalization != "none":
        raise StockPrerenderError("postprocess pp1 has loudness_normalization none; other values are not implemented")
    known = {"key", "text", "used_by", "label_as", "est_s", "allow", "enabled_in", "fact", "fast_path", "per_seed", "rendered"}
    lines: dict[str, StockLine] = {}
    for u in raw["utterances"]:
        unknown = set(u) - known
        if unknown:
            raise StockPrerenderError(f"stock line {u.get('key')!r} has unknown keys {sorted(unknown)}")
        key = str(u["key"])
        if key in lines:
            raise StockPrerenderError(f"duplicate stock key {key!r}")
        lines[key] = StockLine(
            key=key,
            text=str(u["text"]),
            label_as=u["label_as"],
            allow=frozenset(u.get("allow") or ()),
            enabled_in=tuple(u["enabled_in"]),
            fast_path=bool(u.get("fast_path", False)),
            fact=u.get("fact"),
            used_by=tuple(u.get("used_by") or ()),
            est_s=u.get("est_s"),
            per_seed=bool(u.get("per_seed", False)),
            rendered=MappingProxyType(dict(u.get("rendered") or {})),
        )
    return StockSpec(render=render, lines=MappingProxyType(lines))


# =============================================================================================
# TTS backends
# =============================================================================================


@dataclass(frozen=True)
class TTSAudio:
    """One synthesized line (satisfies ``tau2.domains.calc.interfaces.TTSResult``)."""

    text: str
    pcm16k: bytes
    sample_rate: int
    char_start_ms: tuple[float, ...]
    char_end_ms: tuple[float, ...]
    first_audio_ms: float
    total_ms: float
    model_id: str
    voice_id: Optional[str]
    seed: Optional[int]
    streamed: bool = False  # set by a streamed synthesis (tts_stream.TTSStream)
    fallback: Optional[str] = None  # why the non-streaming call replaced a failed stream, else None


class FakeTTS:
    """Deterministic offline TTS for tests and the offline smoke (no network, no key).

 Audio is a seeded sum of tones, 60 ms per character, with 150 ms of leading and 200 ms of
 trailing silence so post-processing trims are exercised. Same text, voice, model and seed give the
 same bytes. ``calls`` counts syntheses so cache hits are observable; ``fail_times`` makes the first
 n calls raise to exercise retries.
 """

    def __init__(self, *, ms_per_char: float = 60.0, lead_ms: float = 150.0, trail_ms: float = 200.0, fail_times: int = 0) -> None:
        self.ms_per_char = ms_per_char
        self.lead_ms = lead_ms
        self.trail_ms = trail_ms
        self.fail_times = fail_times
        self.calls: list[tuple[str, Optional[int]]] = []

    def synthesize(self, text: str, config: ElevenLabsTTSConfig, *, with_timestamps: bool = True) -> TTSAudio:
        self.calls.append((text, config.seed))
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("FakeTTS scripted failure")
        sr = SAMPLE_RATE
        seed_material = f"{text}|{config.voice_id}|{config.model_id}|{config.seed}".encode()
        rng = np.random.default_rng(int(hashlib.sha256(seed_material).hexdigest()[:8], 16))
        n_lead = int(sr * self.lead_ms / 1000)
        n_body = max(1, int(sr * self.ms_per_char * len(text) / 1000))
        n_trail = int(sr * self.trail_ms / 1000)
        t = np.arange(n_body) / sr
        freqs = rng.uniform(120.0, 320.0, size=3)
        body = sum(np.sin(2 * math.pi * f * t) for f in freqs) / 3.0
        body = (body * 8000.0).astype(np.int16)
        pcm = np.concatenate([np.zeros(n_lead, np.int16), body, np.zeros(n_trail, np.int16)]).astype("<i2").tobytes()
        starts = tuple(self.lead_ms + i * self.ms_per_char for i in range(len(text)))
        ends = tuple(s + self.ms_per_char for s in starts)
        return TTSAudio(text, pcm, sr, starts, ends, 0.0, 0.0, config.model_id, config.voice_id, config.seed)


class ElevenLabsTTSBackend:
    """ElevenLabs ``convert_with_timestamps`` at pcm_16000.

 Billed: construct it only in a live run with ``ELEVENLABS_API_KEY`` set. Tests use ``FakeTTS``.
 """

    def __init__(self, api_key: Optional[str] = None, *, output_format: str = "pcm_16000", apply_text_normalization: str = "auto", client: Any = None) -> None:
        if output_format != "pcm_16000":
            raise ValueError("the user's TTS output must be pcm_16000")
        self._api_key = api_key
        self._client = client
        self.output_format = output_format
        self.apply_text_normalization = apply_text_normalization

    def _get_client(self) -> Any:
        if self._client is None:
            key = self._api_key or os.getenv("ELEVENLABS_API_KEY")
            if not key:
                raise StockPrerenderError("ELEVENLABS_API_KEY is not set")
            from elevenlabs import ElevenLabs

            self._client = ElevenLabs(api_key=key, timeout=10.0)  # bounded: never the SDK's 240 s default
        return self._client

    def stream(self, text: str, config: ElevenLabsTTSConfig, *, with_timestamps: bool = True) -> Any:
        """Start a streamed synthesis (``stream_with_timestamps``, pcm_16000) and return its ``TTSStream`` at once.

 ``synthesize`` is unchanged and never streams (stock lines and speech inserts keep using it). One failed
 stream before any audio was read falls back to ``synthesize`` once."""
        if not config.voice_id:
            raise StockPrerenderError("ElevenLabs synthesis needs a voice_id")
        from tau2.desktop.tts_stream import TTSStream, elevenlabs_chunks

        return TTSStream(
            elevenlabs_chunks(
                self._get_client(), text, config,
                output_format=self.output_format, apply_text_normalization=self.apply_text_normalization,
            ),
            text, model_id=config.model_id, voice_id=config.voice_id, seed=config.seed,
            fallback=lambda: self.synthesize(text, config, with_timestamps=with_timestamps),
            with_timestamps=with_timestamps,
        )

    def synthesize(self, text: str, config: ElevenLabsTTSConfig, *, with_timestamps: bool = True) -> TTSAudio:
        if not config.voice_id:
            raise StockPrerenderError("ElevenLabs synthesis needs a voice_id")
        from elevenlabs.types import VoiceSettings as ElevenLabsVoiceSettings

        vs = config.voice_settings
        if isinstance(vs, Mapping):
            vs = ElevenLabsVoiceSettings(**vs)
        t0 = time.perf_counter()
        resp = self._get_client().text_to_speech.convert_with_timestamps(
            config.voice_id,
            text=text,
            model_id=config.model_id,
            output_format=self.output_format,
            voice_settings=vs,
            seed=config.seed,
            apply_text_normalization=self.apply_text_normalization,
        )
        total_ms = (time.perf_counter() - t0) * 1000.0
        pcm = base64.b64decode(resp.audio_base_64)
        al = resp.alignment
        starts = tuple(float(s) * 1000.0 for s in (al.character_start_times_seconds if al else ()))
        ends = tuple(float(s) * 1000.0 for s in (al.character_end_times_seconds if al else ()))
        return TTSAudio(text, pcm, SAMPLE_RATE, starts, ends, total_ms, total_ms, config.model_id, config.voice_id, config.seed)


# =============================================================================================
# Fish Audio Drama 3, local (fish_drama3/README.md "The proposed backend")
# =============================================================================================

_BREAK_PUNCT = set(",;:.!?")


def _resample_to_16k(pcm: bytes, sr: int) -> bytes:
    """PCM16 mono at ``sr`` to PCM16 mono at 16 kHz (polyphase; 44.1 kHz uses up 160, down 441)."""
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    if sr != SAMPLE_RATE and x.size:
        from scipy.signal import resample_poly

        g = gcd(SAMPLE_RATE, sr)
        x = resample_poly(x, SAMPLE_RATE // g, sr // g)
    return np.clip(np.round(x), -32768, 32767).astype("<i2").tobytes()


def _char_weight(c: str) -> float:
    if c.isdigit():
        return 2.2  # "7" is spoken as a whole word
    if c.isalpha():
        return 1.0
    if c.isspace():
        return 0.5
    return 0.2  # apostrophes, hyphens, quotes, punctuation inside a spoken stretch


def _spread(n_from: int, n_to: int, t0: float, t1: float, text: str, starts: list, ends: list) -> None:
    """Share [t0, t1] among text[n_from:n_to] by character weight."""
    if n_to <= n_from:
        return
    w = np.array([_char_weight(c) for c in text[n_from:n_to]], dtype=np.float64)
    edges = t0 + (t1 - t0) * np.concatenate([[0.0], np.cumsum(w) / w.sum()])
    for k in range(n_to - n_from):
        starts[n_from + k], ends[n_from + k] = float(edges[k]), float(edges[k + 1])


def estimate_char_times(
    text: str,
    pcm16k: bytes,
    *,
    sr: int = SAMPLE_RATE,
    hop_ms: float = 10.0,
    min_pause_ms: float = 150.0,
    floor_dbfs: float = -45.0,
    below_peak_db: float = 35.0,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """One (start_ms, end_ms) per character of ``text`` on ``pcm16k``, pause anchored and weight proportional.

 Energy in 10 ms frames finds where speech starts and ends and every internal pause of ``min_pause_ms`` or more;
 the pauses are matched, in order, to the text's punctuation breaks; inside each spoken stretch characters share
 the time by weight (``_char_weight``); trailing punctuation sits at the end of speech. Always one pair per
 character; Drama 3 returns no alignment, so these are estimates.
 """
    n = len(text)
    if n == 0:
        return (), ()
    x = np.frombuffer(pcm16k, dtype="<i2").astype(np.float64) / 32768.0
    hop = max(1, int(sr * hop_ms / 1000.0))
    n_frames = max(1, x.size // hop)
    frames = x[: n_frames * hop].reshape(n_frames, hop) if x.size >= hop else x.reshape(1, -1)
    if frames.size == 0:
        return tuple([0.0] * n), tuple([0.0] * n)
    rms_db = 20.0 * np.log10(np.sqrt(np.mean(frames**2, axis=1)) + 1e-9)
    thr = max(floor_dbfs, float(rms_db.max()) - below_peak_db)
    voiced = np.nonzero(rms_db > thr)[0]
    if voiced.size == 0:
        t = x.size * 1000.0 / sr
        starts, ends = [0.0] * n, [0.0] * n
        _spread(0, n, 0.0, t, text, starts, ends)
        return tuple(starts), tuple(ends)
    on_ms, off_ms = voiced[0] * hop_ms, (voiced[-1] + 1) * hop_ms

    # internal pauses: runs of unvoiced frames between the first and last voiced frame
    gaps = np.diff(voiced)
    pauses = [((voiced[i] + 1) * hop_ms, voiced[i + 1] * hop_ms) for i in np.nonzero(gaps * hop_ms > min_pause_ms)[0]]

    # text breaks: a punctuation mark followed by whitespace; the break covers the mark and the spaces after it
    breaks = []  # (first index of the break, first index after it)
    i = 0
    while i < n:
        if text[i] in _BREAK_PUNCT and i + 1 < n and text[i + 1].isspace():
            j = i + 1
            while j < n and text[j].isspace():
                j += 1
            if j < n:
                breaks.append((i, j))
            i = j
        else:
            i += 1

    # spoken span: from the first alphanumeric character to the last one
    alnum = [k for k, c in enumerate(text) if c.isalnum()]
    a, b = (alnum[0], alnum[-1] + 1) if alnum else (0, n)
    breaks = [(p, q) for p, q in breaks if a < p < b]

    # match pauses to breaks in order: the longest pauses win when there are more pauses than breaks,
    # and each pause takes the break whose weight-proportional time is closest to its middle
    if len(pauses) > len(breaks):
        keep = sorted(sorted(range(len(pauses)), key=lambda k: pauses[k][0] - pauses[k][1])[: len(breaks)])
        pauses = [pauses[k] for k in keep]
    cw = np.concatenate([[0.0], np.cumsum([_char_weight(c) for c in text[a:b]])])

    def prop_ms(idx: int) -> float:
        return on_ms + (off_ms - on_ms) * cw[idx - a] / cw[-1]

    matched, lo = [], 0
    for p0, p1 in pauses:
        mid = (p0 + p1) / 2.0
        cands = [k for k in range(lo, len(breaks)) if len(breaks) - k >= len(pauses) - len(matched)]
        if not cands:
            break
        k = min(cands, key=lambda k: abs(prop_ms(breaks[k][0]) - mid))
        matched.append((breaks[k], (p0, p1)))
        lo = k + 1

    starts, ends = [on_ms] * n, [on_ms] * n
    seg_from, t_from = a, on_ms
    for (p, q), (p0, p1) in matched:
        _spread(seg_from, p, t_from, p0, text, starts, ends)  # spoken stretch before the pause
        _spread(p, q, p0, p1, text, starts, ends)  # the mark and its spaces span the pause
        seg_from, t_from = q, p1
    _spread(seg_from, b, t_from, off_ms, text, starts, ends)
    for k in range(b, n):  # trailing punctuation ends with the speech
        starts[k], ends[k] = off_ms, off_ms
    return tuple(round(s, 3) for s in starts), tuple(round(e, 3) for e in ends)


class FishLocalTTSBackend:
    """Fish Audio Drama 3 on a local SGLang-Omni server (``POST /v1/audio/speech``), returned as pcm_16000.

 Not billed (local GPU). ``config.voice_id`` names a reference in ``voices_dir``: ``<name>.wav`` plus
 ``<name>.txt`` (its transcript); the server must allow that directory (serve.sh does). ``stream=True`` reads the
 raw PCM stream so ``first_audio_ms`` is the real time to first audio; ``synthesize`` still returns the line whole,
 as ElevenLabs lines are. ``stream`` is the streamed path ``user.tts.streaming`` uses: audio enters
 the user's queue as it arrives, sentence by sentence, with character times estimated per sentence once that
 sentence's audio is in (``fish_local_chunks``). Character times are estimated (``estimate_char_times``). Drama 3
 refuses ``seed`` (HTTP 400), so ``config.seed`` is kept in ``TTSAudio`` for the record and never sent.
 """

    alignment_source = "estimated"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8870",
        *,
        voices_dir: Union[str, Path],
        stream: bool = True,
        timeout_s: float = 30.0,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        top_k: Optional[int] = None,
        client: Any = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.voices_dir = Path(voices_dir)
        self.stream_pcm = stream  # read the server's PCM stream (was ``self.stream``, now the method below)
        self.timeout_s = timeout_s
        self.sampling = {
            k: v for k, v in (("temperature", temperature), ("top_p", top_p), ("top_k", top_k)) if v is not None
        }
        self._client = client
        self._refs: dict[str, dict] = {}

    def _get_client(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.Client(timeout=self.timeout_s)  # bounded, like the ElevenLabs client
        return self._client

    def health(self, *, timeout_s: float = 3.0) -> tuple[bool, str]:
        """``GET {base_url}/health``: (True, "200") when the server answers 200, else (False, why)."""
        try:
            r = self._get_client().get(f"{self.base_url}/health", timeout=timeout_s)
        except Exception as e:  # noqa: BLE001 - a refused connection or a timeout is the answer
            return False, f"{type(e).__name__}: {e}"
        return r.status_code == 200, f"HTTP {r.status_code}"

    def _reference(self, voice_id: str) -> dict:
        if voice_id not in self._refs:
            wav, txt = self.voices_dir / f"{voice_id}.wav", self.voices_dir / f"{voice_id}.txt"
            if not (wav.is_file() and txt.is_file()):
                raise StockPrerenderError(f"Fish voice {voice_id!r} needs {wav} and {txt}")
            self._refs[voice_id] = {"audio_path": str(wav), "text": txt.read_text(encoding="utf-8").strip()}
        return self._refs[voice_id]

    def synthesize(self, text: str, config: ElevenLabsTTSConfig, *, with_timestamps: bool = True) -> TTSAudio:
        if not config.voice_id:
            raise StockPrerenderError("Fish synthesis needs a voice_id (a reference name in voices_dir)")
        body = {
            "input": text,
            "references": [self._reference(config.voice_id)],
            "stream": self.stream_pcm,
            "response_format": "pcm" if self.stream_pcm else "wav",
            **self.sampling,
        }  # never "seed": Drama 3 answers HTTP 400
        url = f"{self.base_url}/v1/audio/speech"
        client = self._get_client()
        t0 = time.perf_counter()
        first_ms = None
        if self.stream_pcm:
            buf = bytearray()
            with client.stream("POST", url, json=body) as r:
                if r.status_code != 200:
                    r.read()
                    raise StockPrerenderError(f"Fish TTS HTTP {r.status_code}: {r.text[:300]}")
                sr = int(r.headers.get("X-Sample-Rate", "0") or 0)
                for chunk in r.iter_bytes():
                    if chunk and first_ms is None:
                        first_ms = (time.perf_counter() - t0) * 1000.0
                    buf.extend(chunk)
            pcm_native = bytes(buf[: len(buf) - len(buf) % 2])
        else:
            r = client.post(url, json=body)
            if r.status_code != 200:
                raise StockPrerenderError(f"Fish TTS HTTP {r.status_code}: {r.text[:300]}")
            with wave.open(io.BytesIO(r.content)) as w:
                if w.getnchannels() != 1 or w.getsampwidth() != 2:
                    raise StockPrerenderError("Fish TTS returned a WAV that is not PCM16 mono")
                sr, pcm_native = w.getframerate(), w.readframes(w.getnframes())
        total_ms = (time.perf_counter() - t0) * 1000.0
        if sr <= 0 or not pcm_native:
            raise StockPrerenderError(f"Fish TTS returned no audio for {text!r} (sample rate {sr})")
        pcm = _resample_to_16k(pcm_native, sr)
        starts, ends = estimate_char_times(text, pcm) if with_timestamps else ((), ())
        return TTSAudio(
            text, pcm, SAMPLE_RATE, starts, ends, first_ms if first_ms is not None else total_ms,
            total_ms, config.model_id, config.voice_id, config.seed,
        )

    def stream(self, text: str, config: ElevenLabsTTSConfig, *, with_timestamps: bool = True) -> Any:
        """Start a streamed synthesis and return its ``TTSStream`` at once (the ElevenLabs ``stream`` contract).

 The line goes to the server one sentence at a time (``split_stream_pieces``); each sentence's PCM is resampled
 to 16 kHz as it arrives and pushed, then its estimated character times. A failed stream before any audio was
 read falls back to ``synthesize`` once."""
        if not config.voice_id:
            raise StockPrerenderError("Fish synthesis needs a voice_id (a reference name in voices_dir)")
        from tau2.desktop.tts_stream import TTSStream

        ref = self._reference(config.voice_id)
        return TTSStream(
            fish_local_chunks(self._get_client(), f"{self.base_url}/v1/audio/speech", text, ref, self.sampling),
            text, model_id=config.model_id, voice_id=config.voice_id, seed=config.seed,
            fallback=lambda: self.synthesize(text, config, with_timestamps=with_timestamps),
            with_timestamps=with_timestamps,
        )


_SENT_END = re.compile(r"(?<=[.!?])\s+")


def split_stream_pieces(text: str, min_chars: int = 24) -> list[str]:
    """``text`` cut after sentence ends into pieces that concatenate back to ``text`` exactly (the spaces stay
 with the piece before them); a piece shorter than ``min_chars`` joins the next one."""
    pieces, start = [], 0
    for m in _SENT_END.finditer(text):
        if m.end() - start >= min_chars and m.end() < len(text):
            pieces.append(text[start:m.end()])
            start = m.end()
    if start < len(text) or not pieces:
        pieces.append(text[start:])
    return pieces


class _StreamResampler:
    """Native-rate PCM16 chunks to 16 kHz, incrementally: the whole piece is resampled on every feed and only
 output older than a filter margin is released, so the joined output equals ``_resample_to_16k`` of the whole."""

    MARGIN = 64  # output samples held back until more input (or the end) fixes them

    def __init__(self, sr: int) -> None:
        self.sr = sr
        self._raw = bytearray()
        self._out = 0  # output samples released

    def _full(self) -> np.ndarray:
        n = len(self._raw) - len(self._raw) % 2
        return np.frombuffer(_resample_to_16k(bytes(self._raw[:n]), self.sr), dtype="<i2")

    def feed(self, chunk: bytes) -> bytes:
        self._raw.extend(chunk)
        y = self._full()
        upto = max(self._out, len(y) - self.MARGIN)
        out = y[self._out:upto].tobytes()
        self._out = upto
        return out

    def finish(self) -> bytes:
        y = self._full()
        out = y[self._out:].tobytes()
        self._out = len(y)
        return out


def fish_local_chunks(client: Any, url: str, text: str, reference: dict, sampling: Mapping) -> Any:
    """A ``TTSStream`` source over the local Drama 3 server: per sentence piece, the 16 kHz audio as it
 arrives, then ``{"chars": piece, "starts_ms", "ends_ms"}`` estimated on that piece's audio and offset to the line."""

    def source():
        offset_ms = 0.0
        for piece in split_stream_pieces(text):
            say = piece.strip()
            pcm = bytearray()
            if say:
                body = {"input": say, "references": [reference], "stream": True, "response_format": "pcm", **sampling}
                with client.stream("POST", url, json=body) as r:
                    if r.status_code != 200:
                        r.read()
                        raise StockPrerenderError(f"Fish TTS HTTP {r.status_code}: {r.text[:300]}")
                    sr = int(r.headers.get("X-Sample-Rate", "0") or 0)
                    if sr <= 0:
                        raise StockPrerenderError("Fish TTS stream has no X-Sample-Rate")
                    rs = _StreamResampler(sr)
                    for chunk in r.iter_bytes():
                        out = rs.feed(chunk)
                        if out:
                            pcm.extend(out)
                            yield {"audio": out}
                    tail = rs.finish()
                    if tail:
                        pcm.extend(tail)
                        yield {"audio": tail}
            starts, ends = estimate_char_times(piece, bytes(pcm)) if pcm else ((0.0,) * len(piece), (0.0,) * len(piece))
            yield {"chars": piece, "starts_ms": [offset_ms + s for s in starts], "ends_ms": [offset_ms + e for e in ends]}
            offset_ms += len(pcm) / 2 * 1000.0 / SAMPLE_RATE

    return source
