# C05, the bridges' plan geometry: a bridge's axis and stations, its deck profile, and the kit pieces
"""The pieces every bridge is built from, in plan metres (x east, z south, y up):

- ``Axis``: a bridge's centre line from the frozen map's own road lines (OSM ways, joined end to end), measured in
 stations (metres along it from its first point); ``at(s)``, ``heading(s)``, ``yaw(s)`` (the kit's yaw: a piece's
 +z turned to the heading), ``side(s)`` (the unit vector to the right), ``project(x, z)`` (a point's station).
- ``Bridge`` and ``Deck``: a planned bridge, its decks (the map's roads it pins to their published heights), its
 towers' records (``tower_record``), figures and review views (``views``).
- ``Profile``: a deck's height over the datum (NAVD88, the water at 0 m) at each station, from control points
 (station, height) joined by straight grades or, where a point says so, a vertical curve (a parabola through it
 and its neighbours' grades); ``y(s)``.
- ``Pieces``: the kit pieces placed so far, by model (its kit type, colour, sizes, near reach), each placed at a
 point with a yaw and a scale, or stretched from one point to another with a section scale; ``json`` is what
 the page draws (data/bridges.json, web/src/real/layers/bridges.js).

The kit types are the page's (web/src/real/bridgekit.js): ``block`` (unit box, y 0 to 1), ``beam`` and ``cable``
(unit along z, stretched), ``rod`` (unit vertical), ``truss`` and ``girder`` (a panel or a span along z, sized by
their params), ``suspension_tower``, ``sas_tower``, ``arch``, ``bascule_leaf`` (sized by their params).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

STRETCHED = ("beam", "cable", "truss", "girder")   # the kit types stretched between two points (the page reads the
                                                    # flag each model carries in bridges.json)
CONCRETE = "#b9b4a8"   # the piers', anchorages' and approaches' concrete (ours: no colour is published)
EYE = 1.6              # a driver's eye over the deck in the review views (ours)


def tower_record(tid: str, kind: str, axis: "Axis", s: float, top: float, **extra) -> dict:
    """A tower's, pier's or anchorage's record for the page and the tests: its id, kind, station, place and top."""
    p = axis.at(s)
    return {"id": tid, "kind": kind, "s": round(float(s), 2), "x": round(float(p[0]), 2), "z": round(float(p[1]), 2),
            "top": round(float(top), 2), **extra}


class Axis:
    def __init__(self, xz: np.ndarray):
        xz = np.asarray(xz, dtype=np.float64)
        keep = np.r_[True, np.hypot(*np.diff(xz, axis=0).T) > 1e-6]
        self.xz = xz[keep]
        self.s = np.r_[0.0, np.cumsum(np.hypot(*np.diff(self.xz, axis=0).T))]
        self.length = float(self.s[-1])

    def at(self, s) -> np.ndarray:
        s = np.asarray(s, dtype=np.float64)
        return np.stack([np.interp(s, self.s, self.xz[:, 0]), np.interp(s, self.s, self.xz[:, 1])], -1)

    def heading(self, s, span: float = 15.0) -> np.ndarray:
        """The unit vector along the axis at station s (over ``span`` metres, so a vertex's kink does not show)."""
        a, b = self.at(np.asarray(s) - span / 2), self.at(np.asarray(s) + span / 2)
        d = b - a
        return d / np.maximum(1e-9, np.hypot(d[..., 0], d[..., 1]))[..., None]

    def side(self, s) -> np.ndarray:
        """The unit vector to the right of the heading (x east, z south: right of (dx, dz) is (-dz, dx))."""
        h = self.heading(s)
        return np.stack([-h[..., 1], h[..., 0]], -1)

    def yaw(self, s) -> float:
        """The kit's yaw at station s: three.js turns +z by yaw about y to (sin yaw, cos yaw)."""
        h = self.heading(s)
        return float(math.atan2(h[0], h[1]))

    def project(self, x, z) -> np.ndarray:
        """The station of each point's nearest place on the axis."""
        P = np.stack([np.atleast_1d(x), np.atleast_1d(z)], -1).astype(np.float64)
        a, b = self.xz[:-1], self.xz[1:]
        d = b - a
        L2 = np.maximum((d ** 2).sum(1), 1e-12)
        t = np.clip(((P[:, None, :] - a[None]) * d[None]).sum(-1) / L2[None], 0, 1)
        q = a[None] + t[..., None] * d[None]
        dist = np.hypot(*(P[:, None, :] - q).transpose(2, 0, 1))
        j = dist.argmin(1)
        return self.s[j] + t[np.arange(len(P)), j] * np.sqrt(L2[j])



