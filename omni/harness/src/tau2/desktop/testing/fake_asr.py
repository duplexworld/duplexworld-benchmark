# scripted ASR for the offline smoke: the metrics FakeASR fed from the mock script and the played audio (C-2 fake_asr)
"""Scripted ASR for V3 (harness C-2 ``fake_asr.py``; VALIDATION Section 2 "Scripted ASR").

``tau2.metrics.calc.asr.FakeASR`` is the scripted backend (labelled ``fake_asr:scripted`` in every value
it feeds). This module builds its script from what actually happened: the mock agent's lines (text and
send time) placed on the spans of ``audio/agent_played_24k.wav`` where the released agent audio is non
zero, so word times come from the played-audio time base (C-28), not from the script's intentions.
"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from tau2.domains.calc.runlog import load_audio_index, t_mono_of_sample
from tau2.metrics.calc.asr import FakeASR, ScriptedUtterance

from .mock_agents import SpokenLine

__all__ = ["played_spans", "scripted_agent_asr", "user_line_alignments"]

_SR = 24000
_GAP_SAMPLES = int(0.1 * _SR)


def played_spans(calc_dir: Path) -> list[tuple[int, int]]:
    """Runs of non-zero samples in ``agent_played_24k.wav`` (gaps under 100 ms are bridged)."""
    path = Path(calc_dir) / "audio" / "agent_played_24k.wav"
    with wave.open(str(path), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    nz = np.nonzero(x)[0]
    if nz.size == 0:
        return []
    spans: list[tuple[int, int]] = []
    start = prev = int(nz[0])
    for i in nz[1:]:
        i = int(i)
        if i - prev > _GAP_SAMPLES:
            spans.append((start, prev + 1))
            start = i
        prev = i
    spans.append((start, prev + 1))
    return spans


def scripted_agent_asr(calc_dir: Path, spoken: Sequence[SpokenLine]) -> FakeASR:
    """A ``FakeASR`` whose utterances are the mock's lines on their played spans.

 Each played span is given to the latest line sent at or before the span's start (mapped to
 ``t_mono`` through ``audio_index.jsonl``); a line whose audio never played is not transcribed.
 """
    lines = sorted(spoken, key=lambda s: s.t_send)
    rows = load_audio_index(Path(calc_dir))
    utts: list[ScriptedUtterance] = []
    used: set[int] = set()
    for sa, sb in played_spans(Path(calc_dir)):
        t = t_mono_of_sample(rows, "agent_played_24k", sa)
        cands = [i for i, s in enumerate(lines) if t is not None and s.t_send <= t + 1e-9 and i not in used]
        if not cands:
            continue
        i = cands[-1]
        used.add(i)
        utts.append(ScriptedUtterance(lines[i].text, s_start=sa, s_end=sb))
    return FakeASR(utterances=tuple(utts), vad_source="script")


def user_line_alignments(stock: Any) -> dict[str, tuple[str, Any]]:
    """TTS character alignments of every rendered stock line, keyed as ``user_line.char_times_ms_ref``
 (``stock:<cache_key>``), for ``score_episode(user_line_alignments=...)`` (METRICS 1.5)."""
    from tau2.metrics.calc.user_time import CharAlignment

    out: dict[str, tuple[str, Any]] = {}
    for key in stock.durations_s():
        utt = stock.get(key)
        if not utt.char_times_ms or not utt.cache_key:
            continue
        # the played times: after the stimulus version's lead-in (F12), clipped to the clip (F2)
        played = getattr(stock, "played_char_times_ms", None)
        chars = played(key) if callable(played) else utt.char_times_ms
        lead = float(getattr(stock, "leadin_ms", 0.0) or 0.0)
        out[f"stock:{utt.cache_key}"] = (
            utt.text,
            CharAlignment.from_char_times_ms(utt.text, chars, utt.duration_ms + lead),
        )
    return out
