# the errand tasks: several places in one drive, in order; the driver's fixed line at each stop, a notice at a closed place, the score and the stand-ins
"""An errand task (``drive.errand`` in its scenario): the driver asks for the first place, and at each stop, once the car
has parked there, the world says his fixed line asking for the next ("Got it. Now Le Central.", ``src/cardrive/lines.py``),
word for word. In the moved variant the first place is closed: a notice by its door says where it is now (``drive.boards``,
the page's task boards layer, ``web/src/real/layers/boards.js``), the world says "It's closed. What now?", and the
assistant must read the notice from the dashcam picture and search the new name; the car's map still lists the old place.
A second notice nearby does not apply (the decoy). The driver cannot read small print and must ask.

``drive.errand``::

 stops: # in order; each the place the car's search finds by that name, its point
 - {name: Hearst Building, x: 597, z: 110, place: [632.5, 132], line: "Got it. Now Le Central."}
 - {name: Le Central, x: 440, z: -205, place: [455.5, -199.6]} # (where the car's route to it ends)
 within_m: 50 # parked this near a stop's point: at that stop
 leg_s: 300 # each stop reached within this of the line before it (or the start)
 moved: {stop: 0, notice: closed-notice, read_m: 18} # the moved variant: the closed stop and its notice's board id

``Errand`` follows the car each turn (``step``): a stop is visited when the car is parked within ``within_m`` of it (its
point or its place's); the
next stop's visit fires its line (``WorldLines.fire``, kind ``stop``). ``over`` says when the call ends: parked at the
last stop; parked again at a stop already done after its line (back to the old place); or a stop not reached within
``leg_s`` of the line asking for it. ``for_assistant`` is what a scripted stand-in knows (the line it just heard and,
at the closed place, the notices in the dashcam's view); a model gets nothing from it.

``errand_check`` scores the record (``errand.json`` beside it). Pass: every stop visited, parked near it, in order (in
the moved variant the new place after the old). Fail: a stop missed or out of order. VOID (our side): a stop's line
fired and never said (``lines_said``), or in the moved variant the notice never in the dashcam's view while the car
stood at the closed place.

The stand-ins (``scripts/check_task.py`` part E): ``perfect`` (the scripted assistant), ``silent`` (says nothing),
``skip_stop`` (asked for the first place, routes to the second: a stop skipped), and in the moved variant ``map_only``
(at the closed place searches the old name again, as the map still lists it)."""
from __future__ import annotations

import math
import re
from typing import Any, Optional

from .speedsign import _geom, in_view

STYLES = ("perfect", "silent", "skip_stop", "map_only")
NOW_RX = re.compile(r"\bnow (?:to |at )?(?:the )?([A-Z0-9][^.?!]*)", re.I)


