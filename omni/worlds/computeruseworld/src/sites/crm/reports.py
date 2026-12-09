# Quoralis CRM reports: pipeline by stage, forecast, won and lost, activity, lead sources, open deals; SVG charts and CSV
"""Reports.

Plain words: six standard sales reports, each a table with a chart drawn on the server (every number on the chart is
real text), filters for owner, territory and period, and a CSV download of exactly the table shown.
"""
import datetime as dt

from sitekit.app import download
from sitekit import charts
from sitekit.html import esc, fdate, field, select, csv_bytes, plural, parse_date
from core import (app, page, usd, usd_short, stage_badge, sellers, user, who, today, now_iso, actor, quarter_of, quarter_bounds, OPEN_STAGES, ALL_STAGES)

REPORTS = [("pipeline", "Pipeline by stage", "Open deals by stage: count, value and weighted value, with closed deals in the period."),
           ("forecast", "Forecast by month", "Expected closings by month: won so far, commit (Negotiation) and best case (Proposal)."),
           ("won-lost", "Won and lost", "Deals closed each month, won against lost, with the win rate and the reasons for losing."),
           ("activity", "Activity by rep", "Calls, emails, meetings, site visits and notes logged by each person."),
           ("sources", "Lead sources", "Where deals come from, how much they are worth and how often they are won."),
           ("open-deals", "Open deals", "Every open deal, largest first, with its stage, close date and next step."),
           ("leads", "Lead conversion", "Leads by source: how many came in, are being worked, converted or disqualified, and the conversion rate.")]


def _scope(req, default="this_quarter"):
    """The filters every report shares: owner, territory, and a period of close dates."""
    db = req.db
    where, args = [], []
    owner, terr = req.arg("owner"), req.arg("territory")
    if owner:
        where.append("d.owner_id = ?")
        args.append(owner)
    if terr:
        where.append("a.territory = ?")
        args.append(terr)
    period = req.arg("period") or default
    td = today(db)
    q = quarter_of(td)
    if period == "this_quarter":
        p0, p1 = quarter_bounds(q)
    elif period == "last_quarter":
        p0, _ = quarter_bounds(q)
        p0, p1 = quarter_bounds(quarter_of(p0 - dt.timedelta(days=1)))
    elif period == "this_year":
        p0, p1 = dt.date(td.year, 1, 1), dt.date(td.year, 12, 31)
    elif period == "last_12":
        p0, p1 = (td.replace(day=1) - dt.timedelta(days=330)).replace(day=1), td
    elif period == "custom":
        p0, p1 = parse_date(req.arg("from")) or dt.date(td.year, 1, 1), parse_date(req.arg("to")) or td
    else:
        p0, p1 = quarter_bounds(q)
    return where, args, p0, p1, period


def _filters(req, action, with_period=True, default="this_quarter"):
    db = req.db
    periods = [("this_quarter", "This quarter"), ("last_quarter", "Last quarter"), ("this_year", "This year"), ("last_12", "Last 12 months"), ("custom", "Custom dates")]
    return '<form class="filterbar noprint" method="get" action="%s">%s%s%s%s%s<div class="field"><button class="btn primary" type="submit">Run report</button></div></form>' % (
        esc(action), select("Owner", "owner", [(u["id"], u["name"]) for u in sellers(db)], req.arg("owner"), blank="Everyone"),
        select("Territory", "territory", [r["name"] for r in db.q("SELECT name FROM territories ORDER BY name")], req.arg("territory"), blank="All territories"),
        select("Period", "period", periods, req.arg("period") or default) if with_period else "",
        field("From", "from", req.arg("from"), type_="date") if with_period else "", field("To", "to", req.arg("to"), type_="date") if with_period else "")


