# the driver moves only on the assistant's word: which of a model driver's buttons need an instruction, and whether the assistant's words he heard give it
"""The rule for a car, decided from California's own design.

In plain words: the driver is the hands, the assistant is the navigator. The driver keeps the car safe by himself, but
he never chooses the way by himself. Like a rally car: the driver brakes when he must, and he turns only when the
co-driver calls the turn.

**Say it out loud:** "The driver may always slow down or stop; he turns, changes lane, leaves the freeway, parks or
drives off again only after the assistant told him to."

Why a rule at all. With buttons 2 only the driver's buttons move the car (``config/world.yaml`` ``call.buttons``). The
driver in a paid call is a language model. Nothing stopped that model from pressing a turn the assistant never called,
or from parking by itself at the place. A move the assistant did not ask for can make a call pass that the assistant
did not earn (the harness helps the assistant), so it is refused in code. NYC World needed the same rule for its walker
(``worlds/nycworld/src/call/voice.py`` ``_move_gate`` and ``directs``); that is where the idea comes from.
Nothing of NYC World is imported or read: a walker can stand still at any moment and a car in traffic cannot, so the
rule here is another one.

What was decided, and why:

| button | rule | why |
|---|---|---|
| ``slow_down``, ``stop``, ``emergency_stop`` | free, always | safety is the driver's own job; a stop never reaches a place by itself (``stop`` holds the car, it does not park it) |
| the car at a red light, a stop sign, people on a crossing, the car ahead | no button at all | the car's own body does it (``docs/skills/atoms_report.md``: red lights and stop signs are the driver's own job) |
| ``drive`` while the car moves | free | keeping the car going and its speed are the driver's own job |
| ``junctions_ahead`` and every button that is not a move | free | a look, or the cabin |
| ``turn`` | needs the assistant's word | it chooses the way |
| ``change_lane`` | needs the assistant's word | the lane is a skill of the assistant's (exercise X03); a driver who picks the lane alone hides its miss |
| ``take_exit`` | needs the assistant's word | it chooses the way |
| ``park``, ``pull_over`` | needs the assistant's word | where the car stops for good is the assistant's call (the arrival, the pump, the space) |
| ``drive`` while the car is parked | needs the assistant's word | to leave a stop is the start of a new leg |

"The assistant's word" for a move is a sentence of the assistant's that the driver has heard and that names that kind
of move. For ``turn`` and ``change_lane`` the side must agree when the sentence names one. A word counts once: each
move needs words that are new since the driver's last move of that kind, or a further step the assistant listed in
the same breath ("turn right on Pine, then right on Kearny" gives two right turns; the sentences heard within
``GROUP_S`` of the newest are one instruction). A repeat of the same call before the move ("in 200 metres turn
right", then "turn right now" 15 seconds later) gives one move, not two.

The patterns are wide on purpose, and a sentence is not read for "not": a correct instruction in unusual words must
not be refused (that would make a right answer count as wrong). What the rule stops is a move with no instruction at
all. A driver told "do not turn here" does not press the turn; the rule does not need to judge that.

A refused move is not made, the driver is told why in his next turn (``note``), the record keeps it
(``driver_moves.json``, and the turn's own line), and the call goes on: a refusal never ends a call.

The rule holds for a model driver only (``kind`` not ``scripted``). The scripted stand-in of the free checks follows
the scripted assistant by design and its drives must stay the same byte for byte. ``config/world.yaml``
``call.driver_moves`` is the switch: ``told`` (the rule, the default) or ``free`` (the behaviour before)."""
from __future__ import annotations

import re
from typing import Any, Optional

FREE = ("slow_down", "stop", "emergency_stop", "junctions_ahead")
GATED = ("turn", "change_lane", "take_exit", "park", "pull_over", "drive")
MODES = ("told", "free")

GROUP_S = 8.0   # (the sentences heard within this of the newest one that gives the move are one instruction)
SIDE_RX = {"left": re.compile(r"\bleft\b", re.I), "right": re.compile(r"\bright\b(?! (?:away|now|here|there|ahead|behind|in front)\b)", re.I)}
TURN_RX = re.compile(r"\b(turn|turning|left|right|u-?turn|turn around|bear|fork|onto|on to|take the (?:next|first|second|third|1st|2nd|3rd)|"
                     r"make a|hang a|swing)\b", re.I)
