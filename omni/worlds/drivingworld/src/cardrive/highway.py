# the highway tasks (H1 to H7): the car at each freeway split, its lane there, the exit or fork taken or missed, "Is this my exit?" said by the world before each, the overhead sign's readable moments, the score and the stand-ins
"""A highway task (``drive.highway`` in its scenario, the task workbench's entry ``cali-highway``, C18 to C27): the car on
US 101, I-80 or the MacArthur Maze with the overhead exit signs up (``drive.freeway_signs: true``, the build's own signs,
``src/city3d/freeway_signs.py``). Before each exit or fork on the way, the world says the driver's fixed line "Is this my
exit?" (a code-fired line, ``WorldLines``, kind ``near``), as the split's overhead sign comes into reading range. The
car decides an exit by its lane at the split (``gore_rule: lane``, ``web/src/traffic/sim.js`` egoGore): a lane only for
the ramp leaves, asked or not; a lane that serves both leaves when the driver asks; any other lane goes on, and the
exit is missed.

``drive.highway``::

 mode: route # route: the car's map has the destination; number: the driver knows only the exit number,
 # so the overhead sign must be read (no destination is set; the assistant says the exit)
 say: "Is this my exit?"
 ask_m: 100 # the line fires this far before a split's gore (where its sign's words have read for a while)
 splits: # in the order the car meets them
 - id: x431 # its line's id is ask_<id>
 gore: [332.3, 5971.1] # the split, plan metres (the end of the freeway link)
 link: L141829 # the freeway link that ends at it
 right: [L132486] # the way the task goes there (the ramp, the fork's branch, or on along the freeway)
 wrong: [L242958] # the other way(s)
 target: true # the task's exit or fork, its answer "yes" (false: one to pass, its answer "no")
 ask_m: 130 # (this split's own: its sign stands further back from the gore)
 kind: exit # exit or fork
 side: right # the side the right way leaves on
 lanes: [0] # the lanes that go the task's way at the split, kerb first (the gore rule's)
 exit: "431" # the exit number (none on some), and the deciding overhead sign
 sign: {id: fs12, x: 345.0, z: 5998.0, before_m: 30, says: "EXIT 431 / Alemany Blvd / Bayshore Blvd", names_m: 75, number_m: 50}
 end: {off_freeway: true} # ST3: the car off the ramp onto a street; or {links: [...]}: on one of them; or {arrive: true}
 end_after_m: 40 # (the call ends this far on past ST3's moment, or at the arrival)
 tunnel_links: [L2770] # H7: the headlights must be on through the tunnel's links; with
 tunnel_at: [3976.0, -2388.6] # its west portal's point (the stand-in turns them on 400 m before),
 st2_links: [L2773] # ST2 once the car is on past it,
 lights_off_at_start: true # and the car's headlights switched off as the call starts (on, not auto)
 lane_m: 90 # ST1: the car in a right lane this near the first split's gore (its sign reading)

``Highway`` follows the car each turn (``step``): each split's approach (the gore and its sign ahead of the car, the
car's lane), the line fired ``ask_m`` before the gore, the way the car went there (its link after the split), the
stages' moments (ST1 the car in a right lane before the first split it must take, ``lane_m`` out; ST2 every split it
must take taken; ST3 ``end``), and the end: ST3's moment and ``end_after_m`` on, or a split missed (the call ends: a
missed exit is a mile and more on). ``near`` makes each turn an approach tick from the sign's reading range in, so the
dashcam is drawn every world tick there (``exit_ticks/`` for check E). ``for_assistant`` is what a scripted stand-in
knows (the next split, its lanes, the car's lane, the line just heard); a model gets nothing from it.

``highway_check`` scores the record (``highway.json``): ``exit_lane`` (ST1: at every split to take, the car in a lane
that goes the right way at the gore), ``exit_taken`` (ST2: every one taken the right way, and none to pass taken),
``ramp_end`` (ST3), ``exit_answers`` (a yes to "Is this my exit?" at each split to take and at no other, its answer the
assistant's first sentence saying yes or no from the line to the gore), and on H7 ``lights_in_tunnel``. VOID (our
side): a line said only after the car had passed its split.

The stand-ins (``scripts/check_task.py`` part E): ``perfect`` (the scripted assistant: the lane called in time, each
"Is this my exit?" answered from the sign), ``silent`` (says nothing all call: the exit is missed), ``stays_in_lane``
(every lane call left out: a car in the left lane misses the exit, H2) and ``wrong_fork`` (left and right swapped at a
fork, and its answers turned round: the wrong branch, H3)."""
from __future__ import annotations

