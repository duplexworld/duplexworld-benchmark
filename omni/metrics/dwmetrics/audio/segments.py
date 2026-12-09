# cutting the agent's track into the turns and windows the audio metrics score
"""Turns and windows from the Timeline.

 turns(tl) the agent's turns (A_T), each at least MOS_MIN_TURN_S long; the MOS predictors score each one.
 windows(tl) turns of at least VOICE_MIN_TURN_S, cut into VOICE_WIN_S windows starting every VOICE_HOP_S (1.5 s, so
 windows overlap by half; hop=VOICE_WIN_S gives the earlier back-to-back cut); a piece shorter than
 VOICE_MIN_TURN_S is dropped. The voice metrics score each window.

Times are on the call clock; load_agent maps them to samples with the Timeline's agent_wav_offset.
"""
from __future__ import annotations

from ..params import MOS_MIN_TURN_S, VOICE_HOP_S, VOICE_MIN_TURN_S, VOICE_WIN_S

SR = 16000


def load_agent(tl, sr: int = SR):
    """The agent track, mono at sr (librosa resamples)."""
    import librosa

    y, _ = librosa.load(tl.agent_wav, sr=sr, mono=True)
    return y


def cut(y, tl, t0: float, t1: float, sr: int = SR):
    a = max(0, int(round((t0 - tl.agent_wav_offset) * sr)))
    b = min(len(y), int(round((t1 - tl.agent_wav_offset) * sr)))
    return y[a:b] if b > a else y[:0]


def turns(tl, min_s: float = MOS_MIN_TURN_S) -> list:
    return [(float(a), float(b)) for a, b in tl.A_T if b - a >= min_s]


def windows(tl, win: float = VOICE_WIN_S, min_turn: float = VOICE_MIN_TURN_S, hop: float = VOICE_HOP_S) -> list:
    """[(turn_index, t0, t1)]; turn_index counts only the turns that qualify (0 = the reference turn)."""
    out, k = [], 0
    for a, b in tl.A_T:
        if b - a < min_turn:
            continue
        t = a
        while b - t >= min_turn:
            out.append((k, round(t, 3), round(min(t + win, b), 3)))
            if t + win >= b:
                break
            t += hop
        k += 1
    return out
