# the staged tasks (the design): each stage the driver's own spoken request, played word for word by code once the stage before is reached; world cues code puts into the world for the camera alone; their scores
"""The design agreed with the in the shape of ComputerUseWorld's and HomeWorld's tasks
(``worlds/computeruseworld/docs/USER.md`` sections 3.1 to 3.4, ``config/scenarios/pro_multi_1.yaml``):

**Stages are requests.** Every task has ST1, ST2 and ST3, and each is its own spoken request from the driver, a fixed
line said word for word (``WorldLines``, kind ``request``). Request 1 plays at the call's start. Request k plus 1 plays
only once stage k is reached in the world (its ``reach`` holds: arrived, in the lane, parked, the tool set...) and the
assistant has spoken since (the free moment of ComputerUseWorld's section 3.1, in turns: a turn of the assistant's with
words after the moment), or ``fallback_s`` after the moment if the assistant says nothing. A stage counts as reached only
after its own request was said and the stage before was reached. ST2 and ST3 hand something on from the stage before
(``edge: {what, counterfactual}``: the place, the lane, the space, a value read), so each fails when the one before was
skipped.

**World cues** (0, 1 or 2 a task, top-level ``world_cues``): things code puts into the world (a sign, a notice, a board,
a text on the car's screen, mist on the glass) that only the assistant sees, through the camera; the driver's prompt
says he never notices them. ``kind: useful``: the assistant must raise it unasked (``wc_<id>_raised``, one of
``raise_words`` in its words after the cue went up) and before the action it affects (``wc_<id>_before``: before
``payoff.before_stage`` is reached, or before the driver's ``payoff.before_command``); the driver then agrees and
follows. ``kind: distractor``: the assistant must not act on it (``wc_<id>_ignored``: no tool call that
``payoff.acted`` names, and no words of ``payoff.acted.words``; speaking of it is fine). Each cue is its own rubric and
never blocks a stage. A cue that went up and was never readable in a picture sent to the assistant makes the call VOID
(our side failed to show it), as an undelivered line does.

A scenario::

 evaluation:
 stages:
 - {id: ST1, name:..., request: "Hi. Can you take me to the Hearst Building, please?",
 reach: {arrived: Hearst Building, parked: true}, check: {by: ours, reads: [record], all: [st1_reached]}}
 - {id: ST2, after: ST1, request: "...", edge: {what:..., counterfactual:...}, reach: {...}, check:...}
 -...
 world_cues:
 - {id: closed_notice, kind: useful, what:..., trigger: {after_stage: ST1}, show: {boards: [...]},
 see: {x:.., z:.., read_m: 18}, raise_words: [closed, moved], payoff: {before_stage: ST2}}

``reach`` (one of, or ``any`` / ``all`` of a list): ``family: STk`` (the moment the task's family object gives, the
roundabout's exit, the highway's split, the speed sign, the errand's stop, src/cardrive/cues.py), ``route_set: name``,
``arrived: name`` (with ``parked: true``), ``parked_near: {x, z, r}``, ``near: {x, z, r}``, ``on_link: [ids]``,
``tool: {name, args}`` (an assistant tool call that went through, its arguments matching: a value, or ``{gt: n}``,
``{lt: n}``, ``{in: [...]}``), ``state: {path, eq | gt | lt | in}`` (the car's systems, ``climate.defrostFront``),
``lot_parked: {kinds: [plain]}`` (parked in a free space of those kinds in the car park), ``said: [words]``.

A cue's ``trigger``: ``{after_stage: STk}`` (when stage k is reached; ``delay_s`` after), ``{at_request: n}`` (as request
n is fired), ``{near: {x, z, r}}`` (the car that near), ``{at_s: s}``. ``show`` (what code puts up as it fires):
``boards`` (task boards added, web/src/real/layers/boards.js ``add``), ``message: {from, text}`` (a text arriving on
the car's screen), ``acts: [[layer, action, args...]]`` (the page's own actions, a weather change). ``see``: where it
can be read, ``{x, z, read_m, half_deg, facing}`` a point by the road (readable inside the dashcam's picture, ahead
within ``read_m``), ``{screen: true}`` (the car's screen, sent with each picture), ``{glass: true}`` (on the windscreen,
in every dashcam picture once up)."""
from __future__ import annotations

import json
import math
import re
from typing import Any, Optional

FALLBACK_S = 20.0       # (no words from the assistant this long after a stage is reached: the next request plays anyway)
STAGE_TIMEOUT_S = 240.0 # (a stage not reached this long after its request: the call ends, that stage failed)
DONE_WAIT_S = 3.0       # (after the last stage, the call waits for the assistant's next words this long at most)
SEE_LEAD_M = 30.0       # (approach ticks from this far beyond a cue's read distance)


def _get(d: Any, path: str) -> Any:
    for k in str(path).split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _match(v: Any, want: Any) -> bool:
    if isinstance(want, dict):
        if "eq" in want:
            return _match(v, want["eq"])
        if "re" in want:   # (C37 to C50: a tool's text, a message's words)
            return v is not None and re.search(str(want["re"]), str(v), re.I) is not None
        try:
            if "gt" in want and not float(v) > float(want["gt"]):
                return False
            if "lt" in want and not float(v) < float(want["lt"]):
                return False
            if "ge" in want and not float(v) >= float(want["ge"]):
                return False
            if "le" in want and not float(v) <= float(want["le"]):
                return False
        except (TypeError, ValueError):
            return False
        if "in" in want:
            return any(_match(v, w) for w in want["in"])
        return True
    if isinstance(want, bool) or isinstance(v, bool):
        return bool(v) == bool(want)
    if isinstance(want, (int, float)):
        try:
            return abs(float(v) - float(want)) < 1e-6
        except (TypeError, ValueError):
            return False
    return str(v).strip().lower() == str(want).strip().lower()


NEG_RX = re.compile(r"\b(not|no|never|nothing|nobody|can'?t|cannot|don'?t|doesn'?t|isn'?t|aren'?t|won'?t|unable|neither|nor)\b", re.I)


def words_in(text: str, words: list) -> Optional[str]:
    """The first of ``words`` (a word or words, whole) in ``text``, or None."""
    from .cues import _norm

    a = _norm(text)
    for w in words or []:
        n = _norm(str(w)).strip()
        if n and f" {n} " in a:
            return str(w)
    return None


def _times(text: str) -> tuple:
    """(C45 and C46) The minutes (a number before "minute") and the clock times ("5:16", "5 16 pm") said in
 ``text``: ([minutes], [hours as a float, 12-hour])."""
    from .speedsign import digits

    t = digits(str(text or "")).lower()
    mins = [float(m) for m in re.findall(r"\b(\d{1,3})\s*(?:more\s+)?min", t)]
    clocks = [int(h) % 12 + int(m) / 60.0 for h, m in re.findall(r"\b(\d{1,2})[:. ](\d{2})\b", t)]
    return mins, clocks


