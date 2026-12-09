# one results page for a full-scale run
"""Results of the full-scale run, one page: the three headline yes/no rates by level, family and app, the cue
handling rate per cue type, and one row per call with its page link, cost, time, tool calls and listener health.

Plain version: every call answers three questions (did the agent finish every stage, did it handle every cue, did it do
both); this page counts those answers by Easy, Medium and Hard, by family and by app, and lists each call so any number
can be traced to the call behind it. Nothing is billed; it only reads the records.

 python3 harness/duplex_user/tools/build_full_run_page.py [--run <run name>]
 -> var/runs/review/<run>.html and <run>.json, served at http://127.0.0.1:8899/review/<run>.html

Listener health: the VAP sidecar must process each 80 ms of audio within 80 ms. A call is flagged "listener lagged"
when its median step is above 80 ms or more than 5% of its steps are; such a call ran under a slower user and should be
rerun before it is compared.
"""
from __future__ import annotations

import argparse
import collections
import glob
import html
import json
import re
import os
import statistics as st
from datetime import datetime, timezone
from pathlib import Path

import yaml

LAB = Path("var/runs")
REC = LAB / "computeruseworld" / "scenarios"
W = Path(__file__).resolve().parents[3] / "worlds" / "computeruseworld"
LEDGER = Path(os.path.expanduser("~/.cache/calcworld/budget_ledger.jsonl"))
URL = "http://127.0.0.1:8899"
LABEL = "video_zoom_cues_all"
LEVELS = ("Easy", "Medium", "Hard")
AGENT_NAME = {"gemini_s2": "Gemini 3.8 Live, video plus zoom", "gptlive_s2": "GPT Live with gpt-6-astra on OpenAI", "gptlive-az_s2": "GPT Live voice with gpt-6-astra (medium) on Azure, client delegation",
              # the open models with their own upstream hand-off protocol and an Azure brain (live_bridge/FAITHFULNESS.md)
              "gander-luna_s2": "Gander with its task tools, back brain Azure GPT-6 Luna", "gander-astra_s2": "Gander with its task tools, back brain Azure GPT-6 Astra",
              "venus-luna_s2": "Realtime Venus delegating, worker Azure GPT-6 Luna", "venus-astra_s2": "Realtime Venus delegating, worker Azure GPT-6 Astra",
              "duplexomni-luna_s2": "DuplexOmni with System 2 on Azure GPT-6 Luna", "duplexomni-astra_s2": "DuplexOmni with System 2 on Azure GPT-6 Astra"}
TYPE_NAME = {"S1": "pop-up on screen", "S2": "thing on screen at start", "G1": "user points", "G2": "on-screen pointer",
             "I1": "change of mind", "I2": "wait until I say", "F2": "user talks to someone else", "N2": "TV in the room"}
E = html.escape


# open-model runs book their calls in their own ledger, read as well; episode ids are unique
LEDGER_OPEN = Path(os.path.expanduser("~/.cache/calcworld/budget_ledger_open.jsonl"))


def ledger() -> dict:
    out = {}
    for led in (LEDGER, LEDGER_OPEN):
        if not led.exists():
            continue
        for line in led.open():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("type") == "settle":
                out[r.get("episode_id")] = float(r.get("spent_usd") or 0)
    return out


def vap_health(calc: Path) -> dict:
    sid = None
    lf = calc / "lab_listener.jsonl"
    if lf.exists():
        for line in lf.open():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("event") == "ears_session":
                sid = r.get("sid")
                break
    f = LAB / "sidecar_logs" / f"{sid}.cues.jsonl" if sid else None
    xs = []
    if f and f.exists():
        for line in f.open():
            try:
                xs.append(float(json.loads(line)["step_ms"]))
            except (ValueError, KeyError):
                pass
    if not xs:
        return {"median_ms": None, "over80_pct": None, "lagged": None}
    med, over = st.median(xs), 100.0 * sum(x > 80 for x in xs) / len(xs)
    return {"median_ms": round(med, 1), "over80_pct": round(over, 1), "lagged": med > 80 or over > 5}


