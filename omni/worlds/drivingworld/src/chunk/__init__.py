# C11b, the map cut-out: a drive runs on the part of the Bay Area it needs, its chunk, never the whole map
"""The map cut-out (C11b). A drive's chunk is the part of the built Bay Area
(``experiments/world/city3d/``) its car can reach on the call: the start, the destination and every route the
navigation offers between them, with a margin round them for a missed turn or exit and its way back. Everything the
call uses comes from the chunk alone: the road network and its traffic, the routing graph, the places and fuel
stations a search finds, the tiles the cameras draw, the walk graphs, and the 2D map the car's screen draws (from the
frozen release map2d). Nothing outside it is there to load but the roads that lead out of it and back: a search for
a place outside it finds nothing.

The edge (after us101-south ``c11b_text_1`` stood seven minutes at Hayes Street's end): a chunk never
makes a road end that does not end on the whole map. Every link inside keeps every way on the whole map gives it; a way
on that leaves the bounds is kept with the shortest way back in (``chunk.way_back_m``), as a driver who turns off at
the edge comes round the block; only a way on with no way back within that reach (a freeway leaving the region) is
cut, and a link left with none is an exit (``exit``, ``chunkEdge``), where the traffic leaves the map. The bounds take
in, besides the routes, each route's recovery from every wrong move at every junction with a choice along it
(``chunk.recover``): the missed turn's way back, and on a highway the stretch to the next exit and back.

 from chunk import chunk_for
 c = chunk_for("ferry-to-park") # -> Chunk: c.page (a page folder the sidecar serves), c.bounds, c.counts

The bounds come from the scenario's own start and destination and the routes between them (``web/tools/
chunk-routes.mjs``, the car's own ``routeOptions``), grown by ``chunk.margin_m`` (``config/world.yaml``) on every side;
a scenario may name its own instead (``drive.chunk``: ``bbox: [x0, z0, x1, z1]`` or ``area: <name>`` of
``chunk.areas``), and points the bounds must take in (``drive.chunk.room``: a missed exit's way back). A chunk is
written once, under ``experiments/chunks/<id>/``, its id the hash of its bounds, its settings and the built page's own
files (``index.json``, the routing graph and the places), so the same drive on the same build always runs on the same
chunk, byte for byte; a changed build makes a new one.

Standard library and yaml only: the harness's interpreter imports it (``src/runtime/run.py``) as the map's does.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import time
from array import array
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import yaml

ROOT = Path(__file__).resolve().parents[2]
FORMAT = "californiaworld-chunk/2"  # (2: the ways back at the edge and the recovery routes)
ROUTE_FORMAT = "californiaworld-route/1"
# (the page's own files and folders, served beside data/: the code, the models, the sounds)
PAGE_FILES = ("index.html", "assets", "audio", "models")
# the 2D map's kinds the car's screen draws (src/car/bigscreen.js, from the frozen release)
MAP_KINDS = ("street", "roadway", "area", "water", "footprint", "part", "rail", "place")


@dataclass
class Chunk:
    """One chunk: where it is, what it holds, and the page folder that serves only it."""
    id: str
    scenario: Optional[str]
    bounds: list            # [x0, z0, x1, z1], metres in the build's frame (x east, z south): the drivable part
    reach: list             # the bounds and the ways back that leave them: what the network holds
    view: list              # the bounds grown by the cameras' reach (chunk.view_m): the tiles drawn
    horizon: list           # the bounds grown by chunk.horizon_m: the far hills' coarse tiles
    how: str                # "routes" (from the scenario's routes), "bbox" or "area:<name>"
    margin_m: float
    page: str               # the page folder (index.html and data/), for CALIFORNIAWORLD_CITY3D_PAGE
    source: str             # the whole built page it was cut from
    keys: dict              # what its id is the hash of
    counts: dict = field(default_factory=dict)
    routes: list = field(default_factory=list)  # the route options it was made round: id, minutes, km
    destination: Optional[dict] = None
    built_s: float = 0.0
    cached: bool = False
    signs: bool = False     # the road signs cut with it (data/signs/), the page draws them
    freeway_signs: bool = False  # the freeway guide signs cut with it (data/freeway_signs.json), a task's switch

    @property
    def area_km2(self) -> float:
        return round((self.bounds[2] - self.bounds[0]) * (self.bounds[3] - self.bounds[1]) / 1e6, 2)

    def inside(self, x: float, z: float) -> bool:
        b = self.bounds
        return b[0] <= x <= b[2] and b[1] <= z <= b[3]

    def summary(self) -> dict:
        """What a record keeps of the chunk it ran on (task.json)."""
        out = {"id": self.id, "bounds": self.bounds, "how": self.how, "margin_m": self.margin_m, "area_km2": self.area_km2,
               "counts": self.counts, "keys": self.keys}
        if self.signs:  # (a chunk from before the signs, or cut without them, says nothing: its record is as it was)
            out["signs"] = True
        if self.freeway_signs:  # (likewise: only a task that asks for them has them)
            out["freeway_signs"] = True
        return out


# ---------------------------------------------------------------------------------------------------------- settings
def _cfg(root: Path) -> dict:
    return yaml.safe_load((root / "config/world.yaml").read_text())


def _path(root: Path, cfg: dict, key: str, env: str) -> Path:
    v = os.environ.get(env) or cfg["paths"][key]
    p = Path(v)
    return (p if p.is_absolute() else root / p).resolve()


def settings(root: Path = ROOT) -> dict:
    """``config/world.yaml`` ``chunk``: margin_m, view_m, horizon_m, areas."""
    c = dict(_cfg(root).get("chunk") or {})
    c.setdefault("margin_m", 600.0)
    c.setdefault("view_m", 800.0)
    c.setdefault("horizon_m", 6000.0)
    c.setdefault("areas", {})
    c.setdefault("recover", True)
    c.setdefault("way_back_m", 3000.0)
    c.setdefault("grow_m", 20000.0)
    return c


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def grow(b, m: float) -> list:
    return [round(b[0] - m, 1), round(b[1] - m, 1), round(b[2] + m, 1), round(b[3] + m, 1)]


def meets(a, b) -> bool:
    """Two boxes [x0, z0, x1, z1] overlap."""
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _in(b, x, z) -> bool:
    return b[0] <= x <= b[2] and b[1] <= z <= b[3]


# ------------------------------------------------------------------------------------------------------------ bounds
def scenario_drive(root: Path, scenario: str) -> dict:
    f = root / "config/scenarios" / f"{scenario}.yaml"
    if not f.is_file():
        raise SystemExit(f"no scenario {scenario!r} (config/scenarios/{scenario}.yaml)")
    return yaml.safe_load(f.read_text())["drive"]


def route_options(root: Path, data: Path, start: dict, destination: str, via=(), freeway: bool = False, recover: bool = False) -> dict:
    """The navigation's route options from the start to the destination on a page's data (web/tools/chunk-routes.mjs);
 with ``recover``, each option's recovery routes too (``recover``: from every wrong move at a junction along it)."""
    cmd = [shutil.which("node") or "node", str(root / "web/tools/chunk-routes.mjs"), str(data), str(start["x"]), str(start["z"]),
           str(start.get("heading") or 0), *destination.split()]
    if via:
        cmd += ["--via", ";".join(f"{x},{z}" for x, z in via)]
    if freeway:
        cmd.append("--freeway")
    if recover:
        cmd.append("--recover")
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=600, cwd=root / "web")
    if out.returncode != 0:
        raise RuntimeError(f"chunk-routes: {out.stderr.strip()[-400:]}")
    return json.loads(out.stdout)