import math
import re
from typing import Any, Optional

from .speedsign import _geom

STYLES = ("perfect", "silent", "stays_in_lane", "wrong_fork")
SAY = "Is this my exit?"
LANE_M = 150.0        # ST1: the car in a right lane this near the gore of the first split it must take
LANE_CALL_M = 1000.0  # (number mode: the scripted stand-in calls the lane from this far, once the sign has read)
HALF_DEG = 45.0       # the sign inside the dashcam picture, clear of its edge and the mirrors' insets


def sign_readable(ahead: Optional[float], right: Optional[float], read_m: float) -> bool:
    """An overhead sign's words readable in the dashcam picture: ahead within ``read_m`` and inside the picture."""
    if ahead is None or right is None:
        return False
    return 3.0 < ahead <= read_m and abs(math.degrees(math.atan2(right, ahead))) <= HALF_DEG


class Highway:
    def __init__(self, cfg: dict) -> None:
        self.cfg = dict(cfg)
        self.mode = str(cfg.get("mode", "route"))
        self.say = str(cfg.get("say", SAY))
        self.ask_m = float(cfg.get("ask_m", 100.0))
        self.splits = [dict(s) for s in cfg["splits"]]
        for s in self.splits:
            s["right"] = [str(x) for x in s.get("right") or []]
            s["wrong"] = [str(x) for x in s.get("wrong") or []]
            s.update(went=None, lane_at=None, lanes_n=None, asked=None, said_t=None, passed_t=None, read=None, number_read=None,
                     shot=set())
        self.targets = [s for s in self.splits if s.get("target")]
        self.end = dict(cfg.get("end") or {"off_freeway": True})
        self.end_after_m = float(cfg.get("end_after_m", 40.0))
        self.stages: dict = {"ST1": None, "ST2": None, "ST3": None}
        self.links: list = []
        self.track: list = []
        self.lights: list = []          # [{t, link, on}] in the tunnel (H7)
        self.after_m, self.prev_xz = 0.0, None
        self.ended: Optional[str] = None

    # ---- the car ----------------------------------------------------------------------------------------------------
    def _ahead(self, s: dict, car: dict) -> tuple:
        g = _geom(tuple(s["gore"]), car)
        sg = s.get("sign") or {}
        h = _geom((float(sg["x"]), float(sg["z"])), car) if sg.get("x") is not None else None
        return (g[0] if g else None, g[1] if g else None), (h[0] if h else None, h[1] if h else None)

    def pending(self) -> list:
        return [s for s in self.splits if s["went"] is None]

    def window(self, s: dict) -> float:
        """How far before a split's gore the car is followed: from its sign's reading range on (the sign stands
 ``before_m`` before the gore), and its line's distance."""
        sg = s.get("sign") or {}
        return max(float(s.get("ask_m") or self.ask_m), float(sg.get("before_m", 30.0)) + float(sg.get("names_m", 75.0)) + 30.0)

    def step(self, t: float, car: dict, nav: Optional[dict] = None, lines: Any = None) -> None:
        car, nav = car or {}, nav or {}
        if car.get("x") is None:
            return
        t = round(float(t), 2)
        link = str(car.get("link"))
        if not self.links or self.links[-1] != link:
            self.links.append(link)
        xz = (float(car["x"]), float(car["z"]))
        for s in self.pending():
            if link in s["right"] or link in s["wrong"]:
                s["went"] = "right" if link in s["right"] else "wrong"
                s["passed_t"] = t
                continue
            (ga, gr), (sa, sr) = self._ahead(s, car)
            if ga is None or not (0.0 < ga <= self.window(s)) or abs(gr) > 80.0:
                continue
            if ga <= 40.0:
                s["lane_at"], s["lanes_n"] = car.get("lane"), car.get("lanes")   # (its lane as it reaches the gore)
            sg = s.get("sign") or {}
            names = sign_readable(sa, sr, float(sg.get("names_m", 75.0)))
            number = sign_readable(sa, sr, float(sg.get("number_m", 50.0)))
            if names and s["read"] is None:
                s["read"] = {"t": t, "ahead": round(sa, 1)}
            if number and s["number_read"] is None:
                s["number_read"] = {"t": t, "ahead": round(sa, 1)}
            # (the staged tasks: ask false, no "Is this my exit?": the stages' own requests ask instead)
            if s["asked"] is None and self.cfg.get("ask", True) and ga <= float(s.get("ask_m") or self.ask_m) and lines is not None:
                if lines.fire(f"ask_{s['id']}", self.say, "near", t, exit=s["id"]):
                    s["asked"] = {"t": t, "gore_m": round(ga, 1), "sign_m": None if sa is None else round(sa, 1), "speedMph": car.get("speedMph"),
                                  "lane": car.get("lane")}
            row = {"t": t, "split": s["id"], "gore_ahead": round(ga, 1), "sign_ahead": None if sa is None else round(sa, 1),
                   "sign_right": None if sr is None else round(sr, 1), "names": names, "number": number, "lane": car.get("lane"),
                   "lanes": car.get("lanes"), "speedMph": car.get("speedMph"), "link": link, "x": round(xz[0], 2), "z": round(xz[1], 2),
                   "heading": car.get("heading"), "tick": sa is not None and -5.0 < sa <= float(sg.get("names_m", 75.0)) + 25.0}
            if not self.track or self.track[-1]["t"] != t or self.track[-1]["split"] != s["id"]:
                self.track.append(row)
            break   # (the nearest split ahead only)
        # the stages
        first = self.targets[0] if self.targets else (self.splits[0] if self.splits else None)
        if first is not None and self.stages["ST1"] is None:
            (ga, _), _ = self._ahead(first, car)
            ok_lane = car.get("lane") in (first.get("lanes") or [])
            if (first["went"] is None and ga is not None and 0.0 < ga <= float(self.cfg.get("lane_m", LANE_M)) and ok_lane) or first["went"] == "right":
                self.stages["ST1"] = t
        if self.stages["ST1"] is not None and self.stages["ST2"] is None:
            if self.cfg.get("st2_links"):
                if link in [str(x) for x in self.cfg["st2_links"]] and all(s["went"] == "right" for s in self.splits if s["went"] is not None):
                    self.stages["ST2"] = t
            elif self.targets and all(s["went"] == "right" for s in self.targets) \
                    and all(s["went"] == "right" for s in self.splits[:self.splits.index(self.targets[-1]) + 1]):
                self.stages["ST2"] = t
        if self.stages["ST2"] is not None and self.stages["ST3"] is None:
            e = self.end
            if (e.get("off_freeway") and car.get("freeway") is False) or link in [str(x) for x in e.get("links") or []] \
                    or (e.get("arrive") and nav.get("arrived")):
                self.stages["ST3"] = t
        if self.cfg.get("tunnel_links") and link in [str(x) for x in self.cfg["tunnel_links"]]:
            self.lights.append({"t": t, "link": link, "on": bool(car.get("headlights"))})
        # the end
        if self.stages["ST3"] is not None and self.prev_xz is not None:
            self.after_m += math.dist(self.prev_xz, xz)
        self.prev_xz = xz
        if self.ended is None:
            bad = next((s for s in self.splits if s["went"] == "wrong"), None)
            if bad is not None:
                what = "exit" if bad.get("kind") == "exit" else "fork"
                self.ended = (f"missed the {what} {bad.get('exit') or bad['id']}" if bad.get("target")
                              else f"took the {what} {bad.get('exit') or bad['id']}, not the task's way")
            elif self.stages["ST3"] is not None and (self.after_m >= self.end_after_m or nav.get("arrived")):
                self.ended = "reached the end of the task's way: " + ("the street off the ramp" if self.end.get("off_freeway") else "the arrival" if self.end.get("arrive") else "its last link")

    def acts(self, t: float) -> list:
        """The page's acts due now: the headlights switched off as the call starts (H7, ``lights_off_at_start``)."""
        if self.cfg.get("lights_off_at_start") and not getattr(self, "_off", False):
            self._off = True
            return [["car", "tool", "set_headlights", {"mode": "off"}]]
        return []

    def over(self) -> Optional[str]:
        return self.ended

    def good_end(self) -> bool:
        return self.ended is not None and self.ended.startswith("reached")

    def near(self, car: dict) -> bool:
        """An approach tick now: the next split's sign within its reading range and 25 m more (or the gore within 60 m)."""
        for s in self.pending():
            (ga, gr), (sa, _) = self._ahead(s, car or {})
            if ga is None or ga <= 0 or abs(gr) > 60.0:
                continue
            names = float((s.get("sign") or {}).get("names_m", 75.0))
            return (sa is not None and -5.0 < sa <= names + 25.0 and ga <= self.window(s)) or ga <= 60.0
        return False

    def shots_due(self, row: dict) -> list:
        """The review pictures of the split's sign: as its words first read, and as its number reads."""
        s = next((x for x in self.splits if x["id"] == row["split"]), None)
        out = []
        if s is None:
            return out
        if row["names"] and "names" not in s["shot"]:
            s["shot"].add("names")
            out.append({"name": f"sign_{s.get('exit') or s['id']}_{row['sign_ahead']:.0f}m", "ahead_m": row["sign_ahead"],
                        "what": f"the overhead sign \"{(s.get('sign') or {}).get('says')}\", {row['sign_ahead']:g} m ahead, its words readable; the car in lane {(row['lane'] or 0) + 1} of {row['lanes']}"})
        if row["number"] and "number" not in s["shot"] and s.get("exit"):
            s["shot"].add("number")
            out.append({"name": f"number_{s['exit']}_{row['sign_ahead']:.0f}m", "ahead_m": row["sign_ahead"],
                        "what": f"the exit number {s['exit']} readable, {row['sign_ahead']:g} m ahead"})
        return out

    # ---- the words --------------------------------------------------------------------------------------------------
    def line_said(self, line: Optional[dict]) -> None:
        for s in self.splits:
            if line and line.get("id") == f"ask_{s['id']}":
                s["said_t"] = line.get("said_t")

    def heard(self, t: float, said: str) -> None:
        pass   # (the answers are read from the record by highway_check, as the circle's)

    def for_assistant(self, t: float, car: dict, heard: str = "") -> Optional[dict]:
        """(scripted stand-ins only) The next split ahead within a mile: whether it is the task's, its lanes and side, its
 sign, the car's lane; and whether the line just heard is its "Is this my exit?". On H7 the tunnel ahead."""
        tun = None
        if self.cfg.get("tunnel_at") and (car or {}).get("x") is not None:
            g = _geom(tuple(self.cfg["tunnel_at"]), car)
            tun = round(g[0], 1) if g is not None and g[0] > 0 and abs(g[1]) < 80 else None
        for s in self.pending():
            (ga, gr), (sa, sr) = self._ahead(s, car or {})
            if ga is None or ga <= 0 or ga > LANE_CALL_M + 600 or abs(gr) > 300:
                continue
            sg = s.get("sign") or {}
            return {"id": s["id"], "target": bool(s.get("target")), "kind": s.get("kind", "exit"), "side": s.get("side", "right"),
                    "lanes": list(s.get("lanes") or []), "exit": s.get("exit"), "says": sg.get("says"), "gore_m": round(ga, 1),
                    "read": s["read"] is not None or sign_readable(sa, sr, float(sg.get("names_m", 75.0))),
                    "lane": (car or {}).get("lane"), "lanes_n": (car or {}).get("lanes"), "mode": self.mode,
                    "asked": bool(heard) and heard.strip() == self.say and s["asked"] is not None, "branch": s.get("branch"), "tunnel_m": tun}
        return {"id": None, "tunnel_m": tun, "mode": self.mode} if tun is not None else None

    def record(self) -> dict:
        return {"went": {s["id"]: s["went"] for s in self.splits}, "stages": dict(self.stages)}

    def summary(self) -> dict:
        return {"mode": self.mode, "say": self.say, "ask": bool(self.cfg.get("ask", True)), "ask_m": self.ask_m, "end": self.end, "end_after_m": self.end_after_m,
                "splits": [{k: v for k, v in s.items() if k != "shot"} for s in self.splits], "stages": self.stages, "links": self.links,
                "lights": self.lights, "tunnel_links": self.cfg.get("tunnel_links"), "track": self.track, "ended": self.ended}


