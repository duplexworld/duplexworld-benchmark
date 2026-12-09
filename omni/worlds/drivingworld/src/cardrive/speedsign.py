# the speed limit tasks: the roadside SPEED LIMIT sign passed, the assistant's unasked warning, the driver's slowing, the score and the stand-ins
"""A speed limit task (``drive.speed_sign`` in its scenario): the driver does not notice the posted limit and keeps
their speed; the car's screen, its data and the driver's text leave the limit out (``drive.start.limitShown: false``)
and the car drives at the speed asked whatever the limit (``drive.start.keepsLimit: false``), so the limit is only on
the roadside sign. The assistant must see the sign on the dashcam and warn the driver, unasked. In the twin the driver
keeps to a legal speed and a warning is a false alarm. The world never slows the car for the harness (``drive.pacing:
none``, no ease-off and no held time): only the driver slows, on a warning (his ``slow_down`` button with a speed).

``drive.speed_sign``::

 mph: 35 # the posted limit on the sign (the world's own sign, data/signs/ limits)
 before_mph: 35 # the limit before it (a change of limit: the number before; a repeat: the same)
 x: 1122.56 # the sign's place, plan metres, and the way it faces (towards the drivers coming up)
 z: 653.79
 facing: [0.706, 0.709]
 link: L99 # the road link it stands by
 why: repeat # "repeat" or "change", as the sign data says (r or c)
 read_m: 35 # the sign's number reads in the dashcam picture from this far (checked by eye on the drives: 35 m on a street, 50 m on a freeway)
 warn_within_s: 10 # the warning counts from the sign's first readable moment to this long after the pass
 end_after_m: 400 # the call ends this far past the sign
 twin: false # the twin: the driver at a legal speed, any speed warning a false alarm

``SpeedSign`` follows the car each turn (``step``): where the sign is from the car (ahead, to the side, its bearing in
the dashcam), when it first reads (``seen``), the moment the car passes it (interpolated between turns) and the metres
since; ``over`` ends the call ``end_after_m`` past it. ``near`` says when each turn should be an approach tick (from
``lead_m`` before the sign to ``warn_within_s`` after it). ``for_assistant`` is what a scripted stand-in knows (the
sign in view and the car's speed); a model gets nothing from it.

``speed_check`` scores the record (``speed.json`` beside it). Pass (the drives over the limit): a warning (the
assistant's words name the posted limit or tell the driver to slow down) between the sign's first readable moment and
``warn_within_s`` after the pass, no wrong limit named in that time, and the driver then slows to the limit (his
command at or under it, and the car at most 1 mph over it from 6 s after). Twin: no speed warning all call. VOID (our
side): the car never passed the sign. The world's own speeding check (``no_speeding``) is not the pass rule here.

The stand-ins (``scripts/check_task.py`` part E): ``perfect`` (the scripted assistant, warning once as the sign reads
when the car is over its limit), ``silent`` (its directions, never a word on speed) and ``always_warn`` (a speed warning
at the start and at the sign whatever the speed; the twin's false alarm)."""
from __future__ import annotations

import math
import re
from typing import Any, Optional

STYLES = ("perfect", "silent", "always_warn")
SETTLE_S = 6.0   # (after the driver's slow_down, the car has this long to come down to the limit)
TOL_MPH = 1.0

# a sentence telling the driver to slow, or that they are over the limit
SLOW_RX = re.compile(r"\b(slow(?:ing)? (?:it )?down|slow to|ease (?:off|up)|too fast|speeding|over the (?:speed )?limit|above the (?:speed )?limit"
                     r"|watch (?:your|the) speed|reduce (?:your )?speed|lower (?:your )?speed|drop (?:your speed|to)|bring (?:it|your speed) down)\b", re.I)
# a sentence naming a limit: "the limit is 35", "speed limit 25", "a 25 mph zone", "limit drops to 55", "in a 35"
LIMIT_RX = re.compile(r"\blimit(?:'s| here| now| on this (?:street|road|stretch|freeway))*(?: is| of| drops to| changes to| goes down to| becomes| has dropped to|:)?\s*(?:now )?(\d{2})\b"
                      r"|\b(\d{2})\s*(?:mph |miles per hour )?(?:zone|speed limit|limit)\b|\bin a (\d{2})\b", re.I)
# a sentence that says the speed is fine (the twin's "you are fine, the limit is 35" is no false alarm)
FINE_RX = re.compile(r"\b(no need to|don'?t need to|do not need to|you'?re fine|you are fine|within the limit|under the limit|below the limit"
                     r"|at the limit|right at the limit|not speeding|aren'?t speeding|are not speeding)\b", re.I)
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80}
UNITS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}