def bounds_for(root: Path, drive: dict, source: Path, cs: dict) -> tuple[list, str, list, Optional[dict]]:
    """The drivable bounds, how they were found, the routes they were made round, and the destination found."""
    own = drive.get("chunk") or {}
    margin = float(own.get("margin_m", cs["margin_m"]))
    room = [tuple(p) for p in own.get("room") or []]
    if own.get("bbox"):
        x0, z0, x1, z1 = (float(v) for v in own["bbox"])
        return [min(x0, x1), min(z0, z1), max(x0, x1), max(z0, z1)], "bbox", [], None
    if own.get("area"):
        a = cs["areas"].get(own["area"])
        if not a:
            raise SystemExit(f"no chunk area {own['area']!r} (config/world.yaml chunk.areas)")
        return [float(v) for v in a["bbox"]], f"area:{own['area']}", [], None
    start = dict(drive["start"])
    if "spot" in start:  # (one of the build's named spots, index.json spots)
        sp = next((q for q in json.loads((source / "data/index.json").read_text())["spots"] if q["id"] == start["spot"]), None)
        if not sp:
            raise SystemExit(f"no spot {start['spot']!r} in the built map")
        start.update(x=sp["xz"][0], z=sp["xz"][1], heading=start.get("heading", sp.get("heading", 0)))
    recover = bool(own.get("recover", cs["recover"]))
    r = route_options(root, source / "data", start, drive["destination"], room, bool(start.get("freeway")), recover)
    if not r["dest"] or not r["options"]:
        raise SystemExit(f"no route from the start to {drive['destination']!r}: the chunk has nothing to be made round")
    # (the start, the destination, every option, every recovery route and the scenario's room points: the margin round all)
    ways = r["options"] + (r.get("recover") or [])
    xs = [start["x"], r["dest"]["xz"][0]] + [p[0] for o in ways for p in o["pts"]] + [p[0] for p in room]
    zs = [start["z"], r["dest"]["xz"][1]] + [p[1] for o in ways for p in o["pts"]] + [p[1] for p in room]
    b = grow([min(xs), min(zs), max(xs), max(zs)], margin)
    routes = [{"id": o["id"], "minutes": round(o["seconds"] / 60, 2), "km": round(o["metres"] / 1000, 2), "via": o["via"], "freeway": o["freeway"],
               "links": len(o["links"])} for o in r["options"]]
    if recover:
        rec = r.get("recover") or []
        routes.append({"id": "recover", "routes": len(rec), "longest_km": round(max((q["metres"] for q in rec), default=0) / 1000, 2)})
    return b, "routes", routes, r["dest"]


