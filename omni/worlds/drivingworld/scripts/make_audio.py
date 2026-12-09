# C11b, a drive's two audio channels from its record, as a tone stand-in for speech until the offline voices come (no billed call, no network)
"""Usage: $PY scripts/make_audio.py <record folder> [...]

Each line said in the record (``record.jsonl``: the assistant's at its turn's start, the driver's after it) becomes a
tone burst on its side's channel, as long as the words take to say at 2.5 words a second, its level rising and
falling four times a second as syllables do: the assistant at 220 Hz, the driver at 150 Hz. Written beside the record (``<run>/audio/``, as the page is ``<run>/page/``):
``assistant.wav`` and ``driver.wav`` (mono), ``call.wav`` (both, the driver left and the assistant
right) and ``audio.json`` (each line's channel, start, length and words, and what this audio is). It is a stand-in:
no words are in it, only when and how long each side speaks; the offline voices (Kokoro-82M, queued) replace it. The
same record gives the same bytes.
"""
from __future__ import annotations

import json
import math
import struct
import sys
import wave
from pathlib import Path

RATE = 8000
WPS = 2.5
VOICES = {"assistant": 220.0, "driver": 150.0}


def segments(lines: list) -> list:
    out = []
    for l in lines:
        dt = l.get("dt", 2.0)
        a, d = (l["assistant"].get("said") or "").strip(), (l["driver"].get("said") or "").strip()
        if a:
            out.append({"who": "assistant", "t": round(l["t"], 2), "s": round(max(0.4, len(a.split()) / WPS), 2), "words": a, "turn": l["turn"]})
        if d:
            # (the driver after the assistant's words of its turn, or at once when it talks over them)
            start = l["t"] if l["driver"].get("over") else l["t"] + min(dt * 0.5, len(a.split()) / WPS if a else 0.0)
            out.append({"who": "driver", "t": round(start, 2), "s": round(max(0.4, len(d.split()) / WPS), 2), "words": d, "turn": l["turn"]})
    return out


def render(segs: list, who: str, t0: float, total: float) -> list:
    n = int(total * RATE) + RATE
    buf = [0.0] * n
    f = VOICES[who]
    for s in segs:
        if s["who"] != who:
            continue
        i0, m = int((s["t"] - t0) * RATE), int(s["s"] * RATE)
        for k in range(m):
            i = i0 + k
            if i >= n:
                break
            tt = k / RATE
            env = 0.5 - 0.5 * math.cos(2 * math.pi * 4 * tt)  # (four syllables a second)
            fade = min(1.0, tt / 0.05, (s["s"] - tt) / 0.05)
            buf[i] += 0.3 * env * fade * math.sin(2 * math.pi * f * tt)
    return buf


def write(path: Path, chans: list) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(len(chans))
        w.setsampwidth(2)
        w.setframerate(RATE)
        frames = bytearray()
        for i in range(len(chans[0])):
            for c in chans:
                frames += struct.pack("<h", int(max(-1.0, min(1.0, c[i])) * 32767))
        w.writeframes(bytes(frames))


def make(record: Path) -> dict:
    lines = [json.loads(l) for l in (record / "record.jsonl").read_text().splitlines() if l.strip()]
    segs = segments(lines)
    t0 = lines[0]["t"] if lines else 0.0
    total = (lines[-1]["t"] - t0 + lines[-1].get("dt", 2.0)) if lines else 1.0
    out = record.parent / "audio"  # (beside the record, as its page is: a record is never edited)
    out.mkdir(exist_ok=True)
    a, d = render(segs, "assistant", t0, total), render(segs, "driver", t0, total)
    write(out / "assistant.wav", [a])
    write(out / "driver.wav", [d])
    write(out / "call.wav", [d, a])
    meta = {"what": "a tone stand-in for the two voices: when and how long each side speaks, no words (the offline voices replace it)",
            "rate": RATE, "channels": {"call.wav": ["driver", "assistant"]}, "voices_hz": VOICES, "words_per_second": WPS, "t0": t0,
            "seconds": round(total, 2), "segments": segs}
    (out / "audio.json").write_text(json.dumps(meta, indent=1))
    return {"record": str(record), "segments": len(segs), "seconds": round(total, 1)}


if __name__ == "__main__":
    for r in sys.argv[1:]:
        print(json.dumps(make(Path(r))))
