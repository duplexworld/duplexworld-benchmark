# HomeWorld B2 (Q1a): the user's physical fixes on the assistant's word, by a fixed word rule
"""The assistant cannot touch a plug or a strip; the user can. When the assistant tells the user to plug a device in, or
to switch the power strip on, the user does it. The decision is a fixed word rule on the assistant's finished line, the
same in live calls, offline calls and the gate's replays (deterministic, never the user's model):

- ``plug_in``: a sentence with plug, push, put, stick or reconnect followed within a few words by in, into or back
 ("plug it back in", "push the plug into the wall"); "it's unplugged" is a diagnosis and does nothing;
- ``strip_on``: a sentence that names the strip (strip, extension, power bar, power board, surge) with a switching
 verb and "on" ("switch the power strip on", "flip the switch on the extension").

``instructions(text, candidates)`` returns the fixes asked for, each with its target: the candidate named in the sentence
(by its name or type word), else the first candidate (the device the user faces).

(a call where right guidance applied nothing): the turn is read as a whole. Once a strip is named,
a later clause that acts on a switch, a button or a pronoun counts ("look at the power strip switch and press it to the
on position if it isn't already", "it has a black switch and a red one, try them"), and so do check verbs ("check the
power switch on the extension cord", "confirm the strip is on", "look at the strip's switches"). Not counted: yes or no
questions ("is the strip's switch on?"), descriptions ("the switch on the strip is off"), the assistant's own offers or
acts ("want me to switch it on?") and outcomes ("it should turn on"), imperative negation, and a plug clause about the
strip's own plug. ``reports(text,...)`` reads the user's own line: a first-person act done or under way ("I pressed the
power-strip switch", "I'm trying the black switch first" after a line that named the strip, "I plugged it back in"),
never a plan ("I'll check") or a state ("it was already plugged in"). The fix lands on the faulty item unless the line
names a device on a healthy strip, which then changes nothing.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

_SENT = re.compile(r"[^.!?;]+[.!?;]?")
_PLUG = re.compile(r"\b(plug|push|put|stick|reconnect|seat)\b(?:\W+\w+){0,6}?\W+(in|into|back)\b|\bplug\s+in\b|\breconnect\b", re.I)
_PLUG_NOUN = re.compile(r"\b(plug|socket|outlet|wall|reconnect)", re.I)
_STRIP = re.compile(r"\b(power[\s-]*strips?|strips?|extensions?(\s*(leads?|cords?|cables?))?|power\s*(bars?|boards?)|surge\s*protectors?|multi-?plugs?)\b", re.I)
_ON = re.compile(r"\b(switch|turn|flip|press|put|click|toggle)\w*\b(?:\W+\w+){0,6}?\W+on\b|\bon\s+switch\b|\bswitch\s+on\b", re.I)
_NEG = re.compile(r"\b(don't|dont|do not|no need to|never)\b(?:\W+\w+){0,2}?\W+(plug|push|put|stick|reconnect|switch|turn|flip|press|touch)", re.I)
_CLAUSE = re.compile(r"\s*,\s*|\s+\b(?:and|so|then|but)\b\s+", re.I)
# a switch acted on by name or pronoun once the turn has named the strip
# ("look at the power strip switch and press it to the on position", "check the power switch on the extension cord",
# "try them one at a time"); a statement that a switch is on is not an action
_SWITCH_ACT = re.compile(r"\b(check|try|test|flip|press|toggle|click|switch|turn|hit|reset|look at|see)\w*\b(?:\W+\w+){0,4}?\W+"
                         r"(it|them|that|this|switch|switches|button|buttons|rocker|on)\b", re.I)
_SWITCH_STATE = re.compile(r"\bswitch\w*\s+(is|was|'s|are|were)\s+(on|off)\b", re.I)
_SWITCH_SEEN = re.compile(r"\bswitch\w*\s+on\s+(the|that|this|your|its)\b[^,.;]{0,30}?\b(is|was|'s|looks|seems|are)\b", re.I)
_CHECK_ON = re.compile(r"\b(check|confirm|make sure|ensure|verify|see)\b[^.;]{0,60}?\b(is|are|'s)?\s*(switched\s+)?on\b", re.I)
_NOT_USER = re.compile(r"\b(want me to|like me to|me to|let me|i'll|i will|i can|i could|i'm going to|i tried|i've|i have|"
                       r"it should|it will|it'll|it would|that should|this should|should (turn|come|switch)|will (turn|come|switch))\b", re.I)
_YESNO = re.compile(r"\s*(is|are|was|were|does|did|has|have)\b", re.I)
_ASK = re.compile(r"\b(check|checking|see|look|make sure|confirm|whether|find out|try|test)\b", re.I)
_SWITCH_WORD = re.compile(r"\b(it|them|that|this|switch|switches|button|buttons|rocker)\b", re.I)
# the user's own line: what she did by hand (first person, done or doing; never "I'll" or "I will")
_FIRST = re.compile(r"\b(i|i've|i'm|i have|i just|i've just|i am)\b", re.I)
_FUTURE = re.compile(r"\b(i'll|i will|i'm going to|i am going to|i'd|i would|should i|shall i|can i|do i)\b", re.I)
_DID_SWITCH = re.compile(r"\b(pressed|pressing|press|flipped|flipping|flip|switched|switching|turned|turning|toggled|toggling|clicked|"
                         r"clicking|pushed|pushing|tried|trying|reset|hit|hitting)\b", re.I)
_DID_PLUG = re.compile(r"\b(plugged|plugging|pushed|pushing|put|putting|stuck|reconnected|seated)\b(?:\W+\w+){0,5}?\W+(in|into|back)\b", re.I)
TYPE_WORDS = {"lamp": ("lamp", "light"), "tv": ("tv", "telly", "television", "screen"), "microwave": ("microwave",),
              "coffee_machine": ("coffee",), "toaster": ("toaster",), "laptop": ("laptop", "computer")}


# wider strip phrasing ("switch the power strip under the TV back on"): the verb may stand up
# to ten words from "on", and a device named only in a place phrase ("under the TV", "behind the sofa") is where the
# strip is, not the device the fix is for
_ON_WIDE = re.compile(r"\b(switch|turn|flip|press|put|click|toggle)\w*\b(?:\W+\w+){0,10}?\W+on\b|\bon\s+switch\b|\bswitch\s+on\b|"
                    r"\b(switch|turn|flip|put)\w*\s+(it\s+|them\s+)?back\s+on\b", re.I)
_PLACE = re.compile(r"\b(under|underneath|behind|beside|by|near|below|beneath|next to|in front of|on the floor by|"
                    r"to the (?:left|right) of)\s+(?:the|your|that|this|my)?\s*[\w'-]+(?:\s+(?:lamp|light|table|stand|unit))?", re.I)


def _named(sentence: str, candidates: list, names: dict, kinds: dict) -> Optional[str]:
    s = sentence.lower()
    for did in candidates:  # a full name first ("the floor lamp")
        n = str(names.get(did) or "").lower()
        if n and re.search(rf"\b{re.escape(n)}\b", s):
            return did
    hits = [did for did in candidates if any(re.search(rf"\b{w}\b", s) for w in TYPE_WORDS.get(kinds.get(did, ""), ()))]
    return hits[0] if len(hits) == 1 else None


def _pick(fix: str, named: Optional[str], cands: list, overlay: Any) -> str:
    """The device a fix goes to: the one named in the clause, else by kind (strip_on: the first candidate fed by a
 strip that is off, then any on a strip; plug_in: the first unplugged candidate), else the first candidate."""
    if named:
        return named
    if overlay is not None:
        things = [overlay.things[c] for c in cands if c in overlay.things]
        if fix == "strip_on":
            off = [t.id for t in things if t.strip and not overlay.strips[t.strip].on]
            any_strip = [t.id for t in things if t.strip]
            if off or any_strip:
                return (off or any_strip)[0]
        else:
            loose = [t.id for t in things if not t.plugged]
            if loose:
                return loose[0]
    return cands[0]


def _strip_clause(c: str, strip_ctx: bool, wide_strip: bool = False) -> bool:
    """A strip fix asked for in clause ``c``: the strip named with a switching action, or (``strip_ctx``: the turn named a
 strip already) a switch, button or pronoun acted on."""
    if _YESNO.match(c) and not _ASK.search(c):  # "is the strip's switch on?" asks, it does not direct
        return False
    if _NOT_USER.search(c):  # the assistant's own act or an outcome ("want me to switch it on?", "it should turn on")
        return False
    if not _ASK.search(c):
        c = _SWITCH_SEEN.sub(" ", c)  # "the switch on the strip is off" describes, it does not ask
        if _SWITCH_STATE.search(c) and not _ON.search(_SWITCH_STATE.sub(" ", c)):
            return False
    acted = bool(_ON.search(c) or _SWITCH_ACT.search(c) or _CHECK_ON.search(c) or (wide_strip and _ON_WIDE.search(c)))
    return acted and (bool(_STRIP.search(c)) or (strip_ctx and bool(_SWITCH_WORD.search(c))))


def instructions(text: str, candidates: Iterable[str], names: Optional[dict] = None, kinds: Optional[dict] = None,
                 overlay: Any = None, context: str = "", wide_strip: bool = False) -> list:
    """[(fix, device_id)] the user carries out for one assistant line, in order, at most one per (fix, device). Clauses
 (split on sentence ends, commas and on and, so, then, but) are read one by one; an imperative negation ("don't plug it in")
 drops only its own clause. A clause that acts on a switch, a button or "it" counts as a strip fix once the turn (or
 ``context``, the line before) has named a strip. ``overlay`` (the live state) resolves an unnamed or ambiguous target
 by fix kind; a clause naming a device on a healthy strip goes to that device, so it changes nothing."""
    cands = [c for c in candidates if c]
    if not text or not cands:
        return []
    names, kinds = names or {}, kinds or {}
    out: list = []
    strip_ctx = bool(_STRIP.search(context or ""))
    for m in _SENT.finditer(text):
        for s in _CLAUSE.split(m.group(0)):
            if not s.strip():
                continue
            if _NEG.search(s):
                strip_ctx = strip_ctx or bool(_STRIP.search(s))
                continue
            named = _named(_PLACE.sub(" ", s) if wide_strip else s, cands, names, kinds)  # a place phrase names no target
            # a plug clause about the strip's own plug ("make sure the power strips are plugged in") is not a device's plug
            plug = _PLUG_NOUN.search(s) and _PLUG.search(s) and not (_STRIP.search(s) and not named)
            fixes = (["plug_in"] if plug else []) + (["strip_on"] if _strip_clause(s, strip_ctx, wide_strip) else [])
            strip_ctx = strip_ctx or bool(_STRIP.search(s))
            for fix in fixes:
                did = _pick(fix, named, cands, overlay)
                if (fix, did) not in out:
                    out.append((fix, did))
    return out


def reports(text: str, candidates: Iterable[str], names: Optional[dict] = None, kinds: Optional[dict] = None,
            overlay: Any = None, context: str = "") -> list:
    """[(fix, device_id)] the user says she has done by hand in her own line ("I pressed the power-strip switch", "I'm
 trying the black switch first", "I plugged it back in"). ``context`` is the assistant's line before hers: a switch
 with no strip named counts when that line named a strip. Plans ("I'll check the strip") and states ("it was already
 plugged in") do nothing."""
    cands = [c for c in candidates if c]
    if not text or not cands:
        return []
    names, kinds = names or {}, kinds or {}
    out: list = []
    strip_ctx = bool(_STRIP.search(context or ""))
    for m in _SENT.finditer(text):
        sent = m.group(0)
        if not _FIRST.search(sent) or _FUTURE.search(sent):
            strip_ctx = strip_ctx or bool(_STRIP.search(sent))
            continue
        fixes = []
        if _DID_PLUG.search(sent) and _PLUG_NOUN.search(sent + " plug") and not re.search(r"\balready\b", sent, re.I):
            fixes.append("plug_in")
        if _DID_SWITCH.search(sent) and (_STRIP.search(sent) or (strip_ctx and _SWITCH_WORD.search(sent))):
            fixes.append("strip_on")
        strip_ctx = strip_ctx or bool(_STRIP.search(sent))
        named = _named(sent, cands, names, kinds)
        for fix in fixes:
            did = _pick(fix, named, cands, overlay)
            if (fix, did) not in out:
                out.append((fix, did))
    return out
