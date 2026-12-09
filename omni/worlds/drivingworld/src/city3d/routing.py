# C07, the car's navigation data: a routing graph of the road network the traffic drives, and a place index
"""The car's navigation reads two files the build writes beside the road network's blocks:

| file | what |
|---|---|
| ``data/route/graph.bin`` | every link of the road network (``data/network/*.json``, C06) once: its two junctions, length, posted speed, street name, road class, three points (start, middle, end) and its moves (the links it may turn into, and how), as typed arrays after a JSON header (the tile files' layout: a little-endian uint32 header length, the header, the arrays) |
| ``data/route/places.json`` | what a place search finds: the map's named places (cities and neighbourhoods), parks and squares, waters, named buildings (OSM names; DataSF's footprints have none), every street by name, the crossings of two named streets, and a few landmarks named in ``config/world.yaml`` (``car.places``, each with its source) that the map has under another name |

Nothing here is computed the way the page routes: the page finds its routes on ``graph.bin`` itself
(``web/src/car/route.js``). The places come from the frozen release's own features, read once.
"""
from __future__ import annotations

import gzip
import json
import struct
from collections import defaultdict
from pathlib import Path

import numpy as np

from .dem import Frame  # (the 3D build's own frame, PROJ's transverse Mercator, as build.py places the spots)

MOVE_TYPES = ("straight", "right", "left", "u-turn")
ROUTE_FORMAT = "californiaworld-route/1"


def read_links(network: Path) -> tuple[dict, dict]:
    """Every link and junction of the network's blocks, once (a link through several blocks is in each)."""
    links, nodes = {}, {}
    for f in sorted(network.glob("*.json")):
        doc = json.loads(f.read_text())
        for L in doc["links"]:
            links.setdefault(L["index"], L)
        for n in doc["nodes"]:
            nodes.setdefault(n["id"], n)
    return links, nodes


