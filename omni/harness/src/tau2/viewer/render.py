# the universal call viewer's page: one template for every world, world extras as marked branches
"""One call's page from the viewer's call record (``tau2.viewer``), the same page for every world.

The core is the harness's run viewer (``tau2.demo.viewer.render_viewer``: tiles, scenario, the video with captions and
each side's tools, the results beside it, the audio-visual timeline, the transcript, the prompts). Around it, the parts
every world's page must have (the project's standing rules):

 banner VOID calls: a banner, and the call is left out of every rate
 headline the three yes or no of this call: all stages, all cues, both; unreached items as a cross with
 "not reached:..."
 video the smooth replay; while it renders, the "rendering" card and the agent's frames in a labelled second
 player; extra players a world adds
 evaluation side by side, per check: what was checked, the model's output beside the ground truth, the verdict, the
 stage's own scope
 tools every tool call with its receipt
 settings the settings used, the voice and the silence notes and nudges (tiles), the cost

World extras are the marked ``if world ==...`` branches in ``extras_html``; nothing else on the page depends on the
world. The page names no machine path: media sit beside it, every link is relative.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Optional

from tau2.demo.core import clean, visible_dashes
from tau2.demo.viewer import SCHEMA as VIEWER_SCHEMA, read_thumbs, render_viewer
from tau2.viewer.common import NA, NO, YES, fmt_t, headline, money, nd, rel_source, scrub, silence_tile, tile, voice_tile

GENERATOR = "tau2.viewer 1"
MACHINE_PATH = re.compile(r"(/mnt/|/media/|/srv/|/data[a-z0-9]*/|/home/(?!user/)[^/\s\"'<>]+/|/Users/[^/\s\"'<>]+/|file://)")  # any machine # this machine; a path inside a world's VM (/tmp, /home/user) is data


def esc(x: Any) -> str:
    return html.escape("" if x is None else str(x))


# ------------------------------------------------------------------ the run description for the core viewer
def _result(c: dict) -> Optional[dict]:
    v = c["verdict"]
    if c.get("extra", {}).get("harness_failure"):
        return {"pass": None, "valid": False, "note": c["note"]}
    if v is None:
        return None
    return {"pass": v == YES, "reached": not c["not_reached"], "applicable": v != NA,
            "note": ("Not reached: " if c["not_reached"] and not c["note"].lower().startswith("not reached") else "") + c["note"]}


def tiles(rec: dict, placed: dict, hl: dict) -> list[dict]:
    m = placed
    out = [tile("World", rec["world_label"]), tile("Scenario", rec["scenario"]), tile("Call", rec["call"]),
           tile("Agent model", rec.get("agent_model"), "agent"), tile("User model", rec.get("user_model"), "user"),
           tile("Settings", rec.get("settings_label"))] + ([tile("Level", rec["level"])] if rec.get("level") else []) + [
           tile("Duration", "%d:%02d" % divmod(int(rec["duration_s"] or 0), 60), title="%.1f s" % (rec["duration_s"] or 0)),
           tile("End", (rec.get("end") or {}).get("words") or "not recorded", title="end reason: %s" % (rec.get("end") or {}).get("reason")),
           tile("Cost", money(rec.get("cost_usd")), title=rec.get("cost_note") or None),
           tile("Video", m.get("label") or m.get("kind"), title=nd(m.get("source") or "")),
           voice_tile(Path(rec.get("voice_record_dir") or rec["record_dir"])),
           silence_tile(Path(rec.get("voice_record_dir") or rec["record_dir"]))]
    if rec.get("void"):
        out.insert(3, tile("Reach rule", "VOID, left out of the rates", title="; ".join(rec.get("void_reasons") or [])))
    out += rec.get("tiles_extra") or []
    for t in out:
        t["value"] = nd(scrub(t.get("value")))
        if t.get("title"):
            t["title"] = nd(scrub(t["title"]))
    return out


def run_description(rec: dict, placed: dict, out_dir: Path) -> dict:
    hl = headline(rec["checks"], rec.get("void"))
    stages = [dict(id=c["id"], name=c["name"], after=c.get("scope") or "", check=c["what"] or c["name"], by="", result=_result(c))
              for c in rec["checks"] if c["kind"] == "stage"]
    rubrics = [dict(id=c["id"], name=c["name"], reached="not reached" if c["not_reached"] else "", check=c["what"] or c["name"], by="",
                    result=_result(c)) for c in rec["checks"] if c["kind"] != "stage"]
    sc = rec.get("scenario_text")
    texts = [dict(name=t["name"], source=scrub(t.get("source") or ""), text=scrub(t.get("text") or "")[:60000]) for t in rec.get("texts") or []]
    events = list(rec.get("events") or [])
    have = {(e.get("label"), round(float(e.get("t") or 0), 1)) for e in events}
    for e in silence_events(Path(rec.get("voice_record_dir") or rec["record_dir"])):
        if (e["label"], round(e["t"], 1)) not in have:
            events.append(e)
    run = dict(
        schema=VIEWER_SCHEMA, title=rec["title"], links=list(rec.get("links") or []), tiles=tiles(rec, placed, hl),
        scenario=dict(name=sc["name"], source=scrub(sc.get("source") or ""), text=scrub(sc["text"]), mode=sc.get("mode")) if sc else None,
        texts=texts, evaluation_source=rec.get("evaluation_source"),
        video=dict(file=busted(out_dir, placed.get("video")), poster=busted(out_dir, placed.get("poster"))), thumbs=read_thumbs(out_dir) if placed.get("thumbs") else None,
        duration_s=float(rec["duration_s"] or 0), voices=rec.get("voices"),
        turns=[t for t in rec["turns"] if t.get("start") is not None],
        tools=[{k: v for k, v in t.items() if k != "receipt"} for t in rec["tools"] if t.get("t") is not None],
        frames=[f for f in rec.get("frames") or [] if f is not None], front=rec.get("front") or [],
        events=sorted([e for e in events if e.get("t") is not None], key=lambda e: e["t"]), stages=stages, rubrics=rubrics)
    if rec.get("back"):
        run["back"] = rec["back"]
    return clean(run)


def busted(out_dir: Path, name: Optional[str]) -> str:
    """A media name with a cache-buster (its modification time), so a re-rendered video is never shown stale."""
    if not name:
        return ""
    try:
        return "%s?v=%d" % (name, int((Path(out_dir) / name).stat().st_mtime))
    except OSError:
        return name


def silence_events(record_dir: Path) -> list[dict]:
    """The shared silence rule's notes and nudges (``tau2.user.silence``), on the timeline in every world."""
    try:
        from tau2.user.silence import read_record

        rows = (read_record(record_dir) or {}).get("events") or []
    except Exception:  # noqa: BLE001
        rows = []
    return [dict(t=round(float(r["t"]), 3), t_end=None, kind="call",
                 label="Silence nudge" if r.get("kind") == "silence_nudge" else "Silence note", detail=nd(r.get("text") or ""))
            for r in rows if r.get("t") is not None]


