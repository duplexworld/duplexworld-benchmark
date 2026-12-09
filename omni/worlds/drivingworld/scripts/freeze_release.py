# freeze the built 2D map as a numbered release (ADR 0003): the map file and its provenance, once
"""Usage: $PY scripts/freeze_release.py <name> (e.g. map2d)

Copies the Bay Area map file (experiments/world/map2d/map2d_bayarea.ndjson.gz) and the provenance of every source
(data/open/provenance.json, data/region/provenance.json) into releases/<name>/ (on this disk, not in git), and
writes releases/<name>/manifest.json (in git): each file's size and sha256, the commit and tag it was built from,
the map's stage, counts and sources. A release is frozen: if releases/<name>/ exists with other contents, nothing
is written. The 3D build starts from a copy of a release, never from the work in progress.
"""
import datetime as dt
import gzip
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from californiaworld import config  # noqa: E402
from californiaworld.repo import CODE, ROOT, git, sha256  # noqa: E402


def main(name: str):
    cfg = config.load()
    src = {"map2d_bayarea.ndjson.gz": config.path("map_out", cfg) / "map2d_bayarea.ndjson.gz",
           "provenance_open.json": config.path("data_open", cfg) / "provenance.json",
           "provenance_region.json": config.path("data_region", cfg) / "provenance.json"}
    dest = config.path("releases", cfg) / name
    files = {k: {"bytes": p.stat().st_size, "sha256": sha256(p)} for k, p in src.items()}
    if dest.exists():
        old = json.loads((dest / "manifest.json").read_text())["files"] if (dest / "manifest.json").exists() else {}
        if old == files:
            print(f"{name} is already frozen with these files")
            return
        raise SystemExit(f"{dest} exists with other contents: a release is frozen, choose a new name")
    with gzip.open(src["map2d_bayarea.ndjson.gz"], "rt") as f:
        header = json.loads(f.readline())["header"]
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("the working tree has changes: commit them first, so the release names its commit")
    tag = git("describe", "--tags", "--exact-match")
    if not tag:
        raise SystemExit("HEAD has no tag: tag the ticket's last commit first (CLAUDE.md, one tagged commit a ticket)")
    built = header.get("built_from") or {}
    if not built.get("commit") or built.get("code_changed"):
        raise SystemExit("the map was not built from committed code: rebuild it (scripts/build_map.py) and freeze again")
    if subprocess.run(["git", "diff", "--quiet", built["commit"], "HEAD", "--", *CODE], cwd=ROOT).returncode:
        raise SystemExit(f"the code changed since the map was built ({built['commit'][:8]}): rebuild it first")
    dest.mkdir(parents=True)
    try:
        for k, p in src.items():
            shutil.copy2(p, dest / k)
            if sha256(dest / k) != files[k]["sha256"]:
                raise IOError(f"{k} changed while it was copied")
    except BaseException:
        shutil.rmtree(dest)  # a release is whole or not there
        raise
    c = header["counts"]
    manifest = {
        "release": name,
        "what": "California World's 2D map of the Bay Area round the bay (C03), frozen per docs/adr/0003",
        "frozen_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit": git("rev-parse", "HEAD"), "tag": tag, "map_built_from": built["commit"],
        "files": files,
        "map": {"title": header["title"], "stage": header["stage"], "built_at": header["built_at"],
                "osm_timestamp": header.get("osm_timestamp"), "origin": header["origin"], "frame": header["frame"],
                "area_km2": header["area"]["area_km2"], "features": c["features"], "by_kind": c["by_kind"],
                "road_km": c["road_km"], "lanes": c["lanes"], "lane_km": c["lane_km"], "credits": header["credits"]},
        "sources": {where: {k: {kk: v.get(kk) for kk in ("url", "fetched", "licence", "sha256", "size_bytes", "rows")}
                            for k, v in s.items()} for where, s in header["sources"].items()},
        "licence_note": "ODbL 1.0 share-alike applies to this map database as a whole, since it is built with "
                        "OpenStreetMap data: if shared outside the team, share it under ODbL with the credits "
                        "(docs/adr/0001-map-data-licences.md)",
        "rebuild": "git checkout <commit>; $PY scripts/fetch_region.py; $PY scripts/fetch_open_data.py (data/open is "
                   "in git); $PY scripts/build_map.py; the sources' sha256 must match",
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n")
    print(f"froze {name}: {', '.join(f'{k} {v['bytes']:,} bytes' for k, v in files.items())}")


if __name__ == "__main__":
    main(sys.argv[1])