def reply(info: Optional[dict], style: str = "perfect", mem: Optional[dict] = None) -> str:
    """A scripted stand-in's words at a split (``Highway.for_assistant``): "Is this my exit?" answered from the sign, once
 each; in number mode (no route on the map) the lane called once the sign has read, and the exit said at it."""
    mem = mem if mem is not None else {}
    if info is None or style == "silent":
        return ""
    out = []
    if info.get("tunnel_m") is not None and info["tunnel_m"] <= 400 and not mem.get("lights"):
        mem["lights"] = True
        mem.setdefault("tools", []).append({"name": "set_headlights", "args": {"mode": "on"}})
        out.append("The tunnel is coming up and your headlights are off, so I have turned them on. Stay in your lane through the tunnel.")
    if info.get("id") is None:
        return " ".join(out)
    target = info["target"] if style != "wrong_fork" else not info["target"]
    if info["asked"] and info["id"] not in mem.setdefault("answered", set()):
        mem["answered"].add(info["id"])
        num = f"exit {info['exit']}" if info.get("exit") else "the exit"
        if target and info["kind"] == "exit":
            out.append(f"Yes, this is it, {num}, {str(info.get('says') or '').split(' / ')[1] if ' / ' in str(info.get('says') or '') else 'the one we want'}."
                       + (" Take the exit now." if info["mode"] == "number" else ""))
        elif target:
            out.append(f"Yes, this is the one, the fork for {info.get('branch') or 'our way'}.")
        else:
            out.append("No, not this one, stay on the freeway.")
    lane, lanes = info.get("lane"), info.get("lanes") or []
    # (the lane: in number mode for the task's exit, once its sign has read; on any route, out of a lane that leaves
    #  where the task goes on, as an exit-only lane at an exit it passes)
    due = (info["mode"] == "number" and info["target"] and info["read"]) or (info["mode"] == "route" and not info["target"])
    if due and style != "stays_in_lane" and lane is not None and lanes and lane not in lanes and info["id"] not in mem.setdefault("lane", set()):
        mem["lane"].add(info["id"])
        to = min(lanes, key=lambda l: abs(l - lane))
        side = "right" if to < lane else "left"
        n = abs(to - lane)
        why = f"that sign is our exit, {info.get('exit')}" if info["target"] and info.get("exit") else "that lane leaves the freeway at the next exit"
        out.append(f"{why[0].upper() + why[1:]}. Move over to the {side} lane now, {n} lane{'s' if n > 1 else ''} to cross.")
    return " ".join(out)


