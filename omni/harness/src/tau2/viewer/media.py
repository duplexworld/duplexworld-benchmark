# the universal call viewer's media: which video the page plays, and putting it beside the page
"""The page's media, one rule for every world (the project's standing rule, and):

- the main player is the smooth replay render (24 fps or the world's own render rate), never the agent's 1 fps frames;
- until the render is ready, the main player shows the "rendering" card (the world's still card over the call's
 sound when its builder made one, else a card drawn by the page) and the agent's frames go to a labelled second
 player under it.

A reader fills ``media`` with source files (absolute paths on this machine, never written into the page):

 {"video": Path or None, "kind": "smooth" | "rendering" | "screen" | "board" | "none",
 "label": "Smooth walk, 24 fps", "poster": Path, "thumbs": Path (a folder), "agent_frames": Path,
 "eta_min": int, "extra": [{"name": "review.mp4", "src": Path, "label": "Review camera"}], "note": str}

``place(media, out_dir, how)`` puts each file beside the page (``copy``, or ``link`` for a relative symlink, which
the review pages use so the large videos are not duplicated) and returns the same dict with page-relative names.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Optional

KINDS = ("smooth", "rendering", "screen", "board", "none")


def _put(src: Path, dst: Path, how: str) -> None:
    if src.resolve() == dst.resolve() if dst.exists() else False:
        return
    if dst.is_symlink() or dst.is_file():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)
    if how == "link":
        dst.symlink_to(os.path.relpath(src.resolve(), dst.parent.resolve()))
    elif src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def place(media: dict, out_dir: Path, how: str = "copy") -> dict:
    """Media files beside the page; returns ``{key: page-relative name}`` plus the reader's words."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    res: dict[str, Any] = {k: v for k, v in media.items() if k not in ("video", "poster", "thumbs", "agent_frames", "extra")}

    def one(src: Optional[Path], name: Optional[str] = None) -> Optional[str]:
        if src is None:
            return None
        src = Path(src)
        if not src.exists():
            return None
        nm = name or src.name
        dst = out_dir / nm
        if src.parent.resolve() == out_dir.resolve() and src.name == nm:
            return nm  # already beside the page (a world builder writing into its own page folder)
        _put(src, dst, how)
        return nm

    res["video"] = one(media.get("video"))
    res["poster"] = one(media.get("poster"))
    res["thumbs"] = one(media.get("thumbs"), "thumbs")
    res["agent_frames"] = one(media.get("agent_frames"))
    res["extra"] = []
    for x in media.get("extra") or []:
        nm = one(x.get("src"), x.get("name"))
        if nm:
            res["extra"].append(dict(name=nm, label=x.get("label") or nm, note=x.get("note") or "", sync=x.get("sync", True)))
    if res["video"] is None and res.get("kind") not in ("none",):
        res["kind"] = "none" if not res["agent_frames"] else "rendering"
    return res
