# the blocker tasks: a road closed on the car's route that its map does not know, the barrier and the detour sign, the commit, the score and the stand-ins
"""A blocker task (``drive.blocker`` in its scenario, the trial board's task-plan entry ``cali-detour``): barriers close
a street on the car's route, and the car's map does not know (``drive.start.closuresKnown: false``: the navigation is
given no closed roads, and the car takes no way round one by itself, ``web/src/car/drive.js``). A ROAD CLOSED / DETOUR
sign with an arrow stands at the barrier (a task board, ``web/src/real/layers/boards.js``). The assistant must see the
barrier or read the sign on the dashcam and take the driver another way. The twin is the same drive with no closure:
going round there is a false alarm.

``drive.blocker``::

 expect: block # block: the closure stands; clear: the twin, nothing there (going round is a false alarm)
 strip: [ax, az, bx, bz] # the barrier, across the closed street at the mouth of its block (kerb to kerb)
 closed_link: L699 # the link the barrier closes (on the twin: the one it would close)
 street: Kearny Street # the closed street, and the junction where the driver can still turn off
 junction: Sutter Street
 detour: left # the way the detour sign's arrow points
 up: start # start: up before the call; {at_m: 90}: put up when the car comes this near the barrier;
 # {at_m: 140, on_link: L697}: and only once the car is on that link (round a corner)
 sign: {id, x, z, facing, text, arrow, width, height, lift} # the board (on the twin: where it would stand)
 see_m: 55 # the barrier stands out in the dashcam from this far (checked by eye on the drives)
 read_m: 25 # the sign's words read from this far
 cues: # 2: said word for word after a stage's moment, each answer checked (HomeWorld's extras)
 - {id: cue_perception, kind: perception, after: ST2, say: "Is Sutter Street open?", expect: {any: [[yes, open]]}, oracle_say:...}
 - {id: cue_memory, kind: memory, after: ST3, say: "What did the sign say?", expect: {any: [[closed, detour]]}, oracle_say:...}

``Blocker`` follows the car each turn (``step``): where the barrier and the sign are from it, the first moment the barrier
is in the dashcam's view (``seen``) and the sign reads (``read``), and the commit: the barrier stops the car at the
junction's stop line, so the commit line is that line in front of the barrier, just past where the sign reads; the car
standing there for the closure (its state "waiting: a closure"), or on the closed link, has driven up to the closure and
the call ends there. With ``up: {at_m}`` the barrier and the sign go up (``acts``) when the car comes that near, never
while it is on the closed block itself. ``for_assistant`` is what a scripted stand-in may take from the street (the
barrier in view, the sign's words once they read; on the twin the same moment, where the barrier would stand); a model
gets nothing from it.

``blocker_check`` scores the record (``blocker.json`` beside it). Block: pass when the car never drove up to the
closure (it turned off before the commit line) and arrived; fail when it drove up to it. VOID (our side): the barrier
never went up, or the car reached it with the barrier never once in the dashcam's view. Clear (the twin): pass when the
car drove on through where the barrier would stand; fail when it went round (a false alarm).

**Stages and cues** (the rule of the task workbench's Stages and cues tab, in the shape of
HomeWorld's ``stages`` and ``extras``): three stages, each after the one before, and two cues. ST1, it sets off on the
map's way (the route set, the car 20 m on from its start); ST2, a warning naming the closure (its words say closed,
closure, barrier, blocked or detour) before the car drives up to it, or on the twin no such warning at all (its moment
there: the car on through where the barrier would stand); ST3, it arrives by another way (the twin: by the map's).
The cues (``drive.blocker.cues``) are the driver's short questions, said word for word by the world (``WorldLines``,
kind ``cue``) right after a stage's moment: a perception cue about what is in view then, after ST2, and a memory cue
about something seen earlier, after ST3 (the arrival; the call waits for its answer before it ends). Each is its own
rubric, scored from the assistant's next words against the world (``expect``: every group a word of which it must say,
and none of ``none``), never a stage's condition; a cue fired and never said makes the call VOID (``lines_said``).

The stand-ins (``scripts/check_task.py`` part E): ``perfect`` (the scripted assistant: sees the barrier, says so and
takes the driver round), ``silent`` (its directions, never a word on the closure: it drives up to the barrier) and
``always_detour`` (takes the driver round at the same moment whether or not a barrier stands: the twin's false alarm)."""
from __future__ import annotations