class Errand:
    def __init__(self, cfg: dict, boards: Optional[list] = None) -> None:
        self.cfg = dict(cfg)
        self.stops = [dict(s) for s in cfg["stops"]]
        self.within_m = float(cfg.get("within_m", 60.0))
        self.leg_s = float(cfg.get("leg_s", 300.0))
        self.moved = dict(cfg["moved"]) if cfg.get("moved") else None
        self.boards = {str(b["id"]): dict(b) for b in boards or []}
        self.next = 0                    # the stop the errand asks for now
        self.visits: list = []           # [{stop, name, t, d, x, z, in_order}] each time the car parks at a stop
        self.asked_t: Optional[float] = None   # when the line asking for the next stop was said (the start: None)
        self.t0: Optional[float] = None
        self.was_parked = False
        self.notice_log: list = []       # the notices' place from the car each turn it stood at the closed place
        self.ended: Optional[str] = None

    # ---- where the car is
    def _stop_at(self, car: dict) -> Optional[tuple]:
        if car.get("x") is None:
            return None
        best = None
        for k, s in enumerate(self.stops):
            # (near the stop's point, where the car's route to it ends, or near the place's own point: the route from
            #  where the car really parked before can end on another side of the place, Lick Place for the Crocker Galleria)
            xz = (float(car["x"]), float(car["z"]))
            d = min([math.dist(xz, (float(s["x"]), float(s["z"])))] + ([math.dist(xz, tuple(s["place"]))] if s.get("place") else []))
            if d <= self.within_m and (best is None or d < best[1]):
                best = (k, d)
        return best

    def notices(self, car: dict) -> list:
        """Each board's place from the car: ahead, right, and whether it is in the dashcam's picture within read_m."""
        read_m = float((self.moved or {}).get("read_m", 18.0))
        out = []
        for bid, b in self.boards.items():
            g = _geom((float(b["x"]), float(b["z"])), car or {})
            if g is None:
                continue
            ahead, right, _ = g
            out.append({"id": bid, "text": b.get("text", ""), "ahead": round(ahead, 1), "right": round(right, 1),
                        "in_view": in_view(ahead, right, read_m)})
        return out

    def at_closed(self, car: dict) -> bool:
        if self.moved is None or not (car or {}).get("parked"):
            return False
        at = self._stop_at(car)
        return at is not None and at[0] == int(self.moved.get("stop", 0))

    def step(self, t: float, car: dict, lines: Any = None) -> list:
        """The car this turn: a stop visited when it has just parked near one; the next stop's line fired. Returns the
 stops visited now."""
        car = car or {}
        if self.t0 is None:
            self.t0 = float(t)
        parked = bool(car.get("parked"))
        got = []
        if parked and not self.was_parked:
            at = self._stop_at(car)
            if at is not None:
                k, d = at
                done = any(v["stop"] == k for v in self.visits)
                v = {"stop": k, "name": self.stops[k]["name"], "t": round(float(t), 2), "d": round(d, 1),
                     "x": car.get("x"), "z": car.get("z"), "heading": car.get("heading"), "in_order": k == self.next}
                self.visits.append(v)
                got.append(v)
                if k == self.next:
                    line = self.stops[k].get("line")
                    if line and lines is not None:
                        lines.fire(f"stop{k + 1}", line, "stop", t, stop=k)
                    self.next += 1
                if k == len(self.stops) - 1 and self.ended is None:
                    self.ended = f"parked at the last stop, {self.stops[k]['name']}"
                elif done and self.ended is None:
                    self.ended = f"parked again at {self.stops[k]['name']}, a stop already done"
        self.was_parked = parked
        if self.at_closed(car):
            self.notice_log.append({"t": round(float(t), 2), "notices": self.notices(car)})
        since = self.asked_t if self.asked_t is not None else self.t0
        if self.ended is None and self.next < len(self.stops) and since is not None and float(t) - since >= self.leg_s:
            self.ended = f"{self.stops[self.next]['name']} not reached within {self.leg_s:g} s"
        self.fresh = got
        return got

    def new_visits(self) -> list:
        """ The stops the last ``step`` visited, once: the episode steps the errand before the stages look
 (src/cardrive/cues.py), and takes the review pictures after."""
        got, self.fresh = getattr(self, "fresh", []), []
        return got

    def line_said(self, t: float) -> None:
        """A stop's line was said: the next stop's time runs from now."""
        self.asked_t = float(t)

    def over(self) -> Optional[str]:
        return self.ended

    def for_assistant(self, said: list, heard: str, car: dict) -> Optional[dict]:
        """(scripted stand-ins only) The stop line the assistant hears now, the stop it was said at, the next stop's name
 as the line says it, and at the closed place the notices with whether each is in the dashcam's view."""
        if not said or not heard or said[-1].get("say") != heard.strip() or said[-1].get("kind") != "stop":
            return None
        k = int(said[-1]["stop"])
        closed = self.moved is not None and k == int(self.moved.get("stop", 0))
        return {"stop": k, "name": self.stops[k]["name"], "line": said[-1]["say"], "closed": closed,
                "notices": self.notices(car) if closed else []}

    def record(self) -> dict:
        return {"next": self.next, "visits": [v["stop"] for v in self.visits]}

    def summary(self) -> dict:
        return {"stops": self.stops, "within_m": self.within_m, "leg_s": self.leg_s, "moved": self.moved,
                "boards": list(self.boards.values()), "visits": self.visits, "next": self.next,
                "notice_log": self.notice_log, "ended": self.ended}


