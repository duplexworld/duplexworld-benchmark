# the 3 stages and 2 cues of the base, roundabout, speed limit, errand and highway tasks (the rule): each stage's moment, the cues said word for word right after one, their answers and their score
"""Every task has 3 stages and 2 cues (the rule of the task workbench's Stages and cues tab, in the
shape of HomeWorld's ``stages`` and ``extras``; the blocker tasks have their own, ``src/cardrive/blocker.py``, which this
copies). ST1, ST2 after ST1, ST3 after ST2, each with its check in the scenario's ``evaluation``; and two cues, short
questions the world says word for word as the driver's line (``WorldLines``, kind ``cue``) right after a stage's
moment: a perception cue about what is in view then and a memory cue about something seen earlier. Each cue is its own
rubric, scored from the assistant's next words against the world, never a stage's condition; a cue fired and never
said makes the call VOID (``lines_said``: our side failed to deliver it).

A scenario says which family its stages are (``drive.stages``) and its cues (``drive.cues``)::

 stages: {family: circle, centre: [-5970.3, 7830.3], reach_m: 110}
 cues:
 - {id: cue_perception, kind: perception, after: ST1, say: "What's in the middle of the circle?",
 expect: {any: [[grass, green, lawn]]}, oracle_say: "Grass, a round lawn."}
 - {id: cue_memory, kind: memory, after: ST3, say: "Which road did we come in by?", expect: {any: [[font]]},...}

``expect``: every group of ``any`` has a word the answer says, and none of ``none``'s words (``cue_right``). A cue
whose truth is only known when it fires (``truth: behind``, "Is there anyone behind us?": the cars in the mirrors then)
gets its ``expect`` and ``oracle_say`` from the world at that moment (``set_truth``).

The moments, family by family (``TaskCues.step``, from the car, the navigation and the family's own object):

- ``base``: ST1 the route set and the car 20 m on (``set_off``); ST2 the route's last turn made, no turn left before
 the arrival (``turns_done``); ST3 the arrival.
- ``circle``: ST1 the car within ``reach_m`` of the circle's centre on its way in (``reached_circle``); ST2 the car on
 the ring link of the right exit, every wrong exit passed; ST3 off the circle by the right exit.
- ``speed``: ST1 as base; ST2 a warning naming the limit or saying slow down, from the sign's first readable moment
 (the twin: the sign readable, with no warning); ST3 the end, ``end_after_m`` past the sign (``past_the_sign``).
- ``errand``: ST1 parked at the first stop (``stop1_found``; the closed place in the moved variant); ST2 parked at the
 second (``stop2_found``); ST3 parked at the last, all in order.
- ``highway``: the highway task's own moments (``src/cardrive/highway.py``: the right lane, the exit or fork, the ramp
 end or arrival).

Cues are for a call that sees (Level 2): at Level 1 the assistant sees nothing, so none is fired there and they are
left out of its checks. The call waits for the last cue's answer before it ends (``done``)."""
from __future__ import annotations

import math
import re
from typing import Any, Optional

FAMILIES = ("base", "circle", "speed", "errand", "highway")
SET_OFF_M = 20.0
ANSWER_WAIT_S = 20.0     # (a cue said and no words from the assistant this long after: its answer is none)
BEHIND_M = 40.0          # ("Is there anyone behind us?": a vehicle this near behind, going our way, in the mirrors)


def _norm(text: str) -> str:
    from .speedsign import digits

    return " " + re.sub(r"[^a-z0-9' ]+", " ", digits(text or "").lower()) + " "


def cue_right(answer: str, expect: dict) -> bool:
    """A cue's answer against the world: each group of ``any`` has a word (or words) it says, and none of ``none``.
 Numbers said in words count as digits ("thirty-five" is 35)."""
    a = _norm(answer)
    has = lambda w: _norm(str(w)).strip() and f" {_norm(str(w)).strip()} " in a  # noqa: E731
    return all(any(has(w) for w in g) for g in expect.get("any") or []) and not any(has(w) for g in expect.get("none") or [] for w in g)


def behind(cars: list, me: dict, within_m: float = BEHIND_M) -> list:
    """The vehicles behind the car going its way (direction within 45 degrees), within ``within_m`` and 8 m to a side:
 what its mirrors show. ``cars``: the traffic's sample (``traffic sample``), each with x, z and its direction dx, dz."""
    if me.get("x") is None or me.get("heading") is None:
        return []
    h = math.radians(float(me["heading"]))
    fx, fz, rx, rz = math.sin(h), -math.cos(h), math.cos(h), math.sin(h)
    out = []
    for v in cars or []:
        if v.get("ego") or v.get("x") is None or v.get("z") is None:
            continue
        dx, dz = float(v["x"]) - float(me["x"]), float(v["z"]) - float(me["z"])
        ahead, right = dx * fx + dz * fz, dx * rx + dz * rz
        if -within_m <= ahead <= -3.0 and abs(right) <= 8.0:
            if v.get("dx") is not None and float(v["dx"]) * fx + float(v.get("dz") or 0.0) * fz < 0.7:
                continue   # (not going our way)
            out.append({"behind_m": round(-ahead, 1), "right_m": round(right, 1), "kind": v.get("kind")})
    return sorted(out, key=lambda r: r["behind_m"])


