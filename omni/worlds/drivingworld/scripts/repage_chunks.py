# point our map chunks at another built page (index.html, assets, audio, models) without cutting them again, so a page rebuilt from web/src (the world clock's start_hour) is what a drive serves
"""``$PY scripts/repage_chunks.py --page <page folder> [--chunks <id>...] [--dry-run]``

A chunk (src/chunk/__init__.py) is a cut of the map plus links to the page it was cut from (``PAGE_FILES``); its id
does not depend on the page. A drive serves the chunk's folder (src/runtime/run.py, CALIFORNIAWORLD_CITY3D_PAGE = the
chunk's page), so a rebuilt page only reaches a drive through its chunk's links. This re-points them:

- a chunk folder of our own: its four page links now point at ``--page``;
- a chunk that is a link to another tree's chunk (the colleague's, read only): the link is replaced by a folder of our
 own holding a link to each of that chunk's entries, except the four page files, which point at ``--page``. Nothing
 is written into the other tree.

Without ``--chunks`` every chunk in experiments/chunks is done. ``--dry-run`` only prints. Undo: run it again with the
old page folder."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE_FILES = ("index.html", "assets", "audio", "models")   # (src/chunk/__init__.py PAGE_FILES)


def relink(p: Path, target: Path, dry: bool) -> None:
    if dry:
        print(f"  {p.name} -> {target}")
        return
    if p.is_symlink() or p.exists():
        p.unlink()
    os.symlink(target, p)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", required=True)
    ap.add_argument("--chunks", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    page = Path(a.page).resolve()
    missing = [f for f in PAGE_FILES if not (page / f).exists()]
    if missing:
        raise SystemExit(f"{page} lacks {missing}")
    base = ROOT / "experiments" / "chunks"
    ids = a.chunks or sorted(p.name for p in base.iterdir() if not p.name.count(".part"))
    for cid in ids:
        c = base / cid
        if not (c / "chunk.json").exists():
            print(f"{cid}: no chunk.json, skipped")
            continue
        if c.is_symlink():   # another tree's chunk: a folder of our own over it
            src = c.resolve()
            print(f"{cid}: a link to {src}; replaced by our own folder")
            if not a.dry_run:
                c.unlink()
                c.mkdir()
                for e in src.iterdir():
                    os.symlink(e, c / e.name) if e.name not in PAGE_FILES else None
        else:
            print(f"{cid}: our own")
        for f in PAGE_FILES:
            relink(c / f, page / f, a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