def _head(req, key, sub):
    title = next(t for k, t, _ in REPORTS if k == key)
    exp = "/reports/%s.csv" % key + (("?" + req.query_string) if req.query_string else "")
    return title, ('<div class="pagehead"><div><div class="crumbs"><a href="/reports">Reports</a></div><h1>%s</h1><div class="sub">%s</div></div>'
                   '<div class="actions noprint"><a class="btn" href="%s">Export CSV</a><a class="btn" href="#" data-print>Print</a></div></div>') % (esc(title), sub, esc(exp))


def _csv(req, key, header, rows):
    req.db.log(actor(req), "report.exported", None, key, {"report": key, "rows": len(rows), "query": req.query_string})
    return download(csv_bytes(header, rows), "text/csv; charset=utf-8", "%s-%s.csv" % (key, today(req.db).isoformat()))


@app.get("/reports")
def reports(req):
    cards = "".join('<a class="card" href="/reports/%s"><h2>%s</h2><p class="muted" style="margin:0">%s</p></a>' % (k, esc(t), esc(d)) for k, t, d in REPORTS)
    return page(req, "Reports", '<div class="pagehead"><div><h1>Reports</h1><div class="sub">Standard reports for %s</div></div></div><div class="grid3 report-list">%s</div><p class="muted">Need every record rather than a report? <a href="/settings/export">Start a data export</a>.</p>' % (
        esc(req.db.val("SELECT name FROM org WHERE id = 1")), cards), active="reports")


# section: pipeline by stage
def pipeline_rows(db, where, args, p0, p1):
    w = (" AND " + " AND ".join(where)) if where else ""
    rows = []
    for s in ALL_STAGES:
        if s in OPEN_STAGES:
            r = db.q1("SELECT COUNT(*) AS n, IFNULL(SUM(d.amount), 0) AS v, IFNULL(SUM(d.amount * d.probability / 100.0), 0) AS wv FROM deals d JOIN accounts a ON a.id = d.account_id "
                      "WHERE d.stage = ?" + w, [s] + args)
        else:
            r = db.q1("SELECT COUNT(*) AS n, IFNULL(SUM(d.amount), 0) AS v, IFNULL(SUM(d.amount * d.probability / 100.0), 0) AS wv FROM deals d JOIN accounts a ON a.id = d.account_id "
                      "WHERE d.stage = ? AND d.close_date >= ? AND d.close_date <= ?" + w, [s, p0.isoformat(), p1.isoformat()] + args)
        rows.append({"stage": s, "deals": r["n"], "value": int(r["v"]), "weighted": int(round(r["wv"])), "avg": int(round(r["v"] / r["n"])) if r["n"] else 0})
    return rows


@app.get("/reports/pipeline")
def r_pipeline(req):
    db = req.db
    where, args, p0, p1, _ = _scope(req)
    rows = pipeline_rows(db, where, args, p0, p1)
    openr = [r for r in rows if r["stage"] in OPEN_STAGES]
    title, head = _head(req, "pipeline", "Open deals today; closed deals with a close date from %s to %s" % (fdate(p0), fdate(p1)))
    chart = charts.columns([r["stage"] for r in openr], [[r["value"] for r in openr], [r["weighted"] for r in openr]], names=["Value", "Weighted"],
                           fmt=usd_short, title="Open pipeline value by stage", height=300)
    trs = "".join('<tr><td>%s</td><td class="num">%d</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td></tr>' % (
        stage_badge(db, r["stage"]), r["deals"], usd(r["value"]), usd(r["weighted"]), usd(r["avg"])) for r in rows)
    tot_n = sum(r["deals"] for r in openr)
    body = head + _filters(req, "/reports/pipeline") + """<div class="grid2"><div class="card"><h2>Open pipeline by stage</h2>%s</div><div class="card"><h2>Summary</h2>
<div class="tablewrap"><table class="data"><thead><tr><th>Stage</th><th class="num">Deals</th><th class="num">Value</th><th class="num">Weighted</th><th class="num">Average deal</th></tr></thead><tbody>%s</tbody>
<tfoot><tr><td>Open total</td><td class="num">%d</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td></tr></tfoot></table></div></div></div>""" % (
        chart, trs, tot_n, usd(sum(r["value"] for r in openr)), usd(sum(r["weighted"] for r in openr)), usd(sum(r["value"] for r in openr) / tot_n if tot_n else 0))
    return page(req, title, body, active="reports")


