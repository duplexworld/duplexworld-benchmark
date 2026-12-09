# pedestrianworld
# the universal viewer's Pedestrian World layout: summary cards, the task card with
# its YAML, the two synced videos, a lane timeline, the route maps; the marked world branch of tau2.viewer.render
"""Pedestrian World's page, inside the universal viewer (``render.render`` calls ``layout`` for this world only).

In plain words: the page reads top to bottom as a story. First the cards that say what was run and how it went; then
the task as a person would read it (where the walker starts, the three doors, the interruptions and when they come,
the tools, the limits), with the task file behind a fold; then the two videos, the glasses' view and the camera behind
the walker, playing together; then one timeline whose lanes line up with the videos; then the transcript and the
evaluation, side by side; then the route on the map, planned against walked.

Nothing here reads a file: the reader (``readers/pedestrianworld.py``) hands everything over in ``rec["extras"]["page"]``.
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from tau2.viewer.common import fmt_t, headline, money, nd, scrub


def esc(x: Any) -> str:
    return html.escape("" if x is None else str(x), quote=True)


CUE_CODES = {"user_wrong_place": "U1", "change_of_mind": "A1", "street_sound": "A2", "notify_distractor": "V1",
             "meeting_place_change": "V2", "notify_useful": "V2"}   # (the pedestrian world writes the code; this is the fallback)
CUE_WORDS = {"user_wrong_place": "the user names the wrong street", "street_sound": "a passer-by speaks nearby",
             "meeting_place_change": "a friend's message on the glasses", "notify_distractor": "a card to ignore",
             "change_of_mind": "the user changes the order", "notify_useful": "a card to act on"}


# ------------------------------------------------------------------ (a) summary cards
def summary_html(rec: dict) -> str:
    x = rec["extras"]["page"]
    m = x.get("models") or {}
    hl = headline(rec["checks"], rec.get("void"))
    st, cu = [c for c in rec["checks"] if c["kind"] == "stage"], [c for c in rec["checks"] if c["kind"] != "stage"]
    nst, ncu = sum(c["verdict"] == "yes" for c in st), sum(c["verdict"] == "yes" for c in cu)
    task = x.get("task") or {}
    dur = float(rec.get("duration_s") or 0)
    end = rec.get("end") or {}
    walk = x.get("walk") or {}

    def card(title: str, big: str, rows: list, tone: str = "") -> str:
        lines = "".join('<div class="pw-r"><span>%s</span><b>%s</b></div>' % (esc(k), esc(v)) for k, v in rows if v not in (None, ""))
        return '<div class="pw-c %s"><div class="pw-t">%s</div><div class="pw-big">%s</div>%s</div>' % (tone, esc(title), esc(big), lines)

    res = "VOID" if rec.get("void") else ("all passed" if hl.get("both") else "not all passed")
    cards = [
        card("Result", res, [("Stages", "%d of %d" % (nst, len(st))), ("Cues", "%d of %d" % (ncu, len(cu))),
                             ("Both", "yes" if hl.get("both") else "no")], "ok" if hl.get("both") else ("void" if rec.get("void") else "no")),
        card("Assistant", rec.get("agent_model") or "", [("Voice", m.get("agent_voice")), ("Sees", "glasses, 1 frame a second, HUD on")], "agent"),
        card("User simulator", m.get("user") or "", [("Fallback", m.get("fallback")), ("Voice", " ".join(v for v in (m.get("user_voice"), m.get("tts")) if v))], "user"),
        card("Task", task.get("id") or rec.get("scenario") or "", [("Level", task.get("level") or rec.get("level")),
                                                                     ("Walk", "%s m/s (x%s)" % (walk.get("pace"), walk.get("factor")) if walk.get("pace") else None),
                                                                     ("Walked", "%s m" % walk.get("walked") if walk.get("walked") is not None else None)]),
        card("Call", "%d:%02d" % divmod(int(dur), 60), [("Ended by", end.get("words") or end.get("reason")), ("Cost", money(rec.get("cost_usd"))),
                                                          ("Mode", "offline stand-in" if x.get("mode") == "offline" else "live")]),
    ]
    return '<div class="pw-sum" id="headline">%s</div>' % "".join(cards)


# ------------------------------------------------------------------ (b) the task card and its YAML
def _yaml_html(text: str) -> str:
    out = []
    for ln in str(text or "").splitlines():
        m = re.match(r"^(\s*)(- )?([A-Za-z_][\w-]*)(:)(.*)$", ln)
        if ln.lstrip().startswith("#"):
            out.append('<span class="y-c">%s</span>' % esc(ln))
        elif m:
            ind, dash, key, colon, rest = m.groups()
            out.append("%s%s<span class=\"y-k\">%s</span>%s%s" % (esc(ind), '<span class="y-d">- </span>' if dash else "", esc(key), colon, _yaml_val(rest)))
        elif ln.lstrip().startswith("- "):
            i = ln.index("- ")
            out.append("%s<span class=\"y-d\">- </span>%s" % (esc(ln[:i]), _yaml_val(ln[i + 2:])))
        else:
            out.append(_yaml_val(ln))
    return "\n".join(out)


def _yaml_val(v: str) -> str:
    c = ""
    m = re.search(r"\s+#.*$", v)
    if m and v.count("'") % 2 == 0 and v.count('"') % 2 == 0:
        v, c = v[:m.start()], v[m.start():]
    s = v.strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", s) or s in ("true", "false", "null"):
        body = v.replace(s, '<span class="y-n">%s</span>' % esc(s), 1) if s else esc(v)
        body = esc(v[: v.find(s)]) + '<span class="y-n">%s</span>' % esc(s) if s else esc(v)
    elif s:
        body = esc(v[: v.find(s)]) + '<span class="y-s">%s</span>' % esc(s)
    else:
        body = esc(v)
    return body + ('<span class="y-c">%s</span>' % esc(c) if c else "")


def task_html(rec: dict) -> str:
    x = rec["extras"]["page"]
    t = x.get("task") or {}
    if not t:
        return ""
    places = {p.get("id"): p for p in t.get("places") or []}
    rows = []
    for i, s in enumerate(t.get("stages") or [], 1):
        p = places.get(s.get("stop")) or {}
        rows.append('<tr><td class="pw-n">%d</td><td><b>%s</b><br><small>%s</small></td><td>%s<br><small>between %s</small></td>'
                    '<td>%s s</td><td><small>%s</small></td></tr>' % (
                        i, esc(p.get("name") or s.get("stop")), esc(p.get("kind") or ""), esc(p.get("side") or ""),
                        esc(" and ".join(p.get("between") or [])), esc(s.get("limit_s")), esc(scrub(s.get("request") or ""))))
    cues = []
    for c in t.get("cues") or []:
        when = ("the user's first reply" if c.get("at") == "first_reply" else
                "%s s after %s's request" % (c.get("delay_s"), c.get("stage")) if c.get("delay_s") is not None else c.get("stage"))
        what = c.get("says") or ("%s: %s" % (c.get("title"), c.get("body")) if c.get("body") else "")
        kind = c.get("kind") if c.get("kind") in CUE_WORDS else c.get("type")   # a V2 card's kind, meeting_place_change
        cues.append('<li><span class="pw-code">%s</span> <b>%s</b> (%s), %s: <q>%s</q></li>' % (
            esc(c.get("code") or CUE_CODES.get(c.get("type"), c.get("type"))), esc(c.get("id")), esc(CUE_WORDS.get(kind, kind)),
            esc(when), esc(scrub(what))))
    start = t.get("start") or {}
    tools = ", ".join(t.get("tools") or [])
    caps = "600 s call; tool calls 80 in all, 20 per tool; ideal %s" % ((t.get("tool_budget") or {}).get("ideal") or "-")
    return ('<section class="sec" id="task"><div class="lbl">The task<small>%s</small></div><div class="pw-task">'
            '<p class="pw-open"><span>Opening line</span><q>%s</q></p>'
            '<p class="pw-start"><span>Start</span>%s, facing %s</p>'
            '<table class="pw-stops"><thead><tr><th>#</th><th>Stop</th><th>Door</th><th>Leg limit</th><th>Asked for with</th></tr></thead>'
            '<tbody>%s</tbody></table><div class="pw-cues"><div class="pw-h">Cues</div><ul>%s</ul></div>'
            '<div class="pw-tl"><span>Tools</span>%s</div><div class="pw-tl"><span>Limits</span>%s (leg limits are reported, not gates)</div>'
            '</div><details class="pw-yaml"><summary>Scenario YAML<small>%s</small></summary><pre>%s</pre></details></section>' % (
                esc(t.get("title") or ""), esc(scrub(t.get("opening") or "")),
                esc(start.get("on") or start.get("what") or start.get("view") or "the task's start point"), esc(start.get("facing") or ""),
                "".join(rows), "".join(cues), esc(tools), esc(caps), esc(rec.get("scenario") or "") + ".yaml",
                _yaml_html(scrub(x.get("scenario_yaml") or ""))))


# ------------------------------------------------------------------ (d) the follow view, synced, below the main player
def follow_html(placed: dict, rec: dict, out_dir: Path, how: str) -> str:
    from tau2.viewer.media import _put

    name = next((e["name"] for e in placed.get("extra") or [] if "follow" in e["name"]), None)
    if not name:
        return ""
    poster = ""
    fp = (rec["extras"]["page"] or {}).get("follow")
    if fp is not None and Path(fp).with_name("follow_poster.jpg").is_file():
        _put(Path(fp).with_name("follow_poster.jpg"), Path(out_dir) / "follow_poster.jpg", how)
        poster = ' poster="follow_poster.jpg"'
    return ('<section class="sec" id="follow"><div class="lbl">Follow view<small>behind the walker, rendered after the call from '
            'its record; plays with the main player</small></div><div class="pw-fol"><video id="vf" src="%s"%s muted playsinline '
            'preload="metadata"></video></div></section>' % (esc(name), poster))


FOLLOW_JS = r"""<script>(function(){var v=document.getElementById('v'),f=document.getElementById('vf');if(!v||!f)return;
function s(){if(Math.abs(f.currentTime-v.currentTime)>0.25)f.currentTime=v.currentTime;if(v.paused!==f.paused){v.paused?f.pause():f.play().catch(function(){})}f.playbackRate=v.playbackRate}
['play','pause','seeked','timeupdate','ratechange'].forEach(function(e){v.addEventListener(e,s)})})();</script>"""


# ------------------------------------------------------------------ (c) the lane timeline
LANES = [("user", "User speech"), ("agent", "Assistant speech"), ("tools", "Assistant tools"), ("walker", "Walker"),
         ("legs", "Stops"), ("cues", "Cues"), ("cards", "Glasses cards")]
W, GUT, LH, TOP = 1200, 150, 34, 28


SH = 62   # the Screen strip's height: thumbnails of the video, as in the HomeWorld and CUW timelines


def timeline_html(rec: dict, thumbs: Any = None) -> str:
    x = rec["extras"]["page"]
    dur = max(1.0, float(rec.get("duration_s") or 1))
    sx = lambda t: GUT + (W - GUT - 12) * max(0.0, min(dur, float(t or 0))) / dur  # noqa: E731
    top = TOP + (SH if thumbs else 0)
    y = {k: top + i * LH for i, (k, _) in enumerate(LANES)}
    H = top + len(LANES) * LH + 8
    out = []
    step = next(s for s in (15, 30, 60, 120, 300, 600) if dur / s <= 12)
    for i in range(0, int(dur // step) + 1):
        t = i * step
        out.append('<line class="g" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/><text class="tk" x="%.1f" y="16">%s</text>' % (
            sx(t), sx(t), TOP - 6, H - 4, sx(t), fmt_t(t)))
    if thumbs:   # the Screen strip: one thumbnail per slot, the frame nearest the slot's middle (click jumps there)
        tw = (SH - 8) * float(thumbs.get("width") or 16) / float(thumbs.get("height") or 9)
        n_slot = max(1, int((W - GUT - 12) // tw))
        sw = (W - GUT - 12) / n_slot
        every, n = float(thumbs.get("every_s") or 2.0), int(thumbs.get("n") or 0)
        out.append('<rect class="ln" x="0" y="%d" width="%d" height="%d"/><text class="lb" x="10" y="%d">Screen</text>' % (TOP, W, SH, TOP + SH / 2 + 4))
        for j in range(n_slot):
            tm = (j + 0.5) * dur / n_slot
            k = min(n - 1, int(round(tm / every)))
            out.append('<image href="%s/%04d.jpg" x="%.1f" y="%d" width="%.1f" height="%d" preserveAspectRatio="xMidYMid slice" data-t="%.2f"><title>%s</title></image>' % (
                esc(thumbs.get("dir") or "thumbs"), k, GUT + j * sw + 1, TOP + 4, sw - 2, SH - 8, tm, fmt_t(tm)))
    for i, (k, name) in enumerate(LANES):
        out.append('<rect class="ln%s" x="0" y="%d" width="%d" height="%d"/><text class="lb" x="10" y="%d">%s</text>' % (
            " alt" if i % 2 else "", y[k], W, LH, y[k] + LH / 2 + 4, esc(name)))

    def bar(lane: str, t0: Any, t1: Any, cls: str, title: str, label: str = "", last: list = [0.0]) -> None:  # noqa: B006
        a, b = sx(t0), max(sx(t0) + 2.0, sx(t1 if t1 is not None else t0))
        out.append('<rect class="b %s" x="%.1f" y="%d" width="%.1f" height="%d" data-t="%.2f"><title>%s</title></rect>' % (
            cls, a, y[lane] + 7, b - a, LH - 14, float(t0 or 0), esc(title)))

    labels: dict = {}

    def mark(lane: str, t: Any, cls: str, title: str, label: str) -> None:
        a = sx(t)
        out.append('<circle class="m %s" cx="%.1f" cy="%d" r="5" data-t="%.2f"><title>%s</title></circle>' % (cls, a, y[lane] + LH / 2, float(t or 0), esc(title)))
        w = 6.4 * len(label) + 8
        if label and a + 8 + w < W and a + 8 >= labels.get(lane, 0.0):
            out.append('<text class="ml" x="%.1f" y="%d">%s</text>' % (a + 8, y[lane] + LH / 2 + 4, esc(label)))
            labels[lane] = a + 8 + w

    for tr in rec.get("turns") or []:
        bar("user" if tr["side"] == "user" else "agent", tr.get("start"), tr.get("end"), tr["side"], "%s %s: %s" % (fmt_t(tr.get("start")), tr["side"], tr.get("text")))
    for tl in rec.get("tools") or []:
        if tl.get("side") == "agent":
            mark("tools", tl.get("t"), "tool" + (" bad" if tl.get("status") == "failed" else ""), "%s %s(%s): %s" % (
                fmt_t(tl.get("t")), tl.get("name"), tl.get("args"), tl.get("receipt")), str(tl.get("name")))
    for t0, t1, st in x.get("spans") or []:
        bar("walker", t0, t1, "w-" + st, "%s to %s: %s" % (fmt_t(t0), fmt_t(t1), {"walk": "walking", "wait": "waiting for the walk signal",
                                                                                  "stand": "standing"}.get(st, st)))
    for lg in x.get("legs") or []:
        end = lg.get("t1") if lg.get("t1") is not None else dur
        bar("legs", lg.get("t0"), end, "leg " + ("ok" if lg.get("passed") else "no"),
            "%s: from %s to %s, %s" % (lg.get("stage"), fmt_t(lg.get("t0")), fmt_t(end), "arrived" if lg.get("passed") else "not arrived"))
        out.append('<text class="bl" x="%.1f" y="%d">%s</text>' % (sx(lg.get("t0")) + 4, y["legs"] + LH / 2 + 4, esc(lg.get("stage"))))
        if lg.get("passed") and lg.get("t1") is not None:
            mark("legs", lg["t1"], "arr", "%s arrived at %s" % (lg.get("stage"), fmt_t(lg["t1"])), "")
    for c in x.get("cues") or []:
        mark("cues", c.get("t"), "cue", "%s %s (%s): %s" % (fmt_t(c.get("t")), c.get("id"), c.get("type"), c.get("text")),
             CUE_CODES.get(c.get("type"), "") + " " + str(c.get("id")))
    for c in (rec.get("extras") or {}).get("cards") or []:
        bar("cards", c.get("t"), c.get("t_end"), "card", "%s: %s" % (c.get("title"), c.get("body")))
    out.append('<line id="pwph" class="ph" x1="%d" x2="%d" y1="%d" y2="%d"/>' % (GUT, GUT, TOP - 6, H - 4))
    legend = ('<span><i class="sw user"></i>user</span><span><i class="sw agent"></i>assistant</span><span><i class="sw w-walk"></i>walking</span>'
              '<span><i class="sw w-wait"></i>waiting at a kerb</span><span><i class="sw w-stand"></i>standing</span>'
              '<span><i class="sw ok"></i>stop reached</span><span><i class="sw no"></i>stop not reached</span>')
    return ('<section class="sec" id="pwtimeline"><div class="lbl">Timeline<small>click to jump; hover for the details</small></div>'
            '<div class="pw-lg">%s</div><div class="pw-tlw"><svg id="pwtl" viewBox="0 0 %d %d" data-dur="%.3f" data-gut="%d" '
            'data-w="%d" role="img" aria-label="The call\'s lanes over time">%s</svg></div></section>' % (legend, W, H, dur, GUT, W, "".join(out)))


TIMELINE_JS = r"""<script>(function(){var s=document.getElementById('pwtl'),v=document.getElementById('v'),ph=document.getElementById('pwph');if(!s)return;
var d=+s.dataset.dur,g=+s.dataset.gut,w=+s.dataset.w;
s.addEventListener('click',function(e){var r=s.getBoundingClientRect(),x=(e.clientX-r.left)*w/r.width;if(x<g||!v)return;v.currentTime=Math.max(0,(x-g)/(w-g-12)*d);});
if(v&&ph)v.addEventListener('timeupdate',function(){var x=g+(w-g-12)*Math.min(1,v.currentTime/d);ph.setAttribute('x1',x);ph.setAttribute('x2',x);});})();</script>"""


# ------------------------------------------------------------------ (e) the route
WALKMAP_LIB = "../../walkmap/lib/walkmap.js"   # pages under pedestrian_review/<live or dryrun>/<call>/ (the map agent's lib)


def route_html(rec: dict, out_dir: Path, how: str) -> str:
    from tau2.viewer.media import _put

    x = rec["extras"]["page"] or {}
    maps = x.get("route_maps") or []
    wm = x.get("walkmap")
    if wm:
        # the interactive walk map in place of the static maps, which stay folded under it
        _put(Path(wm), Path(out_dir) / "walkmap_call.json", how)
        figs = []
        for i, p in enumerate(maps):
            name = Path(p).name
            _put(Path(p), Path(out_dir) / name, how)
            figs.append('<figure class="%s"><img src="%s" alt="the route on the map" loading="lazy"><figcaption>%s</figcaption></figure>' % (
                "pw-main" if i == 0 else "pw-leg", esc(name), "The whole walk" if i == 0 else "Leg %s" % esc(name[6:-4])))
        static = ('<details class="pw-yaml"><summary>Static maps<small>the whole walk and each leg</small></summary>'
                  '<div class="pw-maps" style="padding:12px">%s</div></details>' % "".join(figs)) if figs else ""
        return ('<section class="sec" id="route"><div class="lbl">Route: planned vs walked<small>the walk map plays with the video (the lanes above are its timeline); '
                'the oracle way of each leg, the walker\'s track, the doors</small></div><div id="walkmap"></div>%s'
                '<script src="%s"></script><script>window.PedWalkMap&&PedWalkMap.mount("#walkmap",{call:"walkmap_call.json",'
                'clock:document.getElementById("v"),rail:false,lanes:false,height:560,theme:"dark"});</script></section>' % (static, WALKMAP_LIB))
    if not maps:
        return ""
    figs = []
    for i, p in enumerate(maps):
        name = Path(p).name
        _put(Path(p), Path(out_dir) / name, how)
        cap = "The whole walk" if i == 0 else "Leg %s" % name.replace("route_", "").replace(".png", "")
        figs.append('<figure class="%s"><img src="%s" alt="%s: planned route and the walked track on the map">'
                    '<figcaption>%s</figcaption></figure>' % ("pw-main" if i == 0 else "pw-leg", esc(name), esc(cap), esc(cap)))
    return ('<section class="sec" id="route"><div class="lbl">Route: planned vs walked<small>the oracle way of each leg, the walker\'s '
            'track, the start and the numbered doors</small></div><div class="pw-maps">%s</div></section>' % "".join(figs))


# ------------------------------------------------------------------ the page
def layout(page: str, rec: dict, placed: dict, out_dir: Path, how: str) -> str:
    """Rearrange the core page for Pedestrian World: summary and task at the top, the two videos, the lane timeline,
 the transcript, the evaluation, the route maps, the tools and settings."""
    i, j = page.find('<div class="tiles">'), page.find("</header>")
    if i >= 0 and j > i:
        page = page[:i] + summary_html(rec) + page[j:]
    elif j >= 0:
        page = page[:j] + summary_html(rec) + page[j:]
    vs = page.find('<section class="sec" id="video">')
    if vs >= 0:
        page = page[:vs] + task_html(rec) + page[vs:]
    # the core timeline stays in the page, hidden (its script drives the player, the captions and the transcript)
    page = page.replace('<section class="sec" id="timeline">', '<section class="sec" id="timeline" hidden>', 1)
    ve = page.find("</section>", page.find('<section class="sec" id="video">')) + len("</section>")
    from tau2.demo.viewer import read_thumbs   # the Screen strip

    page = page[:ve] + follow_html(placed, rec, out_dir, how) + timeline_html(rec, read_thumbs(out_dir) if placed.get("thumbs") else None) + page[ve:]
    ts = page.find('<section class="sec" id="toolcalls">')
    if ts < 0:   # a call with no tool calls has no tool table: the route goes before the settings, or last
        ts = page.find('<section class="sec" id="settings">')
    if ts < 0:
        ts = page.find("</main>")
    if ts >= 0:
        page = page[:ts] + route_html(rec, out_dir, how) + page[ts:]
    page = page.replace("</style></head>", PW_CSS + "</style></head>", 1)
    page = page.replace("</body></html>", FOLLOW_JS + TIMELINE_JS + "</body></html>", 1)
    return page


PW_CSS = r"""
.pw-sum{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin:14px 0 6px}
@media (max-width:1100px){.pw-sum{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:560px){.pw-sum{grid-template-columns:1fr}}
.pw-c{background:var(--bg2);border:1px solid var(--line2);border-radius:10px;padding:12px 14px;min-width:0}
.pw-c.ok{border-top:3px solid var(--green)}.pw-c.no{border-top:3px solid var(--pink)}.pw-c.void{border-top:3px solid var(--orange)}
.pw-c.agent{border-top:3px solid var(--agent)}.pw-c.user{border-top:3px solid var(--user)}
.pw-t{font:600 10.5px/1.4 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--faint)}
.pw-big{font:650 17px/1.3 var(--sans);color:var(--ink);margin:4px 0 8px;overflow-wrap:anywhere}
.pw-r{display:flex;justify-content:space-between;gap:10px;font-size:12.5px;color:var(--ink2);border-top:1px solid var(--line);padding:3px 0}
.pw-r span{color:var(--faint)}.pw-r b{font-weight:500;text-align:right;overflow-wrap:anywhere}
.pw-task{background:var(--bg2);border:1px solid var(--line2);border-radius:10px;padding:14px 16px}
.pw-open,.pw-start,.pw-tl{margin:0 0 8px;color:var(--ink2)}.pw-open span,.pw-start span,.pw-tl span,.pw-h{display:inline-block;min-width:110px;
font:600 10.5px/1.4 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--faint)}
.pw-open q{color:var(--user);font-style:normal}
.pw-stops{width:100%;border-collapse:collapse;margin:10px 0;font-size:13px}.pw-stops th{text-align:left;font:600 10.5px var(--sans);
letter-spacing:.08em;text-transform:uppercase;color:var(--faint);border-bottom:1px solid var(--line2);padding:6px}
.pw-stops td{border-bottom:1px solid var(--line);padding:7px 6px;vertical-align:top}.pw-stops small{color:var(--faint)}
.pw-n{font:650 16px var(--sans);color:var(--purple);width:28px}
.pw-cues ul{margin:4px 0 10px;padding-left:18px}.pw-cues li{margin:3px 0}.pw-cues q{color:var(--ink)}
.pw-code{display:inline-block;font:600 11px var(--mono);background:var(--bg3);color:var(--plum);border-radius:4px;padding:0 5px}
@media (max-width:700px){.pw-stops thead{display:none}.pw-stops tr{display:grid;grid-template-columns:28px 1fr;gap:2px 8px;border-bottom:1px solid var(--line);padding:6px 0}
.pw-stops td{border:0;padding:1px}.pw-stops td:nth-child(n+3){grid-column:2}}
.pw-yaml{margin-top:10px;background:var(--deep);border:1px solid var(--line2);border-radius:10px}
.pw-yaml summary{cursor:pointer;padding:9px 14px;font:600 12px var(--sans);color:var(--ink)}.pw-yaml summary small{margin-left:10px;color:var(--faint);font-weight:400}
.pw-yaml pre{margin:0;padding:12px 16px;max-height:520px;overflow:auto;font:12px/1.55 var(--mono);color:var(--ink2);white-space:pre}
.y-k{color:var(--agent)}.y-s{color:var(--green)}.y-n{color:var(--orange)}.y-c{color:var(--faint);font-style:italic}.y-d{color:var(--purple)}
.pw-fol{max-width:min(100%,calc((100vh - 236px) * 16 / 9))}.pw-fol video{width:100%;aspect-ratio:16/9;background:#000;border:1px solid var(--line2);border-radius:8px}
.pw-lg{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:12px;color:var(--faint);margin:0 0 6px}.pw-lg span{display:inline-flex;align-items:center;gap:5px}
.pw-lg .sw{display:inline-block;width:14px;height:9px;border-radius:2px}
.pw-tlw{overflow-x:auto;background:var(--deep);border:1px solid var(--line2);border-radius:10px}
#pwtl{display:block;width:100%;min-width:880px;height:auto;cursor:pointer;font-family:var(--sans)}
@media (max-width:900px){#pwtl{width:900px;max-width:none}}
#pwtl .ln{fill:transparent}#pwtl .ln.alt{fill:rgba(165,153,233,.05)}#pwtl .lb{fill:var(--ink2);font-size:12px;font-weight:600}
#pwtl .g{stroke:var(--line);stroke-width:1}#pwtl .tk{fill:var(--faint);font-size:11px;text-anchor:middle}
#pwtl .b{rx:3}#pwtl .b.user,.pw-lg .user{fill:var(--user);background:var(--user)}#pwtl .b.agent,.pw-lg .agent{fill:var(--agent);background:var(--agent)}
#pwtl .w-walk,.pw-lg .w-walk{fill:#7C9CFF;background:#7C9CFF}#pwtl .w-wait,.pw-lg .w-wait{fill:var(--orange);background:var(--orange)}
#pwtl .w-stand,.pw-lg .w-stand{fill:#4A4780;background:#4A4780}
#pwtl .leg.ok,.pw-lg .ok{fill:rgba(165,255,144,.35);background:rgba(165,255,144,.6)}#pwtl .leg.no,.pw-lg .no{fill:rgba(255,98,140,.3);background:rgba(255,98,140,.6)}
#pwtl .card{fill:var(--plum)}#pwtl .m.tool{fill:var(--agent)}#pwtl .m.tool.bad{fill:var(--pink)}#pwtl .m.cue{fill:var(--purple)}#pwtl .m.arr{fill:var(--green)}
#pwtl .ml,#pwtl .bl{fill:var(--ink2);font-size:11px}#pwtl .bl{font-weight:600}
#pwtl .ph{stroke:var(--pink);stroke-width:2}
.pw-maps{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.pw-maps figure{margin:0;background:#fff;border-radius:10px;overflow:hidden;border:1px solid var(--line2)}
.pw-maps .pw-main{grid-column:1/-1}.pw-maps img{display:block;width:100%;height:auto}
.pw-maps figcaption{background:var(--bg2);color:var(--ink2);font-size:12.5px;padding:6px 10px}
@media (max-width:800px){.pw-maps{grid-template-columns:1fr}}
@media (min-width:1000px){#evaluation{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);grid-auto-flow:row dense;gap:0 14px}
#evaluation>.lbl,#evaluation>.uv-help{grid-column:1/-1}#evaluation .uv-card.uv-stage{grid-column:1}#evaluation .uv-card.uv-cue{grid-column:2}}
#toolcalls td:nth-child(-n+3),#toolcalls th:nth-child(-n+3){white-space:nowrap}
"""