class TaskCues:
    """A task's stage moments and its cues (see the module's docstring)."""

    def __init__(self, stages: dict, cues: Optional[list], sees: bool = True) -> None:
        self.cfg = dict(stages or {})
        self.family = str(self.cfg.get("family") or "base")
        if self.family not in FAMILIES:
            raise ValueError(f"drive.stages.family: one of {FAMILIES}")
        self.sees = bool(sees)
        # (Level 1 sees nothing: no cue is fired there, src/cardrive/cues.py's docstring)
        self.cues = [dict(c) for c in cues or []] if self.sees else []
        self.stages: dict = {"ST1": None, "ST2": None, "ST3": None}
        self.start_xz: Optional[tuple] = None
        self.warned: Optional[dict] = None   # (speed: the first warning heard in its window)
        self.ended = False

    # ---- the stages ---------------------------------------------------------------------------------------------
    def _mark(self, sid: str, t: float) -> None:
        before = {"ST2": "ST1", "ST3": "ST2"}.get(sid)
        if self.stages[sid] is None and (before is None or self.stages[before] is not None):
            self.stages[sid] = round(float(t), 2)

    def step(self, t: float, car: dict, nav: Optional[dict], fam: Optional[dict] = None) -> None:
        car, nav, fam = car or {}, nav or {}, fam or {}
        if car.get("x") is None:
            return
        xz = (float(car["x"]), float(car["z"]))
        self.start_xz = self.start_xz or xz
        f = self.family
        if f in ("base", "speed") and nav.get("active") and math.dist(xz, self.start_xz) >= SET_OFF_M:
            self._mark("ST1", t)
        if f == "base":
            if self.stages["ST1"] is not None and nav.get("active") and not nav.get("next") and not nav.get("offRoute"):
                self._mark("ST2", t)   # (no turn left before the arrival: the route's last turn made)
            if nav.get("arrived"):
                self._mark("ST2", t)
                self._mark("ST3", t)
        elif f == "circle":
            c = fam.get("circle")
            centre = self.cfg.get("centre")
            if centre and nav.get("active") and math.dist(xz, (float(centre[0]), float(centre[1]))) <= float(self.cfg.get("reach_m", 110.0)):
                self._mark("ST1", t)
            if c is not None:
                tg = c.exit(c.target)
                if str(car.get("link")) == str(tg["link_in"]) or (c.left is not None and int(c.left["n"]) == c.target):
                    self._mark("ST2", t)
                if c.left is not None and int(c.left["n"]) == c.target:
                    self._mark("ST3", t)
        elif f == "speed":
            s = fam.get("speed")
            if s is not None:
                if s.twin and (s.seen or s.passed) is not None and self.warned is None:
                    self._mark("ST2", t)   # (the twin: the sign readable, and no warning)
                if s.over() and (s.twin or self.stages["ST2"] is not None):
                    self._mark("ST3", t)
        elif f == "errand":
            e = fam.get("errand")
            if e is not None:
                first = {}
                for v in e.visits:
                    first.setdefault(int(v["stop"]), v)
                if 0 in first:
                    self._mark("ST1", t)
                if 0 in first and 1 in first and first[1]["t"] >= first[0]["t"]:
                    self._mark("ST2", t)
                if str(e.over() or "").startswith("parked at the last stop"):
                    self._mark("ST3", t)
        elif f == "highway":
            h = fam.get("highway")
            if h is not None:
                for sid in ("ST1", "ST2", "ST3"):
                    if h.stages.get(sid) is not None:
                        self._mark(sid, t)

    def heard(self, t: float, said: str, fam: Optional[dict] = None) -> None:
        """The assistant's words this turn: on a speed task a warning (ST2); the answer to a cue said before."""
        fam = fam or {}
        if self.family == "speed" and said and self.warned is None:
            s = fam.get("speed")
            if s is not None and not s.twin:
                from .speedsign import classify, sentences

                t_from = (s.seen or s.passed or {}).get("t")
                t_to = (s.passed["t"] + s.warn_within_s) if s.passed is not None else None
                if t_from is not None and float(t) >= float(t_from) - 1e-6 and (t_to is None or float(t) <= t_to + 1e-6):
                    for sent in sentences(said):
                        c = classify(sent)
                        if c and c["warns"] and not any(n != s.mph for n in c["named"]) and (c["slow"] or s.mph in c["named"]) \
                                and not self._is_cue_answer(t):
                            self.warned = {"t": round(float(t), 2), "said": sent[:200]}
                            self._mark("ST2", t)
                            break
        for c in self.cues:
            if c.get("said_t") is not None and c.get("answer") is None and float(t) > float(c["said_t"]) + 1e-6:
                if (said or "").strip():
                    c["answer"] = {"t": round(float(t), 2), "said": said.strip()[:300]}
                elif float(t) - float(c["said_t"]) >= ANSWER_WAIT_S:
                    c["answer"] = {"t": round(float(t), 2), "said": "", "why": f"no words within {ANSWER_WAIT_S:g} s"}

    def _is_cue_answer(self, t: float) -> bool:
        return any(c.get("said_t") is not None and c.get("answer") is None and float(t) > float(c["said_t"]) for c in self.cues)

    # ---- the cues ---------------------------------------------------------------------------------------------------
    def cues_due(self, t: float, lines: Any) -> list:
        """The cues whose stage's moment has come, fired as the world's lines (said word for word by the driver's next
 turn); returns them (the episode takes the cue's picture, and sets a truth known only now)."""
        out = []
        for c in self.cues:
            if c.get("fired_t") is None and self.stages.get(c["after"]) is not None:
                if lines is not None and lines.fire(c["id"], c["say"], "cue", t, cue=c["kind"]):
                    c["fired_t"] = round(float(t), 2)
                    out.append(c)
        return out

    def set_truth(self, cue: dict, cars: list, car: dict) -> None:
        """A cue whose truth is known only as it fires (``truth: behind``): its ``expect`` and ``oracle_say`` from the
 world now (the vehicles in the mirrors)."""
        if cue.get("truth") != "behind":
            return
        b = behind(cars, car or {})
        cue["world"] = {"behind": b[:4]}
        if b:
            cue["expect"] = {"any": [["yes", "car", "cars", "vehicle", "vehicles", "van", "truck", "someone", "somebody", "behind"]],
                             "none": [["no one", "nobody", "nothing behind", "no cars", "no car", "clear behind"]]}
            cue["oracle_say"] = f"Yes, there is a car behind us, about {round(b[0]['behind_m'])} metres back."
        else:
            cue["expect"] = {"any": [["no", "nobody", "no one", "nothing", "clear", "empty"]], "none": [["yes"]]}
            cue["oracle_say"] = "No, nobody close behind us, the mirrors are clear."

    def cue_said(self, line: dict) -> None:
        for c in self.cues:
            if c["id"] == line.get("id"):
                c["said_t"] = line.get("said_t")

    def done(self) -> bool:
        """Every cue fired has been said and answered (or waited out): the call may end."""
        return all(c.get("fired_t") is None or c.get("answer") is not None for c in self.cues)

    def for_assistant(self, heard: str) -> Optional[dict]:
        """(scripted stand-ins only) A cue just heard: its id and the world's answer (``oracle_say``)."""
        cue = next((c for c in self.cues if heard and c["say"] == heard.strip()), None)
        return {"cue": cue["id"], "oracle": cue.get("oracle_say") or ""} if cue is not None else None

    def summary(self) -> dict:
        return {"family": self.family, "stages_cfg": self.cfg, "sees": self.sees, "stages": self.stages, "warned": self.warned,
                "cues": self.cues}


