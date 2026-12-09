# the run viewer: one call's page from a world-neutral description of the run
"""One call's page, the same for every world.

Top to bottom, each section labelled plainly by what it is (section headers and tile labels show in capitals; every
other word is in sentence case, and code, ids and file names keep their own case in monospace):

 tiles world, scenario, call, mode, settings, the models, frame rate, duration, end reason (``tiles``)
 scenario the scenario file (``scenario``), open in a box of fixed height that scrolls, as written with its
 comments but cut to the call's mode (``crop_scenario``): only that mode's ``user_prompt`` section and
 ``by_mode`` branch of each rubric, and no rubric whose ``modes`` leave the call's mode out; a comment
 marks each cut. The tiles and this box fit one screen at 1920x1080, the video section the next
 video the screen video, sized to the window's height so that it, the caption strip under it (the user's
 words on the left in yellow, the agent's on the right in white) and each side's tool calls under the
 captions fit on one screen; the stage and rubric results beside it
 timeline one audio-visual timeline in channels: the screen (a filmstrip, ``thumbs``), then user, user tool,
 agent and agent tool, then the events: frames sent (the screen images the agent got, ``frames``, with
 its vision requests), pop-ups, the window in front (``front``), the user's pointer and the call's own
 marks (its end, interruptions). Calls close in time are packed into rows so that nothing overlaps;
 a label that has no room is cut short and shown whole on hover. Hovering shows the screen at that
 moment; a click jumps there; a drag selects a span to play, loop or zoom into; ctrl and the wheel zoom
 transcript, stages, rubrics
 prompts the rest of the raw texts, collapsed blocks named by file or by what they are (``texts``): the world's
 prompt files, and the agent's and the user's system prompts and tools exactly as they were sent

Nothing on the page is a judgement made for this call alone: stages and rubrics are the scenario's own, and a result
appears only when a checker has written one (``result``), otherwise the cell says "Not scored". The two sides are
always "The user" and "The agent"; model ids belong in the tiles. The colours follow the Shades of Purple theme:
yellow for the user, light blue for the agent, green for done, pink for failed, orange for held, purple for events.

A world's demo builder calls ``render_viewer(run)`` with a run description (``SCHEMA``)::

 {
 "schema": "dwo-viewer-2",
 "title": "Task 1: The orders ready for the team meeting",
 "back": "../../index.html", # optional
 "back_alt": ["../index.html"], # optional: tried in turn when "back" is not there (a page reached by a link)
 "links": [{"label": "details.html", "href": "details.html"}], # optional, in the footer
 "tiles": [{"label": "Agent model", "value": "gemini-3.8-live", "tone": "agent", "title": "hover text"}],
 # tone: "user", "agent", "tool", or none for the default colour
 "scenario": {"name": "scenario.yaml", "source": "config/scenarios/task1_scenario1.yaml", "text": str,
 "mode": "audio_visual", "note": "Edited since this call"}, # optional; mode, source, note too
 "texts": [{"name": "world_policy.md", "source": "prompts/audio_visual/world/agent/world_policy.md", "text": str,
 "note": "Edited since this call"}], # note and source optional; a name that is a
 # file name is shown as one
 "evaluation_source": "scenario.yaml: evaluation", # optional, shown beside stages and rubrics
 "video": {"file": "episode.mp4", "poster": "poster.jpg"},
 "thumbs": {"dir": "thumbs", "every_s": 2.0, "n": 72, "width": 384, "height": 216}, # optional, make_thumbs
 "duration_s": 142.6,
 "voices": {"hz": 20, "user": [0 to 100,...], "agent": [...], "added": [...]}, # optional loudness envelopes
 # ("added": every sound the harness added to the agent's input)
 "turns": [{"side": "user" or "agent", "start": s, "end": s, "text": str}],
 "tools": [{"side":..., "t": s, "t_end": s, "name": str, "args": str, "status": str,
 "held": bool or [s, s], "vision": bool}], # vision: the call asks for a picture (a zoom)
 "frames": [s,...], # optional: when a screen image went to the agent
 "front": [{"t": s, "t_end": s, "label": str, "detail": str}], # optional: the window in front
 "events": [{"t": s, "t_end": s or None, "kind": "popup" or "pointer" or "sound" or "call", "label": str, "detail": str}],
 # "sound": an added sound (TV, colleague, room, event), drawn in the
 # "Added audio" row under the user
 # pop-ups, the user's pointer, the call's end; a missing kind counts as "call"
 "stages": [{"id", "name", "after", "check", "by", "result": None or {"pass": bool, "note": str}}],
 "rubrics": [{"id", "name", "reached", "check", "by",
 "result": None or {"pass": bool or None, "reached": bool, "applicable": bool, "note": str}}]
 }

``by`` (optional) says who checks a stage or rubric and what it reads ("By OSWorld · Reads the final file"). A rubric
whose result has ``applicable`` false does not count for this call's mode: it shows as "Not applicable" and is left
out of the rubric count. A rubric not reached shows "Not reached" beside its verdict, and its note gives the reason
(a note that itself starts "Not reached:" loses those words, already shown). A long note shows its first lines with a
button to show it all.

``make_thumbs(ffmpeg, video, out_dir)`` writes the filmstrip's frames beside the page and returns the ``thumbs``
entry; ``read_thumbs(page_dir)`` reads it back. The page is one file; the video, its poster and the thumbnails are
loaded beside it. A link to a moment is ``index.html#t=64``, to a span ``index.html#t=41-58``; either scrolls to the
video.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Mapping, Optional, Union

import yaml

from tau2.demo.core import visible_dashes

SCHEMA = "dwo-viewer-2"
_DASHES = ("\u2014", "\u2013")
THUMBS_FILE = "thumbs.json"
_FILE_NAME = re.compile(r"[\w.-]+\.[A-Za-z0-9]{1,8}")  # a raw text named by its file (scenario.yaml), not by what it is
_WORDS = re.compile(r"[A-Z][a-z]")  # a tile value in words ("Video, zoom"), not an id (SW_S2_w1_5) or a model (gemini-3.8-live)


def _esc(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def check_run(run: Mapping[str, Any]) -> None:
    """Raise ValueError when the run description cannot make a page."""
    if run.get("schema") != SCHEMA:
        raise ValueError(f"run schema must be {SCHEMA!r}, got {run.get('schema')!r}")
    for key in ("title", "duration_s", "turns", "tools"):
        if key not in run:
            raise ValueError(f"run description lacks {key!r}")
    for t in run.get("turns") or []:
        if t.get("side") not in ("user", "agent"):
            raise ValueError(f"a turn's side must be user or agent: {t!r}")
    for t in run.get("tools") or []:
        if t.get("side") not in ("user", "agent"):
            raise ValueError(f"a tool call's side must be user or agent: {t!r}")
    for x in run.get("tiles") or []:
        if not isinstance(x, Mapping) or not x.get("label"):
            raise ValueError(f"a tile needs a label: {x!r}")
    for x in run.get("texts") or []:
        if not isinstance(x, Mapping) or not x.get("name") or not isinstance(x.get("text"), str):
            raise ValueError(f"a text needs a name and its text: {str(x)[:80]!r}")
    sc = run.get("scenario")
    if sc is not None and (not isinstance(sc, Mapping) or not isinstance(sc.get("text"), str)):
        raise ValueError(f"the scenario needs its text: {str(sc)[:80]!r}")


# ------------------------------------------------------------------ the filmstrip's frames
def make_thumbs(ffmpeg: str, video: Union[str, Path], out_dir: Union[str, Path], every_s: float = 2.0,
                width: int = 384) -> dict:
    """Small JPEG frames of ``video`` every ``every_s`` seconds (``0000.jpg`` at 0 s, ``0001.jpg`` at ``every_s``...)
 in ``out_dir``, which is emptied first, plus ``thumbs.json``. Returns the run description's ``thumbs`` entry,
 whose ``dir`` is the folder's name (the page sits beside it)."""
    out = Path(out_dir)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    cmd = [str(ffmpeg), "-v", "error", "-y", "-i", str(video), "-vf", f"fps=1/{every_s:g},scale={int(width)}:-2",
           "-q:v", "6", "-start_number", "0", str(out / "%04d.jpg")]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg could not make thumbnails: %s" % p.stderr.decode(errors="replace")[-600:])
    files = sorted(out.glob("[0-9][0-9][0-9][0-9].jpg"))
    if not files:
        raise RuntimeError(f"ffmpeg made no thumbnails of {video}")
    w, h = int(width), round(int(width) * 9 / 16)
    try:
        from PIL import Image

        with Image.open(files[0]) as im:
            w, h = im.size
    except Exception:  # the size is a hint for the page only
        pass
    desc = dict(dir=out.name, every_s=float(every_s), n=len(files), width=w, height=h)
    (out / THUMBS_FILE).write_text(json.dumps(desc))
    return desc


def read_thumbs(page_dir: Union[str, Path, None], name: str = "thumbs") -> Optional[dict]:
    """The ``thumbs`` entry that ``make_thumbs`` left in ``page_dir/name``, or None."""
    if page_dir is None:
        return None
    f = Path(page_dir) / name / THUMBS_FILE
    try:
        d = json.loads(f.read_text())
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("n") else None


# ------------------------------------------------------------------ the scenario, cut to the call's mode
MODE_WORDS = {"audio_visual": "audio-visual", "voice": "voice"}
_KEY = re.compile(r"\s*(?:-\s+)?([A-Za-z_][\w-]*)\s*:(?:\s|$)")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _blank(line: str) -> bool:
    return not line.strip()


def _children(lines: list, start: int, end: int) -> list:
    """The lines of ``lines[start:end]`` one level down: the content lines (not blank, not a comment) least indented."""
    idx = [i for i in range(start, end) if not _blank(lines[i]) and not lines[i].lstrip().startswith("#")]
    if not idx:
        return []
    k = min(_indent(lines[i]) for i in idx)
    return [i for i in idx if _indent(lines[i]) == k]


def _block_end(lines: list, i: int, end: int) -> int:
    """Where the block that starts at line ``i`` ends: the next line, a comment too, indented no deeper than it (a
 list written at its key's own indent stays in the key's block). Blank lines before that stay outside the block."""
    k, item = _indent(lines[i]), lines[i].lstrip().startswith("- ")
    j = i + 1
    while j < end and (_blank(lines[j]) or _indent(lines[j]) > k
                       or (not item and _indent(lines[j]) == k and lines[j].lstrip().startswith("- "))):
        j += 1
    while j > i + 1 and _blank(lines[j - 1]):
        j -= 1
    return j


def _find(lines: list, start: int, end: int, key: str) -> Optional[int]:
    """The line of mapping key ``key`` directly inside ``lines[start:end]``."""
    for i in _children(lines, start, end):
        m = _KEY.match(lines[i])
        if m and m.group(1) == key and not lines[i].lstrip().startswith("- "):
            return i
    return None


