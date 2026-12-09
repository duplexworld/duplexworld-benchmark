# speech activity on a clean channel, and interval helpers shared by every metric
"""Energy VAD and interval algebra.

The energy rule is valid only because both clean channels are digitally silent between words; a world
whose channels carry a noise bed needs a model VAD (Silero) instead. That check is open (README, "Open").
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from .params import VAD


def segments_from_db(db: np.ndarray, frame_s: float, on_dbfs: float, bridge_s: float, min_s: float) -> list:
    on = db > on_dbfs
    segs, start = [], None
    for i, v in enumerate(on):
        if v and start is None:
            start = i * frame_s
        elif not v and start is not None:
            segs.append([start, i * frame_s]); start = None
    if start is not None:
        segs.append([start, len(on) * frame_s])
    out: list = []
    for s in segs:
        if out and s[0] - out[-1][1] < bridge_s:
            out[-1][1] = s[1]
        else:
            out.append(list(s))
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a >= min_s - 1e-9]


def wav_db(path: Path, frame_s: float) -> np.ndarray:
    with wave.open(str(path)) as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    if ch > 1:
        x = x.reshape(-1, ch).mean(1)
    n = int(round(sr * frame_s))
    if len(x) < n:
        return np.zeros(0)
    fr = x[: len(x) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((fr ** 2).mean(1)) / 32768 + 1e-12)


def vad(path: Path, p: dict = VAD, offset: float = 0.0) -> list:
    if not Path(path).exists():
        return []
    segs = segments_from_db(wav_db(path, p["frame_s"]), p["frame_s"], p["on_dbfs"], p["bridge_s"], p["min_s"])
    return [(round(a + offset, 3), round(b + offset, 3)) for a, b in segs]


def merge(segs: list, gap: float) -> list:
    out: list = []
    for a, b in sorted(segs):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(s) for s in out]


def seg_at(segs: list, t: float):
    for a, b in segs:
        if a <= t < b:
            return (a, b)
    return None


def active(segs: list, t: float) -> bool:
    return seg_at(segs, t) is not None


def overlap(a_segs: list, b_segs: list) -> float:
    tot = 0.0
    for a0, a1 in a_segs:
        for b0, b1 in b_segs:
            tot += max(0.0, min(a1, b1) - max(a0, b0))
    return tot


def any_in(segs: list, t0: float, t1: float) -> bool:
    """Some speech of ``segs`` in [t0, t1]."""
    return any(a < t1 and b > t0 for a, b in segs)


def audible_onset(U: list, t_ref: float, win=(-0.3, 1.0)):
    """The first talkspurt onset in [t_ref + win[0], t_ref + win[1]], else None."""
    c = [a for a, _ in U if t_ref + win[0] <= a <= t_ref + win[1]]
    return min(c) if c else None


def next_onset(segs: list, t: float, strict: bool = True):
    return min((a for a, _ in segs if (a > t if strict else a >= t)), default=None)