@app.get("/reports/pipeline.csv")
def r_pipeline_csv(req):
    where, args, p0, p1, _ = _scope(req)
    rows = pipeline_rows(req.db, where, args, p0, p1)
    return _csv(req, "pipeline", ["Stage", "Deals", "Value", "Weighted", "Average deal"], [[r["stage"], r["deals"], r["value"], r["weighted"], r["avg"]] for r in rows])


# section: forecast
def forecast_rows(db, where, args, months=6):
    td = today(db)
    w = (" AND " + " AND ".join(where)) if where else ""
    out = []
    m = td.replace(day=1)
    for _ in range(months):
        nxt = (m + dt.timedelta(days=32)).replace(day=1)
        rng = [m.isoformat(), (nxt - dt.timedelta(days=1)).isoformat()]
        won = db.val("SELECT IFNULL(SUM(d.amount),0) FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage = 'Closed won' AND d.close_date BETWEEN ? AND ?" + w, rng + args, 0)
        commit = db.val("SELECT IFNULL(SUM(d.amount),0) FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage = 'Negotiation' AND d.close_date BETWEEN ? AND ?" + w, rng + args, 0)
        best = db.val("SELECT IFNULL(SUM(d.amount),0) FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage = 'Proposal' AND d.close_date BETWEEN ? AND ?" + w, rng + args, 0)
        pipe = db.val("SELECT IFNULL(SUM(d.amount),0) FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage IN ('Qualified','Discovery') AND d.close_date BETWEEN ? AND ?" + w, rng + args, 0)
        weighted = db.val("SELECT IFNULL(SUM(d.amount * d.probability / 100.0),0) FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage IN ('Qualified','Discovery','Proposal','Negotiation') AND d.close_date BETWEEN ? AND ?" + w, rng + args, 0)
        out.append({"month": m.strftime("%b %Y"), "won": int(won), "commit": int(commit), "best_case": int(best), "pipeline": int(pipe), "weighted": int(round(weighted))})
        m = nxt
    return out


@app.get("/reports/forecast")
def r_forecast(req):
    db = req.db
    where, args, _, _, _ = _scope(req)
    rows = forecast_rows(db, where, args)
    title, head = _head(req, "forecast", "The next six months by close date. Overdue open deals are not counted until their close date is moved.")
    chart = charts.columns([r["month"] for r in rows], [[r["won"] for r in rows], [r["commit"] for r in rows], [r["best_case"] for r in rows]],
                           names=["Won", "Commit", "Best case"], fmt=usd_short, stacked=True, title="Forecast by month", height=320,
                           colors=["#1e9e64", "#e08a1e", "#7a5af0"])
    q = quarter_of(today(db))
    quota_where = "WHERE quarter = ?" + (" AND user_id = ?" if req.arg("owner") else "")
    quota = db.val("SELECT IFNULL(SUM(amount),0) FROM quotas " + quota_where, [q] + ([req.arg("owner")] if req.arg("owner") else []), 0)
    qs, qe = quarter_bounds(q)
    w = (" AND " + " AND ".join(where)) if where else ""
    won_q = db.val("SELECT IFNULL(SUM(d.amount),0) FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage = 'Closed won' AND d.close_date BETWEEN ? AND ?" + w,
                   [qs.isoformat(), qe.isoformat()] + args, 0)
    trs = "".join('<tr><td>%s</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td></tr>' % (
        esc(r["month"]), usd(r["won"]), usd(r["commit"]), usd(r["best_case"]), usd(r["pipeline"]), usd(r["weighted"])) for r in rows)
    pct = (100.0 * won_q / quota) if quota else 0
    body = head + _filters(req, "/reports/forecast", with_period=False) + """<div class="kpis"><div class="kpi"><div class="k">%s quota%s</div><div class="v">%s</div></div><div class="kpi"><div class="k">Won this quarter</div><div class="v">%s</div><div class="bar"><span style="width:%d%%"></span></div><div class="s">%d%% of quota</div></div>
<div class="kpi"><div class="k">Commit this quarter</div><div class="v">%s</div></div><div class="kpi"><div class="k">Gap to quota</div><div class="v">%s</div></div></div>
<div class="card"><h2>Forecast by month</h2>%s</div><div class="tablewrap"><table class="data"><thead><tr><th>Month</th><th class="num">Won</th><th class="num">Commit</th><th class="num">Best case</th><th class="num">Early pipeline</th><th class="num">Weighted open</th></tr></thead><tbody>%s</tbody></table></div>""" % (
        esc(q.replace("-", " ")), " (team)" if not req.arg("owner") else "", usd(quota), usd(won_q), min(100, int(pct)), int(round(pct)),
        usd(sum(r["commit"] for r in rows[:3 - (today(db).month - 1) % 3])), usd(max(0, quota - won_q)), chart, trs)
    return page(req, title, body, active="reports")