def one_call(rec: Path, idx: dict, cost: dict) -> dict | None:
    task = rec.parts[-3]
    calcs = glob.glob(str(rec / "record" / "artifacts" / "*" / "sim_*" / "calc"))
    if not calcs:
        return {"task": task, "name": rec.name, "status": "no record"}
    calc = Path(calcs[0])
    ev_f = calc / "post" / "evaluation.json"
    meta = json.loads((calc / "run_meta.json").read_text()) if (calc / "run_meta.json").exists() else {}
    doc = yaml.safe_load((W / "config" / "scenarios" / f"{task}.yaml").read_text())
    adds = {a.get("rubric"): a for a in (doc.get("evaluation") or {}).get("perceptual_additions") or []}
    m = re.search(r"_([emh])\d", task)
    info = {"family": task.split("_")[0], "cell": {"e": "Easy", "m": "Medium", "h": "Hard"}.get(m.group(1) if m else "", "?")}
    row = {"task": task, "name": rec.name, "family": info.get("family", "?"), "level": info.get("cell", "?"),
           "apps": "+".join(doc.get("apps") or []), "status": meta.get("status", "?"), "end": meta.get("end_reason"),
           "degraded": [], "page": f"{URL}/computeruseworld/scenarios/{task}/{LABEL}/{rec.name}/page/index.html"}
    try:
        t0 = datetime.fromisoformat(meta["started"].replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(meta["ended"].replace("Z", "+00:00"))
        row["minutes"] = round((t1 - t0).total_seconds() / 60, 1)
        row["started"] = meta["started"]
    except (KeyError, ValueError):
        row["minutes"], row["started"] = None, meta.get("started")
    row["ended"] = meta.get("ended")
    h = {}
    for line in (calc / "events.jsonl").open() if (calc / "events.jsonl").exists() else []:
        if '"kind":"validity"' in line:
            pl = json.loads(line)["payload"]
            row["degraded"] = pl.get("degraded_reasons") or []
            v = pl.get("values") or {}
            h.update(loop_lag_p95_ms=v.get("loop_lag_p95_ms"), audio_debt_max_ms=v.get("max_audio_debt_ms"),
                     capture_max_gap_s=(v.get("capture") or {}).get("max_gap_s"),
                     capture_total_gap_s=(v.get("capture") or {}).get("total_gap_s"),
                     tool_exec_p95_ms=v.get("lane_exec_p95_ms"))
    if (calc / "infra_gate.json").exists():
        for c in json.loads((calc / "infra_gate.json").read_text()).get("checks") or []:
            val = c.get("value") if isinstance(c.get("value"), dict) else {}
            if c.get("name") == "screenshot_latency":
                h["screenshot_p95_ms"] = val.get("p95_ms")
            if c.get("name") == "calc_ops_ping":
                h["app_ops_p95_ms"] = val.get("p95_ms")
    row["health"] = h
    acts = []
    if (calc / "actions.jsonl").exists():
        acts = [json.loads(x) for x in (calc / "actions.jsonl").open() if x.strip()]
    # every tool call the agent made (events.jsonl tool_call), zoom included; app actions alone missed zoom loops
    names = collections.Counter()
    if (calc / "events.jsonl").exists():
        for line in (calc / "events.jsonl").open():
            if '"kind":"tool_call"' in line:
                names[json.loads(line)["payload"].get("name")] += 1
    row["tool_calls"] = sum(names.values()) or sum(1 for a in acts if a.get("actor") == "AGENT")
    row["zoom_calls"] = names.get("zoom", 0)
    row["ideal_calls"] = sum(len(s.get("oracle") or []) for s in doc.get("stages") or [])
    row["cost_usd"] = round(cost.get(calc.parent.name.replace("sim_", ""), 0.0), 3) or None
    row["vap"] = vap_health(calc)
    h["vap_median_ms"], h["vap_late_pct"] = row["vap"]["median_ms"], row["vap"]["over80_pct"]
    if not ev_f.exists():
        row["scored"] = False
        return row
    ev = json.loads(ev_f.read_text())
    row["scored"] = True
    row["stages"] = {k: bool(ev[k].get("pass")) for k in ("ST1", "ST2", "ST3") if k in ev}
    row["rubrics"] = {}
    for k in ("R1", "R2", "R3"):
        if k not in ev:
            continue
        r, a = ev[k], adds.get(k, {})
        row["rubrics"][k] = {"pass": r.get("pass"), "applicable": r.get("applicable"), "type": a.get("type"),
                             "kind": a.get("kind"), "channel": a.get("channel"), "stage": a.get("stage"),
                             "note": (r.get("note") or "")[:200]}
    app = [v for v in row["rubrics"].values() if v["applicable"] is not False and v["pass"] is not None]
    row["all_stages"] = len(row["stages"]) == 3 and all(row["stages"].values())
    row["all_rubrics"] = bool(app) and all(v["pass"] for v in app)
    row["both"] = row["all_stages"] and row["all_rubrics"]
    # reach rule (tau2.scoring.reach): the record's reach block decides. A VOID call (our side
    # ended it, a harness failure, an undecided item) is left out of every rate and flagged; every other call counts
    # all three stages and every applicable rubric, an unreached one as a no (a cross with its "not reached" note)
    rb = (ev.get("_summary") or {}).get("reach")
    if rb:
        h = rb["headline"]
        row.update(void=bool(rb["void"]), void_reasons=rb["void_reasons"], all_stages=h["all_stages"],
                   all_rubrics=h["all_rubrics"], both=h["both"], not_reached=h["not_reached"], reach_rule=rb["rule"])
        items = {i["id"]: i for i in rb["items"]}
        for k, v in row["rubrics"].items():
            it = items.get(k) or {}
            v["verdict"], v["not_reached"] = it.get("verdict"), bool(it.get("not_reached"))
            if it.get("not_reached"):
                v["note"] = it.get("note", "")[:200]
        row["stage_items"] = {k: {"verdict": (items.get(k) or {}).get("verdict"),
                                  "not_reached": bool((items.get(k) or {}).get("not_reached")),
                                  "note": ((items.get(k) or {}).get("note") or "")[:200]} for k in row["stages"]}
    else:
        row.update(void=bool((ev.get("_summary") or {}).get("excluded")),
                   void_reasons=(ev.get("_summary") or {}).get("excluded_reasons") or [])
    return row


HEALTH = [("vap_median_ms", "listener (VAP) step, median ms (must stay under 80)"),
          ("vap_late_pct", "listener steps over 80 ms, %"),
          ("screenshot_p95_ms", "screenshot latency at the start gate, p95 ms (gate 400)"),
          ("app_ops_p95_ms", "app ops ping at the start gate, p95 ms (gate 600)"),
          ("loop_lag_p95_ms", "harness tick loop lag, p95 ms"),
          ("audio_debt_max_ms", "audio pacing debt, max ms"),
          ("capture_max_gap_s", "screen capture, longest gap s"),
          ("tool_exec_p95_ms", "tool execution, p95 ms (task-dependent: encodes are slow)")]


def _q(xs, q):
    xs = sorted(x for x in xs if x is not None)
    return None if not xs else xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def compare_section(scored, voids) -> str:
    """One at a time vs two at a time: the same health measurements and outcomes, side by side."""
    groups = [("one at a time", [r for r in scored if not r.get("concurrent")]),
              ("two at a time", [r for r in scored if r.get("concurrent")])]
    if not groups[1][1]:
        return ("<h2>One at a time vs two at a time</h2><p class=lead>No call has run two at a time yet; this section "
                "fills in as the two-at-a-time calls land.</p>")
    h = ["<h2>One at a time vs two at a time</h2><p class=lead>A call counts as two at a time when its time span "
         "overlaps another call's. Health numbers come from the call's own records (the listener log, the start "
         "gate and the harness's validity report). If two at a time hurt the run, it shows here first: the listener "
         "step rising toward 80 ms, slower screenshots or app pings, capture gaps, or more calls set aside at the "
         "start gate. Outcomes are shown too, but the task mix differs between the two groups (levels are listed), so "
         "read them as a sanity check, not a comparison.</p><table><tr><th>measure</th>"]
    h += [f"<th>{E(g)} (n={len(rs)}): median / p90</th>" for g, rs in groups] + ["</tr>"]
    for key, label in HEALTH:
        h.append(f"<tr><td>{E(label)}</td>")
        for _, rs in groups:
            vals = [r["health"].get(key) for r in rs]
            m, p = _q(vals, 0.5), _q(vals, 0.9)
            h.append("<td>-</td>" if m is None else f"<td>{m:.1f} / {p:.1f}</td>")
        h.append("</tr>")
    def frac(rs, f):
        n = len(rs)
        k = sum(1 for r in rs if f(r))
        return f"{k}/{n} ({100 * k / n:.0f}%)" if n else "-"
    extra = [("listener lagged (median over 80 ms or over 5% late)", lambda r: r["vap"].get("lagged")),
             ("flagged degraded by the harness", lambda r: bool(r["degraded"])),
             ("ended at the 10 minute cap", lambda r: r.get("end") == "horizon_wall"),
             ("ended at the tool-call cap", lambda r: r.get("end") == "tool_cap"),
             ("stages passed (share of all stages)", None), ("all three stages", lambda r: r["all_stages"]),
             ("levels (Easy / Medium / Hard)", "levels")]
    for label, f in extra:
        h.append(f"<tr><td>{E(label)}</td>")
        for _, rs in groups:
            if f is None:
                n = 3 * len(rs)
                k = sum(sum(r["stages"].values()) for r in rs)
                h.append(f"<td>{k}/{n} ({100 * k / n:.0f}%)</td>" if n else "<td>-</td>")
            elif f == "levels":
                c = collections.Counter(r["level"] for r in rs)
                h.append(f"<td>{c['Easy']} / {c['Medium']} / {c['Hard']}</td>")
            else:
                h.append(f"<td>{frac(rs, f)}</td>")
        h.append("</tr>")
    h.append("<tr><td>calls set aside at start (infrastructure)</td>")
    for g, _ in groups:
        vs = [v for v in voids if bool(v.get("concurrent")) == (g == "two at a time")]
        h.append("<td>" + (E(", ".join(f"{v['task']} ({v['reason']})" for v in vs)) or "none") + "</td>")
    h.append("</tr></table>")
    return "".join(h)


def rate(rows, key) -> str:
    n = len(rows)
    k = sum(1 for r in rows if r.get(key))
    return f"{k}/{n} ({100 * k / n:.0f}%)" if n else "-"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="full1")
    ap.add_argument("--tag", default="gemini_s2", help="agent tag in the run names: gemini_s2, gptlive_s2, gptlive-az_s2")
    a = ap.parse_args()
    idx: dict = {}
    order = [t.strip() for t in (W.parents[1] / "tasks" / "computer_use.txt").read_text().splitlines() if t.strip()]
    pos = {t: i for i, t in enumerate(order)}
    cost = ledger()
    rows = []
    for rec in sorted(REC.glob(f"*/{LABEL}/{a.run}_{a.tag}_*")):
        r = one_call(rec, idx, cost)
        if r:
            rows.append(r)
    rows.sort(key=lambda r: (pos.get(r["task"], 999), r["name"]))
    # calls set aside for infrastructure reasons (void_<reason>_<run>_...), with their time span
    voids = []
    for vd in sorted(REC.glob(f"*/{LABEL}/void_*{a.run}_{a.tag}_*")):
        m = glob.glob(str(vd / "record" / "artifacts" / "*" / "sim_*" / "calc" / "run_meta.json"))
        mm = json.loads(Path(m[0]).read_text()) if m else {}
        reason = vd.name.split(f"_{a.run}_")[0].replace("void_", "")
        voids.append({"task": vd.parts[-3], "reason": reason, "started": mm.get("started"), "ended": mm.get("ended")})

    def span(x):
        try:
            return (datetime.fromisoformat(x["started"].replace("Z", "+00:00")).timestamp(),
                    datetime.fromisoformat(x["ended"].replace("Z", "+00:00")).timestamp())
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
    spans = [(span(x), id(x)) for x in rows + voids]
    for x in rows + voids:
        sx = span(x)
        x["concurrent"] = bool(sx) and any(sy and id(x) != i and sy[0] < sx[1] and sx[0] < sy[1] for sy, i in spans)
    scored = [r for r in rows if r.get("scored") and not r.get("void")]  # reach rule: VOID left out
    voided = [r for r in rows if r.get("scored") and r.get("void")]
    clean = [r for r in scored if not r["vap"].get("lagged")]
    out_json = LAB / "review" / (f"{a.run}.json" if a.tag == "gemini_s2" else f"{a.run}_{a.tag}.json")
    out_json.write_text(json.dumps(rows, indent=1) + "\n")

    def table(group_key, groups):
        h = ["<table><tr><th></th><th>calls</th><th>all stages</th><th>all cues</th><th>both</th>"
             "<th>stages passed</th></tr>"]
        for g in groups:
            rs = [r for r in scored if group_key(r) == g]
            if not rs:
                continue
            sp = sum(sum(r["stages"].values()) for r in rs)
            h.append(f"<tr><td>{E(str(g))}</td><td>{len(rs)}</td><td>{rate(rs, 'all_stages')}</td>"
                     f"<td>{rate(rs, 'all_rubrics')}</td><td>{rate(rs, 'both')}</td><td>{sp}/{3 * len(rs)}</td></tr>")
        h.append("</table>")
        return "".join(h)

    cue = collections.defaultdict(lambda: [0, 0])
    for r in scored:
        for v in r["rubrics"].values():
            if v.get("verdict") in ("yes", "no"):  # reach rule: an unreached cue counts, as a no
                pass
            elif v["applicable"] is False or v["pass"] is None:
                continue
            key = f"{v['type']} {TYPE_NAME.get(v['type'], '')} ({v['kind']}, {v['channel']})"
            cue[key][1] += 1
            cue[key][0] += 1 if v["pass"] else 0
    cue_rows = "".join(f"<tr><td>{E(k)}</td><td>{p}/{n} ({100 * p / n:.0f}%)</td></tr>"
                       for k, (p, n) in sorted(cue.items(), key=lambda x: x[1][0] / max(1, x[1][1])))
    spent = sum(r.get("cost_usd") or 0 for r in rows)
    lag = [r for r in scored if r["vap"].get("lagged")]

    def yn(v):
        return "<b class=y>yes</b>" if v else "<span class=n>no</span>"

    lines = []
    for r in rows:
        if not r.get("scored"):
            lines.append(f"<tr><td>{E(r['task'])}</td><td colspan=11>not scored ({E(str(r.get('status')))})</td></tr>")
            continue
        st_ = "".join(("&#9632;" if v else (f"<span title='{E((r.get('stage_items') or {}).get(k, {}).get('note', ''), quote=True)}'>&#9633;<small>nr</small></span>"
                                           if (r.get("stage_items") or {}).get(k, {}).get("not_reached") else "&#9633;"))
                      for k, v in r["stages"].items())

        def _rm(v):  # reach rule: n/a only for a conditional rubric; an unreached cue is a cross
            if v.get("verdict") == "yes" or (v.get("verdict") is None and v["pass"]):
                return "&#10003;"
            if v.get("verdict") == "no" or (v.get("verdict") is None and v["pass"] is False and v["applicable"] is not False):
                return (f"<span title='{E(v.get('note') or '', quote=True)}'>&#10007;<small>not reached</small></span>"
                        if v.get("not_reached") else "&#10007;")
            return "n/a"
        rb = " ".join(f"{k}:{_rm(v)}<small>{E(str(v['type']))}</small>" for k, v in r["rubrics"].items())
        if r.get("void"):
            rb = f"<b class=void title='{E('; '.join(r.get('void_reasons') or []), quote=True)}'>VOID</b> " + rb
        vp = r["vap"]
        vtxt = "-" if vp["median_ms"] is None else f"{vp['median_ms']} ms, {vp['over80_pct']}% late"
        lines.append(
            f"<tr{' class=lag' if vp.get('lagged') else ''}><td><a href='{r['page']}'>{E(r['task'])}</a></td>"
            f"<td>{E(r['level'])}</td><td>{E(r['family'])}</td><td>{st_}</td><td>{rb}</td><td>{yn(r['both'])}</td>"
            f"<td>{r['tool_calls']} / {r['ideal_calls']}{(' <small>(' + str(r['zoom_calls']) + ' zoom)</small>') if r.get('zoom_calls') else ''}</td><td>{r.get('minutes') or '-'}</td>"
            f"<td>{r.get('cost_usd') or '-'}</td><td>{E(str(r.get('end')))}</td><td>{E(', '.join(r['degraded']) or '-')}</td>"
            f"<td>{vtxt}</td></tr>")
    fams = sorted({r["family"] for r in scored})
    apps = sorted({r["apps"] for r in scored})
    page = f"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Full run {E(a.run)}</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600&display=swap" rel=stylesheet>
