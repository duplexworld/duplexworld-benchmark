# the map (option A), the box's zones: the walkable fence, the motion zone and the task zone, and the fence applied to the built walk raster and walk graph
""" option A: the walkable fence now runs from 8th Avenue's inner pavement to 2nd Avenue, and a fourth zone, hard_zone, is the Hard-only task zone .

``zones(cfg, frame)`` reads ``config/world.yaml`` ``city3d.zones`` and returns each zone as a polygon in plan metres;
``fence(...)`` applies the walkable one to the built city.

**In plain words.** The map shows a whole box of Midtown, but the walker and the crowd may only use the part one block
in from its edge, like a stage whose back rows are painted scenery: you can see the buildings and streets out there,
lit and with their traffic lights changing, but nobody walks on them. Tasks keep further in still, two blocks in.

What ``fence`` changes, and only after everything else is built from the whole map (the things, the signals, the
road network and the street signs are the whole box's, so the scenery looks as it did):

- the walk raster (``walk.bin``): a walkable cell outside the fence takes a scenery code below 10 (not walkable), one
 per kind (``scenery_pavement`` and so on, ``SCENERY``), with the same lift, so heights do not change and the page's
 street-sign planner still sees the kind beneath (``web/src/real/walkgrid.js`` ``baseKind``);
- the walk graph (``walknet.json``): only the ways wholly inside the fence stay (a crossing that leads out goes with
 the way beyond it); pieces left under 300 m are dropped, as ``walknet.py`` drops them; doors, shelters and parks are
 renumbered or dropped with their nodes;
- the map's standing people (``index.people``): only those inside.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

# a walkable kind outside the fence: its scenery code (below 10, so not walkable; free codes beside none 0, building
# 2, road 3 and the page's stamped 5)
SCENERY = {"pedestrian_plaza": 1, "median": 4, "pavement": 6, "crosswalk": 7, "plaza": 8, "park": 9}
MIN_PIECE_M = 300.0


def offset(corners: list, out: list[float]) -> list:
    """The quadrilateral whose sides are the corners' sides each moved outward by its own distance."""
    P = [np.asarray(c, dtype=float) for c in corners]
    n = len(P)
    centre = sum(P) / n
    sides = []
    for i in range(n):
        a, b = P[i], P[(i + 1) % n]
        d = (b - a) / np.linalg.norm(b - a)
        nrm = np.array([-d[1], d[0]])
        if np.dot(nrm, (a + b) / 2 - centre) < 0:
            nrm = -nrm
        sides.append((a + nrm * float(out[i]), d))
    res = []
    for i in range(n):
        (p, d), (q, e) = sides[i - 1], sides[i]
        t = np.linalg.solve(np.array([d, -e]).T, q - p)
        res.append(p + t[0] * d)
    return [[round(float(v[0]), 2), round(float(v[1]), 2)] for v in res]


def zones(cfg: dict, frame: dict) -> dict:
    """Each zone of ``city3d.zones`` as {what, xz, lonlat, centre_lines_xz}; a zone given as another's name is that one."""
    zs = (cfg.get("city3d") or {}).get("zones") or {}
    o, k = frame["origin"], frame["m_per_deg"]
    xz = lambda c: [round((c[0] - o["lon"]) * k["lon"], 2), round(-(c[1] - o["lat"]) * k["lat"], 2)]  # noqa: E731
    ll = lambda q: [round(o["lon"] + q[0] / k["lon"], 6), round(o["lat"] - q[1] / k["lat"], 6)]  # noqa: E731
    out = {}
    for name, z in zs.items():
        if isinstance(z, str):
            continue
        lines = [xz(c) for c in z["corners"]]
        poly = offset(lines, z.get("out_m") or [0] * len(lines))
        out[name] = {"what": z.get("what"), "xz": poly, "lonlat": [ll(q) for q in poly], "centre_lines_xz": lines}
    for name, z in zs.items():
        if isinstance(z, str):
            out[name] = dict(out[z], same_as=z)
    return out