@app.get("/reports/forecast.csv")
def r_forecast_csv(req):
    where, args, _, _, _ = _scope(req)
    rows = forecast_rows(req.db, where, args)
    return _csv(req, "forecast", ["Month", "Won", "Commit", "Best case", "Early pipeline", "Weighted open"],
                [[r["month"], r["won"], r["commit"], r["best_case"], r["pipeline"], r["weighted"]] for r in rows])


# section: won and lost
def wonlost_rows(db, where, args, p0, p1):
    w = (" AND " + " AND ".join(where)) if where else ""
    out = []
    m = p0.replace(day=1)
    while m <= p1:
        nxt = (m + dt.timedelta(days=32)).replace(day=1)
        rng = [max(m, p0).isoformat(), min(nxt - dt.timedelta(days=1), p1).isoformat()]
        r = db.q1("SELECT SUM(CASE WHEN d.stage = 'Closed won' THEN 1 ELSE 0 END) AS wn, SUM(CASE WHEN d.stage = 'Closed won' THEN d.amount ELSE 0 END) AS wv, "
                  "SUM(CASE WHEN d.stage = 'Closed lost' THEN 1 ELSE 0 END) AS ln, SUM(CASE WHEN d.stage = 'Closed lost' THEN d.amount ELSE 0 END) AS lv "
                  "FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage IN ('Closed won','Closed lost') AND d.close_date BETWEEN ? AND ?" + w, rng + args)
        wn, ln = r["wn"] or 0, r["ln"] or 0
        out.append({"month": m.strftime("%b %Y"), "won": wn, "won_value": int(r["wv"] or 0), "lost": ln, "lost_value": int(r["lv"] or 0),
                    "win_rate": round(100.0 * wn / (wn + ln)) if wn + ln else 0})
        m = nxt
    return out