# ------------------------------------------------------------------ the universal sections
def banner_html(rec: dict) -> str:
    if not rec.get("void"):
        return ""
    why = "; ".join(rec.get("void_reasons") or []) or "our side ended or broke this call"
    return ('<div class="uv-void" role="alert"><b>VOID: left out of every rate.</b> Our side broke this call, so it counts '
            'neither as a yes nor as a no. Why: %s</div>' % esc(scrub(why)))


def headline_html(rec: dict) -> str:
    hl = headline(rec["checks"], rec.get("void"))

    def cell(name: str, ok: bool, detail: str) -> str:
        if rec.get("void"):
            return '<div class="uv-h void"><span class="k">%s</span><b>VOID</b><small>%s</small></div>' % (esc(name), esc(detail))
        return '<div class="uv-h %s"><span class="k">%s</span><b>%s</b><small>%s</small></div>' % (
            "ok" if ok else "no", esc(name), "✓ Yes" if ok else "✗ No", esc(detail))

    nr = [c for c in rec["checks"] if c["not_reached"]]
    nr_txt = "".join('<li><b>%s</b> ✗ not reached: %s</li>' % (esc(c["id"]), esc(re.sub(r"^not reached:\s*", "", c["note"], flags=re.I)[:240]))
                     for c in nr)
    na = hl["cues_na"]
    return ('<section class="uv-head" id="headline"><div class="lbl">Headline<small>this call\'s three yes or no; '
            'the run tables count the yeses</small></div><div class="uv-hs">%s%s%s</div>%s</section>' % (
                cell("All stages", hl["all_stages"], "%d of %d stages held" % (hl["stages_held"], hl["stages"])),
                cell("All cues", hl["all_cues"], "%d of %d cues handled%s" % (hl["cues_yes"], hl["cues"], ", %d n/a" % na if na else "")),
                cell("Both", hl["both"], "all stages and all cues"),
                '<ul class="uv-nr">%s</ul>' % nr_txt if nr_txt else ""))


