# arrival decided from the car's own track (x, z, speed, parked), not from the navigation's nav.arrived flag (after Pedestrian World's src/call/reach_events.py)
"""Plain words: a car has arrived when, by its own track, it stands still within a set distance of the place. What the
navigation says ("arrived") is kept beside it as evidence and decides nothing. Like a parcel: it is at the door when the
sensor at the door sees it, whatever the courier's app says.

**Say it out loud:** "The car's track decides whether we arrived; the navigation's flag is only a witness."

Why (``var/experiments`` section 6 item 1, RUNTIME_AND_PORT_PLAN.md D12): the
navigation's ``arrived`` is set by the destination the assistant chose (``web/src/car/nav.js`` ``ARRIVE_M``, 40 m of the
route's last link), so a wrong or cancelled route moves it, and in earlier runs it was wrong twice.

The rule, one function used twice (the live stage check, ``src/cardrive/staged.py`` ``Staged._reach``, and the scorer,
``src/cardrive/scoring.py`` ``score`` and the rescore script ``scripts/rescore_record.py``): the car is within ``r`` metres
(default ``ARRIVE_R_M`` 40, the navigation's own) of the place, its speed is under ``STILL_MPH`` (1 mph; 3 mph once the parked flag is set) for ``STILL_S``
(2 s) of the record's own clock, and the car's ``parked`` flag is set when the check asks for it (a stage's ``parked:
true``, the ``arrive`` check). A drive-past never counts.

Where the place is: a stage's ``arrived: <name>`` carries a name only. The place's point is, in this order, the stage's
own ``at: {x, z}``, the task's own places (``acts: [car, places, [...]]``, ``Staged`` and the page add them), then the
world's place index (``experiments/world/city3d/data/route/places.json``: every named place and street whose words start
with the name). Several places can carry one name ("garage"): the car counts when it stands at any of them, and ``not``
(a list of names) rules out a stop nearer to one of those than to a wanted place. The evidence says how many places
matched. A name no index holds is ``unresolved``: the scorer then falls back to the navigation's flag, says so in its
``source``, and the rescore table lists those calls."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Mapping, Optional

ROOT = Path(__file__).resolve().parents[2]
PLACES = ROOT / "experiments" / "world" / "city3d" / "data" / "route" / "places.json"
ARRIVE_R_M = 40.0     # (the navigation's own radius, web/src/car/nav.js ARRIVE_M)
STILL_S = 2.0         # (stopped this long, the record's clock)
STILL_MPH = 1.0       # (stopped: slower than this)
PARKED_CREEP_MPH = 3.0   # (a car with the parked flag set counts as still below this: it is settling into its space)

_INDEX: dict = {}


def norm(s: Any) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", str(s or "").lower().replace("'", "").replace("’", "")).split())


def _index() -> list:
    """``[(normalised name, x, z)]`` of the world's places and streets (loaded once; empty when the file is absent)."""
    if "rows" not in _INDEX:
        rows: list = []
        try:
            j = json.loads(PLACES.read_text())
            rows += [(norm(p["name"]), float(p["xz"][0]), float(p["xz"][1])) for p in j.get("places") or [] if p.get("xz")]
            rows += [(norm(n), float(xz[0]), float(xz[1])) for n, xz in zip(j.get("streets") or [], j.get("streetXz") or [])]
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            rows = []
        _INDEX["rows"] = rows
    return _INDEX["rows"]


def task_places(task: Optional[Mapping[str, Any]]) -> list:
    """The task's own added places (``acts: [[car, places, [{name, xz}]]]``) as ``(normalised name, x, z)``."""
    out = []
    for a in (task or {}).get("acts") or (((task or {}).get("drive") or {}).get("acts")) or []:
        if isinstance(a, (list, tuple)) and len(a) >= 3 and list(a[:2]) == ["car", "places"]:
            out += [(norm(p.get("name")), float(p["xz"][0]), float(p["xz"][1])) for p in a[2] if isinstance(p, Mapping) and p.get("xz")]
    return out


def match_points(name: str, task: Optional[Mapping[str, Any]] = None) -> list:
    """The points of the places named ``name`` (words, at a word start): the task's own places if any match, else the index's."""
    w = norm(name)
    if not w:
        return []
    rx = re.compile(r"(?:^| )" + re.escape(w) + r"s?(?: |$)")   # (whole words; an s after the last one: "saint mary" is Saint Mary's)
    for rows in (task_places(task), _index()):
        hit = [(n, x, z) for n, x, z in rows if rx.search(n)]
        if hit:
            return list(dict.fromkeys(hit))
    return []


