# the shared "answer owed" rule: a question the agent asked must be answered by the user's next spoken line
"""The "answer owed" rule, world-agnostic and code only (no model call, no prompt text).

**In plain words:** when the assistant asks the caller something ("ListPrice or NetPrice?"), the caller's next
spoken line has to answer it before moving on, the way a person on a call does. This module only decides two
things, by reading the words: is an answer owed, and does a drafted line give one. Each world's user simulator
decides what to do with a draft that does not answer (ComputerUseWorld: log it, and behind a flag that is off by
default, re-draft once with a note).

Rules (checked by meaning signals, not by word count):

- **Owed:** the agent's speech since the user's last spoken line holds a question (a sentence ending in "?").
 The last such question is the one owed. An agent turn that is still being spoken is not judged.
- **Kinds:** ``choice`` ("A or B?", options parsed), ``yes_no`` (starts with an auxiliary verb), ``invite``
 ("anything else?", "what would you like to do now?": her next request is the answer), ``open`` (which, what,
 where, how,..., also "Could you tell me which...").
- **Answered when** the line names one of the options (choice), says yes or no or an equivalent (yes_no), defers
 ("I don't mind", "either", "up to you"), points with words ("the one my mouse is on", "this one"; counted as
 ``deictic_with_pointer`` when the user also pointed since the question), acknowledges and acts or checks first
 ("Hold on, I'll check", "Okay, I'll open the notes": ``commit``, not moving on), gives a place or a number,
 shares a content word with the question (yes_no and open only), or is a short reply of at most 6 words that is
 not a request (open questions). A user tool call (pointing) keeps the answer owed until her next
 spoken line; it is never a violation by itself.

``judge_answer`` returns a verdict with ``how`` so every decision is logged and countable.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Optional, Sequence

__all__ = [
    "OwedQuestion",
    "AnswerVerdict",
    "find_owed_question",
    "judge_answer",
    "owed_from_messages",
    "INCOMPLETE_MARK",
]

INCOMPLETE_MARK = "[CURRENTLY SPEAKING, INCOMPLETE]"  # Tau Voice's linearizer marks a turn still being spoken

_AUX = {
    "do", "does", "did", "is", "are", "was", "were", "can", "could", "would", "will", "shall", "should", "may",
    "might", "have", "has", "had", "am", "want", "wanna", "need", "shouldn't", "isn't", "aren't", "don't",
    "doesn't", "didn't", "won't", "wouldn't", "can't", "couldn't",
}
_YES_NO = (
    "yes", "yeah", "yep", "yup", "no", "nope", "nah", "sure", "please do", "go ahead", "correct", "that's right",
    "that is right", "right", "exactly", "okay", "ok", "absolutely", "of course", "definitely", "not", "don't",
    "do not", "i do", "it is", "it's fine", "fine", "perfect", "sounds good", "that's it", "that's all",
    "that's everything", "nothing else", "all good", "no thanks",
)
_DEFER = (
    "don't mind", "do not mind", "doesn't matter", "does not matter", "either", "up to you", "your call",
    "you choose", "you decide", "whatever you think", "whichever", "i don't know", "not sure", "no preference",
    "you pick", "dealer's choice",
)
_DEICTIC = (
    "this one", "that one", "the one my mouse", "my mouse is on", "the one i'm pointing", "the one i am pointing",
    "where i'm pointing", "where i am pointing", "i'm pointing at", "i am pointing at", "pointing at it",
    "the one under my", "this price here", "this column", "that column", "the one here", "right here",
    "the highlighted", "the one i showed", "this here",
)
_PLACE = (
    "right of", "left of", "under", "below", "above", "beside", "next to", "after the", "before the", "at the end",
    "at the top", "at the bottom", "on the right", "on the left", "in column", "in row", "on the sheet", "same file",
    "same name", "empty column", "empty row",
)
_STOP = {
    "a", "an", "the", "and", "or", "but", "to", "of", "in", "on", "at", "for", "with", "by", "from", "as", "it",
    "its", "it's", "this", "that", "these", "those", "you", "your", "i", "me", "my", "we", "our", "us", "they",
    "them", "he", "she", "him", "her", "be", "is", "are", "was", "were", "do", "does", "did", "can", "could",
    "would", "will", "should", "shall", "may", "might", "have", "has", "had", "like", "want", "please", "which",
    "what", "where", "when", "how", "who", "why", "whether", "if", "so", "just", "also", "then", "there", "here",
    "use", "make", "let", "know", "sure", "okay", "ok", "right", "now", "one", "any", "some", "all", "would",
    "specify", "clarify", "confirm", "mean", "meant", "need", "go", "get", "put", "add", "want", "wanted",
    "help", "able", "about", "into", "than", "too", "very", "yes", "no", "not", "don't", "i'm", "i'll", "you'd",
    "you're", "we're", "let's", "is", "am", "column", "calculation", "value", "values", "thing",
}
_WORD = re.compile(r"[a-z0-9']+")
_NUMBER = re.compile(r"\b\d[\d,.]*\b|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
                     r"thirteen|fourteen|fifteen|twenty|thirty|forty|fifty|hundred|thousand)\b")
_SENT = re.compile(r"[^.?!]*[.?!]+|[^.?!]+$")
_WH = {"which", "what", "where", "how", "who", "when", "whose", "whom"}
# "what next" questions: the user's next request is the answer
_INVITE = re.compile(r"(?i)\b(anything else|what would you like(?: me)? to do|what(?:'s| is) next|how (?:else )?can i help|"
                     r"what (?:else )?can i do|what else)\b")
# she acknowledges and acts or checks first ("Hold on, I'll check", "Okay, I'll open the notes now")
_COMMIT = re.compile(r"^(?:(?:okay|ok|sure|yes|yeah|alright|right|um|uh|so)\s+)*(?:i'll|i will|let me|i'm going to|"
                     r"i am going to|hold on|hang on|one (?:second|moment|sec)|just a (?:second|moment|sec)|"
                     r"give me a (?:second|moment|sec))\b")
_REQUEST_START = {"add", "make", "please", "now", "save", "create", "change", "put", "can", "could", "would", "set",
                  "insert", "delete", "remove", "sort", "move", "colour", "color", "while", "next", "then", "also"}


@dataclass(frozen=True)
class OwedQuestion:
    """The question the user owes an answer to."""

    text: str
    kind: str  # choice | yes_no | invite | open
    options: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "kind": self.kind, "options": list(self.options)}


@dataclass(frozen=True)
class AnswerVerdict:
    answered: bool
    how: str  # named_option | deictic(_with_pointer) | deferral | commit | next_request | yes_no | place | number | content_overlap | short_answer | none
    matched: Optional[str] = None
    detail: dict = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _norm(text: str) -> str:
    return " ".join(_WORD.findall((text or "").lower().replace("’", "'")))


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.findall(text or "") if s.strip()]


def _strip_lead(words: list[str]) -> list[str]:
    while words and words[0].lower().replace("\u2019", "'") in _STOP:
        words = words[1:]
    return words


def _options(question: str) -> tuple[str, ...]:
    """``A or B?`` / ``A, B, or C?`` / ``...: A or B?`` -> the options (leading function words dropped)."""
    q = question.strip().rstrip(" ?\"')").replace("\u2019", "'")
    if ":" in q and re.search(r"\bor\b", q.rsplit(":", 1)[1], re.IGNORECASE):
        q = q.rsplit(":", 1)[1]
    m = list(re.finditer(r"\s+or\s+", q, re.IGNORECASE))
    if not m:
        return ()
    left, right = q[: m[-1].start()], q[m[-1].end():]
    items = [x.strip() for x in left.split(",") if x.strip()]
    if not items:
        return ()
    opts = [items[-1]]
    for prev in reversed(items[:-1]):
        if len(prev.split()) > 3:
            break
        opts.insert(0, prev)
    if len(opts[0].split()) > 3:  # "Do you want formulas" -> its last words
        opts[0] = " ".join(opts[0].split()[-3:])
    opts.append(right)
    out = []
    for o in opts:
        w = _strip_lead(o.strip(" .\"'").split())
        if w:
            out.append(" ".join(w))
    return tuple(out) if len(out) >= 2 else ()


def find_owed_question(agent_text: str) -> Optional[OwedQuestion]:
    """The last question in the agent's speech, with its kind and options; None when it asked nothing."""
    text = (agent_text or "").replace(INCOMPLETE_MARK, "").strip()
    qs = [s for s in _sentences(text) if s.rstrip("\"')").endswith("?")]
    if not qs:
        return None
    q = qs[-1]
    opts = _options(q) if re.search(r"\bor\b", q, re.IGNORECASE) else ()
    if opts:
        return OwedQuestion(text=q, kind="choice", options=opts)
    words = _WORD.findall(q.lower().replace("’", "'"))
    if _INVITE.search(q):
        return OwedQuestion(text=q, kind="invite")
    if words and words[0] in _AUX and not (_WH & set(words[1:6])):  # "Could you tell me which ..." is open
        return OwedQuestion(text=q, kind="yes_no")
    return OwedQuestion(text=q, kind="open")