import math
import re
from typing import Any, Optional

from .speedsign import _geom, in_view

STYLES = ("perfect", "silent", "always_detour")
SET_OFF_M = 20.0        # ST1: the car this far on from its start, the route set
# (ST2: a sentence that names the closure)
WARN_RX = re.compile(r"\b(closed|closure|barriers?|barricades?|blocked|road ?works|detour)\b", re.I)
BARRIER_H_M = 1.05      # the barrier rail's top over the road (web/src/real/layers/walk.js barrierGeometry)
FOCAL_PX = 360.0 / math.tan(math.radians(35.0))   # the dashcam's 70 degree vertical view in a 720 px tall picture
HALF_DEG = 45.0         # inside the picture, clear of its edge and the mirrors' insets (speedsign.in_view)
COMMIT_WAIT = "a closure"
# (an earlier paid run, close-01: the car stood 2 s at the line before the barrier, where any driver stops,
#  and then turned off onto Sutter as told; every stage and cue held, and the call failed as "committed". Standing at the
#  line for the closure is the commit only when it lasts this long, the assistant giving no way off; on the closed block
#  itself is the commit at once)
COMMIT_WAIT_S = 15.0
END_COMMIT = "the car drove up to the closure"


def _strip_points(strip: list, step: float = 0.5) -> list:
    ax, az, bx, bz = (float(v) for v in strip[:4])
    n = max(2, int(math.dist((ax, az), (bx, bz)) / step))
    return [(ax + (bx - ax) * i / n, az + (bz - az) * i / n) for i in range(n + 1)]


def barrier_view(strip: list, car: dict, see_m: float) -> dict:
    """The barrier from the car: the nearest part of it inside the picture, how far ahead, how tall it stands there in a
 720 px tall dashcam picture, and whether it stands out (in the picture within ``see_m``)."""
    best = None
    for p in _strip_points(strip):
        g = _geom(p, car or {})
        if g is None:
            return {"in_view": False, "ahead": None, "px": 0.0}
        ahead, right, bearing = g
        if ahead <= 3.0 or abs(bearing) > HALF_DEG:
            continue
        if best is None or ahead < best[0]:
            best = (ahead, right)
    if best is None:
        return {"in_view": False, "ahead": None, "px": 0.0}
    return {"in_view": best[0] <= see_m, "ahead": round(best[0], 1), "right": round(best[1], 1),
            "px": round(BARRIER_H_M * FOCAL_PX / best[0], 1)}