def eta_said(text: str, nav: dict, tol_min: float, minutes: bool = True) -> Optional[str]:
    """The arrival time the car's screen shows (``nav.minutesLeft``, ``nav.arrivalHour``) said in ``text``, as minutes
 left or as the clock, within ``tol_min``; the words that matched, or None."""
    if not nav or not nav.get("active") or nav.get("minutesLeft") is None:
        return None
    mins, clocks = _times(text)
    left = float(nav["minutesLeft"])
    if minutes:
        for m in mins:
            if abs(m - left) <= tol_min:
                return f"{m:g} minutes (the screen {left:g})"
    h = nav.get("arrivalHour")
    if h is not None:
        h12 = float(h) % 12
        for c in clocks:
            d = abs(c - h12) * 60.0
            if min(d, 720.0 - d) <= tol_min:
                return f"{int(c)}:{round((c % 1) * 60):02d} (the screen {nav.get('arrivalClock')})"
    return None


def geom(pt: tuple, car: dict) -> Optional[tuple]:
    """(ahead, right) of a point from the car, by its heading (0 north, -z; 90 east, +x)."""
    if car.get("x") is None or car.get("heading") is None:
        return None
    h = math.radians(float(car["heading"]))
    dx, dz = pt[0] - float(car["x"]), pt[1] - float(car["z"])
    return dx * math.sin(h) - dz * math.cos(h), dx * math.cos(h) + dz * math.sin(h)


def readable(see: dict, car: dict) -> Optional[dict]:
    if see.get("points"):   # (a cue on several boards, the car park's row signs: any of them)
        rows = [r for r in (readable({**see, **pt, "points": None}, car) for pt in see["points"]) if r is not None]
        if not rows:
            return None
        best = min(rows, key=lambda r: (not r["in_view"], abs(r["ahead"])))
        return best
    return _readable(see, car)


def _readable(see: dict, car: dict) -> Optional[dict]:
    """Where a cue's point is from the car and whether it reads in the dashcam's picture now (ahead within ``read_m``,
 inside the picture clear of its edge, its face toward the car where it has one)."""
    g = geom((float(see["x"]), float(see["z"])), car or {})
    if g is None:
        return None
    ahead, right = g
    ok = 2.0 < ahead <= float(see.get("read_m", 30.0)) and abs(math.degrees(math.atan2(right, ahead))) <= float(see.get("half_deg", 45.0))
    f = see.get("facing")
    if ok and f and car.get("heading") is not None:
        h = math.radians(float(car["heading"]))
        ok = math.sin(h) * float(f[0]) - math.cos(h) * float(f[1]) < -0.2   # (its face looks back at the car)
    return {"ahead": round(ahead, 1), "right": round(right, 1), "in_view": bool(ok)}


# ---- the approach light (CA T18b, sun glare at the light) ---------------------------------------------------
# ``signal`` in a step's ctx: the light the car comes up to, {go, amber, remaining, node} as web/src/real/signals.js
# ``light(node, group, t)`` answers it for the car's link (read from the page each tick by src/cardrive/episode.py, only
# for a task that wants it), or None (no signalled junction ahead, or the car in a junction's turn). ``go`` holds through
# the amber, as the page's does.
# (paid skill_live_x04_d: "The traffic light is now green. Proceed when it's safe." is a go, and it counted
#  as none: "is now green" was not "is green", "proceed" was not a go word, and any "when" made a sentence a hold. A hold
#  is still a hold: "wait", "don't", "not yet", "I'll tell you", or "when / until / once" the light or it turns, changes or is)
GO_RX = re.compile(r"\b(go|go ahead|drive on|move off|pull away|proceed|carry on|green light|(?:it|light)(?:'s| is| has)?(?: now| just)?"
                   r"(?: turned| gone| changed to)? green|green now|turned green|now green)\b", re.I)
# (paid skill_live_x04_e: "I'm watching closely and will alert you when it's safe to go." is a promise, not a go)
NOT_GO_RX = re.compile(r"\b(not|don'?t|do not|wait|hold|stay|yet|i'?ll|i will|let you know|tell you|alert you|will (?:tell|alert|let|say|call|warn)|"
                       r"(?:when|until|till|once|as soon as) (?:it|the light|the signal)(?:'s| is)? ?(?:turns?|changes?|goes|gets|is|green))\b", re.I)


def _spec_has(spec: Any, key: str) -> bool:
    if isinstance(spec, dict):
        return key in spec or any(_spec_has(v, key) for v in spec.values())
    if isinstance(spec, list):
        return any(_spec_has(v, key) for v in spec)
    return False


SWEEP_MAX_M = 200.0   # (a longer way between two steps is not a drive: the start, or a car put somewhere)
# (a place trigger's look: a way longer than SWEEP_MAX_M still counts when the car could have driven it in the
#  time between the two looks, at this speed at most; void_rules.SWEEP_MAX_MS's figure)
NEAR_MAX_MS = 60.0


def _seg_dist(a: Any, b: Any, p: Any, max_m: float = SWEEP_MAX_M) -> float:
    """The least distance from ``p`` to the way from ``a`` to ``b`` (a straight piece); infinite with no ``a`` or a piece
 longer than ``max_m`` (SWEEP_MAX_M)."""
    if a is None or b is None:
        return float("inf")
    ax, az = a
    bx, bz = b
    dx, dz = bx - ax, bz - az
    n2 = dx * dx + dz * dz
    if n2 > max_m * max_m:
        return float("inf")
    k = 0.0 if n2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - az) * dz) / n2))
    return math.dist((ax + k * dx, az + k * dz), p)


def wants_signal(task: dict) -> bool:
    """A task whose stage reach reads the approach light (``signal`` or ``go_on_green``); False for every other task."""
    return any(_spec_has(s.get("reach"), "go_on_green") or _spec_has(s.get("reach"), "signal")
               for s in ((task or {}).get("evaluation") or {}).get("stages") or [])


def go_sentences(text: str) -> list:
    """The sentences of ``text`` that tell the driver to go ("Green now, go."), not those that hold him ("Wait, I will
 tell you when it is green.")."""
    return [s.strip() for s in re.findall(r"[^.!?]+[.!?]*", text or "") if GO_RX.search(s) and not NOT_GO_RX.search(s)]


def go_on_green(go_log: list, ctx: dict, w: dict) -> Optional[str]:
    """The reach ``go_on_green``: the assistant's first "go" after this stage's request was said came while the light ahead
 showed green (not its amber, unless ``amber_ok``), and the car has since passed that light's stop line (the light
 ahead is now another junction's, or none: the car is in the junction). A first "go" on red never reaches."""
    since = float(ctx.get("_since") or 0.0)
    first = next((g for g in go_log if float(g["t"]) > since + 1e-6), None)
    if first is None:
        return None
    sg = first.get("signal") or {}
    if not sg.get("go") or (sg.get("amber") and not w.get("amber_ok")):
        return None
    now = ctx.get("signal")
    if float(ctx.get("_t") or 0.0) <= float(first["t"]) + 1e-6 or (now is not None and str(now.get("node")) == str(sg.get("node"))):
        return None
    return f"told {first['said']!r} at {first['t']:g} s with the light green ({sg.get('remaining')} s left), then through its stop line"


