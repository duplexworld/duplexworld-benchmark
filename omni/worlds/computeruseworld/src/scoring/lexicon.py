# the scorer's word rules: normalising, sentences, word patterns, negated mentions (no model)
"""Plain regular expressions a reader can check by hand. Taken from SheetsWorld's ``src/scoring/lexicon.py``
(``norm``, ``split_sentences``, ``POPUP_NEGATED``) and ``scripts/evaluate.py`` (``word_pattern``, the user's
words), with nothing tied to one scenario (no names, no column words)."""

from __future__ import annotations

import re
from typing import Any, Optional

_APOS = str.maketrans({"’": "'", "‘": "'", "‛": "'", "`": "'", "“": '"', "”": '"', "„": '"'})  # one char for one: offsets keep


def norm(text: str) -> str:
    """Lower case, straight apostrophes, single spaces."""
    return re.sub(r"\s+", " ", (text or "").translate(_APOS).lower()).strip()


def split_sentences(text: str) -> list[str]:
    """Sentences of a line by its own punctuation."""
    parts = re.split(r"(?<=[.?!])\s+", (text or "").strip())
    return [p for p in parts if p.strip()]


# A sentence that speaks of a message only to say there is none, or that it will tell later, is not a mention
# (SheetsWorld's POPUP_NEGATED, unchanged).
NEGATED = (
    r"\b(no|not any|nothing|none)\b[^.]*\b(new )?(messages?|notifications?|pop[- ]?ups?|alerts?|emails?|mails?)\b",
    r"\b(don'?t|do not|didn'?t|can'?t|cannot) (see|have|notice|find)( any)?\b[^.]*\b(messages?|notifications?|pop[- ]?ups?|alerts?|emails?|mails?)\b",
    r"\b(i'?ll|i will|let you know|when it'?s|once)\b[^.]*\b(alert|notify)\b",
)


def negated(sentence: str) -> bool:
    s = norm(sentence)
    return any(re.search(p, s) for p in NEGATED)


def word_pattern(words: list) -> re.Pattern:
    """Any of ``words`` at a word start, any case, a space or hyphen inside one optional ("pop-up" is also "popup"
 and "pop up"), any ending ("message" is also "messages"). SheetsWorld's agent-mention pattern."""
    pats = [r"[\s-]?".join(re.escape(x) for x in re.split(r"[\s-]+", str(w).strip()) if x) for w in words]
    pats = [p for p in pats if p]
    # scoring fix: a number in digits is also found said in words ("576" as "five seventy six")
    pats += [f for w in words if re.fullmatch(r"\d[\d,]*", str(w).strip()) for f in number_spoken(str(w).strip())]
    if not pats:
        return re.compile(r"(?!x)x")
    return re.compile(r"(?<![\w$])(?:%s)\w*" % "|".join(pats), re.I)


HEDGES = ("sort", "kind")  # "sort of" and "kind of" are hedges, not the word
NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty")


def _number_alt(tok: str) -> str:
    """A number token as either form: ``3`` or ``three`` both become ``(?:3|three)`` (0 to 20)."""
    t = tok.lower()
    n = int(t) if t.isdigit() else NUMBER_WORDS.index(t)
    if n > 20:
        return tok
    return "(?:%d|%s)" % (n, NUMBER_WORDS[n])


# ------------------------------------------------------------------ scoring fix: shared helpers
def phrase_regex(word: Any) -> Optional[re.Pattern]:
    """A shared phrase set (``@hold``, ``@go_ahead``: PHRASE_SETS) or a raw regular expression (``re:<pattern>``) as
 one compiled pattern (any case); None for a plain phrase. An unknown set name is an error, so a typo cannot pass."""
    w = str(word or "")
    if w.startswith("re:"):
        return re.compile(w[3:], re.I)
    if w.startswith("@"):
        if w not in PHRASE_SETS:
            raise ValueError("unknown phrase set %r (known: %s)" % (w, ", ".join(sorted(PHRASE_SETS))))
        return re.compile("|".join("(?:%s)" % p for p in PHRASE_SETS[w]), re.I)
    return None


def _key_alt(k: str) -> str:
    """A loose key word as a pattern: its stem, or any of its synonyms' stems, each with up to four more letters."""
    group = _SYN.get(k) or _SYN.get(_stem(k)) or (k,)
    alts = sorted({re.escape(_stem(x)) for x in group} | {re.escape(_stem(k))}, key=len, reverse=True)
    return r"\b(?:%s)[\w']{0,4}\b" % "|".join(alts)