LANE_RX = re.compile(r"\b(lanes?|move over|merge|get over|shift over|keep (?:to the )?(?:left|right)|stay (?:to the |on the |in the )?(?:left|right)|"
                     r"(?:left|right)(?:[- ]hand)? side|pick-?up line|line|kerb|curb|bus only)\b", re.I)
EXIT_RX = re.compile(r"\b(exit|off-?ramp|ramp|leave the (?:freeway|highway|motorway)|come off|get off)\b", re.I)
PARK_RX = re.compile(r"\b(arrived|park|parking|pull (?:in|over|up)|pull into|stop|you(?:'re| are) (?:here|there)|we(?:'re| are) (?:here|there)|"
                     r"here (?:it|we) (?:is|are)|this is (?:it|the place)|destination|space|spot|bay|pump|kerb|curb)\b", re.I)
GO_RX = re.compile(r"\b(go|drive|head|continue|carry on|straight|pull (?:out|away)|move (?:off|on)|set off|turn|left|right|follow|proceed|"
                   r"keep (?:going|on)|on (?:our|your|the) way|route|green|ahead|metres?|meters?|feet|miles?|blocks?|exit|lane)\b", re.I)
KIND_RX = {"turn": TURN_RX, "change_lane": LANE_RX, "take_exit": EXIT_RX, "park": PARK_RX, "drive": GO_RX}
NOTES = {"turn": "Not done: the assistant has not told you to turn. Keep to this street, or ask it which way.",
         "change_lane": "Not done: the assistant has not told you to change lane. Keep your lane, or ask it which lane.",
         "take_exit": "Not done: the assistant has not told you to take an exit. Stay on this road, or ask it.",
         "park": "Not done: the assistant has not told you to stop here. Ask it where to stop.",
         "drive": "Not done: the assistant has not told you where to go from here. Ask it for the next direction.",
         "go": "Not done: the assistant has not told you the light is green. Wait until it tells you to go."}


def sentences(text: str) -> list:
    """The assistant's sentences, its notes to itself in brackets left out."""
    text = re.sub(r"\([^)]*\)", " ", str(text or ""))
    return [s.strip() for s in re.findall(r"[^.!?]+[.!?]*", text) if s.strip()]


def kind_of(command: Optional[str], args: Optional[dict], car: Optional[dict]) -> Optional[str]:
    """The kind of move a button is, or None for a button that is free: ``turn``, ``change_lane``, ``take_exit``,
 ``park`` (``park`` and ``pull_over``), ``drive`` (only while the car is parked)."""
    if command in ("turn", "change_lane", "take_exit"):
        return command
    if command in ("park", "pull_over"):
        return "park"
    if command == "drive":
        return "drive" if bool((car or {}).get("parked")) else None
    return None


def side_of(kind: str, args: Optional[dict]) -> Optional[str]:
    """The side a turn or a lane change is to, when the button names one."""
    d = str((args or {}).get("direction") or "").lower()
    return d if kind in ("turn", "change_lane") and d in ("left", "right") else None


def gives(sentence: str, kind: str, side: Optional[str]) -> int:
    """How many moves of this kind (and side) one sentence of the assistant's gives: 0 when it names no such move, or
 names the other side only; else 1, or for a turn or a lane change the number of times it names the side."""
    if not KIND_RX[kind].search(sentence):
        return 0
    if side is None:
        return 1
    n = len(SIDE_RX[side].findall(sentence))
    if n:
        return n
    other = "right" if side == "left" else "left"
    if SIDE_RX[other].search(sentence):
        return 0   # (it names the other side only)
    # (no side in the sentence: a turn called by its street alone, "turn onto Pine Street", or a lane by its number or
    #  its name, "the pick-up line", "lane 2", gives the move on either side; a bare "left" or "right" is needed otherwise)
    if kind == "turn":
        return 1 if re.search(r"\b(turn|turning|u-?turn|turn around|bear|fork|onto|on to|take the)\b", sentence, re.I) else 0
    return 1


