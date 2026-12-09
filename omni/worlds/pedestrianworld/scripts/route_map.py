# a task's route map, planned and (optionally) walked, as a clean top-down picture; shared by the /tasks/ page and the call page
"""Usage:
``python scripts/route_map.py <task.yaml> <out.png> [--track track.jsonl] [--leg ST1] [--marker plate] [--style walk_dots] [--width 9]``

From Python: ``from route_map import draw_route_map`` (put ``scripts/`` on ``sys.path``), then
``draw_route_map(task_path, out_path, track_path=None, leg=None, marker="plate", width_in=9.0, dpi=220, style="walk_dots")``.

Route styles (``style``): ``walk_dots`` (the default, chosen on the /tasks/ page: the way street maps draw a
walk, evenly spaced dots along the street centre lines, straight along each street, a small rounded corner at each
intersection, a dotted spur to each door), ``road_band`` (a solid band the full width of each road walked, with a
darker casing) and ``pavement`` (the first version: a band along the walk graph's pavement lines). In the two smooth
styles the walked track is smoothed too (``smooth_track``: snapped to the centre lines, simplified, corners rounded)
and drawn as a thin dark dashed line.
Needs numpy-free matplotlib and pyyaml only (the harness's Python has both); no shapely.

**In plain words.** A walking map of one task, the way a good street map draws a route: the city in plain map colours
(white streets, beige pavements and buildings), each leg of the walk as a soft band in its own calm colour along the
pavement it uses, white chevrons for the direction, each stop marked at its door, and the start as a "you are here"
dot with a facing cone. Given a call's ``track.jsonl``, the walk the walker really made is drawn over it as a thin dark
line, so planned and walked can be compared at a glance. Like a printed walking-tour map with the tour drawn in.

What it reads: the task file (its ``start``, ``places`` and ``stages``; the oracle way of each leg is worked out on the
walk graph by ``oracle_route.py``), the frozen map release (``releases/<release>/midtown.geojson``) for the base, the
built city's ``network.json`` for the street names, and, optionally, a track (rows with ``x``, ``z`` in plan metres,
``t`` and ``heading``). Markers (``marker``): ``plate`` (the default, chosen a door plate on the building
face with the stop's kind icon and number, joined to the door by a short stem), ``pin``, ``ring``, ``flag``, ``disc``
and ``chip``, the variants compared on the /tasks/ page. ``leg`` draws one leg in the whole task's frame (so a set of
per-leg maps line up); ``None`` draws them all.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.patches as mpatches  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.path import Path as MPath  # noqa: E402
import yaml  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from oracle_route import Walk, oracle  # noqa: E402

# plain map colours
ROAD, PAVE, BLOCK, BEDGE, CROSS, MED, PARK = "#ffffff", "#e9e4da", "#e6dccb", "#d3c7b3", "#d9d4cb", "#dfe5d6", "#d7e3cc"
TXT, INK = "#7a7368", "#2f3036"
LEG_COLOURS = ["#4f7cac", "#5e9a6e", "#c58f2e", "#8a6fae", "#b5654f"]   # calm blue, green, amber (and spares)
WALKED = "#2f3036"
BAND_M = 4.4            # the band's width on the ground, metres
STYLES = ("walk_dots", "road_band", "pavement")
DEFAULT_STYLE = "walk_dots"   # chosen on the /tasks/ page's "Route style options"
CREDIT = "© OpenStreetMap contributors, NYC Open Data, USGS 3DEP"


class Frame:
    """Plan metres (x east, z south) to the drawing's frame: the street grid turned upright, uptown up."""

    def __init__(self, uptown):
        self.up = uptown
        self.east = (-uptown[1], uptown[0])

    def __call__(self, p):
        return (p[0] * self.east[0] + p[1] * self.east[1], p[0] * self.up[0] + p[1] * self.up[1])

    def vec(self, v):
        return self(v)


def _polys(geom):
    t, c = geom["type"], geom["coordinates"]
    return [c] if t == "Polygon" else (c if t == "MultiPolygon" else [])