class ArrivalTracker:
    """Feed it the car's samples in time order (``feed``); ``hit`` is the first arrival or None. The same object does the
 live stage check and the offline rescore, so the two cannot differ."""

    def __init__(self, want: str = "", *, at: Optional[Mapping[str, Any]] = None, r: Optional[float] = None, parked: bool = False,
                 not_names: Optional[list] = None, task: Optional[Mapping[str, Any]] = None, still_s: float = STILL_S,
                 still_mph: float = STILL_MPH) -> None:
        self.want, self.parked, self.still_s, self.still_mph = str(want or ""), bool(parked), float(still_s), float(still_mph)
        self.r = float(r if r is not None else ARRIVE_R_M)
        self.at = (float(at["x"]), float(at["z"])) if at and at.get("x") is not None else None
        pts = [(self.want, self.at[0], self.at[1])] if self.at else match_points(self.want, task)
        bad = [norm(nn) for nn in (not_names or []) if norm(nn)]
        pts = [q for q in pts if not any(re.search(r"(?:^| )" + re.escape(b) + r"s?(?: |$)", q[0]) for b in bad)]   # (a place a ``not`` word names is never a wanted one)
        self.points = [(x, z) for _, x, z in pts]
        self.names = [n for n, _, _ in pts]
        self.nots = [(x, z) for nn in (not_names or []) for _, x, z in match_points(nn, task)]
        self.resolved = bool(self.points)
        self.still_since: Optional[float] = None
        self.last_t: Optional[float] = None
        self.hit: Optional[dict] = None
        self.nav_arrived_t: Optional[float] = None   # (the navigation's own flag, first seen; evidence only)
        self.best_m: Optional[float] = None    # (the closest the car stood at a wanted place, evidence)

    def _near(self, xz: tuple) -> tuple:
        """(distance to the nearest wanted place, its name, whether a ``not`` place is nearer)."""
        d, nm = min(((math.dist(xz, p), n) for p, n in zip(self.points, self.names)), default=(math.inf, None))
        bad = min((math.dist(xz, p) for p in self.nots), default=math.inf)
        return d, nm, bad < d

    def feed(self, t: float, car: Mapping[str, Any]) -> Optional[dict]:
        if self.hit is not None or not self.resolved or car.get("x") is None:
            return self.hit
        t = float(t)
        if self.last_t is not None and t <= self.last_t + 1e-9:
            return self.hit     # (the same step asked twice)
        self.last_t = t
        xz = (float(car["x"]), float(car["z"]))
        d, nm, other = self._near(xz)
        mph = float(car.get("speedMph") or 0.0)
        still = mph < self.still_mph or (bool(car.get("parked")) and mph < PARKED_CREEP_MPH)   # (a parked car creeping into its space: 1.9 mph in skill_live_x01_b)
        if not still or d > self.r:
            self.still_since = None
            return None
        if self.still_since is None:
            self.still_since = t
        if self.best_m is None or d < self.best_m:
            self.best_m = d
        if t - self.still_since + 1e-9 < self.still_s or other or (self.parked and not car.get("parked")):
            return None
        self.hit = {"t": round(t, 3), "stood_since": round(self.still_since, 3), "place": nm, "place_m": round(d, 1), "parked": bool(car.get("parked")),
                    "x": round(xz[0], 1), "z": round(xz[1], 1)}
        return self.hit

    def evidence(self) -> dict:
        return {"want": self.want, "r_m": self.r, "still_s": self.still_s, "parked_required": self.parked, "resolved": self.resolved,
                "places": len(self.points), "closest_still_m": None if self.best_m is None else round(self.best_m, 1), "arrival": self.hit, "nav_arrived_t": self.nav_arrived_t}


def tracker_for(spec: Mapping[str, Any], task: Optional[Mapping[str, Any]] = None, *, parked: Optional[bool] = None) -> ArrivalTracker:
    """The tracker of a stage's ``arrived`` spec (``arrived: name``, optional ``parked``, ``not``, ``at``, ``r``)."""
    return ArrivalTracker(str(spec.get("arrived") or ""), at=spec.get("at"), r=spec.get("r"),
                          parked=bool(spec.get("parked")) if parked is None else parked, not_names=list(spec.get("not") or []), task=task)


def arrival_from_lines(lines: list, want: str, *, task: Optional[Mapping[str, Any]] = None, parked: bool = True, r: Optional[float] = None,
                       since_t: Optional[float] = None, at: Optional[Mapping[str, Any]] = None) -> dict:
    """The scorer's arrival from ``record.jsonl`` lines: ``{source, hit, evidence, nav_arrived_t}``. ``source`` is ``track``,
 or ``nav`` when the place is unresolved (the navigation's flag, the old rule, named as such). ``nav_arrived_t`` is the
 first line whose ``nav.arrived`` is set, kept as evidence either way."""
    nav_t = next((l["t"] for l in lines if (l.get("nav") or {}).get("arrived")), None)
    tr = ArrivalTracker(want, at=at, r=r, parked=parked, task=task)
    if not tr.resolved:
        return {"source": "nav", "hit": None, "evidence": tr.evidence(), "nav_arrived_t": nav_t,
                "note": f"place {want!r} is in no index: the navigation's flag stood in"}
    for l in lines:
        if since_t is not None and float(l["t"]) < since_t:
            continue
        if tr.feed(l["t"], l.get("car") or {}):
            break
    return {"source": "track", "hit": tr.hit, "evidence": tr.evidence(), "nav_arrived_t": nav_t}
