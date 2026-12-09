# one HTML page from summary.json (local only; served by the world's existing page server)
"""python -s -m dwmetrics.page ../var/runs/review/metrics_run

Writes index.html next to summary.json. No script, no external request except the two Google fonts."""
from __future__ import annotations

import html
import json
import sys
import shutil
from pathlib import Path

from .report import METRICS, fmt
from .paths import REVIEW

CSS = """
:root{--bg:#faf8ff;--card:#fff;--ink:#1f1633;--mute:#6b6280;--line:#e6e0f3;--accent:#6d3fd6;--accent2:#efe8ff;
--good:#1f7a4d;--bad:#b4233c;--na:#9a93ab}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15111f;--card:#1d1729;--ink:#ece6fb;
--mute:#a59cbd;--line:#2f2643;--accent:#a88bff;--accent2:#2a2140;--good:#5fd39a;--bad:#ff7a8f;--na:#7d7592}}
:root[data-theme="dark"]{--bg:#15111f;--card:#1d1729;--ink:#ece6fb;--mute:#a59cbd;--line:#2f2643;--accent:#a88bff;
--accent2:#2a2140;--good:#5fd39a;--bad:#ff7a8f;--na:#7d7592}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 "Inter",system-ui,sans-serif}
main{max-width:1180px;margin:0 auto;padding:28px 16px 60px}
h1{font:600 26px/1.2 "Fraunces",Georgia,serif;margin:0 0 6px}h2{font:600 18px/1.3 "Fraunces",Georgia,serif;margin:28px 0 10px}
.sub{color:var(--mute);margin:0 0 18px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}
.wrap{overflow-x:auto;border:1px solid var(--line);border-radius:12px;background:var(--card)}
table{border-collapse:collapse;width:100%;font-size:13.5px}th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{background:var(--accent2);font-weight:600;position:sticky;top:0}td.num{white-space:nowrap;font-variant-numeric:tabular-nums}
tr.sub td:nth-child(2){padding-left:26px;color:var(--mute)}td.id{color:var(--accent);font-weight:600}
.ci{color:var(--mute);font-size:12px}.n{color:var(--na);font-size:12px}.good{color:var(--good);font-weight:600}.bad{color:var(--bad);font-weight:600}
.na{color:var(--na)}.pill{display:inline-block;padding:1px 8px;border-radius:99px;background:var(--accent2);color:var(--accent);font-size:12px}
"""


def cell(m: dict, unit: str) -> str:
    if m["value"] is None:
        return f'<span class="na">n/a</span> <span class="n">n {m["n"]}</span>'
    ci = "" if m["lo"] is None else f' <span class="ci">[{fmt(m["lo"], unit)}, {fmt(m["hi"], unit)}]</span>'
    return f'{fmt(m["value"], unit)}{ci} <span class="n">n {m["n"]}</span>'


def diff_cell(p: dict, unit: str, better: str) -> str:
    if not p or p["diff"] is None:
        return '<span class="na">n/a</span>'
    pct = unit in ("share", "per line")
    k = 100 if pct else 1
    s = f'{k * p["diff"]:+.0f} pts' if pct else f'{p["diff"]:+.2f}'
    ci = "" if p["lo"] is None else f' <span class="ci">[{k * p["lo"]:+.{0 if pct else 2}f}, {k * p["hi"]:+.{0 if pct else 2}f}]</span>'
    cls = ""
    if p["lo"] is not None and better in ("higher", "lower") and (p["lo"] > 0 or p["hi"] < 0):
        first_better = (p["lo"] > 0) == (better == "higher")
        cls = "good" if first_better else "bad"
    return f'<span class="{cls}">{s}</span>{ci}'


def build(d: Path) -> Path:
    s = json.loads((d / "summary.json").read_text())
    agents = list(s["agents"])
    head = "".join(f"<th>{html.escape(g)}<br><span class='n'>all, {s['agents'][g]['calls']} calls</span></th>" for g in agents)
    head += "".join(f"<th>{html.escape(g)}<br><span class='n'>same {len(s['common_tasks'])} tasks</span></th>" for g in agents)
    if s.get("paired"):
        head += f"<th>{html.escape(agents[0])} minus {html.escape(agents[1])}<br><span class='n'>paired by task</span></th>"
    rows = []
    for mid, label, _, better, unit in METRICS:
        sub = label.startswith("  ")
        tds = [f'<td class="id">{mid}</td><td>{html.escape(label.strip())}</td><td><span class="pill">{better}</span></td>']
        tds += [f'<td class="num">{cell(s["agents"][g]["metrics"][mid], unit)}</td>' for g in agents]
        tds += [f'<td class="num">{cell(s["same_tasks"][g]["metrics"][mid], unit)}</td>' for g in agents]
        if s.get("paired"):
            tds.append(f'<td class="num">{diff_cell(s["paired"][mid], unit, better)}</td>')
        rows.append(f'<tr class="{"sub" if sub else ""}">{"".join(tds)}</tr>')
    skipped = "".join(f"<li>{html.escape(g)}: {len(v)} excluded by the world's validity check</li>" for g, v in s["skipped"].items() if v)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Conversational Metrics</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fraunces:wght@600&family=Inter:wght@400;600&display=swap">
<style>{CSS}</style></head><body><main>
<h1>Conversational metrics, {html.escape(s['world'])}, run {html.escape(s['tag'])}</h1>
<p class="sub">A stopwatch on the two clean voice tracks plus the simulator's own diary of what it said and why. No judge
model, never the agent's own speech detector. Built by <code>metrics/dwmetrics</code>.
<a href="definitions.html">Metric definitions and formulas</a>.</p>
<div class="card"><b>How to read it.</b> Each rate pools events over calls; the bracket is a 95% interval from resampling
calls. The last column compares the two agents on the tasks both ran, resampling tasks; green means the first agent is
reliably better, red reliably worse. <i>n</i> is the number of events, so a rate on n under 10 is a count, not a finding.
M9 is VideoFDB's timing metric on our own cue windows; vacuous continue-speaking windows (the agent was not talking) are
left out. Read the README in <code>metrics/</code> for every definition and source.</div>
<h2>All metrics</h2><div class="wrap"><table><thead><tr><th>id</th><th>metric</th><th>better</th>{head}</tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<h2>Calls left out</h2><ul>{skipped or '<li>none</li>'}</ul>
</main></body></html>"""
    out = d / "index.html"
    out.write_text(page)
    shutil.copyfile(Path(__file__).with_name("definitions.html"), d / "definitions.html")
    return out


if __name__ == "__main__":
    print(build(Path(sys.argv[1] if len(sys.argv) > 1 else str(REVIEW / "metrics_run"))))
