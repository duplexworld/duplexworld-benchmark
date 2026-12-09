# fetch the ground height once: USGS 3DEP bare-earth DEM (public domain) over the 3D city's box
"""Usage: python scripts/fetch_elevation.py (network, once; any Python 3 with pyyaml:.venv-map or the harness's)

One request to the USGS 3DEP elevation image service (city3d.elevation in world.yaml): the box round the frozen map's
area plus 150 m, in longitude and latitude (EPSG:4326), about 1 m a pixel, as an uncompressed 32-bit float GeoTIFF.
The raw file stays on this disk (``<elevation>/raw/``, gitignored); ``<elevation>/provenance.json`` (in git) records
the URL, when it was fetched, the licence, the size and the sha256. Nothing is fetched when the file is there and its
sha256 matches the provenance.
"""
import datetime as dt
import hashlib
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from city3d import config  # noqa: E402

UA = "pedestrianworld-city3d/0.1 (Duplex World-Omni research map)"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    cfg = config.load()
    e = cfg["city3d"]["elevation"]
    out = config.path("elevation", cfg)
    raw = out / "raw" / "dem_3dep.tif"
    prov = out / "provenance.json"
    if raw.exists() and prov.exists() and json.loads(prov.read_text())["file"]["sha256"] == sha256(raw):
        print(f"already fetched: {raw}")
        return
    w, s, east, n = e["bbox"]
    q = {"bbox": f"{w},{s},{east},{n}", "bboxSR": 4326, "imageSR": 4326, "size": f"{e['size'][0]},{e['size'][1]}",
         "format": "tiff", "pixelType": "F32", "noDataInterpretation": "esriNoDataMatchAny",
         "interpolation": "RSP_BilinearInterpolation", "f": "json"}
    url = e["service"] + "?" + urllib.parse.urlencode(q)
    raw.parent.mkdir(parents=True, exist_ok=True)
    # the service answers with where the image is and its extent (it keeps pixels square in degrees, so the extent
    # grows north and south of the box asked for), then the image itself is fetched from there
    reply = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=300).read())
    if "href" not in reply:
        raise SystemExit(f"the service refused: {reply}")
    with urllib.request.urlopen(urllib.request.Request(reply["href"], headers={"User-Agent": UA}), timeout=300) as r:
        data = r.read()
        kind = r.headers.get("Content-Type", "")
    if not data.startswith((b"II*\x00", b"MM\x00*")):
        raise SystemExit(f"not a TIFF ({kind}): {data[:300]!r}")
    raw.write_bytes(data)
    info = json.loads(urllib.request.urlopen(urllib.request.Request(
        e["service"].rsplit("/", 1)[0] + "?f=json", headers={"User-Agent": UA}), timeout=60).read())
    record = {
        "what": "ground height for the real Midtown in 3D (): USGS 3DEP bare-earth DEM, metres above NAVD88",
        "source": "USGS National Map, 3D Elevation Program (3DEP), 3DEPElevation ImageServer (dynamic DEM mosaic)",
        "service": e["service"].rsplit("/", 1)[0],
        "service_copyright": info.get("copyrightText"),
        "service_note": (info.get("description") or "")[:400],
        "licence": "public domain (U.S. Government work, USGS); credit: U.S. Geological Survey 3DEP",
        "url": url,
        "image_url": reply["href"],
        "extent": reply["extent"],
        "width": reply["width"], "height": reply["height"],
        "fetched_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "request": q,
        "file": {"path": "raw/dem_3dep.tif", "bytes": raw.stat().st_size, "sha256": sha256(raw),
                 "content_type": kind},
        "frame": "EPSG:4326 longitude and latitude over `extent`, rows north to south, pixels square in degrees",
    }
    prov.write_text(json.dumps(record, indent=1) + "\n")
    print(f"fetched {raw} ({raw.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
