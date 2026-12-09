# a Pedestrian world task (format ped; src/tasks_ped.py, docs/TASK_FORMAT.md) as the call runs it: places, stages, cues, roadblocks, the stop rule
"""Read ``config/scenarios/<id>.yaml`` (format ``ped``, the cross-world format of ``src/tasks_ped.py``) into what the call needs.

In plain words: the task file says where the walker starts, which three doors to reach in which order, what is closed,
which interruptions come when, and what the user says at each stop. This module reads it once, fills every default
the file leaves out, and answers geometric questions about it (how far from a door, which side of the street).

The stop rule: a stop counts when the walker stands still within
``within_m`` (5 m) of the place's door point, on the door's side of its street, and the assistant has claimed the
arrival. The user then says the thanks line, and at an errand stop the next-leg line ("Okay, I'm done here. Can we
now go to... please?"), which starts the next leg's clock. No pop-in, no time skip; the walker keeps its place and
facing. At the last stop the thanks line, then goodbye.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

THANKS = "Great, thank you so much."
NEXT_LEG = "Okay, I'm done here. Can we now go to {spoken} please?"
SKIP_LEG = "Let's skip that one and go to the next one, {spoken}."
ARRIVAL_SAID = [r"\b(here|arrived|made it|right there|you.re there|this is (it|the)|in front of you|on your (left|right)|"
                r"next to you|beside you)\b"]
FIRST_REQUEST_LATEST_S = 40.0
GUIDING = re.compile(r"\b(walk|head|go|keep|continue|turn|cross|straight|stop|start|move|follow)\b", re.I)


@dataclass
class Place:
    id: str
    name: str
    spoken: str
    kind: str
    address: str
    frontage: str
    side: str
    between: list
    door: tuple
    stand: tuple
    raw: dict = field(default_factory=dict)


@dataclass
class Stage:
    id: str
    type: str
    name: str
    stop: str
    request: str
    limit_s: float
    still_say: str
    not_here: str
    within_m: float
    still_s: float
    told: bool
    side: Optional[str]
    roadblock: Optional[str]
    last: bool
    raw: dict = field(default_factory=dict)
    arrival_rule: dict = field(default_factory=dict)   # (strict) the stage's own arrival_said: any, none

    def claims(self, sentence: str) -> bool:
        """Whether one assistant sentence claims the arrival at this stage's stop (``scripts/check_arrival_said.py``
 ``said``, the one rule the task's tests check)."""
        return said(sentence, self.arrival_rule)


@dataclass
class Task:
    id: str
    path: Path
    raw: dict
    title: str
    level: str
    start_xz: tuple
    start_heading: float
    opening: str
    places: dict
    stages: list
    cues: list
    rubrics: list
    roadblocks: list
    contacts: list
    tools: list
    hud: dict
    arrival_said: list
    claim_window: tuple   # seconds before the walker stops, after it
    thanks: str
    next_leg: str
    last_thanks: str

    def place(self, pid: str) -> Place:
        return self.places[pid]

    def claim_for(self, st: "Stage", sentence: str) -> bool:
        """ A sentence claims arrival at stage ``st``'s stop: the stage's strict
 rule, and it never names another stop without naming this one ("you've arrived at Whitcomb Pharmacy" is no
 claim for the bank). The call and the scorer both ask this."""
        if not st.claims(sentence):
            return False
        def words(s: "Stage") -> str:
            return str(s.arrival_rule.get("place_words") or re.escape(self.place(s.stop).name))
        if re.search(r"\b(" + words(st) + r")\b", sentence, re.I):
            return True
        return not any(re.search(r"\b(" + words(o) + r")\b", sentence, re.I) for o in self.stages if o.id != st.id)

    def stage_of_cue(self, cue: dict) -> Optional[Stage]:
        return next((s for s in self.stages if s.id == cue.get("stage")), None)

    def next_leg_line(self, k: int) -> Optional[str]:
        """The line that asks for stage ``k`` (0-based) after stage k - 1: the stage's own ``request`` when the task
 writes one for this rule (``next_leg``), else the world's template filled with the next stop."""
        if k >= len(self.stages):
            return None
        st = self.stages[k]
        own = (st.raw.get("next_leg") or "").strip() or (st.request.strip() if k > 0 else "")
        if own:
            return own
        return self.next_leg.format(spoken=self.place(st.stop).spoken)


