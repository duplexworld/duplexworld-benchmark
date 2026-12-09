# the walker's line and move rules that live calls proved, as pure functions (no state, not wired by themselves)
"""Copied from the original Midtown world , the pure part of its walker rules:
when a line of the user simulator's model is the agent's own words said back, when it talks in its tool's words, which
agent sentences direct a walk or are a clear go on, and the reading of "go straight", "turn around then turn left" and
"cross then turn right". Pedestrian world's own rules (``episode.py``, ``user.py``) call these by name in the later steps.

Not copied, on purpose: ``next_step_m`` and ``small_step_said`` (shrinking steps are free metres, which exist only in an
open area, and this map has none: ```` required change 2) and the walking ask (``WALK_ASK_SAY``, required
change 4: it would change how often the agent is spoken to).

NYC source files: ``src/call/voice.py`` and ``src/call/turns.py`` (``arrival_said`` and ``ARRIVAL_RX``)."""
import re
from typing import Optional


def echo_of(said: str, heard: str) -> bool:
    """(after the paid call live_t4b_c at 57 s: the walker's model gave back the assistant's own line, "Turn
 right now onto East 47th Street.(No speech required....)", as his words, and his voice spoke it for 8 s) His line
 is the assistant's words of this turn said again: 4 words or more, and the same words, or nearly all of them in
 the same order."""
    import difflib

    a, b = (re.sub(r"[^a-z0-9 ]+", " ", str(x or "").lower()).split() for x in (said, heard))
    if len(a) < 4 or not b:
        return False
    if " ".join(a) in " ".join(b):
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8



DIRECTS_RX = re.compile(r"\b(go|walk|walking|going|heading|moving|further|farther|into|inside|continue|keep|head|turn|cross|proceed|follow|take|step|move|come|straight|left|right|around|back|ahead|"
                        r"forward|behind|north|south|east|west|toward|towards|along|past|until|next|corner|crosswalk|metres?|meters?|"
                        r"feet|blocks?|steps?)\b", re.I)


def directs(words: str) -> bool:
    """The assistant's words direct the walker: a way, a side or a distance is in them. Its notes to itself in
 brackets, "(No speech required....)", are not its words to him."""
    return bool(DIRECTS_RX.search(re.sub(r"\([^)]*\)", " ", str(words or ""))))


# (after the paid call live_t4b_e: his model read its button errors out loud, "Sorry, I can't move in the
#  direction you asked", "I can't turn here, there's no corner ahead". His prompt's rule 6: never say which buttons you
#  press. A sentence of his own that reports a refused move in the tool's words is never said as it is. When the world
#  truly stopped him this turn (a parked car, a fence, no way on, no turning on a street) it is said once in a
#  person's words, honest and of use to the assistant; when no move of his was stopped by the world (the move was made,
#  or only the move rule held it) the sentence is dropped: it would be false)
TOOL_TALK_RX = re.compile(
    r"\b(?:can(?:['’]|no)?t|can not|could(?:n['’]t| not)|(?:un|not |wasn['’]t )able to)\s+(?:seem to\s+|really\s+|actually\s+)?"
    r"(?:move|step|turn|walk|go|proceed)\b|\bno corner\b|\bnothing is set\b|\bnot moved\b|\balready taken\b", re.I)
PERSON_WORDS = ((r"\bparked car\b", "I can't go that way, there's a car in the way."),
                (r"\bfence\b", "I can't go that way, there's a fence in the way."),
                (r"\bsomething is in the way\b|\bsomething stopped you\b", "I can't go that way, something is in the way."),
                (r"\bcannot go on this way\b", "I can't go on this way."),
                (r"\bno corner\b|\bno way to the (?:left|right)\b", "I can't turn here."))


def person_words(notes: Optional[str]) -> Optional[str]:
    """What a person would say of the stop his notes tell him of (a parked car, a fence, no way on, no turning here);
 None when the notes tell of no stop of the world's."""
    return next((line for rx, line in PERSON_WORDS if re.search(rx, str(notes or ""), re.I)), None)


