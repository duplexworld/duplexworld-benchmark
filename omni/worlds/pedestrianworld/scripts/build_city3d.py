# build the real Midtown's 3D data from the frozen 2D release, offline, into web/public/real/
"""Usage: .venv-map/bin/python scripts/build_city3d.py [--stage n] [--page]

Reads only the copy of the frozen release (it makes the copy from releases/<release>/ and checks it against the
manifest) and the elevation (scripts/fetch_elevation.py), and writes the tiles and data the page draws
into web/public/real/ (paths.city3d_data). With --page it then builds the page twice with Vite: web/dist/ (what the
sidecar serves) and the viewer's copy, paths.city3d_page (experiments/world/city3d/, a relative base, opened at
city3d.viewer_url in config/world.yaml, or PEDESTRIANWORLD_CITY3D_URL).

The interpreter is .venv-map (numpy, shapely: requirements-map.txt), never the harness's.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from city3d import config  # noqa: E402
from city3d.build import build  # noqa: E402


def build_pages() -> None:
    cfg = config.load()
    web = config.path("web", cfg)
    npx = shutil.which("npx")
    if not npx:
        raise SystemExit("npx is not on PATH (Node 20 or newer)")
    subprocess.run([npx, "vite", "build"], cwd=web, check=True)
    page = config.path("city3d_page", cfg)
    page.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([npx, "vite", "build", "--base", "./", "--outDir", str(page), "--emptyOutDir"], cwd=web, check=True)
    viewer = cfg["city3d"].get("viewer_url") or {}
    url = os.environ.get(viewer.get("env") or "", "").strip() or viewer.get("url") or ""
    print(f"page: {page}" + (f" ({url})" if url else ""))

if __name__ == "__main__":
    args = sys.argv[1:]
    stage = int(args[args.index("--stage") + 1]) if "--stage" in args else None
    t = time.time()
    index = build(stage=stage)
    st = index["stage"]
    summary = {k: {kk: v.get(kk) for kk in ("file", "bytes", "triangles", "vertices", "counts")}
               for k, v in index["layers"].items()}
    if "walk" in index:
        summary["walk"] = {k: index["walk"][k] for k in ("file", "bytes", "nx", "nz", "runs")}
    print(json.dumps(summary, indent=1))
    for d in index.get("doors", []):
        print(f"door: {d['name']} on {d['building_name'] or d['building']}, {d['from_crossing_m']} m from the crossing")
    print(f"stage {st['n']} of {st['of']}: {st['name']} ({time.time() - t:.0f} s)")
    if "--page" in args:
        build_pages()
