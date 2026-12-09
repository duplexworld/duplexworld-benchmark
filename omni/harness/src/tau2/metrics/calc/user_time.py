# played user-line times from TTS alignments, forced-alignment cross-check, fact spans (METRICS 1.5)
"""Every user-line time a metric uses is a played time (METRICS 1.5).

* ``build_user_lines`` places each line's TTS character alignment at the ``user_16k`` sample where the
 line's first chunk was sent (tick of the first chunk plus ``participant_lag_ticks``) and writes
 ``post/user_lines.json`` ``{line_id, key, beat_id, source, words[{w, s0, s1}]}`` in ``user_16k`` samples.
* ``user_time_mismatch`` compares those times with the forced alignment of the known text
 (``post/user_align.json``, same shape); a difference above ``time_base.user_line_crosscheck_tol_ms``
 flags the line ``user_time_mismatch`` (METRICS 1.5, Section 12).
* ``fact_times`` gives a ``user_fact`` its played ``t_on``, ``t_off`` from ``(line_id, span)`` (RV6 #3).
"""

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tau2.metrics.calc.record import AudioIndex

PathLike = Union[str, Path]
USER_CHANNEL = "user_16k"
USER_SR = 16000
# the played alignment of every user line, written by the harness at release (closed input set, F1)
USER_TTS_ALIGNMENTS_FILE = "audio/user_tts_alignments.jsonl"
STOCK_REF_PREFIX = "stock:"


@dataclass(frozen=True)
class CharAlignment:
    """A TTS character alignment (ElevenLabs ``alignment``: characters with start and end seconds)."""

    characters: tuple[str, ...]
    start_s: tuple[float, ...]
    end_s: tuple[float, ...]
    # length of the played clip in seconds when known; voiced ends are clamped to it (F2)
    duration_s: Optional[float] = None

    def __post_init__(self) -> None:
        if not (len(self.characters) == len(self.start_s) == len(self.end_s)):
            raise ValueError(
                "CharAlignment: characters, start_s and end_s differ in length"
            )

    @classmethod
    def from_char_times_ms(
        cls,
        text: str,
        char_times_ms: Sequence[Sequence[float]],
        duration_ms: Optional[float] = None,
        shift_ms: float = 0.0,
    ) -> "CharAlignment":
        """From the StockBank cache form: ``[[start_ms, end_ms],...]`` per character of ``text``.

 ``shift_ms`` moves every time (and the duration) later, for audio played after a lead-in.
 """
        if len(char_times_ms) != len(text):
            raise ValueError(
                "char_times_ms has %d entries for %d characters"
                % (len(char_times_ms), len(text))
            )
        return cls(
            tuple(text),
            tuple((float(a) + shift_ms) / 1000.0 for a, _b in char_times_ms),
            tuple((float(b) + shift_ms) / 1000.0 for _a, b in char_times_ms),
            None if duration_ms is None else (float(duration_ms) + shift_ms) / 1000.0,
        )

    @classmethod
    def from_elevenlabs(cls, d: Mapping[str, Sequence[Any]]) -> "CharAlignment":
        return cls(
            tuple(d["characters"]),
            tuple(float(x) for x in d["character_start_times_seconds"]),
            tuple(float(x) for x in d["character_end_times_seconds"]),
        )


def word_char_spans(text: str) -> list[tuple[str, int, int]]:
    """Whitespace-separated words of ``text`` with their character spans ``[start, end)``."""
    out, i, n = [], 0, len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        j = i
        while j < n and not text[j].isspace():
            j += 1
        out.append((text[i:j], i, j))
        i = j
    return out


def voiced_span(text: str, a: int, b: int) -> tuple[int, int]:
    """Index of the first and last voiced (alphanumeric) character in ``text[a:b]``, else ``(a, b - 1)``."""
    idx = [i for i in range(a, b) if text[i].isalnum()]
    return (idx[0], idx[-1]) if idx else (a, b - 1)


def place_line(
    text: str, alignment: CharAlignment, origin_sample: int, sr: int = USER_SR
) -> list[dict]:
    """Words of one line in samples: origin plus the aligned start of its first and end of its last
 voiced character.

 ElevenLabs times trailing punctuation past the end of the audio (all 39 cached stock lines do; "Okay."
 ends its "." at 743 ms in 587 ms of audio), so a word ends at its last alphanumeric character, and
 no time is later than the clip's duration when the alignment carries it (F2, FD3).
 """
    if "".join(alignment.characters) != text:
        raise ValueError("alignment characters do not spell the line text")
    cap = alignment.duration_s
    words = []
    for w, a, b in word_char_spans(text):
        va, vb = voiced_span(text, a, b)
        t0, t1 = alignment.start_s[va], alignment.end_s[vb]
        if cap is not None:
            t1 = min(t1, cap)
            t0 = min(t0, t1)
        words.append(
            {
                "w": w,
                "s0": int(origin_sample + round(t0 * sr)),
                "s1": int(origin_sample + round(t1 * sr)),
            }
        )
    return words