def _mark(c: dict) -> str:
    if c.get("extra", {}).get("harness_failure"):
        return '<span class="uv-v na">harness failure, not scored</span>'
    v = c["verdict"]
    if v is None:
        return '<span class="uv-v ns">○ not scored</span>'
    if v == NA:
        return '<span class="uv-v na">n/a</span>'
    if c["not_reached"]:
        return '<span class="uv-v no">✗ not reached</span>'
    return '<span class="uv-v %s">%s</span>' % ("ok" if v == YES else "no", "✓ yes" if v == YES else "✗ no")


def evaluation_html(rec: dict) -> str:
    cards = []
    for c in rec["checks"]:
        blocks = []
        for e in c.get("evidence") or []:
            rows = []
            for r in e.get("rows") or []:
                same = r.get("same")
                sm = '<td class="s ok">✓</td>' if same is True else ('<td class="s no">✗</td>' if same is False else '<td class="s">·</td>')
                rows.append('<tr><td class="k">%s</td><td class="m">%s</td><td class="g">%s</td>%s</tr>' % (
                    esc(scrub(r.get("key"))), esc(scrub(r.get("model"))), esc(scrub(r.get("truth"))), sm))
            mom = "".join('<li><a href="#t=%s">%s</a> %s: %s</li>' % (esc(m.get("t")), esc(fmt_t(m.get("t"))), esc(m.get("who") or ""), esc(scrub(m.get("text"))))
                          for m in e.get("moments") or [] if m.get("t") is not None)
            if rows:
                blocks.append('<div class="uv-ev"><div class="uv-evt">%s</div><table class="uv-sbs"><thead><tr><th>What</th><th>%s</th>'
                              '<th>%s</th><th></th></tr></thead><tbody>%s</tbody></table>%s</div>' % (
                                  esc(scrub(e.get("title"))), esc(e.get("model_label")), esc(e.get("truth_label")), "".join(rows),
                                  '<ul class="uv-mom">%s</ul>' % mom if mom else ""))
        if not blocks:
            blocks.append('<div class="uv-ev"><table class="uv-sbs"><thead><tr><th>What</th><th>Model output</th><th>Ground truth</th>'
                          '<th></th></tr></thead><tbody><tr><td class="k">%s</td><td class="m">%s</td><td class="g">%s</td><td class="s">·</td>'
                          '</tr></tbody></table></div>' % (esc(c["id"]), esc(scrub(c["note"]) or "not recorded"), esc(c["what"] or c["name"])))
        cards.append('<article class="uv-card %s" id="ev-%s"><header><span class="id">%s</span><span class="nm">%s</span>%s</header>%s%s%s</article>' % (
            # pedestrianworld: uv-stage, not "stage": the core viewer's.stage (the video box, position
            # absolute, inset 0) laid every stage card over the top of the page, in every world
            "uv-stage" if c["kind"] == "stage" else "uv-cue", esc(c["id"]), esc(c["id"]), esc(c["name"]), _mark(c),
            '<p class="uv-scope">%s</p>' % esc(c["scope"]) if c.get("scope") else "",
            '<p class="uv-note">%s</p>' % esc(scrub(c["note"])) if c.get("note") else "", "".join(blocks)))
    src = rec.get("evaluation_source")
    return ('<section class="sec" id="evaluation"><div class="lbl">Evaluation, side by side<small>%s</small></div>'
            '<p class="uv-help">Each stage and cue: the model\'s output beside the ground truth, row by row. A stage is scored '
            'on its own change; an item the call never got to is a cross, "not reached".</p>%s</section>' % (
                esc(src or ""), "".join(cards) or '<p class="uv-help">This scenario defines no checks yet.</p>'))