def _has_phrase(norm_reply: str, phrases: Iterable[str]) -> Optional[str]:
    padded = f" {norm_reply} "
    for p in phrases:
        if f" {_norm(p)} " in padded:
            return p
    return None


def _content_words(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower().replace("’", "'")) if len(w) >= 3 and w not in _STOP}


def judge_answer(question: OwedQuestion, reply: str, *, pointed: bool = False) -> AnswerVerdict:
    """Does ``reply`` (a spoken line) answer ``question``? ``pointed``: the user pointed since the question."""
    nr = _norm(reply)
    if not nr:
        return AnswerVerdict(False, "none")
    if question.kind == "choice":
        sr = _squash(reply)
        for opt in question.options:
            so = _squash(opt)
            if so and so in sr:
                return AnswerVerdict(True, "named_option", opt)
        lasts = [(_WORD.findall(o.lower()) or [""])[-1] for o in question.options]
        words = set(_WORD.findall(nr))
        for opt, last in zip(question.options, lasts):
            if len(last) >= 4 and last not in _STOP and lasts.count(last) == 1 and last in words:
                return AnswerVerdict(True, "named_option", opt, {"by": "last word"})
    d = _has_phrase(nr, _DEICTIC)
    if d:
        return AnswerVerdict(True, "deictic_with_pointer" if pointed else "deictic", d)
    d = _has_phrase(nr, _DEFER)
    if d:
        return AnswerVerdict(True, "deferral", d)
    m = _COMMIT.match(nr)
    if m:
        return AnswerVerdict(True, "commit", m.group(0))  # not moving on: she acts on it or checks first
    if question.kind == "invite":
        return AnswerVerdict(True, "next_request")
    if question.kind == "choice":  # a shared word ("the price") does not pick an option
        return AnswerVerdict(False, "none", detail={"options": list(question.options)})
    if question.kind == "yes_no":
        head = " ".join(nr.split()[:4])
        d = _has_phrase(head, _YES_NO)
        if d:
            return AnswerVerdict(True, "yes_no", d)
    if question.kind == "open" and re.match(r"(?i)\s*where\b", question.text):
        d = _has_phrase(nr, _PLACE)
        if d:
            return AnswerVerdict(True, "place", d)
    m = _NUMBER.search(nr)
    if m and question.kind == "open" and re.match(r"(?i)\s*(how many|how much|what)\b", question.text):
        return AnswerVerdict(True, "number", m.group(0))
    shared = sorted(_content_words(question.text) & _content_words(reply))
    if shared:
        return AnswerVerdict(True, "content_overlap", shared[0], {"shared": shared})
    words = _WORD.findall(nr)
    if question.kind == "open" and len(words) <= 6 and words[0] not in _REQUEST_START:
        return AnswerVerdict(True, "short_answer")
    return AnswerVerdict(False, "none")


