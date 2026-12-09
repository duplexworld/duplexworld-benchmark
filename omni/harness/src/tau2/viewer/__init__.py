# the universal call viewer: one page for every world's call
"""The universal call viewer.

Plain version: every world's call becomes the same page. A small reader per world turns that world's record files into
one call record; one renderer turns the call record into the page. Like one report card printed from different
schools' gradebooks: each school keeps its own book, the card is the same.

 from tau2.viewer import build_page
 build_page(call_dir) # writes <call>/page/index.html beside the world's media
 build_page(call_dir, out_dir, media="link") # a review copy elsewhere, media linked (relative), not copied

Layout:
 ``readers/<world>.py`` read one world's record into the call record (``read(call_dir) -> dict``)
 ``common.py`` tolerant file readers, the check model, the headline, keeping paths relative
 ``media.py`` which video plays, and putting the media beside the page
 ``render.py`` the page: the core run viewer (``tau2.demo.viewer``) plus the universal sections and the
 world extras (marked ``if world ==...`` branches)

The call record (schema ``dwo-call-1``): world, world_label, call, title, scenario, level, settings_label, mode,
agent_model, user_model, duration_s, end {reason, words, side}, cost_usd, cost_note, void, void_reasons,
checks [{id, kind stage|cue, name, verdict yes|no|n/a|None, not_reached, note, what, scope, evidence
[{title, model_label, truth_label, rows [{key, model, truth, same}], moments}]}], turns, tools (with ``receipt``),
frames, front, events, voices, media (see ``media.py``), settings [[label, value]], record_dir, scenario_text, texts,
evaluation_source, lanes, tiles_extra, extras (world-specific), old_page.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from tau2.viewer.readers import WORLDS, detect, reader

SCHEMA = "dwo-call-1"
__all__ = ["SCHEMA", "WORLDS", "detect", "read_call", "build_page"]


def read_call(call_dir: Path, world: Optional[str] = None) -> dict:
    """The call record of ``call_dir`` (a call folder: ``<call>/record`` beside it, or a calc record folder)."""
    call_dir = Path(call_dir)
    if call_dir.name in ("record", "page") and (call_dir.parent / "record").is_dir():
        call_dir = call_dir.parent
    w = world or detect(call_dir)
    if w is None:
        raise ValueError("cannot tell the world of %s; pass world=" % call_dir)
    rec = reader(w)(call_dir)
    rec["schema"] = SCHEMA
    return rec


def build_page(call_dir: Path, out_dir: Optional[Path] = None, world: Optional[str] = None, media: str = "copy",
               attach: Optional[dict] = None, back: Optional[str] = None, links: Optional[list] = None) -> Path:
    """Write the call's page (``index.html``) into ``out_dir`` (default ``<call>/page``) and put its media beside it.
 ``attach`` adds extra players ({file name: source path}); ``back`` and ``links`` are relative links for the page."""
    from tau2.demo.core import write_checked
    from tau2.viewer.media import place
    from tau2.viewer.render import render

    rec = read_call(call_dir, world)
    out = Path(out_dir) if out_dir else Path(call_dir) / "page"
    m = dict(rec["media"])
    for name, src in (attach or {}).items():
        m.setdefault("extra", [])
        m["extra"] = [x for x in m["extra"] if x.get("name") != name] + [dict(name=name, src=Path(src), label=name)]
    placed = place(m, out, media)
    if back:
        rec["back"] = back
    rec["links"] = list(links or [])
    html = render(rec, placed, out, media)
    write_checked(out / "index.html", html)
    return out / "index.html"