def tools_html(rec: dict) -> str:
    rows = []
    for t in rec["tools"]:
        if t.get("t") is None:
            continue
        rows.append('<tr class="%s"><td><a href="#t=%s">%s</a></td><td>%s</td><td class="n">%s</td><td class="a">%s</td><td class="%s">%s</td><td class="r">%s</td></tr>' % (
            esc(t["side"]), esc(t["t"]), esc(fmt_t(t["t"])), "The user" if t["side"] == "user" else "The agent", esc(t.get("name")),
            esc(scrub(t.get("args"))), "ok" if t.get("status") == "done" else "bad", esc(t.get("status")), esc(scrub(t.get("receipt") or ""))))
    if not rows:
        return ""
    n_a = sum(1 for t in rec["tools"] if t["side"] == "agent")
    return ('<section class="sec" id="toolcalls"><div class="lbl">Tool calls and receipts<small>%d agent, %d user</small></div>'
            '<div class="uv-tw"><table class="uv-tools"><thead><tr><th>At</th><th>Who</th><th>Tool</th><th>Arguments</th><th>Status</th>'
            '<th>Receipt</th></tr></thead><tbody>%s</tbody></table></div></section>' % (n_a, len(rec["tools"]) - n_a, "".join(rows)))


def settings_html(rec: dict) -> str:
    rows = "".join('<tr><td>%s</td><td>%s</td></tr>' % (esc(nd(k)), esc(nd(scrub(v)))) for k, v in rec.get("settings") or []
                   if v not in (None, "", "%s s" % "", "%s fps" % ""))
    cost = '<tr><td>Cost</td><td>%s%s</td></tr>' % (esc(money(rec.get("cost_usd"))), " (%s)" % esc(nd(rec["cost_note"])) if rec.get("cost_note") else "")
    return ('<section class="sec" id="settings"><div class="lbl">Settings used<small>as recorded in this call</small></div>'
            '<table class="uv-set"><tbody>%s%s</tbody></table></section>' % (rows, cost))


def video_extras_html(rec: dict, placed: dict, out_dir: Path) -> str:
    """The second players: the agent's frames while the smooth render is not ready, and any extra a world adds."""
    out = []
    if placed.get("kind") == "rendering":
        eta = placed.get("eta_min")
        out.append('<div class="uv-card-r"><b>Smooth video rendering.</b> The main player plays the call\'s sound over a still card '
                   'until the smooth replay is ready%s; reload the page later.</div>' % (" (about %s min of rendering)" % esc(eta) if eta else ""))
        if placed.get("agent_frames"):
            out.append(_player("af", busted(out_dir, placed["agent_frames"]), "Agent frames (not the call video)",
                               "What the agent received: about one picture a second. A slideshow, not the smooth video; it follows the main player."))
    elif placed.get("kind") == "none":
        out.append('<div class="uv-card-r"><b>No video for this call yet.</b> The record has no replay render; the transcript, '
                   'tools and evaluation below are complete.</div>')
    for i, x in enumerate(placed.get("extra") or []):
        if rec.get("world") == "pedestrianworld":  # pedestrianworld: shown by its layout, not behind a button
            continue
        out.append(_player("x%d" % i, busted(out_dir, x["name"]), x["label"], x.get("note") or "It follows the main player."))
    if not out:
        return ""
    return '<section class="sec" id="players"><div class="lbl">More views</div>%s</section>' % "".join(out)


def _player(pid: str, name: str, label: str, note: str) -> str:
    return ('<div class="uv-pl"><button type="button" class="uv-pb" data-for="%s" aria-pressed="false">Show: %s</button>'
            '<p class="uv-help">%s</p><div class="uv-pw" id="w-%s" hidden><video id="p-%s" class="uv-sync" src="%s" muted playsinline '
            'preload="none"></video></div></div>' % (pid, esc(label), esc(note), pid, pid, esc(name)))