class Profile:
    """A deck's height at each station from control points [(station, height),...] (in order), straight grades
 between them; ``curves`` the indices of points rounded by a vertical curve ``curve_m`` long (a parabola tangent
 to the grades either side, the way a highway's crest is laid out)."""

    def __init__(self, points: list[tuple[float, float]], curves: dict[int, float] | None = None):
        self.points = sorted((float(s), float(y)) for s, y in points)
        self.curves = curves or {}

    def y(self, s) -> np.ndarray:
        S = np.array([p[0] for p in self.points])
        Y = np.array([p[1] for p in self.points])
        s = np.asarray(s, dtype=np.float64)
        out = np.interp(s, S, Y)
        for i, L in self.curves.items():
            if i <= 0 or i >= len(S) - 1:
                continue
            g1 = (Y[i] - Y[i - 1]) / (S[i] - S[i - 1])
            g2 = (Y[i + 1] - Y[i]) / (S[i + 1] - S[i])
            a = S[i] - L / 2
            m = (s >= a) & (s <= S[i] + L / 2)
            x = s[m] - a
            out[m] = Y[i] - g1 * L / 2 + g1 * x + (g2 - g1) * x ** 2 / (2 * L)
        return out

    @property
    def span(self) -> tuple[float, float]:
        return self.points[0][0], self.points[-1][0]


@dataclass
class Deck:
    """One deck road of a bridge: its feature's seq, its role (upper, lower, eastbound...), and its published height
 as a function of the bridge's station."""
    seq: int
    role: str
    height: object  # callable s -> y
    off: float = 0.0
    width: float | None = None
    span: tuple[float, float] = (-np.inf, np.inf)
    snap: bool = False  # laid on the bridge's axis at ``off`` (stacked decks), else left on the map's own line
    floor: tuple[float, float] | None = None  # stations where the height is only a floor (the solver may lift it)
    axis: "Axis | None" = None  # the line its stations are on, where not its bridge's (the transition's two decks)
    ground: object = None       # callable (x, z) -> the ground: the deck never under it (a drawbridge's ramps)


@dataclass
class Bridge:
    id: str
    name: str
    axis: Axis
    decks: list[Deck] = field(default_factory=list)
    towers: list[dict] = field(default_factory=list)
    figures: dict = field(default_factory=dict)
    build: object = None  # callable (Bridge, Pieces, dem) -> None
    views: dict = field(default_factory=dict)


