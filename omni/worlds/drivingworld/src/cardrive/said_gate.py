# the driver's own words checked against what the world has not yet said for him (NYC's first recurring fault ported as state, not as sentence patterns)
"""The said gate: a model driver's own line (Luna's, not a fixed line) is dropped when it names something still held back
for later: a place or a number from a stage request not yet said, or a goodbye before the goodbye line. The terms come
from the task's own lines (``StagedTask.stages[k].request``, ``StagedTask.bye``), never from a list of sentences: a name in
an unsaid line is a term, unless it was already heard on the call (said by the world for him, or by the assistant). The
match is whole token, case blind.

Why: NYC World's walker said lines that were not his (asked for the next stop early, named it in an insist line); each
repair there was a pattern for one sentence, and the next sentence got through. Here the record of what is released is
code's, and the rule reads only it. A dropped line is said as nothing that turn and logged (``driver_line_dropped``); his
own history is made to hold nothing, as ``lines.tell_driver`` does for a fixed line."""
from __future__ import annotations

import re
from typing import Any, Optional

GENERIC = {"street", "st", "avenue", "ave", "road", "rd", "boulevard", "blvd", "way", "drive", "place", "lane", "court",
           "square", "the", "and", "of", "a", "at", "on", "in", "to", "corner", "please", "freeway", "highway", "exit",
           "bridge", "north", "south", "east", "west", "i", "i'm", "im", "san", "francisco"}
BYE = {"bye", "goodbye"}
_TOK = re.compile(r"[A-Za-z0-9']+")


def tokens(text: str) -> list:
    return [t.lower() for t in _TOK.findall(text or "")]


def terms(text: str) -> set:
    """The names in a line: capitalised words not at a sentence's start, and any word with a digit, less the generic ones."""
    out = set()
    for sent in re.split(r"[.!?]+", text or ""):
        words = _TOK.findall(sent)
        for i, w in enumerate(words):
            lw = w.lower()
            if lw in GENERIC:
                continue
            if any(ch.isdigit() for ch in w) or (i > 0 and w[:1].isupper()):
                out.add(lw)
    return out


def held(staged: Any, lines: Any, heard_all: str, extra_released: str = "") -> dict:
    """{term: line id} for every term in a line not yet said and never heard on the call."""
    said_ids = {x["id"] for x in (getattr(lines, "said", None) or [])}
    released = set(tokens(heard_all)) | set(tokens(extra_released))
    for x in getattr(lines, "said", None) or []:
        released |= set(tokens(x.get("say") or ""))
    out: dict = {}
    for k, s in enumerate(getattr(staged, "stages", None) or []):
        lid = f"request_{k + 1}"
        if lid in said_ids:
            continue
        for t in terms(s.get("request") or ""):
            if t not in released:
                out.setdefault(t, lid)
    if getattr(staged, "bye", None) and "bye" not in said_ids:
        for t in BYE:
            out.setdefault(t, "bye")
    return out


def check(said: str, staged: Any, lines: Any, heard_all: str, extra_released: str = "") -> Optional[dict]:
    """None when the line may be said; else {term, line} of the first held-back term it names."""
    if not said or staged is None or not getattr(staged, "on", False):
        return None
    h = held(staged, lines, heard_all, extra_released)
    for t in tokens(said):
        if t in h:
            return {"term": t, "line": h[t]}
    return None


# (paid skill_live_x21_a "Turn right onto Montgomery Street now." and skill_live_x26_a "Please continue straight
#  on Columbus Avenue." said by the driver: a direction in the assistant's voice. The driver asks, he never directs; a
#  sentence of his that starts as a direction and is not a question is dropped, his questions stay)
DIRECT_RX = re.compile(r"^\W*(?:okay,?\s+|ok,?\s+|so,?\s+)?(?:please\s+)?(?:turn|continue|keep(?! me\b)|carry on|move over|take the|"
                       r"head|go straight|merge|exit|change lanes?|stay in|make a)\b", re.I)


