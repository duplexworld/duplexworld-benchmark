# C11b, the map cut-out's tests: every route inside its chunk, the same route options as the whole map's, nothing outside, cut the same way twice
"""C11b : a drive's chunk (src/chunk/) against the whole built map it is cut from
(``paths.city3d_page``). Measured from the chunk's own files, as the page reads them, and the routes found by the
car's own navigation code (web/tools/chunk-routes.mjs). With no built map here the tests are skipped.

 $PY -m pytest tests/test_chunk.py -q
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config  # noqa: E402
from chunk import audit, chunk_for, route_options, soak  # noqa: E402

PAGE = config.path("city3d_page")
pytestmark = pytest.mark.skipif(not (PAGE / "data/route/graph.bin").is_file(), reason="the map is not built here")
DRIVES = [s for s in ("ferry-to-park", "soma-fidi", "us101-south") if (ROOT / "config/scenarios" / f"{s}.yaml").is_file()]


def drive_of(s: str) -> dict:
    import yaml
    return yaml.safe_load((ROOT / "config/scenarios" / f"{s}.yaml").read_text())["drive"]


@pytest.fixture(scope="module", params=DRIVES)
def cut(request):
    return request.param, chunk_for(request.param)


def graph_links(p: Path):
    buf = p.read_bytes()
    n = struct.unpack_from("<I", buf, 0)[0]
    h = json.loads(buf[4:4 + n])
    s = h["sections"]["pts"]
    pts = struct.unpack_from(f"<{s['count']}f", buf, 4 + n + s["offset"])
    return h, [pts[i:i + 6] for i in range(0, len(pts), 6)]


def test_every_route_offered_lies_inside_its_chunk_and_is_the_same_as_on_the_whole_map(cut):
    """The navigation's options on the chunk: the same three, each within 2 percent of its time and length on the whole
 map, every point of each inside the bounds."""
    s, c = cut
    d = drive_of(s)
    room = (d.get("chunk") or {}).get("room") or []
    whole = route_options(ROOT, PAGE / "data", d["start"], d["destination"], room, bool(d["start"].get("freeway")))
    mine = route_options(ROOT, Path(c.page) / "data", d["start"], d["destination"], room, bool(d["start"].get("freeway")))
    assert [o["id"] for o in mine["options"]] == [o["id"] for o in whole["options"]] and len(mine["options"]) >= 2
    for a, b in zip(mine["options"], whole["options"]):
        assert abs(a["seconds"] - b["seconds"]) <= 0.02 * b["seconds"], (a["id"], a["seconds"], b["seconds"])
        assert abs(a["metres"] - b["metres"]) <= 0.02 * b["metres"], (a["id"], a["metres"], b["metres"])
        assert all(c.inside(x, z) for x, z in a["pts"]), a["id"]
    assert mine["dest"]["name"] == whole["dest"]["name"]


def test_nothing_outside_the_chunk_is_there_to_load(cut):
    """The routing graph's links, the road network's links, the places and the tiles: each in (or meeting) the bounds,
 but the ways back in from the ways on that leave them (``wayBack``, within the reach); a link whose every way on
 left the chunk is an exit, with no move, and only one whose way on has no way back (``lead_out``)."""
    s, c = cut
    data = Path(c.page) / "data"
    b, r = c.bounds, c.reach
    inside = lambda x, z: b[0] <= x <= b[2] and b[1] <= z <= b[3]  # noqa: E731
    within = lambda x, z: r[0] <= x <= r[2] and r[1] <= z <= r[3]  # noqa: E731
    h, pts = graph_links(data / "route/graph.bin")
    assert 0 < h["links"] < 0.25 * 261368
    index = json.loads((data / "index.json").read_text())
    way, edge = set(), 0
    for blk in index["network"]["blocks"]:
        for L in json.loads((data / "network" / blk["file"]).read_text())["links"]:
            if L.get("wayBack"):
                way.add(L["index"])
                assert all(within(*q) for q in L["pts"]), L["index"]
            else:
                assert any(inside(*q) for q in L["pts"]), L["index"]
            if L.get("chunkEdge"):
                assert L["exit"] and not L["moves"]
                edge += 1
    assert edge <= len(c.counts["network"]["lead_out"])
    # (the routing graph's own links: those with none of their three points inside are ways back, or links the network
    # finds inside by a point of its finer polyline)
    sl = h["sections"]["link"]
    gids = struct.unpack_from(f"<{sl['count']}i", (data / "route/graph.bin").read_bytes(), 4 + struct.unpack_from("<I", (data / "route/graph.bin").read_bytes(), 0)[0] + sl["offset"])
    net_in = {L["index"] for blk in index["network"]["blocks"] for L in json.loads((data / "network" / blk["file"]).read_text())["links"] if not L.get("wayBack")}
    outside = [i for i, p in enumerate(pts) if not any(inside(p[k], p[k + 1]) for k in (0, 2, 4))]
    assert all(gids[i] in way or gids[i] in net_in for i in outside)
    assert all(within(pts[i][k], pts[i][k + 1]) for i in outside for k in (0, 2, 4))
    P = json.loads((data / "route/places.json").read_text())
    assert all(inside(*p["xz"]) for p in P["places"]) and all(inside(x[2], x[3]) for x in P["crossings"])
    v = [c.reach[0] - 800, c.reach[1] - 800, c.reach[2] + 800, c.reach[3] + 800]  # (the cameras' reach round the bounds and the ways back)
    assert all(t["box"][0] <= v[2] and v[0] <= t["box"][2] and t["box"][1] <= v[3] and v[1] <= t["box"][3] for t in index["tiles"])
    assert len(index["tiles"]) < 0.1 * 7007


def test_a_place_outside_is_not_found_and_one_inside_is():
    """Searching the chunk's places, as the car's search does: the destination is found, Oakland's Lake Merritt is not."""
    c = chunk_for("ferry-to-park")
    import subprocess
    probe = ("import { readFileSync } from 'node:fs'; import { placeIndex } from './src/car/route.js';"
             f"const p = placeIndex(JSON.parse(readFileSync('{c.page}/data/route/places.json', 'utf8')));"
             "console.log(JSON.stringify([p.search('Fell Street and Stanyan Street')[0]?.name ?? null, p.search('Lake Merritt')[0]?.name ?? null]));")
    out = subprocess.run(["node", "--input-type=module", "-e", probe], capture_output=True, text=True, cwd=ROOT / "web", check=True)
    found, outside = json.loads(out.stdout)
    assert found == "Fell Street and Stanyan Street" and outside != "Lake Merritt"