# ------------------------------------------------------------------ world extras: the marked branches
def extras_html(rec: dict, out_dir: Path, how: str) -> tuple[str, str, str]:
    """(a section after the video, a block inside the results panel, extra script) for the call's world."""
    from tau2.viewer.media import _put

    world, ex = rec["world"], rec.get("extras") or {}
    section, panel, script = "", "", ""
    if world == "homeworld":
        # the devices at the start and at the end of the call, and the put-back notes
        devs = ex.get("devices") or []
        if devs:
            rows = "".join('<tr class="%s"><td>%s</td><td>%s</td><td>%s</td></tr>' % ("chg" if d["changed"] else "", esc(d["device"]), esc(d["start"]), esc(d["end"]))
                           for d in devs)
            pb = "".join('<li><b>%s</b>: %s %s%s</li>' % (esc(p["stage"]), esc(p["devices"]), "put back" if p["back"] else "not put back",
                                                          (": " + esc(p["note"])) if p["note"] else "") for p in ex.get("put_back") or [])
            section = ('<section class="sec" id="devices"><div class="lbl">Devices<small>start and end of the call; changed rows marked</small></div>'
                       '<table class="uv-set"><thead><tr><th>Device</th><th>Start</th><th>End</th></tr></thead><tbody>%s</tbody></table>%s</section>'
                       % (rows, '<ul class="uv-help">%s</ul>' % pb if pb else ""))
    elif world == "computeruseworld":
        # the app on the VM: the last screens the agent saw, and the pop-ups it raised or not
        kf = ex.get("keyframes") or []
        imgs = []
        for i, p in enumerate(kf):
            nm = "screen_%d.jpg" % i
            _put(Path(p), out_dir / nm, how)
            imgs.append('<img src="%s" alt="A screen of the VM desktop the agent saw" loading="lazy">' % nm)
        pops = "".join('<li>%s (%s), shown at %s s: %s</li>' % (esc(p.get("popup")), esc(p.get("kind")), esc(p.get("shown_at")),
                                                               "raised with the user" if p.get("raised") else "not raised") for p in ex.get("popups") or [])
        if imgs or pops:
            section = ('<section class="sec" id="screens"><div class="lbl">The app on the VM<small>the last screens the agent got</small></div>'
                       '<div class="uv-shots">%s</div>%s</section>' % ("".join(imgs), '<ul class="uv-help">%s</ul>' % pops if pops else ""))
    elif world == "pedestrianworld":  # tau2.viewer.pedestrian lays the page out
        pass
    return section, panel, script


# ------------------------------------------------------------------ the page
def render(rec: dict, placed: dict, out_dir: Path, how: str = "copy") -> str:
    run = run_description(rec, placed, out_dir)
    page = render_viewer(run)
    for a, b in (("In front", (rec.get("lanes") or {}).get("front")),):
        if b:
            page = page.replace("'%s'" % a, "'%s'" % b).replace("<b>%s</b>" % a, "<b>%s</b>" % b)

    def cut(sid: str) -> None:
        nonlocal page
        i = page.find('<section class="sec" id="%s">' % sid)
        if i < 0:
            raise RuntimeError("the core viewer has no %s section" % sid)
        j = page.find("</section>", i) + len("</section>")
        page = page[:i] + page[j:]

    sec_eval = evaluation_html(clean(rec_checks(rec)))
    i = page.find('<section class="sec" id="stages">')
    if i < 0:
        raise RuntimeError("the core viewer has no stages section")
    cut("stages")
    cut("rubrics")
    page = page[:i] + sec_eval + tools_html(clean({"tools": rec["tools"]})) + settings_html(clean({"settings": [[k, v] for k, v in rec.get("settings") or []],
                                                                                              "cost_usd": rec.get("cost_usd"), "cost_note": rec.get("cost_note")})) + page[i:]
    at = page.find("</h1></div>")
    if at < 0:
        raise RuntimeError("the core viewer has no title")
    at += len("</h1></div>")
    page = page[:at] + banner_html(clean({"void": rec.get("void"), "void_reasons": rec.get("void_reasons")})) + page[at:]
    hd = page.find('<div class="texts scen"')  # the headline under the tiles, above the scenario
    hd = hd if hd >= 0 else page.find("</header>")
    page = page[:hd] + headline_html(clean(rec_checks(rec))) + page[hd:]
    world_sec, panel, script = extras_html(rec, out_dir, how)
    ve = page.find("</section>", page.find('<section class="sec" id="video">')) + len("</section>")
    page = page[:ve] + video_extras_html(rec, placed, out_dir) + clean_html(world_sec) + page[ve:]
    if panel:
        a = page.find("</aside>", page.find('<aside class="res"'))
        if a > 0:
            page = page[:a] + panel + page[a:]
    if rec["world"] == "pedestrianworld":  # pedestrianworld page (summary, task, videos, lanes, route)
        from tau2.viewer.pedestrian import layout

        page = layout(page, rec, placed, out_dir, how)
    page = page.replace("</style></head>", UV_CSS + "</style></head>", 1)
    page = page.replace("</title>", '</title><meta name="generator" content="%s">' % GENERATOR, 1)
    page = page.replace("</body></html>", SYNC_JS + script + "</body></html>", 1)
    problems = page_problems(page)
    if problems:
        raise ValueError("the page breaks a house rule: %s" % "; ".join(problems[:3]))
    return page