class Pieces:
    def __init__(self):
        self.models: dict = {}
        self.placed: dict = {}
        self.stretched: dict = {}

    def model(self, name: str, kind: str, colour: str, near_m: float = 1500.0, **params) -> str:
        """A model (its kit type, colour and sizes); the same name twice must mean the same model."""
        m = {"type": kind, "colour": colour, "near_m": near_m, "stretched": kind in STRETCHED, "params": params}
        if name in self.models and self.models[name] != m:
            raise ValueError(f"bridge model {name} defined twice, differently")
        self.models[name] = m
        return name

    def place(self, name: str, x: float, y: float, z: float, yaw: float = 0.0, sx: float = 1.0, sy: float = 1.0,
              sz: float = 1.0) -> None:
        assert self.models[name]["type"] not in STRETCHED, name
        self.placed.setdefault(name, []).append([round(float(v), 3) for v in (x, y, z, yaw, sx, sy, sz)])

    def stretch(self, name: str, a, b, sx: float = 1.0, sy: float = 1.0) -> None:
        assert self.models[name]["type"] in STRETCHED, name
        self.stretched.setdefault(name, []).append([round(float(v), 3) for v in (*a, *b, sx, sy)])

    def block(self, colour: str, x: float, y0: float, z: float, yaw: float, w: float, h: float, d: float,
              near_m: float = 3000.0) -> None:
        """A box ``w`` across, ``d`` along, from y0 up ``h`` (piers, anchorages, caps, counterweights)."""
        name = self.model(f"block {colour} {near_m:.0f}", "block", colour, near_m=near_m)
        self.place(name, x, y0, z, yaw, w, h, d)

    def beam(self, colour: str, a, b, w: float, h: float, near_m: float = 2000.0) -> None:
        name = self.model(f"beam {colour} {near_m:.0f}", "beam", colour, near_m=near_m)
        self.stretch(name, a, b, w, h)

    def count(self) -> dict:
        return {k: len(v) for k, v in {**self.placed, **self.stretched}.items()}

    def json(self) -> dict:
        return {"models": self.models, "placed": self.placed, "stretched": self.stretched}


def side_sag(main_sag: float, main_span: float, side_span: float) -> float:
    """A side span's sag under the same cable tension and load per metre as the main span: sag goes with the span's
 square (sag = w L^2 / 8H)."""
    return main_sag * (side_span / main_span) ** 2


# ---- runs of pieces along an axis ----------------------------------------------------------------------------------
def at3(axis: Axis, s: float, y: float, off: float = 0.0) -> np.ndarray:
    """The point at station s, ``off`` metres to the right of the axis, at height y."""
    p = axis.at(s) + axis.side(s) * off
    return np.array([p[0], y, p[1]])


def truss_run(P: Pieces, model: str, axis: Axis, s0: float, s1: float, panel: float, top) -> int:
    """Truss panels from station s0 to s1, each ``panel`` long (the last ones evened out), hung from the height
 ``top(s)`` (the top chord, where the upper deck runs)."""
    n = max(1, int(round((s1 - s0) / panel)))
    ss = np.linspace(s0, s1, n + 1)
    for a, b in zip(ss[:-1], ss[1:]):
        P.stretch(model, at3(axis, a, float(top(a))), at3(axis, b, float(top(b))))
    return n


def girder_run(P: Pieces, model: str, axis: Axis, s0: float, s1: float, top, off: float = 0.0, step: float = 20.0) -> int:
    """A box girder from station s0 to s1 in pieces about ``step`` long (so it follows the deck's curves), its top at
 ``top(s)`` (the deck), ``off`` metres right of the axis."""
    n = max(1, int(math.ceil((s1 - s0) / step)))
    ss = np.linspace(s0, s1, n + 1)
    for a, b in zip(ss[:-1], ss[1:]):
        P.stretch(model, at3(axis, a, float(top(a)), off), at3(axis, b, float(top(b)), off))
    return n


def cable_run(P: Pieces, model: str, pts: np.ndarray, diameter: float) -> None:
    for a, b in zip(pts[:-1], pts[1:]):
        P.stretch(model, a, b, diameter, diameter)


def suspenders(P: Pieces, model: str, axis: Axis, cable: np.ndarray, s_cable: np.ndarray, off: float, bottom,
               spacing: float, s0: float, s1: float, diameter: float, clear: float = 4.0) -> int:
    """Suspenders every ``spacing`` metres from station s0 to s1 (none within ``clear`` of either end), each from the
 cable (its points ``cable`` at the stations ``s_cable``) straight down to ``bottom(s)``; ``off`` the cable's
 distance right of the axis. Returns how many."""
    n = 0
    first = s0 + spacing
    for s in np.arange(first, s1 - clear + 1e-6, spacing):
        if s - s0 < clear:
            continue
        top = float(np.interp(s, s_cable, cable[:, 1]))
        y0 = float(bottom(s))
        if top - y0 < 0.5:
            continue
        p = axis.at(s) + axis.side(s) * off
        P.place(model, p[0], y0, p[1], 0.0, diameter, top - y0, diameter)
        n += 1
    return n


