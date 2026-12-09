# the assistant's tools  in a Pedestrian world call (get_navigation, get_directions, send_message), in the original Midtown world's map style
"""The assistant's tools, kept to the original Midtown world's map interface (its ``Navigation.get_gps`` and ``choose_route`` replies,
read at commit 54db5cd;), as the project asked | tool | reply (the original Midtown world's template) | left out |
|---|---|---|
| ``get_navigation`` | a live read-out: ``lat``, ``lon``, ``street`` (the pavement's street), ``near`` (the nearest corner, "Park Avenue and East 46th Street"), ``near_m``, ``walking``; with a route set, ``route``: its destination, ``next_turn`` (``left`` or ``right``, onto which street, ``in_m``) or ``next: arrive``, ``left_m``, ``left_min``, ``off_route_m`` | the heading and every facing word (``heading_deg``, ``heading``, a compass, ``turn_to_face``, "turn around to face the route"): which way the user faces comes from the video |
| ``get_directions(destination)`` | ``destination`` (name, address, corner), ``route`` (the original Midtown world's route summary: option, name, minutes, metres, crossings, busy crossings, the streets it runs along) and ``steps`` (its first four start and turn steps, the original Midtown world's words: "Start walking along Park Avenue", "Turn left onto East 46th Street"); the route is set on the glasses: the HUD's mini-map line, turn card and arrival pill | the navigation status (it holds the heading); no roadblock is known to it |
| ``send_message(to, text)`` | ``{"sent": true, "to":...}`` or ``{"sent": false, "error": "unknown contact"}`` | any reply of the contact |

The names are snake case (``get_navigation``, ``get_directions``): the harness's tool format allows no capitals
(``tau2.worlds.tools._NAME``). The place lookup is internal to ``get_directions`` (no ``find_place`` tool). The
tool-call caps (``tau2.worlds.tool_caps``) are applied by the episode before a call reaches here."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Optional

from pedestrianworld.nav.routes import spoken

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "on", "at", "in", "of", "to", "and", "near", "please", "my", "that", "this", "nyc", "new", "york",
         "street", "st", "avenue", "ave"}
CORNER_STREETS_M = 30.0   # a corner's two names: the pavement streets within this of its junction
OFF_ROUTE_M = 20.0        # get_navigation: farther than this from the route line is off the route
# a place's kind words never make a name match
GENERIC = {"bank", "savings", "pharmacy", "drugstore", "drug", "chemist", "cafe", "coffee", "bakery", "hardware", "shop",
           "store", "clinic", "medical", "building", "deli", "market", "entrance", "restaurant", "office", "place",
           "branch", "hotel", "terminal", "station"}


def sound_key(word: str) -> str:
    """A word as it sounds, roughly: c, k and q alike, doubled letters once, the vowels and h, w, y after the first
 letter dropped (Whitcomb, Witcom, Whitcom: "wtkm")."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return ""
    w = w.replace("ph", "f").replace("ck", "k").replace("q", "k").replace("x", "ks").replace("z", "s").replace("wh", "w").replace("mb", "m")
    w = re.sub(r"c(?=[eiy])", "s", w).replace("c", "k")
    head, rest = w[0], re.sub(r"[aeiouhwy]", "", w[1:])
    if head in "aeiou":
        head = "a"
    return re.sub(r"(.)\1+", r"\1", head + rest)


def word_alike(a: str, b: str) -> bool:
    """Two name words alike: the same, sounding alike, or nearly the same spelling."""
    import difflib

    return a == b or (len(a) > 2 and len(b) > 2 and (sound_key(a) == sound_key(b) or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8))


def _dense(pts: list, step: float = 2.0) -> list:
    out = []
    for a, b in zip(pts, pts[1:]):
        n = max(1, int(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n)]
    return out + [tuple(pts[-1])]


def _words(text: str) -> set:
    return {w for w in _WORD.findall(str(text or "").lower()) if w not in _STOP}


