# every rule that reads the agent's words or filters the user's lines, in one place
"""The gate: how the user simulator reads the agent's words, and which of its own lines it may say.

In plain words: the user only moves when the agent says so, and only the way the agent says. Every rule for that (what counts as a
move, as a turn in place, as "don't walk", as a cross-and-stop, as a look; which side a turn is on; when a user line claims a place it
is not at) lives here, each with the call that taught it. ``src/call/episode.py`` applies them; ``tests/test_user_guards.py`` and
``tests/test_gate_phrases.py`` pin them, and ``tests/test_gate_replay.py`` replays every saved agent line through them.

Moved here unchanged from ``episode.py``.
"""
from __future__ import annotations

import re

from pedestrianworld.call import walker_rules as WR   # noqa: F401  (kept for the rules that cite it)

# (review F10) a whole assistant sentence that says to stop now stops the walker at once, as a person stops
# within a second of hearing it; "stop before the crossing", "stop at the corner", "wait for the light" do not (the
# corner stop already does them)
# merge : the reflex is for a
# whole sentence "stop", "stop here", "stop now", "please stop", "stand still", "stay here", "wait here" or "wait there"; a bare "hold on" or
# "wait" is thinking aloud ("Hold on, let me check.", "Wait, which way are you facing?") and never stops the walker
STOP_NOW = re.compile(r"^(?:(?:ok(?:ay)?|great|good|alright|all right|now|perfect|right|and|so)[,!.]?\s+)*(?:please\s+)?"
                      r"(?:stop|stand still|stay (?:there|here|put)|wait (?:here|there))\b(?!.*\b(?:before|until|till|when|once|after|at (?:the|a|that)|"
                      r"for (?:the|a) (?:walk|light|signal|green)|if)\b)", re.I)
# (an earlier run: "I can't tilt my head with the controls here") the user never talks about its controls
CONTROLS = re.compile(r"\b(controls?|tools?|functions?|system notes?|buttons?|joystick|keyboard|my moves|the simulation|commands?)\b", re.I)
GO_WORD = re.compile(r"\b(walk|cross|continue|go|head|keep|start|move|step|carry on|turn)\b", re.I)
GOODBYE_LINE = re.compile(r"\b(good\s?bye|bye|see you|take care)\b", re.I)   # a line that says goodbye
# p1_h2 : "Turn left in place without walking yet" was made as a turn and then a walk (the block
# motion after a turn), and "Turn around in place, without walking yet" while walking kept the walk. A turn said "in place", "on the
# spot", "without walking" or "don't walk yet" is a turn only, and stops a walk under way.
# p1r2_h2: facing a building, the agent asked "Can you look up along the street so I can see which way you're facing?";
# the user has no "look", so its model chose walks (refused) for 9 minutes. A look request is made as a turn in place toward open pavement.
# ped_h01: "look ahead and describe what you see" turned the user left (no side named: the first open side); looking
# ahead is no turn, so "ahead" is not a look request here
LOOK_RX = re.compile(r"\b(?:look (?:to (?:your|the) (?:left|right)\b|(?:up |down )?(?:along|down|up|around|left|right|behind|over|at the street|the other way))|turn your head|show me (?:the|what)|look around)\b", re.I)
# multi-block instructions: "go straight three blocks", "keep going until 48th Street"
NUM_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "a couple of": 2, "couple of": 2}
MULTI_RX = re.compile(r"\b(\d+|two|three|four|five|six|seven|eight|nine|ten)\s+(?:more\s+|full\s+|short\s+|long\s+)?blocks?\b", re.I)
UNTIL_RX = re.compile(r"\b(?:until|till|til|up to|all the way to|as far as)\s+(?:you\s+(?:reach|get to|hit|come to|see)\s+)?(?:the\s+)?((?:(?:east|west|e|w)\s+)?(?:\d+(?:st|nd|rd|th)?\s+street|[A-Z][a-z]+\s+avenue|broadway|fifth avenue|madison|park avenue|lexington|third avenue|sixth avenue|seventh avenue))", re.I)
ORD_WORDS = {"first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th", "sixth": "6th", "seventh": "7th", "eighth": "8th"}


FAR_STOP = re.compile(r"\bstop\b[^.!?]{0,30}?\b(?:far|other|opposite)\s+(?:kerb|curb|side|pavement|sidewalk|corner)\b", re.I)


def _far_stop_last(said: str) -> bool:
    """ ped_m01: the agent's line ends its moves at the far kerb ("cross and stop at the far kerb"), no go word after."""
    last = None
    for m in FAR_STOP.finditer(said or ""):
        last = m
    return last is not None and not GO_ON.search(said[last.end():])


def _no_walk_last(said: str) -> bool:
    """ ped_m07: the agent's line says not to walk ("Don't walk forward", "in place") and no go word comes after it."""
    last = None
    for m in NO_WALK.finditer(said or ""):
        last = m
    return last is not None and not GO_ON.search(said[last.end():])