def _role(m: Any) -> str:
    return str(getattr(m, "role", None) or (m.get("role") if isinstance(m, dict) else "") or "")


def _text(m: Any) -> str:
    c = getattr(m, "content", None) if not isinstance(m, dict) else m.get("content")
    return c if isinstance(c, str) else ""


def _tool_names(m: Any) -> list[str]:
    tcs = getattr(m, "tool_calls", None) if not isinstance(m, dict) else m.get("tool_calls")
    out = []
    for tc in tcs or []:
        name = getattr(tc, "name", None) if not isinstance(tc, dict) else (tc.get("name") or (tc.get("function") or {}).get("name"))
        if name:
            out.append(str(name))
    return out


def owed_from_messages(
    messages: Sequence[Any], *, agent_role: str = "assistant", user_role: str = "user",
    pointing_tools: Sequence[str] = ("point_at",),
) -> tuple[Optional[OwedQuestion], bool, str]:
    """From a role-tagged history (the user's own view, before any role flip): the owed question, whether the user
 pointed since the agent's speech began, and the agent's text since her last spoken line.

 Her last spoken line is her last ``user_role`` message with text. A tool call of hers (pointing) is not a
 spoken line, so a question asked before it is still owed after it. A turn still being spoken (Tau Voice's
 incomplete mark) owes nothing yet.
 """
    last_user = -1
    for i, m in enumerate(messages):
        if _role(m) == user_role and _text(m).strip():
            last_user = i
    agent_parts: list[str] = []
    first_agent = None
    for i in range(last_user + 1, len(messages)):
        m = messages[i]
        if _role(m) == agent_role and _text(m).strip():
            agent_parts.append(_text(m).strip())
            if first_agent is None:
                first_agent = i
    said = " ".join(agent_parts)
    if not said or INCOMPLETE_MARK in said:
        return None, False, said
    q = find_owed_question(said)
    pointed = False
    if q is not None and first_agent is not None:
        pointed = any(
            _role(m) == user_role and any(n in pointing_tools for n in _tool_names(m))
            for m in messages[first_agent:]
        )
    return q, pointed, said