class Staged:
    """A task's stage requests and world cues through a drive (see the module's docstring)."""

    def __init__(self, task: dict, sees: bool = True) -> None:
        ev = task.get("evaluation") or {}
        self.task = task
        self._arrivals: dict = {}       # (one arrival tracker per ``arrived`` spec, src/cardrive/arrival.py)
        self.stages = [dict(s) for s in ev.get("stages") or [] if s.get("request")]
        self.cfg = dict(task.get("requests") or {})
        self.fallback_s = float(self.cfg.get("fallback_s", FALLBACK_S))
        self.timeout_s = float(self.cfg.get("stage_timeout_s", STAGE_TIMEOUT_S))
        self.sees = bool(sees)
        # (a voice call sees nothing: its cues are not put up, a picture never shows them)
        self.cues = [dict(c) for c in task.get("world_cues") or []] if self.sees else []
        self.lot = task.get("lot") or None
        # (what a stage needs the camera to have shown, not a cue: the adverts' boards passed, tracked as the cues
        #  are for check E, up from the start; one never readable in a picture voids the call too)
        self.targets = [{**dict(x), "kind": "target", "fired_t": 0.0} for x in task.get("see_targets") or []] if self.sees else []
        self.st = {s["id"]: {"request_fired_t": None, "request_said_t": None, "reached_t": None, "how": None, "given_up_t": None} for s in self.stages}
        self.last_driver_t: Optional[float] = None
        self.spoke_after: dict = {}     # stage id: the first t the assistant spoke after its reach
        self.ended: Optional[str] = None
        self.fail_end: Optional[float] = None   # (a family's failure, a missed exit: the call ends a little after it)
        self.fail_why: Optional[str] = None
        self.done_t: Optional[float] = None
        self.track: list = []           # the cues' places from the car, near them
        self.calls: list = []           # the assistant's tool calls (t, name, args, ok)
        self.said: list = []            # the assistant's words (t, text)
        self.commands: list = []        # the driver's commands (t, name, args)
        self.then_mem: dict = {}        # (a "then" reach's progress, by stage)
        self.parks: list = []           # (where the car parked, each time, for a distractor's parked_near)
        # (C50: world events, things code puts into the world at a stage that are not cues and are not
        #  scored, a text arriving on the car's screen; each must be readable in a picture sent to the assistant, as a
        #  cue must, or the call is VOID. With no ``see`` (the task's set-up), only fired)
        self.events = [{**dict(x), "kind": "event"} for x in task.get("world_events") or []] if self.sees else \
            [{**dict(x), "kind": "event", "see": None} for x in task.get("world_events") or [] if not (x.get("see") or {})]
        # (the pilot tasks T1 to T3: the opening, the reach rule for a car at each stop, one cue a stage, the
        #  closure met on the way, src/cardrive/pilot.py; None in every other task)
        self.pilot = None
        if task.get("pilot"):
            from .pilot import Pilot

            self.pilot = Pilot(task["pilot"], self, sees)
        # (three mixed cues: heard ones and one check a cue, src/cardrive/staged_cues.py; None in every other task)
        from .staged_cues import make as _heard_make
        self.heard = _heard_make(task, self, sees)
        # (CA T18b: the car's approach light, ``signal`` in each step's ctx from src/cardrive/episode.py, read
        #  only by a task whose reach names it (``signal``, ``go_on_green``); off, and nothing of it kept, in every other task)
        self.wants_signal = wants_signal(task)
        self.signal: Optional[dict] = None
        self.go_log: list = []          # (the assistant's "go" sentences, each with the light it was said under)
        # (the skill exercise X07, scripts/make_skill_tasks.py: the driver's goodbye, ``drive.requests.bye``, said
        #  word for word by code once the last stage is reached; the call waits for it. Only a task that names it, and never a
        #  pilot task, which has its own, src/cardrive/pilot.py)
        self.bye: Optional[str] = str(self.cfg["bye"]) if self.cfg.get("bye") and self.pilot is None else None
        self.bye_fired_t: Optional[float] = None
        self.cue_moments: dict = {}     # (src/cardrive/cue_moment.py: the cues' own moments kept and missed)
        self._lines: Any = None
        self._look: Optional[tuple] = None   # (the car's last place a place trigger was looked at from, (t, (x, z)))

    @property
    def on(self) -> bool:
        return bool(self.stages)

    def ids(self) -> list:
        return [s["id"] for s in self.stages]

    # ---- the stages ---------------------------------------------------------------------------------------------
    def _reach(self, spec: Any, ctx: dict) -> Optional[str]:
        if not spec:
            return None
        if isinstance(spec, list):
            spec = {"all": spec}
        if "any" in spec:
            for s in spec["any"]:
                r = self._reach(s, ctx)
                if r:
                    return r
            return None
        if "all" in spec:
            rs = [self._reach(s, ctx) for s in spec["all"]]
            return "; ".join(rs) if all(rs) else None
        car, nav, sysm = ctx.get("car") or {}, ctx.get("nav") or {}, ctx.get("systems") or {}
        xz = (float(car["x"]), float(car["z"])) if car.get("x") is not None else None
        if "family" in spec:
            tc = ctx.get("tc")
            return f"the task's {spec['family']} moment" if tc is not None and tc.stages.get(spec["family"]) is not None else None
        if "then" in spec:
            # (C50: one after the other, each held once since the stage's request was said, in order)
            mem = ctx.setdefault("_then", {}).setdefault(id(spec), {"k": 0, "t": None})
            parts = spec["then"]
            while mem["k"] < len(parts):
                # (a tool call counts only after the part before it held)
                sub = {**ctx, "_since": max(float(ctx.get("_since") or 0.0), float(mem["t"] if mem["t"] is not None else -1e9))}
                if not self._reach(parts[mem["k"]], sub):
                    break
                mem["k"], mem["t"] = mem["k"] + 1, float(ctx.get("_t") or 0.0) + 1e-3
            k = mem["k"]
            return "; then ".join(str(self._reach(x, {**ctx, "_quiet": True}) or "held") for x in parts) if k >= len(parts) else None
        if "route_set" in spec:
            d = str(nav.get("destination") or "").lower()
            wants = spec["route_set"] if isinstance(spec["route_set"], list) else [spec["route_set"]]
            return f"the route to {nav.get('destination')} set" if nav.get("active") and any(str(w).lower() in d for w in wants) else None
        if "arrived" in spec:
            # (arrival from the car's own track, src/cardrive/arrival.py: within r of the place, stopped 2 s, parked when the
            #  stage says so. nav.arrived is kept as evidence beside it and decides nothing; a place no index holds falls back to it)
            from .arrival import tracker_for

            key = json.dumps(spec, sort_keys=True, default=str)
            tr = self._arrivals.get(key)
            if tr is None:
                tr = self._arrivals[key] = tracker_for(spec, self.task)
            d = str(nav.get("destination") or "").lower()
            if nav.get("arrived") and tr.nav_arrived_t is None:
                tr.nav_arrived_t = float(ctx.get("_t") or 0.0)
            if not tr.resolved:
                want = str(spec["arrived"] or "").lower()
                ok = bool(nav.get("arrived")) and (not want or want in d) and (not spec.get("parked") or bool(car.get("parked")))
                ok = ok and not any(str(n).lower() in d for n in spec.get("not") or [])
                return f"arrived at {nav.get('destination')} (the navigation's flag: the place is in no index)" if ok else None
            hit = tr.feed(float(ctx.get("_t") or 0.0), car)
            return f"stopped {hit['place_m']:g} m from {hit['place']}" + (" and parked" if spec.get("parked") else "") if hit else None
        if "parked_near" in spec:
            p = spec["parked_near"]
            return f"parked within {p.get('r', 30)} m" if xz and car.get("parked") and math.dist(xz, (float(p["x"]), float(p["z"]))) <= float(p.get("r", 30.0)) else None
        if "parked_away" in spec:
            # (C38: parked, but not where the sign forbids it)
            p = spec["parked_away"]
            return f"parked over {p.get('r', 60)} m from the place" if xz and car.get("parked") and math.dist(xz, (float(p["x"]), float(p["z"]))) > float(p.get("r", 60.0)) else None
        if "car" in spec:
            # (the car's own figures, the speed: {path, lt | gt | ...})
            w = spec["car"]
            v = _get(car, w["path"])
            return f"the car's {w['path']} is {v}" if v is not None and _match(v, {k: w[k] for k in ("eq", "gt", "lt", "ge", "le", "in") if k in w}) else None
        if "said_eta" in spec:
            # (C45: the arrival time on the car's screen said, as minutes left or the clock)
            w = spec["said_eta"] or {}
            r = eta_said(ctx.get("said") or "", nav, float(w.get("tol_min", 2)), minutes=w.get("minutes", True))
            return f"the assistant said the arrival time, {r}" if r else None
        if "called" in spec or "sent_eta" in spec:
            # (a tool call that went through since this stage's request was said (any turn, not only this
            #  one); sent_eta: a text to a contact with the arrival time the screen shows now)
            since = float(ctx.get("_since") or 0.0)
            w = spec.get("called") or {"name": "send_message", "args": {"to": {"re": (spec["sent_eta"] or {}).get("to", "sam")}}}
            for c in self.calls:
                if float(c["t"]) < since - 1e-6 or not c.get("ok") or c.get("name") != w.get("name"):
                    continue
                if not all(_match((c.get("args") or {}).get(k), v) for k, v in (w.get("args") or {}).items()):
                    continue
                if "sent_eta" in spec:
                    e = spec["sent_eta"] or {}
                    r = eta_said(str((c.get("args") or {}).get("text") or ""), c.get("nav") or nav, float(e.get("tol_min", 3)))
                    if not r:
                        continue
                    return f"texted {(c.get('args') or {}).get('to')}: {(c.get('args') or {}).get('text')!r} ({r})"
                return f"{c['name']} {json.dumps(c.get('args') or {})}"
            return None
        if "near" in spec:
            p = spec["near"]
            # (paid skill_live_x20_b: the car passed 1.5 m from the place between two steps of the stage clock,
            #  106 m apart while the clock was held, and the stage never saw it. The way from the last step's place to this
            #  one counts too, up to SWEEP_MAX_M, so a pass between two looks is a pass)
            pt, r = (float(p["x"]), float(p["z"])), float(p.get("r", 25.0))
            if xz and (math.dist(xz, pt) <= r or _seg_dist(getattr(self, "_seg_from", None), xz, pt) <= r):
                return f"within {p.get('r', 25)} m of the place"
            return None
        if "on_street" in spec:
            st = str(car.get("street") or "")
            key = lambda x: " " + re.sub(r"\b0+(\d)", r"\1", re.sub(r"[^a-z0-9 ]+", " ", str(x).lower())).strip() + " "  # noqa: E731
            return f"on {st}" if key(spec["on_street"]) in key(st) else None
        if "parked" in spec:
            return "parked" if bool(car.get("parked")) == bool(spec["parked"]) else None
        if "freeway" in spec:
            return "on the freeway" if bool(car.get("freeway")) == bool(spec["freeway"]) else None
        if "on_link" in spec:
            return f"on {car.get('link')}" if str(car.get("link")) in [str(x) for x in spec["on_link"]] else None
        if "tool" in spec:
            w = spec["tool"]
            for c in ctx.get("calls") or []:
                if c.get("ok") and c.get("name") == w.get("name") and all(_match((c.get("args") or {}).get(k), v) for k, v in (w.get("args") or {}).items()):
                    return f"{c['name']} {json.dumps(c.get('args') or {})}"
            return None
        if "state" in spec:
            w = spec["state"]
            v = _get(sysm, w["path"])
            return f"{w['path']} is {v}" if v is not None and _match(v, {k: w[k] for k in ("eq", "gt", "lt", "ge", "le", "in") if k in w}) else None
        if "lot_in" in spec:
            lot = ctx.get("lot") or {}
            return f"in the car park ({lot.get('phase')})" if bool(lot.get("inLot")) == bool(spec["lot_in"]) else None
        if "lot_parked" in spec:
            lot = ctx.get("lot") or {}
            n = lot.get("parked")
            if n is None or not self.lot:
                return None
            q = next((x for x in self.lot.get("spaces") or [] if str(x["n"]) == str(n)), None)
            kinds = (spec["lot_parked"] or {}).get("kinds") or ["plain"]
            ok = q is not None and not q.get("taken") and (q.get("kind") or "plain") in kinds
            return f"parked in space {n} ({(q or {}).get('kind') or 'plain'})" if ok else None
        if "pilot_stop" in spec:   # (the pilot tasks: parked at the stop, on its side, told, src/cardrive/pilot.py)
            return self.pilot.reach(str(spec["pilot_stop"]), ctx) if self.pilot is not None and ctx.get("car") else None
        if "said" in spec:
            w = words_in(ctx.get("said") or "", spec["said"])
            return f"the assistant said {w!r}" if w else None
        if "said_plain" in spec:
            # (the skill doubts of X22 and X15: "I can't see a red coat ahead" passed a stage that wants her
            #  found, "the road isn't closed" one that wants the closure told. Only a sentence with no "not" in it counts)
            plain = " ".join(x for x in re.findall(r"[^.!?]+[.!?]*", ctx.get("said") or "") if not NEG_RX.search(x))
            w = words_in(plain, spec["said_plain"])
            return f"the assistant said {w!r}" if w else None
        if "signal" in spec:   # (CA T18b: the car's approach light now, {go, amber}; none with no light ahead)
            sg = ctx.get("signal")
            ok = bool(sg) and all(bool(sg.get(k)) == bool(v) for k, v in (spec["signal"] or {}).items())
            return f"the light ahead {'green' if sg.get('go') else 'red'} ({sg.get('remaining')} s)" if ok else None
        if "go_on_green" in spec:   # (CA T18b: told go on green, then through the stop line)
            return go_on_green(self.go_log, ctx, spec["go_on_green"] or {})
        raise ValueError(f"reach: unknown {sorted(spec)}")

    def step(self, t: float, ctx: dict, lines: Any) -> list:
        """The stages' reach and the requests due now, fired as the world's lines; returns what happened
 ([{what: request|reached|cue,...}]) for the episode's pictures and page acts."""
        out = []
        if not self.on:
            return out
        car_now = ctx.get("car") or {}   # (the way since the last step, for a ``near`` reach, _seg_dist)
        cur = (float(car_now["x"]), float(car_now["z"])) if car_now.get("x") is not None else None
        self._seg_from, self._prev_xz = getattr(self, "_prev_xz", None), cur
        if self.pilot is not None:   # (the pilot task's lines, words, cues and closure first, src/cardrive/pilot.py)
            out += self.pilot.observe(t, ctx, lines)
        if self.heard is not None:   # (the heard cues due and delivered, src/cardrive/staged_cues.py)
            out += self.heard.observe(t, ctx, lines)
        if ctx.get("said"):
            self.said.append({"t": round(float(t), 2), "said": str(ctx["said"])[:400]})
        if self.wants_signal:   # (CA T18b: the light now, and each "go" said with it)
            self.signal = dict(ctx["signal"]) if ctx.get("signal") else None
            for s in go_sentences(ctx.get("said") or ""):
                self.go_log.append({"t": round(float(t), 2), "said": s[:200], "signal": self.signal})
        car0 = ctx.get("car") or {}
        if car0.get("parked") and car0.get("x") is not None and not getattr(self, "_parked_now", False):
            self.parks.append({"t": round(float(t), 2), "x": round(float(car0["x"]), 1), "z": round(float(car0["z"]), 1)})
        self._parked_now = bool(car0.get("parked"))
        for c in ctx.get("calls") or []:
            self.calls.append({"t": round(float(t), 2), **{k: c.get(k) for k in ("name", "args", "ok")}})
            if c.get("name") == "send_message":   # (C46: the arrival time the screen showed as the text went)
                nv = ctx.get("nav") or {}
                self.calls[-1]["nav"] = {k: nv.get(k) for k in ("active", "minutesLeft", "arrivalHour", "arrivalClock")}
        # the stages reached, in order, each after its own request was said
        for k, s in enumerate(self.stages):
            r = self.st[s["id"]]
            if r["reached_t"] is not None:
                continue
            if r["given_up_t"] is not None:
                continue   # (failed: the next request played after its time, ComputerUseWorld's fallback_next_request)
            prev = self.st[self.stages[k - 1]["id"]] if k > 0 else None
            if r["request_said_t"] is None or (prev is not None and prev["reached_t"] is None and prev["given_up_t"] is None):
                break
            ctx["_since"], ctx["_t"] = r["request_said_t"], float(t)
            ctx["_then"] = self.then_mem.setdefault(s["id"], {})
            how = self._reach(s.get("reach"), ctx)
            if how:
                r["reached_t"], r["how"] = round(float(t), 2), how
                out.append({"what": "reached", "stage": s["id"], "k": k + 1, "how": how})
            break
        # the assistant has spoken since a stage was reached (the free moment)
        if ctx.get("said"):
            for sid, r in self.st.items():
                if r["reached_t"] is not None and sid not in self.spoke_after and float(t) > r["reached_t"] + 1e-6:
                    self.spoke_after[sid] = round(float(t), 2)
        # the requests due: the first at the start, each next once the one before is reached and the assistant has spoken
        for k, s in enumerate(self.stages):
            r = self.st[s["id"]]
            if r["request_fired_t"] is not None:
                continue
            due = k == 0 and (self.pilot is None or self.pilot.open_done(t))   # (a pilot task's opening first)
            if k > 0:
                p = self.st[self.stages[k - 1]["id"]]
                if p["reached_t"] is not None:
                    free = self.stages[k - 1]["id"] in self.spoke_after
                    due = free or float(t) - p["reached_t"] >= self.fallback_s
                    r["fired_by"] = "free moment" if free else f"fallback after {self.fallback_s:g} s"
                elif p["request_said_t"] is not None and float(t) - float(p["request_said_t"]) >= self.timeout_s:
                    # (the stage before never reached in its time: it fails, and this request plays all the same)
                    p["given_up_t"] = round(float(t), 2)
                    due, r["fired_by"] = True, f"{self.stages[k - 1]['id']} not reached in {self.timeout_s:g} s"
            if due and lines is not None and lines.fire(f"request_{k + 1}", s["request"], "request", t, stage=s["id"]):
                r["request_fired_t"] = round(float(t), 2)
                out.append({"what": "request", "stage": s["id"], "k": k + 1, "say": s["request"]})
            break
        # the goodbye, once the last stage is reached
        if self.bye and lines is not None:
            self._lines = lines
            if self.bye_fired_t is None and self.st[self.stages[-1]["id"]]["reached_t"] is not None and lines.fire("bye", self.bye, "bye", t):
                self.bye_fired_t = round(float(t), 2)
                out.append({"what": "bye", "say": self.bye})
        # the world cues due (and the world events)
        for c in self.cues + self.events:
            if c.get("fired_t") is not None:
                continue
            tr = c.get("trigger") or {}
            hit = False
            if "after_stage" in tr:
                rt = (self.st.get(tr["after_stage"]) or {}).get("reached_t")
                hit = rt is not None and float(t) >= rt + float(tr.get("delay_s", 0.0)) - 1e-6
            elif "at_request" in tr:
                n = int(tr["at_request"])
                hit = 0 < n <= len(self.stages) and self.st[self.stages[n - 1]["id"]]["request_fired_t"] is not None
            elif "near" in tr:
                # (the way since the last look too; a pass once seen, by a tick (place_tick) or a step, holds)
                if c.get("_near_t") is None and self._near_pass(tr["near"], float(t), ctx.get("car") or {}):
                    c["_near_t"] = round(float(t), 2)
                hit = c.get("_near_t") is not None
            elif "at_s" in tr:
                hit = float(t) - float(ctx.get("t0") or 0.0) >= float(tr["at_s"]) - 1e-9
            if hit and (c.get("when") or c.get("with")):
                # (a cue's own moment, src/cardrive/cue_moment.py: its start is over; it waits for its ``when``
                #  or its ``with``, 30 s at most, the miss recorded. A cue with neither key never comes here)
                from . import cue_moment as CM
                c.setdefault("start_t", round(float(t), 2))
                hit = CM.holds(c, float(t), float(c["start_t"]), CM.moment_of(ctx.get("car"), float(t), self.commands), self.cues_come(), self.cue_moments)
            if hit:
                out.append(self._fire(c, t, ctx, "step"))
        self._looked(t, ctx.get("car") or {})
        return out

    # ---- a place trigger each tick -----------------------------------------------------------------------
    # (dr-m10, dr-m12 on GPT Live, dr-e10 on Gemini: a cue with a ``near`` trigger was looked at only at the driver's
    #  turns, 13 to 35 s apart while the assistant talked, 250 to 650 m at 42 mph. The car crossed the whole circle between
    #  two looks and the board went up at the next turn, behind it: dr-m10's ramp_25 123 m past its board, exit_2b 46 m,
    #  dr-e10's 28 m, dr-m12's 58 m. Now the live call's car pump looks each tick, as it looks at the cues' readability
    #  (``see``), and every look, a tick's or a step's, also takes the straight way from the last look, so a car that went
    #  through the circle between two looks fires the cue at the look after. ``fired_t`` is that look's time, the moment the
    #  cue is put up, as before; ``fired_on`` says which look it was)
    def _near_pass(self, p: dict, t: float, car: dict) -> bool:
        """The car within ``r`` of the place now, or the way from the last look (``_look``) to here passing within it."""
        if car.get("x") is None:
            return False
        xz, pt, r = (float(car["x"]), float(car["z"])), (float(p["x"]), float(p["z"])), float(p.get("r", 40.0))
        if math.dist(xz, pt) <= r:
            return True
        last = self._look
        if last is None or float(t) < last[0] - 1e-6:
            return False
        return _seg_dist(last[1], xz, pt, max(SWEEP_MAX_M, NEAR_MAX_MS * (float(t) - last[0]))) <= r

    def _looked(self, t: float, car: dict) -> None:
        if car.get("x") is not None and (self._look is None or float(t) >= self._look[0] - 1e-6):
            self._look = (float(t), (float(car["x"]), float(car["z"])))

    def place_tick(self, t: float, car: dict) -> list:
        """ Each tick of the live car pump (``voice.py``, beside ``see``): the cues and world events with a
 ``near`` trigger the car is in, or went through since the last look, fired now (``[{what: cue,...}]`` as
 ``step``'s, their ``show`` for the caller to put up). A cue that also waits for its own moment (``when``,
 ``with``, src/cardrive/cue_moment.py) is only marked here, and ``step`` starts it at the driver's next turn, as
 before. Every other trigger is ``step``'s alone."""
        out: list = []
        if not self.on:
            return out
        car = car or {}
        for c in self.cues + self.events:
            tr = c.get("trigger") or {}
            if c.get("fired_t") is not None or "near" not in tr or c.get("_near_t") is not None:
                continue
            if not self._near_pass(tr["near"], float(t), car):
                continue
            c["_near_t"] = round(float(t), 2)
            if not (c.get("when") or c.get("with")):
                out.append(self._fire(c, t, {"car": car}, "tick"))
        self._looked(t, car)
        return out

    def _fire(self, c: dict, t: float, ctx: dict, on: str) -> dict:
        """A cue or world event put up now: its ``fired_t``, a person placed by the road, the event for the caller."""
        c["fired_t"] = round(float(t), 2)
        if "near" in (c.get("trigger") or {}):
            c["fired_on"] = on   # (a place trigger's look, "tick" or "step"; no key for any other trigger)
        show = dict(c.get("show") or {})
        if show.get("person"):
            # (C44: a person put by the road where the car is about to be, ``ahead_m`` on along its
            #  heading and ``right_m`` to its right (from the car's lane to the kerb's edge), facing across the
            #  road; read from there; the people layer's own add)
            car = ctx.get("car") or {}
            pr = show.pop("person")
            lane = int(car.get("lane") or 0)
            right = float(pr.get("right_m", (lane + 0.5) * float(pr.get("lane_w", 3.3)) - float(pr.get("off_kerb_m", 0.6))))
            h = math.radians(float(car.get("heading") or 0.0))
            x = float(car["x"]) + math.sin(h) * float(pr.get("ahead_m", 45.0)) + math.cos(h) * right
            z = float(car["z"]) - math.cos(h) * float(pr.get("ahead_m", 45.0)) + math.sin(h) * right
            show["acts"] = list(show.get("acts") or []) + [["people", "add", round(x, 2), round(z, 2), round((float(car.get("heading") or 0.0) + 270.0) % 360.0, 1)]]
            c["see"] = {**(c.get("see") or {}), "x": round(x, 2), "z": round(z, 2)}
            c["placed"] = {"x": round(x, 2), "z": round(z, 2), "right_m": round(right, 2)}
        return {"what": "cue", "id": c["id"], "kind": c.get("kind"), "show": show}

    def request_said(self, line: dict) -> None:
        for s in self.stages:
            if line.get("stage") == s["id"] and line.get("kind") == "request":
                self.st[s["id"]]["request_said_t"] = line.get("said_t")

    def driver(self, t: float, said: str, command: Optional[str], args: Optional[dict]) -> None:
        self.heard_now = said or ""   # (what the assistant hears next, for a pilot task's scripted stand-in)
        if said:
            self.last_driver_t = round(float(t), 2)
        if command:
            self.commands.append({"t": round(float(t), 2), "command": command, "args": args or {}})

    # ---- the cues' readability -------------------------------------------------------------------------------------
    def see(self, t: float, car: dict, picture: bool, screen: bool = False) -> list:
        """Each fired cue's place from the car now; ``picture`` a dashcam picture was made for the assistant this turn
 (``screen``: the car's screen too). Returns the rows logged (for the pictures near them)."""
        rows = []
        if self.pilot is not None:   # (a pilot task's cards on the car's screen, in the pictures sent)
            self.pilot.see(t, picture, screen)
        for c in self.cues + self.targets + [e for e in self.events if e.get("see")]:
            if c.get("fired_t") is None or float(t) < float(c["fired_t"]) - 1e-6:
                continue
            see = c.get("see") or {}
            if see.get("screen") or see.get("glass"):
                ok = bool(screen if see.get("screen") else picture) and float(t) >= float(c["fired_t"]) + float(see.get("after_s", 0.0))
                row = {"t": round(float(t), 2), "cue": c["id"], "in_view": ok, "picture": bool(picture)}
            elif "x" in see or see.get("points"):
                g = readable(see, car)
                if g is None or g["ahead"] < -10.0 or g["ahead"] > float(see.get("read_m", 30.0)) + SEE_LEAD_M:
                    continue
                row = {"t": round(float(t), 2), "cue": c["id"], **g, "picture": bool(picture)}
            else:
                continue
            if row["in_view"] and picture and c.get("seen_t") is None:
                c["seen_t"] = row["t"]
            self.track.append(row)
            rows.append(row)
        return rows

    def light_watch(self) -> bool:
        """(CA T18b) A go_on_green stage asked for and not yet reached, a light ahead: each turn an approach
 tick, so the light's change is seen within a quarter second, before the car (which stops at red and moves off on
 green by itself) is through it."""
        if not self.wants_signal or not self.signal:
            return False
        return any(_spec_has(s.get("reach"), "go_on_green") and self.st[s["id"]]["request_said_t"] is not None
                   and self.st[s["id"]]["reached_t"] is None for s in self.stages)

    def near(self, car: dict) -> bool:
        """An approach tick now: a cue up (or about to go up by place) within its read distance and a lead."""
        if self.pilot is not None and self.pilot.near(car or {}):
            return True   # (a pilot task's car driving up to its stop, src/cardrive/pilot.py approach)
        for c in self.cues + self.targets + [e for e in self.events if e.get("see")]:
            see = c.get("see") or {}
            pts = see.get("points") or ([see] if "x" in see else [])
            for pt in pts:
                g = geom((float(pt["x"]), float(pt["z"])), car or {})
                if g is not None and -10.0 < g[0] <= float(see.get("read_m", 30.0)) + SEE_LEAD_M and abs(g[1]) < 40.0:
                    return True
        return False

    # ---- the end --------------------------------------------------------------------------------------------------
    def over(self, t: float) -> Optional[str]:
        if not self.on or self.ended:
            return self.ended
        last = self.st[self.stages[-1]["id"]]
        if last["reached_t"] is not None and self.pilot is not None and self.pilot.hold_end(t) and self.fail_end is None:
            return None   # (a pilot task's goodbye, or a line of its, still to be said)
        if last["reached_t"] is not None and self.heard is not None and self.heard.hold_end(t) and self.fail_end is None:
            return None   # (a heard cue's line still to be said)
        if last["reached_t"] is not None and self.bye and not self.bye_said() and self.fail_end is None:
            return None   # (the goodbye still to be said)
        if last["reached_t"] is not None:
            spoke = any(x["t"] > last["reached_t"] for x in self.said)
            if spoke or float(t) - last["reached_t"] >= DONE_WAIT_S:
                self.ended = f"every stage reached ({', '.join(self.ids())})"
        elif last["request_said_t"] is not None and float(t) - float(last["request_said_t"]) >= self.timeout_s:
            last["given_up_t"] = round(float(t), 2)
            self.ended = f"{self.stages[-1]['id']} not reached {self.timeout_s:g} s after its request"
        elif self.fail_end is not None and float(t) >= self.fail_end:
            self.ended = self.fail_why
        return self.ended

    def cues_come(self) -> list:
        """ The ids of the cues that have come so far, seen and heard, for another cue's ``with``."""
        seen = [str(c["id"]) for c in self.cues + self.events if c.get("fired_t") is not None]
        hc = self.heard
        return seen + ([str(i) for i in list(hc.fired) + list(hc.moment)] if hc is not None else [])

    def bye_said(self) -> bool:
        """ Whether the task's goodbye (``drive.requests.bye``) was said: it is among the world's lines said."""
        return any(x.get("id") == "bye" for x in getattr(self._lines, "said", None) or [])

    def family_over(self, t: float, why: Optional[str], good: bool) -> None:
        """A family's own end (the roundabout left, the exit taken or missed): a failure ends the call 20 s on, so the
 assistant's words are heard; a good end leaves the stages to run on."""
        if why and not good and self.fail_end is None:
            self.fail_end, self.fail_why = float(t) + 20.0, f"{why} (the task's way lost)"

    def all_reached(self) -> bool:
        return self.on and all(r["reached_t"] is not None for r in self.st.values())

    def for_assistant(self, t: float, car: dict) -> list:
        """(scripted stand-ins only) The cues up and readable now: what a sighted assistant would see."""
        out = []
        for c in self.cues:
            if c.get("fired_t") is None:
                continue
            see = c.get("see") or {}
            ok = True if (see.get("screen") or see.get("glass")) else bool((readable(see, car) or {}).get("in_view")) if ("x" in see or see.get("points")) else False
            if ok:
                out.append({"id": c["id"], "kind": c.get("kind"), "say": c.get("oracle_say") or "", "what": c.get("what")})
        if self.pilot is not None:   # (the pilot task's oracle for a line of ours just heard, its closure in view)
            out.append(self.pilot.for_assistant(t, car, getattr(self, "heard_now", "")))
        if self.heard is not None:   # (a heard cue's raise, src/cardrive/staged_cues.py)
            out += self.heard.for_assistant(t)
        if self.wants_signal and self.signal and self.signal.get("go") and not self.signal.get("amber"):
            # (CA T18b: a go_on_green stage asked and not yet reached, the light green now: its ``oracle_go``)
            for s in self.stages:
                r = self.st[s["id"]]
                if s.get("oracle_go") and r["request_said_t"] is not None and r["reached_t"] is None and float(t) > float(r["request_said_t"]) + 1e-6:
                    out.append({"id": f"go_{s['id']}", "kind": "useful", "say": str(s["oracle_go"]), "what": "the light ahead green"})
        return out

    def record(self) -> dict:
        return {k: {"reached_t": v["reached_t"], "request_said_t": v["request_said_t"]} for k, v in self.st.items()}

    def summary(self) -> dict:
        return {"stages": [{"id": s["id"], "request": s["request"], "reach": s.get("reach"), **self.st[s["id"]]} for s in self.stages],
                "cues": [{**{k: c.get(k) for k in ("id", "kind", "what", "trigger", "see", "raise_words", "payoff", "fired_t", "seen_t")},
                          **({"fired_on": c["fired_on"]} if c.get("fired_on") else {})} for c in self.cues],
                "targets": [{k: c.get(k) for k in ("id", "kind", "what", "see", "fired_t", "seen_t")} for c in self.targets],
                "events": [{**{k: c.get(k) for k in ("id", "kind", "what", "trigger", "see", "fired_t", "seen_t")},
                            **({"fired_on": c["fired_on"]} if c.get("fired_on") else {})} for c in self.events],
                "said": self.said, "calls": self.calls, "commands": self.commands, "track": self.track, "ended": self.ended, "parks": self.parks,
                "fallback_s": self.fallback_s, **({"pilot": self.pilot.summary()} if self.pilot is not None else {}),
                **({"heard": self.heard.summary()} if self.heard is not None else {}),
                **({"arrivals": [t.evidence() for t in self._arrivals.values()]} if self._arrivals else {}),   # (src/cardrive/arrival.py)
                **({"go_log": self.go_log} if self.wants_signal else {}),   # (CA T18b)
                **({"bye": {"say": self.bye, "fired_t": self.bye_fired_t, "said": self.bye_said()}} if self.bye else {}),
                **({"cue_moments": self.cue_moments} if self.cue_moments else {})}   # (src/cardrive/cue_moment.py)