def build_user_lines(
    events: Sequence[Mapping[str, Any]],
    audio: AudioIndex,
    participant_lag_ticks: int,
    alignments: Mapping[str, tuple[str, CharAlignment]],
) -> dict[str, Any]:
    """``post/user_lines.json`` from ``user_line`` events and TTS alignments keyed by ``char_times_ms_ref``.

 A line whose alignment is missing, or whose send tick has no ``user_16k`` row, is listed under
 ``unplaced`` with the reason and gets no words (its times stay None downstream).
 """
    lines, unplaced = [], []
    for e in sorted(
        (e for e in events if e["kind"] == "user_line"),
        key=lambda e: (e["t_mono"], e["seq"]),
    ):
        p = e["payload"]
        ref = p.get("char_times_ms_ref")
        chunks = p.get("chunks") or []
        if ref not in alignments:
            unplaced.append({"line_id": p.get("line_id"), "reason": "no_alignment"})
            continue
        if not chunks:
            unplaced.append({"line_id": p.get("line_id"), "reason": "no_chunks"})
            continue
        row = audio.row_for_tick(
            USER_CHANNEL, int(chunks[0][0]) + int(participant_lag_ticks)
        )
        if row is None:
            unplaced.append({"line_id": p.get("line_id"), "reason": "no_audio_row"})
            continue
        text, al = alignments[ref]
        lines.append(
            {
                "line_id": p.get("line_id"),
                "key": p.get("key"),
                "beat_id": p.get("beat_id"),
                "source": p.get("source"),
                "text": text,
                "words": place_line(
                    text, al, int(row["sample_start"]), int(row.get("sr", USER_SR))
                ),
                "method": "tts_alignment",
            }
        )
    return {
        "time_base": f"samples:{USER_CHANNEL}",
        "source": "tts_alignment",
        "lines": lines,
        "unplaced": unplaced,
    }


AlignmentMap = dict[str, tuple[str, CharAlignment]]


def alignment_row(
    ref: str,
    text: str,
    char_times_ms: Sequence[Sequence[float]],
    duration_ms: Optional[float],
    *,
    onset_offset_ms: Optional[float] = None,
    leadin_ms: float = 0.0,
    sha256_audio: Optional[str] = None,
) -> dict[str, Any]:
    """One ``audio/user_tts_alignments.jsonl`` row: the alignment as played (lead-in already applied)."""
    return {
        "ref": ref,
        "text": text,
        "text_sha": hashlib.sha256(text.encode()).hexdigest(),
        "char_times_ms": [
            [round(float(a) + leadin_ms, 3), round(float(b) + leadin_ms, 3)]
            for a, b in char_times_ms
        ],
        "duration_ms": None if duration_ms is None else float(duration_ms) + leadin_ms,
        "onset_offset_ms": None
        if onset_offset_ms is None
        else float(onset_offset_ms) + leadin_ms,
        "leadin_ms": leadin_ms,
        "sha256_audio": sha256_audio,
    }


def alignments_from_record(calc_dir: PathLike) -> Optional[AlignmentMap]:
    """Alignments the harness persisted into the record; None when the file is absent (older runs)."""
    path = Path(calc_dir) / USER_TTS_ALIGNMENTS_FILE
    if not path.exists():
        return None
    out: AlignmentMap = {}
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            out[r["ref"]] = (
                r["text"],
                CharAlignment.from_char_times_ms(
                    r["text"], r["char_times_ms"], r.get("duration_ms")
                ),
            )
    return out