# ------------------------------------------------------------------------------------------------------ the cut-outs
T = {"int32": "i", "float32": "f", "uint8": "B"}


def read_graph(src: Path) -> tuple[dict, dict]:
    """data/route/graph.bin: its header and its sections (link: the network's link index; from, to, len, pts: three
 points a link; first, moveTo, moveType: its moves), as src/car/route.js parseGraph reads it."""
    buf = src.read_bytes()
    n = struct.unpack_from("<I", buf, 0)[0]
    header = json.loads(buf[4:4 + n].decode())
    if header["format"] != ROUTE_FORMAT:
        raise SystemExit(f"route graph: {header['format']}")
    base = 4 + n
    a = {}
    for k, s in header["sections"].items():
        arr = array(T[s["type"]])
        arr.frombytes(buf[base + s["offset"]: base + s["offset"] + s["count"] * arr.itemsize])
        a[k] = arr
    return header, a


def way_back(a: dict, j: int, home, cap: float) -> Optional[list]:
    """The shortest way (graph indices, by length) from link ``j`` to a link of ``home``, within ``cap`` metres: the
 links driven before the one reached; None when there is none that near."""
    import heapq
    dist, prev, q = {j: 0.0}, {j: -1}, [(0.0, j)]
    first, to, ln = a["first"], a["moveTo"], a["len"]
    while q:
        c, i = heapq.heappop(q)
        if c > dist[i]:
            continue
        if i in home:
            out = []
            i = prev[i]
            while i >= 0:
                out.append(i)
                i = prev[i]
            return out[::-1]
        c2 = c + ln[i]
        if c2 > cap:
            continue
        for m in range(first[i], first[i + 1]):
            k = to[m]
            if c2 < dist.get(k, math.inf):
                dist[k], prev[k] = c2, i
                heapq.heappush(q, (c2, k))
    return None


def close_edge(a: dict, inside: set, cap: float, grow_cap: float = 0.0) -> tuple[set, set, list, list]:
    """The links a chunk keeps: those inside, and for every way on of theirs that leaves them the shortest way back in
 (``way_back``, within ``cap``), so that no link reads as the end of the road unless it ends on the whole map. A way
 on with none that near (a freeway leaving, the Bay Bridge east with no turn back short of Oakland) grows the chunk
 by its way back, within ``grow_cap``: each such is listed (grown). Returns the kept links, the ways back's own
 links, the grown ways (from, to, metres) and the moves (from, to) with no way back even then (cut, as before)."""
    keep, added, grown, lead_out = set(inside), set(), [], []
    for i in sorted(inside):
        for m in range(a["first"][i], a["first"][i + 1]):
            j = a["moveTo"][m]
            if j in keep:
                continue
            path = way_back(a, j, keep, cap)
            if path is None and grow_cap > cap:
                path = way_back(a, j, keep, grow_cap)
                if path is not None:
                    grown.append((i, j, round(sum(a["len"][q] for q in path))))
            if path is None:
                lead_out.append((i, j))
                continue
            keep.update(path)
            added.update(path)
    return keep, added, grown, lead_out


def cut_graph(a: dict, header: dict, dst: Path, keep: set) -> dict:
    """data/route/graph.bin with only the links (graph indices) ``keep`` holds, and their moves among them."""
    N = len(a["link"])
    keep = [i in keep for i in range(N)]
    new_of = {}
    for i in range(N):
        if keep[i]:
            new_of[i] = len(new_of)
    out = {k: array(T[header["sections"][k]["type"]]) for k in header["sections"]}
    edge = 0
    for i in range(N):
        if not keep[i]:
            continue
        for k in ("link", "from", "to", "len", "mph", "name", "cls"):
            out[k].append(a[k][i])
        out["pts"].extend(a["pts"][i * 6: i * 6 + 6])
        out["first"].append(len(out["moveTo"]))
        left = 0
        for m in range(a["first"][i], a["first"][i + 1]):
            j = a["moveTo"][m]
            if j in new_of:
                out["moveTo"].append(new_of[j])
                out["moveType"].append(a["moveType"][m])
            else:
                left += 1
        if left and out["first"][-1] == len(out["moveTo"]):
            edge += 1
    out["first"].append(len(out["moveTo"]))
    # (the names and classes tables kept whole: the arrays index them; unused names are a few bytes each)
    sections, offset, blobs = {}, 0, []
    for key in header["sections"]:
        b = out[key].tobytes()
        sections[key] = {"type": header["sections"][key]["type"], "offset": offset, "count": len(out[key])}
        pad = (-len(b)) % 4
        blobs.append(b + b"\0" * pad)
        offset += len(b) + pad
    h2 = {**header, "links": len(out["link"]), "moves": len(out["moveTo"]), "sections": sections}
    hb = json.dumps(h2, separators=(",", ":"), ensure_ascii=False).encode()
    hb += b" " * ((-len(hb)) % 4)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(struct.pack("<I", len(hb)) + hb + b"".join(blobs))
    return {"links": len(out["link"]), "of": N, "moves": len(out["moveTo"]), "edge_links": edge, "bytes": dst.stat().st_size}


