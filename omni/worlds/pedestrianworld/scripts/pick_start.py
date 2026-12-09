#  a task's start at an intersection, looking at it: candidate starts for the task writer
"""Usage: ``python scripts/pick_start.py "<avenue>" "<street>" [--dist 14]`` (harness Python), e.g. ``"Madison Ave" "45th St"``.

In plain words: the user starts at an intersection, standing on one of its pavements a few metres back from the corner
and looking at the crossing's centre, so the first picture shows the junction (its signals, its signs, the street
ahead). This prints every such start round the junction (the eight pavement arms: each street of the junction, each
side), each with its plan point, longitude and latitude, the heading to put in the task (``facing``, degrees) and
what the user sees ahead, ready to paste into a task's ``start``. ``scripts/preflight_live.py`` checks the same rule.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def norm(s: str) -> str:
    s = s.lower().replace("avenue", "ave").replace("street", "st")
    for p in ("e ", "w ", "east ", "west "):
        if s.startswith(p):
            s = s[len(p):]
    return s.replace("of the americas", "6th").strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("avenue")
    ap.add_argument("street")
    ap.add_argument("--dist", type=float, default=22.0, help="metres from the junction's centre (8 to 25)")
    a = ap.parse_args()
    from tau2.worlds import activate, load_world

    activate(load_world(ROOT))
    import oracle_route as O
    from pedestrianworld.call import ahead as AH
    from pedestrianworld.call.hudframe import BOX
    from pedestrianworld.hud.geo import CityMap

    net = json.loads((ROOT / "web" / "public" / "real" / "network.json").read_text())
    want = {norm(a.avenue), norm(a.street)}
    node = next((n for n in net["nodes"] if {norm(g.get("key", "")) for g in n.get("groups") or []} >= want), None)
    if node is None:
        print(f"no junction of {a.avenue} and {a.street} in the network")
        return 1
    c = (node["x"], node["z"])
    walk = O.Walk()
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
    city = CityMap(ROOT / "releases" / cfg["city3d"]["release"] / "midtown.geojson", BOX)
    frame = walk.index["frame"]
    o, k = frame["origin"], frame["m_per_deg"]
    up, east = walk.up, walk.east
    out = []
    for ei, e in enumerate(walk.edges):
        if e["kind"] != "pave":
            continue
        pts = [walk.xy[e["a"]]] + [tuple(p) for p in e.get("pts", [])[1:-1]] + [walk.xy[e["b"]]]
        for p, q in zip(pts, pts[1:]):
            # the point on this pavement piece at the wanted distance from the junction's centre, if any
            for t in [i / 40 for i in range(41)]:
                x, z = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
                d = math.dist((x, z), c)
                if abs(d - a.dist) < 0.6:
                    vx, vz = x - c[0], z - c[1]
                    u, ea = vx * up[0] + vz * up[1], vx * east[0] + vz * east[1]
                    arm = ("uptown" if u > 0 else "downtown") if abs(u) >= abs(ea) else ("east" if ea > 0 else "west")
                    side = ("east" if ea > 0 else "west") if arm in ("uptown", "downtown") else ("north" if u > 0 else "south")
                    # facing along the street toward the junction (a grid direction), its centre then a little off straight ahead
                    h = {"downtown": 29.0, "uptown": 209.0, "east": 299.0, "west": 119.0}[arm]
                    hc = math.degrees(math.atan2(c[0] - x, -(c[1] - z))) % 360
                    off = abs((hc - h + 540) % 360 - 180)
                    if off > 35.0:
                        continue
                    front = AH.what_is_ahead(city, x, z, h)
                    out.append((arm, side, e.get("street"), x, z, h, d, front))
    seen, rows = set(), []
    for arm, side, street, x, z, h, d, front in sorted(out, key=lambda r: (r[0], r[1], abs(r[6] - a.dist))):
        if (arm, side) in seen or front == "building":
            continue
        seen.add((arm, side))
        lon, lat = o["lon"] + x / k["lon"], o["lat"] - z / k["lat"]
        rows.append({"arm": f"{arm} of the junction, {side} pavement of {street}", "start": {
            "lonlat": [round(lon, 7), round(lat, 7)], "xz": [round(x, 2), round(z, 2)], "facing": round(h, 1),
            "on": f"{street}, {side} pavement, about {round(d)} m {arm} of {a.avenue} and {a.street}",
            "view": f"looking along {street} at the {a.avenue} and {a.street} intersection ahead (its centre {round(abs((math.degrees(math.atan2(c[0] - x, -(c[1] - z))) % 360 - h + 540) % 360 - 180))} degrees off straight ahead)"}})
    print(f"junction {a.avenue} and {a.street}: node {node['id']} at ({c[0]:.1f}, {c[1]:.1f}), control {node.get('control')}")
    for r in rows:
        print(f"\n# {r['arm']}")
        print(yaml.safe_dump({"start": r["start"]}, sort_keys=False, allow_unicode=True).rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
