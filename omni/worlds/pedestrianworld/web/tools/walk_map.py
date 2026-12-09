# the top-down map of one captured walk (tools/walk-capture.mjs): the frozen 2D map round the route,
# the walker's track coloured by time, the route's waypoints and the crossings he used. Offline, no network.
#
#   python tools/walk_map.py <capture dir> <out.png> [--release ../releases/map2d] [--network public/real/network.json]
import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import PolyCollection  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
AREA = {"road": "#5b5f66", "crossing": "#e8e4f2", "pavement": "#d9d4cb", "median": "#a9b49a", "plaza": "#d6cfe6",
        "pedestrian_plaza": "#cbbfe6", "park": "#a7c99a", "water": "#9cc3d9"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("capture")
    ap.add_argument("out")
    ap.add_argument("--release", default=str(HERE.parent / "releases" / "map2d"))
    ap.add_argument("--network", default=str(HERE / "public" / "real" / "network.json"))
    ap.add_argument("--name", default="walk1")  # the walk's name in the title
    a = ap.parse_args()

    cap = Path(a.capture)
    track = [json.loads(line) for line in (cap / "track.jsonl").read_text().splitlines() if line.strip()]
    notes = json.loads((cap / "capture.json").read_text())

    def plan(x: float, z: float) -> tuple[float, float]:
        return x, z  # (the frozen release is already in plan metres: x east, z south)

    xs = [r["x"] for r in track]
    zs = [r["z"] for r in track]
    pad = 45
    x0, x1, z0, z1 = min(xs) - pad, max(xs) + pad, min(zs) - pad, max(zs) + pad

    def inside(pts: list) -> bool:
        return any(x0 <= x <= x1 and z0 <= z <= z1 for x, z in pts)

    geo = json.loads((Path(a.release) / "midtown.geojson").read_text())
    layers: dict[str, list] = {k: [] for k in AREA}
    feet, streets = [], []
    for f in geo["features"]:
        p, g = f["properties"], f["geometry"]
        if g["type"] in ("Polygon", "MultiPolygon"):
            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
            for poly in polys:
                ring = [plan(*c[:2]) for c in poly[0]]
                if not inside(ring):
                    continue
                if p["kind"] == "area" and p.get("area") in layers:
                    layers[p["area"]].append(ring)
                elif p["kind"] == "footprint":
                    feet.append(ring)
        elif p["kind"] == "street" and g["type"] == "LineString":
            line = [plan(*c[:2]) for c in g["coordinates"]]
            if inside(line):
                streets.append((p.get("name") or "", line))

    fig, ax = plt.subplots(figsize=(9, 9 * (z1 - z0) / (x1 - x0)), dpi=150)
    flip = lambda ring: [(x, -z) for x, z in ring]  # noqa: E731  (north up: plan z points south)
    for kind in ["road", "pavement", "median", "park", "plaza", "pedestrian_plaza", "crossing", "water"]:
        if layers[kind]:
            ax.add_collection(PolyCollection([flip(r) for r in layers[kind]], facecolors=AREA[kind], edgecolors="none", zorder=1))
    ax.add_collection(PolyCollection([flip(r) for r in feet], facecolors="#8d84a3", edgecolors="#5e5577", linewidths=0.4, zorder=2))

    net = json.loads(Path(a.network).read_text())
    zebras = {z["slot"]: z for z in net["zebras"]}
    used = [s["crossing"] for s in notes["route"] if "crossing" in s]
    for slot in used:
        ring = zebras[slot]["rings"][0]
        ax.add_collection(PolyCollection([flip(ring)], facecolors="#f5c84c", edgecolors="#7a5a00", linewidths=0.8, zorder=3))
    seen = set()
    for name, line in streets:
        if name in seen or not name:
            continue
        mid = line[len(line) // 2]
        if not (x0 + 15 <= mid[0] <= x1 - 15 and z0 + 15 <= mid[1] <= z1 - 15):
            continue
        seen.add(name)
        (ax0, az0), (ax1, az1) = line[0], line[-1]
        import math
        ang = math.degrees(math.atan2(-(az1 - az0), ax1 - ax0))
        if ang > 90:
            ang -= 180
        if ang < -90:
            ang += 180
        ax.text(mid[0], -mid[1], name, fontsize=7, color="white", rotation=ang, ha="center", va="center", zorder=4,
                fontweight="bold")

    sc = ax.scatter(xs, [-z for z in zs], c=[r["t"] for r in track], cmap="plasma", s=2.5, zorder=5)
    cb = fig.colorbar(sc, ax=ax, fraction=0.035, pad=0.01)
    cb.set_label("world time (s)")
    plan_pts = [(notes["start"]["x"], notes["start"]["z"])] + [tuple(p["at"]) for p in notes["plan"]]
    for i, (x, z) in enumerate(plan_pts):
        ax.plot(x, -z, "o", ms=11, mfc="#4b2a8a", mec="white", zorder=6)
        ax.text(x, -z, str(i), color="white", fontsize=7, ha="center", va="center", zorder=7, fontweight="bold")
    # each 10 s of the walk, a small tick with its time
    fps = notes["fps"]
    for r in track[:: fps * 20]:
        ax.annotate(f"{r['t']:.0f}s", (r["x"], -r["z"]), xytext=(6, 4), textcoords="offset points", fontsize=6.5,
                    color="#2b1150", zorder=7)
    ax.annotate("N", xy=(x1 - 12, -z0 - 10), xytext=(x1 - 12, -z0 - 30), ha="center", fontsize=9,
                arrowprops={"arrowstyle": "-|>", "color": "#2b1150"}, color="#2b1150", zorder=8)
    ax.plot([x0 + 10, x0 + 60], [-z1 + 10, -z1 + 10], color="#2b1150", lw=2, zorder=8)
    ax.text(x0 + 35, -z1 + 14, "50 m", ha="center", fontsize=7, color="#2b1150", zorder=8)
    ax.set_xlim(x0, x1)
    ax.set_ylim(-z1, -z0)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_facecolor("#efeaf7")
    ax.set_title(f"{a.name}: the walker's track, coloured by world time (numbers: route waypoints)", fontsize=9)
    fig.text(0.99, 0.005, "© OpenStreetMap contributors, NYC Open Data, USGS 3DEP", ha="right", fontsize=6)
    fig.tight_layout()
    fig.savefig(a.out)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