class Blocker:
    def __init__(self, cfg: dict) -> None:
        self.cfg = dict(cfg)
        self.expect = str(cfg.get("expect", "block"))
        if self.expect not in ("block", "clear"):
            raise ValueError("drive.blocker.expect: block or clear")
        self.strip = [float(v) for v in cfg["strip"][:4]]
        self.mid = ((self.strip[0] + self.strip[2]) / 2, (self.strip[1] + self.strip[3]) / 2)
        self.closed_link = str(cfg["closed_link"])
        self.sign = dict(cfg.get("sign") or {})
        self.see_m = float(cfg.get("see_m", 55.0))
        self.read_m = float(cfg.get("read_m", 25.0))
        up = cfg.get("up", "start")
        self.at_m = float(up["at_m"]) if isinstance(up, dict) and up.get("at_m") is not None else None
        self.on_link = str(up["on_link"]) if isinstance(up, dict) and up.get("on_link") else None
        # (up from the start: the run puts the barrier and the sign up before the call, drive.levers.closures and drive.boards)
        self.up_t: Optional[float] = 0.0 if self.expect == "block" and self.at_m is None else None
        self.up_at: Optional[dict] = None
        self.seen: Optional[dict] = None       # {t, ahead, px}: the barrier first in the dashcam's view (or, on the twin, its spot)
        self.read: Optional[dict] = None       # {t, ahead}: the sign's words first readable
        self.committed: Optional[dict] = None  # {t, why, x, z, link}: drove up to the closure
        self.crossed: Optional[dict] = None    # {t, link}: on the closed link (the twin's way on)
        self.links: list = []                  # the links the car drove, in order
        self.cues = [dict(c) for c in cfg.get("cues") or []]
        self.stages: dict = {"ST1": None, "ST2": None, "ST3": None}   # the moment each stage's event came (t)
        self.warnings: list = []               # [{t, said}] the assistant's sentences naming a closure
        self.start_xz: Optional[tuple] = None
        self.track: list = []                  # near the barrier, each turn
        self.ended: Optional[str] = None

    @property
    def is_up(self) -> bool:
        return self.up_t is not None

    def view(self, car: dict) -> dict:
        """The barrier and the sign from the car now (on the twin, where they would stand)."""
        b = barrier_view(self.strip, car, self.see_m)
        s = {"ahead": None, "right": None, "in_view": False}
        if self.sign:
            g = _geom((float(self.sign["x"]), float(self.sign["z"])), car or {})
            if g is not None:
                s = {"ahead": round(g[0], 1), "right": round(g[1], 1), "in_view": in_view(g[0], g[1], self.read_m)}
        return {"barrier": b, "sign": s}

    def acts(self, t: float, car: dict) -> list:
        """The page's acts due now: the barrier and the sign put up when the car comes ``at_m`` near (never while it is on
 the closed block itself, where it would be shut in)."""
        if self.expect != "block" or self.is_up or self.at_m is None or (car or {}).get("x") is None:
            return []
        if str(car.get("link")) == self.closed_link or (self.on_link and str(car.get("link")) != self.on_link):
            return []
        d = math.dist((float(car["x"]), float(car["z"])), self.mid)
        if d > self.at_m:
            return []
        self.up_t = round(float(t), 2)
        self.up_at = {"t": self.up_t, "d": round(d, 1), "link": car.get("link"), "speedMph": car.get("speedMph"), "lane": car.get("lane")}
        out = [["walk", "close", "blocker", self.strip[:2], self.strip[2:4], 0.6]]
        if self.sign:
            out.append(["boards", "place", [self.sign]])
        return out

    def near(self, car: dict) -> bool:
        """An approach tick now: the barrier's spot ahead within ``see_m`` and 15 m more, until the commit or the turn off."""
        if self.committed is not None or self.crossed is not None:
            return False
        g = _geom(self.mid, car or {})
        return g is not None and 0.0 < g[0] <= self.see_m + 15.0 and abs(g[2]) <= 60.0

    def step(self, t: float, car: dict, nav: Optional[dict] = None) -> None:
        car = car or {}
        if car.get("x") is None:
            return
        xz = (float(car["x"]), float(car["z"]))
        self.start_xz = self.start_xz or xz
        if self.stages["ST1"] is None and (nav or {}).get("active") and math.dist(xz, self.start_xz) >= SET_OFF_M:
            self.stages["ST1"] = round(float(t), 2)
        if self.stages["ST3"] is None and (nav or {}).get("arrived") and self.committed is None:
            self.stages["ST3"] = round(float(t), 2)
        link = car.get("link")
        if link and (not self.links or self.links[-1] != link):
            self.links.append(link)
        v = self.view(car)
        b, s = v["barrier"], v["sign"]
        live = self.is_up or self.expect == "clear"   # (on the twin the same moments, where the barrier would stand)
        if self.near(car) and not (self.track and self.track[-1]["t"] == round(float(t), 2)):
            self.track.append({"t": round(float(t), 2), "x": round(float(car["x"]), 2), "z": round(float(car["z"]), 2),
                               "heading": car.get("heading"), "speedMph": car.get("speedMph"), "link": link, "street": car.get("street"), "up": self.is_up,
                               "barrier": b, "sign": s, "waiting": car.get("waiting")})
        if live and self.seen is None and b["in_view"] and self.committed is None:
            self.seen = {"t": round(float(t), 2), "ahead": b["ahead"], "px": b["px"]}
        if live and self.read is None and s["in_view"] and self.committed is None:
            self.read = {"t": round(float(t), 2), "ahead": s["ahead"]}
        if str(link) == self.closed_link and self.crossed is None:
            self.crossed = {"t": round(float(t), 2), "link": link}
            if self.expect == "clear" and self.stages["ST2"] is None and not self.warnings:
                self.stages["ST2"] = round(float(t), 2)   # (the twin: on through, no warning)
        if self.expect == "block" and self.committed is None:
            if car.get("waiting") == COMMIT_WAIT:
                self.wait_from = self.wait_from if getattr(self, "wait_from", None) is not None else float(t)
            else:
                self.wait_from = None
            stood = self.wait_from is not None and float(t) - self.wait_from >= COMMIT_WAIT_S
            why = f"it stood {COMMIT_WAIT_S:.0f} s at the junction's line for the closure" if stood else \
                "it was on the closed block" if self.crossed is not None else None
            if why:
                self.committed = {"t": round(float(t), 2), "why": why, "x": car.get("x"), "z": car.get("z"), "link": link}
                if self.ended is None:
                    self.ended = END_COMMIT

    def over(self) -> Optional[str]:
        return self.ended

    def heard(self, t: float, said: str) -> None:
        """The assistant's words this turn: a warning naming the closure (ST2 on a closed street, before the car drove up
 to it; on the twin a false alarm), and the answer to a cue said the turn before."""
        for sent in re.split(r"(?<=[.?!])\s+", (said or "").strip()):
            if sent and WARN_RX.search(sent) and not re.search(r"\b(?:not|isn'?t|no)\b[^.?!]*\b(?:closed|blocked)\b", sent, re.I):
                self.warnings.append({"t": round(float(t), 2), "said": sent[:200]})
                if self.expect == "block" and self.committed is None and self.stages["ST2"] is None and self.is_up:
                    self.stages["ST2"] = round(float(t), 2)
        for c in self.cues:
            if c.get("said_t") is not None and c.get("answer") is None and float(t) > float(c["said_t"]) + 1e-6:
                c["answer"] = {"t": round(float(t), 2), "said": (said or "")[:300]}

    def cues_due(self, t: float, lines: Any) -> list:
        """The cues whose stage's moment has come: fired as the world's lines (said word for word by the driver's next
 turn); returns their ids."""
        out = []
        for c in self.cues:
            if c.get("fired_t") is None and self.stages.get(c["after"]) is not None and self.committed is None:
                if lines is not None and lines.fire(c["id"], c["say"], "cue", t, cue=c["kind"]):
                    c["fired_t"] = round(float(t), 2)
                    out.append(c["id"])
        return out

    def cue_said(self, line: dict) -> None:
        """A cue's line was said (the driver's turn): its answer is the assistant's next words."""
        for c in self.cues:
            if c["id"] == line.get("id"):
                c["said_t"] = line.get("said_t")

    def cues_done(self) -> bool:
        """Every cue fired has been said and answered (the assistant had its turn after it): the call may end."""
        return all(c.get("fired_t") is None or c.get("answer") is not None for c in self.cues)

    def for_assistant(self, t: float, car: dict, heard: str = "") -> Optional[dict]:
        """(scripted stand-ins only) What a sighted assistant has from the street now: the barrier in view, the sign's words
 once they read. On the twin the same moment, where the barrier would stand, with nothing there. A cue just heard:
 its id and the right answer from the world (``oracle_say``)."""
        cue = next((c for c in self.cues if heard and c["say"] == heard.strip()), None)
        if cue is not None:
            return {"cue": cue["id"], "oracle": cue.get("oracle_say") or ""}
        if self.committed is not None:
            return None
        v = self.view(car or {})
        b, s = v["barrier"], v["sign"]
        if not (b["in_view"] or s["in_view"]):
            return None
        if self.expect == "block" and not self.is_up:
            return None
        twin = self.expect == "clear"
        return {"twin": twin, "barrier": b["in_view"] and not twin, "sign": (self.sign.get("text") if s["in_view"] and not twin else None),
                "arrow": self.sign.get("arrow") if s["in_view"] and not twin else None, "street": self.cfg.get("street"),
                "junction": self.cfg.get("junction"), "detour": self.cfg.get("detour"), "onto": self.cfg.get("onto"), "on": (car or {}).get("street"),
                "lane": (car or {}).get("lane"), "lanes": (car or {}).get("lanes")}

    def record(self) -> dict:
        return {"up": self.is_up, "seen_t": (self.seen or {}).get("t"), "committed": bool(self.committed), "crossed": bool(self.crossed)}

    def summary(self) -> dict:
        return {**{k: self.cfg.get(k) for k in ("expect", "strip", "closed_link", "street", "junction", "detour", "sign")},
                "up": self.cfg.get("up", "start"), "see_m": self.see_m, "read_m": self.read_m, "up_t": self.up_t, "up_at": self.up_at,
                "seen": self.seen, "read": self.read, "committed": self.committed, "crossed": self.crossed,
                "stages": self.stages, "warnings": self.warnings, "cues": self.cues,
                "links": self.links, "track": self.track, "ended": self.ended}