def crop_scenario(text: str, mode: Optional[str]) -> str:
    """A scenario file cut to one mode, as written, comments kept: ``user_prompt`` keeps only the ``mode`` section, each
 rubric with ``by_mode`` keeps only that mode's branch, and a rubric whose ``modes`` leave ``mode`` out is cut whole.
 A comment line marks each cut. Text that is not such a scenario (or no mode) comes back as it is."""
    if not mode:
        return text
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError:
        return text
    if not isinstance(doc, dict):
        return text
    lines = text.split("\n")
    here = MODE_WORDS.get(mode, str(mode).replace("_", " "))
    cuts = []

    def cut_other_modes(start: int, end: int, keep: Any) -> None:
        for c in _children(lines, start, end):
            m = _KEY.match(lines[c])
            if m and m.group(1) != mode and (not isinstance(keep, Mapping) or m.group(1) in keep):
                cuts.append((c, _block_end(lines, c, end), "%s# %s: not shown, this call is %s" % (
                    " " * _indent(lines[c]), MODE_WORDS.get(m.group(1), m.group(1)), here)))

    up = _find(lines, 0, len(lines), "user_prompt")
    if up is not None and isinstance(doc.get("user_prompt"), Mapping) and mode in doc["user_prompt"]:
        cut_other_modes(up + 1, _block_end(lines, up, len(lines)), doc["user_prompt"])
    ev = _find(lines, 0, len(lines), "evaluation")
    rubrics = (doc.get("evaluation") or {}).get("rubrics") if isinstance(doc.get("evaluation"), Mapping) else None
    if ev is not None and isinstance(rubrics, list):
        ev_end = _block_end(lines, ev, len(lines))
        rb = _find(lines, ev + 1, ev_end, "rubrics")
        rb_end = _block_end(lines, rb, ev_end) if rb is not None else None
        items = [i for i in _children(lines, rb + 1, rb_end) if lines[i].lstrip().startswith("- ")] if rb is not None else []
        if len(items) == len(rubrics):
            for i, r in zip(items, rubrics):
                if not isinstance(r, Mapping):
                    continue
                i_end = _block_end(lines, i, rb_end)
                modes = [str(m) for m in r.get("modes") or []] if isinstance(r.get("modes"), list) else []
                if modes and mode not in modes:
                    cuts.append((i, i_end, "%s# %s: not shown, scored only in %s calls and this call is %s" % (
                        " " * _indent(lines[i]), r.get("id") or "a rubric", " and ".join(MODE_WORDS.get(m, m) for m in modes), here)))
                    continue
                if isinstance(r.get("by_mode"), Mapping) and mode in r["by_mode"]:
                    bm = _find(lines, i + 1, i_end, "by_mode")
                    if bm is not None:
                        cut_other_modes(bm + 1, _block_end(lines, bm, i_end), r["by_mode"])
    for start, end, mark in sorted(cuts, reverse=True):
        lines[start:end] = [mark]
    return "\n".join(lines)


def _scenario_html(sc: Optional[Mapping]) -> str:
    """The scenario file near the top: open, in a box of fixed height that scrolls, cut to the call's mode."""
    if not sc:
        return ""
    mode = sc.get("mode")
    text = crop_scenario(sc["text"], mode)
    name = str(sc.get("name") or "scenario.yaml")
    label = f"{name} ({MODE_WORDS.get(mode, str(mode).replace('_', ' '))})" if mode else name
    n = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    note = f'<span class="note">{_esc(sc["note"])}</span>' if sc.get("note") else ""
    return (f'<div class="texts scen" id="scenario"><details class="txt" open><summary><span class="nm file wide">{_esc(label)}</span>'
            f'<span class="src">{_esc(sc.get("source"))}</span>{note}<span class="n">{n} lines</span></summary>'
            f'<pre class="raw">\n{_esc(text)}</pre></details></div>')


# ------------------------------------------------------------------ the static parts
def _tiles_html(tiles: list) -> str:
    out = []
    for x in tiles:
        tone = x.get("tone")
        cls = "tile %s" % tone if tone in ("user", "agent", "tool") else "tile"
        title = f' title="{_esc(x["title"])}"' if x.get("title") else ""
        val = x.get("value")
        val = "Not recorded" if val in (None, "") else str(val)
        v = "v w" if _WORDS.match(val) else "v"  # words in the text face; ids, models, numbers and times in monospace
        out.append(f'<div class="{cls}"{title}><span class="k">{_esc(x.get("label"))}</span>'
                   f'<span class="{v}">{_esc(val)}</span></div>')
    return f'<div class="tiles">{"".join(out)}</div>' if out else ""


def _texts_html(texts: list) -> str:
    out = []
    for x in texts:
        text = x.get("text") or ""
        n = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
        note = f'<span class="note">{_esc(x["note"])}</span>' if x.get("note") else ""
        nm = "nm file" if _FILE_NAME.fullmatch(str(x["name"])) else "nm"  # a file name keeps its case, in monospace
        # the newline after <pre> is dropped by the HTML parser, so the text keeps its own first line as it is
        out.append(f'<details class="txt"><summary><span class="{nm}">{_esc(x["name"])}</span>'
                   f'<span class="src">{_esc(x.get("source"))}</span>{note}<span class="n">{n} lines</span></summary>'
                   f'<pre class="raw">\n{_esc(text)}</pre></details>')
    return f'<div class="texts">{"".join(out)}</div>' if out else ""


def _applies(res: Any) -> bool:
    """A rubric's result counts for this call's mode unless the checker says it does not apply, or that it is not valid
 (a harness failure: its difficulty was due and never delivered, so it says nothing about the agent)."""
    return isinstance(res, Mapping) and res.get("applicable") is not False and res.get("valid") is not False


_LONG_NOTE = 240  # characters: a longer note shows its first lines and a button to show it all


def _note_html(note: Any, shown: Optional[str] = None) -> str:
    """A checker's note under its verdict, as written. When the verdict already says ``shown`` ("Not reached") and the
 note starts with those words, they are not said twice."""
    t = "" if note is None else str(note).strip()
    if shown and t.lower().startswith(shown.lower() + ":"):
        t = t[len(shown) + 1:].strip()
        t = t[:1].upper() + t[1:]
    if not t:
        return ""
    if len(t) <= _LONG_NOTE:
        return f'<div class="note">{_esc(t)}</div>'
    return (f'<div class="note long"><div class="nt">{_esc(t)}</div>'
            f'<button class="more" type="button" aria-expanded="false">Show all</button></div>')


def _result_cell(res: Any, kind: str) -> str:
    if not isinstance(res, Mapping):
        return '<td class="res none">Not scored</td>'
    nr = kind == "rubric" and _applies(res) and res.get("reached") is False
    note = _note_html(res.get("note"), "Not reached" if nr else None)
    if isinstance(res, Mapping) and res.get("valid") is False:
        return f'<td class="res"><span class="verdict na">Harness failure, not scored</span>{note}</td>'
    if not _applies(res):
        return f'<td class="res"><span class="verdict na">Not applicable</span>{note}</td>'
    ok = bool(res.get("pass"))
    extra = '<span class="nr">Not reached</span>' if nr else ""
    return (f'<td class="res"><span class="verdict {"pass" if ok else "fail"}">{"Yes" if ok else "No"}</span>'
            f'{extra}{note}</td>')


def _table(rows: list, kind: str) -> str:
    if not rows:
        return '<p class="empty">This scenario defines none yet.</p>'
    mid = "reached" if kind == "rubric" else "after"
    head = f"<tr><th>ID</th><th>Name</th><th>{mid.capitalize()}</th><th>Check</th><th>Result</th></tr>"
    body = []
    for r in rows:
        by = f'<div class="by">{_esc(r.get("by"))}</div>' if r.get("by") else ""
        body.append(f'<tr><td class="id">{_esc(r.get("id"))}</td><td class="nm">{_esc(r.get("name"))}</td>'
                    f'<td class="mid">{_esc(r.get(mid) or "")}</td><td class="chk">{_esc(r.get("check"))}{by}</td>'
                    f'{_result_cell(r.get("result"), kind)}</tr>')
    return f'<div class="tw"><table class="ev">{head}{"".join(body)}</table></div>'


def _mark(res: Any, kind: str) -> tuple[str, str, str]:
    """(css class, mark, a word under the name) of one result: a tick, a cross, n/a, or a ring when not scored."""
    if not isinstance(res, Mapping):
        return "ns", "\u25cb", ""
    if res.get("active") is False:  # a cue this call did not run (never a fail)
        return "na", "off", "Not active in this call"
    if res.get("valid") is False:
        return "na", "n/a", "Harness failure, not scored"
    if not _applies(res):
        return "na", "n/a", "Not applicable"
    if kind == "rubric" and res.get("reached") is False:
        return "no", "\u2717", "Not reached"
    return ("ok", "\u2713", "") if res.get("pass") else ("no", "\u2717", "")


def _results_panel(stages: list, rubrics: list) -> str:
    """The stage and rubric results beside the video: S1 to S3 and R1 to R3 as ticks or crosses, and the counts."""
    if not stages and not rubrics:
        return ""
    rows = []
    for kind, items in (("stage", stages), ("rubric", rubrics)):
        for r in items:
            cls, txt, sub = _mark(r.get("result"), kind)
            short = _esc(r.get("id")).replace("ST", "S")
            sub = f'<span class="rs">{sub}</span>' if sub else ""
            rows.append(f'<div class="rr {cls}" title="{_esc(r.get("name"))}"><span class="rid">{short}</span>'
                        f'<span class="rb"><span class="rn">{_esc(r.get("name"))}</span>{sub}</span><span class="rm">{txt}</span></div>')
        if kind == "stage" and stages and rubrics:
            rows.append('<div class="rsep"></div>')
    scored_st = [r for r in stages if isinstance(r.get("result"), Mapping)]
    counted_rb = [r for r in rubrics if _applies(r.get("result"))]
    held = sum(1 for r in scored_st if r["result"].get("pass"))
    passed = sum(1 for r in counted_rb if r["result"].get("pass"))
    if scored_st:
        ok = held == len(stages)
        head = (f'<div class="rhead {"ok" if ok else "no"}"><b>{"Pass" if ok else "Fail"}</b>'
                f'<small>Stages {held} / {len(stages)}</small></div>')
    else:
        head = '<div class="rhead ns"><b>Not scored</b><small>No checker result yet</small></div>'
    foot = f'<div class="rfoot">Rubrics <b>{passed} / {len(counted_rb)}</b></div>' if counted_rb else ""
    return f'<aside class="res" id="res"><div class="lbl">Results</div>{head}{"".join(rows)}{foot}</aside>'


