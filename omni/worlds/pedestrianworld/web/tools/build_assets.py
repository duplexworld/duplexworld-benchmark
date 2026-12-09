"""Build the model categories retained by the OSM city and write the manifest.

Each category is a folder under blender/ with a build.py (run inside Blender) and a
sources.json (ids of the source assets it uses, each of which must have a credits entry).
Its output goes to public/models/<category>/ and nowhere else, so a category can be rebuilt
or deleted without touching the others.

A category is skipped when nothing it depends on changed since its last build.

 python3 tools/build_assets.py # every category
 python3 tools/build_assets.py --only people # one category
 python3 tools/build_assets.py --force # ignore the cache
"""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLENDER = ROOT / "blender"
MODELS = ROOT / "public" / "models"
MANIFEST = ROOT / "assets" / "manifest.json"
CREDITS = ROOT / "assets" / "credits.json"
BUILD_LOG = ROOT / "assets" / "build_log.jsonl"
ORDER = ["props", "people", "vehicles"]
ALLOWED = {"CC0-1.0", "CC-BY-3.0", "CC-BY-4.0", "MIT", "original"}  # MIT for approved models,


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs_hash(cat: str) -> str:
    """Everything a category's output depends on: its folder, shared code and source assets."""
    h = hashlib.sha256()
    paths = sorted(p for d in (BLENDER / cat, BLENDER / "lib", ROOT / "assets" / "src" / cat)
                   if d.exists() for p in d.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    for p in paths:
        h.update(str(p.relative_to(ROOT)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def check_sources(cat: str, sources: list[str], credits: dict) -> None:
    for sid in sources:
        entry = credits.get(sid)
        if not entry:
            sys.exit(f"{cat}: source {sid} has no entry in assets/credits.json")
        if entry["licence"] not in ALLOWED or "NC" in entry["licence"].upper():
            sys.exit(f"{cat}: source {sid} has licence {entry['licence']}, only CC0, CC-BY, MIT or original allowed")


def write_credits_md(credits: dict) -> None:
    rows = ["# Credits", "", "Every asset in the world, its author and licence. Generated from assets/credits.json.", "",
            "| Asset | Author | Licence | Source |", "|---|---|---|---|"]
    for sid, e in sorted(credits.items()):
        rows.append(f"| {e['name']} | {e['author']} | {e['licence']} | {e.get('url') or 'made here'} |")
    (ROOT / "CREDITS.md").write_text("\n".join(rows) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    credits = json.loads(CREDITS.read_text())
    old = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {"categories": {}}
    cats = {}
    for cat in ORDER:
        folder = BLENDER / cat
        if not (folder / "build.py").exists():
            continue
        sources = json.loads((folder / "sources.json").read_text())
        check_sources(cat, sources, credits)
        key = inputs_hash(cat)
        out = MODELS / cat
        prev = old["categories"].get(cat)
        wanted = a.only is None or cat in a.only
        fresh = prev and prev["inputs"] == key and all((ROOT / f).exists() for f in prev["files"])
        if prev and (not wanted or (fresh and not a.force)):
            cats[cat] = prev
            continue
        if not wanted:
            continue
        # empty the folder rather than deleting it: the dev server keeps watching the same path
        out.mkdir(parents=True, exist_ok=True)
        for old_file in sorted(out.rglob("*"), reverse=True):
            old_file.unlink() if old_file.is_file() else old_file.rmdir()
        t0 = time.time()
        cmd = ["blender", "-b", "--factory-startup", "-P", str(folder / "build.py"), "--",
               "--out", str(out), "--root", str(ROOT)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0 or "Traceback" in res.stdout + res.stderr:
            sys.stdout.write(res.stdout[-4000:] + res.stderr[-4000:])
            sys.exit(f"{cat}: Blender build failed")
        files = sorted(str(p.relative_to(ROOT)) for p in out.rglob("*") if p.is_file())
        cats[cat] = {"files": files, "sources": sources, "inputs": key,
                     "seconds": round(time.time() - t0, 1),
                     "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        # every build is logged, so the cost ledger can sum all rebuilds within a ticket
        with BUILD_LOG.open("a") as log:
            log.write(json.dumps({"category": cat, "seconds": cats[cat]["seconds"], "at": cats[cat]["built_at"]}) + "\n")
        print(f"built {cat}: {len(files)} files in {cats[cat]['seconds']} s")
    # categories built elsewhere (crowd: tools/build_people.py, no Blender) are kept as they are
    for cat, entry in old["categories"].items():
        cats.setdefault(cat, entry)
    manifest = {"categories": cats}
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")
    write_credits_md(credits)


if __name__ == "__main__":
    main()
