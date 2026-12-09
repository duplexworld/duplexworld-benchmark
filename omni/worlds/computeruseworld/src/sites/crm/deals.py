# Quoralis CRM deals: the deals list, the pipeline board, each deal's page, stage moves, won and lost, create and edit
"""Deals and the pipeline.

Plain words: the list of deals with filters and a CSV download, the board with one column per stage (drag a card, or
open the deal and change its stage), and each deal's page: the stage path, the numbers, the edit form, logging a
call or a meeting, adding a task, marking it won or lost, and its history.
"""
import datetime as dt

from sitekit.app import redirect, not_found, download
from sitekit.html import esc, fdate, fdatetime, field, textarea, select, pager, paginate, sort_link, csv_bytes, plural, parse_date, initials
import admin
import sales
from core import (app, page, usd, usd_short, parse_usd, stage_badge, users, sellers, user, avatar, who, timeline, today, now_iso, actor, quarter_of,
                  quarter_bounds, OPEN_STAGES, ALL_STAGES, DEAL_TYPES, SOURCES, LOST_REASONS, ACT_TYPES)


def _deal(req, did):
    try:
        d = req.db.q1("SELECT d.*, a.name AS account, a.territory FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.id = ?", (int(did),))
    except ValueError:
        d = None
    if not d:
        raise not_found("No deal with this address.")
    return d


def deal_filter(req):
    where, args = [], []
    q = req.arg("q")
    if q:
        t = "%" + q.lower() + "%"
        where.append("(LOWER(d.name) LIKE ? OR LOWER(a.name) LIKE ?)")
        args += [t, t]
    st = req.arg("stage")
    if st == "open":
        where.append("d.stage IN ('Qualified','Discovery','Proposal','Negotiation')")
    elif st == "closed":
        where.append("d.stage IN ('Closed won','Closed lost')")
    elif st:
        where.append("d.stage = ?")
        args.append(st)
    for col, key in (("d.owner_id", "owner"), ("a.territory", "territory"), ("d.type", "type"), ("d.source", "source"), ("d.account_id", "account")):
        if req.arg(key):
            where.append("%s = ?" % col)
            args.append(req.arg(key))
    d1, d2 = parse_date(req.arg("close_from")), parse_date(req.arg("close_to"))
    if d1:
        where.append("d.close_date >= ?")
        args.append(d1.isoformat())
    if d2:
        where.append("d.close_date <= ?")
        args.append(d2.isoformat())
    for key, op in (("min", ">="), ("max", "<=")):
        v = parse_usd(req.arg(key))
        if v is not None:
            where.append("d.amount %s ?" % op)
            args.append(v)
    if req.arg("stalled"):
        try:
            days = int(req.arg("stalled"))
            cutoff = (today(req.db) - dt.timedelta(days=days)).isoformat()
            where.append("d.stage IN ('Qualified','Discovery','Proposal','Negotiation') AND IFNULL((SELECT MAX(at) FROM activities x WHERE x.deal_id = d.id AND x.at <= ?), d.created) < ?")
            args += [now_iso(req.db), cutoff]
        except ValueError:
            pass
    sort = req.arg("sort") or "close:asc"
    key, _, dr = sort.partition(":")
    col = {"close": "d.close_date", "amount": "d.amount", "name": "d.name COLLATE NOCASE", "stage": "(SELECT sort FROM stages s WHERE s.name = d.stage)",
           "account": "a.name COLLATE NOCASE", "prob": "d.probability", "updated": "d.updated"}.get(key, "d.close_date")
    return (" WHERE " + " AND ".join(where)) if where else "", args, "%s %s, d.id" % (col, "DESC" if dr == "desc" else "ASC"), sort


FROM = " FROM deals d JOIN accounts a ON a.id = d.account_id"