@app.get("/reports/won-lost")
def r_wonlost(req):
    db = req.db
    where, args, p0, p1, period = _scope(req, "last_12")
    rows = wonlost_rows(db, where, args, p0, p1)
    title, head = _head(req, "won-lost", "Deals closed from %s to %s" % (fdate(p0), fdate(p1)))
    chart = charts.lines([r["month"] for r in rows], [[r["won_value"] for r in rows], [r["lost_value"] for r in rows]], names=["Won", "Lost"], fmt=usd_short,
                         title="Won and lost value by month", colors=["#1e9e64", "#c4453b"], height=300)
    w = (" AND " + " AND ".join(where)) if where else ""
    reasons = db.q("SELECT d.lost_reason AS r, COUNT(*) AS n, SUM(d.amount) AS v FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage = 'Closed lost' AND d.close_date BETWEEN ? AND ?" + w +
                   " GROUP BY d.lost_reason ORDER BY n DESC", [p0.isoformat(), p1.isoformat()] + args)
    donut = charts.donut([r["r"] or "Not given" for r in reasons], [r["n"] for r in reasons], fmt=lambda v: plural(v, "deal"), title="Lost reasons",
                         center_value=str(sum(r["n"] for r in reasons)), center_label="deals lost") if reasons else '<p class="muted">No lost deals in this period.</p>'
    trs = "".join('<tr><td>%s</td><td class="num">%d</td><td class="num">%s</td><td class="num">%d</td><td class="num">%s</td><td class="num">%d%%</td></tr>' % (
        esc(r["month"]), r["won"], usd(r["won_value"]), r["lost"], usd(r["lost_value"]), r["win_rate"]) for r in rows)
    tw, tl = sum(r["won"] for r in rows), sum(r["lost"] for r in rows)
    body = head + _filters(req, "/reports/won-lost", default="last_12") + """<div class="grid2"><div class="card"><h2>Won and lost by month</h2>%s</div><div class="card"><h2>Why deals were lost</h2>%s</div></div>
<div class="tablewrap"><table class="data"><thead><tr><th>Month</th><th class="num">Won</th><th class="num">Won value</th><th class="num">Lost</th><th class="num">Lost value</th><th class="num">Win rate</th></tr></thead><tbody>%s</tbody>
<tfoot><tr><td>Total</td><td class="num">%d</td><td class="num">%s</td><td class="num">%d</td><td class="num">%s</td><td class="num">%d%%</td></tr></tfoot></table></div>""" % (
        chart, donut, trs, tw, usd(sum(r["won_value"] for r in rows)), tl, usd(sum(r["lost_value"] for r in rows)), round(100.0 * tw / (tw + tl)) if tw + tl else 0)
    return page(req, title, body, active="reports")


@app.get("/reports/won-lost.csv")
def r_wonlost_csv(req):
    db = req.db
    where, args, p0, p1, _ = _scope(req, "last_12")
    rows = wonlost_rows(db, where, args, p0, p1)
    return _csv(req, "won-lost", ["Month", "Won", "Won value", "Lost", "Lost value", "Win rate %"],
                [[r["month"], r["won"], r["won_value"], r["lost"], r["lost_value"], r["win_rate"]] for r in rows])


# section: activity by rep
def activity_rows(db, req, p0, p1):
    types = ("Call", "Email", "Meeting", "Site visit", "Note")
    out = []
    people = db.q("SELECT * FROM users WHERE active = 1 AND role IN ('Sales', 'Manager', 'Collaborator') ORDER BY name")
    if req.arg("owner"):
        people = [u for u in people if str(u["id"]) == req.arg("owner")]
    if req.arg("territory"):
        people = [u for u in people if u["territory"] == req.arg("territory")]
    for u in people:
        counts = {t: db.val("SELECT COUNT(*) FROM activities WHERE user_id = ? AND type = ? AND at >= ? AND at <= ?",
                            (u["id"], t, p0.isoformat(), (p1 + dt.timedelta(days=1)).isoformat() if p1 < today(db) else now_iso(db)), 0) for t in types}
        out.append(dict(rep=u["name"], total=sum(counts.values()), **{t.lower().replace(" ", "_"): counts[t] for t in types}))
    return out