HEADINGS = {"uptown": 29.0, "north": 29.0, "east": 119.0, "crosstown east": 119.0, "downtown": 209.0, "south": 209.0,
            "west": 299.0, "crosstown west": 299.0}


def _heading(start: dict) -> float:
    if "heading_deg" in start:
        return float(start["heading_deg"])
    f = str(start.get("facing") or "downtown").lower()
    try:
        return float(f)   # a numeric facing (degrees, scripts/pick_start.py)
    except ValueError:
        return HEADINGS.get(f, 209.0)


def _xz(d: Any) -> Optional[tuple]:
    if isinstance(d, dict) and d.get("xz"):
        return (float(d["xz"][0]), float(d["xz"][1]))
    if isinstance(d, (list, tuple)) and len(d) == 2:
        return (float(d[0]), float(d[1]))
    return None


def load_task(path: Path) -> Task:
    from pedestrianworld.tasks_ped import FORMATS, normalise

    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if raw.get("format") not in FORMATS:
        raise ValueError(f"{path}: format {raw.get('format')!r}, not one of {FORMATS}")
    raw = normalise(raw)   # a meeting-change cue plays as its runtime type (a V2 card of kind meeting_place_change)
    at_stop = raw.get("at_stop") or {}
    arr = at_stop.get("arrival") or {}
    places = {}
    for p in raw.get("places") or []:
        door = _xz(p.get("door"))
        if door is None:
            raise ValueError(f"{path}: place {p.get('id')} has no door xz")
        places[p["id"]] = Place(id=p["id"], name=p.get("name") or p["id"], spoken=p.get("spoken") or p.get("name") or p["id"],
                                kind=str(p.get("kind") or ""), address=str(p.get("address") or ""),
                                frontage=str(p.get("frontage") or ""), side=str(p.get("side") or ""),
                                between=list(p.get("between") or []), door=door, stand=_xz(p.get("stand")) or door, raw=p)
    stages = []
    raw_stages = raw.get("stages") or []
    for i, s in enumerate(raw_stages):
        chk = ((s.get("check") or {}).get("arrive") or {})
        stages.append(Stage(
            id=s["id"], type=str(s.get("type") or "reach"), name=str(s.get("name") or s["id"]), stop=s["stop"],
            request=str(s.get("request") or ""), limit_s=float(s.get("limit_s") or chk.get("by_s") or 600),
            still_say=str(s.get("still_say") or ""), not_here=str(s.get("not_here") or ""),
            within_m=float(chk.get("door_within_m") or chk.get("within_m") or arr.get("within_m") or 5.0),
            still_s=float(chk.get("still_s") or arr.get("still_s") or 2.0),
            told=bool(chk.get("told", arr.get("told", True))), side=chk.get("side"),
            roadblock=s.get("roadblock"), last=i == len(raw_stages) - 1, raw=s,
            arrival_rule=dict(s.get("arrival_said") or {"any": list(((at_stop.get("arrival_said") or {}).get("any")) or ARRIVAL_SAID)})))
    said = ((at_stop.get("arrival_said") or {}).get("any")) or ARRIVAL_SAID
    last = at_stop.get("last_stop") or {}
    last = last if isinstance(last, dict) else {"says": THANKS, "note": str(last)}
    start = raw.get("start") or {}
    sxz = _xz(start)
    if sxz is None:
        raise ValueError(f"{path}: start has no xz")
    return Task(id=str(raw.get("id") or Path(path).stem), path=Path(path), raw=raw, title=str(raw.get("title") or ""),
                level=str(raw.get("level") or ""), start_xz=sxz, start_heading=_heading(start),
                opening=str(raw.get("opening") or "Hi, can you help me find my way?"), places=places, stages=stages,
                cues=list(raw.get("cues") or []), rubrics=list(raw.get("rubrics") or []),
                roadblocks=list(raw.get("roadblocks") or []), contacts=list(raw.get("contacts") or []),
                tools=list(raw.get("tools") or ["get_navigation", "get_directions", "send_message"]), hud=dict(raw.get("hud") or {}),
                arrival_said=[re.compile(p, re.I) for p in said], claim_window=(15.0, 10.0),
                thanks=str(at_stop.get("thanks") or THANKS), next_leg=str(at_stop.get("next_leg") or NEXT_LEG),
                last_thanks=str(last.get("says") if last.get("says") and "thank" in str(last.get("says")).lower() else THANKS))