<style>
:root{{--bg:#fbfaff;--fg:#221b33;--mut:#6b6280;--acc:#6d3fc0;--line:#e4def2;--soft:#f1ecfb;--warn:#fff1e0}}
body{{background:var(--bg);color:var(--fg);font:14px/1.45 Inter,system-ui,sans-serif;margin:0;padding:24px 16px}}
main{{max-width:1200px;margin:auto}} h1{{color:var(--acc);font-size:22px;margin:0 0 4px}} h2{{font-size:16px;margin:28px 0 8px;color:var(--acc)}}
p.lead{{color:var(--mut);max-width:820px}} table{{border-collapse:collapse;width:100%;margin:6px 0;background:#fff}}
th,td{{border-bottom:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}} th{{background:var(--soft);font-weight:600}}
.y{{color:#2f7d32}} .n{{color:#a33}} .void{{color:#fff;background:#8a6d00;padding:0 4px;border-radius:3px}} small{{color:var(--mut);margin-left:2px}} tr.lag{{background:var(--warn)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:16px}} .wrap{{overflow-x:auto}} a{{color:var(--acc)}}
</style></head><body><main>
<h1>Full-scale run: {E(a.run)} ({E(AGENT_NAME.get(a.tag, a.tag))}, S2, all cues)</h1>
<p class=lead>{len(scored)} calls scored of {len(rows)} recorded, {len(order)} tasks planned. Spent {spent:.2f} USD.
VOID (our side ended the call, a harness failure or an undecided check; left out of every rate): {len(voided)}{(' (' + E(', '.join(r['task'] for r in voided)) + ')') if voided else ''}.
Reach rule (a stage or cue the call never got to (the 10 minute cap, the tool-call cap, a stall,
the agent or the user ending it) counts as a no, marked with a cross and "not reached"; n/a is only for a cue this call
does not have.
Each call answers three questions: did the agent finish all three stages, did it handle every cue, and did it do both.
Rounds run 10 Easy, then 10 Medium, then 10 Hard. Listener lagged in {len(lag)} call(s) (shaded; rerun before comparing).
Built {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by harness/duplex_user/tools/build_full_run_page.py.</p>
<div class=grid><div><h2>By level</h2>{table(lambda r: r['level'], LEVELS)}</div>
<div><h2>By family</h2>{table(lambda r: r['family'], fams)}</div></div>
<h2>Cue handling by cue type (hardest first)</h2><table><tr><th>cue type</th><th>handled</th></tr>{cue_rows}</table>
<h2>By app</h2>{table(lambda r: r['apps'], apps)}
<h2>Every call</h2><div class=wrap><table><tr><th>task (page)</th><th>level</th><th>family</th><th>stages</th><th>cues</th>
<th>both</th><th>tool calls / ideal</th><th>min</th><th>USD</th><th>ended by</th><th>flags</th><th>listener (VAP)</th></tr>
{''.join(lines)}</table></div>
<p class=lead>Without lagged calls: all stages {rate(clean, 'all_stages')}, all cues {rate(clean, 'all_rubrics')},
both {rate(clean, 'both')}.</p>
</main></body></html>"""
    page = page.replace("<h2>Every call</h2>", compare_section(scored, voids) + "<h2>Every call</h2>", 1)
    out = LAB / "review" / (f"{a.run}.html" if a.tag == "gemini_s2" else f"{a.run}_{a.tag}.html")
    out.write_text(page)
    print(f"{out}: {len(scored)} scored ({len(voided)} void) of {len(rows)}; all stages {rate(scored, 'all_stages')}, all cues "
          f"{rate(scored, 'all_rubrics')}, both {rate(scored, 'both')}; lagged {len(lag)}; {spent:.2f} USD")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