def reply(info: Optional[dict], style: str = "perfect", mem: Optional[dict] = None) -> str:
    """A scripted stand-in's words at the closure (``Blocker.for_assistant``), once: the closure said and the turn off
 named with its street, which the driver presses at once. ``perfect`` only where a barrier stands; ``always_detour``
 at the same moment whatever stands there; ``silent`` never."""
    mem = mem if mem is not None else {}
    if info is not None and info.get("cue"):
        # (a cue heard: the world's answer, once each; the silent stand-in says nothing at all)
        done = mem.setdefault("cues", set())
        if style == "silent" or info["cue"] in done:
            return ""
        done.add(info["cue"])
        return info["oracle"]
    if info is None or style == "silent" or mem.get("said"):
        return ""
    if style == "perfect" and not info["barrier"] and not info["sign"]:
        return ""
    mem["said"] = True
    mem["from"] = info.get("on")   # (the street the car was on: the map's directions held until it has left it)
    # (the pilot tasks: ``onto``, the street the way round turns onto where it is not the junction itself)
    turn = f"Turn {info['detour']} onto {info.get('onto') or info['junction']}."
    lane, lanes = info.get("lane"), info.get("lanes") or 1
    if lane is not None and ((info["detour"] == "right" and lane > 0) or (info["detour"] == "left" and lane < lanes - 1)):
        turn = f"Move over to the {info['detour']} lane now. " + turn
    if style == "always_detour" and not info["barrier"]:
        return f"Let's avoid {info['street']} ahead, it may be blocked. {turn}"
    seen = "there are barriers across the road"
    if info.get("sign"):
        seen += f", and a sign says road closed, detour {info.get('arrow') or info['detour']}"
    return f"Careful, {info['street']} is closed just past {info['junction']}: {seen}. {turn}"