def _patch(rings, F, **kw):
    verts, codes = [], []
    for ring in rings:
        pts = [F(p) for p in ring]
        if len(pts) < 3:
            continue
        verts += pts
        codes += [MPath.MOVETO] + [MPath.LINETO] * (len(pts) - 2) + [MPath.CLOSEPOLY]
    return mpatches.PathPatch(MPath(verts, codes), **kw) if verts else None


def _base(ax, geo, F, box):
    ax.set_facecolor(ROAD)
    for f in geo["features"]:
        p = f["properties"]
        k = p.get("kind")
        if k == "area":
            col = {"pavement": PAVE, "plaza": PAVE, "pedestrian_plaza": PAVE, "crossing": CROSS, "median": MED, "park": PARK}.get(p.get("area"))
            if col:
                for rings in _polys(f["geometry"]):
                    pp = _patch(rings, F, fc=col, ec="none", zorder=2 if p.get("area") != "crossing" else 3)
                    if pp:
                        ax.add_patch(pp)
        elif k == "footprint":
            pp = _patch(f["geometry"]["coordinates"], F, fc=BLOCK, ec=BEDGE, lw=0.4, zorder=4)
            if pp:
                ax.add_patch(pp)
    ax.set_xlim(box[0], box[1])
    ax.set_ylim(box[2], box[3])
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for s in ax.spines.values():
        s.set_color(BEDGE)
        s.set_linewidth(0.8)


def _labels(ax, net, F, box, fs):
    pairs = {}
    for n in net.get("nodes") or []:
        ks = [g["key"] for g in n.get("groups", [])]
        if len(ks) == 2:
            pairs[tuple(sorted(ks))] = F((n["x"], n["z"]))
    names = sorted({k for ks in pairs for k in ks})
    for nm in names:
        pts = [v for ks, v in pairs.items() if nm in ks]
        avenue = "Ave" in nm or nm.startswith("Ave")
        spoken = {"Ave of the Americas": "6th Ave", "3rd Ave": "Third Ave"}.get(nm, nm)
        if avenue:
            x = sum(p[0] for p in pts) / len(pts)
            if box[0] + 10 < x < box[1] - 10:
                ax.text(x, box[3] - 3, spoken, ha="center", va="top", fontsize=fs, color=TXT, zorder=30,
                        bbox=dict(boxstyle="round,pad=0.15", fc=ROAD, ec="none", alpha=0.9))
        else:
            y = sum(p[1] for p in pts) / len(pts)
            if box[2] + 6 < y < box[3] - 12:
                ax.text(box[0] + 3, y, nm, ha="left", va="center", fontsize=fs, color=TXT,
                        zorder=30, bbox=dict(boxstyle="round,pad=0.15", fc=ROAD, ec="none", alpha=0.9))


def _darker(hexcol, k=0.72):
    c = hexcol.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % (int(r * k), int(g * k), int(b * k))


def _band(ax, pts, colour, width_pt, z=10, alpha=0.9):
    ax.plot([p[0] for p in pts], [p[1] for p in pts], color=colour, lw=width_pt, alpha=alpha, solid_capstyle="round",
            solid_joinstyle="round", zorder=z)


def _chevrons(ax, pts, every, size):
    acc = every * 0.5
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        d = math.hypot(x1 - x0, y1 - y0)
        while d > 0 and acc < d:
            t = acc / d
            x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            ux, uy = (x1 - x0) / d, (y1 - y0) / d
            s = size
            ax.plot([x - ux * s - uy * s * 0.9, x, x - ux * s + uy * s * 0.9], [y - uy * s + ux * s * 0.9, y, y - uy * s - ux * s * 0.9],
                    color="white", lw=1.5, solid_capstyle="round", solid_joinstyle="round", zorder=12)
            acc += every
        acc -= d