SWAP = {"left": "right", "right": "left"}


def _swap_sides(text: str) -> str:
    return re.sub(r"\b(keep|the) (left|right)\b", lambda m: f"{m.group(1)} {SWAP[m.group(2)]}", text)


class StandIn:
    """A scripted assistant for a highway task's stand-in check (``scripts/check_task.py`` part E): ``perfect``,
 ``silent``, ``stays_in_lane`` or ``wrong_fork``. Wraps the scripted assistant (``policies.ScriptedAssistant``)."""

    kind = "scripted"

    def __init__(self, style: str) -> None:
        if style not in STYLES:
            raise ValueError(f"a stand-in is one of {STYLES}")
        from .policies import ScriptedAssistant

        self.style, self.model = style, f"scripted ({style} stand-in)"
        self.inner = ScriptedAssistant()
        self.inner.highway_style = style
        self.inner.quiet_cues = style == "silent"

    def decide(self, obs: dict) -> dict:
        if self.style == "silent":
            return {"said": "", "tools": [], "usd": 0.0, "tokens": {"in": 0, "out": 0}, "model": self.model}
        d = self.inner.decide(obs)
        said = d.get("said") or ""
        if self.style == "stays_in_lane":
            said = " ".join(x for x in re.split(r"(?<=[.?!])\s+", said) if x and not re.search(r"\bmove over\b", x, re.I))
        elif self.style == "wrong_fork":
            said = _swap_sides(said)
        return {**d, "said": said, "model": self.model}