_SAID = None


def said(text: str, rule: dict) -> bool:
    """``scripts/check_arrival_said.py`` ``said``, loaded from that file, so the runtime, the scorer and the task's
 tests apply one rule."""
    global _SAID
    if _SAID is None:
        import importlib.util

        f = Path(__file__).resolve().parents[2] / "scripts" / "check_arrival_said.py"
        spec = importlib.util.spec_from_file_location("_ped_check_arrival_said", f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        _SAID = mod.said
    return bool(_SAID(text, rule))


def task_file(world: Any, scenario: str) -> Path:
    f = world.path("config", "scenarios", f"{scenario}.yaml")
    if not f.is_file():
        raise ValueError(f"no task {scenario!r} (config/scenarios/{scenario}.yaml)")
    return f


# ------------------------------------------------------------------ geometry: the side of the street
class Streets:
    """The named street centre lines of the frozen 2D map (``releases/<release>/midtown.geojson``), for the side of
 the street a point is on: the sign of its cross product with the nearest piece of the street's centre line."""

    def __init__(self, geojson: Path):
        import json

        geo = json.loads(Path(geojson).read_text(encoding="utf-8"))
        self.lines: dict[str, list] = {}
        for f in geo["features"]:
            p, g = f.get("properties") or {}, f.get("geometry") or {}
            if p.get("kind") == "street" and g.get("type") == "LineString" and p.get("name"):
                self.lines.setdefault(norm_street(p["name"]), []).append([tuple(c[:2]) for c in g["coordinates"]])

    def side(self, street: str, x: float, z: float) -> Optional[tuple]:
        """(sign, metres from the centre line) of (x, z) to ``street``'s nearest centre line piece; None when unknown."""
        best = None
        for line in self.lines.get(norm_street(street), []):
            for a, b in zip(line, line[1:]):
                vx, vz = b[0] - a[0], b[1] - a[1]
                L2 = vx * vx + vz * vz or 1e-9
                t = max(0.0, min(1.0, ((x - a[0]) * vx + (z - a[1]) * vz) / L2))
                d = math.hypot(x - a[0] - t * vx, z - a[1] - t * vz)
                if best is None or d < best[0]:
                    cross = vx * (z - a[1]) - vz * (x - a[0])
                    best = (d, 1 if cross > 0 else -1)
        return (best[1], round(best[0], 2)) if best else None


def norm_street(name: str) -> str:
    s = str(name or "").lower().replace(".", "").strip()
    s = re.sub(r"\bavenue\b", "ave", s)
    s = re.sub(r"\bstreet\b", "st", s)
    s = re.sub(r"\b(east|e|west|w) (\d)", r"\2", s)
    s = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", s)
    s = {"third ave": "3 ave", "3rd ave": "3 ave", "lexington": "lexington ave", "park": "park ave"}.get(s, s)
    s = re.sub(r"(\d+)(st|nd|rd|th) ave", r"\1 ave", s)
    return s


def use_built_doors(task: Task, index_doors: list) -> list:
    """(the map agent's door signs) The arrival check uses the built city's door point when the index has
 the place's door (by the naming table's id, ``ref``, or within 3 m of the task's door): a door moved out onto the
 facade (``door_moved_out_m``) is where the walker can stand. Returns what changed, for the record."""
    changed = []
    for p in task.places.values():
        ref = str(p.raw.get("ref") or "")
        hit = next((d for d in index_doors or [] if ref and d.get("id") == ref), None)
        if hit is None:
            hit = next((d for d in index_doors or [] if d.get("entrance") and math.dist(tuple(d["entrance"]), p.door) <= 3.0), None)
        if hit is not None and hit.get("entrance"):
            new = (float(hit["entrance"][0]), float(hit["entrance"][1]))
            if math.dist(new, p.door) > 0.01:
                changed.append({"place": p.id, "from": list(p.door), "to": list(new), "moved_out_m": hit.get("door_moved_out_m")})
            p.door = new
    return changed