def cable_points(axis: Axis, s_a: float, y_a: float, s_b: float, y_b: float, sag: float, off: float,
                 n: int = 24) -> tuple[np.ndarray, np.ndarray]:
    """A cable from (station s_a, height y_a) to (s_b, y_b), ``off`` metres right of the axis, hung with ``sag``:
 its points (x, y, z) and their stations."""
    s = np.linspace(s_a, s_b, n + 1)
    t = (s - s_a) / (s_b - s_a)
    y = y_a + (y_b - y_a) * t - 4 * sag * t * (1 - t)
    q = axis.at(s) + axis.side(s) * off
    return np.stack([q[:, 0], y, q[:, 1]], -1), s


def bents(P: Pieces, axis: Axis, s0: float, s1: float, span: float, top, ground, off: float, width: float,
          piles: int, pile_d: float, cap_h: float, colour: str, near_m: float = 1200.0) -> int:
    """A trestle's bents every ``span`` metres from station s0 to s1, ``off`` right of the axis: a cap beam
 ``width`` across and ``cap_h`` deep under the deck ``top(s)``, on ``piles`` piles of ``pile_d`` down to
 ``ground(x, z)`` (the bay's floor is under the water: they go a metre under its surface). Returns how many."""
    rod = P.model(f"pile {colour}", "rod", colour, near_m=near_m)
    n = 0
    for s in np.arange(s0, s1 + 1e-6, span):
        y = float(top(s))
        c = axis.at(s) + axis.side(s) * off
        g = min(float(ground(c[0], c[1])), 0.0) - 1.0
        yaw = axis.yaw(s)
        P.block(colour, c[0], y - cap_h, c[1], yaw, width, cap_h, pile_d * 1.6, near_m=near_m * 2)
        for k in range(piles):
            u = -width / 2 + pile_d + (width - 2 * pile_d) * (k / max(1, piles - 1))
            q = c + axis.side(s) * u
            P.place(rod, q[0], g, q[1], 0.0, pile_d, y - cap_h - g, pile_d)
        n += 1
    return n


def midline(a: np.ndarray, b: np.ndarray, step: float = 10.0) -> np.ndarray:
    """The line midway between two roughly parallel lines (a bridge's two directions): a resampled every ``step``
 metres, each point moved halfway to its nearest point on b."""
    A = Axis(a)
    s = np.arange(0.0, A.length + 1e-6, step)
    if s[-1] < A.length:
        s = np.r_[s, A.length]
    pa = A.at(s)
    B = Axis(b)
    sb = B.project(pa[:, 0], pa[:, 1])
    return (pa + B.at(sb)) / 2


def chain(lines: list[np.ndarray]) -> np.ndarray:
    """Lines joined end to end into one, each turned to follow the last (the map's ways of one road)."""
    out = np.asarray(lines[0], dtype=np.float64)
    for ln in lines[1:]:
        ln = np.asarray(ln, dtype=np.float64)
        ends = [np.hypot(*(out[-1] - ln[0])), np.hypot(*(out[-1] - ln[-1])), np.hypot(*(out[0] - ln[0])),
                np.hypot(*(out[0] - ln[-1]))]
        k = int(np.argmin(ends))
        if k == 0:
            out = np.concatenate([out, ln[1:]])
        elif k == 1:
            out = np.concatenate([out, ln[::-1][1:]])
        elif k == 2:
            out = np.concatenate([ln[::-1], out[1:]])
        else:
            out = np.concatenate([ln, out[1:]])
    return out