def rec_checks(rec: dict) -> dict:
    return {"checks": rec["checks"], "void": rec.get("void"), "evaluation_source": rec.get("evaluation_source")}


def clean_html(s: str) -> str:
    return s


def page_problems(page: str) -> list[str]:
    """House rules on the whole page: no em or en dash anywhere, no visible double hyphen (data included), no machine
 path, every link and media source relative."""
    out = []
    if "\u2014" in page or "\u2013" in page:
        out.append("an em or en dash")
    vis = visible_dashes(re.sub(r'<pre class="raw">.*?</pre>', " ", page, flags=re.S))
    if vis:
        out.append("a visible double hyphen: %s" % vis[0])
    data = re.search(r'<script id="run" type="application/json">(.*?)</script>', page, flags=re.S)
    if data and re.search(r"(?<![\w-])--(?![A-Za-z])", data.group(1)):
        out.append("a double hyphen in the call data")
    m = MACHINE_PATH.search(page)
    if m:
        out.append("a machine path near %r" % page[max(0, m.start() - 30): m.end() + 30])
    for a in re.findall(r'(?:src|href)="([^"]*)"', page):
        if a.startswith("/") or re.match(r"^[a-z]+://", a) and not a.startswith(("https://fonts.", "http://127.0.0.1")):
            out.append("a non-relative link %s" % a)
    return out


