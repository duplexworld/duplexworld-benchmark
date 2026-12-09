# C05, the real bridges built to their published figures: their decks' heights and their structures
"""``plan(roads, dem, facts, max_grade)`` reads which of the frozen map's roads make each real bridge
(``config/bridges.yaml``: the OSM ways of its decks, by id) and gives each its axis, its decks' published heights and
where its towers, piers and anchorages stand. Then:

- ``Plan.pin(seq, xz)`` is the published height of a deck road's vertices (NaN off the bridge) and ``Plan.floor``
 where a height is only a floor, for the level solver (``levels.solve``), so the roads, the cars and the walk
 network ride the decks at their real heights; ``Plan.snap`` lays stacked decks on one line (OSM draws the Bay
 Bridge's two decks a few metres apart, in life one is over the other) with their published widths; and
 ``Plan.approaches`` hands the solver the streets joined to the decks' ends, so they ramp down from them;
- ``Plan.pieces`` places every kit piece (``bridge_kit``) of every bridge: towers, cables, suspenders, trusses,
 girders, piers, trestles, leaves and counterweights, arches, written as ``data/bridges.json`` for the page
 (``web/src/real/layers/bridges.js``), with each bridge's towers, figures and review views (``named``).

Every figure comes from ``docs/research/bridges.md`` (``facts.load``), each with its source; where a bridge needs a
size no source gives (a leg's taper, a strut's depth), it is ours and says so where it is used.

The map has no OSM tower or support features for these bridges (the frozen release keeps none), so each tower, pier
and anchorage stands where the published span lengths put it along the deck's line, from a reference point named
in ``config/bridges.yaml`` (recorded in ``docs/research/bridges.md``).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import yaml

from . import bay_bridge, historic_bridges, low_bridges
from .bridge_kit import EYE, Bridge, Pieces
from .facts import Facts

# each builder named in config/bridges.yaml: (its spec, the roads by OSM id, the DEM, the facts) -> [Bridge]
BUILDERS = {**bay_bridge.BUILDERS, **low_bridges.BUILDERS, **historic_bridges.BUILDERS}

CONFIG = Path(__file__).resolve().parents[2] / "config" / "bridges.yaml"
SNAP_EASE = 30.0     # a snapped deck eases back to the map's line over this many metres at each end (ours)
APPROACH_M = 250.0   # how far out from a deck's end its joined streets join the solver (ours)


class Plan:
    def __init__(self, bridges: list[Bridge]):
        self.bridges = bridges
        # a road may be two bridges' deck over different stretches (the east span's eastbound deck runs on from the
        # island's transition structure)
        self.decks: dict = {}
        for b in bridges:
            for d in b.decks:
                self.decks.setdefault(d.seq, []).append((b, d))

    def _cover(self, seq: int, xz: np.ndarray, soft: bool) -> np.ndarray:
        """The heights of a road's vertices its decks give, exact ones (``soft`` false) or floors (true); NaN where
 none does."""
        out = np.full(len(xz), np.nan)
        for b, d in self.decks.get(seq, []):
            s = (d.axis or b.axis).project(xz[:, 0], xz[:, 1])
            on = (s >= d.span[0]) & (s <= d.span[1]) & np.isnan(out)
            low = np.zeros(len(s), dtype=bool) if d.floor is None else (s >= d.floor[0]) & (s <= d.floor[1])
            pick = on & (low if soft else ~low)
            h = np.asarray(d.height(s[pick]), dtype=np.float64)
            if d.ground is not None and pick.any():
                h = np.maximum(h, d.ground(xz[pick, 0], xz[pick, 1]))
            out[pick] = h
        return out

    def pin(self, seq: int, xz: np.ndarray) -> np.ndarray:
        """A deck road's published heights where they are exact (NaN elsewhere), for ``levels.solve``."""
        return self._cover(seq, xz, soft=False)

    def floor(self, seq: int, xz: np.ndarray) -> np.ndarray:
        """A deck road's published heights where they are only a floor (-inf elsewhere): the skyway's grade down to
 the touchdown, which the solver may lift over what the touchdown crosses."""
        out = self._cover(seq, xz, soft=True)
        out[np.isnan(out)] = -np.inf
        return out

    def snap(self, seq: int, xz: np.ndarray) -> tuple[np.ndarray, float | None]:
        """A deck road's vertices laid on its bridge's axis at the deck's offset (where it is on the bridge), easing
 back to the map's own line over the last ``SNAP_EASE`` metres at each end, so the road still meets the roads
 joined to it; and its published width. Any other road unchanged."""
        hit = [(b, d) for b, d in self.decks.get(seq, []) if d.snap]
        if not hit:
            return xz, None
        b, d = hit[0]
        s = b.axis.project(xz[:, 0], xz[:, 1])
        on = (s >= d.span[0]) & (s <= d.span[1])
        along = np.r_[0.0, np.cumsum(np.hypot(*np.diff(xz, axis=0).T))]
        w = np.clip(np.minimum(along, along[-1] - along) / SNAP_EASE, 0.0, 1.0)[:, None]
        out = xz.copy()
        out[on] = xz[on] + (b.axis.at(s[on]) + b.axis.side(s[on]) * d.off - xz[on]) * w[on]
        return out, d.width

    def approaches(self, lines: list, roads: list) -> list:
        """The streets joined to a bridge deck's ends (within half a metre), and the streets joined to those, up to
 ``APPROACH_M`` metres out: the solver takes them too (``levels.solve``), so they ramp down from the deck
 to the ground no steeper than its grade, instead of meeting it with a step. As (seq, feature) with the
 properties the solver reads."""
        solved = {seq for seq, _ in roads}
        key = lambda q: (round(float(q[0]) * 2), round(float(q[1]) * 2))
        by_end: dict = {}
        for i, (seq, kind, coords, layer, bridge, tun, elev) in enumerate(lines):
            if kind == "street" and seq not in solved and len(coords) >= 2:
                for q in (coords[0], coords[-1]):
                    by_end.setdefault(key(q), []).append(i)
        ends = {}
        for seq, f in roads:
            if seq in self.decks:
                c = f["geometry"]["coordinates"]
                for q in (c[0], c[-1]):
                    ends[key(q)] = 0.0
        picked: dict = {}
        frontier = list(ends.items())
        while frontier:
            k, dist = frontier.pop()
            for i in by_end.get(k, []):
                seq, kind, coords, layer, bridge, tun, elev = lines[i]
                if seq in picked:
                    continue
                length = float(np.hypot(*np.diff(np.asarray(coords, dtype=float), axis=0).T).sum())
                picked[seq] = i
                if dist + length < APPROACH_M:
                    for q in (coords[0], coords[-1]):
                        if key(q) != k:
                            frontier.append((key(q), dist + length))
        out = []
        for seq, i in picked.items():
            _, kind, coords, layer, bridge, tun, elev = lines[i]
            out.append((seq, {"geometry": {"coordinates": coords},
                              "properties": {"kind": kind, "elev_m": elev, "layer": layer, "bridge": bridge,
                                             "tunnel": tun}}))
        return out

    def pieces(self, dem) -> tuple[Pieces, list[dict]]:
        P = Pieces()
        named = []
        for b in self.bridges:
            if b.build is not None:
                b.build(b, P, dem)
            named.append({"id": b.id, "name": b.name, "towers": b.towers, "figures": b.figures, "views": b.views,
                          "axis": np.round(b.axis.xz, 2).tolist()})
        return P, named