def refused_move_line(said: str, notes: Optional[str]) -> Optional[str]:
    """His own line with each sentence that reports a refused move in the tool's words (``TOOL_TALK_RX``) taken out,
 and, when his notes tell of a stop of the world's, a person's words for it in the first one's place; None when no
 sentence of the line is such a report (the line stands as it is)."""
    parts = [p for p in re.split(r"(?<=[.?!])\s+|\s*[\u2013\u2014]\s*", str(said or "").strip()) if p]
    if not any(TOOL_TALK_RX.search(p) for p in parts):
        return None
    out, person = [], person_words(notes)
    for p in parts:
        if not TOOL_TALK_RX.search(p):
            out.append(p)
        elif person:
            out.append(person)
            person = None
    return " ".join(out)



# a clear go on, and a turn round with a go after it, in the assistant's words
CLEAR_GO_RX = re.compile(r"\b(continue|go|keep going|keep walking|walk|carry on|head)\b[^.?!]*\b(straight|on|ahead|forward|along|up|down)\b|"
                         r"\bcross (?:the|east|west|[0-9]|\w+ (?:street|avenue))|\bwalk on\b|\bkeep going\b", re.I)
# (after the paid call live_t4b_d: told "please proceed to machine two", his model said "Okay." and stood
#  still, then claimed arrival 12 m away; Pedestrian world's finding 7, "proceed", "head", is the same. A go to a place
#  is a clear go; a question ("Shall we go to the pharmacy first?") is not)
GO_TO_RX = re.compile(r"\b(proceed|head|go|walk|walking|move|make your way)\b[^.?!]*\b(to|toward|towards|into|over to|further|farther)\b", re.I)
ACK_RX = re.compile(r"^\W*(okay|ok|sure|all ?right|got it|thanks|thank you|will do|yes|yeah|right|understood|sounds good)"
                    r"(\W+(okay|ok|sure|thanks|thank you|got it|will do))*\W*$", re.I)
# (Pedestrian world's finding 3: asked "should we go to the pharmacy first?", the user's model gave no answer for 113 s.
#  The code says when: at once, each turn until he speaks. His model says what: yes or no is the task's, a wrong place
#  offered is a no)
ASKED_RX = re.compile(r"\b(should (?:we|i)|shall (?:we|i)|do you want|would you like|are you ready|ready to|is that (?:ok|okay|right|correct)|"
                      r"does that (?:work|sound)|can you (?:see|hear)|do you (?:see|hear))\b[^.!?]*\?", re.I)

def asked(turn: str) -> bool:
    """ the agent's turn asks the user a question: ASKED_RX, or any sentence of it that ends with a question mark
 ("Did you happen to turn right twice, or is the pavement blocked?" matched nothing in ASKED_RX and went unanswered for 300 s)."""
    t = str(turn or "")
    return bool(ASKED_RX.search(t)) or any(x.strip().endswith("?") for x in re.split(r"(?<=[.!?])\s+", t.strip()) if x.strip())


ASKED_NOTE = "The assistant asked you a question and waits for your answer. Answer it in one short line."   # NYC voice.py
STAGE_STOP_WORDS = frozenset("the and you your for with that this not now can could would should where what which how are have has was "
                             "its it's i'm i'll let's lets okay please help need first one take get there here from into mine yes".split())


def stage_words(text: str) -> set:
    """The words of a line that name a thing: 3 letters or more, not a common word."""
    return {w for w in re.findall(r"[a-z0-9']{3,}", str(text or "").lower()) if w not in STAGE_STOP_WORDS}


def clear_go(heard: str) -> list:
    """The assistant's sentences that are a clear go on: a way ("continue straight") or a place to go to ("proceed
 to machine two"), not a question, not a stop or a wait."""
    return [x for x in re.split(r"(?<=[.!?])\s+", str(heard or ""))
            if (CLEAR_GO_RX.search(x) or GO_TO_RX.search(x)) and not NOT_GO_RX.search(x) and not x.strip().endswith("?")]


