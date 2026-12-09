# the checks every task passes before a live call, in seconds, no simulated call
"""Usage: ``python scripts/preflight_live.py <task id or file>...`` (harness Python). Exit 0 only when every task passes.

In plain words: a pre-flight checklist. Each item guards against a failure that cost a live call:

- the validator, the task zone, the route scope (no route near the map's edge) and the frozen claims;
- every street-sound cue (A2) has its rendered audio and sha256 ;
- the user starts at an intersection, looking at it so its centre is in view, never facing a building, and not beside a mid-block crossing ;
- the tools include zoom_map; the opening is a full request ("Hi! Can you please give me walking directions to...");
- the shared spend ledger has room for the calls; the machine is not loaded (no city build, vite build or replay render).
"""
from __future__ import annotations

import csv
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
START_MIN_M, START_MAX_M = 8.0, 25.0   # the start's distance from the intersection's centre
VIEW_DEG = 35.0             # the intersection's centre within this of straight ahead (in the camera's view)
CALL_USD = 3.0              # what one live call may cost, for the ledger headroom check
MAX_LOAD = 14.0             # one-minute load average above which a live call waits


def main(argv) -> int:
    from tau2.worlds import activate, load_world

    world = load_world(ROOT)
    activate(world)
    from pedestrianworld.tasks_ped import validate
    from validate_task_zone import inside, task_zone
    import oracle_route as O

    files = [Path(a) if Path(a).suffix else ROOT / "config" / "scenarios" / f"{a}.yaml" for a in argv]
    tz, frame = task_zone()
    walk = O.Walk()
    claims = (ROOT / "config" / "assertions" / "ped" / "assertions.jsonl").read_text()
    sounds = {r["id"]: r for r in json.loads((ROOT / "data" / "street_sounds" / "sounds.json").read_text())}
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
    try:
        from pedestrianworld.call.hudframe import BOX
        from pedestrianworld.hud.geo import CityMap
        city = CityMap(ROOT / "releases" / cfg["city3d"]["release"] / "midtown.geojson", BOX)
    except Exception:  # noqa: BLE001
        city = None
    net = json.loads((ROOT / "web" / "public" / "real" / "network.json").read_text())
    junctions = [n_ for n_ in net["nodes"] if {g.get("role") for g in n_.get("groups") or []} >= {"avenue", "street"}]
    bad_all = 0
    for f in files:
        d = yaml.safe_load(f.read_text())
        tid, bad = d["id"], []
        v = validate(f)
        if v:
            bad.append(f"validator: {v[:3]}")
        pts = [d["start"]] + [p.get("door") or p.get("stand") for p in d["places"]]
        for p in pts:
            xz = O.xz_of(p, frame)
            if not (inside(xz, tz) or d.get("level") in ("Hard", "Medium")):
                bad.append(f"outside the task zone: {p}")
        try:
            out = subprocess.run([sys.executable, "-s", str(ROOT / "scripts" / "check_route_scope.py"), str(f)], capture_output=True, text=True, timeout=120)
            if out.returncode != 0:
                bad.append("route scope: " + out.stdout.strip().splitlines()[-1])
        except Exception as e:  # noqa: BLE001
            bad.append(f"route scope did not run: {e}")
        if f'"{tid}"' not in claims and f"{tid}:" not in claims:
            bad.append("no frozen claims (run scripts/build_ped_claims.py --rewrite)")
        for c in d.get("cues") or []:
            if c.get("type") != "street_sound":
                continue
            r = sounds.get(c["id"])
            if r is None:
                bad.append(f"street sound {c['id']}: not in data/street_sounds/sounds.json")
                continue
            for g, var in (r.get("by_gender") or {}).items():
                fp = ROOT / "data" / "street_sounds" / var["file"]
                if not fp.is_file() or not var.get("sha256"):
                    bad.append(f"street sound {c['id']} ({g}): not rendered")
        # the user starts AT AN INTERSECTION, LOOKING AT IT so its centre is in view: 8 to 25 m from a real
        # junction's centre (an avenue meets a street), the centre within VIEW_DEG of straight ahead, no building in front,
        # and no mid-block crossing beside the start 
        sx = O.xz_of(d["start"], frame)
        h = O.heading_deg(d["start"]["facing"])
        dj, bj = 1e9, None
        for n_ in junctions:
            dd = math.dist(sx, (n_["x"], n_["z"]))
            if dd < dj:
                dj, bj = dd, n_
        if not (START_MIN_M <= dj <= START_MAX_M):
            bad.append(f"the start is {dj:.0f} m from the nearest intersection's centre (want {START_MIN_M:g} to {START_MAX_M:g} m)")
        elif bj is not None:
            want = math.degrees(math.atan2(bj["x"] - sx[0], -(bj["z"] - sx[1]))) % 360
            off = abs((want - h + 540) % 360 - 180)
            if off > VIEW_DEG:
                bad.append(f"the user does not look at the intersection: its centre is {off:.0f} degrees off straight ahead (at most {VIEW_DEG:g})")
        kerbs = [walk.xy[i] for e in walk.edges if e["kind"] == "cross" for i in (e["a"], e["b"])]
        corners = [walk.xy[i] for e in walk.edges if e["kind"] == "corner" for i in (e["a"], e["b"])]
        mid = [q for q in kerbs if min((math.dist(q, c) for c in corners), default=1e9) > 25.0 and math.dist(q, sx) < 15.0]
        if mid:
            bad.append(f"a mid-block crossing {min(math.dist(q, sx) for q in mid):.0f} m from the start")
        from pedestrianworld.call import ahead as AH
        if city is not None:
            front = AH.what_is_ahead(city, sx[0], sx[1], h)
            if front == "building":
                bad.append("the user starts facing a building")
        # every stop's door within the walker's door stop of the pavement, or the walker walks past it
        from pedestrianworld.call.walker import DOOR_STOP_M

        def _seg(q, a, b):
            ax, az, bx, bz = a[0], a[1], b[0], b[1]
            L2 = (bx - ax) ** 2 + (bz - az) ** 2
            u = 0.0 if L2 < 1e-9 else max(0.0, min(1.0, ((q[0] - ax) * (bx - ax) + (q[1] - az) * (bz - az)) / L2))
            return math.dist(q, (ax + u * (bx - ax), az + u * (bz - az)))
        segs = [(walk.xy[e["a"]], walk.xy[e["b"]]) for e in walk.edges if e["kind"] != "cross"]
        for pl in d["places"]:
            if pl.get("kind") == "waypoint" or not pl.get("door"):
                continue
            dm = min(_seg(O.xz_of(pl["door"], frame), a, b) for a, b in segs)
            if dm > DOOR_STOP_M - 0.3:
                bad.append(f"{pl['name']}: its door is {dm:.2f} m from the pavement; the walker stops only within {DOOR_STOP_M} m")
        if "zoom_map" not in (d.get("tools") or []):
            bad.append("tools lack zoom_map")
        if not str(d.get("opening", "")).startswith("Hi! Can you please give me walking directions to "):
            bad.append(f"opening is not the full request: {d.get('opening')!r}")
        print(f"{tid}: " + ("OK" if not bad else "FAIL\n  - " + "\n  - ".join(bad)))
        bad_all += bool(bad)
    led = Path(os.environ.get("PEDESTRIANWORLD_SPEND_LEDGER", str(Path(__file__).resolve().parents[1] / "experiments" / "spend.tsv")))
    spent = sum(float(r["usd"] or 0) for r in csv.DictReader(led.open(), delimiter="\t")) if led.is_file() else 0.0
    cap = float((cfg.get("call") or {}).get("ledger_cap_usd") or 0)
    need = CALL_USD * len(files)
    print(f"ledger: {spent:.2f} of {cap:.0f} USD; these calls need about {need:.0f}: " + ("OK" if spent + need <= cap else "FAIL "))
    try:   # the built page is current
        from pedestrianworld.sim import paths as P_
        stale = P_.dist_stale(ROOT / "web", ROOT / "config" / "world.yaml")
    except Exception as e:  # noqa: BLE001
        stale = [f"the page check could not run: {e}"]
    print("page: " + ("OK" if not stale else "STALE: " + "; ".join(stale) + " (cd web && npx vite build)"))
    load = os.getloadavg()[0]
    busy = subprocess.run("pgrep -af 'build_city3d|vite build|render_replay' | grep -v pgrep", shell=True, capture_output=True, text=True).stdout.strip()
    print(f"machine: load {load:.1f}" + (f", heavy jobs running: {busy[:200]}" if busy else "") + (": OK" if load <= MAX_LOAD and not busy else ": WAIT"))
    return 1 if bad_all or spent + need > cap or load > MAX_LOAD or busy or stale else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