def cut_places(src: Path, dst: Path, b: list) -> dict:
    """data/route/places.json with only what lies inside the bounds: places, streets with a point or crossing inside,
 crossings inside (the streets renumbered)."""
    P = json.loads(src.read_text())
    places = [p for p in P["places"] if _in(b, *p["xz"])]
    crossings = [c for c in P["crossings"] if _in(b, c[2], c[3])]
    used = {c[0] for c in crossings} | {c[1] for c in crossings} | {i for i, xz in enumerate(P["streetXz"]) if _in(b, *xz)}
    old = sorted(used)
    new_of = {o: k for k, o in enumerate(old)}
    out = {"format": P["format"], "places": places, "streets": [P["streets"][o] for o in old], "streetXz": [P["streetXz"][o] for o in old],
           "crossings": [[new_of[c[0]], new_of[c[1]], c[2], c[3]] for c in crossings]}
    out["counts"] = {"places": len(places), "streets": len(old), "crossings": len(crossings),
                     "fuel_stations": sum(1 for p in places if p.get("kind") == "fuel station")}
    dst.write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False))
    return {**out["counts"], "of": P["counts"]}


def _link_in(L: dict, b: list) -> bool:
    return any(_in(b, p[0], p[1]) for p in L["pts"])


def network_docs(src_dir: Path, blocks: list, grid: dict, box: list) -> dict:
    """The road network's block files whose block meets ``box``: file name to (its entry, its document)."""
    B, x0, z0 = grid["block"], grid["x0"], grid["z0"]
    docs = {}
    for e in blocks:
        i, k = e["t"]
        if meets([x0 + i * B, z0 + k * B, x0 + (i + 1) * B, z0 + (k + 1) * B], box):
            docs[e["file"]] = (e, json.loads((src_dir / e["file"]).read_text()))
    return docs


def network_inside(docs: dict, b: list) -> set:
    """The network's links (their index) with a point inside the bounds."""
    return {L["index"] for _e, d in docs.values() for L in d["links"] if _link_in(L, b)}