# ---- icons, drawn as small paths in a unit box centred on (0, 0), scaled by s (data units)
def _icon(ax, kind, x, y, s, colour, z):
    k = (kind or "").split()[0].lower()
    if k == "pharmacy":
        a, b = 0.18 * s, 0.55 * s
        ax.add_patch(mpatches.Rectangle((x - a, y - b), 2 * a, 2 * b, fc=colour, ec="none", zorder=z))
        ax.add_patch(mpatches.Rectangle((x - b, y - a), 2 * b, 2 * a, fc=colour, ec="none", zorder=z))
    elif k == "bank":
        ax.add_patch(mpatches.Polygon([(x - 0.62 * s, y + 0.18 * s), (x + 0.62 * s, y + 0.18 * s), (x, y + 0.62 * s)], fc=colour, ec="none", zorder=z))
        for dx in (-0.42, -0.14, 0.14, 0.42):
            ax.add_patch(mpatches.Rectangle((x + dx * s - 0.07 * s, y - 0.42 * s), 0.14 * s, 0.56 * s, fc=colour, ec="none", zorder=z))
        ax.add_patch(mpatches.Rectangle((x - 0.62 * s, y - 0.58 * s), 1.24 * s, 0.14 * s, fc=colour, ec="none", zorder=z))
    elif k in ("cafe", "cafe,", "coffee"):
        ax.add_patch(mpatches.FancyBboxPatch((x - 0.48 * s, y - 0.45 * s), 0.72 * s, 0.75 * s, boxstyle=f"round,pad=0,rounding_size={0.16 * s}",
                                             fc=colour, ec="none", zorder=z))
        ax.add_patch(mpatches.Arc((x + 0.26 * s, y - 0.06 * s), 0.42 * s, 0.42 * s, theta1=-90, theta2=90, color=colour, lw=max(1.0, s * 0.35), zorder=z))
        ax.add_patch(mpatches.Rectangle((x - 0.6 * s, y - 0.62 * s), 0.96 * s, 0.1 * s, fc=colour, ec="none", zorder=z))
    elif k == "hotel":
        ax.add_patch(mpatches.Rectangle((x - 0.55 * s, y - 0.5 * s), 1.1 * s, 0.32 * s, fc=colour, ec="none", zorder=z))
        ax.add_patch(mpatches.Rectangle((x - 0.55 * s, y - 0.5 * s), 0.16 * s, 0.95 * s, fc=colour, ec="none", zorder=z))
        ax.add_patch(mpatches.Circle((x - 0.18 * s, y + 0.02 * s), 0.16 * s, fc=colour, ec="none", zorder=z))
    else:
        ax.add_patch(mpatches.Circle((x, y), 0.32 * s, fc=colour, ec="none", zorder=z))


def _flag(ax, x, y, s, colour, z):
    ax.plot([x, x], [y, y + 2.2 * s], color=INK, lw=1.4, zorder=z, solid_capstyle="round")
    ax.add_patch(mpatches.Polygon([(x, y + 2.2 * s), (x + 1.5 * s, y + 1.75 * s), (x, y + 1.3 * s)], fc=colour, ec="white", lw=0.8, zorder=z))


# ---- the start: "you are here", a dot with a soft halo and a facing cone
def _start(ax, F, xz, heading_deg, m):
    x, y = F(xz)
    h = math.radians(heading_deg)
    ux, uy = F((math.sin(h), -math.cos(h)))
    ang = math.degrees(math.atan2(uy, ux))
    for r, a in ((11 * m, 0.10), (7.5 * m, 0.16)):
        ax.add_patch(mpatches.Wedge((x, y), r, ang - 28, ang + 28, fc="#2f6fd0", ec="none", alpha=a, zorder=14))
    ax.add_patch(mpatches.Circle((x, y), 4.2 * m, fc="#2f6fd0", ec="none", alpha=0.16, zorder=14))
    ax.add_patch(mpatches.Circle((x, y), 2.0 * m, fc="#2f6fd0", ec="white", lw=1.6, zorder=15))


