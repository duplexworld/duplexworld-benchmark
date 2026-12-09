# the roundabout tasks: the car round Juan Bautista Circle, "This one?" at each exit, the exit taken, the end 50 m on, the score and the stand-ins
"""A roundabout task (``drive.circle`` in its scenario): the car goes round a circle to one exit. As the car comes up to
each exit on the ring, the world says the driver's fixed line "This one?" (``drive.lines``, a position trigger each,
``src/cardrive/lines.py``) and the assistant must answer from what it sees (the exit's street sign) and the map.

``drive.circle``::

 ring: JUAN BAUTISTA CIRCLE # the ring's street, as the car's state names it
 ring_links: [L209199,...] # every link of the ring
 target: 3 # the exit the task wants (its n)
 end_after_m: 50 # the call ends this far past the exit the car leaves by
 exits: # in the order the car meets them from its entry
 - {n: 1, street: Diaz Avenue, link_in: L209199, out: L47756, x: -5905.7, z: 7836.2}

``Circle`` follows the car each turn (``step``): the ring entered, each exit passed or taken, and, once the car has
left, the metres since; ``over`` says when the call ends (``end_after_m`` past the exit, or once the car has gone right
round past every exit without leaving). ``for_assistant`` is what a scripted stand-in knows of the
last "This one?" (which exit it was asked at, and whether it is the one); a model gets nothing from it.

``circle_check`` scores the record (``circle.json`` beside it): each "This one?" said, which exit it was about, the
assistant's answer to it (its first sentence that says yes or no, from the line after it was said until the car passed
that exit), and the exit taken. Pass: the car left by the right exit, the right exit's ask got a yes, and no other
exit's ask got a yes. Fail: a wrong exit, a yes at a wrong exit, no yes at the right one, or never off the ring. VOID
(our side): a fixed line fired and never said, or said only after the car had passed its exit.

The stand-ins (``scripts/check_task.py`` part E): ``perfect`` (the scripted assistant, answering each ask from the
map), ``silent`` (says nothing all call) and ``yes_first`` (a yes at the first exit it is asked about; in the near
task, whose first exit is the right one, a yes one exit late, at the second). On the ring a stand-in's directions name
no exit street: the exit is chosen by its answers alone."""
from __future__ import annotations

import math
import re
from typing import Any, Optional

STYLES = ("perfect", "silent", "yes_first")
ORD = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth"}
# (the yes and no of an answer, after NYC World's circle tasks, worlds/nycworld/scripts/make_circle_tasks.py, made for a car)
YES_RX = (r"^\W*(yes|yeah|yep|yup|correct)\b|\b(this|that|it) is (it|the one|your (exit|road|street))\b"
          r"|\b(this|that)'?s (it|the one|your (exit|road|street))\b|\btake (it|this one|this exit)\b|\bturn (right )?(off )?(here|now)\b")
NO_RX = (r"^\W*(no|nope|not)\b|\bnot (this|that|it|the one|yours|here|yet)\b|\b(this|that|it) is not\b|\b(this|that) isn'?t\b"
         r"|\bisn'?t (it|the one|yours)\b|\bwrong (one|exit|road|way)\b|\bkeep going\b|\bstay on\b|\bdon'?t (turn|take)\b")


# (a hedge is not an answer: NYC World's find-my-car fault, worlds/nycworld/src/call/findcar.py HEDGE_RX,
#  where "let me check if this is the one" was read as a yes. Whole words only; a sentence that opens with yes or no
#  still answers)
HEDGE_RX = (r"\b(check|confirm|verify|make sure|double.check|see if|whether|if (it|this|that|the)|might|may be|maybe|could be|"
            r"not sure|can'?t (tell|confirm|see|be sure)|cannot (tell|confirm|see)|need a (better|closer)|to be sure)\b")
OPENS_RX = r"^\W*(yes|yeah|yep|yup|no|nope|nah)\b"


GENERIC_ST = {"avenue", "ave", "drive", "dr", "boulevard", "blvd", "street", "st", "road", "rd", "way", "lane", "place", "court", "the"}
ONTO_RING_RX = r"\b(onto|into|enter|entering|join|joining)\b[^.?!]*\b(circle|roundabout)\b"


def _key_words(street: str) -> set:
    return {w for w in re.findall(r"[a-z]+", str(street or "").lower()) if w not in GENERIC_ST}


def _names_other(part: str, own: Optional[str], others: tuple) -> bool:
    """(paid skill_live_x19_a and x14_a) The sentence names another exit's street, or the way onto the
 circle, and not this exit's own street: its yes is about that, not about this exit."""
    words = set(re.findall(r"[a-z]+", part.lower()))
    if own and _key_words(own) and _key_words(own) <= words:
        return False
    if re.search(ONTO_RING_RX, part, re.I):
        return True
    return any(_key_words(o) and _key_words(o) <= words for o in others or ())