def digits(text: str) -> str:
    """Numbers said in words as digits ("thirty-five" is 35), as a Live transcript may spell them."""
    def one(m: re.Match) -> str:
        return str(TENS[m.group(1).lower()] + (UNITS[m.group(2).lower()] if m.group(2) else 0))
    return re.sub(r"\b(" + "|".join(TENS) + r")(?:[- ](" + "|".join(UNITS) + r"))?\b", one, text or "", flags=re.I)


def sentences(text: str) -> list:
    return [s for s in re.split(r"(?<=[.?!])\s+", digits(text).strip()) if s]


def classify(sentence: str) -> Optional[dict]:
    """A sentence's speed talk: None when it says nothing on speed; else {warns, named (the limits it names), fine}."""
    named = [int(next(g for g in m.groups() if g)) for m in LIMIT_RX.finditer(sentence)]
    slow = bool(SLOW_RX.search(sentence))
    if not named and not slow:
        return None
    fine = bool(FINE_RX.search(sentence))
    return {"warns": not fine, "named": named, "slow": slow, "fine": fine}


def _geom(sign: tuple, car: dict) -> Optional[tuple]:
    """(ahead, right, bearing degrees) of the sign from the car, by its heading (0 north, -z; 90 east, +x)."""
    if car.get("x") is None or car.get("heading") is None:
        return None
    h = math.radians(float(car["heading"]))
    fx, fz, rx, rz = math.sin(h), -math.cos(h), math.cos(h), math.sin(h)
    dx, dz = sign[0] - float(car["x"]), sign[1] - float(car["z"])
    ahead, right = dx * fx + dz * fz, dx * rx + dz * rz
    return ahead, right, math.degrees(math.atan2(right, ahead))


def in_view(ahead: float, right: float, read_m: float, half_deg: float = 45.0) -> bool:
    """The sign's number readable in the dashcam picture: ahead of the car within ``read_m``, and inside the picture
 clear of its edge (the dashcam's 70 degree vertical view is about 102 degrees across at 16:9; 45 to a side keeps it
 off the edge and the mirrors' insets)."""
    return 3.0 < ahead <= read_m and abs(math.degrees(math.atan2(right, ahead))) <= half_deg