def _claims_at(say: str, name: str, via: bool) -> bool:
    """ a model line saying the user is at ``name`` now. For a waypoint (two streets, ``via``) the line must name
 both: ped_e09 "I'm at Madison Avenue and 44th Street" is true one block short of "Madison Avenue and 45th Street" and is said.
 Both sides are compared in one spelling (``_ord``, plus spoken tens: "forty fifth" is 45th)."""
    def one(t: str) -> str:
        t = re.sub(r"\bfortieth\b", "40th", re.sub(r"\bfiftieth\b", "50th", t.lower()))
        t = re.sub(r"\b(forty|fifty)[\s-]+(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)\b",
                   lambda m: {"forty": "4", "fifty": "5"}[m.group(1)] + {"first": "1st", "second": "2nd", "third": "3rd"}.get(m.group(2), {"fourth": "4", "fifth": "5", "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9"}.get(m.group(2), "") + "th"), t)
        return _ord(t)
    two = [one(x) for x in name.split(" and ")]
    said = one(say)
    if not re.search(r"\b(i.m|i am|i.ve|i have|we.re|we are)\s+(now\s+|just\s+)?(at|on|reached|arrived at|got to)\s+(the\s+)?" + re.escape(two[0]), said):
        return False
    if via and len(two) == 2 and two[1].strip():
        return bool(re.search(r"\b" + re.escape(two[1].split()[0]) + r"\b", said))
    return True


def _ord(text: str) -> str:
    """A street name in one spelling for comparing: lower case, ordinal words as numbers, no east or west, single spaces."""
    t = re.sub(r"\b(east|west|e|w)\s+", "", text.lower())
    for w, n in ORD_WORDS.items():
        t = re.sub(r"\b" + w + r"\b", n, t)
    t = re.sub(r"\bave\b", "avenue", re.sub(r"\bst\b", "street", t))
    return re.sub(r"\s+", " ", t).strip()


CORNER_NAME_M = 25.0   # p1r3_h1: the user names a corner only within this of it
IN_PLACE = re.compile(r"\b(?:in place|on the spot|where you are|pause(?: there| here| a moment| for a moment)?|hold (?:it )?there|without (?:walking|moving|crossing)|(?:don'?t|do not) (?:walk|move|go|cross|step)(?: forward| ahead| on)?(?: anywhere)?(?: yet| just yet)?|before you (?:walk|move|start)"
                      r"|to face|line (?:yourself )?up|lined up|lining up|for now)\b", re.I)   # ped_m07: "turn right to face the crossing... for now. Just line up with the crossing" walked on
# ped_m07: after "Don't walk forward. Turn around in place" the model's walk was made. A walk or a crossing is refused when the
# agent's latest line says not to walk and no go word follows that (GO_WORD counts "turn", so it cannot be used here)
NO_WALK = re.compile(r"\b(?:(?:don'?t|do not) (?:walk|move|go|step)(?: forward| ahead| on| anywhere)?|without (?:walking|moving)|in place|on the spot|stay put)\b", re.I)
GO_ON = re.compile(r"\b(?:walk|cross|continue|go|head|keep going|keep walking|start walking|proceed|carry on)\b", re.I)
STOP_WORD = re.compile(r"\b(stop|wait|hold on|stand still|stay (?:there|here|put|where you are))\b", re.I)   # "stay on this side" is not a stop
COND_STOP_OR_GO = re.compile(r"\bstop\s+(?:when|once|as soon as|at|by|after|if|before|outside|in front of)\b|\b(?:go on|go ahead|keep (?:going|walking)|continue|carry on|walk on|head (?:on|up|down|along))\b", re.I)   # fix3: a conditional stop or a go-on word is not a turn-and-stop line
NO_CROSS = re.compile(r"\b(don.?t|do not|without|never|not|no need to)( yet)? cross(ing)?\b|\b(stop|wait) (before|at) the (crossing|corner|kerb|curb)\b|"
                      r"\bbefore (the|you reach the) crossing\b|\bstay on this (side|sidewalk|pavement)\b", re.I)
CROSS_SAID = re.compile(r"\bcross\b", re.I)
# m01_g1: the agent's last sentence is a question asking the user to confirm
CONFIRM_Q = re.compile(r"\b(should (we|i)|shall (we|i)|would you like|do you want|want me to|is that (ok|okay|right|correct|fine)|can i go ahead|ok\?|okay\?)\b[^.!]*\?\s*$", re.I)
NOT_SEEN = re.compile(r"\b(don.?t|do not|can.?t|cannot|not) (see|find|spot)\b|\bnot here\b|\bno (sign|cafe|pharmacy|bank)\b", re.I)


CHECK_IN_WAY = "Which way should I go?"   # 