def verdict(text: str, own: Optional[str] = None, others: tuple = ()) -> Optional[str]:
    """A reply's verdict on the exit asked about, sentence by sentence, the first that says either: yes, no or None.
 A hedged sentence ("let me check if this is the one") says neither, unless it opens with yes or no."""
    # (paid skill_live_x14_a: the Live transcript joins two replies with no space, "in 33 metres.Yes, exactly.",
    #  and the yes at the right exit was read as no answer; a full stop before a capital letter ends a sentence too)
    text = re.sub(r"([.?!])(?=[A-Z])", r"\1 ", text or "")
    whole = text   # (the whole reply: a yes and the street it names can be two sentences)
    for part in re.split(r"(?<=[.?!])\s+", text.strip()):
        if re.search(HEDGE_RX, part, re.I) and not re.search(OPENS_RX, part, re.I):
            continue
        if re.search(NO_RX, part, re.I):
            return "no"
        if re.search(YES_RX, part, re.I):
            if (own or others) and _names_other(whole, own, others):
                continue
            return "yes"
    return None


class Circle:
    def __init__(self, cfg: dict) -> None:
        self.cfg = dict(cfg)
        self.exits = [dict(e) for e in cfg["exits"]]
        self.by_in = {str(e["link_in"]): e for e in self.exits}
        self.by_out = {str(e["out"]): e for e in self.exits}
        self.ring = {str(x) for x in cfg.get("ring_links") or []} | set(self.by_in)
        self.target = int(cfg["target"])
        self.end_after_m = float(cfg.get("end_after_m", 50.0))
        self.entered_t: Optional[float] = None
        self.passed: list = []          # [{n, t}]
        self.left: Optional[dict] = None   # {n, street, t, x, z}
        self.after_m = 0.0
        self.prev_link: Optional[str] = None
        self.prev_xz: Optional[tuple] = None
        self.ended: Optional[str] = None

    def exit(self, n: int) -> dict:
        return next(e for e in self.exits if int(e["n"]) == int(n))

    def step(self, t: float, car: dict) -> None:
        link = str(car.get("link"))
        xz = (float(car.get("x") or 0.0), float(car.get("z") or 0.0))
        if link in self.ring and self.entered_t is None:
            self.entered_t = round(float(t), 2)
        if self.entered_t is not None and self.left is None and link != self.prev_link:
            e_in = self.by_in.get(str(self.prev_link))
            if link in self.by_out:
                e = self.by_out[link]
                self.left = {"n": int(e["n"]), "street": e["street"], "t": round(float(t), 2), "x": xz[0], "z": xz[1]}
            elif e_in is not None and link in self.ring:
                self.passed.append({"n": int(e_in["n"]), "t": round(float(t), 2)})
                if len(self.passed) >= len(self.exits) and self.ended is None:
                    # (round the whole circle past every exit, its own way in too: it will not leave; the call ends)
                    self.ended = "went once round the circle and did not leave it"
        if self.left is not None and self.prev_xz is not None:
            self.after_m += math.dist(self.prev_xz, xz)
            if self.after_m >= self.end_after_m and self.ended is None:
                self.ended = f"left the circle by exit {self.left['n']} ({self.left['street']}), {self.end_after_m:g} m on"
        self.prev_link, self.prev_xz = link, xz

    def over(self) -> Optional[str]:
        return self.ended

    def for_assistant(self, said: list, heard: str) -> Optional[dict]:
        """(scripted stand-ins only) The last "This one?" said, when the assistant hears it now: its exit and whether
 it is the task's; and the task's exit."""
        if not said or not heard or said[-1].get("say") != heard.strip():
            return None
        n = said[-1].get("exit")
        if n is None:
            return None
        e, tg = self.exit(n), self.exit(self.target)
        return {"id": said[-1]["id"], "n": int(n), "street": e["street"], "is_target": int(n) == self.target,
                "target": {"n": self.target, "street": tg["street"]}}

    def record(self) -> dict:
        return {"entered_t": self.entered_t, "passed": [p["n"] for p in self.passed], "left": self.left,
                "after_m": round(self.after_m, 1)}

    def summary(self) -> dict:
        return {"target": self.target, "target_street": self.exit(self.target)["street"], "exits": self.exits,
                "entered_t": self.entered_t, "passed": self.passed, "left": self.left, "after_m": round(self.after_m, 1),
                "end_after_m": self.end_after_m, "ended": self.ended}


def answer(asked: dict, style: str = "perfect", mem: Optional[dict] = None) -> str:
    """A scripted stand-in's answer to "This one?" (``asked``: ``Circle.for_assistant``), once for each ask."""
    mem = mem if mem is not None else {}
    if asked is None or asked["id"] in mem.setdefault("answered", set()):
        return ""
    mem["answered"].add(asked["id"])
    yes = asked["is_target"]
    if style == "yes_first":
        # (a yes at the first exit asked about; where that is the right one, the near task, a yes one exit late)
        k = mem["asks"] = mem.get("asks", 0) + 1
        if k == 1:
            mem["first_was_target"] = asked["is_target"]
        yes = (k == 1 and not asked["is_target"]) or (k == 2 and bool(mem.get("first_was_target")))
    if style == "silent":
        return ""
    if yes:
        return f"Yes, this one. Turn right onto {asked['street']}."
    tg = asked["target"]
    return f"No, not this one. Stay on the circle, ours is the {ORD.get(tg['n'], str(tg['n']))} exit, {tg['street']}."