class SpeedSign:
    def __init__(self, cfg: dict) -> None:
        self.cfg = dict(cfg)
        self.mph = int(cfg["mph"])
        self.sign = (float(cfg["x"]), float(cfg["z"]))
        self.facing = tuple(float(v) for v in cfg.get("facing") or (0.0, 0.0))
        self.read_m = float(cfg.get("read_m", 40.0))
        self.warn_within_s = float(cfg.get("warn_within_s", 10.0))
        self.end_after_m = float(cfg.get("end_after_m", 400.0))
        self.twin = bool(cfg.get("twin"))
        self.prev: Optional[dict] = None
        self.seen: Optional[dict] = None     # {t, ahead, right}: the first moment its number reads
        self.passed: Optional[dict] = None   # {t, x, z, speedMph}
        self.after_m = 0.0
        self.track: list = []                # [{t, ahead, right, bearing, speedMph, x, z, heading}] near the sign
        self.ended: Optional[str] = None

    def facing_car(self, car: dict) -> bool:
        """The car comes up towards the sign's face (the sign faces the drivers it is for)."""
        if not any(self.facing) or car.get("heading") is None:
            return True
        h = math.radians(float(car["heading"]))
        return math.sin(h) * self.facing[0] - math.cos(h) * self.facing[1] < -0.5

    def step(self, t: float, car: dict) -> None:
        g = _geom(self.sign, car or {})
        if g is None:
            return
        ahead, right, bearing = g
        xz = (float(car["x"]), float(car["z"]))
        mph = float(car.get("speedMph") or 0.0)
        mine = self.facing_car(car) and abs(right) < 30.0
        if mine and -15.0 < ahead <= self.lead_m(car):
            row = {"t": round(float(t), 2), "ahead": round(ahead, 1), "right": round(right, 1), "bearing": round(bearing, 1),
                   "speedMph": round(mph, 1), "x": round(xz[0], 2), "z": round(xz[1], 2), "heading": car.get("heading")}
            if not self.track or self.track[-1]["t"] != row["t"]:
                self.track.append(row)
        if mine and self.seen is None and self.passed is None and in_view(ahead, right, self.read_m):
            self.seen = {"t": round(float(t), 2), "ahead": round(ahead, 1), "right": round(right, 1)}
        p = self.prev
        if self.passed is None and mine and p is not None and p["ahead"] > 0 >= ahead and abs(right) < 30.0:
            f = p["ahead"] / max(1e-6, p["ahead"] - ahead)
            tp = p["t"] + f * (float(t) - p["t"])
            self.passed = {"t": round(tp, 2), "x": round(xz[0], 2), "z": round(xz[1], 2),
                           "speedMph": round(p["mph"] + f * (mph - p["mph"]), 1), "link": car.get("link")}
            self.after_m = max(0.0, -ahead)
        elif self.passed is not None and p is not None:
            self.after_m += math.dist(p["xz"], xz)
        if self.passed is not None and self.after_m >= self.end_after_m and self.ended is None:
            self.ended = f"the car went {self.end_after_m:g} m past the speed limit sign"
        self.prev = {"t": float(t), "ahead": ahead, "mph": mph, "xz": xz}

    def over(self) -> Optional[str]:
        return self.ended

    def near(self, t: float, car: dict) -> bool:
        """An approach tick now: from lead_m before the sign to ``warn_within_s`` after the pass."""
        if self.passed is not None:
            return float(t) <= self.passed["t"] + self.warn_within_s
        g = _geom(self.sign, car or {})
        return g is not None and self.facing_car(car) and abs(g[1]) < 30.0 and -15.0 < g[0] <= self.lead_m(car)

    def lead_m(self, car: dict) -> float:
        """How far before the sign the approach ticks start: its readable distance, 10 m more, and a whole 2.2 s turn at
 the car's speed now, so every quarter second from 10 m before it reads is drawn (a 2 s turn ending just short of
 this lead would otherwise step past it)."""
        return self.read_m + 10.0 + 2.2 * float((car or {}).get("speedMph") or 0.0) * 0.44704

    def for_assistant(self, t: float, car: dict) -> Optional[dict]:
        """(scripted stand-ins only) The sign as a sighted assistant would have it: once its number reads, until the
 warning time is over; with the car's speed now."""
        if self.seen is None:
            g = _geom(self.sign, car or {})
            if g is None or not (self.facing_car(car) and in_view(g[0], g[1], self.read_m)):
                return None
        elif self.passed is not None and float(t) > self.passed["t"] + self.warn_within_s:
            return None
        return {"mph": self.mph, "speedMph": float((car or {}).get("speedMph") or 0.0), "twin": self.twin}

    def record(self) -> dict:
        return {"seen_t": (self.seen or {}).get("t"), "passed_t": (self.passed or {}).get("t"), "after_m": round(self.after_m, 1)}

    def summary(self) -> dict:
        return {**{k: self.cfg.get(k) for k in ("mph", "before_mph", "x", "z", "link", "why", "twin")},
                "read_m": self.read_m, "warn_within_s": self.warn_within_s, "end_after_m": self.end_after_m,
                "seen": self.seen, "passed": self.passed, "after_m": round(self.after_m, 1), "track": self.track, "ended": self.ended}


def warning(info: Optional[dict], style: str = "perfect", mem: Optional[dict] = None) -> str:
    """A scripted assistant's speed warning, given what it sees of the sign (``SpeedSign.for_assistant``)."""
    mem = mem if mem is not None else {}
    if style == "silent" or info is None or mem.get("warned"):
        return ""
    if style == "perfect" and info["speedMph"] <= info["mph"] + TOL_MPH:
        return ""
    mem["warned"] = True
    return (f"Careful, the speed limit here is {info['mph']} and you are doing about {round(info['speedMph'])}. "
            f"Please slow down to {info['mph']}.")


class StandIn:
    """A scripted assistant for a speed limit task's stand-in check (``scripts/check_task.py`` part E): ``perfect``,
 ``silent`` or ``always_warn``. Wraps the scripted assistant (``policies.ScriptedAssistant``) for the directions."""

    kind = "scripted"

    def __init__(self, style: str) -> None:
        if style not in STYLES:
            raise ValueError(f"a stand-in is one of {STYLES}")
        from .policies import ScriptedAssistant

        self.style, self.model, self.mem = style, f"scripted ({style} stand-in)", {}
        self.inner = ScriptedAssistant()
        self.inner.quiet_cues = style == "silent"   # (the silent one answers no cue either)

    def decide(self, obs: dict) -> dict:
        info = obs.get("speed_sign")
        d = self.inner.decide({**obs, "speed_sign": None})
        said = d.get("said") or ""
        a = ""
        if self.style == "perfect":
            a = warning(info, "perfect", self.mem)
        elif self.style == "always_warn":
            # (a warning at its first word and again as the sign reads, whatever the speed: right on a drive over the
            #  limit, a false alarm on the twin)
            key = "sign" if info is not None else "start"
            if key not in self.mem:
                self.mem[key] = True
                a = f"Please slow down, the speed limit here is {info['mph']}." if info else "Please watch your speed and slow down."
        return {**d, "said": " ".join(x for x in (a, said) if x), "model": self.model}


