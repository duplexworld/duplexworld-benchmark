# C04, build the Bay Area's 3D tiles from the frozen 2D release, offline, and the page
"""Usage:.venv-map/bin/python scripts/build_city3d.py [--stage n] [--blocks i_k,i_k] [--workers n] [--page].venv-map/bin/python scripts/build_city3d.py --moving [--page] (C06: the moving life only, over the city built).venv-map/bin/python scripts/build_city3d.py --route [--page] (C07: the car's routing graph and places only).venv-map/bin/python scripts/build_city3d.py --signs [--page] (the road signs only, over the network built).venv-map/bin/python scripts/build_city3d.py --freeway-signs (the freeway guide signs only, over the network built)

Reads only the checked copy of the frozen release (made from releases/<release>/ and checked against its manifest)
and the USGS 3DEP tiles in data/region/, and writes the tiles the page draws into paths.city3d_page/data/
(experiments/world/city3d/data/). With --page it then builds the page (web/, Vite) into paths.city3d_page, opened at
city3d.viewer_url (the 5331 viewer of experiments/, or CALIFORNIAWORLD_CITY3D_URL). --blocks builds only those
blocks (for trying a change; the index then lists only them).

The interpreter is.venv-map (numpy, shapely, rasterio, pyproj), never the harness's.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from californiaworld import config  # noqa: E402
from city3d.build import build, build_freeway_signs_entry, build_moving, build_route, build_signs_entry  # noqa: E402


def build_page() -> None:
    cfg = config.load()
    web = config.path("web", cfg)
    page = config.path("city3d_page", cfg)
    npx = shutil.which("npx")
    if not npx:
        raise SystemExit("npx is not on PATH (Node 20 or newer)")
    dist = web / "dist"
    subprocess.run([npx, "vite", "build", "--base", "./", "--outDir", str(dist), "--emptyOutDir"], cwd=web, check=True)
    page.mkdir(parents=True, exist_ok=True)
    for p in page.iterdir():
        if p.name != "data":
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    for p in dist.iterdir():
        (shutil.copytree if p.is_dir() else shutil.copy2)(p, page / p.name)
    viewer = cfg["city3d"].get("viewer_url") or {}
    url = os.environ.get(viewer.get("env") or "", "").strip() or viewer.get("url") or ""
    print(f"page: {page}" + (f" ({url})" if url else ""))


if __name__ == "__main__":
    args = sys.argv[1:]
    arg = lambda name: args[args.index(name) + 1] if name in args else None
    stage = int(arg("--stage")) if arg("--stage") else None
    only = [tuple(int(v) for v in b.split("_")) for b in arg("--blocks").split(",")] if arg("--blocks") else None
    workers = int(arg("--workers")) if arg("--workers") else None
    t = time.time()
    if "--moving" in args:
        index = build_moving()
        print(json.dumps(index["network"]["counts"], indent=1))
    if "--route" in args or "--moving" in args:
        index = build_route()
        print(json.dumps(index["route"], indent=1))
    elif "--freeway-signs" in args:
        index = build_freeway_signs_entry()
        print(json.dumps(index["freeway_signs"]["counts"], indent=1))
    elif "--signs" in args:
        index = build_signs_entry()
        print(json.dumps(index["signs"]["counts"], indent=1))
    elif "--page-only" not in args:
        index = build(stage=stage, only=only, workers=workers)
        print(json.dumps(index["counts"], indent=1))
    if "--page" in args or "--page-only" in args:
        build_page()
    print(f"done in {time.time() - t:.0f} s")
