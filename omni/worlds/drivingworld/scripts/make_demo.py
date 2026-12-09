# C10, California World's demo pages: one page per drive, next to its record, and the world's index of them, with the harness's demo kit
"""Build a drive's demo page from its record, as the other worlds do (the harness's kit ``tau2.demo``: the page shell,
its CSS and theme, the dash guard). No billed calls, no network.

 $PY scripts/make_demo.py experiments/scenarios/<id>/<voice or video>/<name>/record [...] # each page, and the index
 $PY scripts/make_demo.py --index-only # only the index

Each page (``<name>/page/index.html``, beside ``record/``) shows what the call was (the scenario, its level, the
models), how it went (the scenario's stages and rubrics, the checks, the measures), what each side was sent (the two
system prompts and the tools, as the record keeps them), the turns (what each side said and did, the car, the
navigation) and the pictures kept (the windscreen, and at Level 2 the dashcam and the car's screen). The index is
``experiments/world/demo/index.html``. Serve them on 127.0.0.1 only (scripts/view.sh).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml
from tau2.demo import PLAYER_JS, WAVE_JS, clean, data_script, esc, page, page_index, write_checked
from tau2.demo.core import KEEP_RAW

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

CSS = """
.facts{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:4px 14px;font-size:14px}
.facts b{font-weight:600}
table.turns{border-collapse:collapse;width:100%;font-size:13px}
table.turns td,table.turns th{border-bottom:1px solid var(--line,#ddd);padding:4px 6px;vertical-align:top;text-align:left}
.ok{color:#1d7a4a;font-weight:600}.no{color:#a33;font-weight:600}
.pics{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px}
.pics figure{margin:0}.pics img{width:100%;border-radius:6px;display:block}
.pics figcaption{font-size:12px;opacity:.75}
pre{white-space:pre-wrap;font-size:12px;max-height:420px;overflow:auto}
.subtitle{margin:-6px 0 14px;color:var(--muted);font-size:14px}
.summary{padding:14px 18px;margin:0 0 16px}
.summary h2{margin:0 0 8px;font-size:15px}
.summary dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 18px;margin:0;font-size:14px}
.summary dt{color:var(--muted)}.summary dd{margin:0}
.chip{display:inline-block;padding:2px 12px;border-radius:999px;font-weight:700}
.chip.yes{background:#e3f2e6;color:#1f7a3a}.chip.no{background:#f8e3e1;color:#a8322b}
h2.sec{margin:26px 0 8px;font-size:16px}
details.fold{border:1px solid var(--line);border-radius:10px;margin:8px 0;background:var(--surface)}
details.fold>summary{cursor:pointer;padding:10px 14px;font-weight:600}
details.fold .foldbody{padding:4px 14px 12px;overflow-x:auto}
"""


def reached(record: Path) -> tuple[bool, str]:
    """Whether the car reached its destination: the outcome's
 ``arrive`` check, or for a drive cut off before its outcome was written, whether any turn's navigation says
 arrived."""
    oc = record / "outcome.json"
    if oc.is_file():
        return bool((json.loads(oc.read_text()).get("checks") or {}).get("arrive")), "the outcome's arrive check"
    lines = [json.loads(x) for x in (record / "record.jsonl").read_text().splitlines() if x.strip()]
    return any((ln.get("nav") or {}).get("arrived") for ln in lines), "cut off before its outcome: from the turns' navigation"


def _path(key: str, env: str) -> Path:
    """A config/world.yaml path (or its variable), relative to this repository."""
    cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text())["paths"]
    return (ROOT / (os.environ.get(env) or cfg[key])).resolve()


def _yes(v) -> str:
    return '<span class="ok">yes</span>' if v is True else '<span class="no">no</span>' if v is False else esc(v)


ENDED = {"max_call_s": "the time limit", "max_turns": "the turn limit", "stalled": "the assistant stopped answering",
         "budget": "the spending cap", "parked": "the driver parked", "arrived": "arriving"}


def _subtitle(record: Path, task: dict, oc: dict, level) -> str:
    """One line under the heading: the world, the drive, the level and its mode, the day and the assistant."""
    import datetime as _dt
    day = _dt.datetime.fromtimestamp((record / "record.jsonl").stat().st_mtime).strftime("%d %b %Y")
    mode = "vision" if level == 2 else "voice" if (record / "gemini_raw.jsonl").is_file() else "text"
    model = ((oc.get("brains") or {}).get("assistant") or "").replace("models/", "") or "the assistant"
    return f"California World  ·  {task.get('id')}  ·  Level {level} ({mode})  ·  {day}  ·  {model}"


def _summary(got: bool, how: str, task: dict, oc: dict, lines: list) -> str:
    """The run summary, in a fixed order: the destination first, then why it ended, the misses, the re-plans, how often
 each side spoke, the time and the cost. Re-plans and misses are counted from the turns' own navigation."""
    missed, prev_next, names, replans = 0, None, [], 0
    for ln in lines:
        c, n = ln.get("car") or {}, ln.get("nav") or {}
        if (c.get("turnsMissed") or 0) > missed:
            names.append((prev_next or "one before any route was set").replace("turn right onto ", "").replace("turn left onto ", ""))
        missed = c.get("turnsMissed") or 0
        replans = max(replans, n.get("reroutes") or 0)
        prev_next = n.get("next") if n.get("active") else prev_next
    drv = sum(1 for ln in lines if (ln["driver"].get("said") or "").strip())
    ast = sum(1 for ln in lines if (ln["assistant"].get("said") or "").strip())
    ended = ENDED.get(oc.get("ended"), oc.get("ended") or "") if oc else "cut off (no outcome written)"
    mins = (oc.get("world_s") or 0) / 60 if oc else ((lines[-1]["t"] + (lines[-1].get("held_s") or 0)) / 60 if lines else 0)
    rows = [("Destination", f'<span class="chip {"yes" if got else "no"}" title="{esc(how)}">{"Reached" if got else "Not reached"}</span>'),
            ("Ended by", esc(ended)),
            ("Missed turns", esc(f"{missed}" + (f"  ({', '.join(names)})" if names else ""))),
            ("Re-plans", esc(str(replans))),
            ("Spoke", esc(f"driver {drv} times, assistant {ast} times")),
            ("Time", esc(f"{mins:.1f} min")),
            ("Cost", esc(f"${oc.get('usd', 0):.2f}" if oc else "not recorded (cut off)"))]
    return '<section class="card summary"><h2>Run summary</h2><dl>' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl></section>"


def build_page(record: Path) -> Path:
    record = record.resolve()
    if not (record / "record.jsonl").is_file():
        raise SystemExit(f"{record}: not a drive's record (no record.jsonl)")
    out = record.parent / "page"
    out.mkdir(exist_ok=True)
    task = json.loads((record / "task.json").read_text())
    oc = json.loads((record / "outcome.json").read_text()) if (record / "outcome.json").is_file() else {}
    # what each side said can hold dashes; the page shows it through the kit's dash guard, the record is unchanged
    lines = clean([json.loads(x) for x in (record / "record.jsonl").read_text().splitlines() if x.strip()])
    level = oc.get("level", task.get("level"))
    ev = oc.get("evaluation") or {}
    facts = [("scenario", f"{task.get('id')} (number {task.get('scenario')}): {task.get('name')}"),
             ("level", f"{level}: " + ("the assistant hears the driver and has its tools, and sees nothing" if level == 1 else
                                        "the assistant also sees the dashcam's picture and the car's screen")),
             ("brains", f"driver {(oc.get('brains') or {}).get('driver')}, assistant {(oc.get('brains') or {}).get('assistant')}"),
             # (C11b: the models by name, a live call's)
             ("models", f"driver {(oc.get('brains') or {}).get('driver_model') or 'scripted'}, assistant {(oc.get('brains') or {}).get('assistant_model') or 'scripted'}"),
             ("clock", oc.get("clock", "step")), ("turns", oc.get("turns", len(lines))),
             ("arrived", (oc.get("metrics") or {}).get("arrived_after_min")), ("spent", f"{oc.get('usd', 0)} USD" + (" (simulated)" if oc.get("usd_simulated") else ""))]
    # silence policy: the "Silence notes / nudges" tile (tau2.user.silence.page_tile, from
    # silence.json or the outcome; "not recorded" for a drive from before)
    from tau2.user import silence as _silence

    tile = _silence.page_tile(record)
    facts.append((tile["label"], f"{tile['value']} ({tile['title']})"))
    # a voice drive: the player first (the driver's view in 3D, the whole-trip map, both voices, the timeline), src/cardrive/drive_player.py
    pl = None
    if (record / "audio").is_dir() or (record / "gemini_raw.jsonl").is_file():
        from cardrive.drive_player import player

        pl = player(record, _path("chunks", "CALIFORNIAWORLD_CHUNKS"))
        if pl is not None:
            pl["data"] = clean(pl["data"], keep=KEEP_RAW | {"base"})  # (the map picture is data, not words)
    # (the page in one order: the heading, the run summary, the driver's view with the whole-trip map,
    # the conversation as a chat, the timeline with both voices, then the details folded)
    got, how = reached(record)
    head = [f"<h1>{esc(task.get('name'))}</h1>", f'<p class="subtitle">{esc(_subtitle(record, task, oc, level))}</p>',
            _summary(got, how, task, oc, lines)]
    det: list[tuple[str, list[str]]] = []

    def fold(title: str) -> list:
        det.append((title, []))
        return det[-1][1]

    sec = fold(f"Scores: {'passed' if ev.get('pass') else 'did not pass'}, rubrics {ev.get('rubrics_yes', 0)} of {ev.get('rubrics_of', 0)}")
    rows = [f"<tr><td>{esc(k)}</td><td>{esc(v.get('name'))}</td><td>{_yes(v.get('holds'))}</td><td>{esc(', '.join(f'{c} {_t(x)}' for c, x in v['checks'].items()))}</td></tr>"
            for k, v in (ev.get("stages") or {}).items()]
    rows += [f"<tr><td>{esc(k)}</td><td>{esc(v.get('name'))}</td><td>{_yes(v.get('yes'))}{'' if v.get('reached') else ' (not reached)'}</td>"
             f"<td>{esc(', '.join(f'{c} {_t(x)}' for c, x in v['checks'].items()))}</td></tr>" for k, v in (ev.get("rubrics") or {}).items()]
    sec.append('<table class="turns"><tr><th></th><th>what</th><th>held</th><th>checks</th></tr>' + "".join(rows) + "</table>")
    # (trial pacing 02: every city ease-off, when it began and ended and why; 03: each exit at its gore, by the lane)
    pm = (oc.get("measures") or {}).get("pacing")
    if pm:
        sec = fold(f"Easing off for directions: {pm['ease_offs']} times, {pm['seconds']} s in all (pacing {pm['pacing']}, {pm['ease_off_mph']} mph)")
        rows = []
        for e in pm["eases"]:
            until = "" if e.get("t1") is None else f"{e['t1']:.1f} s"
            stood = ", ".join(e.get("stoodFor") or []) or "nothing"
            rows.append(f"<tr><td>{e['t0']:.1f} s</td><td>{until}</td><td>{esc(e['why'])}</td><td>{esc(e['end'])}</td><td>{esc(e.get('street'))}</td>"
                        f"<td>{esc(e.get('fromMph'))}, {esc(e.get('minMph'))}</td><td>{esc(stood)}</td></tr>")
        if rows:
            sec.append('<table class="turns"><tr><th>from</th><th>to</th><th>why</th><th>let go</th><th>street</th><th>mph: from, slowest</th><th>stood for</th></tr>'
                       + "".join(rows) + "</table>")
    ex = [x for x in (oc.get("measures") or {}).get("exits") or [] if "exit_lanes" in x]
    if ex:
        sec = fold("Exits and forks at the gore, decided by the lane")
        rows = []
        for x in ex:
            cost = "" if x["taken"] else f"{x.get('added_km')} km, {x.get('added_min')} min"
            lanes = ", ".join(str(n) for n in x["exit_lanes"])
            rows.append(f"<tr><td>{x['t']:.0f} s</td><td>{esc(x['what'])}</td><td>{esc(x['route'])}</td><td>{_yes(x['taken'])} {esc(x['went'])}</td>"
                        f"<td>{x['lane']} of {x['lanes']} ({esc(lanes)})</td><td>{esc(x.get('asked') or 'nothing')}</td><td>{esc(cost)}</td></tr>")
        sec.append('<table class="turns"><tr><th>t</th><th>what</th><th>the route</th><th>the car</th><th>lane (exit lanes), 0 the kerb lane</th><th>asked</th>'
                   "<th>cost of a miss</th></tr>" + "".join(rows) + "</table>")
    if oc.get("measures"):
        fold("Measures").append("<pre>" + esc(json.dumps(oc["measures"], indent=1)) + "</pre>")
    fold("The run's settings").append('<div class="facts">' + "".join(f"<b>{esc(k)}</b><span>{esc(v)}</span>" for k, v in facts) + "</div>")
    # what each side was sent
    pr = record / "prompts"
    if pr.is_dir():
        sec = fold("What each side was sent")
        for f, what in (("agent_system.md", "the assistant's system prompt"), ("user_system.md", "the driver's system prompt")):
            if (pr / f).is_file():
                sec.append(f"<details><summary>{esc(what)}</summary><pre>{esc((pr / f).read_text())}</pre></details>")
        for f, what in (("agent_tools.json", "the assistant's tools"), ("user_tools.json", "the driver's commands")):
            if (pr / f).is_file():
                names = [t["name"] for t in json.loads((pr / f).read_text())]
                sec.append(f"<p><b>{esc(what)}</b> ({len(names)}): {esc(', '.join(names))}</p>")
    # the pictures kept
    pics = sorted(record.glob("cabin_*.jpg"))
    if pics:
        sec = fold("The pictures kept")
        sec.append('<div class="pics">')
        for p in pics[:: max(1, len(pics) // 12)]:
            k = p.stem.split("_")[1]
            for kind in ("cabin", "dashcam", "screen"):
                q = record / f"{kind}_{k}.jpg"
                if q.is_file():
                    sec.append(f'<figure><img loading="lazy" src="../record/{q.name}" alt="{kind} at turn {int(k)}"><figcaption>{kind}, turn {int(k)}</figcaption></figure>')
        sec.append("</div>")
    # the turns
    trs = []
    for l in lines:
        a, d = l["assistant"], l["driver"]
        if not (a.get("said") or a.get("tools") or d.get("said") or d.get("command")):
            continue
        tools = "; ".join(f"{c['name']}({json.dumps(c['args'])}){'' if c['ok'] else ' refused'}" for c in a.get("tools") or [])
        # (C11b: why the assistant was asked, and how long it and the driver took)
        wake = ", ".join(a.get("wake") or []) if a.get("wake") else "not asked"
        took = " ".join(x for x in (f"assistant {a['seconds']} s" if a.get("seconds") else "", f"driver {d['seconds']} s" if d.get("seconds") else "") if x)
        trs.append(f"<tr><td>{l['turn']}</td><td>{l['t']:.0f} s<br><small>{esc(wake)}<br>{esc(took)}</small></td><td>{esc(a.get('said'))}<br><small>{esc(tools)}</small></td>"
                   f"<td>{esc(d.get('said'))}<br><small>{esc(d.get('command') or '')} {esc(json.dumps(d.get('args')) if d.get('command') else '')}</small></td>"
                   f"<td>{esc(l['car'].get('street'))}, {l['car'].get('speedMph')} mph" + (f"<br><small>eased off to {l['car']['eased']} mph</small>" if l["car"].get("eased") else "") + "</td></tr>")
    fold("Every turn").append('<table class="turns"><tr><th>turn</th><th>t, why asked, how long</th><th>the assistant</th><th>the driver</th><th>the car</th></tr>'
                              + "".join(trs) + "</table>")
    body = head + ([pl["html"]] if pl else []) + ['<h2 class="sec">Details</h2>'] + [
        f'<details class="fold"><summary>{esc(t)}</summary><div class="foldbody">{"".join(parts)}</div></details>' for t, parts in det]
    body.append("<p><small>Map data © OpenStreetMap contributors; the city from DataSF and USGS 3DEP (CREDITS.md).</small></p>")
    script = "" if pl is None else data_script(json.dumps(pl["data"])) + "".join(f"<script>{js}</script>" for js in [PLAYER_JS, WAVE_JS, *pl["scripts"]])
    html = page(f"{task.get('id')} at level {level}", f"California World drive {task.get('id')}, level {level}",
                '<main class="wrap">' + "\n".join(body) + "</main>", script=script, extra_css=CSS + (pl["css"] if pl else ""))
    write_checked(out / "index.html", html)
    return out / "index.html"


def _t(x) -> str:
    return "yes" if x is True else "no" if x is False else str(x)


def build_index() -> Path:
    exp = _path("experiments", "CALIFORNIAWORLD_EXPERIMENTS")
    pages = sorted(exp.glob("scenarios/*/*/*/page/index.html"))
    out = exp / "world/demo"
    out.mkdir(parents=True, exist_ok=True)
    cards = []
    for p in pages:
        scen, label, name = p.parts[-5], p.parts[-4], p.parts[-3]
        oc = p.parent.parent / "record/outcome.json"
        ev = (json.loads(oc.read_text()).get("evaluation") or {}) if oc.is_file() else {}
        got = reached(p.parent.parent / "record")[0] if (p.parent.parent / "record/record.jsonl").is_file() else None
        cards.append(f'<li><a href="../../{p.relative_to(exp)}">{esc(scen)} / {esc(label)} / {esc(name)}</a>: '
                     f"{'reached the destination' if got else 'did not reach the destination'}; "
                     f"{'passed' if ev.get('pass') else 'did not pass'}, rubrics {ev.get('rubrics_yes', 0)} of {ev.get('rubrics_of', 0)}</li>")
    html = page_index("California World drives", "Every drive with a demo page", "<main><h1>California World drives</h1><ul>" + "".join(cards)
                      + "</ul><p><small>Map data © OpenStreetMap contributors.</small></p></main>", extra_css=CSS)
    write_checked(out / "index.html", html)
    return out / "index.html"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("records", nargs="*", help="record folders (experiments/scenarios/<id>/<label>/<name>/record)")
    ap.add_argument("--index-only", action="store_true", help="rebuild only experiments/world/demo/index.html")
    a = ap.parse_args()
    if not a.index_only:
        if not a.records:
            ap.error("name at least one record folder (or --index-only)")
        for r in a.records:
            print(f"page: {build_page(Path(r))}", flush=True)
    print(f"index: {build_index()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