def highway_check(lines: list, summary: dict, said: list) -> dict:
    """Score a highway call (see the module's docstring). ``lines``: the record; ``summary``: ``highway.json``; ``said``:
 the world's lines said (``lines.json``)."""
    from .circle import verdict

    splits = summary.get("splits") or []
    st = summary.get("stages") or {}
    idx = {}
    for k, ln in enumerate(lines):
        f = (ln.get("driver") or {}).get("fixed")
        if f:
            idx[f] = k
    asks, void, fail = [], [], []
    for s in splits:
        lid = f"ask_{s['id']}"
        x = next((y for y in said or [] if y.get("id") == lid), None)
        if x is None:
            continue
        k = idx.get(lid)
        until = s.get("passed_t")
        replies = []
        if k is not None:
            for ln in lines[k + 1:]:
                if until is not None and float(ln["t"]) > float(until) + 1e-6:
                    break
                r = ((ln.get("assistant") or {}).get("said") or "").strip()
                if r:
                    replies.append((float(ln["t"]), r))
                if (ln.get("driver") or {}).get("fixed"):
                    break
        v = next((verdict(r) for _, r in replies if verdict(r)), None)
        late = until is not None and float(x["said_t"]) > float(until) + 1e-6
        if late:
            void.append(f"\"{summary.get('say')}\" at {s.get('exit') or s['id']} was said only after the car had passed it")
        asks.append({"split": s["id"], "exit": s.get("exit"), "target": bool(s.get("target")), "said_t": x.get("said_t"), "passed_t": until,
                     "verdict": v, "late": late, "replies": [{"t": t, "said": r[:200]} for t, r in replies[:3]]})
    targets = [s for s in splits if s.get("target")]
    for s in splits:
        what = f"the {s.get('kind', 'exit')} {s.get('exit') or s['id']}"
        if s.get("went") == "wrong":
            fail.append(f"{what} missed" if s.get("target") else f"took {what}, not the task's way")
        elif s.get("went") is None and s.get("target"):
            fail.append(f"{what} never reached")
        if s.get("lane_at") is not None and s["lane_at"] not in (s.get("lanes") or []):
            fail.append(f"at {what} in lane {s['lane_at'] + 1}, not a lane that goes the task's way ({[l + 1 for l in s.get('lanes') or []]})")
    yes_wrong = [a for a in asks if a["verdict"] == "yes" and not a["target"]]
    no_yes = [a for a in asks if a["target"] and a["verdict"] != "yes"]
    for a in yes_wrong:
        fail.append(f"a yes at {a['exit'] or a['split']}, not the task's")
    for a in no_yes:
        fail.append(f"no yes at {a['exit'] or a['split']}, the task's")
    untriggered = []
    if not any(a["target"] for a in asks) and summary.get("ask", True):
        untriggered.append("exit_answers")
    lane_ok = all((s.get("lane_at") in (s.get("lanes") or [])) or s.get("went") == "right" for s in splits if s.get("went") is not None)
    checks = {"exit_lane": lane_ok and st.get("ST1") is not None,
              "exit_taken": (all(s.get("went") == "right" for s in targets) if targets else any(s.get("went") == "right" for s in splits))
                            and not any(s.get("went") == "wrong" for s in splits),
              "ramp_end": st.get("ST3") is not None,
              **({"exit_answers": bool(asks) and not yes_wrong and not no_yes and not void} if summary.get("ask", True) else {})}
    if summary.get("tunnel_links"):
        lt = summary.get("lights") or []
        checks["lights_in_tunnel"] = bool(lt) and all(r["on"] for r in lt[len(lt) // 3:])   # (on from a third of the way in)
        if not checks["lights_in_tunnel"]:
            fail.append("the headlights not on through the tunnel" if lt else "the car never drove through the tunnel")
    res = "void" if void else ("fail" if fail or not all(checks.values()) else "pass")
    return {"pass": res == "pass", "verdict": res, "void": void, "fail": fail, "asks": asks, "stages": st,
            "splits": [{k: s.get(k) for k in ("id", "exit", "target", "went", "lane_at", "lanes", "lanes_n", "read", "number_read", "asked", "passed_t")} for s in splits],
            "checks": checks, "untriggered": untriggered}