def test_the_same_drive_cuts_the_same_chunk_byte_for_byte(tmp_path, monkeypatch):
    """Cut again into another folder: the same id, and the same bytes in each file the page reads."""
    a = chunk_for("ferry-to-park")
    monkeypatch.setenv("CALIFORNIAWORLD_CHUNKS", str(tmp_path))
    b = chunk_for("ferry-to-park")
    assert a.id == b.id and not b.cached and a.page != b.page
    for rel in ("data/index.json", "data/route/graph.bin", "data/route/places.json", "data/route/map2d.json", "data/life.json", "data/things.json"):
        assert (Path(a.page) / rel).read_bytes() == (Path(b.page) / rel).read_bytes(), rel
    for f in sorted((Path(a.page) / "data/network").iterdir()):
        assert f.read_bytes() == (Path(b.page) / "data/network" / f.name).read_bytes(), f.name
    # (and from the cache the second time)
    assert chunk_for("ferry-to-park").cached


# ---- the chunk's edge  ---------------------------------
# us101-south c11b_text_1 stood seven minutes on Hayes Street by Polk Street: the block's far end (Van Ness Avenue) lay
# 14 m outside the chunk, and the cut had dropped every way on from it, so it read as the end of the road.


def test_the_margin_takes_in_the_start_the_destination_and_every_route_and_recovery(cut):
    """chunk.margin_m round the start, the destination, every route option and every recovery route (from every wrong
 move at a junction along each option): each of their points at least the margin inside the bounds."""
    s, c = cut
    d = drive_of(s)
    room = (d.get("chunk") or {}).get("room") or []
    whole = route_options(ROOT, PAGE / "data", d["start"], d["destination"], room, bool(d["start"].get("freeway")), True)
    m = c.margin_m - 1
    b = c.bounds
    deep = lambda x, z: b[0] + m <= x <= b[2] - m and b[1] + m <= z <= b[3] - m  # noqa: E731
    assert deep(d["start"]["x"], d["start"]["z"]) if "x" in d["start"] else True
    assert deep(*whole["dest"]["xz"])
    assert whole["recover"], "recovery routes found"
    for o in whole["options"] + whole["recover"]:
        assert all(deep(x, z) for x, z in o["pts"]), (o.get("id") or o.get("option"), o.get("at"))


def test_every_junction_inside_keeps_every_way_on_and_no_road_ends_that_does_not(cut):
    """Against the whole map: every link inside the bounds has all its ways on, and no link of the chunk has none
 where the whole map has one (chunk.audit)."""
    s, c = cut
    a = audit(c)
    assert not a["missing"], a["missing"][:5]
    assert not a["false_ends"], a["false_ends"][:5]
    assert a["way_back"] > 0


def test_hayes_street_past_polk_street_leads_on_at_van_ness_avenue():
    """The spot of c11b_text_1: L185590 (Hayes Street, Polk Street to Van Ness Avenue, westbound) keeps both its ways
 on, right onto Van Ness Avenue and on along Hayes Street, each with its way back in."""
    c = chunk_for("us101-south")
    data = Path(c.page) / "data"
    index = json.loads((data / "index.json").read_text())
    found = None
    for blk in index["network"]["blocks"]:
        for L in json.loads((data / "network" / blk["file"]).read_text())["links"]:
            if L["index"] == 185590:
                found = L
    assert found and not found.get("exit") and sorted(m["to"] for m in found["moves"]) == [218729, 255272]
    # (in the chunk of the call its end lay 14 m outside the bounds, x -813; the bounds now take in the recovery from
    # the first fork missed, the I-80 split to US-101 south, which comes this way, and the edge has its ways back)
    assert c.inside(*found["pts"][-1]) and c.bounds[0] < -813


@pytest.mark.parametrize("s", [x for x in ("soma-fidi", "us101-south") if x in DRIVES])
def test_the_detour_soak_finds_no_dead_end_and_every_car_arrives(s):
    """40 scripted cars a route option, from points along it, each making up to 6 random wrong turns and told the way
 back each time (web/tools/chunk-soak.mjs): none at a dead end, none left with no route, all arrive."""
    c = chunk_for(s)
    r = soak(c, drive_of(s), cars=40, seed=1)
    assert r["options"], r
    for o in r["options"]:
        assert o["arrived"] == o["cars"], (o["id"], o["fails"][:3])