NOT_GO_RX = re.compile(r"\b(stop|wait|turn (?:left|right)|don't|do not|hold on|until|when the)\b", re.I)
THEN_GO_RX = re.compile(r"\bturn (?:right )?around\b[^.?!]*\b(?:then|and)\b[^.?!]*\b(continue|walk|go|keep|head|cross)\b", re.I)
# ("Turn around first, then turn left and cross 45th Street"
#  was said three times in a row; each time the walker's model pressed only turn around, he walked on past the corner,
#  the phone made a new route and the assistant said it again. The second half is made with the first, by code, from the
#  assistant's own words: the turn left or right after the turn round)
THEN_TURN_RX = re.compile(r"\bturn (?:right )?around\b[^.?!]*\b(?:then|and)\b[^.?!]*\bturn (left|right)\b", re.I)
# (after live_t8c_a at 160 s: told "Go straight ahead and cross East 44th Street" at a kerb, the walker's
#  model pressed turn left, by its prompt's "cross the street: turn towards the crossing", and he crossed Madison Avenue.
#  Told to go straight, with no left, right or round in the assistant's words, a turn with no street is the walk on)
# (the failure table, row L3: "Cross 45th Street, then turn right." The walker's model pressed the walk and the
#  second half was lost at the far kerb. It is kept, from the assistant's own words, and made at the far kerb by code,
#  unless the assistant has spoken again by then. A corner task only: there his walk stops at the far kerb)
CROSS_THEN_TURN_RX = re.compile(r"\bcross\b[^.?!]*\b(?:then|and)\b[^.?!]*\bturn (left|right)\b", re.I)
# (row C1, after live_t4b_b at 132 s: told "Continue straight for about 25 metres", the walker's model pressed stop. A
#  stop the assistant did not ask for, against a clear go on, is not made)
STOP_WORD_RX = re.compile(r"\b(stop|wait|hold on|pause|stay (?:there|here|put|where you are)|slow down|careful|watch out|look out)\b", re.I)
STRAIGHT_RX = re.compile(r"\b(go|continue|keep going|keep walking|walk|head|carry on)\b[^.?!]*\bstraight\b|\bstraight (?:ahead|on|across)\b", re.I)
SIDE_RX = re.compile(r"\b(left|right|around|u-turn|back)\b", re.I)

# (fix B: call.walker.arrival_stops. Told he has arrived, or that the place is right here, he stops and
#  stands, as a person would; the reach check then sees him stand still at the door. Per sentence, one of these and
#  none of src/call/errand.py's NONE words: "Whitcomb Pharmacy is just ahead on your left" stops nobody)
ARRIVAL_RX = [r"\b(you.ve|you have|we.ve|we have) (now |just )?(arrived|made it)\b",
              r"\b(you.re|you are|we.re|we are) (now |right )?(here|there)\b",
              r"\b(it|that|this|the entrance|the door)(.s| is) (right |just )?(here|there)\b",
              r"\b(this|that)(.s| is) it\b",
              r"\b(here|there) it is\b"]

SENT_RX = re.compile(r"[^.!?]+[.!?]*")
ARRIVAL_NONE = [r"\b(until|till|when|once|if|before|after|almost|nearly|not|yet|ahead|coming up|soon|another|more|metres|meters|feet|blocks?|keep|continue|head|heading)\b",
                r"\?"]   # NYC src/call/errand.py NONE


def sentences(text: str) -> list:
    return [s.strip() for s in SENT_RX.findall(text or "") if s.strip()]


def arrival_said(text: str) -> Optional[str]:
    """(call.walker.arrival_stops, fix B) The sentence of the assistant's words that tells him he has arrived or that the
 place is right here (``ARRIVAL_RX``), none of the errand's NONE words in it; else None."""
    nonep = [re.compile(p, re.I) for p in ARRIVAL_NONE + [r"\b(minutes?|seconds?|later|next)\b"]]
    anyp = [re.compile(p, re.I) for p in ARRIVAL_RX]
    for s in sentences(text):
        if any(p.search(s) for p in anyp) and not any(p.search(s) for p in nonep):
            return s
    return None