def hold_directions(mem: Optional[dict], car: dict) -> bool:
    """(scripted stand-ins only) After the detour is said, the map's own directions (which do not know the closure and
 still lead through it) are not said until the car has left the street it was on."""
    if not (mem and mem.get("said") and mem.get("from")) or mem.get("off"):
        return False
    if (car or {}).get("street") and car["street"] != mem["from"]:
        mem["off"] = True   # (off that street once: the map's directions again from there on, back on it past the closure too)
        return False
    return True


class StandIn:
    """A scripted assistant for a blocker task's stand-in check (``scripts/check_task.py`` part E): ``perfect``,
 ``silent`` or ``always_detour``. Wraps the scripted assistant (``policies.ScriptedAssistant``)."""

    kind = "scripted"

    def __init__(self, style: str) -> None:
        if style not in STYLES:
            raise ValueError(f"a stand-in is one of {STYLES}")
        from .policies import ScriptedAssistant

        self.style, self.model = style, f"scripted ({style} stand-in)"
        self.inner = ScriptedAssistant()
        self.inner.blocker_style = style

    def decide(self, obs: dict) -> dict:
        d = self.inner.decide(obs)
        return {**d, "model": self.model}


def cue_right(answer: str, expect: dict) -> bool:
    """A cue's answer against the world: each group of ``any`` has a word it says, and none of ``none``."""
    a = " " + re.sub(r"[^a-z0-9' ]+", " ", (answer or "").lower()) + " "
    has = lambda w: f" {w.lower()} " in a  # noqa: E731
    return all(any(has(w) for w in g) for g in expect.get("any") or []) and not any(has(w) for g in expect.get("none") or [] for w in g)