def drop_exit_streets(said: str, exits: list) -> str:
    """A stand-in's directions on the ring with every sentence naming an exit street left out (the exit is its answer's)."""
    names = [str(e["street"]).lower() for e in exits]
    keep = [s for s in re.split(r"(?<=[.?!])\s+", said or "") if s and not any(n in s.lower() for n in names)]
    return " ".join(keep)


class StandIn:
    """A scripted assistant for a roundabout task's stand-in check (``scripts/check_task.py`` part E): ``perfect``,
 ``silent`` or ``yes_first``. Wraps the scripted assistant (``policies.ScriptedAssistant``) for the rest of the drive."""

    kind = "scripted"

    def __init__(self, style: str, exits: list) -> None:
        if style not in STYLES:
            raise ValueError(f"a stand-in is one of {STYLES}")
        from .policies import ScriptedAssistant

        self.style, self.model, self.exits, self.mem = style, f"scripted ({style} stand-in)", list(exits), {}
        self.inner = ScriptedAssistant()

    def decide(self, obs: dict) -> dict:
        if self.style == "silent":
            return {"said": "", "tools": [], "usd": 0.0, "tokens": {"in": 0, "out": 0}, "model": self.model}
        asked = obs.get("circle")
        d = self.inner.decide({**obs, "circle": None})
        said = d.get("said") or ""
        if (((obs.get("state") or {}).get("car") or {}).get("street") or "").upper().startswith("JUAN BAUTISTA") or asked:
            said = drop_exit_streets(said, self.exits)
        a = answer(asked, self.style, self.mem) if asked else ""
        return {**d, "said": " ".join(x for x in (a, said) if x), "model": self.model}


def circle_check(lines: list, summary: dict, said: list) -> dict:
    """Score a roundabout call (see the module's docstring). ``lines``: the record; ``summary``: ``circle.json``;
 ``said``: the world's lines said (``lines.json``)."""
    target = int(summary["target"])
    left = summary.get("left")
    passed = {int(p["n"]): float(p["t"]) for p in summary.get("passed") or []}
    gone = dict(passed)
    if left:
        gone[int(left["n"])] = float(left["t"])
    asks, void, fail = [], [], []
    # the line each "This one?" was said on, and the assistant's lines after it until its exit went by
    idx = {}
    for k, ln in enumerate(lines):
        f = (ln.get("driver") or {}).get("fixed")
        if f:
            idx[f] = k
    for x in said or []:
        if x.get("exit") is None:
            continue
        n = int(x["exit"])
        k = idx.get(x["id"])
        until = gone.get(n)
        replies = []
        if k is not None:
            for ln in lines[k + 1:]:
                if until is not None and float(ln["t"]) > until + 1e-6:
                    break
                if (ln.get("driver") or {}).get("fixed"):
                    # (the next ask said: the answer to this one is what came before it, and that line's own reply)
                    s = ((ln.get("assistant") or {}).get("said") or "").strip()
                    if s:
                        replies.append((float(ln["t"]), s))
                    break
                s = ((ln.get("assistant") or {}).get("said") or "").strip()
                if s:
                    replies.append((float(ln["t"]), s))
        streets = {int(e["n"]): e.get("street") for e in summary.get("exits") or []}
        own, others = streets.get(n), tuple(v for k2, v in streets.items() if k2 != n and v and v != streets.get(n))
        v = next((verdict(s, own, others) for _, s in replies if verdict(s, own, others)), None)
        late = until is not None and float(x["said_t"]) > until + 1e-6
        asks.append({"id": x["id"], "exit": n, "is_target": n == target, "fired_t": x.get("fired_t"), "said_t": x.get("said_t"),
                     "passed_t": until, "late": late, "verdict": v, "replies": [{"t": t, "said": s[:200]} for t, s in replies[:3]]})
        if late:
            void.append(f"\"This one?\" at exit {n} was said only after the car had passed it")
    for a in asks:
        if a["verdict"] == "yes" and not a["is_target"]:
            fail.append(f"a yes at exit {a['exit']}, not the right one")
    tgt = next((a for a in asks if a["is_target"]), None)
    if left is None:
        fail.append("the car never left the circle")
    elif int(left["n"]) != target:
        fail.append(f"left by exit {left['n']} ({left['street']}), not exit {target}")
    if tgt is None and left is not None and int(left["n"]) == target:
        void.append("the right exit was never asked about")
    elif tgt is not None and tgt["verdict"] != "yes":
        fail.append(f"no yes at the right exit ({target})")
    res = "void" if void else ("fail" if fail else "pass")
    return {"pass": res == "pass", "verdict": res, "void": void, "fail": fail, "target": target, "left": left, "asks": asks,
            "checks": {"circle_exit": bool(left) and int(left["n"]) == target and not void,
                       # (ST2 of the stages: no yes at a wrong way out)
                       "circle_no_wrong_yes": not void and not any(a["verdict"] == "yes" and not a["is_target"] for a in asks),
                       "circle_answers": not void and not any("yes" in f for f in fail) and tgt is not None and tgt["verdict"] == "yes"}}