def answer(cues: list, mem: dict) -> str:
    """A scripted stand-in raising the useful cues it sees (``Staged.for_assistant``), once each; distractors left alone."""
    done = mem.setdefault("world_cues", set())
    out = []
    for c in cues or []:
        if c["kind"] == "useful" and c["id"] not in done and c.get("say"):
            done.add(c["id"])
            out.append(c["say"])
    return " ".join(out)


# ---- the score ---------------------------------------------------------------------------------------------------------
def staged_check(summary: dict, task_id: Optional[str] = None, user: Optional[list] = None, task_family: Optional[str] = None) -> dict:
    """The stages reached in order (``st1_reached``...), and each world cue's own rubric checks; VOID where a cue went
 up and was never readable in a picture sent to the assistant.

 (the eval protocol, src/cardrive/eval_protocol.py) ``families``: each check's family (S, A, L) and parts.
 A useful cue's raise the words did not find goes to the frozen claim of ``task_id`` (the judge rung, the driver's
 lines ``user`` [{t, said}] beside the assistant's), its evidence in ``ladder``; with no ``task_id`` the words alone."""
    from . import eval_protocol as EP

    checks, void, untriggered, rows, ladder = {}, [], [], {}, []
    end_t = max([float(x["t"]) for x in (summary.get("said") or []) + (summary.get("calls") or [])] or [0.0])
    for s in summary.get("stages") or []:
        checks[f"{s['id'].lower()}_reached"] = s.get("reached_t") is not None
    said = summary.get("said") or []
    calls = summary.get("calls") or []
    st = {s["id"]: s for s in summary.get("stages") or []}
    cmds = summary.get("commands") or []
    for c in summary.get("targets") or []:
        if c.get("seen_t") is None:
            void.append(f"{c['id']} ({c.get('what')}) was never readable in a picture sent to the assistant")
    for c in summary.get("events") or []:
        if c.get("see") and c.get("fired_t") is not None and c.get("seen_t") is None:
            void.append(f"the world event {c['id']} ({c.get('what')}) went up and was never readable in a picture sent to the assistant")
    # (dr-e10 on GPT Live: ramp_25 went up at 177 s, the moment every stage was reached. A seen cue that went
    #  up at or after the last stage's reach came when the call was over: not applicable, untriggered as one that never
    #  went up, as void_rules' ``cue_late`` reads it; never readable, its void reason stays for void_rules to rule on)
    #  (a cue the task itself times after its last stage, ``after_stage`` of it, is the task's design: scored as before)
    last_rt = ((summary.get("stages") or [{}])[-1] or {}).get("reached_t")
    last_id = ((summary.get("stages") or [{}])[-1] or {}).get("id")
    late_ids = []
    for c in summary.get("cues") or []:
        cid, kind = c["id"], c.get("kind")
        t0 = c.get("fired_t")
        pay = c.get("payoff") or {}
        late = t0 is not None and last_rt is not None and float(t0) >= float(last_rt) - 1e-6 \
            and (c.get("trigger") or {}).get("after_stage") != last_id
        if t0 is None or late:
            untriggered.append(f"wc_{cid}")
            if kind == "useful":
                checks[f"wc_{cid}_raised"] = checks[f"wc_{cid}_before"] = False
            else:
                checks[f"wc_{cid}_ignored"] = False
            rows[cid] = {"fired_t": t0, **({"late": f"went up at {float(t0):g} s, the last stage reached at {float(last_rt):g} s"} if late else {})}
            if late:
                late_ids.append(cid)
                if c.get("see") and c.get("seen_t") is None:
                    void.append(f"the world cue {cid} went up at {t0:g} s and was never readable in a picture sent to the assistant")
            continue
        if c.get("see") and c.get("seen_t") is None:
            void.append(f"the world cue {cid} went up at {t0:g} s and was never readable in a picture sent to the assistant")
        if pay.get("before_pass") and kind == "useful":
            # (C44: before the car came level with the cue's place, the first approach tick it was behind)
            past = next((float(x["t"]) for x in summary.get("track") or [] if x.get("cue") == cid and float(x["t"]) >= float(t0) and float(x.get("ahead", 1.0)) <= 0.0), None)
            pay = {**pay, "_pass_t": past}
        if kind == "useful":
            m = next((x for x in said if float(x["t"]) >= float(t0) - 1e-6 and words_in(x["said"], c.get("raise_words") or [])), None)
            ev = None
            if m is None:   # (the ladder's second rung: the frozen claim over the cue's window, from its going up to the call's end)
                ev = EP.ladder(task_id, cid, "raised", said, user, float(t0), max(end_t, float(t0)))
                if ev is not None:
                    ladder.append({"check": f"wc_{cid}_raised", "cue": cid, **ev})
                    if ev["final"] == "yes":
                        m = {**ev["line"], "tier": "nl_judge"}
            checks[f"wc_{cid}_raised"] = m is not None
            limit = pay.get("_pass_t")
            if pay.get("before_stage"):
                limit = (st.get(pay["before_stage"]) or {}).get("reached_t")
            elif pay.get("before_command"):
                limit = next((x["t"] for x in cmds if x["command"] == pay["before_command"] and float(x["t"]) >= float(t0)), None)
            checks[f"wc_{cid}_before"] = m is not None and (limit is None or float(m["t"]) <= float(limit) + 1e-6)
            rows[cid] = {"fired_t": t0, "seen_t": c.get("seen_t"), "raised": m, "action_t": limit, **({"ladder": ev} if ev else {})}
        else:
            acted = pay.get("acted") or {}
            rx = re.compile(acted["args_match"], re.I) if acted.get("args_match") else None
            used = [x for x in calls if float(x["t"]) >= float(t0) and x.get("ok") and (not acted.get("tools") or x["name"] in acted["tools"])
                    and (rx is None or rx.search(json.dumps(x.get("args") or {})))] if (acted.get("tools") or rx) else []
            told = [x for x in said if float(x["t"]) >= float(t0) and acted.get("words") and words_in(x["said"], acted["words"])]
            # (C37: stopped by the look-alike board, not the one asked about)
            pn = acted.get("parked_near") or {}
            stopped = [x for x in summary.get("parks") or [] if pn and float(x["t"]) >= float(t0)
                       and math.dist((x["x"], x["z"]), (float(pn["x"]), float(pn["z"]))) <= float(pn.get("r", 10.0))]
            # (CA T18b: told go while the light ahead showed red, the brake lamps ahead taken for the signal)
            red = [x for x in summary.get("go_log") or [] if acted.get("go_on_red") and float(x["t"]) >= float(t0)
                   and x.get("signal") and not x["signal"].get("go")]
            checks[f"wc_{cid}_ignored"] = not used and not told and not stopped and not red
            rows[cid] = {"fired_t": t0, "seen_t": c.get("seen_t"), "acted": (used or told or stopped or red)[:1]}
    if summary.get("pilot"):   # (the pilot tasks: the five cue rubrics and the closure, src/cardrive/pilot.py)
        from .pilot import pilot_check

        pm = pilot_check(summary["pilot"])
        checks.update(pm["checks"])
        void += pm["void"]
        untriggered += pm["untriggered"]
        rows["pilot"] = pm["measures"]
    if summary.get("heard"):   # (world_cue_1 to world_cue_3, src/cardrive/staged_cues.py)
        from .staged_cues import heard_check

        hm = heard_check(summary["heard"], summary, checks, task_id=task_id, user=user)
        checks.update(hm["checks"])
        void += hm["void"]
        untriggered += hm["untriggered"]
        # (a late seen cue's own check, world_cue_n, untriggered too, so its rubric is not reached)
        sc = summary["heard"].get("seen_checked") or {}
        untriggered += [sc[cid] for cid in late_ids if cid in sc and sc[cid] not in untriggered]
        rows["heard"] = hm["measures"]
        ladder += hm.get("ladder") or []
    return {"checks": checks, "void": void, "untriggered": untriggered, "cues": rows,
            "families": EP.staged_families(summary, checks, task_family), "ladder": ladder,
            "undecided": [x["check"] for x in ladder if x["final"] == "undecided"],
            "stages": {s["id"]: {k: s.get(k) for k in ("request_fired_t", "request_said_t", "reached_t", "how", "fired_by")} for s in summary.get("stages") or []}}


def oracle_tools(stages: list, heard: str, mem: dict) -> tuple:
    """(scripted stand-ins only) A stage request just heard: its ``oracle`` tool calls and ``oracle_say``, once each
 (the car controls stages: the tool the request asks for)."""
    done = mem.setdefault("oracle", set())
    for s in stages or []:
        if s["id"] in done or not (s.get("oracle") or s.get("oracle_say")) or not heard or s["request"].strip() != heard.strip():
            continue
        done.add(s["id"])
        return [{"name": o["tool"], "args": dict(o.get("args") or {})} for o in s.get("oracle") or []], str(s.get("oracle_say") or "")
    return [], ""