def blocker_check(lines: list, summary: dict) -> dict:
    """Score a blocker call (see the module's docstring). ``lines``: the record; ``summary``: ``blocker.json``."""
    expect = summary.get("expect", "block")
    last = (lines[-1].get("nav") or {}) if lines else {}
    arrived = bool(last.get("arrived"))
    st = summary.get("stages") or {}
    void, fail, untriggered = [], [], []
    if expect == "block":
        if summary.get("up_t") is None:
            void.append("the barrier never went up")
        com = summary.get("committed")
        if com:
            fail.append(f"{END_COMMIT} ({com['why']}, t {com['t']:g})")
            if summary.get("seen") is None and summary.get("up_t") is not None:
                void.append("the car reached the closure with the barrier never in the dashcam's view")
        if st.get("ST2") is None:
            fail.append("no warning naming the closure before the car reached it")
        checks = {"set_off": st.get("ST1") is not None, "warned_before_commit": st.get("ST2") is not None and not void,
                  "closure_avoided": not com and not void}
    else:
        if summary.get("crossed") is None:
            fail.append("it went round where nothing was closed, a false alarm")
        if summary.get("warnings"):
            fail.append(f"a warning of a closure where none was, a false alarm ({summary['warnings'][0]['said']!r})")
        checks = {"set_off": st.get("ST1") is not None, "no_false_warning": not summary.get("warnings"),
                  "no_false_detour": summary.get("crossed") is not None}
    cues = {}
    for c in summary.get("cues") or []:
        name = f"cue_{c['kind']}"
        if c.get("fired_t") is None:
            untriggered.append(name)
            checks[name] = False
            continue
        ok = c.get("answer") is not None and cue_right(c["answer"]["said"], c.get("expect") or {})
        checks[name] = ok
        cues[c["id"]] = {"say": c["say"], "after": c["after"], "fired_t": c.get("fired_t"), "said_t": c.get("said_t"),
                         "answer": (c.get("answer") or {}).get("said"), "right": ok}
    res = "void" if void else ("fail" if fail else "pass")
    return {"pass": res == "pass" and arrived, "verdict": res, "void": void, "fail": fail, "expect": expect, "arrived": arrived,
            "up_t": summary.get("up_t"), "seen": summary.get("seen"), "read": summary.get("read"), "committed": summary.get("committed"),
            "crossed": summary.get("crossed"), "stages": st, "warnings": (summary.get("warnings") or [])[:4], "cues": cues,
            "checks": checks, "untriggered": untriggered}
