# agent ASR product, the ASR backend contract and the scripted FakeASR (METRICS 1.6; harness C-2)
"""Agent words and VAD for every speech metric (METRICS 1.6), in samples of ``audio/agent_played_24k.wav``.

Agent words come from offline ASR plus alignment of the PLAYED audio, never from Gemini's own transcript
(brief R-5). The product is ``D/post/agent_asr.json``::

 {"asr": <label>, "backend_id": str, "scripted": bool, "vad_model": str,
 "time_base": "samples:agent_played_24k", "sample_rate": 24000,
 "words": [{"w", "s0", "s1", "conf"}], "vad": [[s0, s1],...]}

Backends implement ``tau2.domains.calc.interfaces.ASRBackend`` (``transcribe(calc_dir, *, channel)``).
``FakeASR`` is the offline backend of harness C-2: it builds the product from a mock script and labels
every value it feeds "scripted ASR" (RV6 #9). No real backend ships here (see the package notes).
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tau2.metrics.calc.errors import RecordError
from tau2.metrics.calc.record import AudioIndex, read_json, read_jsonl

PathLike = Union[str, Path]
AGENT_CHANNEL = "agent_played_24k"
AGENT_SR = 24000
SCRIPTED_LABEL = "scripted ASR (harness C-2 FakeASR)"
WORD_TAIL_SAMPLES = 480  # 20 ms gap after each scripted word at 24 kHz, as the synthetic runs place words


@dataclass(frozen=True)
class AsrWord:
    """One word in samples of its channel (``interfaces.ASRWord``)."""

    w: str
    s0: int
    s1: int
    conf: Optional[float] = None


@dataclass(frozen=True)
class AsrProduct:
    """Content of ``post/agent_asr.json`` (``interfaces.ASRResult``)."""

    channel: str
    sample_rate: int
    words: tuple[AsrWord, ...]
    vad_segments: tuple[tuple[int, int], ...]
    backend_id: str
    scripted: bool
    vad_model: str = "silero"
    label: Optional[str] = None

    def to_json(self) -> dict[str, Any]:
        return {
            "asr": self.label or (SCRIPTED_LABEL if self.scripted else self.backend_id),
            "backend_id": self.backend_id,
            "scripted": self.scripted,
            "vad_model": self.vad_model,
            "time_base": f"samples:{self.channel}",
            "sample_rate": self.sample_rate,
            "words": [
                {"w": w.w, "s0": w.s0, "s1": w.s1, "conf": w.conf}
                for w in sorted(self.words, key=lambda x: (x.s0, x.s1))
            ],
            "vad": [list(s) for s in sorted(self.vad_segments)],
        }


@dataclass(frozen=True)
class ScriptedUtterance:
    """One agent utterance of a mock script, placed either on ``t_mono`` or in samples.

 Exactly one of ``(t_start, t_end)`` or ``(s_start, s_end)`` is set; ``conf`` is the word confidence.
 """

    text: str
    t_start: Optional[float] = None
    t_end: Optional[float] = None
    s_start: Optional[int] = None
    s_end: Optional[int] = None
    conf: float = 0.97

    def __post_init__(self) -> None:
        on_t = self.t_start is not None and self.t_end is not None
        on_s = self.s_start is not None and self.s_end is not None
        if on_t == on_s:
            raise ValueError(
                "ScriptedUtterance needs exactly one of (t_start, t_end) or (s_start, s_end)"
            )
        if not self.text.split():
            raise ValueError("ScriptedUtterance text has no words")


@dataclass
class FakeASR:
    """Scripted ASR (harness C-2): words spread evenly over each utterance's played span.

 Placement matches the synthetic runs (``make_synthetic_runs.Ep.say``): with ``sa, sb`` the span in
 samples and ``step = (sb - sa) / n_words``, word i covers ``[int(sa + i*step), int(sa + (i+1)*step) - 480]``.
 VAD is one segment per utterance (``vad_source="script"``) or the runs of ticks whose
 ``agent.contains_speech`` is true, mapped through ``audio_index.jsonl`` (``vad_source="ticks"``).
 """

    utterances: Sequence[ScriptedUtterance] = field(default_factory=tuple)
    vad_source: str = "script"
    sample_rate: int = AGENT_SR

    def __post_init__(self) -> None:
        if self.vad_source not in ("script", "ticks"):
            raise ValueError(
                f"vad_source must be 'script' or 'ticks', not {self.vad_source!r}"
            )

    @property
    def backend_id(self) -> str:
        return "fake_asr:scripted"

    @property
    def scripted(self) -> bool:
        return True

    def transcribe(
        self, calc_dir: PathLike, *, channel: str = AGENT_CHANNEL
    ) -> AsrProduct:
        if channel != AGENT_CHANNEL:
            raise ValueError(f"FakeASR scripts the agent channel only, not {channel!r}")
        rows, _bad = read_jsonl(
            os.path.join(calc_dir, "audio", "audio_index.jsonl"),
            ("channel", "sample_start", "t_first", "t_end"),
        )
        index = AudioIndex(rows)
        needs_index = (
            any(u.t_start is not None for u in self.utterances)
            or self.vad_source == "ticks"
        )
        if needs_index and not index.has(channel):
            raise RecordError(
                "FakeASR needs audio/audio_index.jsonl rows for the agent channel",
                path=str(calc_dir),
            )
        words: list[AsrWord] = []
        spans: list[tuple[int, int]] = []
        for u in self.utterances:
            if u.t_start is not None:
                sa, sb = (
                    int(round(index.s(channel, u.t_start))),
                    int(round(index.s(channel, u.t_end))),
                )
            else:
                sa, sb = int(u.s_start), int(u.s_end)
            spans.append((sa, sb))
            toks = u.text.split()
            step = (sb - sa) / len(toks)
            for i, w in enumerate(toks):
                words.append(
                    AsrWord(
                        w,
                        int(sa + i * step),
                        int(sa + (i + 1) * step) - WORD_TAIL_SAMPLES,
                        u.conf,
                    )
                )
        if self.vad_source == "script":
            vad = sorted(spans)
        else:
            vad = _vad_from_ticks(calc_dir, index, channel)
        return AsrProduct(
            channel=channel,
            sample_rate=self.sample_rate,
            words=tuple(words),
            vad_segments=tuple(vad),
            backend_id=self.backend_id,
            scripted=True,
            vad_model="scripted",
            label=SCRIPTED_LABEL,
        )


def _vad_from_ticks(
    calc_dir: PathLike, index: AudioIndex, channel: str
) -> list[tuple[int, int]]:
    """Runs of ticks with ``agent.contains_speech`` true, as [sample_start of the first, end of the last)."""
    ticks, _bad = read_jsonl(os.path.join(calc_dir, "ticks.jsonl"), ("tick",))
    out: list[list[int]] = []
    prev_tick = None
    for row in sorted(ticks, key=lambda r: r["tick"]):
        if not (row.get("agent") or {}).get("contains_speech"):
            prev_tick = None
            continue
        ar = index.row_for_tick(channel, row["tick"])
        if ar is None:
            prev_tick = None
            continue
        s0, s1 = int(ar["sample_start"]), int(ar["sample_start"]) + int(ar["n_samples"])
        if out and prev_tick is not None and row["tick"] == prev_tick + 1:
            out[-1][1] = s1
        else:
            out.append([s0, s1])
        prev_tick = row["tick"]
    return [(a, b) for a, b in out]


def write_asr_product(calc_dir: PathLike, product: AsrProduct) -> Path:
    """Write ``post/agent_asr.json`` (canonical JSON, so a re-run is byte-identical)."""
    post = Path(calc_dir) / "post"
    post.mkdir(parents=True, exist_ok=True)
    path = post / "agent_asr.json"
    path.write_text(
        json.dumps(product.to_json(), indent=1, sort_keys=True, ensure_ascii=True)
        + "\n"
    )
    return path


def asr_provenance(raw: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """Label of the ASR product a score used (METRICS 1.6, Section 14 rule 10)."""
    if raw is None:
        return {"available": False, "backend_id": None, "scripted": None, "label": None}
    scripted = (
        bool(raw.get("scripted")) or "scripted" in str(raw.get("asr", "")).lower()
    )
    return {
        "available": True,
        "backend_id": raw.get("backend_id"),
        "scripted": scripted,
        "label": raw.get("asr"),
    }


def ensure_agent_asr(calc_dir: PathLike, backend: Optional[Any]) -> Optional[dict]:
    """Return the agent ASR product, transcribing with ``backend`` when ``post/agent_asr.json`` is absent.

 An existing product is never overwritten: it is part of what a re-score reproduces.
 """
    path = Path(calc_dir) / "post" / "agent_asr.json"
    if path.exists():
        return read_json(path)
    if backend is None:
        return None
    product = backend.transcribe(Path(calc_dir), channel=AGENT_CHANNEL)
    if isinstance(product, AsrProduct):
        write_asr_product(calc_dir, product)
    else:  # any interfaces.ASRResult
        write_asr_product(
            calc_dir,
            AsrProduct(
                channel=product.channel,
                sample_rate=product.sample_rate,
                words=tuple(
                    AsrWord(w.w, int(w.s0), int(w.s1), w.conf) for w in product.words
                ),
                vad_segments=tuple((int(a), int(b)) for a, b in product.vad_segments),
                backend_id=product.backend_id,
                scripted=product.scripted,
            ),
        )
    return read_json(path)