def inside_mask(poly: list, X0: float, Z0: float, cell: float, nx: int, nz: int) -> np.ndarray:
    """Which raster cells' centres lie inside a convex polygon (by the half-planes of its sides)."""
    xs = X0 + (np.arange(nx) + 0.5) * cell
    zs = Z0 + (np.arange(nz) + 0.5) * cell
    X, Z = np.meshgrid(xs, zs)
    P = np.asarray(poly, dtype=float)
    sign = None
    ok = np.ones_like(X, dtype=bool)
    for a, b in zip(P, np.roll(P, -1, axis=0)):
        s = (b[0] - a[0]) * (Z - a[1]) - (b[1] - a[1]) * (X - a[0])
        if sign is None:
            c = P.mean(0)
            sign = np.sign((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
        ok &= s * sign >= 0
    return ok


def encode(grid: np.ndarray) -> np.ndarray:
    """The walk raster's run-length code, as ``build_walk`` writes it (code << 24 | length, runs up to 2^24 - 1)."""
    flat = grid.ravel()
    change = np.flatnonzero(np.diff(flat)) + 1
    starts = np.concatenate([[0], change])
    lengths = np.diff(np.concatenate([starts, [flat.size]]))
    vals, lens = [], []
    for s, ln in zip(starts, lengths):
        v = int(flat[s])
        while ln > 0:
            take = min(int(ln), (1 << 24) - 1)
            vals.append(v)
            lens.append(take)
            ln -= take
    return (np.array(vals, dtype=np.uint32) << 24) | np.array(lens, dtype=np.uint32)


def fence(index: dict, out: Path, grid: np.ndarray, poly: list) -> dict:
    """Apply the walkable fence (``poly``, plan metres) to the built walk raster, walk graph and standing people."""
    w = index["walk"]
    codes = w["codes"]
    inside = inside_mask(poly, w["x0"], w["z0"], w["cell"], w["nx"], w["nz"])
    g = grid.copy()
    moved = 0
    for kind, sc in SCENERY.items():
        sel = (g == codes[kind]) & ~inside
        g[sel] = sc
        moved += int(sel.sum())
    runs = encode(g)
    (out / w["file"]).write_bytes(runs.astype("<u4").tobytes())
    w["codes"] = {**codes, **{f"scenery_{k}": v for k, v in SCENERY.items()}}
    w["lift"] = {**w["lift"], **{f"scenery_{k}": w["lift"][k] for k in SCENERY}}
    w["runs"], w["bytes"] = len(runs), (out / w["file"]).stat().st_size
    w["cells"] = {name: int((g == c).sum()) for name, c in w["codes"].items()}
    w["fenced_cells"] = moved

    # the walk graph: the ways wholly inside the fence (half a metre of slack)
    from shapely import contains_xy, prepare  # (here: zones is read by the harness's Python too, which has no shapely)
    from shapely.geometry import Polygon
    pg = Polygon(poly).buffer(0.5)
    prepare(pg)
    wn = json.loads((out / "walknet.json").read_text())
    before = {"nodes": len(wn["nodes"]), "edges": len(wn["edges"])}
    keep = [e for e in wn["edges"] if bool(np.all(contains_xy(pg, np.asarray(e["pts"])[:, 0], np.asarray(e["pts"])[:, 1])))]
    n = len(wn["nodes"])
    adj = [[] for _ in range(n)]
    for e in keep:
        adj[e["a"]].append(e["b"])
        adj[e["b"]].append(e["a"])
    comp, length = [-1] * n, []
    for s in range(n):
        if comp[s] >= 0 or not adj[s]:
            continue
        c = len(length)
        comp[s], stack = c, [s]
        length.append(0.0)
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if comp[v] < 0:
                    comp[v] = c
                    stack.append(v)
    for e in keep:
        length[comp[e["a"]]] += e["len"]
    keep = [e for e in keep if length[comp[e["a"]]] >= MIN_PIECE_M]
    used = sorted({e["a"] for e in keep} | {e["b"] for e in keep})
    renum = {q: i for i, q in enumerate(used)}
    wn["nodes"] = [wn["nodes"][q] for q in used]
    for e in keep:
        e["a"], e["b"] = renum[e["a"]], renum[e["b"]]
    wn["edges"] = keep
    for key in ("doors", "shelters", "parks"):
        wn[key] = [dict(d, node=renum[d["node"]]) for d in wn.get(key, []) if d.get("node") in renum]
    c = wn["counts"]
    c.update({"nodes": len(wn["nodes"]), "edges": len(keep), "pavement_m": round(sum(e["len"] for e in keep if e["kind"] == "pave")),
              "crossings": sum(e["kind"] == "cross" for e in keep), "corners": sum(e["kind"] == "corner" for e in keep),
              "doors": len(wn["doors"]), "shelters": len(wn["shelters"]), "parks": len(wn.get("parks", [])),
              "parts": len({comp[q] for q in used}),
              "fenced": {"before": before, "dropped_edges": before["edges"] - len(keep)}})
    (out / "walknet.json").write_text(json.dumps(wn, separators=(",", ":"), ensure_ascii=False))
    index["walknet"]["counts"] = c

    people = index.get("people") or []
    index["people"] = [p for p in people if bool(contains_xy(pg, p["at"][0], p["at"][1]))]
    return {"walk_cells_fenced": moved, "walknet_edges": [before["edges"], len(keep)],
            "people": [len(people), len(index["people"])]}
