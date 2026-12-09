# lab copy of harness/src/tau2/desktop/noise_cues.py, unchanged below this header; the harness file is not edited
# background noises a scenario mixes into what the agent hears (ComputerUseWorld N1 cues)
"""A scenario's background noises, mixed into the agent's input tick by tick.

**Plain version.** Some scenarios test whether the assistant can tell its user from a noise in the room: a TV, a
street, a phone ringing. The scenario lists each noise (``noises:``, one per N1 perceptual addition): the sound file,
when it starts (``at_s``, seconds after the call starts), how long it plays (``duration_s``, a short file loops when
``loop: true``) and how loud (``snr_db``: that many dB under the user's nominal speech level). The harness adds it to
the audio the agent receives, exactly like the desktop sound (``tau2.desktop.desktop_audio``), and writes a
``noise_cue`` event when each one starts and ends, with its level, so the scorer knows when it played. The user's own
track (``user_16k``) stays the voice alone; the agent's input as sent is what the record's ``audio_in`` keeps.

**One line:** "The harness plays a stated sound into the call at a stated time and loudness, and writes down that it
did."

The level: the noise's RMS is set to ``REF_SPEECH_DBFS - snr_db`` (the user simulator's speech is about -26 dBFS RMS),
so ``snr_db: 10`` is a noise 10 dB under speech. The mixing reuses ``desktop_audio.mix_pcm16`` (clipped sum). A
switched-off cue (the world's scenario view) has no ``noises`` entry, so nothing plays. Text mode has no audio and
never mixes a noise.
"""

from __future__ import annotations

import hashlib
import math
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

import numpy as np

SAMPLE_RATE = 16000
REF_SPEECH_DBFS = -26.0
EVENT = "noise_cue"

__all__ = ["EVENT", "REF_SPEECH_DBFS", "NoiseCue", "NoisePlan", "NoiseError", "load_pcm16_mono"]


class NoiseError(ValueError):
    """A scenario's noise cannot be played (a missing file, a sha256 that does not match, a bad spec)."""


def load_pcm16_mono(path: Path, rate: int = SAMPLE_RATE) -> np.ndarray:
    """A 16-bit WAV as float32 mono at ``rate`` (channels averaged, linear resampling when the rate differs)."""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise NoiseError(f"{path}: 16-bit PCM WAV only")
        ch, sr, n = w.getnchannels(), w.getframerate(), w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != rate and len(x):
        t_new = np.arange(int(round(len(x) * rate / sr))) / rate
        x = np.interp(t_new, np.arange(len(x)) / sr, x).astype(np.float32)
    return x


def _dbfs(x: np.ndarray) -> float:
    r = float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0
    return 20 * math.log10(r) if r > 0 else -120.0


@dataclass
class NoiseCue:
    id: str
    asset: str
    sha256: str
    at_s: float
    duration_s: float
    snr_db: float
    samples: np.ndarray            # float32, already at its level, ``duration_s`` long
    rms_dbfs: float
    started: bool = False
    ended: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "asset": self.asset, "sha256": self.sha256, "at_s": self.at_s,
                "duration_s": self.duration_s, "snr_db": self.snr_db, "rms_dbfs": round(self.rms_dbfs, 2),
                "ref_speech_dbfs": REF_SPEECH_DBFS}


@dataclass
class NoisePlan:
    cues: list[NoiseCue] = field(default_factory=list)

    @classmethod
    def from_doc(cls, doc: Mapping[str, Any], world_root: Path, rate: int = SAMPLE_RATE) -> "NoisePlan":
        """The plan of a scenario's ``noises`` (paths are under the world folder). Raises NoiseError."""
        out = []
        for i, n in enumerate(doc.get("noises") or []):
            if not isinstance(n, Mapping):
                raise NoiseError(f"noises[{i}] is not a mapping")
            try:
                nid, asset, sha = str(n["id"]), str(n["asset"]), str(n["sha256"])
                at, dur, snr = float(n["at_s"]), float(n["duration_s"]), float(n["snr_db"])
            except (KeyError, TypeError, ValueError) as e:
                raise NoiseError(f"noises[{i}]: {e}") from None
            p = Path(world_root) / asset
            if not p.is_file():
                raise NoiseError(f"noise {nid}: {p} does not exist")
            got = hashlib.sha256(p.read_bytes()).hexdigest()
            if got != sha:
                raise NoiseError(f"noise {nid}: {asset} has sha256 {got}, not {sha}")
            x = load_pcm16_mono(p, rate)
            want = int(round(dur * rate))
            if len(x) == 0:
                raise NoiseError(f"noise {nid}: {asset} is empty")
            if len(x) < want:
                x = np.tile(x, int(math.ceil(want / len(x)))) if n.get("loop") else np.pad(x, (0, want - len(x)))
            x = x[:want].astype(np.float32)
            fade = int(float(n.get("fade_s", 0.05)) * rate)
            if fade > 0 and len(x) > 2 * fade:
                ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
                x[:fade] *= ramp
                x[-fade:] *= ramp[::-1]
            level = _dbfs(x)
            target = REF_SPEECH_DBFS - snr
            gain = 10 ** ((target - level) / 20) if level > -119 else 0.0
            x = np.clip(x * gain, -1.0, 1.0)
            out.append(NoiseCue(nid, asset, sha, at, dur, snr, x, _dbfs(x)))
        return cls(out)

    def __bool__(self) -> bool:
        return bool(self.cues)

    def to_json(self) -> list[dict[str, Any]]:
        return [c.to_json() for c in self.cues]

    def window(self, t_from: float, n_bytes: int, rate: int = SAMPLE_RATE) -> tuple[bytes, list[dict[str, Any]]]:
        """The noise of the ``n_bytes`` of PCM16 starting at call time ``t_from`` (silence where none plays), and
 the start and end events that fall in it: ``{"id", "phase", "t",...}``."""
        n = n_bytes // 2
        acc = np.zeros(n, dtype=np.float32)
        events: list[dict[str, Any]] = []
        s0 = int(round(t_from * rate))
        for c in self.cues:
            a = int(round(c.at_s * rate))
            b = a + len(c.samples)
            lo, hi = max(s0, a), min(s0 + n, b)
            if hi > lo:
                acc[lo - s0:hi - s0] += c.samples[lo - a:hi - a]
                if not c.started:
                    c.started = True
                    events.append(dict(c.to_json(), phase="start", t=lo / rate))
            if c.started and not c.ended and s0 + n >= b:
                c.ended = True
                events.append({"id": c.id, "phase": "end", "t": b / rate})
        pcm = (np.clip(acc, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        return pcm, events