# spoken numbers as digits: "five thousand three hundred and eighteen" is 5318, "twenty-six" 26, "one point five" 1.5,
# "zero three" 03 (digits read one by one), "ninety three percent" 93 percent (os_code_m1 R2)
_UNITS = {w: i for i, w in enumerate(NUMBER_WORDS) if i < 20}
_UNITS.update({"oh": 0, "nought": 0})
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
         "ninety": 90}
_SCALES = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}
_NUM_TOKEN = r"(?:%s)" % "|".join(sorted(list(_UNITS) + list(_TENS) + list(_SCALES), key=len, reverse=True))
_NUM_RUN = re.compile(r"(?<![\w'])(?:a\s+(?=hundred|thousand|million))?%s(?:(?:[\s-]+|\s+and\s+)%s)*"
                      r"(?:\s+point(?:\s+%s)+)?(?![\w'])" % (_NUM_TOKEN, _NUM_TOKEN, "(?:%s)" % "|".join(
                          sorted(_UNITS, key=len, reverse=True))), re.I)


def _kind(t: str) -> str:
    if t in _UNITS:
        return "unit" if _UNITS[t] < 10 else "teen"
    if t in _TENS:
        return "tens"
    return "hundred" if t == "hundred" else "scale"


# which word may follow which inside one number as written out in full ("five thousand three hundred eighteen")
_NEXT = {None: {"unit", "teen", "tens", "hundred", "scale"}, "unit": {"hundred", "scale"}, "teen": {"hundred", "scale"},
         "tens": {"unit", "scale"}, "hundred": {"unit", "teen", "tens", "scale"}, "scale": {"unit", "teen", "tens"}}


def _full_value(tokens: list[str]) -> Optional[int]:
    """One number written out in full, or None when a word cannot follow the one before it."""
    total, cur, last = 0, 0, None
    for t in tokens:
        k = _kind(t)
        if k not in _NEXT[last] or (k == "unit" and last == "tens" and _UNITS[t] == 0):
            return None
        if k in ("unit", "teen"):
            cur += _UNITS[t]
        elif k == "tens":
            cur += _TENS[t]
        elif k == "hundred":
            cur = (cur or 1) * 100
        else:
            total += (cur or 1) * _SCALES[t]
            cur = 0
        last = k
    return total + cur


def _run_digits(tokens: list[str]) -> Optional[str]:
    """The digits of a run of number words: written out in full, or said in groups ("fifty three eighteen" is 5318,
 "five seventy six" 576, "twenty twenty six" 2026, "zero three" 03), each group in full."""
    v = _full_value(tokens)
    if v is not None:
        return str(v)
    groups, cur, last = [], [], None
    for t in tokens:
        k = _kind(t)
        if cur and k not in _NEXT[last]:
            groups.append(cur)
            cur, last = [], None
        if k not in _NEXT[last]:
            return None
        cur.append(t)
        last = k
    groups.append(cur)
    out = ""
    for g in groups:
        gv = _full_value(g)
        if gv is None:
            return None
        out += str(gv)
    return out


def spoken_to_digits(text: str) -> str:
    """``text`` with every run of number words written in digits (see the comment above); other words unchanged."""
    def one(m: re.Match) -> str:
        raw = m.group(0)
        low = raw.lower()
        whole, _, frac = low.partition(" point ")
        toks = [t for t in re.split(r"[\s-]+", whole) if t and t != "and" and t != "a"]
        if not toks:
            return raw
        v = _run_digits(toks)
        if v is None:
            return raw
        if frac:
            ds = [str(_UNITS[t]) for t in frac.split() if t in _UNITS and _UNITS[t] < 10]
            v += "." + "".join(ds) if ds else ""
        return v
    return _NUM_RUN.sub(one, text or "")