def stock_cache_alignments(
    events: Sequence[Mapping[str, Any]],
    cache_dir: PathLike,
    *,
    leadin_ms: float = 0.0,
) -> tuple[AlignmentMap, list[dict[str, Any]]]:
    """Resolve every ``stock:<cache key>`` ``char_times_ms_ref`` of the ``user_line`` events from the
 StockBank cache (``<cache_dir>/<key>.json``), for records made before the alignments were persisted.

 Each entry is checked against the record: the cached text's sha256 must equal the line's
 ``text_sha``, and the cached audio sha256 must equal the ``stock_prerender`` sha of that key when the
 record logged one. A failed check leaves the line unresolved and is returned as a problem.
 ``leadin_ms`` shifts the times for stimulus versions that play a lead-in before the cached audio.
 """
    root = Path(cache_dir)
    prerender = {
        e["payload"].get("key"): e["payload"].get("sha256_audio")
        for e in events
        if e["kind"] == "stock_prerender"
    }
    out: AlignmentMap = {}
    problems: list[dict[str, Any]] = []
    for e in events:
        if e["kind"] != "user_line":
            continue
        p = e["payload"]
        ref = p.get("char_times_ms_ref")
        if not isinstance(ref, str) or not ref.startswith(STOCK_REF_PREFIX) or ref in out:
            continue
        meta_path = root / (ref[len(STOCK_REF_PREFIX) :] + ".json")
        if not meta_path.exists():
            problems.append({"ref": ref, "problem": "cache_entry_missing"})
            continue
        meta = json.loads(meta_path.read_text())
        text = meta.get("text", "")
        if p.get("text_sha") and hashlib.sha256(text.encode()).hexdigest() != p["text_sha"]:
            problems.append({"ref": ref, "problem": "text_sha_mismatch"})
            continue
        want = prerender.get(p.get("key"))
        if want and meta.get("sha256_audio") != want:
            problems.append({"ref": ref, "problem": "audio_sha_mismatch"})
            continue
        try:
            al = CharAlignment.from_char_times_ms(
                text, meta["char_times_ms"], meta.get("duration_ms"), shift_ms=leadin_ms
            )
        except (KeyError, ValueError) as exc:
            problems.append({"ref": ref, "problem": f"bad_alignment: {exc}"})
            continue
        out[ref] = (text, al)
    return out, problems


def expand_cache_dir(template: str, env: Optional[Mapping[str, str]] = None) -> Path:
    """``render.cache.dir`` of stock_utterances.yaml (``${CALCWORLD_CACHE}/stock``) as a path;
 ``CALCWORLD_CACHE`` defaults to ``~/.cache/calcworld``, as the user builders default it."""
    env = dict(os.environ if env is None else env)
    env.setdefault("CALCWORLD_CACHE", "~/.cache/calcworld")
    out = template
    for k, v in env.items():
        out = out.replace("${%s}" % k, v)
    return Path(os.path.expanduser(out))


def write_user_lines(
    calc_dir: PathLike, data: Mapping[str, Any], name: str = "user_lines.json"
) -> Path:
    post = Path(calc_dir) / "post"
    post.mkdir(parents=True, exist_ok=True)
    path = post / name
    path.write_text(
        json.dumps(data, indent=1, sort_keys=True, ensure_ascii=True) + "\n"
    )
    return path


def user_time_mismatch(
    lines_raw: Optional[Mapping[str, Any]],
    align_raw: Optional[Mapping[str, Any]],
    audio: AudioIndex,
    tol_ms: float,
) -> dict[str, dict[str, Any]]:
    """Per line in both products: onset and offset difference in ms and the ``user_time_mismatch`` flag.

 Empty when either product is absent (the cross-check is then not available, never a pass).
 """
    if not lines_raw or not align_raw or not audio.has(USER_CHANNEL):
        return {}
    al = {ln["line_id"]: ln for ln in align_raw.get("lines", []) if ln.get("words")}
    out: dict[str, dict[str, Any]] = {}
    for ln in lines_raw.get("lines", []):
        other = al.get(ln.get("line_id"))
        if not ln.get("words") or other is None:
            continue
        on_p = audio.t(USER_CHANNEL, ln["words"][0]["s0"])
        off_p = audio.t(USER_CHANNEL, ln["words"][-1]["s1"])
        on_a = audio.t(USER_CHANNEL, other["words"][0]["s0"])
        off_a = audio.t(USER_CHANNEL, other["words"][-1]["s1"])
        d_on, d_off = round((on_a - on_p) * 1000, 1), round((off_a - off_p) * 1000, 1)
        out[ln["line_id"]] = {
            "diff_on_ms": d_on,
            "diff_off_ms": d_off,
            "user_time_mismatch": abs(d_on) > tol_ms or abs(d_off) > tol_ms,
        }
    return out


def fact_times(
    line: Optional[Mapping[str, Any]], span: Optional[Sequence[int]]
) -> tuple[Optional[float], Optional[float]]:
    """Played ``(t_on, t_off)`` of a fact span ``[a, b)`` inside a placed line (words on ``t_mono``).

 Character offsets are those of the line's words joined by single spaces, which is how stock and Luna
 lines are spoken; without a span the whole line is the fact.
 """
    if not line or not line.get("words"):
        return None, None
    words = line["words"]  # (w, t0, t1)
    if not span:
        return words[0][1], words[-1][2]
    a, b = int(span[0]), int(span[1])
    pos, hit = 0, []
    for w, t0, t1 in words:
        s, e = pos, pos + len(w)
        if s < b and e > a:
            hit.append((t0, t1))
        pos = e + 1
    if not hit:
        return None, None
    return hit[0][0], hit[-1][1]