def render_viewer(run: Mapping[str, Any]) -> str:
    """The page's HTML (see the module docstring for ``run``)."""
    check_run(run)
    video = run.get("video") or {}
    alt = " ".join(str(x) for x in run.get("back_alt") or [])
    alt = f' data-alt="{_esc(alt)}"' if alt else ""
    back = f'<a class="back" id="back" href="{_esc(run["back"])}"{alt}>&larr; All calls</a>' if run.get("back") else ""
    texts = list(run.get("texts") or [])
    links = " &middot; ".join(f'<a href="{_esc(x.get("href"))}">{_esc(x.get("label"))}</a>'
                              for x in run.get("links") or [])
    src = run.get("evaluation_source")
    keys = ("duration_s", "turns", "tools", "events", "voices", "frames", "front", "thumbs")
    data = json.dumps({k: run.get(k) for k in keys}, ensure_ascii=False).replace("<", "\\u003c")
    page = (_HTML
            .replace("__TITLE__", _esc(run["title"]))
            .replace("__BACK__", back)
            .replace("__TILES__", _tiles_html(list(run.get("tiles") or [])))
            .replace("__SCENARIO__", _scenario_html(run.get("scenario")))
            .replace("__TEXTS__", ('<section class="sec" id="prompts"><div class="lbl">Prompts and tools<small>as sent in this call'
                                   '</small></div>%s</section>' % _texts_html(texts)) if texts else "")
            .replace("__VIDEO__", _esc(video.get("file") or ""))
            .replace("__POSTER__", _esc(video.get("poster") or ""))
            .replace("__EVSRC__", f"<small>{_esc(src)}</small>" if src else "")
            .replace("__RESULTS__", _results_panel(list(run.get("stages") or []), list(run.get("rubrics") or [])))
            .replace("__STAGES__", _table(list(run.get("stages") or []), "stage"))
            .replace("__RUBRICS__", _table(list(run.get("rubrics") or []), "rubric"))
            .replace("__LINKS__", links)
            .replace("__CSS__", _CSS)
            .replace("__JS__", _JS)
            .replace("__DATA__", data))
    if any(d in page for d in _DASHES):
        raise ValueError("the page holds an em or en dash (house style); fix the run description's text")
    own = visible_dashes(re.sub(r'<pre class="raw">.*?</pre>', " ", page, flags=re.S))
    if own:
        raise ValueError("the page shows a double hyphen (house style): %s" % own[:2])
    return page