def write_graph(links: dict, out: Path) -> dict:
    ids = sorted(links)
    pos = {i: k for k, i in enumerate(ids)}
    names, name_of = [], {}
    classes, class_of = [], {}

    def code(table, index, value):
        if value not in index:
            index[value] = len(table)
            table.append(value)
        return index[value]

    n = len(ids)
    frm = np.zeros(n, np.int32)
    to = np.zeros(n, np.int32)
    length = np.zeros(n, np.float32)
    mph = np.zeros(n, np.float32)
    name = np.zeros(n, np.int32)
    cls = np.zeros(n, np.int32)
    pts = np.zeros((n, 6), np.float32)
    first = np.zeros(n + 1, np.int32)
    move_to, move_type = [], []
    for k, i in enumerate(ids):
        L = links[i]
        frm[k], to[k], length[k], mph[k] = L["from"], L["to"], L["len"], L["mph"]
        name[k] = code(names, name_of, L.get("name") or "")
        cls[k] = code(classes, class_of, L.get("cls") or "")
        P = L["pts"]
        mid = P[len(P) // 2] if len(P) > 2 else [(P[0][0] + P[-1][0]) / 2, (P[0][1] + P[-1][1]) / 2]
        pts[k] = [P[0][0], P[0][1], mid[0], mid[1], P[-1][0], P[-1][1]]
        first[k] = len(move_to)
        for m in L["moves"]:
            if m["to"] in pos:
                move_to.append(pos[m["to"]])
                move_type.append(MOVE_TYPES.index("u-turn" if m.get("uturn") else m["type"]))
    first[n] = len(move_to)
    arrays = [("link", np.asarray(ids, np.int32)), ("from", frm), ("to", to), ("len", length), ("mph", mph), ("name", name),
              ("cls", cls), ("pts", pts.ravel()), ("first", first), ("moveTo", np.asarray(move_to, np.int32)),
              ("moveType", np.asarray(move_type, np.uint8))]
    sections, offset, blobs = {}, 0, []
    for key, a in arrays:
        b = a.tobytes()
        sections[key] = {"type": str(a.dtype), "offset": offset, "count": int(a.size)}
        pad = (-len(b)) % 4
        blobs.append(b + b"\0" * pad)
        offset += len(b) + pad
    header = {"format": ROUTE_FORMAT, "links": n, "moves": len(move_to), "names": names, "classes": classes,
              "moveTypes": list(MOVE_TYPES), "sections": sections}
    hb = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode()
    hb += b" " * ((-len(hb)) % 4)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(struct.pack("<I", len(hb)) + hb + b"".join(blobs))
    return {"links": n, "moves": len(move_to), "names": len(names), "bytes": out.stat().st_size}


def _centre(geom: dict) -> tuple[float, float] | None:
    t, c = geom.get("type"), geom.get("coordinates")
    if not c:
        return None
    if t == "Point":
        return float(c[0]), float(c[1])
    if t == "Polygon":
        ring = np.asarray(c[0], float)
    elif t == "MultiPolygon":
        ring = np.asarray(max(c, key=lambda p: len(p[0]))[0], float)
    elif t == "LineString":
        ring = np.asarray(c, float)
    else:
        return None
    return float(ring[:, 0].mean()), float(ring[:, 1].mean())


PLACE_KINDS = {"place": "place", "area": "park or square", "water": "water", "footprint": "building", "part": "building"}


def places(release: Path, links: dict, nodes: dict, frame: Frame, aliases: list[dict]) -> dict:
    """The place index: named features of the release, every street by name, crossings of two named streets, and the
 landmarks config names (each with its source)."""
    found = []
    ends = defaultdict(set)  # a street line's end (to the half metre) -> the street names that end there
    with gzip.open(release, "rt") as fh:
        for line in fh:
            # (C11: every fuel station of the map, named or not: OSM's amenity=fuel on its canopy, ODbL)
            fuel = '"amenity":"fuel"' in line or '"amenity": "fuel"' in line
            if '"name"' not in line and not fuel:
                continue
            f = json.loads(line)
            p = f.get("properties") or {}
            if fuel and p.get("amenity") == "fuel" and p.get("kind") in ("footprint", "part", "area", "place"):
                xz = _centre(f.get("geometry") or {})
                if xz:
                    nm = p.get("name") or ""
                    label = nm if "fuel station" in nm.lower() else " ".join(v for v in (nm, "fuel station") if v)
                    found.append({"name": label + (f", {p['address']}" if p.get("address") else ""), "kind": "fuel station",
                                  "xz": [round(xz[0], 1), round(xz[1], 1)], "city": p.get("city"), "source": "OpenStreetMap amenity=fuel (map2d)"})
                continue
            if p.get("kind") in ("street", "roadway") and p.get("name") and (f.get("geometry") or {}).get("type") == "LineString":
                c = f["geometry"]["coordinates"]
                for x, z in (c[0], c[-1]):
                    ends[(round(x * 2), round(z * 2))].add(p["name"])
                continue
            kind = PLACE_KINDS.get(p.get("kind"))
            if not kind or not p.get("name"):
                continue
            xz = _centre(f.get("geometry") or {})
            if xz:
                found.append({"name": p["name"], "kind": kind, "xz": [round(xz[0], 1), round(xz[1], 1)],
                              "city": p.get("city"), "source": "the map (map2d)"})
    for a in aliases:
        x, z = (float(v) for v in frame.xz(*a["lonlat"]))
        found.append({"name": a["name"], "kind": a.get("kind", "landmark"), "xz": [round(x, 1), round(z, 1)],
                      "city": a.get("city"), "source": a["source"], "within": a.get("within")})
    # every street by name: a point on it (its longest link's middle), and where two named streets meet
    by_name, at_node = defaultdict(list), defaultdict(set)
    for L in links.values():
        nm = L.get("name") or ""
        if not nm:
            continue
        by_name[nm].append(L)
        at_node[L["from"]].add(nm)
        at_node[L["to"]].add(nm)
    # (the map's own street lines too, car-free ones among them: Market Street in San Francisco is not driven, but
    # "Market and 4th" is a place to go to)
    street_names = set(by_name) | {n for ns in ends.values() for n in ns}
    streets = sorted(street_names)
    sid = {s: i for i, s in enumerate(streets)}
    street_xz = []
    first_end = {}
    for (x2, z2), ns in ends.items():
        for nm in ns:
            first_end.setdefault(nm, [round(x2 / 2, 1), round(z2 / 2, 1)])
    for s in streets:
        if s in by_name:
            L = max(by_name[s], key=lambda q: q["len"])
            P = L["pts"]
            m = P[len(P) // 2]
            street_xz.append([round(m[0], 1), round(m[1], 1)])
        else:
            street_xz.append(first_end[s])
    crossings, seen = [], set()

    def cross(names, x, z):
        ns = sorted(names)
        for i in range(len(ns)):
            for j in range(i + 1, len(ns)):
                key = (ns[i], ns[j], round(x / 25), round(z / 25))
                if key in seen:
                    continue
                seen.add(key)
                crossings.append([sid[ns[i]], sid[ns[j]], round(x, 1), round(z, 1)])
    for nid, names in at_node.items():
        if len(names) >= 2 and nid in nodes:
            cross(names, nodes[nid]["x"], nodes[nid]["z"])
    for (x2, z2), names in ends.items():
        if len(names) >= 2:
            cross(names, x2 / 2, z2 / 2)
    return {"format": "californiaworld-places/1", "places": found, "streets": streets, "streetXz": street_xz,
            "crossings": crossings, "counts": {"places": len(found), "streets": len(streets), "crossings": len(crossings)}}


def build_routing(cfg: dict, data: Path, release: Path, log=print, index: dict | None = None) -> dict:
    """data/route/graph.bin and places.json from the built network and the release; returns the index's entry.
 ``index`` the index as it is being built (C11: a whole build, whose index.json is written only at its end), else
 the one on disk."""
    index = index if index is not None else json.loads((data / "index.json").read_text())
    links, nodes = read_links(data / index["network"]["dir"])
    route = data / "route"
    g = write_graph(links, route / "graph.bin")
    frame = Frame(index["frame"]["origin"]["lon"], index["frame"]["origin"]["lat"]) if "origin" in index["frame"] else None
    if frame is None:
        raise SystemExit("index.json has no frame origin")
    P = places(release, links, nodes, frame, cfg.get("car", {}).get("places", []))
    (route / "places.json").write_text(json.dumps(P, separators=(",", ":"), ensure_ascii=False))
    out = {"dir": "route", "graph": g, "places": P["counts"], "places_bytes": (route / "places.json").stat().st_size}
    log(f"route: {g['links']} links, {g['moves']} moves, {g['bytes'] / 1e6:.1f} MB; places {P['counts']}")
    return out