def settle_views(named: list[dict], levels: dict) -> None:
    """Each bridge's deck view stood on the solved road under it: its eye and its target ``EYE`` over the highest
 raised road within 6 m (the upper of stacked decks), else the nearest within 20 m (the view's own guess of the
 deck's height can be off where a road leaves the bridge)."""
    xz = np.concatenate([L["xz"] for L in levels.values()])
    y = np.concatenate([L["y"] for L in levels.values()])
    for b in named:
        deck = b["views"].get("deck")
        if not deck:
            continue
        for p in deck:
            d = np.hypot(xz[:, 0] - p[0], xz[:, 1] - p[2])
            near = d < 6.0
            if near.any():
                p[1] = round(float(y[near].max()) + EYE, 2)
            elif d.min() < 20.0:
                p[1] = round(float(y[int(d.argmin())]) + EYE, 2)


def load_config(path: Path = CONFIG) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def by_osm(roads: list) -> dict:
    """The solver's roads (seq, feature) by their OSM way id."""
    out: dict = {}
    for seq, f in roads:
        oid = f["properties"].get("osm_id")
        if oid:
            out.setdefault(oid, []).append((seq, f))
    return out


def plan(roads: list, dem, facts: Facts, max_grade: float, cfg: dict | None = None, log=print) -> Plan:
    """Each bridge of ``config/bridges.yaml`` planned by its builder; ``max_grade`` the solver's (``city3d.max_grade``),
 which the movable bridges' decks slope off their leaves at."""
    cfg = load_config() if cfg is None else cfg
    ways = by_osm(roads)
    bridges: list[Bridge] = []
    for spec in cfg.get("bridges") or []:
        bridges += BUILDERS[spec["builder"]]({**spec, "max_grade": max_grade}, ways, dem, facts)
    log(f"bridges: {len(bridges)} planned ({', '.join(b.id for b in bridges)})")
    return Plan(bridges)