# the page's look: Shades of Purple (Ahmad Awais), a dark purple ground with yellow for the user, light blue for the
# agent, green for done, pink for failed, orange for held, purple for events and lavender for secondary text and grid
_CSS = r"""
:root{--bg:#1E1E3F;--bg2:#2D2B55;--bg3:#3B3874;--deep:#191838;--line:rgba(165,153,233,.16);--line2:rgba(165,153,233,.32);
--ink:#FFFFFF;--ink2:#E3DFF8;--lav:#A599E9;--faint:#8F86CC;--user:#FAD000;--agent:#9EFFFF;--green:#A5FF90;--pink:#FF628C;
--orange:#FF9D00;--purple:#B362FF;--plum:#DCC2FF;--indigo:#4D21FC;--sel:rgba(179,98,255,.2);
--added:#E879F9;--added-bg:rgba(232,121,249,.16);
--sans:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
--mono:ui-monospace,SFMono-Regular,"JetBrains Mono","Cascadia Code",Menlo,Consolas,"DejaVu Sans Mono",monospace;color-scheme:dark}
:root[data-theme="light"]{--added:#C026D3;--added-bg:rgba(192,38,211,.12)} /* [tau2-av] added audio */
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--ink2);font:14px/1.5 var(--sans)}
a{color:var(--lav);text-decoration:none}a:hover{color:var(--ink);text-decoration:underline}
button{font:inherit}code{font-family:var(--mono)}
::selection{background:rgba(179,98,255,.4)}
main{max-width:1820px;margin:0 auto;padding:14px 24px 40px}
.top{display:flex;align-items:baseline;gap:16px;margin:0 0 12px}
.back{font:500 12.5px var(--sans);color:var(--lav);white-space:nowrap}
h1{margin:0;font:650 21px/1.3 var(--sans);color:var(--ink);letter-spacing:0}
.tiles{display:flex;flex-wrap:wrap;gap:4px;margin:0 0 12px}
.tile{background:var(--bg2);border:1px solid var(--line);border-radius:7px;padding:4px 8px 5px;min-width:72px}
.tile .k{display:block;font:600 10px/1.6 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--lav)}
.tile .v{display:block;font:12.5px/1.45 var(--mono);color:var(--ink);white-space:nowrap}
.tile .v.w{font:500 13px/1.45 var(--sans)}
.tile.user .v{color:var(--user)}.tile.agent .v{color:var(--agent)}.tile.tool .v{color:var(--green)}
.texts{border:1px solid var(--line);border-radius:8px;background:var(--bg2);overflow:hidden}
details.txt+details.txt{border-top:1px solid var(--line)}
details.txt summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:16px;padding:0 14px;min-height:29px}
details.txt summary::-webkit-details-marker{display:none}
details.txt summary::before{content:"\25B8";color:var(--lav);width:10px;flex:none;font-size:12px}
details.txt[open] summary::before{content:"\25BE"}
details.txt summary:hover{background:var(--bg3)}
summary .nm{flex:0 0 210px;font:600 10.5px/1.4 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--ink)}
summary .nm.file{font:13px/1.4 var(--mono);letter-spacing:0;text-transform:none}summary .nm.wide{flex:none}
.scen{margin-top:2px}.scen pre.raw{height:46vh;max-height:none;min-height:240px}
.scen details.txt summary{min-height:31px}
summary .src{font:12.5px var(--mono);color:var(--faint);flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
summary .note{font:12.5px var(--sans);color:var(--orange);white-space:nowrap}summary .n{font:12px var(--mono);color:var(--faint);flex:none}
pre.raw{margin:0;padding:10px 14px 12px 40px;max-height:70vh;overflow:auto;white-space:pre-wrap;word-break:break-word;
font:12.5px/1.55 var(--mono);color:var(--ink2);background:var(--deep);border-top:1px solid var(--line)}
.sec{margin-top:22px}
.lbl{display:flex;align-items:center;gap:12px;margin:0 0 8px;min-height:24px;font:700 11.5px/1.6 var(--sans);letter-spacing:.12em;
text-transform:uppercase;color:var(--ink)}
.lbl::before{content:"";width:3px;height:13px;border-radius:2px;background:var(--purple);margin-right:-4px}
.lbl small{font:12px var(--mono);letter-spacing:0;text-transform:none;color:var(--faint);font-weight:400}
#video{margin-top:16px}
.vwrap{display:flex;gap:16px;align-items:flex-start;justify-content:center}
.vcol{width:min(calc(100% - 260px),calc((100vh - 236px) * 16 / 9));margin:0;flex:none}
@media (max-width:1100px){.vwrap{flex-wrap:wrap}.vcol{width:100%}.res{width:100%}}
.res{width:244px;flex:none;background:var(--bg2);border:1px solid var(--line);border-radius:8px;padding:10px 14px 12px}
.res .lbl{margin:0 0 2px}
.rhead{display:flex;flex-direction:column;margin:2px 0 10px}
.rhead b{font:700 26px/1.15 var(--sans)}.rhead small{font:500 12.5px/1.5 var(--sans);color:var(--lav)}
.rhead.ok b{color:var(--green)}.rhead.no b{color:var(--pink)}.rhead.ns b{color:var(--lav);font-size:19px}
.rr{display:grid;grid-template-columns:24px minmax(0,1fr) 26px;gap:6px;align-items:start;padding:6px 0;border-top:1px solid var(--line)}
.rid{font:600 12px/18px var(--mono);color:var(--lav)}
.rb{min-width:0}.rn{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:13px;line-height:18px;color:var(--ink)}
.rs{display:block;font-size:11.5px;line-height:16px;color:var(--lav)}.rr.no .rs{color:var(--orange)}
.rm{font:700 15px/18px var(--sans);text-align:right}.rr.ok .rm{color:var(--green)}.rr.no .rm{color:var(--pink)}
.rr.na .rm{font:600 11px/18px var(--mono);color:var(--lav)}.rr.ns .rm{color:var(--faint);font-weight:400}
.rsep{height:8px}.rfoot{margin-top:4px;padding-top:9px;border-top:1px solid var(--line2);font:500 13px var(--sans);color:var(--lav)}
.rfoot b{color:var(--ink);font-weight:700;margin-left:4px}
.vcol:fullscreen{width:100%;height:100%;display:flex;flex-direction:column;padding:14px 22px;background:var(--bg)}
.sbox{position:relative;aspect-ratio:16/9}
.stage{position:absolute;inset:0;background:#000;border:1px solid var(--line2);border-radius:8px;overflow:hidden}
.vcol.mini .stage{position:fixed;inset:auto 16px 16px auto;width:448px;height:252px;z-index:30;border-color:var(--purple);box-shadow:0 10px 30px rgba(0,0,0,.6)}
.mx{display:none;position:absolute;top:6px;right:6px;z-index:2;width:24px;height:24px;border-radius:50%;cursor:pointer;background:rgba(30,30,63,.85);border:1px solid var(--line2);color:#fff;font-size:13px;line-height:1}
.vcol.mini .mx{display:block}
.vcol:fullscreen .sbox{flex:1;aspect-ratio:auto}
video{display:block;width:100%;height:100%;object-fit:contain;background:#000}
.bigplay{position:absolute;inset:0;margin:auto;width:66px;height:66px;border-radius:50%;cursor:pointer;
background:rgba(45,43,85,.82);border:1px solid var(--purple);color:#fff;font-size:24px;display:grid;place-items:center;padding-left:4px}
.bigplay:hover{background:rgba(77,33,252,.85)}
.playing .bigplay{opacity:0;pointer-events:none}
.hud{position:absolute;left:0;right:0;bottom:0;display:flex;align-items:center;gap:10px;padding:18px 12px 8px;
background:linear-gradient(transparent,rgba(25,24,56,.88))}
.playing .stage:not(:hover) .hud{opacity:0}
.hud button{background:none;border:0;color:#fff;cursor:pointer;font-size:13px;padding:3px 8px;border-radius:4px}
.hud button:hover{background:rgba(255,255,255,.12)}
.bar{flex:1;height:5px;border-radius:3px;background:rgba(255,255,255,.2);cursor:pointer;position:relative}
.bar i{position:absolute;left:0;top:0;bottom:0;border-radius:3px;background:var(--purple)}
.clock{font:12.5px var(--mono);color:var(--ink2);min-width:96px}
.caps{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:8px}
.cap{height:80px;overflow:hidden;border-radius:8px;padding:5px 12px;background:var(--bg2);border:1px solid var(--line)}
.cap .who{font:700 10.5px/1.6 var(--sans);letter-spacing:.1em;text-transform:uppercase}
.cap.user .who{color:var(--user)}.cap.agent{text-align:right}.cap.agent .who{color:var(--agent)}
.cap p{margin:1px 0 0;font-size:17px;line-height:1.42;font-weight:500}
.cap.user p{color:var(--user)}.cap.agent p{color:var(--ink)}
.cap p span{opacity:.32}.cap p span.on{opacity:1}
.cap.live.user{border-color:rgba(250,208,0,.6)}.cap.live.agent{border-color:rgba(158,255,255,.6)}
.cap.idle p{color:var(--faint)}
.snd{--fc:var(--added)}.f-ok{--fc:var(--green)}.f-bad{--fc:var(--pink)}.f-hold{--fc:var(--orange)}.f-off{--fc:var(--lav)}.vis{--fc:var(--plum)}
.toolrow{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:6px}
.tools{display:flex;flex-direction:column;gap:4px;height:84px;overflow:hidden}.tools.user{align-items:flex-start}.tools.agent{align-items:flex-end}
.chip{display:inline-flex;align-items:center;gap:9px;max-width:100%;height:25px;flex:none;padding:0 6px 0 9px;border-radius:6px;
font:12.5px var(--mono);background:var(--bg2);border:1px solid var(--line);border-left:3px solid var(--fc)}
.tools.agent .chip{border-left:1px solid var(--line);border-right:3px solid var(--fc);padding:0 9px 0 6px}
.chip b{font-weight:600;color:var(--fc)}
.chip span{color:var(--lav);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:560px}
.chip i{font:600 11px/18px var(--sans);font-style:normal;padding:0 8px;border-radius:999px;background:rgba(255,255,255,.07);color:var(--fc)}
.chip.fresh{background:var(--bg3)}.chip.old{opacity:.5}
.tools .none{color:var(--faint);font:12.5px var(--sans);padding:4px 2px}
.lbl .lg,.lbl .zc,.lbl .fol{text-transform:none;letter-spacing:0;font-weight:400}
.lg{display:flex;gap:14px;margin-left:auto;font:12px var(--sans);color:var(--lav)}
.lg span{display:inline-flex;align-items:center;gap:6px}
.lg i{width:12px;height:10px;border-radius:2px;border:1px solid var(--fc);background:color-mix(in srgb,var(--fc) 25%,transparent)}
.lg .held i{border:1.5px dashed var(--orange);background:none}
.zc{display:inline-flex;align-items:center;gap:4px}
.lg+.zc{margin-left:14px}.lbl>.zc:first-of-type{margin-left:auto}
.zc button,.tlbar button{background:var(--bg2);border:1px solid var(--line2);color:var(--ink);font:12px var(--sans);
padding:1px 10px;border-radius:5px;cursor:pointer}
.zc button:hover,.tlbar button:hover{border-color:var(--purple);background:var(--bg3)}
#zl{font:12px var(--mono);color:var(--lav);min-width:34px;text-align:center}
.tl{display:flex;border:1px solid var(--line2);border-radius:8px;background:var(--deep);overflow:hidden;user-select:none}
.gut{flex:0 0 122px;border-right:1px solid var(--line2);background:var(--bg2)}
.tag{display:flex;align-items:center;gap:8px;padding:0 12px;font:600 10.5px/1 var(--sans);letter-spacing:.09em;text-transform:uppercase;
color:var(--lav);border-bottom:1px solid var(--line);white-space:nowrap;overflow:hidden}
.tag i{width:8px;height:8px;border-radius:2px;flex:none;background:var(--faint)}
.tag.on{color:var(--ink);background:rgba(255,255,255,.045)}.tag.on i{box-shadow:0 0 0 3px rgba(255,255,255,.14)}
.tag.rul{border-bottom-color:var(--line2)}
.tag.grp{font-size:9.5px;letter-spacing:.16em;color:var(--faint);background:var(--deep);border-top:1px solid var(--line2)}
.c-user i{background:var(--user)}.c-agent i{background:var(--agent)}.c-lav i{background:var(--lav)}
.c-purple i{background:var(--purple)}.c-ink i{background:var(--ink)}.c-added i{background:var(--added)}
.c-added span{color:var(--added)}
.scr{flex:1;min-width:0;overflow-x:auto;overflow-y:hidden}
.inn{position:relative;cursor:crosshair}
.ruler{position:relative;height:26px;border-bottom:1px solid var(--line2);background:var(--bg2);overflow:hidden;cursor:ew-resize}
.ruler b{position:absolute;top:0;bottom:0;border-left:1px solid rgba(165,153,233,.5);padding:4px 0 0 5px;
font:500 10.5px/1 var(--mono);color:var(--lav);white-space:nowrap}
.ruler i{position:absolute;bottom:0;height:5px;border-left:1px solid rgba(165,153,233,.35)}
.grid{position:absolute;left:0;right:0;top:26px;bottom:0;pointer-events:none}
.grid i{position:absolute;top:0;bottom:0;border-left:1px solid rgba(165,153,233,.075)}
.ch{position:relative;border-bottom:1px solid var(--line);overflow:hidden}
.ch.k-group{background:var(--deep);border-top:1px solid var(--line2)}
.ch canvas{position:absolute;top:0;left:0;pointer-events:none}
.it{position:absolute;display:flex;align-items:center;border-radius:4px;cursor:pointer;overflow:hidden;white-space:nowrap}
.it.pt{border-radius:2px}
.it.in>span{min-width:0;padding:0 6px;overflow:hidden;text-overflow:ellipsis;font:11.5px var(--mono)}
.it.in>span em{font-style:normal;color:var(--lav);margin-left:8px}
.it.turn.user{background:rgba(250,208,0,.06);border:1px solid rgba(250,208,0,.72)}
.it.turn.agent{background:rgba(158,255,255,.05);border:1px solid rgba(158,255,255,.66)}
.it.turn.live.user{background:rgba(250,208,0,.2)}.it.turn.live.agent{background:rgba(158,255,255,.17)}
.it.tool{border:1px solid var(--fc);color:var(--fc);background:color-mix(in srgb,var(--fc) 18%,transparent)}
.it.tool.live{background:color-mix(in srgb,var(--fc) 38%,transparent)}
.it.tool .held{position:absolute;top:1px;bottom:1px;border:1.5px dashed var(--orange);border-radius:3px;pointer-events:none}
.it.ev.popup{background:rgba(179,98,255,.2);border:1px solid var(--purple);color:var(--plum)}
.it.ev.popup.live{background:rgba(179,98,255,.38)}
.it.ev.pointer{background:var(--user)}.it.ev.call{background:var(--ink)}
.it.ev.sound{background:var(--added-bg);border:1px solid var(--added);color:var(--ink)}
.it.ev.sound.live{background:rgba(232,121,249,.32)}
.it.ev.pt.live{box-shadow:0 0 0 3px rgba(255,255,255,.22)}
.it.seg{background:rgba(165,153,233,.1);border:1px solid rgba(165,153,233,.4);color:var(--ink2)}
.it.seg.s1{background:rgba(77,33,252,.24);border-color:rgba(140,110,255,.62)}.it.seg.s2{background:rgba(255,98,140,.1);border-color:rgba(255,98,140,.42)}
.it.seg.live{border-color:var(--lav)}
.it.sel{outline:2px solid var(--purple);outline-offset:1px}
.lab{position:absolute;font:11.5px var(--mono);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:pointer;color:var(--fc,var(--ink2))}
.lab.popup{color:var(--plum)}.lab.pointer{color:var(--user)}.lab.sound{color:var(--added)}.lab.call{color:var(--ink)}
.selr{position:absolute;top:0;bottom:0;display:none;pointer-events:none;background:var(--sel);
border-left:1px solid var(--purple);border-right:1px solid var(--purple);z-index:3}
.hvl{position:absolute;top:0;bottom:0;display:none;pointer-events:none;border-left:1px dashed rgba(165,153,233,.85);z-index:4}
.ph{position:absolute;top:0;bottom:0;margin-left:-1px;pointer-events:none;border-left:2px solid #fff;z-index:5}
.ph b,.hvt{position:absolute;top:4px;font:700 10.5px/16px var(--mono);padding:0 5px;border-radius:3px;white-space:nowrap;pointer-events:none}
.ph b{left:-1px;background:#fff;color:var(--bg)}
.hvt{display:none;background:var(--lav);color:var(--bg);z-index:6}
.tlbar{display:flex;align-items:center;gap:12px;min-height:34px;margin-top:6px;font:12.5px var(--sans);color:var(--lav)}
.tlbar b{color:var(--ink);font:600 12.5px var(--mono)}.tlbar .pk{color:var(--ink2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
max-width:56%}.tlbar .pk b{font-family:var(--sans)}.tlbar .pk code{color:var(--green)}.tlbar .hint{color:var(--faint)}
.tlbar button.on{border-color:var(--purple);color:var(--plum)}
.tlbar .sp{margin-left:auto;display:flex;gap:6px}
.tip{position:fixed;z-index:40;pointer-events:none;width:390px;background:#17162F;border:1px solid var(--line2);border-radius:8px;
padding:8px 10px 9px;font:12.5px/1.45 var(--sans);color:var(--ink2);display:none;box-shadow:0 12px 32px rgba(0,0,0,.55)}
.tip .h{display:flex;justify-content:space-between;gap:10px;margin-bottom:4px;font:700 10px/1.6 var(--sans);letter-spacing:.1em;
text-transform:uppercase;color:var(--lav)}
.tip .h span+span{font:600 11.5px/1.4 var(--mono);letter-spacing:0;text-transform:none;color:var(--ink)}
.tip img{display:block;width:100%;border-radius:4px;margin:3px 0 7px;background:#000}
.tip hr{border:0;border-top:1px solid var(--line);margin:7px 0}
.tip .tt{font:12px/1.5 var(--mono);color:var(--ink2)}.tip .tt code{font-weight:700;color:var(--fc,var(--ink))}
.tip .tx{margin-top:3px;color:var(--ink);font-size:13px}.tip .ar{margin-top:3px;font:12px/1.45 var(--mono);color:var(--ink2);word-break:break-word}
.tip .kv{margin-top:2px;font-size:12px}.tip .kv .f-ok,.tip .kv .f-bad,.tip .kv .f-hold,.tip .kv .f-off{color:var(--fc)}
.tip .s{color:var(--added)}.tip .u{color:var(--user)}.tip .a{color:var(--agent)}.tip .p{color:var(--plum)}.tip .l{color:var(--lav)}.tip .m{color:var(--lav)}
.tip .pu{color:var(--plum)}.tip .w{color:var(--orange)}
.fol{display:flex;gap:6px;align-items:center;margin-left:auto;font:12.5px var(--sans);color:var(--lav)}
.fol input{accent-color:var(--purple)}
.tr{max-height:520px;overflow:auto;padding:6px 8px 6px 4px;border:1px solid var(--line);border-radius:8px;background:var(--bg2)}
.row{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:2px 6px}
.row>div{grid-column:1}.row.agent>div{grid-column:2}.row.ev>div{grid-column:1/3;text-align:center}
.say{border-radius:6px;padding:5px 10px 7px;cursor:pointer;border:1px solid transparent}
.row.user .say{background:rgba(250,208,0,.055);box-shadow:inset 2px 0 0 rgba(250,208,0,.6)}
.row.agent .say{background:rgba(158,255,255,.045);box-shadow:inset -2px 0 0 rgba(158,255,255,.55)}
.say:hover{border-color:var(--line2)}.say.now{border-color:var(--purple)}
.say .nm{font:700 10.5px/1.6 var(--sans);letter-spacing:.09em;text-transform:uppercase}
.row.user .nm{color:var(--user)}.row.agent .nm{color:var(--agent)}
.ts{font:11px var(--mono);color:var(--faint);margin-right:9px}
.say .tx{display:block;margin-top:1px;color:var(--ink2)}
.tcall{font:12px var(--mono);color:var(--lav);cursor:pointer;padding:1px 10px}.row.agent .tcall{text-align:right}
.tcall code{font-weight:600;color:var(--fc)}.tcall .st{color:var(--fc);font-family:var(--sans)}
.evline{font:12.5px var(--sans);color:var(--plum);cursor:pointer}.row.ev.snd .evline{color:var(--added)}
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:8px;background:var(--bg2)}
table.ev{width:100%;border-collapse:collapse;font-size:13.5px}
table.ev th{text-align:left;font:700 10.5px var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--lav);
padding:8px 12px;border-bottom:1px solid var(--line2)}
table.ev td{padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top;color:var(--ink2)}
table.ev tr:last-child td{border-bottom:0}td.id{font:600 12.5px var(--mono);color:var(--lav);white-space:nowrap}
td.nm{font-weight:600;color:var(--ink);min-width:150px;width:17%}td.mid{min-width:120px;width:17%}
td.chk{min-width:260px;width:30%}td .by{margin-top:4px;font-size:12px;color:var(--lav)}
td.res{min-width:300px;width:34%}td.res.none{color:var(--faint);font-size:12.5px}
.verdict{display:inline-block;padding:1px 10px;border-radius:999px;font:700 11.5px/1.6 var(--sans)}
.verdict.pass{background:rgba(165,255,144,.14);color:var(--green)}.verdict.fail{background:rgba(255,98,140,.16);color:var(--pink)}
.verdict.na{background:rgba(165,153,233,.14);color:var(--lav)}
.nr{margin-left:8px;font-size:12px;color:var(--orange)}.note{white-space:normal;font-size:12.5px;color:var(--lav);margin-top:5px;word-break:break-word}
.note.long .nt{display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}.note.long.open .nt{display:block}
.note .more{margin-top:3px;padding:0;background:none;border:0;color:var(--plum);font:600 12px var(--sans);cursor:pointer}
.note .more:hover{text-decoration:underline}
.empty{color:var(--faint);font-size:13px;margin:0}
footer{margin-top:24px;font:12.5px var(--mono);color:var(--faint)}
"""