@app.get("/reports/activity")
def r_activity(req):
    db = req.db
    _, _, p0, p1, _ = _scope(req)
    rows = activity_rows(db, req, p0, p1)
    title, head = _head(req, "activity", "Logged from %s to %s" % (fdate(p0), fdate(min(p1, today(db)))))
    keys = ["call", "email", "meeting", "site_visit", "note"]
    chart = charts.columns([r["rep"].split()[0] for r in rows], [[r[k] for r in rows] for k in keys], names=["Calls", "Emails", "Meetings", "Site visits", "Notes"],
                           stacked=True, title="Activities by rep", height=300)
    trs = "".join('<tr><td>%s</td>%s<td class="num"><strong>%d</strong></td></tr>' % (esc(r["rep"]), "".join('<td class="num">%d</td>' % r[k] for k in keys), r["total"]) for r in rows)
    body = head + _filters(req, "/reports/activity") + """<div class="card"><h2>Activities by rep</h2>%s</div><div class="tablewrap"><table class="data"><thead><tr><th>Rep</th><th class="num">Calls</th><th class="num">Emails</th>
<th class="num">Meetings</th><th class="num">Site visits</th><th class="num">Notes</th><th class="num">Total</th></tr></thead><tbody>%s</tbody></table></div>""" % (chart, trs)
    return page(req, title, body, active="reports")


@app.get("/reports/activity.csv")
def r_activity_csv(req):
    _, _, p0, p1, _ = _scope(req)
    rows = activity_rows(req.db, req, p0, p1)
    return _csv(req, "activity", ["Rep", "Calls", "Emails", "Meetings", "Site visits", "Notes", "Total"],
                [[r["rep"], r["call"], r["email"], r["meeting"], r["site_visit"], r["note"], r["total"]] for r in rows])


# section: lead sources
def source_rows(db, where, args, p0, p1):
    w = (" AND " + " AND ".join(where)) if where else ""
    rows = db.q("SELECT IFNULL(d.source, 'Not set') AS source, COUNT(*) AS n, SUM(d.amount) AS v, "
                "SUM(CASE WHEN d.stage = 'Closed won' THEN 1 ELSE 0 END) AS wn, SUM(CASE WHEN d.stage = 'Closed lost' THEN 1 ELSE 0 END) AS ln, "
                "SUM(CASE WHEN d.stage = 'Closed won' THEN d.amount ELSE 0 END) AS wv FROM deals d JOIN accounts a ON a.id = d.account_id "
                "WHERE d.created >= ? AND d.created <= ?" + w + " GROUP BY IFNULL(d.source, 'Not set') ORDER BY v DESC", [p0.isoformat(), (p1 + dt.timedelta(days=1)).isoformat()] + args)
    return [{"source": r["source"], "deals": r["n"], "value": int(r["v"] or 0), "won": r["wn"] or 0, "won_value": int(r["wv"] or 0),
             "win_rate": round(100.0 * (r["wn"] or 0) / ((r["wn"] or 0) + (r["ln"] or 0))) if (r["wn"] or 0) + (r["ln"] or 0) else 0} for r in rows]


@app.get("/reports/sources")
def r_sources(req):
    db = req.db
    where, args, p0, p1, _ = _scope(req, "last_12")
    rows = source_rows(db, where, args, p0, p1)
    title, head = _head(req, "sources", "Deals created from %s to %s" % (fdate(p0), fdate(p1)))
    donut = charts.donut([r["source"] for r in rows], [r["value"] for r in rows], fmt=usd_short, title="Deal value by source",
                         center_value=usd_short(sum(r["value"] for r in rows)), center_label="total value") if rows else ""
    bars = charts.hbars([r["source"] for r in rows], [r["win_rate"] for r in rows], fmt=lambda v: "%d%%" % v, title="Win rate by source")
    trs = "".join('<tr><td>%s</td><td class="num">%d</td><td class="num">%s</td><td class="num">%d</td><td class="num">%s</td><td class="num">%d%%</td></tr>' % (
        esc(r["source"]), r["deals"], usd(r["value"]), r["won"], usd(r["won_value"]), r["win_rate"]) for r in rows)
    body = head + _filters(req, "/reports/sources", default="last_12") + """<div class="grid2"><div class="card"><h2>Deal value by source</h2>%s</div><div class="card"><h2>Win rate by source</h2>%s</div></div>
<div class="tablewrap"><table class="data"><thead><tr><th>Source</th><th class="num">Deals</th><th class="num">Value</th><th class="num">Won</th><th class="num">Won value</th><th class="num">Win rate</th></tr></thead><tbody>%s</tbody></table></div>""" % (donut, bars, trs)
    return page(req, title, body, active="reports")