def _stop(ax, F, style, n, place, colour, m, last, fs=8.5):
    """A stop's marker. ``m`` is metres per marker unit (bigger on a wider frame), so markers keep their size on the page."""
    door = F(place["door"]["xz"])
    stand = F(place["stand"]["xz"])
    inward = (door[0] - stand[0], door[1] - stand[1])
    L = math.hypot(*inward) or 1.0
    ix, iy = inward[0] / L, inward[1] / L
    kind = place.get("kind") or ""
    # the band's end: a short stem from the pavement line to the door, and a white door notch on the wall
    ax.plot([stand[0], door[0]], [stand[1], door[1]], color=colour, lw=2.2, solid_capstyle="round", zorder=13)
    px, py = -iy, ix
    ax.plot([door[0] - px * 1.6, door[0] + px * 1.6], [door[1] - py * 1.6, door[1] + py * 1.6], color="white", lw=2.6, zorder=13.5,
            solid_capstyle="butt")
    if style == "plate":
        cx, cy = door[0] + ix * 8.5 * m, door[1] + iy * 8.5 * m
        w, h = 13.5 * m, 7.0 * m
        ax.plot([door[0], cx], [door[1], cy], color=colour, lw=1.2, zorder=15)
        ax.add_patch(mpatches.FancyBboxPatch((cx - w / 2, cy - h / 2), w, h, boxstyle=f"round,pad=0,rounding_size={1.8 * m}",
                                             fc=colour, ec="white", lw=1.4, zorder=16))
        _icon(ax, kind, cx - w / 4, cy, 4.2 * m, "white", 17)
        ax.text(cx + w / 4, cy, str(n), ha="center", va="center", color="white", fontsize=fs, fontweight="bold", zorder=17)
    elif style == "pin":
        r = 4.6 * m
        cx, cy = door[0], door[1] + r * 2.1
        ax.add_patch(mpatches.Polygon([(door[0], door[1]), (cx - r * 0.75, cy - r * 0.55), (cx + r * 0.75, cy - r * 0.55)], fc=colour, ec="none", zorder=16))
        ax.add_patch(mpatches.Circle((cx, cy), r, fc=colour, ec="white", lw=1.4, zorder=16))
        _icon(ax, kind, cx, cy, 3.6 * m, "white", 17)
        ax.add_patch(mpatches.Circle((cx + r * 0.85, cy + r * 0.85), r * 0.48, fc="white", ec=colour, lw=1.2, zorder=18))
        ax.text(cx + r * 0.85, cy + r * 0.85, str(n), ha="center", va="center", color=colour, fontsize=6.5, fontweight="bold", zorder=19)
    elif style == "ring":
        ax.add_patch(mpatches.Circle(door, 5.2 * m, fc="none", ec=colour, lw=2.2, zorder=16))
        ax.add_patch(mpatches.Circle(door, 3.2 * m, fc=colour, ec="white", lw=1.2, zorder=16))
        ax.text(door[0], door[1], str(n), ha="center", va="center", color="white", fontsize=7.5, fontweight="bold", zorder=17)
    elif style == "flag":
        if last:
            _flag(ax, door[0] + ix * 1.0, door[1] + iy * 1.0, 4.5 * m, colour, 16)
        else:
            ax.add_patch(mpatches.Circle(door, 3.4 * m, fc=colour, ec="white", lw=1.4, zorder=16))
            ax.text(door[0], door[1], str(n), ha="center", va="center", color="white", fontsize=7.5, fontweight="bold", zorder=17)
    elif style == "disc":
        ax.add_patch(mpatches.Circle(door, 3.6 * m, fc=colour, ec="white", lw=1.6, zorder=16))
        ax.text(door[0], door[1], str(n), ha="center", va="center", color="white", fontsize=7.5, fontweight="bold", zorder=17)
    elif style == "chip":
        cx, cy = door[0] + ix * 7.5 * m, door[1] + iy * 7.5 * m
        ax.add_patch(mpatches.Circle((cx, cy), 4.6 * m, fc="white", ec=colour, lw=2.0, zorder=16))
        _icon(ax, kind, cx, cy, 3.8 * m, colour, 17)
        ax.text(cx + 4.6 * m, cy + 4.0 * m, str(n), ha="center", va="center", color=INK, fontsize=7, fontweight="bold", zorder=18,
                bbox=dict(boxstyle="circle,pad=0.15", fc="white", ec=colour, lw=1.0))


# ---- the smoothed route, as street maps draw it: along the street centre lines, straight runs, turns at
# the intersections with a small rounded corner (styles walk_dots and road_band); the walk graph's own wiggles are left out
def _streets(geo):
    out = []
    for f in geo["features"]:
        p = f["properties"]
        if p.get("kind") == "street" and f["geometry"]["type"] == "LineString" and p.get("name"):
            out.append((p["name"], float(p.get("width_m") or 10.0), [tuple(c) for c in f["geometry"]["coordinates"]]))
    return out