UV_CSS = r"""
.uv-void{margin:0 0 12px;padding:12px 16px;border-radius:10px;background:rgba(255,98,140,.14);border:1px solid var(--pink);color:var(--ink);font:500 14px/1.5 var(--sans)}
.uv-void b{color:var(--pink);letter-spacing:.04em}
.uv-head{margin:0 0 14px}.uv-hs{display:flex;gap:10px;flex-wrap:wrap}
.uv-h{flex:1 1 180px;background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:8px 14px}
.uv-h .k{display:block;font:600 10px/1.6 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--lav)}
.uv-h b{display:block;font:700 22px/1.25 var(--sans)}.uv-h small{color:var(--lav);font-size:12.5px}
.uv-h.ok b{color:var(--green)}.uv-h.no b{color:var(--pink)}.uv-h.void b{color:var(--orange)}
.uv-nr{margin:8px 0 0;padding-left:18px;color:var(--orange);font-size:13px}
.uv-help{color:var(--lav);font-size:13px;margin:4px 0 10px}
.uv-card{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin:0 0 10px}
.uv-card.uv-stage{border-left:3px solid var(--purple)}.uv-card.uv-cue{border-left:3px solid var(--agent)}
.uv-card header{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}.uv-card .id{font:700 13px var(--mono);color:var(--lav)}
.uv-card .nm{flex:1;color:var(--ink);font-weight:600}
.uv-v{font:700 13px var(--sans);padding:1px 8px;border-radius:999px}.uv-v.ok{color:var(--green);background:rgba(165,255,144,.12)}
.uv-v.no{color:var(--pink);background:rgba(255,98,140,.12)}.uv-v.na,.uv-v.ns{color:var(--lav);background:var(--bg3)}
.uv-scope{margin:4px 0;color:var(--plum);font-size:12.5px}.uv-note{margin:4px 0;color:var(--ink2);font-size:13px}
.uv-evt{font:600 12px var(--sans);color:var(--lav);margin:8px 0 4px}
.uv-sbs{width:100%;border-collapse:collapse;table-layout:fixed;font-size:13px}
.uv-sbs th{text-align:left;font:600 10.5px/1.6 var(--sans);letter-spacing:.08em;text-transform:uppercase;color:var(--lav);padding:3px 8px;border-bottom:1px solid var(--line2)}
.uv-sbs th:first-child{width:24%}.uv-sbs th:last-child{width:28px}
.uv-sbs td{padding:5px 8px;border-bottom:1px solid var(--line);vertical-align:top;word-break:break-word}
.uv-sbs td.m{color:var(--agent);font-family:var(--mono);font-size:12.5px}.uv-sbs td.g{color:var(--green);font-family:var(--mono);font-size:12.5px}
.uv-sbs td.s{text-align:center;font-weight:700}.uv-sbs td.s.ok{color:var(--green)}.uv-sbs td.s.no{color:var(--pink)}
.uv-mom{margin:4px 0 0;padding-left:18px;font-size:12.5px;color:var(--ink2)}
.uv-tw{max-height:60vh;overflow:auto;border:1px solid var(--line);border-radius:8px}
.uv-tools,.uv-set{width:100%;border-collapse:collapse;font-size:12.5px}
.uv-tools th,.uv-set th{position:sticky;top:0;background:var(--bg3);text-align:left;font:600 10.5px/1.6 var(--sans);letter-spacing:.08em;text-transform:uppercase;color:var(--lav);padding:4px 8px}
.uv-tools td,.uv-set td{padding:4px 8px;border-top:1px solid var(--line);vertical-align:top;word-break:break-word}
.uv-tools tr.user td:nth-child(2){color:var(--user)}.uv-tools tr.agent td:nth-child(2){color:var(--agent)}
.uv-tools td.n,.uv-tools td.a,.uv-tools td.r{font-family:var(--mono)}.uv-tools td.ok{color:var(--green)}.uv-tools td.bad{color:var(--pink)}
.uv-set{max-width:900px;background:var(--bg2);border-radius:8px}.uv-set td:first-child{color:var(--lav);width:220px}.uv-set tr.chg td{color:var(--user)}
.uv-card-r{padding:12px 16px;border-radius:10px;background:var(--bg3);border:1px dashed var(--purple);color:var(--ink);margin:0 0 10px}
.uv-pl{margin:0 0 10px}.uv-pb{padding:7px 14px;border-radius:10px;border:1px solid var(--purple);background:var(--bg2);color:var(--ink);cursor:pointer}
.uv-pw{max-width:960px}.uv-pw video{width:100%;border-radius:10px;background:#000}
.uv-score{max-width:100%;background:#fff;border-radius:8px;margin:0 0 8px}.uv-board{max-width:min(100%,960px);border-radius:8px}
.uv-song{display:flex;flex-wrap:wrap;gap:4px}.uv-song .sn{display:inline-flex;flex-direction:column;align-items:center;min-width:34px;padding:3px 5px;border-radius:6px;border:1px solid var(--line2)}
.uv-song .sn em{font:700 15px var(--sans);font-style:normal;color:var(--ink)}.uv-song .sn i{font-size:11px;color:var(--lav)}
.uv-song .sn.cov{background:rgba(158,255,255,.18);border-color:var(--agent)}.uv-song .sn.lnt{border:1px dashed var(--orange)}.uv-song .sn.nb{margin-left:12px}
.uv-shots{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:8px}.uv-shots img{width:100%;border-radius:8px;border:1px solid var(--line)}
.res #pwkb{margin-top:10px;border-top:1px solid var(--line);padding-top:8px}#pwkb .k{font:600 10px/1.6 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--lav)}
#pwkb svg{width:100%;height:auto;display:block}#pwkb .lgd{font:500 11px/1.5 var(--sans);color:var(--lav);margin:4px 0 0}
#pwkb .lgd i{display:inline-block;width:9px;height:9px;border-radius:2px;margin:0 3px 0 8px;vertical-align:-1px}
"""

SYNC_JS = r"""<script>(function(){var v=document.getElementById('v');if(!v)return;
document.querySelectorAll('.uv-pb').forEach(function(b){var id=b.getAttribute('data-for'),w=document.getElementById('w-'+id),r=document.getElementById('p-'+id);if(!w||!r)return;var on=false,lab=b.textContent;
function sync(){if(!on)return;if(Math.abs(r.currentTime-v.currentTime)>0.25)r.currentTime=v.currentTime;if(v.paused!==r.paused){v.paused?r.pause():r.play().catch(function(){})}r.playbackRate=v.playbackRate}
['play','pause','seeked','timeupdate','ratechange'].forEach(function(e){v.addEventListener(e,sync)});
b.addEventListener('click',function(){on=!on;w.hidden=!on;b.setAttribute('aria-pressed',on);b.textContent=on?lab.replace('Show:','Hide:'):lab;if(on){r.currentTime=v.currentTime;if(!v.paused)r.play().catch(function(){})}else r.pause()})})})();</script>"""