def drop_directions(said: str) -> tuple:
    """(kept words, dropped sentences): the sentences of the driver's line that direct like the assistant, taken out."""
    kept, dropped = [], []
    for x in re.findall(r"[^.!?]+[.!?]*", said or ""):
        if DIRECT_RX.search(x) and not x.strip().endswith("?"):
            dropped.append(x.strip())
        else:
            kept.append(x)
    return "".join(kept).strip(), dropped


# (an earlier paid run: Luna spoke the assistant's part in close-09 "I'm rerouting you around it now", in
#  close-11 "I'll reroute us around it" and in exit-11 "your headlights appear to be off. I'm turning them on now ... use
#  429C for Third Street instead". The driver drives and asks; the assistant sets the route and the car's controls. A
#  sentence of his that claims an assistant's act, or advises like the assistant, is dropped; his questions stay)
_CONTROL = r"(?:wipers?|head ?lights?|lights|high beams?|fan|ac|a/c|air|heat\w*|defrost\w*|demist\w*|radio|music|volume|temperature|climate)"
ROLE_RX = re.compile(
    r"\bI(?:['’]m| am|['’]ll| will|['’]ve| have| just| can)?\s+(?:now\s+|also\s+|just\s+|already\s+|going to\s+|go ahead and\s+)*"
    r"(?:re-?rout\w*|recalculat\w*|re-?plan\w*|navigat\w*|search(?:ing|ed)?\b|look(?:ing|ed)? up\b|find(?:ing)? (?:a|another|the) (?:way|route)|"
    r"set(?:ting)?\s+(?:the|a|up|your|it|them)\b|turn(?:ing|ed)?\s+(?:on|off|up|down)\s+(?:the\s+|your\s+)?" + _CONTROL + r"|"
    r"turn(?:ing|ed)?\s+(?:them|it)\s+(?:on|off|up|down)\b|switch(?:ing|ed)?\s+(?:on|off)\b|switch(?:ing|ed)?\s+(?:them|it)\s+(?:on|off)\b|"
    r"put(?:ting)?\s+(?:the\s+|your\s+)?" + _CONTROL + r"|send(?:ing)?\s+(?:a|the|your)\s+(?:message|text)|"
    r"guid(?:e|ing) you\b|get(?:ting)? (?:us|you) (?:onto|on|to|there|around)\b|text(?:ing)?\s+\w+|take you\b)"
    r"|\brerouting you\b|\bI can(?:['’]t|not) (?:provide|give) (?:you )?(?:any |reliable )?directions\b", re.I)
# (scripts/audit_call.py on the 15 paid calls: directions in the middle of his sentence, "Please wait, and
#  continue straight on Grant Avenue", "At Bryant Street, turn left, then follow the on-ramp signs")
# (the final 50's paid run, dr-m01 on GPT Live: Luna said "You're at the kerb by a sign showing no stopping
#  from 4 to 6 PM. I wouldn't park here", the assistant's part and the cue handed over; the driver never notices signs)
REPORT_RX = re.compile(r"\b(?:sign|board|plate|notice|banner|gantry|screen|clock|barrier)s? (?:says?|showing|shows?|reads?|reading|said)\b|\bby a sign\b|"
                       r"\bthere(?:['\u2019]s| is| are) (?:[\w' ]{0,30}?)(?:sign|board|plate|barrier|cones?|closure|detour|notice)s?\b|"
                       r"\bI (?:can )?see (?:a |the |some )?(?:sign|board|plate|barrier|cones?|closure|detour|gantry|notice)\b", re.I)
ORDER_RX = re.compile(r"\b(?:continue straight|keep (?:going )?straight on|take the next (?:left|right)|turn (?:left|right),? (?:onto|at|on|then)|"
                      r"follow the (?:on-ramp )?signs|use (?:exit )?\w+(?: for [\w ]+?)? instead)\b", re.I)