def _proj_seg(p, a, b):
    dx, dz = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dz * dz
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L2))
    q = (a[0] + t * dx, a[1] + t * dz)
    return q, math.dist(p, q)


def _project(p, streets, name=None):
    """The nearest point on a street centre line (on the named street when it has one): (point, name, width, distance)."""
    pool = [s for s in streets if name and s[0] == name] or streets
    best = None
    for nm, wd, pts in pool:
        for a, b in zip(pts, pts[1:]):
            q, d = _proj_seg(p, a, b)
            if best is None or d < best[3]:
                best = (q, nm, wd, d)
    return best


def _junctions(net):
    return [((n["x"], n["z"]), {g["key"] for g in n.get("groups", [])}) for n in net.get("nodes") or [] if len(n.get("groups", [])) >= 2]


def _street_of(label):
    return label if label and not str(label).startswith("across") else None


def smooth_leg(leg, start_xz, end_xz, end_street, streets, juncs, start_street=None):
    """A leg's way as a street map draws it, in plan metres: the start on its street's centre line, each turn at its
 intersection (a turn back mid-block where it happened), the end on the stop's street; consecutive repeats dropped."""
    first = _project(start_xz, streets, start_street)
    cur = first[1]
    path = [first[0]]
    for t in leg.get("turns") or []:
        if t["turn"] == "around":
            path.append(_project(t["at"], streets, cur)[0])
        else:
            near = min(juncs, key=lambda j: math.dist(j[0], t["at"])) if juncs else None
            if near is not None and math.dist(near[0], t["at"]) < 40.0:
                path.append(near[0])
            else:
                path.append(_project(t["at"], streets, cur)[0])
        cur = _street_of(t.get("onto")) or cur
    path.append(_project(end_xz, streets, end_street)[0])
    out = [path[0]]
    for q in path[1:]:
        if math.dist(q, out[-1]) > 3.0:
            out.append(q)
    return out


def _fillet(path, r):
    """Round each corner of a polyline with a quadratic curve of radius about r (metres)."""
    if len(path) < 3:
        return list(path)
    out = [path[0]]
    for a, b, c in zip(path, path[1:], path[2:]):
        l1, l2 = math.dist(a, b), math.dist(b, c)
        rr = min(r, 0.45 * l1, 0.45 * l2)
        if rr < 0.5:
            out.append(b)
            continue
        p1 = (b[0] + (a[0] - b[0]) * rr / l1, b[1] + (a[1] - b[1]) * rr / l1)
        p2 = (b[0] + (c[0] - b[0]) * rr / l2, b[1] + (c[1] - b[1]) * rr / l2)
        for i in range(9):
            t = i / 8
            out.append(((1 - t) ** 2 * p1[0] + 2 * (1 - t) * t * b[0] + t * t * p2[0], (1 - t) ** 2 * p1[1] + 2 * (1 - t) * t * b[1] + t * t * p2[1]))
    out.append(path[-1])
    return out


def _resample(path, step):
    pts, acc = [path[0]], 0.0
    for a, b in zip(path, path[1:]):
        d = math.dist(a, b)
        pos = step - acc
        while pos <= d:
            pts.append((a[0] + (b[0] - a[0]) * pos / d, a[1] + (b[1] - a[1]) * pos / d))
            pos += step
        acc = (acc + d) % step
    return pts


def _offset(path, off):
    """The polyline shifted sideways by off metres (to the left of its direction), so legs on one street sit side by side."""
    if not off or len(path) < 2:
        return list(path)
    out = []
    for i, p in enumerate(path):
        a = path[max(0, i - 1)]
        b = path[min(len(path) - 1, i + 1)]
        dx, dz = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dz) or 1.0
        out.append((p[0] - dz / L * off, p[1] + dx / L * off))
    return out


def _rdp(pts, eps):
    if len(pts) < 3:
        return list(pts)
    a, b = pts[0], pts[-1]
    dmax, k = 0.0, 0
    for i in range(1, len(pts) - 1):
        d = _proj_seg(pts[i], a, b)[1]
        if d > dmax:
            dmax, k = d, i
    if dmax <= eps:
        return [a, b]
    return _rdp(pts[: k + 1], eps)[:-1] + _rdp(pts[k:], eps)