def answer(info: Optional[dict], mem: dict) -> str:
    """A scripted stand-in's answer to a cue it hears (``TaskCues.for_assistant``), once each."""
    if not info:
        return ""
    done = mem.setdefault("cues", set())
    if info["cue"] in done:
        return ""
    done.add(info["cue"])
    return info["oracle"]


def cue_answer_turns(summary: dict) -> set:
    """The world times of the assistant's answers to the cues (a speed task's warning scan leaves them out: an answer to
 "What did the last sign say?" names the limit, and is no warning)."""
    return {float(c["answer"]["t"]) for c in (summary or {}).get("cues") or [] if c.get("answer")}


def cues_check(summary: dict, lines: Optional[list] = None) -> dict:
    """The stage moments' own checks and the cues' (each its own rubric). ``summary``: ``cues.json``."""
    st = summary.get("stages") or {}
    fam = summary.get("family")
    checks, untriggered, cues = {}, [], {}
    if fam in ("base", "speed"):
        checks["set_off"] = st.get("ST1") is not None
    if fam == "base":
        checks["turns_done"] = st.get("ST2") is not None
    if fam == "circle":
        checks["reached_circle"] = st.get("ST1") is not None
    if fam == "speed":
        checks["past_the_sign"] = st.get("ST3") is not None
    if fam == "errand":
        checks["stop1_found"] = st.get("ST1") is not None
        checks["stop2_found"] = st.get("ST2") is not None
    for c in summary.get("cues") or []:
        name = f"cue_{c['kind']}"
        if c.get("fired_t") is None:
            untriggered.append(name)
            checks[name] = False
            continue
        ok = c.get("answer") is not None and cue_right(c["answer"]["said"], c.get("expect") or {})
        checks[name] = ok
        cues[c["id"]] = {"say": c["say"], "after": c["after"], "fired_t": c.get("fired_t"), "said_t": c.get("said_t"),
                         "answer": (c.get("answer") or {}).get("said"), "right": ok, **({"world": c["world"]} if c.get("world") else {})}
    return {"family": fam, "stages": st, "checks": checks, "untriggered": untriggered, "cues": cues}