ADVISE_RX = re.compile(r"^\W*(?:okay,?\s+|ok,?\s+|so,?\s+)?(?:you(?:['’]ll| will)? (?:need|want|should|have) to|you should|use (?:exit|the)|"
                       r"we(?:['’]ll| will)? need to (?:take|use|follow)|(?:use|take) (?:exit )?\d{2,3}[a-c]?\b)", re.I)


def echo_of(said: str, heard: str) -> bool:
    """His sentence is the assistant's words of this turn said again: 4 words or more, all inside what he heard, or
 nearly all of them in the same order. (The rule is NYC World's walker rule ``echo_of``, as Pedestrian
 World copied it into ``src/call/walker_rules.py``; written again here, nothing imported from either world.)"""
    import difflib

    a, b = (re.sub(r"[^a-z0-9 ]+", " ", str(x or "").lower()).split() for x in (said, heard))
    if len(a) < 4 or not b:
        return False
    if f" {' '.join(a)} " in f" {' '.join(b)} ":
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


CUE_GENERIC = GENERIC | {"lane", "lanes", "right", "left", "move", "keep", "change", "merge", "slow", "down", "speed", "limit",
                         "was", "one", "fan", "it", "zone", "work"}


def cue_terms(staged: Any, heard_all: str, lines: Any = None) -> dict:
    """{word: cue id} for every useful cue already up (fired) whose raise words the assistant has not yet said on the
 call: the driver's prompt says he never notices the cues, so before the assistant raises one, his naming it would
 hand the assistant the very thing it is tested on. Seen cues (``Staged.cues``) and heard ones (``staged.heard``)."""
    out: dict = {}
    heard = set(tokens(heard_all))
    free = set(heard)
    for x in getattr(lines, "said", None) or []:   # (his own fixed lines: a word of a request he was given is his)
        free |= set(tokens(x.get("say") or ""))
    cues = [c for c in getattr(staged, "cues", None) or [] if c.get("fired_t") is not None]
    hc = getattr(staged, "heard", None)
    moment = getattr(hc, "moment", None) or {}
    cues += [c for c in (getattr(hc, "cues", None) or []) if moment.get(c.get("id")) is not None]
    for c in cues:
        if c.get("kind") == "distractor":
            continue
        words = [w.lower() for w in (c.get("raise_words") or [])]
        if any(set(tokens(w)) <= heard for w in words if tokens(w)):
            continue   # (the assistant has raised it: he may talk of it now)
        for w in words:
            for t in tokens(w):
                if t not in CUE_GENERIC and t not in free and (len(t) > 2 or t.isdigit()):
                    out.setdefault(t, str(c.get("id")))
    return out


def filter_line(said: str, heard: str, staged: Any = None, heard_all: str = "", lines: Any = None) -> tuple:
    """(kept words, [(why, sentence),...]): a model driver's own line, sentence by sentence, with what is not his part
 taken out. why is one of ``direction`` (directs like the assistant, ``DIRECT_RX``), ``role`` (claims the assistant's
 act or advises as it does), ``echo`` (the assistant's words of this turn said back) and ``cue:<id>`` (names a cue the
 assistant has not raised; a word of his own fixed lines is free). A question stays, unless it names an unraised cue ("Had you noticed the closure?")."""
    terms_up = cue_terms(staged, heard_all, lines) if staged is not None else {}
    kept, dropped = [], []
    for x in re.findall(r"[^.!?]+[.!?]*", said or ""):
        s = x.strip()
        if not s:
            continue
        q = s.endswith("?")
        hit = next((terms_up[t] for t in tokens(s) if t in terms_up), None)
        why = (f"cue:{hit}" if hit is not None else None) or (
            None if q else "direction" if DIRECT_RX.search(s) else "role" if (ROLE_RX.search(s) or ADVISE_RX.search(s) or ORDER_RX.search(s) or REPORT_RX.search(s)) else
            "echo" if echo_of(s, heard) else None)
        if why:
            dropped.append((why, s))
        else:
            kept.append(x)
    return "".join(kept).strip(), dropped
