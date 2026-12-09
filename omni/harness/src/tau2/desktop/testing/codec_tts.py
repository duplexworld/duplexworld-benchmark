# CodecTTS and CodecDecoder, placeholder speech whose words a mock agent can hear back (C-2 hearing "codec")
"""Placeholder speech that carries its text (harness C-2: hearing ``codec``, "keys decoded from placeholder
speech", HARNESS Section 6).

``CodecTTS`` is a TTS backend with the ``FakeTTS`` interface (``synthesize(text, config, *,
with_timestamps) -> TTSAudio``). Every character becomes one 20 ms tone (320 samples at 16 kHz) whose
frequency sits exactly on an FFT bin of a 320-sample window, starting at its peak (a cosine), so the onset
is sample exact after the StockBank's pp1 trim. Lead and trail silence are 40 ms and 80 ms (what pp1 keeps).
Character times are exact, so the metrics' TTS alignment path sees real alignments.

``CodecDecoder`` is what a mock agent uses to hear the user: it is fed the 16 kHz stream it receives on the
wire and emits ``HeardUtterance(text, t_start, t_end)`` when a line ends (one silent segment). Text comes
back lower case, which is all the mocks match on.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np

from tau2.desktop.tts import TTSAudio

__all__ = ["CodecTTS", "CodecDecoder", "HeardUtterance", "SEGMENT_SAMPLES", "codec_pcm"]

SR = 16000
CHAR_MS = 20.0
SEGMENT_SAMPLES = int(SR * CHAR_MS / 1000)  # 320
LEAD_MS = 40.0
TRAIL_MS = 80.0
AMPLITUDE = 9000.0
ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789 .,!?'-:;\"$%"
_UNKNOWN = "?"
_BIN0 = 8
_BIN_STEP = 3
_ONSET_ABS = 1500  # a codec segment starts at full amplitude
_SILENT_RMS = 400.0


def _symbol(ch: str) -> int:
    ch = ch.lower()
    return ALPHABET.index(ch) if ch in ALPHABET else ALPHABET.index(_UNKNOWN)


def _tone(sym: int) -> np.ndarray:
    k = _BIN0 + _BIN_STEP * sym
    n = np.arange(SEGMENT_SAMPLES)
    return AMPLITUDE * np.cos(2.0 * math.pi * k * n / SEGMENT_SAMPLES)


_TONES = [_tone(i) for i in range(len(ALPHABET))]


def codec_pcm(text: str) -> bytes:
    """The PCM16 body for ``text`` (no lead or trail silence)."""
    if not text:
        return b""
    body = np.concatenate([_TONES[_symbol(ch)] for ch in text])
    return np.round(body).astype("<i2").tobytes()


class CodecTTS:
    """A ``FakeTTS``-compatible backend whose audio encodes the text (see the module docstring)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Optional[int]]] = []

    def synthesize(self, text: str, config: Any, *, with_timestamps: bool = True) -> TTSAudio:
        self.calls.append((text, getattr(config, "seed", None)))
        lead = np.zeros(int(SR * LEAD_MS / 1000), dtype="<i2").tobytes()
        trail = np.zeros(int(SR * TRAIL_MS / 1000), dtype="<i2").tobytes()
        pcm = lead + codec_pcm(text) + trail
        starts = tuple(LEAD_MS + i * CHAR_MS for i in range(len(text)))
        ends = tuple(s + CHAR_MS for s in starts)
        return TTSAudio(
            text,
            pcm,
            SR,
            starts,
            ends,
            0.0,
            0.0,
            getattr(config, "model_id", "codec"),
            getattr(config, "voice_id", None),
            getattr(config, "seed", None),
        )


@dataclass(frozen=True)
class HeardUtterance:
    """One user line the mock heard: decoded text and its stream sample span mapped to arrival time."""

    text: str
    sample_start: int
    sample_end: int
    t_end: float  # arrival time of the packet that completed the closing silent segment


class CodecDecoder:
    """Streaming decoder of ``CodecTTS`` audio (see the module docstring)."""

    def __init__(self) -> None:
        self._buf = np.zeros(0, dtype=np.float64)
        self._base = 0  # stream index of _buf[0]
        self._onset: Optional[int] = None  # stream index of the current line's first segment
        self._chars: list[str] = []
        self.heard: list[HeardUtterance] = []
        self.voiced = False

    @property
    def samples_seen(self) -> int:
        return self._base + len(self._buf)

    def feed(self, pcm: bytes, t_arrival: float) -> list[HeardUtterance]:
        """Feed received PCM16; returns the lines that ended inside it."""
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
        self._buf = np.concatenate([self._buf, x])
        out: list[HeardUtterance] = []
        while True:
            if self._onset is None:
                loud = np.nonzero(np.abs(self._buf) > _ONSET_ABS)[0]
                if loud.size == 0:
                    # keep nothing: silence carries no onset
                    self._base += len(self._buf)
                    self._buf = self._buf[:0]
                    self.voiced = False
                    return out
                i = int(loud[0])
                self._onset = self._base + i
                self._base += i
                self._buf = self._buf[i:]
                self._chars = []
                self.voiced = True
            if len(self._buf) < SEGMENT_SAMPLES:
                return out
            seg = self._buf[:SEGMENT_SAMPLES]
            rms = float(np.sqrt(np.mean(seg * seg)))
            if rms < _SILENT_RMS:
                start = self._onset
                end = self._base
                utt = HeardUtterance("".join(self._chars), start, end, t_arrival)
                self.heard.append(utt)
                out.append(utt)
                self._onset = None
                self.voiced = False
                self._base += SEGMENT_SAMPLES
                self._buf = self._buf[SEGMENT_SAMPLES:]
                continue
            spec = np.abs(np.fft.rfft(seg))
            k = int(np.argmax(spec))
            sym = int(round((k - _BIN0) / _BIN_STEP))
            self._chars.append(ALPHABET[sym] if 0 <= sym < len(ALPHABET) else _UNKNOWN)
            self._base += SEGMENT_SAMPLES
            self._buf = self._buf[SEGMENT_SAMPLES:]

    def partial(self) -> str:
        """Text of the line being heard now (empty when the user is silent)."""
        return "".join(self._chars) if self._onset is not None else ""