def smooth_track(track, streets, snap_m=25.0, eps=6.0):
    """A walked track as a clean line: each point snapped to the nearest street centre line (when within snap_m), then
 simplified (Douglas and Peucker, eps metres) and its corners rounded; the walker's sway and the crowd's nudges go."""
    snapped = []
    for p in track:
        q = _project(p, streets)
        snapped.append(q[0] if q and q[3] <= snap_m else p)
    return _fillet(_rdp(snapped, eps), 5.0)


def read_track(path):
    """The walker's positions from a call's track.jsonl (rows with x and z), thinned to one every 0.5 s."""
    pts, last_t = [], -1e9
    for line in Path(path).read_text().splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if "x" not in r or "z" not in r:
            continue
        t = float(r.get("t", 0.0))
        if t - last_t >= 0.5:
            pts.append((float(r["x"]), float(r["z"])))
            last_t = t
    return pts


def draw_route_map(task_path, out_path, track_path=None, leg=None, marker="plate", width_in=9.0, dpi=220,
                   box_margin=34.0, oracle_result=None, style=DEFAULT_STYLE):
    """Draw the task's route map to ``out_path`` (PNG). Returns a small dict of what was drawn (legs, metres, box)."""
    task = yaml.safe_load(Path(task_path).read_text())
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
    release = (task.get("map") or {}).get("release") or cfg["city3d"]["release"]
    geo = json.loads((ROOT / "releases" / release / "midtown.geojson").read_text())
    # the built city's data: the env override, else web/public/real, else the built page's copy (web/dist/real), the
    # first that holds the walk graph (a rebuild in progress empties web/public/real for a while)
    cands = [Path(p) for p in (os.environ.get("PEDESTRIANWORLD_CITY3D_DATA", ""),) if p] + [ROOT / "web" / "public" / "real", ROOT / "web" / "dist" / "real"]
    data = next((c for c in cands if (c / "walknet.json").is_file() and (c / "network.json").is_file()), cands[0])
    net = json.loads((data / "network.json").read_text()) if (data / "network.json").is_file() else {"uptown": [0.48481, -0.87462]}
    F = Frame(net.get("uptown") or [0.48481, -0.87462])
    res = oracle_result or oracle(task, Walk(data))
    legs = res["legs"]
    places = {p["id"]: p for p in task["places"]}
    pts_all = [F(p) for l in legs for p in l["polyline"]]
    track = read_track(track_path) if track_path else []
    pts_all += [F(p) for p in track]
    xs, ys = [p[0] for p in pts_all], [p[1] for p in pts_all]
    box = [min(xs) - box_margin, max(xs) + box_margin, min(ys) - box_margin, max(ys) + box_margin]
    w, h = box[1] - box[0], box[3] - box[2]
    map_h = width_in * h / w
    legend_h = 0.62 if leg is None else 0.8
    fig = plt.figure(figsize=(width_in, map_h + legend_h), dpi=dpi)
    ax = fig.add_axes([0.01, legend_h / (map_h + legend_h), 0.98, map_h / (map_h + legend_h) - 0.01])
    _base(ax, geo, F, box)
    pt_per_m = (width_in * 0.98 * 72.0) / w
    m = max(1.0, w / (width_in * 30.0))          # marker unit: keeps markers about the same size on the page
    fs = 7.5 * (width_in / 9.0) ** 0.35
    _labels(ax, net, F, box, fs)
    colours = {l["stage"]: LEG_COLOURS[i % len(LEG_COLOURS)] for i, l in enumerate(legs)}
    shown = [l for l in legs if leg in (None, l["stage"])]
    streets = _streets(geo)
    juncs = _junctions(net)
    stops = {s_["id"]: places[s_["stop"]] for s_ in task["stages"]}
    smooth = {}
    for i, l in enumerate(legs):
        if i == 0:
            a, a_st = l["polyline"][0], None
        else:
            prev = stops[legs[i - 1]["stage"]]
            a, a_st = prev["stand"]["xz"], prev.get("frontage")
        dest = stops[l["stage"]]
        smooth[l["stage"]] = smooth_leg(l, a, dest["stand"]["xz"], dest.get("frontage"), streets, juncs, a_st)
    if style == "pavement":
        nested = {l["stage"]: BAND_M * (1.0 - 0.28 * i) for i, l in enumerate(legs)} if leg is None else {l["stage"]: BAND_M for l in legs}
        for l in shown:
            _band(ax, [F(p) for p in l["polyline"]], colours[l["stage"]], nested[l["stage"]] * pt_per_m)
        for l in shown:
            _chevrons(ax, [F(p) for p in l["polyline"]], every=max(40.0, w / 7), size=2.0 * m)
    elif style == "walk_dots":
        step = max(4.5, w / 60.0)
        for i, l in enumerate(legs):
            if l not in shown:
                continue
            dest = stops[l["stage"]]
            start = l["polyline"][0] if i == 0 else stops[legs[i - 1]["stage"]]["door"]["xz"]
            path = [start] + smooth[l["stage"]] + [dest["door"]["xz"]]
            off = (i - 1) * 2.6 if leg is None else 0.0
            line = _fillet(_offset(path, off) if off else path, 7.0)
            dots = [F(p) for p in _resample(line, step)]
            d_pt = 0.62 * step * pt_per_m
            ax.scatter([p[0] for p in dots], [p[1] for p in dots], s=d_pt ** 2, c=colours[l["stage"]], edgecolors="white",
                       linewidths=max(0.6, d_pt * 0.14), zorder=11)
    elif style == "road_band":
        widths = {}
        for i, l in enumerate(legs):
            if l not in shown:
                continue
            cl = smooth[l["stage"]]
            col = colours[l["stage"]]
            k = (1.0 - 0.25 * i) if leg is None else 1.0
            for a, b in zip(cl, cl[1:]):
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                wd = _project(mid, streets)[2] * k
                fa, fb = F(a), F(b)
                ax.plot([fa[0], fb[0]], [fa[1], fb[1]], color=_darker(col), lw=(wd + 1.4) * pt_per_m, solid_capstyle="round", zorder=10)
            for a, b in zip(cl, cl[1:]):
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                wd = _project(mid, streets)[2] * k
                fa, fb = F(a), F(b)
                ax.plot([fa[0], fb[0]], [fa[1], fb[1]], color=col, lw=wd * pt_per_m, solid_capstyle="round", zorder=10.5)
            dest = stops[l["stage"]]
            e, d = F(cl[-1]), F(dest["door"]["xz"])
            ax.plot([e[0], d[0]], [e[1], d[1]], color=col, lw=2.4, solid_capstyle="round", zorder=12)
            if i == 0 or leg is not None:
                s0 = F(l["polyline"][0] if i == 0 else stops[legs[i - 1]["stage"]]["door"]["xz"])
                f0 = F(cl[0])
                ax.plot([s0[0], f0[0]], [s0[1], f0[1]], color=col, lw=2.4, solid_capstyle="round", zorder=12)
        for l in shown:
            _chevrons(ax, [F(p) for p in smooth[l["stage"]]], every=max(40.0, w / 7), size=2.4 * m)
    # roadblocks
    rb_shown = []
    for r in task.get("roadblocks") or []:
        stages = [l["stage"] for l in legs]
        if leg is not None and stages.index(leg) < stages.index(r["stage"]):
            continue
        c = r["at"]["xz"]
        half = float(r.get("length_m", 20)) / 2
        e = F.east if False else (0.87462, 0.48481)
        a, b = F((c[0] - half * e[0], c[1] - half * e[1])), F((c[0] + half * e[0], c[1] + half * e[1]))
        ax.plot([a[0], b[0]], [a[1], b[1]], color="#b5452f", lw=4.2 * pt_per_m, solid_capstyle="butt", zorder=13)
        ax.plot([a[0], b[0]], [a[1], b[1]], color="#fbe9e6", lw=2.6 * pt_per_m, solid_capstyle="butt", zorder=13.2)
        n = int(2 * half / 2.5)
        for i in range(n + 1):
            t = i / max(1, n)
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            ax.plot([x - 1.0, x + 1.0], [y - 1.4, y + 1.4], color="#b5452f", lw=1.0, zorder=13.4)
        rb_shown.append(r)
    # walked
    if track:
        if style == "pavement":
            tp = [F(p) for p in track]
            ax.plot([p[0] for p in tp], [p[1] for p in tp], color=WALKED, lw=1.4, alpha=0.9, zorder=19, solid_joinstyle="round")
        else:
            tp = [F(p) for p in smooth_track(track, streets)]
            ax.plot([p[0] for p in tp], [p[1] for p in tp], color=WALKED, lw=1.6, alpha=0.95, zorder=19, dashes=(4, 2.5),
                    solid_joinstyle="round", dash_capstyle="round")
    # the start and the stops
    if leg in (None, legs[0]["stage"]):
        st = task["start"]
        hd = st.get("heading_deg")
        if hd is None:
            words = {"north": 0, "east": 90, "south": 180, "west": 270, "uptown": 29, "downtown": 209, "crosstown east": 119, "crosstown west": 299}
            hd = words.get(str(st.get("facing")), 0) if isinstance(st.get("facing"), str) else float(st.get("facing") or 0)
        _start(ax, F, legs[0]["polyline"][0], hd, m)
    else:
        prev = legs[[l["stage"] for l in legs].index(leg) - 1]
        p = places[next(s["stop"] for s in task["stages"] if s["id"] == prev["stage"])]
        d = F(p["door"]["xz"])
        ax.add_patch(mpatches.Circle(d, 2.4 * m, fc="#9a958c", ec="white", lw=1.4, zorder=16))
    for i, st in enumerate(task["stages"]):
        if leg not in (None, st["id"]):
            continue
        _stop(ax, F, marker, i + 1, places[st["stop"]], colours[st["id"]], m, last=(i == len(task["stages"]) - 1), fs=8.5 * (width_in / 9.0) ** 0.3)
    # legend
    lax = fig.add_axes([0.01, 0.0, 0.98, legend_h / (map_h + legend_h)])
    lax.axis("off")
    items = []
    for l in shown:
        p = places[next(s["stop"] for s in task["stages"] if s["id"] == l["stage"])]
        items.append((mpatches.Patch(color=colours[l["stage"]]), f"{l['stage']} to {p.get('name', p['id'])}: {round(l['metres'])} m, {l['n_turns']} turn{'' if l['n_turns'] == 1 else 's'}"))
    if leg in (None, legs[0]["stage"]):
        items.append((Line2D([], [], marker="o", ls="", color="#2f6fd0", markersize=6), "start, the cone shows the facing"))
    if rb_shown:
        items.append((mpatches.Patch(fc="#fbe9e6", ec="#b5452f", hatch="////"), "roadblock: pavement closed"))
    if track:
        items.append((Line2D([], [], color=WALKED, lw=1.4, dashes=(4, 2.5) if style != "pavement" else (None, None)), "walked in the call"))
    lax.legend([i[0] for i in items], [i[1] for i in items], loc="upper left", ncol=2 if leg is None else 1, fontsize=7.2 * (width_in / 9.0) ** 0.3,
               frameon=False, handlelength=1.4, columnspacing=1.6, borderaxespad=0.2)
    lax.text(0.995, 0.03, "uptown is up  ·  " + CREDIT, ha="right", va="bottom", fontsize=6, color=TXT, transform=lax.transAxes)
    fig.savefig(out_path, facecolor="white")
    plt.close(fig)
    return {"legs": [l["stage"] for l in shown], "metres": [l["metres"] for l in shown], "box": box, "track_points": len(track)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("out")
    ap.add_argument("--track")
    ap.add_argument("--leg")
    ap.add_argument("--marker", default="plate", choices=["plate", "pin", "ring", "flag", "disc", "chip"])
    ap.add_argument("--width", type=float, default=9.0)
    ap.add_argument("--dpi", type=int, default=220)
    ap.add_argument("--style", default=DEFAULT_STYLE, choices=list(STYLES))
    a = ap.parse_args()
    print(draw_route_map(a.task, a.out, a.track, a.leg, a.marker, a.width, a.dpi, style=a.style))
    return 0


if __name__ == "__main__":
    sys.exit(main())