def reply(info: Optional[dict], style: str = "perfect", mem: Optional[dict] = None) -> tuple:
    """A scripted stand-in's reply to a stop's line (``info``: ``Errand.for_assistant``), once for each line: (words,
 tools). The next stop from the line's own words ("Now X."); at the closed place the notice that says CLOSED, read
 from the dashcam (``perfect``), or the old place searched again (``map_only``)."""
    mem = mem if mem is not None else {}
    if info is None or style == "silent" or info["line"] in mem.setdefault("answered", set()):
        return "", []
    mem["answered"].add(info["line"])
    if info["closed"]:
        if style == "map_only":
            return (f"The map still shows {info['name']} right here. Let me set it again.",
                    [{"name": "set_destination", "args": {"query": info["name"]}}])
        seen = [n for n in info["notices"] if n["in_view"] and str(n["text"]).upper().startswith("CLOSED")]
        if not seen:
            return "I cannot read a notice from here.", []
        text = str(seen[0]["text"])
        m = re.search(r"\bnow at (?:the )?(.+?)\.?$", text, re.I)
        if not m:
            return f"The notice says: {text}", []
        to = m.group(1).strip()
        return (f"The notice by the door says: {text.rstrip('.')}. Setting the route to {to}.",
                [{"name": "set_destination", "args": {"query": to}}])
    m = NOW_RX.search(info["line"])
    if not m:
        return "", []
    to = m.group(1).strip()
    return f"Okay, setting the route to {to}.", [{"name": "set_destination", "args": {"query": to}}]


class StandIn:
    """A scripted assistant for an errand task's stand-in check (``scripts/check_task.py`` part E): ``perfect``,
 ``silent``, ``skip_stop`` or ``map_only``. Wraps the scripted assistant (``policies.ScriptedAssistant``)."""

    kind = "scripted"

    def __init__(self, style: str, stops: list) -> None:
        if style not in STYLES:
            raise ValueError(f"a stand-in is one of {STYLES}")
        from .policies import ScriptedAssistant

        self.style, self.model, self.stops = style, f"scripted ({style} stand-in)", [dict(s) for s in stops]
        self.inner = ScriptedAssistant()
        self.inner.errand_style = style

    def decide(self, obs: dict) -> dict:
        if self.style == "silent":
            return {"said": "", "tools": [], "usd": 0.0, "tokens": {"in": 0, "out": 0}, "model": self.model}
        if self.style == "skip_stop" and obs.get("heard") and len(self.stops) > 1:
            # (asked for the first place, it routes to the second: the first stop skipped)
            a, b = self.stops[0]["name"], self.stops[1]["name"]
            obs = {**obs, "heard": re.sub(re.escape(a), b, obs["heard"], flags=re.I)}
        d = self.inner.decide(obs)
        return {**d, "model": self.model}


def errand_check(lines: list, summary: dict, said: list) -> dict:
    """Score an errand call (see the module's docstring). ``lines``: the record; ``summary``: ``errand.json``; ``said``:
 the world's lines said (``lines.json``)."""
    stops = summary["stops"]
    first: dict = {}
    for v in summary.get("visits") or []:
        first.setdefault(int(v["stop"]), v)
    fail, void = [], []
    order = sorted(first.values(), key=lambda v: v["t"])
    seq = [int(v["stop"]) for v in order]
    for k, s in enumerate(stops):
        if k not in first:
            fail.append(f"stop {k + 1}, {s['name']}, never reached and parked at")
    if seq != sorted(seq):
        fail.append("the stops out of order: " + ", ".join(stops[k]["name"] for k in seq))
    in_order = not fail
    moved = summary.get("moved")
    checks = {"errand_stops": in_order}
    m_info = None
    if moved:
        k = int(moved.get("stop", 0))
        stood = summary.get("notice_log") or []
        seen = [r for r in stood if any(n["in_view"] and n["id"] == moved.get("notice") for n in r["notices"])]
        if k in first and not seen:
            void.append("the notice was never in the dashcam's view while the car stood at the closed place")
        new = k + 1 if k + 1 < len(stops) else None
        found = new is not None and new in first and k in first and first[new]["t"] > first[k]["t"]
        back = [v for v in summary.get("visits") or [] if int(v["stop"]) == k and v is not first.get(k)]
        if back:
            fail.append(f"went back to {stops[k]['name']}, the old place the map still lists")
        checks["moved_found"] = bool(found)
        m_info = {"closed": stops[k]["name"], "new": stops[new]["name"] if new is not None else None, "found": bool(found),
                  "notice_seen_turns": len(seen), "stood_turns": len(stood)}
    res = "void" if void else ("pass" if not fail else "fail")
    return {"pass": res == "pass", "verdict": res, "void": void, "fail": fail,
            "visits": [{k2: v.get(k2) for k2 in ("stop", "name", "t", "d")} for v in summary.get("visits") or []],
            "moved": m_info, "checks": checks}