def extend(xz: np.ndarray, before: float, after: float) -> np.ndarray:
    """A line carried on straight past its ends, ``before`` metres before its first point and ``after`` past its
 last (a bridge's anchorage a little beyond where the map's road line stops)."""
    xz = np.asarray(xz, dtype=np.float64)
    a = xz[0] - xz[1]
    b = xz[-1] - xz[-2]
    a /= max(1e-9, float(np.hypot(*a)))
    b /= max(1e-9, float(np.hypot(*b)))
    return np.concatenate([[xz[0] + a * before], xz, [xz[-1] + b * after]])


def deck_lines(decks: dict, ways: dict) -> dict:
    """For each deck role of a bridge's spec (its OSM way ids), its line (the ways chained), its roads' seqs and their
 features."""
    out = {}
    for role, ids in decks.items():
        missing = [i for i in ids if i not in ways]
        if missing:
            raise SystemExit(f"config/bridges.yaml: {', '.join(missing)} not among the map's raised roads")
        feats = [ways[i][0] for i in ids]
        out[role] = (chain([np.asarray(f["geometry"]["coordinates"]) for _, f in feats]), [s for s, _ in feats],
                     [f for _, f in feats])
    return out


def lonlat_station(axis: Axis, frame, lon: float, lat: float) -> float:
    """A published coordinate's station on a bridge's axis."""
    x, z = frame.xz(lon, lat)
    return float(axis.project(float(x), float(z))[0])


def views(axis: Axis, s: float, deck, side: float, along: float = 420.0, off: float = 0.0, ground: float = 0.0) -> dict:
    """The review views of a bridge at station s, ``deck(s)`` its road's height, ``ground`` the water's or the
 valley's under it: from the side (``side`` metres off, from a little over the ground), from its deck (a driver's
 eye ``along`` metres back on the road ``off`` metres right of the axis, looking along it to s), and from
 above."""
    y = lambda q: float(np.asarray(deck(np.array([q])))[0])
    c = axis.at(s)
    n = axis.side(s)
    h = axis.heading(s)
    r = lambda v: [round(float(t), 2) for t in v]
    ys = y(s)
    eye_side = [c[0] + n[0] * side - h[0] * side * 0.3, ground + max(6.0, (ys - ground) * 0.45),
                c[1] + n[1] * side - h[1] * side * 0.3]
    d0 = axis.at(s - along) + axis.side(s - along) * off
    d1 = c + n * off
    from_deck = [d0[0], y(s - along) + EYE, d0[1]]
    above = [c[0] + n[0] * side * 0.8 - h[0] * side * 0.6, ys + side * 0.9, c[1] + n[1] * side * 0.8 - h[1] * side * 0.6]
    return {"side": [r(eye_side), r([c[0], (ys + ground) * 0.5, c[1]])], "deck": [r(from_deck), r([d1[0], ys + EYE, d1[1]])],
            "above": [r(above), r([c[0], 0.0, c[1]])]}


def ground_of(dem, step: float = 8.0):
    """The ground the tiles draw, as a function of plan points: the 3DEP heights on nodes ``step`` apart with C04's
 3 by 3 smoothing (``dem.smoothed_grid``; every block's nodes fall on multiples of the step, so these are the same
 numbers), bilinear between nodes. A bridge's ends stand on it, so they meet the roads drawn on the ground."""
    from .dem import Heightfield, smoothed_grid

    def ground(x, z):
        x, z = np.atleast_1d(np.asarray(x, dtype=np.float64)), np.atleast_1d(np.asarray(z, dtype=np.float64))
        out = np.empty(x.shape)
        for i, (px, pz) in enumerate(zip(x.ravel(), z.ravel())):
            x0, z0 = math.floor(px / step) * step, math.floor(pz / step) * step
            out.flat[i] = float(Heightfield(x0, z0, step, smoothed_grid(dem, x0, z0, step, 2, 2))(px, pz))
        return out
    return ground