@app.get("/deals")
def deals(req):
    db = req.db
    wsql, args, order, sort = deal_filter(req)
    total = db.val("SELECT COUNT(*)" + FROM + wsql, args, 0)
    sums = db.q1("SELECT SUM(d.amount) AS v, SUM(d.amount * d.probability / 100.0) AS w" + FROM + wsql, args)
    per = 25
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    rows = db.q("SELECT d.*, a.name AS account, a.territory" + FROM + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?", args + [per, off])
    td = today(db).isoformat()
    trs = "".join('<tr><td><input type="checkbox" form="bulk" name="ids" value="%d" id="dsel_%d" aria-label="Select %s"></td><td><a href="/deals/%d"><strong>%s</strong></a></td><td><a href="/accounts/%d">%s</a></td><td>%s</td><td class="num">%s</td><td class="num">%d%%</td><td%s>%s</td><td>%s %s</td><td>%s</td></tr>' % (
        d["id"], d["id"], esc(d["name"]), d["id"], esc(d["name"]), d["account_id"], esc(d["account"]), stage_badge(db, d["stage"]), usd(d["amount"]), d["probability"],
        ' class="overdue"' if d["stage"] in OPEN_STAGES and d["close_date"] < td else "", esc(fdate(d["close_date"])),
        avatar(user(db, d["owner_id"]), True), esc(who(db, d["owner_id"])), esc(d["type"] or "")) for d in rows)
    head = "".join("<th%s>%s</th>" % (c, sort_link(req, k, t, sort) if k else t) for k, t, c in (
        (None, "", ""), ("name", "Deal", ""), ("account", "Account", ""), ("stage", "Stage", ""), ("amount", "Amount", ' class="num"'), ("prob", "Probability", ' class="num"'),
        ("close", "Close date", ""), (None, "Owner", ""), (None, "Type", "")))
    q4s, q4e = quarter_bounds(quarter_of(today(db)))
    views = [("All open", "/deals?stage=open"), ("Closing this quarter", "/deals?stage=open&close_from=%s&close_to=%s" % (q4s, q4e)),
             ("My open deals", "/deals?stage=open&owner=%d" % req.account["id"]), ("Won this quarter", "/deals?stage=Closed+won&close_from=%s&close_to=%s" % (q4s, q4e)),
             ("Stalled 30 days", "/deals?stalled=30"), ("All deals", "/deals")]
    cur = req.raw_path
    views_html = "".join('<a href="%s"%s>%s</a>' % (esc(h), ' class="on"' if h == cur else "", esc(t)) for t, h in views)
    saved = db.q("SELECT * FROM saved_views WHERE page = 'deals' AND (user_id = ? OR user_id IS NULL) ORDER BY id", (req.account["id"],))
    views_html += "".join('<a href="/deals?%s">%s</a>' % (esc(s["query"].replace("stage=open", "stage=open")), esc(s["name"])) for s in saved)
    exp = "/deals/export.csv" + (("?" + req.query_string) if req.query_string else "")
    stage_opts = [("open", "All open stages"), ("closed", "All closed")] + [(s, s) for s in ALL_STAGES]
    body = """<div class="pagehead"><div><h1>Deals</h1><div class="sub">%s | %s total | %s weighted</div></div><div class="actions"><a class="btn" href="/pipeline">Board view</a><a class="btn" href="%s">Export CSV</a><a class="btn primary" href="/deals/new">New deal</a></div></div>
<div class="views">%s</div>
<form class="filterbar" method="get" action="/deals">%s%s%s%s%s%s%s%s<div class="field"><button class="btn primary" type="submit">Apply</button> <a href="/deals">Clear</a></div></form>
%s<div class="tablewrap"><table class="data"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>%s""" % (
        plural(total, "deal"), usd(sums["v"] or 0), usd(sums["w"] or 0), esc(exp), views_html,
        field("Search deals", "q", req.arg("q"), placeholder="Deal or account"), select("Stage", "stage", stage_opts, req.arg("stage"), blank="Any stage"),
        select("Owner", "owner", [(u["id"], u["name"]) for u in sellers(db)], req.arg("owner"), blank="Anyone"),
        select("Territory", "territory", [r["name"] for r in db.q("SELECT name FROM territories ORDER BY name")], req.arg("territory"), blank="Any territory"),
        select("Type", "type", DEAL_TYPES, req.arg("type"), blank="Any type"),
        field("Close from", "close_from", req.arg("close_from"), type_="date"), field("Close to", "close_to", req.arg("close_to"), type_="date"),
        field("Min amount", "min", req.arg("min"), placeholder="$"), admin.deal_bulk_bar(req), head, trs or '<tr><td colspan="9" class="muted">No deals match.</td></tr>',
        pager(req, pg, pages, total, per, "deals"))
    return page(req, "Deals", body, active="deals")


@app.get("/deals/export.csv")
def deals_csv(req):
    db = req.db
    wsql, args, order, _ = deal_filter(req)
    rows = db.q("SELECT d.*, a.name AS account, a.territory" + FROM + wsql + " ORDER BY " + order, args)
    out = [[d["id"], d["name"], d["account"], d["stage"], d["amount"], d["probability"], round(d["amount"] * d["probability"] / 100.0), d["close_date"], who(db, d["owner_id"]),
            d["territory"], d["type"], d["source"], d["next_step"] or "", d["created"][:10]] for d in rows]
    db.log(actor(req), "deals.exported", "deals", None, {"rows": len(out), "query": req.query_string})
    return download(csv_bytes(["Deal ID", "Deal", "Account", "Stage", "Amount", "Probability", "Weighted amount", "Close date", "Owner", "Territory", "Type",
                               "Source", "Next step", "Created"], out), "text/csv; charset=utf-8", "deals-%s.csv" % today(db).isoformat())


@app.get("/pipeline")
def pipeline(req):
    db = req.db
    owner, terr = req.arg("owner"), req.arg("territory")
    where, args = ["d.stage IN ('Qualified','Discovery','Proposal','Negotiation')"], []
    if owner:
        where.append("d.owner_id = ?")
        args.append(owner)
    if terr:
        where.append("a.territory = ?")
        args.append(terr)
    rows = db.q("SELECT d.*, a.name AS account" + FROM + " WHERE " + " AND ".join(where) + " ORDER BY d.amount DESC, d.id", args)
    td = today(db).isoformat()
    cols = []
    for s in OPEN_STAGES:
        ds = [d for d in rows if d["stage"] == s]
        cards = "".join('<div class="dcard%s" draggable="true" data-id="%d"><a class="nm" href="/deals/%d">%s</a><div class="ac">%s</div><div class="meta"><span class="amt">%s</span><span>%s %s</span></div><div class="meta"><span class="%s">Close %s</span><span>%d%%</span></div></div>' % (
            " slipped" if d["close_date"] < td else "", d["id"], d["id"], esc(d["name"]), esc(d["account"]), usd(d["amount"]), avatar(user(db, d["owner_id"]), True),
            esc(initials(who(db, d["owner_id"]))), "overdue" if d["close_date"] < td else "muted", esc(fdate(d["close_date"])), d["probability"]) for d in ds)
        cols.append('<section class="col" data-stage="%s" aria-label="%s"><h3><span>%s</span><span class="muted">%d</span></h3><div class="tot">%s | weighted %s</div>%s</section>' % (
            esc(s), esc(s), esc(s), len(ds), usd(sum(d["amount"] for d in ds)), usd(sum(d["amount"] * d["probability"] / 100.0 for d in ds)), cards))
    q = quarter_of(today(db))
    qs, qe = quarter_bounds(q)
    cw, cargs = ["d.stage IN ('Closed won','Closed lost')", "d.close_date >= ?", "d.close_date <= ?"], [qs.isoformat(), qe.isoformat()]
    if owner:
        cw.append("d.owner_id = ?")
        cargs.append(owner)
    if terr:
        cw.append("a.territory = ?")
        cargs.append(terr)
    closed = db.q("SELECT d.*, a.name AS account" + FROM + " WHERE " + " AND ".join(cw) + " ORDER BY d.close_date DESC", cargs)
    won = [d for d in closed if d["stage"] == "Closed won"]
    lost = [d for d in closed if d["stage"] == "Closed lost"]
    closed_html = '<section class="col closedcol" aria-label="Closed this quarter"><h3>Closed in %s</h3><div class="row"><span>%s</span><strong>%s, %s</strong></div><div class="row"><span>%s</span><strong>%s, %s</strong></div>%s</section>' % (
        esc(q.replace("-", " ")), stage_badge(db, "Closed won"), len(won), usd(sum(d["amount"] for d in won)), stage_badge(db, "Closed lost"), len(lost), usd(sum(d["amount"] for d in lost)),
        "".join('<div class="row"><a href="/deals/%d">%s</a><span>%s</span></div>' % (d["id"], esc(d["account"]), usd_short(d["amount"])) for d in closed[:10]))
    form = '<form class="filterbar" method="get" action="/pipeline">%s%s<div class="field"><button class="btn primary" type="submit">Show</button> <a href="/pipeline">Everyone</a></div></form>' % (
        select("Owner", "owner", [(u["id"], u["name"]) for u in sellers(db)], owner, blank="Everyone"),
        select("Territory", "territory", [r["name"] for r in db.q("SELECT name FROM territories ORDER BY name")], terr, blank="All territories"))
    body = """<div class="pagehead"><div><h1>Pipeline</h1><div class="sub">%s open, %s, weighted %s. Drag a card to another stage, or open the deal to change its stage.</div></div>
<div class="actions"><a class="btn" href="/deals?stage=open">List view</a><a class="btn primary" href="/deals/new">New deal</a></div></div>%s<div class="board">%s%s</div>""" % (
        plural(len(rows), "deal"), usd(sum(d["amount"] for d in rows)), usd(sum(d["amount"] * d["probability"] / 100.0 for d in rows)), form, "".join(cols), closed_html)
    return page(req, "Pipeline", body, active="pipeline")


@app.get("/deals/<int:did>")
def deal_page(req, did):
    db = req.db
    d = _deal(req, did)
    a = db.q1("SELECT * FROM accounts WHERE id = ?", (d["account_id"],))
    c = db.q1("SELECT * FROM contacts WHERE id = ?", (d["contact_id"],)) if d["contact_id"] else None
    acts = db.q("SELECT * FROM activities WHERE deal_id = ? ORDER BY at DESC", (d["id"],))
    tasks = db.q("SELECT * FROM tasks WHERE deal_id = ? ORDER BY status DESC, due", (d["id"],))
    hist = db.q("SELECT * FROM stage_history WHERE deal_id = ? ORDER BY changed_at, id", (d["id"],))
    path = []
    cur_i = OPEN_STAGES.index(d["stage"]) if d["stage"] in OPEN_STAGES else 99
    for i, s in enumerate(OPEN_STAGES):
        cls = "cur" if s == d["stage"] else ("done" if i < cur_i else "")
        path.append('<form method="post" action="/deals/%d/stage"><input type="hidden" name="stage" value="%s"><button class="%s" type="submit" title="Move to %s">%s</button></form>' % (
            d["id"], esc(s), cls, esc(s), esc(s)))
    if d["stage"] == "Closed won":
        path.append('<form><button class="won" type="button">Closed won</button></form>')
    elif d["stage"] == "Closed lost":
        path.append('<form><button class="lost" type="button">Closed lost</button></form>')
    else:
        path.append('<form method="post" action="/deals/%d/won"><button type="submit">Mark won</button></form>' % d["id"])
    cons = [(x["id"], "%s %s" % (x["first"], x["last"])) for x in db.q("SELECT id, first, last FROM contacts WHERE account_id = ? ORDER BY last", (d["account_id"],))]
    hist_rows = "".join('<li><div>%s <span class="arrow" aria-hidden="true">&#8594;</span> %s</div><div class="muted">%s, %s</div></li>' % (
        stage_badge(db, h["from_stage"]) if h["from_stage"] else "Created", stage_badge(db, h["to_stage"]), esc(fdatetime(h["changed_at"])),
        esc(who(db, h["user_id"]))) for h in hist)
    task_rows = "".join('<li><div class="t-subj">%s</div><div class="t-meta"><span%s>Due %s</span> | %s | %s %s</div></li>' % (
        esc(t["subject"]), ' class="overdue"' if t["status"] == "Open" and t["due"] < today(db).isoformat() else "", esc(fdate(t["due"])), esc(t["priority"]), esc(t["status"]),
        ('<form class="inline-form" method="post" action="/tasks/%d/complete"><input type="hidden" name="next" value="/deals/%d"><button class="btn small" type="submit">Complete</button></form>' % (t["id"], d["id"])) if t["status"] == "Open" else "")
        for t in tasks)
    closed = d["stage"] in ("Closed won", "Closed lost")
    lost_html = ""
    if not closed:
        lost_html = '<div class="card"><h2>Mark as lost</h2><form method="post" action="/deals/%d/lost">%s%s<button class="btn danger" type="submit">Mark lost</button></form></div>' % (
            d["id"], select("Lost reason", "lost_reason", LOST_REASONS, "", required=True, blank="Choose a reason"), field("Competitor", "competitor", "", hint="If they chose someone else"))
    else:
        lost_html = '<div class="card"><h2>Closed</h2><p>%s on %s.%s</p><form method="post" action="/deals/%d/reopen"><button class="btn small" type="submit">Reopen deal</button></form></div>' % (
            esc(d["stage"]), esc(fdate(d["closed_at"] or d["close_date"])),
            (" Reason: %s%s." % (esc(d["lost_reason"]), (", " + esc(d["competitor"])) if d["competitor"] else "")) if d["lost_reason"] else "", d["id"])
    weighted = d["amount"] * d["probability"] / 100.0
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/deals">Deals</a> / <a href="/accounts/%d">%s</a></div><h1>%s</h1><div class="sub">%s | %s | owned by %s</div></div>
<div class="actions"><a class="btn" href="/deals/%d/edit">Edit deal</a><a class="btn" href="/tasks/new?deal=%d">New task</a></div></div>
<nav class="path" aria-label="Stage">%s</nav>
<div class="kpis"><div class="kpi"><div class="k">Amount</div><div class="v">%s</div><div class="s">Weighted %s</div></div><div class="kpi"><div class="k">Stage</div><div class="v" style="font-size:18px">%s</div><div class="s">Probability %d%%</div></div>
<div class="kpi"><div class="k">Close date</div><div class="v" style="font-size:18px">%s</div><div class="s">%s</div></div><div class="kpi"><div class="k">Next step</div><div class="v" style="font-size:15px">%s</div><div class="s">Primary contact: %s</div></div></div>
<div class="cols-r"><div>
<div class="card"><h2>Log activity</h2><form method="post" action="/activities/new"><input type="hidden" name="deal_id" value="%d"><input type="hidden" name="account_id" value="%d"><input type="hidden" name="next" value="/deals/%d">
<div class="form-row3">%s%s%s</div>%s%s<div class="form-row">%s%s</div><button class="btn primary" type="submit">Save activity</button></form></div>
%s%s<div class="card"><h2>Activity</h2>%s</div></div>
<div><div class="card"><h2>Details</h2><table class="kv"><tr><th>Account</th><td><a href="/accounts/%d">%s</a></td></tr><tr><th>Type</th><td>%s</td></tr><tr><th>Source</th><td>%s</td></tr>
<tr><th>Territory</th><td>%s</td></tr><tr><th>Headcount</th><td>%s</td></tr><tr><th>Space</th><td>%s sq ft</td></tr><tr><th>Created</th><td>%s</td></tr><tr><th>Last updated</th><td>%s</td></tr></table><p>%s</p></div>
<div class="card"><h2>Tasks</h2>%s</div>%s
%s
<div class="card"><h2>Stage history</h2><ol class="hist-list">%s</ol></div></div></div>""" % (
        d["account_id"], esc(d["account"]), esc(d["name"]), esc(d["type"] or ""), stage_badge(db, d["stage"]), esc(who(db, d["owner_id"])), d["id"], d["id"], "".join(path),
        usd(d["amount"]), usd(weighted), esc(d["stage"]), d["probability"], esc(fdate(d["close_date"])),
        "Past the close date" if d["stage"] in OPEN_STAGES and d["close_date"] < today(db).isoformat() else esc(quarter_of(d["close_date"]).replace("-", " ")),
        esc(d["next_step"] or "None set"), ('<a href="/contacts/%d">%s %s</a>' % (c["id"], esc(c["first"]), esc(c["last"]))) if c else "None",
        d["id"], d["account_id"], d["id"], select("Type", "type", ACT_TYPES, "Call", fid="la_type"), field("Date", "date", today(db).isoformat(), type_="date", fid="la_date"),
        field("Time", "time", "", type_="time", fid="la_time", hint="Leave empty for now"), field("Subject", "subject", "", required=True, fid="la_subject"),
        textarea("Notes", "body", "", rows=3, fid="la_body"), select("Contact", "contact_id", cons, str(d["contact_id"] or ""), blank="No contact", fid="la_contact"),
        select("Outcome", "outcome", ["Connected", "Left voicemail", "No answer"], "", blank="Not a call", fid="la_outcome"),
        sales.products_card(req, d), sales.quotes_card(req, d), timeline(db, acts, show_deal=False),
        d["account_id"], esc(d["account"]), esc(d["type"] or ""), esc(d["source"] or ""), esc(a["territory"] or ""), d["headcount"] or "", "{:,}".format(d["sq_ft"] or 0),
        esc(fdatetime(d["created"])), esc(fdatetime(d["updated"])), esc(d["description"] or ""),
        ('<ul class="task-list">%s</ul>' % task_rows) if task_rows else '<p class="muted">No tasks.</p>', sales.files_card(req, deal=d), lost_html,
        hist_rows)
    return page(req, d["name"], body, active="deals")


def set_stage(db, d, stage, by, extra=None):
    """Move a deal to a stage: probability follows the stage, closed deals get a closed time, history and the event log record it."""
    prob = db.val("SELECT probability FROM stages WHERE name = ?", (stage,), 0)
    vals = {"stage": stage, "probability": prob, "updated": now_iso(db)}
    if stage in ("Closed won", "Closed lost"):
        vals["closed_at"] = now_iso(db)
        vals["close_date"] = today(db).isoformat()
    else:
        vals["closed_at"] = None
        vals["lost_reason"] = None
        vals["competitor"] = None
    vals.update(extra or {})
    with db.transaction():
        db.update("deals", {"id": d["id"]}, vals)
        db.insert("stage_history", {"deal_id": d["id"], "from_stage": d["stage"], "to_stage": stage, "changed_at": now_iso(db), "user_id": by["id"]})
    detail = {"from": d["stage"], "to": stage, "amount": d["amount"]}
    detail.update({k: v for k, v in (extra or {}).items() if v})
    db.log(by["email"], "deal.stage_changed", "deals", d["id"], detail)


@app.post("/deals/<int:did>/stage")
def deal_stage(req, did):
    db = req.db
    d = _deal(req, did)
    stage = req.field("stage")
    nxt = req.field("next") or "/deals/%d" % d["id"]
    if not nxt.startswith("/"):
        nxt = "/deals/%d" % d["id"]
    if stage not in OPEN_STAGES:
        req.flash("error", "Choose an open stage; use Mark won or Mark lost to close a deal.")
    elif stage == d["stage"]:
        req.flash("info", "%s is already in %s." % (d["name"], stage))
    else:
        set_stage(db, d, stage, req.account)
        req.flash("ok", "Moved %s to %s." % (d["name"], stage))
    return redirect(nxt)


@app.post("/deals/<int:did>/won")
def deal_won(req, did):
    db = req.db
    d = _deal(req, did)
    if d["stage"] in ("Closed won", "Closed lost"):
        req.flash("error", "This deal is already closed.")
    else:
        set_stage(db, d, "Closed won", req.account)
        req.flash("ok", "Marked %s as won. Nice work." % d["name"])
    return redirect("/deals/%d" % d["id"])


@app.post("/deals/<int:did>/lost")
def deal_lost(req, did):
    db = req.db
    d = _deal(req, did)
    reason = req.field("lost_reason")
    if d["stage"] in ("Closed won", "Closed lost"):
        req.flash("error", "This deal is already closed.")
    elif reason not in LOST_REASONS:
        req.flash("error", "Choose a lost reason before marking the deal lost.")
    else:
        set_stage(db, d, "Closed lost", req.account, {"lost_reason": reason, "competitor": req.field("competitor") or None})
        req.flash("ok", "Marked %s as lost." % d["name"])
    return redirect("/deals/%d" % d["id"])


@app.post("/deals/<int:did>/reopen")
def deal_reopen(req, did):
    db = req.db
    d = _deal(req, did)
    if d["stage"] not in ("Closed won", "Closed lost"):
        req.flash("info", "This deal is open.")
    else:
        set_stage(db, d, "Negotiation", req.account)
        req.flash("ok", "Reopened %s in Negotiation." % d["name"])
    return redirect("/deals/%d" % d["id"])


def _deal_form(req, d, v, errs, action, title):
    db = req.db

    def g(k, dflt=""):
        if k in v:
            return v[k]
        return (d.get(k) if d else dflt) if (d and d.get(k) is not None) else dflt
    accs = [(a["id"], a["name"]) for a in db.q("SELECT id, name FROM accounts WHERE type != 'Partner' ORDER BY name COLLATE NOCASE")]
    acc_id = str(g("account_id", req.arg("account")))
    cons = [(c["id"], "%s %s" % (c["first"], c["last"])) for c in db.q("SELECT id, first, last FROM contacts WHERE account_id = ? ORDER BY last", (acc_id or 0,))]
    stage_choices = list(ALL_STAGES) if d else list(OPEN_STAGES)
    body = """<div class="pagehead"><h1>%s</h1></div><form method="post" action="%s"><div class="grid2"><div class="card"><h2>Deal</h2>%s<div class="form-row">%s%s</div><div class="form-row">%s%s</div><div class="form-row">%s%s</div>%s</div>
<div class="card"><h2>Pipeline</h2><div class="form-row">%s%s</div><div class="form-row">%s%s</div><div class="form-row">%s%s</div>%s</div></div>
<div class="actions"><button class="btn primary" type="submit">Save deal</button><a class="btn" href="%s">Cancel</a></div></form>""" % (
        esc(title), esc(action), field("Deal name", "name", g("name"), required=True, error=errs.get("name"), hint="Account, then the work, for example Pinegate Labs, HQ refresh"),
        select("Account", "account_id", accs, acc_id, required=True, blank="Choose an account", error=errs.get("account_id")),
        select("Primary contact", "contact_id", cons, str(g("contact_id", "")), blank="Choose after saving the account" if not cons else "No contact"),
        select("Type", "type", DEAL_TYPES, g("type"), required=True, blank="Choose a type", error=errs.get("type")),
        select("Source", "source", list(dict.fromkeys(SOURCES)), g("source"), blank="Choose a source"),
        field("Headcount", "headcount", str(g("headcount", "")), type_="number", min="1", error=errs.get("headcount")),
        field("Space (sq ft)", "sq_ft", str(g("sq_ft", "")), type_="number", min="1", error=errs.get("sq_ft")), textarea("Description", "description", g("description"), rows=3),
        field("Amount", "amount", str(g("amount", "")), required=True, error=errs.get("amount"), hint="Whole dollars, for example 48500"),
        field("Close date", "close_date", g("close_date"), type_="date", required=True, error=errs.get("close_date")),
        select("Stage", "stage", stage_choices, g("stage", "Qualified"), required=True, error=errs.get("stage")),
        field("Probability (%)", "probability", str(g("probability", "")), type_="number", min="0", max="100", error=errs.get("probability"), hint="Leave empty to use the stage's default"),
        select("Owner", "owner_id", [(u["id"], u["name"]) for u in sellers(db)], str(g("owner_id", req.account["id"])), required=True, error=errs.get("owner_id")),
        field("Next step", "next_step", g("next_step"), error=errs.get("next_step")), "", esc("/deals/%d" % d["id"] if d else "/deals"))
    return page(req, title, body, active="deals")


def _deal_validate(req, d=None):
    db = req.db
    v = {k: req.field(k) for k in ("name", "account_id", "contact_id", "type", "source", "headcount", "sq_ft", "description", "amount", "close_date", "stage",
                                   "probability", "owner_id", "next_step")}
    errs = {}
    if not v["name"]:
        errs["name"] = "Name the deal."
    if not v["account_id"] or not db.q1("SELECT id FROM accounts WHERE id = ?", (v["account_id"],)):
        errs["account_id"] = "Choose the account."
    if v["type"] not in DEAL_TYPES:
        errs["type"] = "Choose a type."
    amt = parse_usd(v["amount"])
    if amt is None or amt <= 0:
        errs["amount"] = "Enter the amount in dollars, for example 48500."
    cd = parse_date(v["close_date"])
    if not cd:
        errs["close_date"] = "Enter the expected close date."
    elif cd < today(db) and v["stage"] in OPEN_STAGES and (not d or d["close_date"] != v["close_date"]):
        errs["close_date"] = "An open deal cannot close in the past. Pick today or later."
    allowed = ALL_STAGES if d else OPEN_STAGES
    if v["stage"] not in allowed:
        errs["stage"] = "Choose a stage."
    elif v["stage"] == "Closed lost" and not (d and d["lost_reason"]):
        errs["stage"] = "Use Mark lost on the deal page, so the reason is recorded."
    prob = None
    if v["probability"]:
        try:
            prob = int(v["probability"])
            if not 0 <= prob <= 100:
                raise ValueError
        except ValueError:
            errs["probability"] = "Enter a number from 0 to 100."
    for k in ("headcount", "sq_ft"):
        if v[k]:
            try:
                if int(v[k]) < 1:
                    raise ValueError
            except ValueError:
                errs[k] = "Enter a whole number."
    if not user(db, v["owner_id"]):
        errs["owner_id"] = "Choose an owner."
    if v["contact_id"] and not db.q1("SELECT id FROM contacts WHERE id = ? AND account_id = ?", (v["contact_id"], v["account_id"] or 0)):
        v["contact_id"] = ""
    return v, errs, amt, cd, prob


@app.get("/deals/new")
def deal_new(req):
    return _deal_form(req, None, {}, {}, "/deals/new", "New deal")


@app.post("/deals/new")
def deal_new_post(req):
    db = req.db
    v, errs, amt, cd, prob = _deal_validate(req)
    if errs:
        return _deal_form(req, None, v, errs, "/deals/new", "New deal")
    if prob is None:
        prob = db.val("SELECT probability FROM stages WHERE name = ?", (v["stage"],), 10)
    row = {"name": v["name"], "account_id": int(v["account_id"]), "contact_id": int(v["contact_id"]) if v["contact_id"] else
           db.val("SELECT id FROM contacts WHERE account_id = ? ORDER BY is_primary DESC, id LIMIT 1", (v["account_id"],)),
           "owner_id": int(v["owner_id"]), "stage": v["stage"], "amount": amt, "probability": prob, "close_date": cd.isoformat(), "type": v["type"],
           "source": v["source"] or None, "next_step": v["next_step"] or None, "created": now_iso(db), "updated": now_iso(db), "closed_at": None,
           "lost_reason": None, "competitor": None, "headcount": int(v["headcount"]) if v["headcount"] else None, "sq_ft": int(v["sq_ft"]) if v["sq_ft"] else None,
           "description": v["description"] or None}
    with db.transaction():
        did = db.insert("deals", row)
        db.insert("stage_history", {"deal_id": did, "from_stage": None, "to_stage": v["stage"], "changed_at": now_iso(db), "user_id": req.account["id"]})
    db.log(actor(req), "deal.created", "deals", did, {"name": v["name"], "account_id": row["account_id"], "amount": amt, "stage": v["stage"], "close_date": row["close_date"]})
    req.flash("ok", "Created the deal %s." % v["name"])
    return redirect("/deals/%d" % did)


@app.get("/deals/<int:did>/edit")
def deal_edit(req, did):
    d = _deal(req, did)
    return _deal_form(req, d, {}, {}, "/deals/%d/edit" % d["id"], "Edit deal")


@app.post("/deals/<int:did>/edit")
def deal_edit_post(req, did):
    db = req.db
    d = _deal(req, did)
    v, errs, amt, cd, prob = _deal_validate(req, d)
    if errs:
        return _deal_form(req, d, v, errs, "/deals/%d/edit" % d["id"], "Edit deal")
    stage_changed = v["stage"] != d["stage"]
    if prob is None:
        prob = db.val("SELECT probability FROM stages WHERE name = ?", (v["stage"],), d["probability"]) if stage_changed else d["probability"]
    row = {"name": v["name"], "account_id": int(v["account_id"]), "contact_id": int(v["contact_id"]) if v["contact_id"] else None, "owner_id": int(v["owner_id"]),
           "amount": amt, "close_date": cd.isoformat(), "type": v["type"], "source": v["source"] or None, "next_step": v["next_step"] or None,
           "headcount": int(v["headcount"]) if v["headcount"] else None, "sq_ft": int(v["sq_ft"]) if v["sq_ft"] else None, "description": v["description"] or None}
    changed = {k: [d.get(k), val] for k, val in row.items() if d.get(k) != val}
    row["updated"] = now_iso(db)
    db.update("deals", {"id": d["id"]}, row)
    if stage_changed:
        set_stage(db, dict(d, **row), v["stage"], req.account, {"probability": prob} if v["probability"] else None)
    elif prob != d["probability"]:
        db.ex("UPDATE deals SET probability = ? WHERE id = ?", (prob, d["id"]))
        changed["probability"] = [d["probability"], prob]
    if changed:
        db.log(actor(req), "deal.updated", "deals", d["id"], changed)
    req.flash("ok", "Saved %s." % v["name"])
    return redirect("/deals/%d" % d["id"])