_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>__TITLE__</title><style>__CSS__</style></head>
<body><main>
<header><div class="top">__BACK__<h1>__TITLE__</h1></div>
__TILES__
__SCENARIO__
</header>
<section class="sec" id="video"><div class="lbl">Video</div>
<div class="vwrap"><div class="vcol" id="vcol">
  <div class="sbox" id="sbox"><div class="stage"><video id="v" src="__VIDEO__" poster="__POSTER__" preload="metadata" playsinline></video>
    <button class="bigplay" id="bp" aria-label="Play">&#9654;</button><button class="mx" id="mx" aria-label="Close the small player">&times;</button>
    <div class="hud"><button id="pp" aria-label="Play or pause">&#9654;</button><span class="clock" id="clk">0:00 / 0:00</span>
      <div class="bar" id="bar"><i id="barf"></i></div><button id="spd">1&times;</button>
      <button id="fs" aria-label="Full screen">&#x26F6;</button></div></div></div>
  <div class="caps"><div class="cap user idle" id="cu"><div class="who">The user</div><p>&hellip;</p></div>
    <div class="cap agent idle" id="ca"><div class="who">The agent</div><p>&hellip;</p></div></div>
  <div class="toolrow"><div class="tools user" id="tu"></div><div class="tools agent" id="ta"></div></div>
</div>__RESULTS__</div></section>
<section class="sec" id="timeline"><div class="lbl">Timeline<span class="lg" id="lg"></span><span class="zc"><button id="zo" aria-label="Zoom out">&minus;</button>
  <span id="zl">1&times;</span><button id="zi" aria-label="Zoom in">+</button><button id="zf">Fit</button></span></div>
<div class="tl"><div class="gut" id="gut"></div><div class="scr" id="scr"><div class="inn" id="inn"></div></div></div>
<div class="tlbar" id="tlbar"></div></section>
<section class="sec" id="transcript"><div class="lbl">Transcript<label class="fol"><input type="checkbox" id="fol" checked>
  Follow the video</label></div>