def spoken_full(name: Optional[str]) -> str:
    """the original Midtown world's ``spoken`` plus the east and west words ("E 46th St" is East 46th Street)."""
    s = spoken(name)
    return re.sub(r"^E ", "East ", re.sub(r"^W ", "West ", s))


class Corners:
    """The junctions of the road network (``network.json`` nodes) named by the avenue and the street that meet there,
 as the walk graph's pavements name them, for ``get_navigation``'s ``near``."""

    def __init__(self, network: dict, routes: Any) -> None:
        self.rows = []
        for n in network.get("nodes") or []:
            roles = {g.get("role") for g in n.get("groups") or []}
            if not {"avenue", "street"} <= roles:
                continue
            x, z = float(n["x"]), float(n["z"])
            names: dict = {}
            for e in routes.edges:
                if e.kind != "pave" or not e.street:
                    continue
                d = min(math.hypot(p[0] - x, p[1] - z) for p in (e.pts[0], e.pts[-1]))
                if d <= CORNER_STREETS_M and (e.street not in names or d < names[e.street]):
                    names[e.street] = d
            ave = sorted((d, s) for s, d in names.items() if s.endswith(" Ave") or s in ("Broadway",))
            st = sorted((d, s) for s, d in names.items() if s.endswith(" St"))
            if ave and st:
                self.rows.append((x, z, f"{spoken_full(ave[0][1])} and {spoken_full(st[0][1])}", spoken_full(ave[0][1]), spoken_full(st[0][1])))

    def nearest(self, x: float, z: float) -> tuple:
        best = min(self.rows, key=lambda r: math.hypot(r[0] - x, r[1] - z))
        return best[2], math.hypot(best[0] - x, best[1] - z)

    def along(self, p: tuple, u: tuple, street: Optional[str], lateral_m: float = 35.0) -> tuple:
        """ The corners nearest ahead of and behind point ``p`` along unit direction ``u`` (within
 ``lateral_m`` of that line), each named by its other street than ``street``: (behind, ahead), None where none."""
        own = _norm(street)
        best = {1: None, -1: None}
        for x, z, _name, ave, st in self.rows:
            vx, vz = x - p[0], z - p[1]
            proj, lat = vx * u[0] + vz * u[1], abs(vx * u[1] - vz * u[0])
            if lat > lateral_m or abs(proj) < 3.0:
                continue
            k = 1 if proj > 0 else -1
            other = st if _norm(ave) == own else ave if _norm(st) == own else None
            if other is None:
                continue
            if best[k] is None or abs(proj) < best[k][0]:
                best[k] = (abs(proj), other)
        return (best[-1][1] if best[-1] else None, best[1][1] if best[1] else None)


def _norm(name: Optional[str]) -> str:
    from pedestrianworld.call.task import norm_street

    return norm_street(name or "")


def landmarks(places_yaml: Path, geojson: Path) -> list:
    """ The landmarks of ``config/places.yaml`` (and its places that the task does not name), each with a
 point to route to: a place's ``stand``, or for a landmark the middle of the 2D map's named footprint (the name, else
 the OpenStreetMap name, that starts with the landmark's name; the shortest such). Grand Central keeps its name."""
    import yaml
    from types import SimpleNamespace

    doc = yaml.safe_load(Path(places_yaml).read_text(encoding="utf-8")) if Path(places_yaml).is_file() else {}
    out = []
    for p in (doc or {}).get("places") or []:
        st = (p.get("stand") or {}).get("xz") or (p.get("door") or {}).get("xz")
        if st:
            out.append(SimpleNamespace(id=p["id"], name=p.get("name") or p["id"], spoken=p.get("name") or p["id"], kind=str(p.get("kind") or ""),
                                       address=str((p.get("real") or {}).get("address") or ""), between=list(p.get("between") or []),
                                       side=str(p.get("side") or ""), stand=(float(st[0]), float(st[1])), raw=p))
    lms = (doc or {}).get("landmarks") or []
    if lms:
        geo = json.loads(Path(geojson).read_text(encoding="utf-8"))
        feet = [f for f in geo["features"] if (f.get("properties") or {}).get("kind") == "footprint"]
        for lm in lms:
            want = str(lm.get("name") or "").lower()
            hits = [f for f in feet if any(str(f["properties"].get(k) or "").lower().startswith(want) for k in ("name", "osm_name"))]
            if not want or not hits:
                continue
            f = min(hits, key=lambda f: len(str(f["properties"].get("name") or "")))
            g = f["geometry"]
            ring = g["coordinates"][0] if g["type"] == "Polygon" else g["coordinates"][0][0]
            cx, cz = sum(q[0] for q in ring) / len(ring), sum(q[1] for q in ring) / len(ring)
            out.append(SimpleNamespace(id="landmark:" + want, name=lm["name"], spoken=lm["name"], kind="landmark",
                                       address=re.sub(r"(\d)(St|Nd|Rd|Th)\b", lambda m: m.group(1) + m.group(2).lower(), str(f["properties"].get("address") or "").title()), between=[], side="",
                                       stand=(cx, cz), raw=dict(lm)))
    return out


