# C03, review screenshots of the tiled map page from the 127.0.0.1 viewer (headless Chromium)
"""Usage: .venv-map/bin/python scripts/screenshots.py <out dir> <shots.json>

Runs in the tools environment (it needs playwright, and citymap's frame to turn a longitude and latitude into plan
metres). shots.json is a list of {"name", "lonlat": [lon, lat], "width_m", "query"} (query: more URL switches,
such as "off=tree&byheight=1"). Each shot waits until every tile in view is drawn and records how long that took
(timings.json beside the pictures). The viewer must be running (scripts/view.sh); its port is config/world.yaml
viewer.port (CALIFORNIAWORLD_VIEW_PORT). Chromium is playwright's own unless config paths.chrome
(CALIFORNIAWORLD_CHROME) names one. Its packages are pinned in requirements-screenshots.txt (README, C03).
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from citymap.frame import Frame  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from californiaworld import config  # noqa: E402


def main(out: Path, shots_path: Path):
    cfg = config.load()
    port = config.view_port(cfg)
    chrome = config.optional_path("chrome", cfg)
    base = f"http://127.0.0.1:{port}/world/map2d/"
    ix = json.loads(urllib.request.urlopen(base + "tiles/index.json").read())
    o = ix["header"]["origin"]
    fr = Frame(o["lon"], o["lat"])
    shots = json.loads(shots_path.read_text())
    out.mkdir(parents=True, exist_ok=True)
    timings = {}
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=str(chrome) if chrome else None, args=["--disable-gpu"])
        for s in shots:
            w, h = s.get("size", [1600, 1000])
            pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
            q = s.get("query", "")
            if "lonlat" in s:
                x, z = fr.xz(*s["lonlat"])
                vw = float(s["width_m"])
                vh = vw * (h - 90) / w
                q = f"view={x - vw / 2:.0f},{z - vh / 2:.0f},{vw:.0f},{vh:.0f}" + (f"&{q}" if q else "")
            t0 = time.time()
            pg.goto(base + ("?" + q if q else ""))
            pg.wait_for_function("document.documentElement.dataset.ready === '1'", timeout=180000)
            pg.wait_for_timeout(400)
            ready = pg.evaluate("Number(document.documentElement.dataset.readyMs)")
            pg.screenshot(path=str(out / f"{s['name']}.png"))
            timings[s["name"]] = {"ready_ms": ready, "wall_s": round(time.time() - t0, 2), "query": q,
                                  "map": pg.evaluate("window.__map ? {tiles: window.__map.tiles, level: window.__map.level} : null")}
            print(s["name"], timings[s["name"]])
            pg.close()
        b.close()
    (out / "timings.json").write_text(json.dumps(timings, indent=1) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