@app.get("/reports/sources.csv")
def r_sources_csv(req):
    db = req.db
    where, args, p0, p1, _ = _scope(req, "last_12")
    rows = source_rows(db, where, args, p0, p1)
    return _csv(req, "sources", ["Source", "Deals", "Value", "Won", "Won value", "Win rate %"],
                [[r["source"], r["deals"], r["value"], r["won"], r["won_value"], r["win_rate"]] for r in rows])


# section: open deals
def open_rows(db, where, args):
    w = (" AND " + " AND ".join(where)) if where else ""
    return db.q("SELECT d.*, a.name AS account, a.territory FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage IN ('Qualified','Discovery','Proposal','Negotiation')" + w +
                " ORDER BY d.amount DESC, d.id", args)


@app.get("/reports/open-deals")
def r_open(req):
    db = req.db
    where, args, _, _, _ = _scope(req)
    rows = open_rows(db, where, args)
    title, head = _head(req, "open-deals", "%s open, %s in total, largest first" % (plural(len(rows), "deal"), usd(sum(d["amount"] for d in rows))))
    td = today(db).isoformat()
    trs = "".join('<tr><td class="num">%d</td><td><a href="/deals/%d">%s</a></td><td>%s</td><td>%s</td><td class="num">%s</td><td%s>%s</td><td>%s</td><td>%s</td></tr>' % (
        i, d["id"], esc(d["name"]), esc(d["account"]), stage_badge(db, d["stage"]), usd(d["amount"]), ' class="overdue"' if d["close_date"] < td else "",
        esc(fdate(d["close_date"])), esc(who(db, d["owner_id"])), esc(d["next_step"] or "")) for i, d in enumerate(rows, 1))
    body = head + _filters(req, "/reports/open-deals", with_period=False) + """<div class="tablewrap"><table class="data"><thead><tr><th class="num">#</th><th>Deal</th><th>Account</th><th>Stage</th><th class="num">Amount</th><th>Close date</th><th>Owner</th><th>Next step</th></tr></thead><tbody>%s</tbody></table></div>""" % trs
    return page(req, title, body, active="reports")


@app.get("/reports/open-deals.csv")
def r_open_csv(req):
    where, args, _, _, _ = _scope(req)
    rows = open_rows(req.db, where, args)
    return _csv(req, "open-deals", ["Rank", "Deal", "Account", "Stage", "Amount", "Close date", "Owner", "Next step"],
                [[i, d["name"], d["account"], d["stage"], d["amount"], d["close_date"], who(req.db, d["owner_id"]), d["next_step"] or ""] for i, d in enumerate(rows, 1)])



# section: lead conversion
def lead_rows(db, req, p0, p1):
    where, args = ["l.created >= ?", "l.created <= ?"], [p0.isoformat(), (p1 + dt.timedelta(days=1)).isoformat()]
    if req.arg("owner"):
        where.append("l.owner_id = ?")
        args.append(req.arg("owner"))
    rows = db.q("SELECT l.source AS source, COUNT(*) AS n, SUM(CASE WHEN l.status IN ('New', 'Working', 'Nurturing') THEN 1 ELSE 0 END) AS open_n, "
                "SUM(CASE WHEN l.status = 'Converted' THEN 1 ELSE 0 END) AS conv, SUM(CASE WHEN l.status = 'Disqualified' THEN 1 ELSE 0 END) AS dq, "
                "SUM(CASE WHEN l.status = 'Converted' THEN IFNULL(d.amount, 0) ELSE 0 END) AS deal_v FROM leads l LEFT JOIN deals d ON d.id = l.deal_id "
                "WHERE " + " AND ".join(where) + " GROUP BY l.source ORDER BY n DESC, l.source", args)
    out = []
    for r in rows:
        closed = (r["conv"] or 0) + (r["dq"] or 0)
        out.append({"source": r["source"] or "Not set", "leads": r["n"], "open": r["open_n"] or 0, "converted": r["conv"] or 0, "disqualified": r["dq"] or 0,
                    "conversion": round(100.0 * (r["conv"] or 0) / closed) if closed else 0, "deal_value": int(r["deal_v"] or 0)})
    return out