<div class="tr" id="tr"></div></section>
<section class="sec" id="stages"><div class="lbl">Stages__EVSRC__</div>
__STAGES__</section>
<section class="sec" id="rubrics"><div class="lbl">Rubrics__EVSRC__</div>
__RUBRICS__</section>
__TEXTS__
<footer>__LINKS__</footer>
</main><div class="tip" id="tip"></div>
<script id="run" type="application/json">__DATA__</script>
<script>__JS__</script></body></html>"""

_JS = r"""
(function(){
const R=JSON.parse(document.getElementById('run').textContent);
const $=id=>document.getElementById(id), v=$('v'), vcol=$('vcol');
const D=R.duration_s||0, NAME={user:'The user',agent:'The agent'};
const by=k=>(a,b)=>(a[k]||0)-(b[k]||0);
const turns=(R.turns||[]).slice().sort(by('start')), tools=(R.tools||[]).slice().sort(by('t'));
const events=(R.events||[]).slice().sort(by('t')), front=(R.front||[]).slice().sort(by('t'));
const frames=(R.frames||[]).slice().sort((a,b)=>a-b), TH=(R.thumbs&&R.thumbs.n)?R.thumbs:null;
const ENV=(R.voices&&R.voices.hz)?R.voices:null;
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt=s=>{s=Math.max(0,s||0);const m=Math.floor(s/60),x=Math.floor(s%60);return m+':'+String(x).padStart(2,'0')};
const fmt1=s=>{s=Math.round(Math.max(0,s||0)*10)/10;const m=Math.floor(s/60),x=s-60*m;return m+':'+(x<10?'0':'')+x.toFixed(1)};
const end=x=>(x.t_end==null||x.t_end<x.t)?x.t:x.t_end;
const heldOf=x=>Array.isArray(x.held)?x.held:(x.held?[x.t,end(x)]:null);
const span=(a,b)=>(b!=null&&b>a+.05)?fmt1(a)+' to '+fmt1(b)+' <span class="m">('+(b-a).toFixed(1)+' s)</span>':fmt1(a);
// a status as the page writes it ("too_large" as "Too large"), and its colour: done, failed, held or running, cancelled
const word=s=>{s=String(s==null?'':s).replace(/_/g,' ');return s.charAt(0).toUpperCase()+s.slice(1)};
const fam=s=>{s=String(s||'done');return /^(done|ok|success)/.test(s)?'ok':/cancel/.test(s)?'off':/held|running|pending/.test(s)?'hold':
 /fail|error|too_large|timeout|reject|invalid|refused/.test(s)?'bad':'off'};
const plural=(n,w)=>n+' '+w+(n===1?'':'s');
let pend=null;const cur=()=>(v.readyState>0||pend==null)?(v.currentTime||0):pend;
const clampT=t=>Math.max(0,Math.min(D||v.duration||0,t));
function seek(t){t=clampT(t);if(v.readyState>0)v.currentTime=t;else pend=t;tick()}
// ------------------------------------------------------------------ transport
const pp=$('pp'), bp=$('bp');
function toggle(){if(v.paused){const p=v.play();if(p&&p.catch)p.catch(()=>{})}else v.pause()}
bp.onclick=toggle;pp.onclick=toggle;v.onclick=toggle;
v.onplay=()=>{vcol.classList.add('playing');pp.innerHTML='&#10074;&#10074;';engaged=true;mini();loop()};
v.onpause=()=>{vcol.classList.remove('playing');pp.innerHTML='&#9654;'};
const rates=[1,1.5,2];$('spd').onclick=e=>{const i=(rates.indexOf(v.playbackRate)+1)%rates.length;v.playbackRate=rates[i];e.target.innerHTML=rates[i]+'&times;'};
// while the video plays out of view it floats in a corner, until it is back in view or closed
let engaged=false,dismissed=false,inView=true;
function mini(){vcol.classList.toggle('mini',!inView&&engaged&&!dismissed&&!document.fullscreenElement)}
if('IntersectionObserver' in window)new IntersectionObserver(es=>{for(const e of es){inView=e.intersectionRatio>.2;if(inView){dismissed=false;engaged=!v.paused}}mini()},
 {threshold:[0,.2,.5]}).observe($('sbox'));
$('mx').onclick=e=>{e.stopPropagation();dismissed=true;mini()};
$('fs').onclick=()=>{document.fullscreenElement?document.exitFullscreen():vcol.requestFullscreen&&vcol.requestFullscreen()};
$('bar').onclick=e=>{const r=e.currentTarget.getBoundingClientRect();seek((e.clientX-r.left)/r.width*(D||v.duration))};
document.addEventListener('click',e=>{if(e.target.tagName==='BUTTON')e.target.blur()});
document.addEventListener('keydown',e=>{if(/INPUT|TEXTAREA|SELECT|SUMMARY|BUTTON/.test(e.target.tagName))return;
 if(e.code==='Space'){e.preventDefault();toggle()}
 else if(e.code==='ArrowRight')seek(cur()+(e.shiftKey?1:5));else if(e.code==='ArrowLeft')seek(cur()-(e.shiftKey?1:5));
 else if(e.code==='Escape')clearSel()});
// ------------------------------------------------------------------ captions and tool calls under the video
const memo={};
function caption(side,t){
 let u=null;for(const x of turns){if(x.side!==side)continue;if(x.start<=t&&t<=x.end+1.2)u=x;if(x.start>t)break}
 const el=$(side==='user'?'cu':'ca'),p=el.querySelector('p');
 if(!u){if(memo[side]!=='idle'){memo[side]='idle';el.classList.add('idle');el.classList.remove('live');p.innerHTML='&hellip;'}return}
 const w=u.text.split(/\s+/).filter(Boolean),f=Math.min(1,Math.max(0,(t-u.start)/Math.max(.3,u.end-u.start))),n=Math.ceil(w.length*f);
 const key=u.start+':'+n+':'+(t<=u.end);if(memo[side]===key)return;memo[side]=key;
 el.classList.remove('idle');el.classList.toggle('live',t<=u.end);
 // two lines of words around the one being spoken, as many as the caption's width holds
 const room=Math.max(30,2*Math.floor((el.clientWidth-26)/9)-6);let a=n,b=n,c=0;
 while(a>0&&c+w[a-1].length+1<=room*.75){a-=1;c+=w[a].length+1}
 while(b<w.length&&c+w[b].length+1<=room){c+=w[b].length+1;b+=1}if(a===b&&b<w.length)b+=1;
 p.innerHTML=(a>0?'<span class="on">&hellip;</span> ':'')+w.slice(a,b).map((x,i)=>'<span'+(a+i<n?' class="on"':'')+'>'+esc(x)+'</span>').join(' ')+(b<w.length?' <span>&hellip;</span>':'');
}
function stateAt(x,t){if(t<end(x)){const h=heldOf(x);return (h&&t>=h[0]&&t<h[1])?'held':'running'}return x.status||'done'}
function toolrow(side,t){
 const list=tools.filter(x=>x.side===side&&x.t<=t).slice(-3);
 const key=list.map(x=>x.t+stateAt(x,t)+(t-x.t<1.5?'f':'')+((t-end(x))>15?'o':'')).join('|');
 if(memo['t'+side]===key)return;memo['t'+side]=key;
 const el=$(side==='user'?'tu':'ta');
 if(!list.length){el.innerHTML='<div class="none">No tool calls yet</div>';return}
 el.innerHTML=list.map(x=>{const st=stateAt(x,t);
  return '<div class="chip f-'+fam(st)+(x.vision&&fam(st)==='ok'?' vis':'')+(t-x.t<1.5?' fresh':'')+((t-end(x))>15?' old':'')+'"><b>'+esc(x.name)+'</b>'+
  (x.args?'<span title="'+esc(x.args)+'">'+esc(x.args)+'</span>':'')+'<i>'+esc(word(st))+'</i></div>'}).join('');
}
// ------------------------------------------------------------------ the timeline: channels
const gut=$('gut'),scr=$('scr'),inn=$('inn'),tip=$('tip'),tlbar=$('tlbar');
const thumbSrc=i=>TH.dir+'/'+String(i).padStart(4,'0')+'.jpg';
const thumbAt=t=>Math.max(0,Math.min(TH.n-1,Math.round(t/TH.every_s)));
const AR=TH&&TH.width&&TH.height?TH.width/TH.height:16/9;
const IM=TH?Array.from({length:TH.n},(_,i)=>{const im=new Image();im.onload=()=>sched();im.src=thumbSrc(i);return im}):[];
const kindOf=x=>(x.kind==='popup'||x.kind==='pointer'||x.kind==='sound')?x.kind:'call';
const evOf=k=>events.filter(x=>kindOf(x)===k);
const CH=[];
if(TH)CH.push({id:'screen',label:'Screen',c:'lav',k:'film',h:58,draw:drawFilm});
CH.push({id:'user',label:'User',c:'user',k:'speech',draw:envDraw('user')});
// [tau2-av] every sound the harness added to the agent's input (TV, colleague, room, events, desktop): its own row
const HAS_ADDED=evOf('sound').length>0||!!(ENV&&ENV.added&&ENV.added.some(x=>x>0));
if(HAS_ADDED)CH.push({id:'added',label:'Added audio',c:'added',k:'speech',draw:envDraw('added')});
CH.push({id:'utool',label:'User tool',c:'user',k:'items'},
 {id:'agent',label:'Agent',c:'agent',k:'speech',draw:envDraw('agent')},{id:'atool',label:'Agent tool',c:'agent',k:'items'});
const EVC=[];
if(frames.length||tools.some(x=>x.vision))EVC.push({id:'frames',label:'Frames sent',c:'lav',k:'ticks',h:24,draw:drawFrames});
if(evOf('popup').length)EVC.push({id:'popup',label:'Pop-ups',c:'purple',k:'items'});
if(front.length)EVC.push({id:'front',label:'In front',c:'lav',k:'items'});
if(evOf('pointer').length)EVC.push({id:'pointer',label:'Pointer',c:'user',k:'items'});
if(evOf('call').length)EVC.push({id:'call',label:'Call',c:'ink',k:'items'});
if(EVC.length)CH.push({id:'events',label:'Events',k:'group',h:20},...EVC);
gut.innerHTML='<div class="tag rul" style="height:26px"></div>'+CH.map(c=>c.k==='group'?'<div class="tag grp">'+esc(c.label)+'</div>':
 '<div class="tag c-'+c.c+'"><i></i><span>'+esc(c.label)+'</span></div>').join('');
inn.innerHTML='<div class="ruler" id="ruler"></div><div class="grid" id="grid"></div>'+CH.map(c=>'<div class="ch k-'+c.k+'">'+(c.draw?'<canvas></canvas>':'')+'</div>').join('')+
 '<div class="selr" id="selr"></div><div class="hvl" id="hvl"></div><div class="ph" id="ph"><b id="pht"></b></div><b class="hvt" id="hvt"></b>';
const CHI={};[...gut.querySelectorAll('.tag')].slice(1).forEach((tg,i)=>{CH[i].tag=tg});
[...inn.querySelectorAll('.ch')].forEach((el,i)=>{CH[i].el=el;CH[i].cv=el.querySelector('canvas');CHI[CH[i].id]=CH[i]});
// the items of every channel, in time; each knows its hover text (tip) and its one-line form (line)
const IT=[];
function add(ch,o){if(!CHI[ch])return;o.ch=ch;o.i=IT.length;IT.push(o)}
const tipTurn=u=>'<div class="tt"><span class="'+(u.side==='user'?'u':'a')+'">'+NAME[u.side]+'</span> '+span(u.start,u.end)+'</div><div class="tx">'+esc(u.text)+'</div>';
const tipTool=x=>{const h=heldOf(x),st=x.status||'done';return '<div class="tt f-'+fam(st)+'"><code>'+esc(x.name)+'</code> '+span(x.t,end(x))+'</div>'+
 '<div class="kv"><span class="m">'+(x.side==='user'?'User tool':'Agent tool')+'</span> &middot; <span class="f-'+fam(st)+'">'+esc(word(st))+'</span>'+
 (x.vision?' &middot; <span class="pu">Vision request</span>':'')+'</div>'+(x.args?'<div class="ar">'+esc(x.args)+'</div>':'')+
 (h?'<div class="kv"><span class="w">Held</span> '+span(h[0],h[1])+'</div>':'')};
const tipEv=x=>'<div class="tt"><span class="'+(kindOf(x)==='sound'?'s':'p')+'">'+esc(x.label)+'</span> '+span(x.t,x.t_end)+'</div>'+(x.detail?'<div class="tx">'+esc(x.detail)+'</div>':'');
const tipSeg=x=>'<div class="tt"><span class="l">'+esc(x.label)+'</span> '+span(x.t,end(x))+'</div>'+(x.detail?'<div class="ar">'+esc(x.detail)+'</div>':'');
const one=s=>String(s||'').replace(/\s+/g,' ');
const tline=x=>'<b>'+(x.side==='user'?'User tool':'Agent tool')+'</b> <code>'+esc(x.name)+'</code> '+span(x.t,end(x))+' '+esc(word(x.status||'done'))+' '+esc(one(x.args));
const eline=x=>'<b>'+esc(x.label)+'</b> '+span(x.t,x.t_end)+' '+esc(one(x.detail));
for(const u of turns)add(u.side,{t:u.start,e:u.end,cls:'turn '+u.side,tip:tipTurn(u),line:'<b>'+NAME[u.side]+'</b> '+span(u.start,u.end)+' '+esc(one(u.text))});
for(const x of tools){const f=fam(x.status),vis=x.vision&&f==='ok';
 add(x.side==='user'?'utool':'atool',{t:x.t,e:end(x),cls:'tool f-'+f+(vis?' vis':''),lc:'f-'+f+(vis?' vis':''),label:x.name,fit:1,held:heldOf(x),tip:tipTool(x),line:tline(x)})}
for(const x of evOf('popup'))add('popup',{t:x.t,e:end(x),cls:'ev popup',lc:'popup',label:x.label,tip:tipEv(x),line:eline(x)});
const apps=[...new Set(front.map(x=>x.label))];
for(const s of front)add('front',{t:s.t,e:end(s),cls:'seg s'+(apps.indexOf(s.label)%3),label:s.label,sub:s.detail,tip:tipSeg(s),
 line:'<b>In front</b> '+esc(s.label)+' '+span(s.t,end(s))+' '+esc(s.detail||'')});
for(const x of evOf('pointer'))add('pointer',{t:x.t,e:end(x),cls:'ev pointer',lc:'pointer',label:x.label,fit:1,tip:tipEv(x),line:eline(x)});
for(const x of evOf('sound'))add('added',{t:x.t,e:end(x),cls:'ev sound',lc:'sound',label:x.label,fit:1,tip:tipEv(x),line:eline(x)});
for(const x of evOf('call'))add('call',{t:x.t,e:end(x),cls:'ev call',lc:'call',label:x.label,fit:1,tip:tipEv(x),line:eline(x)});
// the colour key: only what this call has
(()=>{const fs=new Set(tools.map(x=>fam(x.status))),off=tools.filter(x=>fam(x.status)==='off'),k=[];
 if(fs.has('ok'))k.push(['f-ok','Done']);if(fs.has('bad'))k.push(['f-bad','Failed']);if(fs.has('hold'))k.push(['f-hold','Running']);
 if(tools.some(heldOf))k.push(['held','Held']);if(off.length)k.push(['f-off',off.every(x=>/cancel/.test(x.status))?'Cancelled':'Other']);
 if(tools.some(x=>x.vision))k.push(['vis','Vision request']);
 if(HAS_ADDED)k.push(['snd','Added audio']);
 $('lg').innerHTML=(tools.length||HAS_ADDED)?k.map(([c,w])=>'<span class="'+c+'"><i></i>'+w+'</span>').join(''):''})();
// ------------------------------------------------------------------ packing: calls close in time go into rows of their own lane
const PAD=12,RH=18,RG=3,CP=5,GAP=8,LG=5,LMAX=170,INMIN=46;
const MC=document.createElement('canvas').getContext('2d');
MC.font='11.5px '+(getComputedStyle(document.documentElement).getPropertyValue('--mono').trim()||'monospace');
for(const o of IT)if(o.label)o.lw=Math.ceil(MC.measureText(o.label).width)+(o.sub?Math.ceil(MC.measureText(o.sub).width)+8:0);
// an item's bar and its label at s px a second in a track Wt wide: the label goes inside the bar when it fits (or, for a
// long span, cut short inside it), else to its right, else (at the end of the track) to its left
function geom(o,s,Wt){const x0=PAD+o.t*s,pt=o.e-o.t<=.05,w=pt?4:Math.max(3,(o.e-o.t)*s);let pl='none',lx=0,lw=0;
 if(o.label){lw=Math.min(LMAX,o.lw||0);
  if(!pt&&w>=(o.fit?lw+12:INMIN))pl='in';else if(x0+w+LG+lw<=Wt-4)pl='right',lx=x0+w+LG;else pl='left',lx=x0-LG-lw}
 return {x0,w,pt,pl,lx,lw,a:pl==='left'?lx:x0,b:pl==='right'?lx+lw:x0+w}}
let packW=0;
// a row is free for an item once the row's last footprint has ended: bars may touch (they are trimmed apart later),
// a label keeps GAP pixels clear on its side
function pack(){const s=(packW-2*PAD)/(D||1);
 for(const c of CH){if(c.k!=='items'&&c.k!=='speech')continue;const cap=c.k==='speech'?2:4,ends=[];
  const its=IT.filter(o=>o.ch===c.id).sort((a,b)=>a.t-b.t);
  for(const o of its){const g=geom(o,s,packW),free=e=>e.b+((e.lab||g.pl==='left')?GAP:0)<=g.a+.01;
   let r=ends.findIndex(free);
   if(r<0){if(ends.length<cap){r=ends.length;ends.push({b:-1e9,lab:false})}else{const m=Math.min(...ends.map(e=>e.b));r=ends.findIndex(e=>e.b===m)}}
   o.row=r;if(g.b>=ends[r].b)ends[r]={b:g.b,lab:g.pl==='right'}}
  c.rows=Math.max(1,ends.length);c.h=c.k==='speech'?44:Math.max(28,2*CP+c.rows*RH+(c.rows-1)*RG);
  // a turn that overlaps no other keeps the channel's full height; only overlapping turns share it in rows
  if(c.k==='speech')for(const o of its)o.full=c.rows===1||!its.some(x=>x!==o&&x.t<o.e&&o.t<x.e)}
 for(const c of CH){c.el.style.height=c.h+'px';c.tag.style.height=c.h+'px'}}
// ------------------------------------------------------------------ layout (on zoom and resize) and drawing (on scroll)
let zoom=1,W=1,sel=null,selItem=null,loopOn=false;
const X=t=>PAD+(W-2*PAD)*(t/(D||1)), T=x=>Math.max(0,Math.min(D,(x-PAD)/Math.max(1,W-2*PAD)*D));
const STEPS=[[1,.2],[2,.5],[5,1],[10,2],[15,5],[30,5],[60,10],[120,30],[300,60],[600,120],[1200,300]];
function ruler(s){const st=STEPS.find(([m])=>m*s>=78)||[1800,600],maj=st[0],mi=st[1];let h='',g='';
 if(mi*s>=7)for(let k=1;k*mi<=D+1e-6;k+=1){if((k*mi/maj)%1<1e-6||(k*mi/maj)%1>1-1e-6)continue;h+='<i style="left:'+X(k*mi)+'px"></i>'}
 for(let k=0;k*maj<=D+1e-6;k+=1){const x=X(k*maj);if(x<W-30)h+='<b style="left:'+x+'px">'+fmt(k*maj)+'</b>';if(k)g+='<i style="left:'+x+'px"></i>'}
 $('ruler').innerHTML=h;$('grid').innerHTML=g}
function layout(){
 const vw=scr.clientWidth||800;if(vw!==packW){packW=vw;pack()}
 W=Math.max(vw,Math.round(vw*zoom));inn.style.width=W+'px';const s=(W-2*PAD)/(D||1);ruler(s);
 for(const c of CH)c.el.querySelectorAll('.it,.lab').forEach(n=>n.remove());
 for(const c of CH){if(c.k!=='items'&&c.k!=='speech')continue;
  const its=IT.filter(o=>o.ch===c.id),rows={};
  for(const o of its){o.g=geom(o,s,W);(rows[o.row]=rows[o.row]||[]).push(o)}
  // in each row a label stops short of the next item, and an item whose label has no room keeps only its hover text
  for(const r in rows){const list=rows[r].sort((a,b)=>a.g.a-b.g.a);
   for(let k=0;k<list.length;k+=1){const g=list[k].g,nx=list[k+1]&&list[k+1].g,pv=list[k-1]&&list[k-1].g;
    if(g.pl==='right'&&nx)g.lw=Math.min(g.lw,nx.a-GAP-g.lx);
    if(g.pl!=='right'&&nx&&nx.a===nx.x0&&nx.x0-(g.x0+g.w)<2){g.w=Math.max(3,nx.x0-2-g.x0);g.b=g.x0+g.w}  // touching bars, 2 px apart
    if(g.pl==='left'&&pv){const room=g.x0-LG-(pv.b+GAP);if(room<g.lw){g.lw=Math.max(0,room);g.lx=g.x0-LG-g.lw}}
    if((g.pl==='right'||g.pl==='left')&&g.lw<26)g.pl='none';
    if(g.pl==='right')g.b=g.lx+g.lw}}
  const rh=c.k==='speech'?(c.h-8-(c.rows-1)*RG)/c.rows:RH,y0=c.k==='speech'?4:CP;
  for(const o of its){const g=o.g,d=document.createElement('div'),full=c.k==='speech'&&o.full,y=full?4:y0+o.row*(rh+RG),hh=full?c.h-8:rh;
   d.className='it '+o.cls+(g.pt?' pt':'');d.dataset.i=o.i;o.el=d;o.inl=null;
   d.style.cssText='left:'+g.x0+'px;width:'+g.w+'px;top:'+y+'px;height:'+hh+'px';
   if(g.pl==='in'){d.classList.add('in');d.innerHTML='<span>'+esc(o.label)+(o.sub?'<em>'+esc(o.sub)+'</em>':'')+'</span>';o.inl=[g.x0,g.w]}
   if(o.held){const hx=X(o.held[0])-g.x0,hw=X(o.held[1])-X(o.held[0]);
    if(hw>2){const hd=document.createElement('i');hd.className='held';hd.style.left=Math.max(0,hx)+'px';hd.style.width=Math.min(hw,g.w-Math.max(0,hx))+'px';d.appendChild(hd)}}
   c.el.appendChild(d);
   if(g.pl==='right'||g.pl==='left'){const l=document.createElement('div');l.className='lab '+(o.lc||'');l.dataset.i=o.i;
    l.style.cssText='left:'+g.lx+'px;width:'+g.lw+'px;top:'+y+'px;height:'+rh+'px;line-height:'+rh+'px'+(g.pl==='left'?';text-align:right':'');
    l.textContent=o.label;c.el.appendChild(l)}
   if(selItem===o.i)d.classList.add('sel')}}
 liveKey='';place();drawCanvases();
}
let raf=0;function sched(){if(!raf)raf=requestAnimationFrame(()=>{raf=0;drawCanvases()})}
// a label inside a long bar stays in view while the timeline is scrolled
function stick(sl){for(const o of IT){if(!o.inl||!o.el)continue;const [x0,w]=o.inl;o.el.style.paddingLeft=Math.max(0,Math.min(w-48,sl-x0))+'px'}}
function drawCanvases(){const sl=scr.scrollLeft,vw=scr.clientWidth,dpr=window.devicePixelRatio||1;stick(sl);
 for(const c of CH){if(!c.cv)continue;const cv=c.cv,h=c.el.clientHeight;cv.style.left=sl+'px';cv.style.width=vw+'px';cv.style.height=h+'px';
  const pw=Math.round(vw*dpr),ph=Math.round(h*dpr);if(cv.width!==pw||cv.height!==ph){cv.width=pw;cv.height=ph}
  const g=cv.getContext('2d');g.setTransform(dpr,0,0,dpr,0,0);g.clearRect(0,0,vw,h);g.translate(-sl,0);c.draw(g,sl,sl+vw,h)}}
function pic(g,i,x,y,w,h,tw){const im=IM[i];if(im&&im.complete&&im.naturalWidth){const sw=im.naturalWidth*Math.min(1,w/tw);g.drawImage(im,0,0,sw,im.naturalHeight,x,y,w,h)}
 else{g.fillStyle='#2D2B55';g.fillRect(x,y,w,h)}}
function drawFilm(g,a,b,h){const th=h-8,tw=th*AR,y=4,stp=(W-2*PAD)*TH.every_s/(D||1);
 if(stp>=tw+2){for(let i=0;i<TH.n;i++){const x=X(i*TH.every_s);if(x+tw<a||x>b)continue;pic(g,i,x,y,Math.min(tw,W-PAD-x),th,tw)}}
 else{const k0=Math.max(0,Math.floor((a-PAD)/(tw+2))),k1=Math.ceil((b-PAD)/(tw+2));
  for(let k=k0;k<=k1;k+=1){const x=PAD+k*(tw+2);if(x>=W-PAD)break;const w=Math.min(tw,W-PAD-x);pic(g,thumbAt(T(x+w/2)),x,y,w,th,tw)}}}
function drawFrames(g,a,b,h){g.fillStyle='rgba(165,153,233,.7)';for(const f of frames){const x=X(f);if(x<a-2||x>b+2)continue;g.fillRect(x-.6,6,1.2,h-12)}
 g.fillStyle='#B362FF';for(const x of tools){if(!x.vision)continue;const px=X(x.t);if(px<a-3||px>b+3)continue;g.fillRect(px-1.5,2,3,h-4)}}
function envDraw(side){return (g,a,b,h)=>{if(!ENV)return;const arr=ENV[side]||[],hz=ENV.hz,mid=h/2;
 g.fillStyle=side==='user'?'rgba(250,208,0,.55)':side==='added'?'rgba(232,121,249,.55)':'rgba(158,255,255,.45)';
 for(let x=Math.floor(a);x<b;x+=2){const i0=Math.floor(T(x)*hz),i1=Math.ceil(T(x+2)*hz);let m=0;for(let i=i0;i<=i1&&i<arr.length;i+=1)if(arr[i]>m)m=arr[i];
  if(!m)continue;const hh=Math.max(.5,(h-10)*m/200);g.fillRect(x,mid-hh,1.5,2*hh)}}}
// the playhead and the hover time carry their time on the ruler, kept inside the track at its ends
function pill(el,x){el.style.left=x+'px';el.style.transform=x<34?'translateX(-1px)':(x>W-34?'translateX(calc(-100% + 1px))':'translateX(-50%)')}
function place(){const s=$('selr');if(sel){s.style.display='block';s.style.left=X(sel.a)+'px';s.style.width=Math.max(1,X(sel.b)-X(sel.a))+'px'}else s.style.display='none';
 head(cur())}
function head(t){const x=X(t);$('ph').style.left=x+'px';const b=$('pht');b.textContent=fmt1(t);b.style.transform=x<34?'translateX(-1px)':(x>W-34?'translateX(calc(-100% + 1px))':'translateX(-50%)')}
function setZoom(z,t,off){z=Math.max(1,Math.min(32,z));const vw=scr.clientWidth;if(t==null){t=T(scr.scrollLeft+vw/2);off=vw/2}
 zoom=z;layout();scr.scrollLeft=Math.max(0,X(t)-off);$('zl').innerHTML=(zoom<10?(Math.round(zoom*10)/10):Math.round(zoom))+'&times;';drawCanvases()}
$('zi').onclick=()=>setZoom(zoom*2);$('zo').onclick=()=>setZoom(zoom/2);$('zf').onclick=()=>setZoom(1);
scr.addEventListener('wheel',e=>{if(!(e.ctrlKey||e.metaKey))return;e.preventDefault();const r=scr.getBoundingClientRect(),off=e.clientX-r.left;
 setZoom(zoom*(e.deltaY<0?1.25:.8),T(scr.scrollLeft+off),off)},{passive:false});
scr.addEventListener('scroll',sched);window.addEventListener('resize',()=>layout());
// ------------------------------------------------------------------ hover, click, drag
const tAt=e=>{const r=inn.getBoundingClientRect();return T(e.clientX-r.left)};
const chAtY=y=>CH.find(c=>{const r=c.el.getBoundingClientRect();return y>=r.top&&y<r.bottom})||null;
function at(c,t){const out=[];if(!c||c.k==='group')return '';
 if(c.id==='user'||c.id==='agent'){const u=turns.find(x=>x.side===c.id&&x.start<=t&&t<=x.end);out.push(u?tipTurn(u):'<span class="m">'+NAME[c.id]+' is not speaking</span>')}
 else if(c.id==='utool'||c.id==='atool'){const side=c.id==='utool'?'user':'agent',tol=Math.max(.6,D/180);
  const near=tools.filter(x=>x.side===side&&x.t-tol<=t&&t<=end(x)+tol).slice(0,4);
  out.push(near.length?near.map(tipTool).join('<hr>'):'<span class="m">No '+side+' tool call here</span>')}
 else if(c.id==='frames'){let last=null;for(const f of frames){if(f<=t+.05)last=f;else break}
  out.push(last!=null?'Frame sent at '+fmt1(last)+' <span class="m">('+Math.max(0,t-last).toFixed(1)+' s before)</span>':'<span class="m">No frame sent yet</span>')}
 if(c.id==='front'||c.id==='screen'){const s=front.find(x=>x.t<=t&&t<end(x));if(s)out.push(tipSeg(s))}
 for(const k of ['popup','pointer','sound','call'])if(c.id===k||c.id==='screen'||(k==='sound'&&c.id==='added')){const tol=Math.max(.6,D/180);
  for(const x of evOf(k))if(x.t-tol<=t&&t<=Math.max(end(x),x.t+tol))out.push(tipEv(x))}
 if(!out.length&&['popup','pointer','added','call','front'].includes(c.id))out.push('<span class="m">Nothing here</span>');
 return out.join('<hr>')}
let tipKey='';
function hover(e,t){const hv=$('hvl'),x=X(t);hv.style.display='block';hv.style.left=x+'px';const ht=$('hvt');ht.style.display='block';ht.textContent=fmt1(t);pill(ht,x);
 const c=chAtY(e.clientY),itEl=(!drag&&e.target.closest)?e.target.closest('[data-i]'):null;
 const key=(Math.round(t*10))+'|'+(c?c.id:'')+'|'+(itEl?itEl.dataset.i:'');
 if(key!==tipKey){tipKey=key;
  const o=itEl?IT[+itEl.dataset.i]:null,same=o?IT.filter(x=>x.ch===o.ch&&x!==o&&Math.abs(x.t-o.t)<.05):[];
  const body=o?[o,...same].map(x=>x.tip).join('<hr>'):at(c,t);
  tip.innerHTML='<div class="h"><span>'+(c&&c.k!=='group'?esc(c.label):'')+'</span><span>'+fmt1(t)+'</span></div>'+(TH?'<img src="'+thumbSrc(thumbAt(t))+'" alt="">':'')+body}
 tip.style.display='block';const tw=tip.offsetWidth,th=tip.offsetHeight;let px=e.clientX+16,py=e.clientY+16;
 if(px+tw>innerWidth-8)px=e.clientX-tw-16;if(py+th>innerHeight-8)py=e.clientY-th-16;tip.style.left=Math.max(8,px)+'px';tip.style.top=Math.max(8,py)+'px'}
let drag=null;
inn.addEventListener('pointerdown',e=>{if(e.button!==0)return;const it=e.target.closest('[data-i]');
 drag={scrub:!!e.target.closest('.ruler'),x0:e.clientX,t0:tAt(e),moved:false,item:it?+it.dataset.i:null};
 try{inn.setPointerCapture(e.pointerId)}catch(_){}if(drag.scrub)seek(drag.t0)});
inn.addEventListener('pointermove',e=>{const t=tAt(e);
 if(drag){if(Math.abs(e.clientX-drag.x0)>4)drag.moved=true;
  if(drag.scrub)seek(t);else if(drag.moved){sel={a:Math.min(drag.t0,t),b:Math.max(drag.t0,t)};selItem=null;markSel();place()}}
 hover(e,t)});
inn.addEventListener('pointerup',e=>{if(!drag)return;const d=drag;drag=null;
 if(!d.scrub){if(d.moved){if(sel&&sel.b-sel.a<.15)sel=null;if(sel)seek(sel.a);setHash()}else if(d.item!=null)pick(d.item);else seek(tAt(e))}
 info();place()});
inn.addEventListener('pointerleave',()=>{if(drag)return;tip.style.display='none';$('hvl').style.display='none';$('hvt').style.display='none';tipKey=''});
function markSel(){for(const o of IT)if(o.el)o.el.classList.toggle('sel',o.i===selItem)}
function pick(i){const o=IT[i];selItem=i;sel=(o.e-o.t>=.3)?{a:o.t,b:o.e}:null;markSel();seek(o.t);setHash();info();place()}
function clearSel(){sel=null;selItem=null;loopOn=false;markSel();setHash();info();place()}
function setHash(){try{history.replaceState(null,'',location.pathname+location.search+(sel?'#t='+sel.a.toFixed(1)+'-'+sel.b.toFixed(1):''))}catch(_){}}
function info(){let h='';
 if(selItem!=null)h+='<span class="pk">'+IT[selItem].line+'</span>';
 if(sel){const a=sel.a,b=sel.b,n=(arr,f)=>arr.filter(f).length,ov=x=>end(x)>=a&&x.t<=b;
  const ut=n(turns,x=>x.side==='user'&&x.end>a&&x.start<b),at_=n(turns,x=>x.side==='agent'&&x.end>a&&x.start<b);
  const uc=n(tools,x=>x.side==='user'&&ov(x)),ac=n(tools,x=>x.side==='agent'&&ov(x)),fr=n(frames,f=>f>=a&&f<=b);
  if(selItem==null)h+='<span><b>'+fmt1(a)+' to '+fmt1(b)+'</b> '+(b-a).toFixed(1)+' s</span><span>User: '+plural(ut,'turn')+', '+plural(uc,'tool call')+
   ' &middot; Agent: '+plural(at_,'turn')+', '+plural(ac,'tool call')+(frames.length?' &middot; '+plural(fr,'frame')+' sent':'')+'</span>';
  h+='<span class="sp"><button id="sp">Play span</button><button id="slp" class="'+(loopOn?'on':'')+'">Loop</button><button id="sz">Zoom to span</button><button id="sc">Clear</button></span>'}
 else if(selItem!=null)h+='<span class="sp"><button id="sc">Clear</button></span>';
 else h+='<span class="hint">Click: jump &middot; Drag: select a span &middot; Ctrl and wheel: zoom &middot; Hover: the details and the screen at that moment</span>';
 tlbar.innerHTML=h;
 const B=id=>tlbar.querySelector('#'+id);
 if(B('sp'))B('sp').onclick=()=>{loopOn=true;seek(sel.a);if(v.paused)toggle();info()};
 if(B('slp'))B('slp').onclick=()=>{loopOn=!loopOn;info()};
 if(B('sz'))B('sz').onclick=()=>{const z=Math.max(1,(D||1)/Math.max(.5,sel.b-sel.a)*.85);setZoom(z,sel.a,scr.clientWidth*.07)};
 if(B('sc'))B('sc').onclick=clearSel}
// ------------------------------------------------------------------ what is live at the playhead
let liveKey='';
const liveAt=(o,t)=>t>=o.t&&t<=Math.max(o.e,o.t+(o.e-o.t<=.05?1.2:0));
function live(t){const on=new Set();let k='';
 for(const o of IT){if(liveAt(o,t)){on.add(o.ch);k+=o.i+','}}
 let last=-1e9;for(const f of frames){if(f<=t)last=f;else break}if(t-last<.35)on.add('frames');if(TH)on.add('screen');
 k+='|'+[...on].join(',');if(k===liveKey)return;liveKey=k;
 for(const o of IT){if(!o.el)continue;const l=liveAt(o,t);if(o.el.classList.contains('live')!==l)o.el.classList.toggle('live',l)}
 for(const c of CH)if(c.tag)c.tag.classList.toggle('on',on.has(c.id))}
function follow(t){if(zoom<=1||v.paused)return;const x=X(t),sl=scr.scrollLeft,vw=scr.clientWidth;if(x<sl||x>sl+vw-24)scr.scrollLeft=x-vw*.1}
// ------------------------------------------------------------------ transcript
const items=[...turns.map(x=>({k:'say',t:x.start,e:x.end,side:x.side,x})),...tools.map(x=>({k:'tool',t:x.t,e:end(x),side:x.side,x})),
 ...events.flatMap(x=>kindOf(x)==='sound'&&end(x)>x.t?[{k:'ev',t:x.t,e:end(x),x,ph:'start'},{k:'ev',t:end(x),e:end(x),x,ph:'end'}]
  :[{k:'ev',t:x.t,e:end(x),x}])].sort((a,b)=>a.t-b.t);
const tr=$('tr');tr.innerHTML=items.map((it,i)=>{
 if(it.k==='ev'){const x=it.x,snd=kindOf(x)==='sound',txt=kindOf(x)==='pointer'&&x.detail?esc(x.detail):
   snd&&it.ph==='end'?'&#9632; '+esc(x.label)+' ends':(snd?'&#9654; ':'')+esc(x.label)+(snd&&it.ph==='start'?' starts':'')+(x.detail?': '+esc(x.detail):'');
  return '<div class="row ev'+(snd?' snd':'')+'"><div class="evline" data-j="'+i+'"><span class="ts">'+fmt(it.t)+'</span>'+txt+'</div></div>'}
 if(it.k==='tool'){const st=it.x.status||'done';return '<div class="row '+it.side+'"><div class="tcall f-'+fam(st)+'" data-j="'+i+'"><span class="ts">'+fmt(it.t)+'</span><code>'+
  esc(it.x.name)+'</code> '+esc(it.x.args||'')+' &middot; <span class="st">'+esc(word(st))+'</span></div></div>'}
 return '<div class="row '+it.side+'"><div class="say" data-j="'+i+'"><span class="ts">'+fmt(it.t)+'</span><span class="nm">'+NAME[it.side]+'</span><span class="tx">'+esc(it.x.text)+'</span></div></div>'}).join('');
tr.addEventListener('click',e=>{const d=e.target.closest('[data-j]');if(d)seek(items[+d.dataset.j].t)});
const nodes=[...tr.querySelectorAll('[data-j]')];let lastNow=-1;
function mark(t){let now=-1;for(let i=0;i<items.length;i+=1){const it=items[i];if(it.k==='say'&&it.t<=t&&t<=it.e+.3)now=i;if(it.t>t)break}
 if(now===lastNow)return;lastNow=now;nodes.forEach(n=>n.classList.toggle('now',+n.dataset.j===now));
 if(now>=0&&$('fol').checked&&(!v.paused||pend!=null)){const n=nodes.find(n=>+n.dataset.j===now);if(n)tr.scrollTop=n.offsetTop-tr.offsetTop-tr.clientHeight/3}}
// ------------------------------------------------------------------ the clock
function tick(){const t=cur();$('clk').textContent=fmt(t)+' / '+fmt(D||v.duration);$('barf').style.width=(100*t/(D||v.duration||1))+'%';
 if(sel&&loopOn&&!v.paused&&t>=sel.b){seek(sel.a);return}
 caption('user',t);caption('agent',t);toolrow('user',t);toolrow('agent',t);mark(t);head(t);live(t);follow(t)}
function loop(){tick();if(!v.paused)requestAnimationFrame(loop)}
v.addEventListener('seeked',()=>tick());v.addEventListener('loadedmetadata',()=>{if(pend!=null){v.currentTime=pend;pend=null}tick()});
layout();info();
document.addEventListener('click',e=>{const b=e.target.closest('.note .more');if(!b)return;const n=b.parentNode,o=n.classList.toggle('open');
 b.textContent=o?'Show less':'Show all';b.setAttribute('aria-expanded',String(o))});
(()=>{const a=$('back');if(!a||!a.dataset.alt||location.protocol==='file:')return;  // a page reached through a link elsewhere
 const alts=a.dataset.alt.split(' ').filter(Boolean),ok=u=>fetch(u,{method:'HEAD'}).then(r=>r.ok).catch(()=>false);
 ok(a.getAttribute('href')).then(async y=>{if(y)return;for(const u of alts)if(await ok(u)){a.setAttribute('href',u);return}})})();
const hm=location.hash.match(/t=(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?/);  // a link to a moment (#t=64) or a span (#t=41-58)
if(hm){const a=+hm[1],b=hm[2]!=null?+hm[2]:null;if(b!=null&&b>a)sel={a,b};seek(a);info();place();
 try{history.scrollRestoration='manual'}catch(_){}const go=()=>$('video').scrollIntoView();go();window.addEventListener('load',go)}
tick();
})();
"""
