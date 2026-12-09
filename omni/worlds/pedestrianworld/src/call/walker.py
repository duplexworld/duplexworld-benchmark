# the walker in a call: the user simulator's moves (walk, stop, turn, cross) made on the walk graph and sent to the city, roadblocks put up, the walk's ends told back
"""``Walker`` turns the user simulator's four moves into walks in the 3D city.

In plain words: the user says "walk", "stop", "turn left", "cross"; this works out where that takes the walker on the
real pavement network (``nav.walking.StraightOn``, the original Midtown world's walk mode: straight on along the pavement and over the
crossings straight ahead, waiting for the walk signal, until the pavement ends, a barrier stands in the way or the
walker is told otherwise) and hands the way to the browser walker, who walks it at 1.67 m/s round the people. A
turn told while walking waits for the next corner, as a person does it. Nothing here chooses a way: the walker goes
only where the moves say.

Roadblocks (a task's ``roadblocks``): a closed stretch of pavement is a real block in the city (``City.close``, its
barriers drawn every 2 m, and a "SIDEWALK CLOSED" board at each end) and on this graph; a walk that reaches one stops
in front of it, and the user is told what is there.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from pedestrianworld.nav.routes import bearing, turn_between
from pedestrianworld.nav.walking import BRACKET_M, StraightOn

DOOR_STOP_M = 4.8        # block motion: a walk that passes within this of the door ends there
# ped_e05: the pavement passes the hat shop's door at 4.11 m, so a 4.0 m stop never fired and the walker
# passed the door six times while the agent said "stop at the entrance". The stop must cover what arrival counts (5 m), with margin.
from pedestrianworld.call.gate import STREET_NAMED  # noqa: E402 moved to src/call/gate.py
SQUEEZE_M = 7.0          # ped_h06: how far on the walker is placed past a tree or people that block a narrow pavement
STOP_SHORT_M = 2.0       # a walk that meets a barrier ends this far in front of it
SEE_M = 3.0              # (closure strip half width plus this) counts as meeting it
CROSS_NEAR_M = 15.0      # "cross" takes a crossing at most this far ahead (or to either side)
STEP_M, STEP_MAX_M = 4.0, 10.0   # "a few steps": about this far, at most this far, never over a crossing
WALK_METRES_MAX = 150.0          # "walk about 70 metres": at most this far, never over a crossing
SIGN_IMAGE = "banners/sidewalk-closed.png"
SIGN_TEXT = "SIDEWALK CLOSED, USE OTHER SIDE"


@dataclass
class Closure:
    id: str
    a: tuple
    b: tuple
    half_width: float
    street: str
    raw: dict = field(default_factory=dict)

    def dist(self, p: tuple) -> float:
        vx, vz = self.b[0] - self.a[0], self.b[1] - self.a[1]
        L2 = vx * vx + vz * vz or 1e-9
        t = max(0.0, min(1.0, ((p[0] - self.a[0]) * vx + (p[1] - self.a[1]) * vz) / L2))
        return math.hypot(p[0] - self.a[0] - t * vx, p[1] - self.a[1] - t * vz)


def closure_of(rb: dict, routes: Any) -> Closure:
    """A roadblock of the task as a strip along its pavement: centred on ``at``, ``length_m`` long, along the pavement
 line of its ``street`` nearest ``at``, as wide as that pavement (its walk line's half width plus a margin)."""
    at = tuple(rb["at"]["xz"]) if isinstance(rb.get("at"), dict) else tuple(rb["at"])
    L = float(rb.get("length_m") or 20.0)
    best = None
    from pedestrianworld.call.task import norm_street

    want = norm_street(rb.get("street") or "")
    for e in routes.edges:
        if e.kind != "pave" or (want and norm_street(e.street or "") != want):
            continue
        for k in range(len(e.pts) - 1):
            a, b = e.pts[k], e.pts[k + 1]
            vx, vz = b[0] - a[0], b[1] - a[1]
            L2 = vx * vx + vz * vz or 1e-9
            t = max(0.0, min(1.0, ((at[0] - a[0]) * vx + (at[1] - a[1]) * vz) / L2))
            d = math.hypot(at[0] - a[0] - t * vx, at[1] - a[1] - t * vz)
            if best is None or d < best[0]:
                best = (d, (vx, vz), e.hw[k] if k < len(e.hw) else 1.2)
    if best is None:
        raise ValueError(f"roadblock {rb.get('id')}: no pavement of {rb.get('street')!r} near {at}")
    _, (vx, vz), hw = best
    n = math.hypot(vx, vz) or 1.0
    ux, uz = vx / n, vz / n
    a = (at[0] - ux * L / 2, at[1] - uz * L / 2)
    b = (at[0] + ux * L / 2, at[1] + uz * L / 2)
    return Closure(str(rb.get("id") or "rb"), a, b, float(hw) + 1.6, str(rb.get("street") or ""), raw=rb)


def board_of(c: Closure, end: str) -> dict:
    """The "SIDEWALK CLOSED" board at one end of a closure, facing a walker coming toward it along the pavement."""
    p, q = (c.a, c.b) if end == "a" else (c.b, c.a)
    facing = bearing(q, p)   # the board looks back along the pavement, at whoever walks up to it
    ux, uz = (p[0] - q[0]), (p[1] - q[1])
    n = math.hypot(ux, uz) or 1.0
    x, z = p[0] + ux / n * 0.8, p[1] + uz / n * 0.8
    return {"id": f"{c.id}_{end}", "x": round(x, 2), "z": round(z, 2), "facing": round(facing, 1), "text": SIGN_TEXT,
            "image": SIGN_IMAGE, "width": 1.6, "height": 1.0, "lift": 0.3, "posts": True}


class Walker:
    """The walker's moves in one call. ``city`` is the sidecar client; ``routes`` the walk graph; events go to
 ``note(kind, text, **row)`` (the episode records them and tells the user simulator)."""

    def __init__(self, city: Any, routes: Any, closures: list, note: Any) -> None:
        self.city, self.routes, self.closures, self.note = city, routes, list(closures), note
        self.straight = StraightOn(routes)
        self.way: list = []
        self.walking = False
        self.waiting = False
        self.held: Optional[str] = None      # a turn told while walking, made at the next corner
        self.stop_reason: Optional[str] = None
        self.where: dict = {}
        self.moves: list = []
        self.stopped_t: Optional[float] = None
        self.metres = 0.0
        self._last_xz: Optional[tuple] = None
        self._face_after: Optional[float] = None   # steps back: the facing to keep once they are walked
        self.door_xz: Optional[tuple] = None       # block motion: a walk ends within DOOR_STOP_M of this door
        self.free_dropped = 0                      # free tails dropped from ways (never walked in a call)
        self.last_crossing: Optional[dict] = None  # merge: {"t"} of the last crossing stepped onto
        self.trail: list = []                      # [(t, x, z)] of the last minute, for get_navigation's motion facts

    # ---- the city's state, each tick batch
    def update(self, r: dict, t: float) -> list:
        """Take a tick reply: the walker's place, and the walk's events (points passed, crossings, its end). Returns
 the notes for the user simulator made from them."""
        out = []
        w = r.get("where") or {}
        if w:
            xz = (float(w["x"]), float(w["z"]))
            if self._last_xz is not None:
                d = math.dist(xz, self._last_xz)
                if d < 12.0:   # (a jump is a place; a text call's update covers up to 24 ticks, 5 m at 5 m/s)
                    self.metres += d
            self._last_xz = xz
            self.where = w
            self.trail.append((float(t), xz[0], xz[1]))
            if len(self.trail) > 600 or (self.trail and self.trail[-1][0] - self.trail[0][0] > 60.0):
                self.trail = [q for q in self.trail if q[0] >= self.trail[-1][0] - 60.0][-600:]
        self.waiting = bool(r.get("waiting"))
        for e in r.get("events") or []:
            if e["kind"] == "passed" and self.held and self.walking:
                q = self.way[e["i"]] if e["i"] < len(self.way) else None
                if q is not None and q.get("turn") is not None:
                    side, self.held = self.held, None
                    way = self.straight.turn_at(q["turn"], float(self.where.get("heading") or 0.0), side)
                    if way:
                        way, at_door, at_corner = self._bounded(way, (float(self.where["x"]), float(self.where["z"])))
                        self._send(way, f"turn {side} at the corner")
                        self.stop_reason = "door" if at_door else ("corner" if at_corner else self.stop_reason)
                        out.append(("turned", f"You turned {side} at the corner and walk on."))
                    else:
                        out.append(("no_turn", f"There was no way to turn {side} at that corner; you walk on."))
                        self.held = side   # try at the next one
            elif e["kind"] == "crossing":
                self.corners_n = getattr(self, "corners_n", 0) + 1   # a crossing is a new corner for the repeated-turn rule
                self.last_crossing = {"t": float(t)}   # merge: for a cue's ``when: crossing`` (src/call/cue_moment.py)
            elif e["kind"] == "walk_end" and self.walking and e.get("ended") == "blocked" and self._squeeze_past():
                out.append(("squeeze", "A tree or people narrowed the pavement; you squeezed past and walk on."))
            elif e["kind"] == "walk_end" and self.walking:
                self.walking = False
                self.stopped_t = t
                if self._face_after is not None:   # steps back: he still faces the way he faced
                    x, z, _ = self._here()
                    self.city.place(x, z, self._face_after)
                    self.where = {**self.where, "heading": self._face_after}
                    self._face_after = None
                why = self.stop_reason or ("held" if e.get("ended") == "held" else "end")
                if e.get("ended") == "blocked" and why in ("end", "corner", "door"):
                    # ped_h06: the walk planned to end at a corner was blocked mid-block; "corner" won and the user said
                    # "I've stopped at a crossing" 10 times where there was none. A blocked walk is reported as blocked.
                    why = "blocked"
                if why == "crossed" and getattr(self, "_cross_face", None) is not None and self.where:   # face kerb to kerb after a crossing
                    x, z, _ = self._here()
                    self.city.place(x, z, self._cross_face)
                    self.where = {**self.where, "heading": self._cross_face}
                if why == "corner" and self.where:
                    # the walk to a kerb ends with a 1 m jog round the corner onto the kerb node, so the walker
                    # arrived facing the OTHER street's crossing (299 degrees, Lexington) and "cross" (told "cross 46th") crossed Lexington, away
                    # from the route. A person who walks to a corner faces the way they walked: the facing is the walk's last piece of 2 m or more.
                    face = self._walk_facing()
                    if face is not None:
                        x, z, _ = self._here()
                        self.city.place(x, z, face)
                        self.where = {**self.where, "heading": face}
                if why in ("corner", "crossed", "door"):
                    self.corners_n = getattr(self, "corners_n", 0) + 1   # a corner reached ends the last turn's corner
                self.stop_reason = None
                out.append(("walk_end", self._end_words(why), {"ended": e.get("ended"), "why": why, "walked_m": e.get("walked")}))
        return out

    def _walk_facing(self) -> Optional[float]:
        """ the bearing of the last piece of the walk's way that is at least 2 m long (a short jog at the end of a
 way, onto a kerb node, is not the way the walker walked), or None when the way has no such piece."""
        pts = [(q["x"], q["z"]) for q in self.way]
        for a, b in zip(reversed(pts[:-1]), reversed(pts[1:])):
            if math.dist(a, b) >= 2.0:
                return math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360
        return None

    def _end_words(self, why: str) -> str:
        if why == "barrier":
            return (f"You have stopped: barriers and a sign saying \"{SIGN_TEXT}\" block the pavement in front of you.")
        if why == "crossed":
            return "You have crossed and stopped on the far side."
        if why == "steps":
            return "You took the steps and stopped."
        if why == "walked":
            return "You walked about as far as you were told and stopped."
        if why == "door":
            return "You have stopped: the place you are looking for is right here beside you."
        if why == "corner":
            return "You have stopped at the corner, at the kerb of a crossing."
        if why == "held":
            return "You have stopped: people are in your way and you cannot get past."
        if why == "blocked":
            return "You have stopped: you cannot go on this way."
        return "You have stopped: the pavement does not go on straight ahead here."

    # ---- the moves
    def _here(self) -> tuple:
        w = self.where or self.city.where()
        return float(w["x"]), float(w["z"]), float(w.get("heading") or 0.0)

    def _cut_at_closures(self, way: list) -> tuple:
        """The way up to the first closure it meets (ending STOP_SHORT_M in front of it), and whether it met one."""
        if not self.closures:
            return way, False
        out, prev = [], None
        for q in way:
            p = (q["x"], q["z"])
            hit = next((c for c in self.closures if c.dist(p) <= c.half_width + SEE_M - 2.0), None)
            if hit is not None:
                if prev is not None:
                    d = math.dist(prev, p)
                    # back off along the last piece to stop short of the strip
                    k = 1.0
                    while k > 0 and hit.dist((prev[0] + (p[0] - prev[0]) * k, prev[1] + (p[1] - prev[1]) * k)) < hit.half_width + STOP_SHORT_M:
                        k -= 0.05
                    if k > 0 and d * k > 0.3:
                        out.append({"x": round(prev[0] + (p[0] - prev[0]) * k, 2), "z": round(prev[1] + (p[1] - prev[1]) * k, 2)})
                return out, True
            out.append(q)
            prev = p
        return out, False

    def _squeeze_past(self) -> bool:
        """ ped_h06: on a narrow pavement a tree and a standing person left a gap the walker fits (0.6 m) but the
 browser's 1 m planning grid does not, so every walk on E 47th ended blocked at the same spot, 0 m on. A person squeezes past:
 the walker is placed on the planned way 7 m on and walks on. Never over a crossing, never within 8 m of a closure (the way is
 already cut 2 m before one), at most twice a walk."""
        n = getattr(self, "_squeezes", 0)
        if n >= 2 or not self.way:
            return False
        x, z, _h = self._here()
        if self.closures and any(c.dist((x, z)) <= c.half_width + 8.0 for c in self.closures):
            return False
        i = min(range(len(self.way)), key=lambda k: math.dist((self.way[k]["x"], self.way[k]["z"]), (x, z)))
        j = next((k for k in range(i, len(self.way)) if math.dist((self.way[k]["x"], self.way[k]["z"]), (x, z)) >= SQUEEZE_M), None)
        if j is None or any(q.get("slot") is not None for q in self.way[i:j + 1]):
            return False
        q = self.way[j]
        hd = math.degrees(math.atan2(q["x"] - x, -(q["z"] - z))) % 360
        keep, rest = self.stop_reason, self.way[j:]
        self.city.place(q["x"], q["z"], hd)
        self.where = {**(self.where or {}), "x": q["x"], "z": q["z"], "heading": hd}
        r = self._send(rest, "squeeze past")
        self._squeezes = n + 1
        if keep and r.get("ok") and self.stop_reason is None:
            self.stop_reason = keep
        return bool(r.get("ok")) and self.walking

    def _send(self, way: list, what: str) -> dict:
        # (review F1: from Park Avenue's island a "free" tail walked 253 m off the walk graph, over two
        #  signalled crossings with no wait) in a call a way never leaves the walk graph: a free tail is dropped and
        #  the walk ends at the graph's last point ("the pavement does not go on straight ahead here")
        free = [q for q in way if q.get("free")]
        way = [q for q in way if not q.get("free")]
        if free:
            self.free_dropped += 1
        if what != "squeeze past":
            self._squeezes = 0
        way, met = self._cut_at_closures(way)
        self.stop_reason = "barrier" if met else None
        if not way:
            self.walking = False
            return {"ok": False, "why": "barrier" if met else "no way"}
        self.way = way
        # m01_g2/g3: a crossing that ended on Park Avenue's median island left the walker facing the stub (217 degrees, the
        # crossing runs 121), so "walk" found no way on and the user was stuck. After a crossing the walker faces kerb to kerb.
        self._cross_face = None
        last_slot = max((i for i, q in enumerate(way) if q.get("slot") is not None), default=None)
        if last_slot is not None:
            far_pt = next((q for q in way[last_slot + 1:] if q.get("turn") is not None), None)
            if far_pt is not None and math.dist((way[last_slot]["x"], way[last_slot]["z"]), (far_pt["x"], far_pt["z"])) > 3.0:
                self._cross_face = math.degrees(math.atan2(far_pt["x"] - way[last_slot]["x"], -(far_pt["z"] - way[last_slot]["z"]))) % 360
        r = self.city.walk_path(way)
        self.walking = r.get("done") is None
        self.moves.append({"t": None, "move": what, "points": len(way), "met_closure": met})
        return {"ok": True, "points": len(way), "met_closure": met}

    def _bounded(self, way: list, here: tuple) -> tuple:
        """ (ped_e07: a turn held to the far kerb walked on through 4 crossings and 330 m to the map's edge) the two cuts every
 walk gets, in one place: the walk ends at the next corner's kerb, or at the door asked for when that comes first. Returns
 (way, at_door, at_corner)."""
        x, z = here
        way, at_corner = self._to_next_kerb(way, (x, z))
        at_door = False
        if self.door_xz is not None and math.dist((x, z), self.door_xz) > DOOR_STOP_M + 0.5:
            # block motion: the walk ends where the door is within reach, if that comes before the next kerb
            # m01_t1: the way's points are 5 to 9 m apart; the walker walked 2.8 m past the bank's door between two
            # points and never stopped. The test is now the distance from the door to each segment, and the walk ends at the closest point.
            prev = {"x": x, "z": z}
            for i, q in enumerate(way):
                ax, az, bx, bz = prev["x"], prev["z"], q["x"], q["z"]
                dx, dz = bx - ax, bz - az
                L2 = dx * dx + dz * dz
                u = 0.0 if L2 < 1e-9 else max(0.0, min(1.0, ((self.door_xz[0] - ax) * dx + (self.door_xz[1] - az) * dz) / L2))
                cx, cz = ax + u * dx, az + u * dz
                if math.dist((cx, cz), self.door_xz) <= DOOR_STOP_M:
                    end = {k: v for k, v in q.items() if k not in ("slot", "cross_s")}
                    end["x"], end["z"] = cx, cz
                    way, at_door, at_corner = way[:i] + [end], True, False
                    break
                prev = q
        return way, at_door, at_corner

    def walk(self) -> dict:
        if self.walking:
            return {"ok": True, "already": True, "text": "You are already walking."}
        x, z, h = self._here()
        way = self.straight.ahead(x, z, h)
        if self.at_kerb() and not any(c.dist((x, z)) < c.half_width + STOP_SHORT_M + 0.5 for c in self.closures):
            # a walk from a kerb crossed AND walked the whole next block (e03a 287 s: 151 m over, e03b 496 s: 145 m).
            # From a kerb "walk" is the crossing, which ends at the far kerb like "cross"; the next block is a walk of its own.
            r = self.cross()
            if r.get("ok"):
                return r
        if self.closures and any(c.dist((x, z)) < c.half_width + STOP_SHORT_M + 0.5 for c in self.closures):
            # standing at a barrier: straight on into it goes nowhere
            ahead = [q for q in way if math.dist((q["x"], q["z"]), (x, z)) > 1.0][:3]
            if ahead and all(any(c.dist((q["x"], q["z"])) < c.half_width + SEE_M for c in self.closures) for q in ahead):
                return {"ok": False, "text": self._end_words("barrier")}
        if len(way) <= 1 and way and way[0].get("free"):
            return {"ok": False, "text": "You cannot walk on straight ahead from here."}
        way, at_door, at_corner = self._bounded(way, (x, z))
        r = self._send(way, "walk")
        if not r["ok"]:
            return {"ok": False, "text": self._end_words(r["why"]) if r["why"] == "barrier" else "You cannot walk on straight ahead from here."}
        if at_door and not r.get("met_closure"):
            self.stop_reason = "door"
        elif at_corner and not r.get("met_closure"):
            self.stop_reason = "corner"
        return {"ok": True, "text": "You are walking."}

    def _to_next_kerb(self, way: list, here: tuple) -> tuple:
        """(after the first live calls: told "walk to the next corner and stop", the walker walked on over
 every crossing for minutes) A walk goes along the pavement to the next corner and stops at the kerb, as a person
 does; standing at that kerb, it crosses (waiting for the walk signal) and goes on to the next kerb."""
        for i, q in enumerate(way):
            if q.get("slot") is None or math.dist((q["x"], q["z"]), here) <= 3.0:
                continue
            last = {k: v for k, v in q.items() if k not in ("slot", "cross_s")}   # to the kerb, no wait for the signal
            return way[:i] + [last], True
        return way, False

    def at_kerb(self) -> bool:
        """ Standing at the kerb of a crossing straight ahead: a walk from here would cross the road."""
        if self.walking:
            return False
        x, z, h = self._here()
        way = self.straight.ahead(x, z, h)
        # the way from a crossing's far kerb starts with that same crossing's last point (slot, 0 m away), so a
        # walk there counted as "at a kerb" and "cross" took the OTHER street (Lexington, away from the route) for 10 minutes. A kerb counts only
        # when the crossing ahead ends elsewhere: its first turn point (the far kerb) is at least 3 m from here, as cross tests it.
        for i, q in enumerate(way[:3]):
            if q.get("slot") is not None and math.dist((q["x"], q["z"]), (x, z)) <= 3.0:
                far = next((j for j in range(i + 1, len(way)) if way[j].get("turn") is not None), None)
                if far is not None and math.dist((way[far]["x"], way[far]["z"]), (x, z)) >= 3.0:
                    return True
        return False

    def near_kerb(self, within_m: float = 4.0) -> bool:
        """ Standing within ``within_m`` of a crossing's end, whichever way he faces (for get_navigation's
 ``at_corner``: no facing in it)."""
        if self.walking:
            return False
        if not hasattr(self, "_kerbs"):
            self._kerbs = [tuple(p) for e in self.routes.edges if e.kind in ("cross", "zebra") for p in (e.pts[0], e.pts[-1])]
        x, z, _h = self._here()
        return any(math.dist((x, z), p) <= within_m for p in self._kerbs)

    def stop(self) -> dict:
        self.held = None
        if not self.walking:
            return {"ok": True, "text": "You are standing still."}
        self.city.walk_stop()
        self.walking = False
        self.stop_reason = None
        return {"ok": True, "text": "You stopped."}

    def turn(self, direction: str) -> dict:
        direction = str(direction or "").lower()
        if direction not in ("left", "right", "around"):
            return {"ok": False, "text": "Turn left, right or around."}
        if direction == "around":
            was = self.walking
            if was:
                self.city.walk_stop()
                self.walking = False
            x, z, h = self._here()
            self.city.place(x, z, (h + 180.0) % 360)
            self.where = {**self.where, "heading": (h + 180.0) % 360}
            if was:
                self.walk()
                return {"ok": True, "text": "You turned around and walk back the way you came."}
            return {"ok": True, "text": "You turned around."}
        if self.walking and self.waiting:
            # a turn told while waiting for the walk signal re-sent the way and cancelled the wait (P06 46.8, the walker
            # turned in the road). The turn is held for the far kerb, as a person keeps waiting at the kerb and turns after crossing.
            self.held = direction
            return {"ok": True, "text": f"You are waiting for the walk signal; you will turn {direction} after crossing."}
        if self.walking:
            self.held = direction
            # (already at a corner's turning point: made now)
            x, z, h = self._here()
            near = next((q for q in self.way if q.get("turn") is not None and math.dist((q["x"], q["z"]), (x, z)) <= BRACKET_M), None)
            if near is not None:
                self.held = None
                way = self.straight.turn_at(near["turn"], h, direction)
                if way:
                    way, at_door, at_corner = self._bounded(way, (x, z))
                    self._send(way, f"turn {direction} at the corner")
                    self.stop_reason = "door" if at_door else ("corner" if at_corner else self.stop_reason)
                    return {"ok": True, "text": f"You turned {direction} and walk on."}
            return {"ok": True, "text": f"You will turn {direction} at the next corner."}
        x, z, h = self._here()
        # "Turn right onto East 45th" said twice was made twice : the user faced a
        # wall. A turn told again for the same corner (no corner or crossing reached since the last turn, still within 30 m of it, the same side,
        # and the walker still faces the way that turn gave) is not made again; the walk that follows it still is.
        # ped_e15: the guard refused "turn right" four times while the user faced across Lexington, the road in
        # front: the agent saw it and asked again, a correction, not a repeat. A turn is a repeat only while the way in front is open
        # (``ahead`` answers end or kerb); with a building, the road or the map's edge in front it is made.
        lt = getattr(self, "_last_turn", None)
        blocked = False
        if lt is not None and getattr(self, "ahead", None) is not None:
            try:
                blocked = self.ahead(x, z, h) in ("building", "road", "edge")
            except Exception:  # noqa: BLE001
                blocked = False
        if lt is not None and not blocked and self.closures:
            # (ped_m07: facing a roadblock's barrier the agent's second "turn left" was refused 5 times; the 2D map does not know closures)
            fx, fz = math.sin(math.radians(h)), -math.cos(math.radians(h))
            blocked = any(c.dist((x + d * fx, z + d * fz)) <= c.half_width + SEE_M for c in self.closures for d in (2.0, 4.0, 6.0))
        # ped_h07: with the blocked exception alone, one "Turn left to face it" was made twice 2.5 s apart (the first
        # left faced the road), then every later "turn left" was a repeat: 32 refusals, 6 minutes. The rule is now a person's: one agent
        # line, at most one turn each way (always); a NEW line asking again is made, except "turn right onto East 45th" said again while
        # the user already faces along it with the way open .
        key, said_ = getattr(self, "turn_ctx", (None, ""))
        same_line = lt is not None and key is not None and lt.get("key") == key and lt["dir"] == direction
        onto = key is None or bool(STREET_NAMED.search(said_ or ""))   # (no line known, as in the old unit tests: the old rule)
        if same_line or (lt is not None and onto and not blocked and lt["dir"] == direction and lt["corners"] == getattr(self, "corners_n", 0)
                         and math.dist((x, z), lt["xz"]) <= 30.0 and abs((h - lt["h"] + 180.0) % 360 - 180.0) <= 25.0):
            self.repeat_turns = getattr(self, "repeat_turns", 0) + 1
            return {"ok": True, "repeat": True, "text": f"You already face the way you turned {direction}; you do not turn again."}
        nh = (h + (90.0 if direction == "right" else -90.0)) % 360
        self.city.place(x, z, nh)
        self.where = {**self.where, "heading": nh}
        self._last_turn = {"dir": direction, "h": nh, "xz": (x, z), "corners": getattr(self, "corners_n", 0), "key": getattr(self, "turn_ctx", (None, ""))[0]}
        return {"ok": True, "text": f"You turned {direction} and are standing still."}

    def cross(self) -> dict:
        if self.walking and self.waiting:
            # (an earlier run: "cross" said again while waiting at the kerb started the crossing over)
            return {"ok": True, "text": "You are waiting for the walk signal to cross."}
        if self.walking and any(q.get("slot") is not None for q in self.way):
            return {"ok": True, "text": "You are already on your way across."}
        if self.walking:
            self.stop()
        x, z, h = self._here()
        for dh in (0.0, -90.0, 90.0):
            way = self.straight.ahead(x, z, (h + dh) % 360)
            for i, q in enumerate(way):
                if math.dist((q["x"], q["z"]), (x, z)) > CROSS_NEAR_M:
                    break
                if q.get("slot") is not None:
                    far = next((j for j in range(i + 1, len(way)) if way[j].get("turn") is not None), None)
                    if far is None or math.dist((way[far]["x"], way[far]["z"]), (x, z)) < 3.0:
                        continue   # a crossing that ends where he stands (just crossed, on an island) is not the one ahead
                    if dh:
                        self.city.place(x, z, (h + dh) % 360)
                    # a crossing passed before this one (the half just crossed) is walked, not waited at
                    pre = [{k: v for k, v in q_.items() if k not in ("slot", "cross_s")} for q_ in way[:i]]
                    r = self._send(pre + way[i: far + 1], "cross")
                    if r["ok"]:
                        self.stop_reason = self.stop_reason or "crossed"
                        return {"ok": True, "text": "You are crossing the street."}
        return {"ok": False, "text": "There is no crossing here."}

    # merge: free metres exist only in an open area, which this map has none of; the call maps every step to a walk
    #, so this method is reachable only from the walker's own tests until a map holds an area
    def step(self, direction: str = "forward", metres: Optional[float] = None, max_m: float = STEP_MAX_M) -> dict:
        """ A few steps forward or back along the
 pavement (about STEP_M, the metres said, at most STEP_MAX_M), never over a crossing; back keeps the facing.
 Then he stops, which checks the door again."""
        direction = "back" if str(direction or "").lower() in ("back", "backward", "backwards") else "forward"
        try:
            m = float(metres) if metres is not None else STEP_M
        except (TypeError, ValueError):
            m = STEP_M
        m = max(1.0, min(max_m, m))
        if self.walking:
            self.stop()
        x, z, h = self._here()
        way = self.straight.ahead(x, z, (h + 180.0) % 360 if direction == "back" else h)
        pts, left, prev, hit_slot = [], m, (x, z), False
        for q in way:
            if q.get("slot") is not None or q.get("free"):
                hit_slot = q.get("slot") is not None
                break
            p = (q["x"], q["z"])
            d = math.dist(prev, p)
            if d < 1e-6:
                continue
            if d >= left:
                k = left / d
                pts.append({"x": round(prev[0] + (p[0] - prev[0]) * k, 2), "z": round(prev[1] + (p[1] - prev[1]) * k, 2)})
                left = 0.0
                break
            pts.append({"x": q["x"], "z": q["z"]})
            left -= d
            prev = p
        if not pts or m - left < 0.5:
            return {"ok": False, "text": f"You cannot step {direction} here."}
        at_kerb = left > 0.5 and hit_slot
        r = self._send(pts, f"steps {direction}")
        if not r["ok"]:
            return {"ok": False, "text": self._end_words("barrier")}
        self.stop_reason = self.stop_reason or ("steps" if max_m <= STEP_MAX_M else "corner" if at_kerb else "walked")
        self._face_after = h if direction == "back" else None
        if max_m > STEP_MAX_M:   # a walk of the metres said
            return {"ok": True, "text": f"You are walking about {m - left:.0f} m {direction}" + (", up to the kerb of the crossing." if at_kerb else "."),
                    "metres": round(m - left, 1)}
        return {"ok": True, "text": f"You take a few steps {direction} ({m - left:.0f} m).", "metres": round(m - left, 1)}

    def act(self, name: str, args: dict) -> dict:
        fn = {"walk": lambda: self.walk(), "stop": lambda: self.stop(), "turn": lambda: self.turn(args.get("direction")),
              "cross": lambda: self.cross(), "step": lambda: self.step(args.get("direction") or "forward", args.get("metres"), float(args.get("max_m") or STEP_MAX_M))}.get(name)
        if fn is None:
            return {"ok": False, "text": f"You cannot {name}."}
        return fn()