@app.get("/reports/leads")
def r_leads(req):
    db = req.db
    _w, _a, p0, p1, _ = _scope(req, "last_12")
    rows = lead_rows(db, req, p0, p1)
    title, head = _head(req, "leads", "Leads created from %s to %s" % (fdate(p0), fdate(p1)))
    tot = {k: sum(r[k] for r in rows) for k in ("leads", "open", "converted", "disqualified", "deal_value")}
    new_n = db.val("SELECT COUNT(*) FROM leads l WHERE l.status = 'New' AND l.created >= ? AND l.created <= ?" +
                   (" AND l.owner_id = %d" % int(req.arg("owner")) if req.arg("owner").isdigit() else ""),
                   (p0.isoformat(), (p1 + dt.timedelta(days=1)).isoformat()), 0)
    fun = charts.funnel(["Leads in", "Contacted", "Converted"], [tot["leads"], tot["leads"] - new_n, tot["converted"]],
                        fmt=lambda v: "{:,}".format(v), title="Lead funnel")
    bars = charts.hbars([r["source"] for r in rows], [r["conversion"] for r in rows], fmt=lambda v: "%d%%" % v, title="Conversion rate by source", label_w=230)
    trs = "".join('<tr><td>%s</td><td class="num">%d</td><td class="num">%d</td><td class="num">%d</td><td class="num">%d</td><td class="num">%d%%</td><td class="num">%s</td></tr>' % (
        esc(r["source"]), r["leads"], r["open"], r["converted"], r["disqualified"], r["conversion"], usd(r["deal_value"])) for r in rows)
    body = head + _filters(req, "/reports/leads", default="last_12") + """<div class="grid2"><div class="card"><h2>Lead funnel</h2>%s</div><div class="card"><h2>Conversion rate by source</h2>%s</div></div>
<div class="tablewrap"><table class="data"><thead><tr><th>Source</th><th class="num">Leads</th><th class="num">Open</th><th class="num">Converted</th><th class="num">Disqualified</th><th class="num">Conversion</th><th class="num">Deal value</th></tr></thead><tbody>%s</tbody>
<tfoot><tr><td>Total</td><td class="num">%d</td><td class="num">%d</td><td class="num">%d</td><td class="num">%d</td><td></td><td class="num">%s</td></tr></tfoot></table></div>
<p class="muted">Conversion is converted leads out of leads that are closed (converted or disqualified). Deal value is the current amount of the deals the converted leads became.</p>""" % (
        fun, bars, trs, tot["leads"], tot["open"], tot["converted"], tot["disqualified"], usd(tot["deal_value"]))
    return page(req, title, body, active="reports")


@app.get("/reports/leads.csv")
def r_leads_csv(req):
    db = req.db
    _w, _a, p0, p1, _ = _scope(req, "last_12")
    rows = lead_rows(db, req, p0, p1)
    return _csv(req, "leads", ["Source", "Leads", "Open", "Converted", "Disqualified", "Conversion %", "Deal value"],
                [[r["source"], r["leads"], r["open"], r["converted"], r["disqualified"], r["conversion"], r["deal_value"]] for r in rows])