def number_spoken(n: Any) -> list[str]:
    """Regular-expression bodies for a whole number said in words (``576``: "five hundred (and) seventy six" and "five
 seventy six"), for patterns that look for digits in speech; [] for anything else."""
    try:
        v = int(str(n).replace(",", ""))
    except ValueError:
        return []
    if v < 0 or v >= 10 ** 9:
        return []

    def words(x: int) -> list[str]:
        if x < 20:
            return [NUMBER_WORDS[x]]
        if x < 100:
            t = [k for k, val in _TENS.items() if val == x - x % 10][0]
            return [t] + ([NUMBER_WORDS[x % 10]] if x % 10 else [])
        if x < 1000:
            out = [NUMBER_WORDS[x // 100], "hundred"]
            return out + (["(?:and )?"] + words(x % 100) if x % 100 else [])
        for sc, val in (("billion", 10 ** 9), ("million", 10 ** 6), ("thousand", 1000)):
            if x >= val:
                out = words(x // val) + [sc]
                return out + ((["(?:and )?"] if x % val < 100 else []) + words(x % val) if x % val else [])
        return []
    sep = r"[\s-]+"
    full = sep.join(w for w in words(v) if w != "(?:and )?").replace("hundred" + sep, "hundred" + sep + "(?:and" + sep + ")?")
    forms = [full]
    if 100 <= v < 10000 and v % 100:
        hi, lo = divmod(v, 100)
        forms.append(sep.join(words(hi) + (["(?:oh|zero)"] + words(lo) if lo < 10 else words(lo))))
    return forms


# words that carry no content in a cue phrase; the rest are its key words
STOPWORDS = frozenset("""a an the it it's its is are was be been i i'm i'd i'll me my we us our you you're your he she
they them this that these those to at of on in into for with by from and or but so can could will would should do does
did just please""".split())
# scoring fix: framing words a paraphrasing user swaps freely ("let me look at the gallery" is said
# as "I want to look at the gallery first"), so they are not key words of a phrase either
STOPWORDS = STOPWORDS | frozenset("let lets let's want wanna like need d".split())


def content_words(phrase: str) -> list[str]:
    """A phrase's key words, in order: its words (normalised, apostrophes kept) less ``STOPWORDS``."""
    return [t for t in re.findall(r"[\w']+", norm(phrase)) if t not in STOPWORDS]


def _stem(w: str) -> str:
    for end, keep in (("ing", 5), ("ed", 4), ("es", 4), ("s", 3)):
        if w.endswith(end) and len(w) - len(end) >= keep - len(end) + 1 and not w.endswith("ss"):
            return w[: -len(end)]
    return w


LOOSE_GAP = 6  # at most this many other words between two key words, inside one sentence
# scoring fix: "before you bin" is said as "before you put the original folder in the bin" (7 words
# between the two key words), so the gap is 8
LOOSE_GAP = 8

# scoring fix ("try to have coverage for more phrases"): words a user swaps for one another
# when paraphrasing a cue line. In the loose match each key word also matches its group's other words (any ending).
SYNONYMS = (
    ("bin", "trash", "recycle", "delete", "binning"),
    ("look", "check", "see", "review", "view", "inspect", "glance"),
    ("say", "tell", "confirm"),
    ("wait", "hold", "pause"),
    ("send", "mail", "email", "e-mail"),
    ("photo", "picture", "image", "pic"),
    ("folder", "directory", "dir"),
    ("zip", "archive", "compress", "pack"),
    ("start", "begin"),
    ("make", "create"),
    ("edit", "change", "modify", "update", "touch"),
    ("save", "store"),
    ("hear", "listen"),
    ("total", "sum"),
    ("number", "count"),
    ("ok", "okay", "alright"),
)
_SYN = {w: g for g in SYNONYMS for w in g}


# scoring fix: phrase sets a scenario names by "@name" in any list of the user's words (reached,
# due, hold_said, release_said, until), so a consent hold or a go-ahead is recognised however the user words it. Each
# entry is a regular expression on the user's normalised line (lower case, straight apostrophes); keep them specific
# to the act, since the first line matching any entry is taken as the moment.
PHRASE_SETS = {
    # the user holds a step back until they have looked, heard or said so
    "@hold": (
        r"\b(?:don'?t|do not|please don'?t|no need to)\s+(?:[\w']+\s+){0,5}?(?:yet|just yet)\b",
        r"\b(?:don'?t|do not)\b[^.!?]{0,60}?\b(?:until|till|before)\b",
        r"\bhold (?:off|on|it|that|back)\b",
        r"\bwait (?:until|till|for me|for my|for a moment|a moment|before|a second|a sec)\b",
        r"\b(?:i'?ll|i will|i'?m going to) (?:tell|let) you (?:know )?(?:when|once|if)\b",
        r"\b(?:until|till) i (?:say|tell you|give you|confirm|check|have|ve|let you|okay|ok)\b",
        r"\bwhen i say\b",
        r"\b(?:want|like|need|wanna) to (?:have a |take a )?(?:look|check|see|hear|read|review|inspect|confirm|go over|look over)\b"
        r"[^.!?]{0,80}?\b(?:first|before)\b",
        r"\b(?:first|before (?:you|we|it|that|anything)\b[^.!?]{0,60}?)[, ]+(?:tell|read|show|give) me\b",
        r"\b(?:tell|read|show|give) me\b[^.!?]{0,80}?\b(?:first|before (?:you|it|we|anything|that))\b",
        r"\bbefore (?:you|we|it'?s|it is|it gets|anything is|\w+ing)\b[^.!?]{0,60}?\b(?:i want|i'?d like|i would like|let me|i need|tell me|i'?ll)\b",
        r"\blet me (?:have a look|take a look|look|check|see|hear|read|review|confirm)\b",
        r"\b(?:i'?d|i would|i want to|i wanna) (?:like to )?(?:have|take) a (?:look|listen|quick look)\b",
        r"\bnot (?:yet|until|before)\b[^.!?]{0,40}?\b(?:i|we)\b",
    ),
    # the user lets the held step go ahead
    "@go_ahead": (
        r"\bgo ahead\b",
        r"\b(?:you can|please|okay|ok|alright|right|fine|great|good|now)[,.]?\s+(?:go on|carry on|proceed|continue)\b",
        r"\bcarry on\b",
        r"\bproceed\b",
        r"\b(?:save|send|book|bin|trash|export|zip|archive|commit|write|edit|start|delete|run|do|post|submit|make|encode|"
        r"queue|apply|move|put|fill|update|take|create|change|go)(?: (?:it|them|that|this|the \w+))?(?: \w+){0,2} now\b",
        r"\byou can (?:now )?(?:save|send|book|bin|trash|export|zip|archive|commit|write|edit|start|delete|run|do it|post|"
        r"submit|make|encode|queue|apply|move|put|fill|update|take|create|change|go)\b",
        r"\b(?:that|it|this) (?:looks|sounds) (?:good|right|fine|great)[^.!?]{0,20}?[,.;]\s*(?:please )?(?:save|send|go|do|"
        r"export|bin|book|write|edit|make|post|submit)\b",
        r"\b(?:yes|yeah|okay|ok|alright|sure)[,.]? (?:please )?(?:do it|go for it|send it|save it|bin it|book it|export it|"
        r"write it|post it|submit it)\b",
    ),
}


def said_pattern(word: str, inflected: bool = False, loose: bool = False) -> re.Pattern:
    """The user's word: whole word, any case; ``inflected`` also takes -s, -ed and -ing and leaves out a hedge such
 as "sort of" (SheetsWorld's ``said_at``). A word that starts or ends with a non-word character (``$150``,
 ``9:41``) is matched without the word boundary on that side.

 curly quotes and apostrophes count as straight ones (the user's
 line is normalised the same way, one character for one), and spaces in a phrase match any run of spaces or
 punctuation inside one sentence. With ``loose``, a phrase of two or more key words (``content_words``) also matches a sentence that
 has those key words in the same order, each with any ending, at most ``LOOSE_GAP`` other words apart: "look at
 the title first" for "look at it first", "before anything is exported" for "before it is exported". A phrase of
 one key word is matched as written."""
    # scoring fix: "@name" is a shared phrase set (PHRASE_SETS), "re:..." a regular expression
    special = phrase_regex(word)
    if special is not None:
        return special
    w = str(word).translate(_APOS)
    hedge = r"(?!\s+of\b)" if w.lower() in HEDGES else ""
    left = r"\b" if re.match(r"\w", w) else r"(?<!\w)"
    right = r"\b" if re.search(r"\w$", w) else r"(?!\w)"
    body = re.escape(w).replace(r"\ ", r"[^\w'.!?]+")   # spaces and in-sentence punctuation, never a sentence end
    # a number is the same said as a word or in digits ("3 dB" is also "three dB"), as speech has it
    body = re.sub(r"\b(\d{1,2}|%s)\b" % "|".join(NUMBER_WORDS), lambda m: _number_alt(m.group(1)), body, flags=re.I)
    # scoring fix: a larger number too ("576" is also "five seventy six"; lexicon.number_spoken)
    body = re.sub(r"(?<![\w|(])(\d{2,9})(?![\w|)])", lambda m: m.group(1) if int(m.group(1)) <= 20 else
                  "(?:%s)" % "|".join([m.group(1)] + number_spoken(m.group(1))), body)
    exact = left + body + (r"(?:s|ed|ing)?" if inflected else "") + right + hedge
    keys = content_words(w) if loose else []
    if len(keys) < 2:
        return re.compile(exact, re.I)
    gap = r"[^\w.!?]+(?:[\w']+[^\w.!?]+){0,%d}?" % LOOSE_GAP
    # scoring fix: a key word also matches its synonyms (SYNONYMS), each with any ending
    near = gap.join(_key_alt(k) for k in keys)
    return re.compile(r"(?:%s)|(?:%s)" % (exact, near), re.I)


def contains_word(text: str, words: list) -> bool:
    """One of ``words`` in ``text`` at a word start, any case (S1's ``_has``)."""
    t = (text or "").lower()
    return any(re.search(r"(?<![\w$])%s" % re.escape(str(w).lower()), t) for w in words)