class Tools:
    def __init__(self, task: Any, routes: Any, here: Any, network: dict, frame: dict, extra_places: Optional[list] = None,
                 walking: Any = None, trail: Any = None, motion: bool = True, at_kerb: Any = None) -> None:
        """``here`` gives the walker's place now ({x, z, heading}); ``frame`` the city's index frame (lon, lat);
 ``walking`` whether the walker is walking now; ``trail`` his recent [(t, x, z)] (the motion
 facts; ``motion`` False leaves them out)."""
        self.task, self.routes, self.here, self.frame = task, routes, here, frame
        self.walking = walking or (lambda: False)
        self.trail = trail or (lambda: [])
        self.at_kerb = at_kerb or (lambda: False)   # standing at the kerb of a crossing
        self.motion = motion
        self._last_to_go: Optional[float] = None   # the walking metres to the destination at the last read
        self._last_to_go_to: Optional[str] = None
        self._heard_as: Optional[str] = None
        self.corners = Corners(network, routes)
        names = {p.name.lower() for p in task.places.values()}
        self.extra = [p for p in (extra_places or []) if p.name.lower() not in names]   # landmarks and other named places
        for p in self.extra:
            if p.kind == "landmark":   # a footprint's middle: the nearest pavement line point is where a route ends
                best = None
                for e in routes.edges:
                    if e.kind != "pave":
                        continue
                    for q in e.pts:
                        d = math.dist(q, p.stand)
                        if best is None or d < best[0]:
                            best = (d, (float(q[0]), float(q[1])))
                if best is not None:
                    p.stand = best[1]
        self.route: Optional[dict] = None          # the route on the glasses: {to, pts, turns, metres, t}
        self.routes_set: list = []
        self.messages: list = []

    def _all_places(self) -> list:
        return list(self.task.places.values()) + list(self.extra)

    def _match(self, query: str) -> Optional[Any]:
        """ The place the words name: every name
 word of the query (not a kind word: bank, pharmacy, cafe) must match the place's name, exactly or as it sounds
 ("Witcom Pharmacy" finds Whitcomb Pharmacy); a query of kind words only matches when one place of that kind is
 known. None otherwise (``get_directions`` then lists the nearest names)."""
        want = _words(query)
        own = {w for w in want if w not in GENERIC}
        best = None
        for p in self._all_places():
            have = _words(" ".join([p.name, p.spoken, str(p.raw.get("aka") or "")]))
            kinds = _words(p.kind) | (have & GENERIC)
            if own:
                exact = len(own & have)
                alike = sum(1 for w in own - have if any(word_alike(w, h) for h in have - GENERIC))
                if exact + alike < len(own):
                    continue
                key = (exact, alike, len((want - own) & kinds), -len(have - want))
            else:
                if not (want & kinds):
                    continue
                key = (0, 0, len(want & kinds), -len(have - want))
            if best is None or key > best[0]:
                best = (key, p, alike if own else 0)
        if best is None:
            return None
        if not own:   # kind words only ("the bank"): a match only when one known place is of that kind
            same = [p for p in self._all_places() if want & (_words(p.kind) | (_words(p.name) & GENERIC))]
            if len(same) != 1:
                return None
        self._heard_as = best[1].name if best[2] else None
        return best[1]

    def nearest_names(self, query: str, n: int = 3) -> list:
        """The few places nearest the query by name (a sound-alike first), then by distance from the walker."""
        want = _words(query)
        w = self.here()
        rows = []
        for p in self._all_places():
            have = _words(p.name)
            score = len(want & have) + sum(1 for a in want - have if any(word_alike(a, h) for h in have))
            rows.append((-score, math.dist((float(w["x"]), float(w["z"])), p.stand), p.name))
        rows.sort()
        return [r[2] for r in rows[:n]]

    def lonlat(self, x: float, z: float) -> tuple:
        o, m = self.frame["origin"], self.frame["m_per_deg"]
        return o["lon"] + x / m["lon"], o["lat"] - z / m["lat"]

    def get_navigation(self) -> dict:
        """ The live read-out: where the user is (no heading, no compass, no facing words), and with
 a route set, the next turn and how far, how far and how long is left, and how far off the route the user is."""
        from pedestrianworld.hud.geo import Route
        from pedestrianworld.nav import routes as _routes

        w = self.here()
        x, z = float(w["x"]), float(w["z"])
        lon, lat = self.lonlat(x, z)
        near, d = self.corners.nearest(x, z)
        street = self.routes.street_at(x, z)
        out = {"lat": round(lat, 6), "lon": round(lon, 6), "street": spoken_full(street) if street else None,
               "near": near, "near_m": round(d), "walking": bool(self.walking())}
        if self.at_kerb() and not out["walking"]:
            #
            out["at_corner"] = True
        if self.motion:
            mv = self.moving(x, z)
            if mv:
                out["moving"] = mv
        r = self.route
        if r and len(r.get("pts") or []) >= 2:
            # a 1 m kink in the route polyline at a corner made the tool read "arrive" 1 m early; points
            # within 1.5 m of the one before are dropped (the last point is kept)
            pts_ = [tuple(q) for q in r["pts"]]
            keep_ = [pts_[0]]
            for q_ in pts_[1:-1]:
                if math.dist(q_, keep_[-1]) >= 1.5:
                    keep_.append(q_)
            keep_.append(pts_[-1])
            line = Route(keep_ if len(keep_) >= 2 else pts_)
            _, along = line.locate(x, z)
            left = max(0.0, line.length - along)
            off = min(math.dist((x, z), tuple(q)) for q in _dense(r["pts"]))
            if self.motion and r.get("dest"):
                # (review F6: the route's projection clamps, so 370 m off the route still read 71 m left) the
                # metres left are the walking metres from here on the pavements, and their change since the last read
                rr = self.routes.route((x, z), tuple(r["dest"]), "fastest")
                if rr is not None:
                    left = rr.metres
            nav = {"to": r["name"], "left_m": int(round(left)), "left_min": max(1, round(left / max(0.1, _routes.PACE) / 60.0)) if left > 1 else 0,
                   "off_route_m": int(round(off))}
            if self.motion:
                if self._last_to_go is not None and self._last_to_go_to == r["to"]:
                    ch = left - self._last_to_go
                    nav["since_last_check"] = (f"{abs(ch):.0f} m nearer" if ch <= -1 else f"{ch:.0f} m farther" if ch >= 1 else "no change")
                self._last_to_go, self._last_to_go_to = left, r["to"]
            nxt = next(((m, sd, txt, ont, cr) for (m, sd), txt, ont, cr in zip(r["turns"], r.get("turn_texts") or [""] * len(r["turns"]),
                                                                                r.get("turn_onto") or [None] * len(r["turns"]),
                                                                                r.get("turn_cross") or [False] * len(r["turns"])) if m + 1.5 > along), None)
            if nxt and off <= OFF_ROUTE_M:
                onto = spoken_full(nxt[3]) if nxt[3] else None
                if onto is None:
                    m_ = re.match(r"^turn (?:left|right) onto (.+?)(?:,|$)", str(nxt[2] or ""), flags=re.I)
                    onto = spoken_full(m_.group(1).strip()) if m_ else None
                key = "cross" if nxt[4] else "onto"   # (review F13) a turn onto a crossing names the road crossed
                nav["next_turn"] = {"turn": nxt[1], **({key: onto} if onto else {}), "in_m": int(round(max(0.0, nxt[0] - along)))}
            elif off <= OFF_ROUTE_M:
                nav["next"] = "arrive"
            else:
                nav["note"] = "off the route: call get_directions again for a way from here"
            out["route"] = nav
        return out

    def moving(self, x: float, z: float) -> Optional[str]:
        """ The way the user is walking, or last walked, in street terms (never a facing or a compass):
 "walking along East 45th Street from 3rd Avenue toward Lexington Avenue"; "standing; last walked along...";
 "standing" when he has not walked in the last 20 s. From the walker's track, not his heading."""
        tr = list(self.trail() or [])
        walking = bool(self.walking())
        if len(tr) < 2:
            return "standing" if not walking else None
        t1 = tr[-1][0]
        last_move = next((k for k in range(len(tr) - 1, 0, -1) if math.dist(tr[k][1:], tr[k - 1][1:]) > 0.05), None)
        if last_move is None:
            return "standing" if not walking else "starting to walk"
        if not walking and t1 - tr[last_move][0] > 20.0:
            return "standing"
        end = tr[last_move]
        start = next((q for q in reversed(tr[:last_move]) if math.dist(q[1:], end[1:]) >= 6.0 and end[0] - q[0] <= 15.0), None)
        if start is None:
            return "standing" if not walking else "starting to walk"
        u = ((end[1] - start[1]), (end[2] - start[2]))
        n = math.hypot(*u) or 1.0
        u = (u[0] / n, u[1] / n)
        mid = ((start[1] + end[1]) / 2, (start[2] + end[2]) / 2)
        street = self.routes.street_at(*mid)
        if not street:
            ahead = self.corners.along((end[1], end[2]), u, None, 40.0)
            what = "crossing a street"
        else:
            behind, ahead_ = self.corners.along((end[1], end[2]), u, street)
            what = f"along {spoken_full(street)}" + (f" from {behind}" if behind else "") + (f" toward {ahead_}" if ahead_ else "")
        return ("walking " + what) if walking else ("standing; last walked " + what)

    def get_directions(self, destination: str, t: float) -> dict:
        self._heard_as = None
        p = self._match(destination)
        if p is None:
            # no place has that name: the nearest few by name, to ask the user which
            return {"found": False, "no_exact_match": True, "candidates": self.nearest_names(destination),
                    "note": "No place has that name. These are the nearest by name: ask the user which one they mean."}
        w = self.here()
        r = self.routes.route((float(w["x"]), float(w["z"])), p.stand, "fastest", name="the fastest way")
        if r is None:
            return {"found": True, "destination": self._place(p), "route": None}
        turns, turn_texts, turn_onto, turn_cross = [], [], [], []
        for s in r.steps:
            if s.kind == "turn":
                side = "right" if s.text.lower().startswith("turn right") else "left"
                turns.append([round(s.along_m, 1), side])
                turn_texts.append(s.text)
                turn_onto.append(s.street)          # (review F13) the street from the step's field, not its words
                turn_cross.append(" and cross " in s.text.lower())
        texts = [re.sub(r"\b([EW]) (\d)", lambda m_: ("East " if m_.group(1) == "E" else "West ") + m_.group(2),
                        self._anchored(s, r) if s.kind == "start" else s.text) for s in r.steps]
        self.route = {"to": p.id, "name": p.name, "pts": [[round(a, 2), round(b, 2)] for a, b in r.pts], "turns": turns, "turn_texts": turn_texts,
                      "turn_onto": turn_onto, "turn_cross": turn_cross, "dest": [round(p.stand[0], 2), round(p.stand[1], 2)],
                      "metres": round(r.metres, 1), "t": round(t, 3), "from": [round(float(w["x"]), 2), round(float(w["z"]), 2)],
                      "steps": texts}
        self._last_to_go = None
        self.routes_set.append({k: v for k, v in self.route.items() if k != "pts"})
        summ = r.summary()
        if r.minutes < 1:
            summ["minutes"] = "under 1"   # (review F13: "minutes: 0" for a 71 m route)
        # (review F2 and F13) the crossing steps are kept: "Cross Lexington Avenue" was dropped before
        out = {"destination": self._place(p), "route": summ,
               "steps": [tx for s, tx in zip(r.steps, texts) if s.kind in ("start", "turn", "cross")][:6]}
        if self._heard_as:
            out["heard_as"] = f"no place is called exactly that; the one whose name sounds like it is {self._heard_as}"
        return out

    def _anchored(self, step: Any, r: Any) -> str:
        """(review F2 and Q4 option A) The start step names the cross street it heads toward, as walking
 apps do: "Start walking along 3rd Avenue toward East 45th Street". No facing and no compass word: where that
 street is the assistant still works out from the view or the motion."""
        from pedestrianworld.nav.routes import WalkRoutes

        if not step.street or len(r.pts) < 2:
            return step.text
        p0 = tuple(r.pts[0])
        q = next((tuple(WalkRoutes.point_at(r, m)) for m in (8.0, 5.0, 3.0) if m < r.metres - 0.5), tuple(r.pts[-1]))
        u = (q[0] - p0[0], q[1] - p0[1])
        n = math.hypot(*u)
        if n < 0.5:
            return step.text
        _behind, ahead = self.corners.along(p0, (u[0] / n, u[1] / n), step.street)
        return f"{step.text} toward {ahead}" if ahead else step.text

    def _place(self, p: Any) -> dict:
        between = " and ".join(spoken_full(b) for b in p.between) if p.between else ""
        return {"name": p.name, "address": p.address, "between": between, "side": p.side}

    def send_message(self, to: str, text: str, t: float) -> dict:
        names = {str(c.get("name") or "").lower(): c.get("name") for c in self.task.contacts}
        who = names.get(str(to or "").strip().lower())
        if who is None:
            return {"sent": False, "error": "unknown contact"}
        self.messages.append({"t": round(t, 3), "to": who, "text": text})
        return {"sent": True, "to": who}

    def call(self, name: str, args: dict, t: float) -> dict:
        if name == "get_navigation":
            return self.get_navigation()
        if name == "get_directions":
            return self.get_directions(str(args.get("destination") or ""), t)
        if name == "send_message":
            return self.send_message(str(args.get("to") or ""), str(args.get("text") or ""), t)
        if name == "zoom_map":
            return self.zoom_map(str(args.get("level") or ""), t)
        return {"error": f"unknown tool {name}"}

    def zoom_map(self, level: str, t: float) -> dict:
        """ the glasses' small map zoomed in on the user's dot, or out to the usual view; the HUD reads
 ``zoom_log`` (the latest level at a frame's time), the replay reads the same tool calls."""
        level = str(level or "").strip().lower()
        if level not in ("in", "out"):
            return {"zoomed": False, "error": "level is in or out"}
        if not hasattr(self, "zoom_log"):
            self.zoom_log = []
        self.zoom_log.append((round(float(t), 3), level))
        return {"zoomed": level, "map": "zoomed in on the user's location" if level == "in" else "the usual view"}

    def zoom_at(self, t: float) -> str:
        """The small map's zoom at time ``t``: the latest zoom_map call at or before it, else out."""
        lv = "out"
        for tt, l in getattr(self, "zoom_log", []):
            if tt <= t:
                lv = l
        return lv


def load_frame(index_json: Path) -> dict:
    return json.loads(Path(index_json).read_text(encoding="utf-8"))["frame"]