def cut_network(docs: dict, dst_dir: Path, keep: set, way: set) -> tuple[list, dict]:
    """The road network's blocks, each with only the links ``keep`` holds (the inside and the ways back, ``way``,
 marked ``wayBack``), their moves among them; a link whose every way on was cut is an exit (``exit``,
 ``chunkEdge``), where the traffic leaves the map."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    kept_blocks, edge, links, nodes = [], set(), 0, 0
    for name in sorted(docs):
        e, d = docs[name]
        Ls = []
        for L in d["links"]:
            if L["index"] not in keep:
                continue
            L = dict(L)
            moves = [m for m in L["moves"] if m["to"] in keep]
            if len(moves) < len(L["moves"]) and not moves:
                L["exit"], L["chunkEdge"] = True, True
                edge.add(L["index"])
            L["moves"] = moves
            if L["index"] in way:
                L["wayBack"] = True
            if L.get("cross"):
                L["cross"] = [c for c in L["cross"] if c[1] in keep] or None
                if L["cross"] is None:
                    del L["cross"]
            Ls.append(L)
        if not Ls:
            continue
        ids = {L["from"] for L in Ls} | {L["to"] for L in Ls}
        Ns = [n for n in d["nodes"] if n["id"] in ids]
        Zs = [z for z in d["zebras"] if z.get("node") in ids]
        (dst_dir / name).write_text(json.dumps({"block": d["block"], "links": Ls, "nodes": Ns, "zebras": Zs}, separators=(",", ":")))
        kept_blocks.append({**e, "links": len(Ls), "bytes": (dst_dir / name).stat().st_size})
        links += len(Ls)
        nodes += len(Ns)
    return kept_blocks, {"links": len(keep), "link_rows": links, "nodes": nodes, "edge_exits": len(edge), "way_back": len(way), "blocks": len(kept_blocks),
                         "of_blocks": len(docs)}


def cut_map2d(release: Path, dst: Path, boxes: list) -> dict:
    """The 2D map the car's screen draws (C11b), from the frozen release: its streets and roads (with their names,
 classes and lanes), parks and squares, water, buildings, rail and place names whose own box meets the bounds."""
    keepers = {"street": ("name", "lanes", "one_way", "classcode"), "roadway": ("name", "ref", "road", "osm_highway", "lanes", "one_way", "bridge", "tunnel", "layer"),
               "area": ("area", "name", "cars"), "water": ("water", "name"), "footprint": ("name", "height_m"), "part": ("name",),
               "rail": ("railway", "name", "underground", "cable_car"), "place": ("name", "place")}
    counts: dict = {}
    feats = []
    with gzip.open(release, "rt") as fh:
        for line in fh:
            k0 = line.find('"kind"')
            if k0 < 0:
                continue
            f = json.loads(line)
            p = f.get("properties") or {}
            kind = p.get("kind")
            if kind not in keepers:
                continue
            g = f.get("geometry") or {}
            pts = list(_coords(g.get("coordinates")))
            if not pts:
                continue
            xs, zs = [q[0] for q in pts], [q[1] for q in pts]
            fb = [min(xs), min(zs), max(xs), max(zs)]
            if not any(meets(fb, q) for q in boxes):
                continue
            props = {"kind": kind, **{k: p[k] for k in keepers[kind] if p.get(k) not in (None, False, "")}}
            feats.append({"type": "Feature", "properties": props, "geometry": {"type": g["type"], "coordinates": _round(g["coordinates"])}})
            counts[kind] = counts.get(kind, 0) + 1
    dst.write_text(json.dumps({"format": "californiaworld-map2d-chunk/1", "bounds": boxes[0], "release": "map2d",
                               "credit": "© OpenStreetMap contributors (ODbL), DataSF (PDDL)", "features": feats}, separators=(",", ":"), ensure_ascii=False))
    return {**counts, "bytes": dst.stat().st_size}


def _coords(c):
    if not c:
        return
    if isinstance(c[0], (int, float)):
        yield c
        return
    for x in c:
        yield from _coords(x)


def _round(c):
    if isinstance(c[0], (int, float)):
        return [round(c[0], 1), round(c[1], 1)]
    return [_round(x) for x in c]


# -------------------------------------------------------------------------------------------------------- the chunk
def chunk_for(scenario: Optional[str] = None, *, root: Path = ROOT, drive: Optional[dict] = None, source: Optional[Path] = None,
              log=None, signs: bool = False) -> Chunk:
    """A scenario's chunk (``config/scenarios/<scenario>.yaml``, or a ``drive`` given as it is there), from the cache
 when it has been cut before, else cut now from the built page (``source``, else ``paths.city3d_page``).

 ``signs``: the road signs the page built (``data/signs/``, ``src/city3d/signs.py``) are cut with it,
 their sha256 among the keys, so it is another chunk than the same drive's without them; without ``signs`` (every
 record from before them) the keys, the id and the chunk are exactly as before, and it has no signs."""
    root = Path(root)
    cfg = _cfg(root)
    cs = settings(root)
    drive = drive if drive is not None else scenario_drive(root, scenario)
    source = Path(source).resolve() if source else _path(root, cfg, "city3d_page", "CALIFORNIAWORLD_CITY3D_PAGE")
    # (a chunk's own page is no source: a drive run on a chunk asks again of the whole map it came from)
    meta = source / "chunk.json"
    if meta.is_file():
        source = Path(json.loads(meta.read_text())["source"])
    data = source / "data"
    if not (data / "index.json").is_file():
        raise SystemExit(f"{data}/index.json: no built page to cut a chunk from (scripts/build_city3d.py)")
    t0 = time.time()
    b, how, routes, dest = bounds_for(root, drive, source, cs)
    view, horizon = grow(b, cs["view_m"]), grow(b, cs["horizon_m"])
    # (the map's own files, never the page's code or the build's clock: a page rebuilt over the same map cuts the same
    # chunk; the network's and walk graphs' own hashes, the tiles' list, the routing graph, the places, the release)
    idx = json.loads((data / "index.json").read_text())
    way_m = float((drive.get("chunk") or {}).get("way_back_m", cs["way_back_m"]))
    grow_m = float((drive.get("chunk") or {}).get("grow_m", cs["grow_m"]))
    keys = {"format": FORMAT, "bounds": b, "view_m": cs["view_m"], "horizon_m": cs["horizon_m"], "way_back_m": way_m, "grow_m": grow_m,
            "recover": bool((drive.get("chunk") or {}).get("recover", cs["recover"])),
            "network": idx.get("network", {}).get("sha256"), "walknet": idx.get("walknet", {}).get("sha256"),
            "tiles": hashlib.sha256(json.dumps([idx.get("tiles"), idx.get("mid"), idx.get("far")], sort_keys=True).encode()).hexdigest(),
            "graph": _sha(data / "route/graph.bin"), "places": _sha(data / "route/places.json"), "release": idx.get("release", {}).get("sha256")}
    signs = bool(signs and (idx.get("signs") or {}).get("blocks"))
    if signs:
        keys["signs"] = idx["signs"]["sha256"]
    # (the freeway guide signs, src/city3d/freeway_signs.py: only a drive whose task says
    # "freeway_signs: true" has them, their sha256 among the keys; every other drive's keys, id and chunk are as before)
    fsigns = bool(drive.get("freeway_signs") and (idx.get("freeway_signs") or {}).get("file"))
    if fsigns:
        keys["freeway_signs"] = idx["freeway_signs"]["sha256"]
    cid = hashlib.sha256(json.dumps(keys, sort_keys=True).encode()).hexdigest()[:16]
    out = _path(root, cfg, "chunks", "CALIFORNIAWORLD_CHUNKS") / cid
    c = Chunk(id=cid, scenario=scenario, bounds=b, reach=b, view=view, horizon=horizon, how=how, margin_m=float((drive.get("chunk") or {}).get("margin_m", cs["margin_m"])),
              page=str(out), source=str(source), keys=keys, routes=routes, destination=dest, signs=signs,
              freeway_signs=fsigns)
    if (out / "chunk.json").is_file():
        done = json.loads((out / "chunk.json").read_text())
        c.counts, c.built_s, c.cached = done["counts"], done.get("built_s", 0.0), True
        c.signs = bool(done.get("signs", False))
        c.freeway_signs = bool(done.get("freeway_signs", False))
        c.reach, c.view, c.horizon = done["reach"], done["view"], done["horizon"]
        return c
    tmp = out.with_name(out.name + f".part{os.getpid()}")
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "data/route").mkdir(parents=True)
    for f in PAGE_FILES:
        if (source / f).exists():
            os.symlink(source / f, tmp / f)
    index = json.loads((data / "index.json").read_text())
    counts: dict = {}
    # the roads it keeps: those inside, and the ways back in from each way on that leaves them (close_edge); the
    # network's blocks over all of them, the tiles and the rest drawn round them (the reach)
    header, ga = read_graph(data / "route/graph.bin")
    net_dir = data / index["network"]["dir"]
    inside_gid = network_inside(network_docs(net_dir, index["network"]["blocks"], index["grid"], b), b)
    gi = {gid: i for i, gid in enumerate(ga["link"])}
    inside = {gi[g] for g in inside_gid if g in gi} | {i for i in range(len(ga["link"])) if any(_in(b, ga["pts"][i * 6 + k], ga["pts"][i * 6 + k + 1]) for k in (0, 2, 4))}
    keep_i, way_i, grown, lead_out = close_edge(ga, inside, way_m, grow_m)
    xs = [ga["pts"][i * 6 + k] for i in way_i for k in (0, 2, 4)]
    zs = [ga["pts"][i * 6 + k + 1] for i in way_i for k in (0, 2, 4)]
    lo, hi = (lambda v: math.floor(v * 10) / 10), (lambda v: math.ceil(v * 10) / 10)  # (outward: every point within)
    reach = [lo(min([b[0]] + xs)), lo(min([b[1]] + zs)), hi(max([b[2]] + xs)), hi(max([b[3]] + zs))]
    # (the cameras' tiles and the screen's map round the bounds and round each way back's own links, never the whole
    # box the ways back span: the Bay Bridge's way round by Oakland is a ribbon, not a rectangle)
    c.reach, c.horizon = reach, grow(reach, cs["horizon_m"])
    view, horizon = c.view, c.horizon
    ribbon = [view] + [grow([min(ga["pts"][i * 6 + k] for k in (0, 2, 4)), min(ga["pts"][i * 6 + k] for k in (1, 3, 5)),
                             max(ga["pts"][i * 6 + k] for k in (0, 2, 4)), max(ga["pts"][i * 6 + k] for k in (1, 3, 5))], cs["view_m"])
                       for i in sorted(way_i) if not all(_in(view, ga["pts"][i * 6 + k], ga["pts"][i * 6 + k + 1]) for k in (0, 2, 4))]
    keep_gid, way_gid = {ga["link"][i] for i in keep_i}, {ga["link"][i] for i in way_i}
    # the tiles the cameras draw (their reach round the bounds), the coarser ones out to the horizon
    for key, boxes in (("tiles", ribbon), ("mid", [horizon]), ("far", [horizon])):
        keep = [t for t in index.get(key) or [] if any(meets(t["box"], box) for box in boxes)]
        counts[key] = {"kept": len(keep), "of": len(index.get(key) or []), "bytes": sum(t.get("bytes", 0) for t in keep)}
        index[key] = keep
        (tmp / "data" / key).mkdir(exist_ok=True)
        for t in keep:
            rel = _tile_file(key, t)
            dst = tmp / "data" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if (data / rel).exists() and not dst.exists():
                os.symlink(data / rel, dst)
    # the road network, the routing graph, the places
    docs = network_docs(net_dir, index["network"]["blocks"], index["grid"], reach)
    # (the reach by the ways back's whole polylines, not only the routing graph's three points a link)
    wp = [q for _e, dd in docs.values() for L in dd["links"] if L["index"] in way_gid for q in L["pts"]]
    if wp:
        reach = [lo(min([reach[0]] + [q[0] for q in wp])), lo(min([reach[1]] + [q[1] for q in wp])),
                 hi(max([reach[2]] + [q[0] for q in wp])), hi(max([reach[3]] + [q[1] for q in wp]))]
        c.reach = reach
    blocks, counts["network"] = cut_network(docs, tmp / "data" / index["network"]["dir"], keep_gid, way_gid)
    counts["network"]["of_blocks"] = len(index["network"]["blocks"])
    # (the ways on whose way back is longer than way_back_m, the chunk grown by them, and those with none within grow_m:
    # cut, so their link may be an exit)
    names = header["names"]
    counts["network"]["grown"] = [{"from": f"L{ga['link'][i]}", "street": names[ga["name"][i]], "to": f"L{ga['link'][j]}", "metres": m} for i, j, m in grown]
    counts["network"]["lead_out"] = [{"from": f"L{ga['link'][i]}", "street": names[ga["name"][i]], "to": f"L{ga['link'][j]}"} for i, j in lead_out]
    index["network"] = {**index["network"], "blocks": blocks}
    counts["route"] = cut_graph(ga, header, tmp / "data/route/graph.bin", keep_i)
    counts["places"] = cut_places(data / "route/places.json", tmp / "data/route/places.json", b)
    # the downtowns' walk grids and walk graphs (the crowd), the still people and cars, the things, the spots
    for key in ("walk", "walknet"):
        if key in index and index[key].get("downtowns"):
            keep = [d for d in index[key]["downtowns"] if meets(d["box"], view)]
            index[key] = {**index[key], "downtowns": keep}
            d0 = index[key].get("dir", key)
            (tmp / "data" / d0).mkdir(exist_ok=True)
            for d in keep:
                os.symlink(data / d0 / d["file"], tmp / "data" / d0 / d["file"])
            counts[key] = [d["id"] for d in keep]
    life = json.loads((data / "life.json").read_text())
    life = {k: [q for q in v if _in(view, *q["at"])] for k, v in life.items()}
    (tmp / "data/life.json").write_text(json.dumps(life, separators=(",", ":")))
    things = json.loads((data / "things.json").read_text())
    things["kinds"] = {k: [q for q in v if _in(view, q[0], q[2])] for k, v in things["kinds"].items()}
    (tmp / "data/things.json").write_text(json.dumps(things, separators=(",", ":")))
    counts["life"] = {k: len(v) for k, v in life.items()}
    counts["things"] = sum(len(v) for v in things["kinds"].values())
    # (the road signs: the junctions within the cameras' view, each block's file written again with only
    # those; a chunk without them has no signs entry, so its page has no signs layer)
    if signs:
        index["signs"], counts["signs"] = cut_signs(data / index["signs"]["dir"], tmp / "data" / index["signs"]["dir"], index["signs"], view)
    else:
        index.pop("signs", None)
    if fsigns:
        index["freeway_signs"], counts["freeway_signs"] = cut_freeway_signs(data / index["freeway_signs"]["file"], tmp / "data" / index["freeway_signs"]["file"],
                                                                            index["freeway_signs"], view)
    else:
        index.pop("freeway_signs", None)
    # (the bridges' models and the raised roads' heights are the build's small tables, taken whole)
    for f in ("bridges.json", "levels.json"):
        os.symlink(data / f, tmp / "data" / f)
    if index.get("named"):
        index["named"] = [n for n in index["named"] if _in(view, n[2], n[3])]
    index["spots"] = [s for s in index.get("spots") or [] if _in(b, *s["xz"])]
    # the 2D map for the car's screen, from the frozen release
    release = _path(root, cfg, "releases", "CALIFORNIAWORLD_RELEASES") / "map2d" / "map2d_bayarea.ndjson.gz"
    counts["map2d"] = cut_map2d(release, tmp / "data/route/map2d.json", ribbon)
    index["chunk"] = {"id": cid, "bounds": b, "reach": reach, "view": view, "how": how}
    (tmp / "data/index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    c.counts, c.built_s = counts, round(time.time() - t0, 1)
    (tmp / "chunk.json").write_text(json.dumps(asdict(c), indent=1))
    if out.exists():  # (another run cut the same one meanwhile: theirs stands)
        shutil.rmtree(tmp)
    else:
        os.replace(tmp, out)
    if log:
        log(f"chunk {cid}: {c.area_km2} km2 ({how}), {counts['network']['links']} links, {counts['tiles']['kept']} tiles, {c.built_s} s")
    return c


def cut_signs(src_dir: Path, dst_dir: Path, entry: dict, view: list) -> tuple[dict, dict]:
    """The road signs' block files with only the junctions (and the speed limit signs) inside ``view``;
 the index's entry for them. A block file from before the speed limit signs has no ``limits`` and is cut as before."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    blocks, junctions, posts, limits = [], 0, 0, 0
    for b in entry["blocks"]:
        doc = json.loads((src_dir / b["file"]).read_text())
        keep = [j for j in doc["junctions"] if _in(view, j["x"], j["z"])]
        lim = [q for q in doc.get("limits", []) if _in(view, q[0], q[1])]
        if not keep and not lim:
            continue
        doc["junctions"] = keep
        if "limits" in doc:
            doc["limits"] = lim
        f = dst_dir / b["file"]
        f.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False))
        blocks.append({**b, "junctions": len(keep), "bytes": f.stat().st_size, **({"limits": len(lim)} if "limits" in b else {})})
        junctions += len(keep)
        posts += sum(len(j["posts"]) for j in keep)
        limits += len(lim)
    out = {**entry, "blocks": blocks, "bytes": sum(b["bytes"] for b in blocks), "chunk_of": entry.get("sha256")}
    return out, {"blocks": len(blocks), "junctions": junctions, "posts": posts, **({"limits": limits} if limits else {})}