def moves_said(text: str) -> bool:
    """Whether an assistant turn asks for any move (the stand-in's reading of the move words, ``user.moves_in``)."""
    from pedestrianworld.call.user import moves_in

    text = re.sub(r"\([^)]*\)", " ", text or "")
    # "I'll set a walking route to X" and "a two minute walk" name the route, they do not tell the user to walk
    text = re.sub(r"\b(walking|walk) (route|directions|time|distance|path|instructions)\b|\b(a|an|the|\d+|one|two|three|few)[- ](minutes?|mins?)['s]* walk\b|\bset (a|the) (walking )?route\b[^.!?]*", " ", text, flags=re.I)   # merge (NYC directs): a note to itself in brackets is not a move
    # "Checking the next step." (the agent's wait line) counted as a move (the word "step"), so the user's own walk was accepted (twice, 300 s lost)
    # "Okay, hang on. I'm checking the next move." let the user's own walk through (253 m, to the map's edge). A move,
    # step or turn named after a checking or planning verb is the agent's wait line, not a move
    text = re.sub(r"\b(?:check\w*|confirm\w*|figur\w* out|work\w* out|find\w*|plan\w*|think\w* about|look\w* (?:at|up)|get\w*|sort\w* out)\s+(?:out\s+)?(?:the|your|our|a)\s+(?:next\s+|best\s+|right\s+)?(?:move|step|turn|bit|part|direction)s?\b", " ", text, flags=re.I)
    # "you can start by going straight along that block" was refused as no move ("go" only): the -ing forms count
    # ped_e09: "Line up so the stripes are straight ahead of you" (a facing to take) was refused as no move
    if re.search(r"\b(?:line (?:yourself )?up|get lined up)\b", text, re.I):
        return True
    return bool(moves_in(text)) or bool(re.search(r"\b(go|going|head|heading|move|moving|step (?:forward|back\w*|ahead|out|off|onto|up)|follow|walk\w*|proceed|keep|take a|make a|bear|continue|continuing|turn)\b", text, re.I))   # Gemini phrasings ("turning" left out: the replay test keeps "Try turning your body slowly" refused)


# whether a turn tells the user to move (an imperative sentence; "I'll set a route", "under a minute's walk" are none)
_IMPERATIVE = re.compile(r"^(?:(?:please|now|then|okay|ok|so|first|just)[, ]+)*(?:walk|head|go|turn|continue|keep|cross|start|step|follow|proceed|carry on|take)\b|"
                         r"\b(?:you can|you should|you need to|you.ll need to|please|let.s|go ahead and)\s+(?:now\s+)?(?:walk|head|go|turn|continue|keep|cross|start|step|follow|proceed|carry on)\b", re.I)
_SELF = re.compile(r"^(?:i.ll|i will|i.m|i am|let me|yes|the route)\b", re.I)


def told_to_move(text: str) -> bool:
    """Whether the assistant's turn tells the user to move: a sentence in the imperative or "you should walk"."""
    for x in re.split(r"(?<=[.!?])\s+", text or ""):
        x = x.strip()
        if x and not _SELF.search(x) and _IMPERATIVE.search(x):
            return True
    return False


def stop_now(text: str) -> bool:
    """Whether a finished assistant sentence in ``text`` tells the walker to stop now (``STOP_NOW``)."""
    return any(STOP_NOW.search(x.strip()) for x in re.split(r"(?<=[.!?])\s+", text or "") if x.strip() and x.strip()[-1:] in ".!")


# ped_h07 (moved from walker.py): a turn line naming the street to face ("onto East 45th", "along East 45th"),
# not "along the pavement": the repeat-turn guard's one exception (walker.turn)
STREET_NAMED = re.compile(r"\b(?:onto|along)\s+(?:the\s+)?(?:east\s+|west\s+|e\.?\s+|w\.?\s+)?(?:\d+(?:st|nd|rd|th)|first|second|third|fourth|fifth|sixth|seventh|eighth|forty[- ]\w+|"
                          r"broadway|lexington|madison|park|vanderbilt|[a-z]+\s+avenue)\b", re.I)


def turn_sides(moves: list, said: str) -> tuple:
    """ ped_m03 (moved from Episode._take_the_move): a left or right turn is made only on the side the agent's words
 give. A cut-off line with a turn word and no side is no turn yet; a line asking for one side only gets that side. Returns
 (moves, notes), each note a dict for a ``walker_move_taken`` event."""
    asked_sides = {m_.group(1).lower() for m_ in re.finditer(r"\bturn\s+(?:to\s+(?:the|your)\s+)?(left|right)\b", said, re.I)}
    cut = said.rstrip().endswith(("-", "\u2026", "...")) or len(said.split()) <= 3   # (m05: "Either way is fine. Just turn your body" is a free choice)
    no_side = cut and bool(re.search(r"\bturn", said, re.I)) and not re.search(r"\b(left|right|around)\b", said, re.I)
    out, notes = [], []
    for name, args in moves:
        if name == "turn" and args.get("direction") in ("left", "right") and no_side:
            notes.append(dict(instead=f"turn {args.get('direction')}", made="none", sentence=said[:200], why="the agent's turn names no side yet"))
            continue
        if name == "turn" and args.get("direction") in ("left", "right") and len(asked_sides) == 1 and args.get("direction") not in asked_sides:
            side = next(iter(asked_sides))
            notes.append(dict(instead=f"turn {args.get('direction')}", made=f"turn {side}", sentence=said[:200], why="the side the agent said"))
            args = dict(args, direction=side)
        out.append((name, args))
    return out, notes
