# X4 repeats after a tool reply for ComputerUseWorld calls (measure), and the heard note text (off by default)
"""``repeated_after_tool``: the agent says again, after a tool reply, what it already said in the same turn.

**In plain words:** Gemini says "I've added the Revenue column", calls a tool, gets the reply, and then says "I've
added the Revenue column" again. a text world and HomeWorld count this per call (F9, F12); this module counts it
for the calc runtime (ComputerUseWorld) from the record's own ``events.jsonl``, so old calls can be
measured offline too.

Definition (ported from a text world's ``repeat_of``, same thresholds; no code shared with that world):

- one **agent turn** runs from one user line (``user_line`` or the agent's ``input_transcript`` of it) to the next;
- inside a turn the agent's speech (``output_transcript`` text) is cut into **segments** at each ``tool_call``,
 each ``tool_result_sent`` and each new generation (``item_id``); a segment is **after a tool reply** when a
 ``tool_result_sent`` came earlier in the same turn (calc replies go WHEN_IDLE, one generation per reply, so the
 second of two replies can make Gemini say the first generation again, as in at 39.3 and 44.0 s);
- a segment after a tool reply **repeats** when one of its sentences shares at least 60 percent of its content
 words (at least 3 on each side) with a sentence said earlier in the same turn.

``HEARD_NOTE`` is the agent-facing note the calc adapter adds to a tool reply under ``agent.repeat_guard:
heard_note`` (off by default: it is new text the agent sees, for, to decide).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Union

__all__ = [
    "HEARD_NOTE",
    "HEARD_NOTE_CHARS",
    "REPEAT_GUARDS",
    "repeat_of",
    "segments_from_events",
    "repeats_after_tool",
    "repeats_summary",
]

REPEAT_GUARDS = ("off", "heard_note")
HEARD_NOTE_CHARS = 400
# the a text world wording (F9) with "student" read as "user"; shown to the agent only when repeat_guard is heard_note
HEARD_NOTE = ("The user has already heard already_said_to_user. Do not say it again: say only what is new, "
              "or nothing if nothing is new.")

_STOP = set("the a an and or of to is it its that this so we you i i'm i've i'll let's let us in on at for with be are "
            "was as by from then now just our your can will".split())
MIN_WORDS = 3
SHARE = 0.6


def _content(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9']+", (s or "").lower().replace("’", "'")) if w not in _STOP and len(w) > 1}


def _sentences(s: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+", s or "") if x.strip()]


def repeat_of(after: str, before: str, *, min_words: int = MIN_WORDS, share: float = SHARE) -> Optional[dict]:
    """The strongest near duplicate of a sentence of ``after`` among the sentences of ``before``, or None."""
    best: Optional[dict] = None
    for s in _sentences(after):
        cs = _content(s)
        if len(cs) < min_words:
            continue
        for p in _sentences(before):
            cp = _content(p)
            if len(cp) < min_words:
                continue
            v = len(cs & cp) / min(len(cs), len(cp))
            if v >= share and (best is None or v > best["score"]):
                best = {"before": p, "after": s, "score": round(v, 2)}
    return best


def _events(source: Union[str, Path, Iterable[Mapping[str, Any]]]) -> Iterable[Mapping[str, Any]]:
    if isinstance(source, (str, Path)):
        p = Path(source)
        if p.is_dir():
            p = p / "events.jsonl"
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    yield json.loads(line)
    else:
        yield from source


def segments_from_events(source: Union[str, Path, Iterable[Mapping[str, Any]]]) -> list[list[dict]]:
    """Agent turns as lists of segments ``{"text", "t0", "item", "after_tool", "called_tool", "tools"}``."""
    turns: list[list[dict]] = []
    cur: list[dict] = []
    replies_in_turn = 0  # tool replies sent so far in this turn
    new_reply = False  # a tool reply was sent since the current segment started

    def close() -> None:
        nonlocal cur, replies_in_turn, new_reply
        if any((s["text"] or "").strip() for s in cur):
            turns.append(cur)
        cur, replies_in_turn, new_reply = [], 0, False

    def start(t: Any, item: Any) -> None:
        nonlocal new_reply
        cur.append({"text": "", "t0": t, "item": item, "after_tool": replies_in_turn > 0, "called_tool": False,
                    "tools": []})
        new_reply = False

    for e in _events(source):
        kind = e.get("kind")
        p = e.get("payload") or {}
        t = e.get("t_mono")
        if kind in ("user_line", "input_transcript"):
            close()
        elif kind == "output_transcript":
            text = p.get("text") or ""
            if not text:
                continue
            item = p.get("item_id")
            if not cur or cur[-1]["called_tool"] or new_reply or (item is not None and item != cur[-1]["item"]):
                start(t, item)
            cur[-1]["text"] += text
        elif kind == "tool_call":
            if not cur:
                start(t, None)
            cur[-1]["called_tool"] = True
            cur[-1]["tools"].append(p.get("name"))
        elif kind == "tool_result_sent":
            replies_in_turn += 1
            new_reply = True
    close()
    return turns


def repeats_after_tool(source: Union[str, Path, Iterable[Mapping[str, Any]]]) -> list[dict]:
    """One row per segment after a tool reply that repeats something said earlier in its turn."""
    rows = []
    for n, segs in enumerate(segments_from_events(source)):
        for i, sg in enumerate(segs):
            if not sg["after_tool"] or not (sg["text"] or "").strip():
                continue
            before = " ".join(x["text"] for x in segs[:i])
            hit = repeat_of(sg["text"], before)
            if hit:
                rows.append({"turn": n, "segment": i, "t": sg["t0"], **hit})
    return rows


def repeats_summary(source: Union[str, Path, Iterable[Mapping[str, Any]]]) -> dict[str, Any]:
    """The ``repeated_after_tool`` block of ``outcome.json``: count, turns and up to 12 examples."""
    rows = repeats_after_tool(source)
    return {
        "repeated_after_tool": len(rows),
        "turns": sorted({r["turn"] for r in rows}),
        "examples": rows[:12],
        "definition": "a segment after a tool reply sharing >= 60% of content words (>= 3) with a sentence said "
                      "earlier in the same agent turn (a text world repeat_of)",
    }