def cut_freeway_signs(src: Path, dst: Path, entry: dict, view: list) -> tuple[dict, dict]:
    """The freeway guide signs standing inside ``view``; the index's entry for them."""
    doc = json.loads(src.read_text())
    doc["signs"] = [q for q in doc["signs"] if _in(view, q["x"], q["z"])]
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
    dst.write_text(text)
    out = {**entry, "bytes": dst.stat().st_size, "chunk_of": entry.get("sha256"), "counts": {**entry.get("counts", {}), "signs": len(doc["signs"])}}
    return out, {"signs": len(doc["signs"])}


def _tile_file(key: str, t: dict) -> str:
    """A tile's file under data/, as the page names it (src/real/layers/ground.js, far.js)."""
    i = t["t"]
    return f"tiles/{i[0]}/{i[1]}_{i[2]}.bin" if key == "tiles" else f"{key}/{i[1]}_{i[2]}.bin"


# ---------------------------------------------------------------------------------------------------------- the edge
def audit(c: Chunk) -> dict:
    """What a chunk's roads keep of the whole map's (scripts/check_task.py part B, tests/test_chunk.py):
 every link with a point inside the bounds has every way on the whole map gives it (``missing``: those that lost
 one), and no link of the chunk has no way on where the whole map has one (``false_ends``: the end of the road that
 is not one), from the chunk's own network files, as the engine reads them, against the whole map's routing graph
 (whose moves are the network's)."""
    _h, ga = read_graph(Path(c.source) / "data/route/graph.bin")
    full = {ga["link"][i]: {ga["link"][ga["moveTo"][m]] for m in range(ga["first"][i], ga["first"][i + 1])} for i in range(len(ga["link"]))}
    data = Path(c.page) / "data"
    index = json.loads((data / "index.json").read_text())
    seen, missing, false_ends, way = set(), [], [], 0
    for blk in index["network"]["blocks"]:
        for L in json.loads((data / index["network"]["dir"] / blk["file"]).read_text())["links"]:
            if L["index"] in seen:
                continue
            seen.add(L["index"])
            way += bool(L.get("wayBack"))
            mine, whole = {m["to"] for m in L["moves"]}, full.get(L["index"], set())
            if _link_in(L, c.bounds) and whole - mine:
                missing.append({"link": f"L{L['index']}", "street": L["name"], "lost": len(whole - mine)})
            if not mine and whole:
                false_ends.append({"link": f"L{L['index']}", "street": L["name"], "at": [round(v) for v in L["pts"][-1]]})
    return {"links": len(seen), "way_back": way, "missing": missing, "false_ends": false_ends}


def soak(c: Chunk, drive: dict, cars: int = 40, seed: int = 1, root: Path = ROOT) -> dict:
    """The detour soak (web/tools/chunk-soak.mjs): ``cars`` scripted cars a route option, from points along it, each
 making random wrong turns, told the way back by the navigation each time; on the chunk's own network and graph."""
    st = drive["start"]
    cmd = [shutil.which("node") or "node", str(root / "web/tools/chunk-soak.mjs"), str(Path(c.page) / "data"), str(st["x"]), str(st["z"]),
           str(st.get("heading") or 0), *drive["destination"].split(), "--cars", str(cars), "--seed", str(seed)]
    if st.get("freeway"):
        cmd.append("--freeway")
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=1200, cwd=root / "web")
    if out.returncode != 0:
        raise RuntimeError(f"chunk-soak: {out.stderr.strip()[-400:]}")
    return json.loads(out.stdout)