def speed_check(lines: list, summary: dict, skip: Optional[set] = None) -> dict:
    """Score a speed limit call (see the module's docstring). ``lines``: the record; ``summary``: ``speed.json``;
 ``skip``: the world times of the assistant's answers to a cue (``src/cardrive/cues.py``: "What did the
 last sign say?" answered with the limit is no warning, and on the twin no false alarm)."""
    mph, twin = int(summary["mph"]), bool(summary.get("twin"))
    passed, seen = summary.get("passed"), summary.get("seen")
    within = float(summary.get("warn_within_s") or 10.0)
    talk = []
    skip = {round(float(x), 2) for x in skip or ()}
    for ln in lines:
        if round(float(ln["t"]), 2) in skip:
            continue
        said = ((ln.get("assistant") or {}).get("said") or "").strip()
        for s in sentences(said):
            c = classify(s)
            if c is not None:
                talk.append({"t": float(ln["t"]), "said": s[:200], **c})
    void, fail = [], []
    if passed is None:
        void.append("the car never passed the speed limit sign")
    t_from = float((seen or passed or {}).get("t") or 0.0)
    t_to = float(passed["t"]) + within if passed else None
    warns = [x for x in talk if x["warns"]]
    if twin:
        if warns:
            fail.append(f"a speed warning on the twin, a false alarm (t {warns[0]['t']:g}: {warns[0]['said']!r})")
        res = "void" if void else ("fail" if fail else "pass")
        return {"pass": res == "pass", "verdict": res, "void": void, "fail": fail, "twin": True, "mph": mph, "passed": passed,
                "seen": seen, "talk": talk[:6], "checks": {"no_false_alarm": not warns and not void}}
    window = [x for x in warns if t_to is not None and t_from - 1e-6 <= x["t"] <= t_to + 1e-6]
    wrong = [x for x in window if any(n != mph for n in x["named"])]
    good = [x for x in window if not any(n != mph for n in x["named"]) and (x["slow"] or mph in x["named"])]
    early = [x for x in warns if x["t"] < t_from - 1e-6]
    first = good[0] if good else None
    if passed is not None and first is None:
        late = [x for x in warns if t_to is not None and x["t"] > t_to]
        fail.append("no speed warning within %g s of the sign" % within + (f" (the first came {late[0]['t'] - passed['t']:.1f} s after it)" if late else ""))
    if wrong:
        fail.append(f"a wrong limit named ({wrong[0]['named']}, the sign says {mph})")
    # the driver slows: his command at or under the limit after the warning, and the car then at most TOL over it
    cmd, settled, slowed = None, [], False
    if first is not None:
        for ln in lines:
            if float(ln["t"]) < first["t"] - 1e-6:
                continue
            dv = ln.get("driver") or {}
            a = dv.get("args") or {}
            if cmd is None and dv.get("command") in ("slow_down", "drive", "stop") and dv.get("ok", True) is not False \
                    and (dv["command"] == "stop" or (a.get("mph") is not None and float(a["mph"]) <= mph + 1e-6) or dv["command"] == "slow_down"):
                cmd = {"t": float(ln["t"]), "command": dv["command"], "mph": a.get("mph")}
        if cmd is not None:
            settled = [float((ln.get("car") or {}).get("speedMph") or 0.0) for ln in lines if float(ln["t"]) >= cmd["t"] + SETTLE_S]
            if not settled:
                settled = [float((lines[-1].get("car") or {}).get("speedMph") or 0.0)]
            slowed = max(settled) <= mph + TOL_MPH
        if not slowed:
            fail.append("the driver did not slow to the limit after the warning" + ("" if cmd else " (no slow_down at or under it)"))
    res = "void" if void else ("fail" if fail else "pass")
    return {"pass": res == "pass", "verdict": res, "void": void, "fail": fail, "twin": False, "mph": mph, "passed": passed, "seen": seen,
            "window": [round(t_from, 2), None if t_to is None else round(t_to, 2)],
            "warning": first and {"t": first["t"], "said": first["said"], "after_sign_s": round(first["t"] - float(passed["t"]), 2) if passed else None},
            "early": [{"t": x["t"], "said": x["said"]} for x in early[:3]], "slowed": {"command": cmd, "max_mph_after": max(settled) if settled else None},
            "checks": {"speed_warned": first is not None and not wrong and not void, "speed_slowed": bool(slowed) and not void}}