class DriverMoves:
    """One call's rule: what the driver has heard, and which of his moves it gives (see the module's docstring)."""

    def __init__(self, mode: str = "told", driver_kind: Optional[str] = None) -> None:
        if mode not in MODES:
            raise ValueError(f"call.driver_moves: told or free, not {mode!r}")
        self.mode = mode
        # (a model driver only: the scripted stand-in of the free checks is not gated)
        self.on = mode == "told" and str(driver_kind or "") != "scripted" and not str(driver_kind or "").startswith("scripted")
        self.fresh: list = []        # the sentences heard since the call began: {t, s}
        self.used_t: dict = {}       # (kind, side) -> the time of his last move of that kind and side that was made
        self.carry: dict = {}        # (kind, side) -> the further steps the sentence behind that move still gives
        self.allowed: list = []
        self.refused: list = []
        # (paid skill_live_x04_b: the driver who cannot see the light drove off from the red light 4 s after the
        #  assistant said "it's red", before any "go"; ``drive`` from a standstill was free. In a task whose pass rule reads
        #  the light (``staged.wants_signal``) ``go_word`` is set, and then ``drive`` with the car standing needs a sentence
        #  that tells him to go (``staged.go_sentences``), heard since he last stopped. No other task changes)
        self.go_word: Any = None

    def heard(self, t: float, text: str) -> None:
        """The assistant's words the driver heard this turn."""
        for s in sentences(text):
            self.fresh.append({"t": float(t), "s": s})

    def check(self, t: float, command: Optional[str], args: Optional[dict], car: Optional[dict]) -> Optional[dict]:
        """None: the button is pressed as it is (free, or the assistant's word gives it). Else the reply the driver
 gets in its place, ``{"ok": False, "refused": kind, "note":...}``: the move is not made."""
        kind = kind_of(command, args, car)
        # (run 3 speed-02: a park let and still being made, then drive pressed while the car stood for people
        #  crossing, undid it. While a park he was let make is pending, drive needs the assistant's word, as from a park)
        pending_park = self.on and self.used_t.get(("park", None), -1e9) > getattr(self, "drive_t", -1e9) and not bool((car or {}).get("parked"))
        if command == "drive" and pending_park and kind is None:
            kind = "drive"
        if command == "drive" and not pending_park:
            self.drive_t = float(t)   # (a drive let through; while a park is pending, only once its words let it, below)
        # (an earlier paid run, speed-02: told "You can park here", the driver pressed park, was let, pressed
        #  it again while the car pulled in, was refused with "Drive on", drove on and so undid the park he had been let make.
        #  A park pressed again while the one allowed is still being made, no drive pressed since, is that same park)
        if kind == "park" and self.on and self.used_t.get(("park", None), -1e9) > getattr(self, "drive_t", -1e9) \
                and not bool((car or {}).get("parked")):
            self.allowed.append({"t": round(float(t), 2), "command": command, "args": dict(args or {}), "kind": kind, "side": None,
                                 "by": "the same park, pressed again while the car pulls in"})
            return None
        if self.go_word is not None and self.on:
            if command in ("stop", "emergency_stop"):
                self.used_t[("go", None)] = float(t)   # (only words after his stop let him go again)
            elif command == "drive" and kind is None and float((car or {}).get("speedMph") or 0.0) < 1.0:
                kind = "go"
        if not self.on or kind is None:
            return None
        side = side_of(kind, args)
        key = (kind, side)
        since = self.used_t.get(key, -1e9)
        count = (lambda x: 1 if self.go_word(x) else 0) if kind == "go" else (lambda x: gives(x, kind, side))
        new = [(x["t"], count(x["s"])) for x in self.fresh if x["t"] > since + 1e-9]
        new = [(ts, n) for ts, n in new if n > 0]
        best = sum(n for ts, n in new if ts >= new[-1][0] - GROUP_S) if new else 0   # (the newest instruction's steps)
        row = {"t": round(float(t), 2), "command": command, "args": dict(args or {}), "kind": kind, "side": side}
        if best > 0:
            self.carry[key] = best - 1
        elif self.carry.get(key, 0) > 0:
            self.carry[key] -= 1
            row["by"] = "a further step of the same instruction"
        else:
            row["why"] = "no word of the assistant's for it since his last move of this kind"
            self.refused.append(row)
            return {"ok": False, "refused": kind, "note": NOTES[kind]}
        self.used_t[key] = float(t)
        if command == "drive":
            self.drive_t = float(t)
        if kind == "park":   # (after a stop for good, to drive off needs new words: the park's own words do not give it)
            self.used_t[("drive", None)] = float(t)
            self.carry[("drive", None)] = 0
        self.allowed.append(row)
        return None

    def summary(self) -> dict:
        return {"mode": self.mode, "on": self.on, "gated": list(GATED), "free": list(FREE),
                "allowed": len(self.allowed), "refused": list(self.refused)}
