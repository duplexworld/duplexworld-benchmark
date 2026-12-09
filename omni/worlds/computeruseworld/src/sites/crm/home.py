# Quoralis CRM sign-in, home dashboard, global search, team and settings pages
"""Sign-in, the home page, search, the team page and personal settings.

Plain words: the page a salesperson lands on (their numbers, today's tasks, meetings coming up, deals closing soon,
recent activity), the search box that finds accounts, contacts and deals, the team with quotas, and settings.
"""
import datetime as dt

from sitekit.app import Response, redirect
from sitekit import charts
from sitekit.html import esc, fdate, fdatetime, ftime, field, textarea, select, checkbox, plural
from core import (app, page, usd, usd_short, stage_badge, users, sellers, user, avatar, who, timeline, today, now, now_iso, actor, quarter_of,
                  quarter_bounds, OPEN_STAGES)


@app.get("/signin")
def signin(req, error=None, email=""):
    if req.account and req.method == "GET":
        return redirect("/")
    body = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sign in | Quoralis</title><link rel="icon" href="/static/favicon.svg"><link rel="stylesheet" href="/static/site.css"></head>
<body class="signin-page"><div class="signin-card"><div style="background:#1e1b4b;border-radius:10px;padding:10px 12px;display:inline-block;margin-bottom:14px"><img src="/static/logo.svg" alt="Quoralis" width="140"></div>
<h1>Sign in to Quoralis</h1><p class="muted">Fernlow Workspace Co. workspace</p>%s<form method="post" action="/signin"><input type="hidden" name="next" value="%s">%s%s<button class="btn primary" style="width:100%%" type="submit">Sign in</button></form>
<p class="muted" style="font-size:12.5px;margin-top:14px">Forgot your password? Ask your workspace admin to reset it.</p></div></body></html>""" % (
        ('<div class="flash error">%s</div>' % esc(error)) if error else "", esc(req.arg("next") or req.field("next") or "/"),
        field("Work email", "email", email, type_="email", required=True, autocomplete="username"), field("Password", "password", "", type_="password", required=True, autocomplete="current-password"))
    return Response(body, 400 if error else 200)


@app.post("/signin")
def signin_post(req):
    db = req.db
    email, pw = req.field("email").lower(), req.field("password")
    u = db.q1("SELECT * FROM users WHERE LOWER(email) = ? AND active = 1", (email,))
    if not u or u["password"] != pw:
        db.log(email or None, "session.failed_signin")
        return signin(req, "Wrong email or password.", email)
    app.sign_in(req, u)
    db.ex("UPDATE users SET last_signin = ? WHERE id = ?", (now_iso(db), u["id"]))
    nxt = req.field("next") or "/"
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")


@app.get("/signout")
def signout(req):
    app.sign_out(req)
    return redirect("/signin")


@app.get("/")
def home(req):
    db = req.db
    me = req.account
    td = today(db)
    q = quarter_of(td)
    qs, qe = quarter_bounds(q)
    team = me["role"] in ("Manager", "Admin")
    scope, sargs = ("", []) if team else (" AND d.owner_id = ?", [me["id"]])
    open_v = db.val("SELECT IFNULL(SUM(d.amount),0) FROM deals d WHERE d.stage IN ('Qualified','Discovery','Proposal','Negotiation')" + scope, sargs, 0)
    open_n = db.val("SELECT COUNT(*) FROM deals d WHERE d.stage IN ('Qualified','Discovery','Proposal','Negotiation')" + scope, sargs, 0)
    weighted_q = db.val("SELECT IFNULL(SUM(d.amount * d.probability / 100.0),0) FROM deals d WHERE d.stage IN ('Qualified','Discovery','Proposal','Negotiation') AND d.close_date BETWEEN ? AND ?" + scope,
                        [qs.isoformat(), qe.isoformat()] + sargs, 0)
    won_q = db.val("SELECT IFNULL(SUM(d.amount),0) FROM deals d WHERE d.stage = 'Closed won' AND d.close_date BETWEEN ? AND ?" + scope, [qs.isoformat(), qe.isoformat()] + sargs, 0)
    quota = db.val("SELECT IFNULL(SUM(amount),0) FROM quotas WHERE quarter = ?" + ("" if team else " AND user_id = ?"), [q] + ([] if team else [me["id"]]), 0)
    t_over = db.val("SELECT COUNT(*) FROM tasks WHERE status = 'Open' AND user_id = ? AND due < ?", (me["id"], td.isoformat()), 0)
    t_today = db.q("SELECT t.*, a.name AS account FROM tasks t LEFT JOIN accounts a ON a.id = t.account_id WHERE t.status = 'Open' AND t.user_id = ? AND t.due <= ? ORDER BY t.due, t.id",
                   (me["id"], td.isoformat()))
    meets = db.q("SELECT x.*, a.name AS account FROM activities x LEFT JOIN accounts a ON a.id = x.account_id WHERE x.type IN ('Meeting','Site visit') AND x.at > ? AND x.at < ?" +
                 ("" if team else " AND x.user_id = %d" % me["id"]) + " ORDER BY x.at LIMIT 8", (now_iso(db), (td + dt.timedelta(days=8)).isoformat()))
    closing = db.q("SELECT d.*, a.name AS account FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.stage IN ('Qualified','Discovery','Proposal','Negotiation') AND d.close_date <= ?" +
                   scope + " ORDER BY d.close_date LIMIT 8", [(td + dt.timedelta(days=30)).isoformat()] + sargs)
    recent = db.q("SELECT * FROM activities WHERE at <= ?" + ("" if team else " AND user_id = %d" % me["id"]) + " ORDER BY at DESC LIMIT 8", (now_iso(db),))
    by_stage = [db.val("SELECT IFNULL(SUM(d.amount),0) FROM deals d WHERE d.stage = ?" + scope, [s] + sargs, 0) for s in OPEN_STAGES]
    chart = charts.hbars(list(OPEN_STAGES), by_stage, fmt=usd_short, title="Open pipeline by stage", label_w=96, width=340)
    lw = ("" if team else " AND (owner_id = %d OR owner_id IS NULL)" % me["id"])
    new_leads = db.q("SELECT * FROM leads WHERE status = 'New'" + lw + " ORDER BY created DESC LIMIT 6")
    n_new = db.val("SELECT COUNT(*) FROM leads WHERE status = 'New'" + lw, default=0)
    lead_html = "".join('<tr><td><a href="/leads/%d">%s %s</a><div class="muted" style="font-size:12.5px">%s | %s</div></td><td class="muted" style="font-size:12.5px">%s</td></tr>' % (
        l["id"], esc(l["first"]), esc(l["last"]), esc(l["company"]), esc(l["source"] or ""), esc(who(db, l["owner_id"]) or "Unassigned")) for l in new_leads)
    pct = (100.0 * won_q / quota) if quota else 0
    greet = "Good morning" if now(db).hour < 12 else ("Good afternoon" if now(db).hour < 17 else "Good evening")
    task_html = "".join('<tr><td><strong>%s</strong><div class="muted" style="font-size:12.5px">%s</div></td><td class="%s">%s</td><td><form class="inline-form" method="post" action="/tasks/%d/complete"><input type="hidden" name="next" value="/"><button class="btn small" type="submit">Complete</button></form></td></tr>' % (
        esc(t["subject"]), esc(t["account"] or ""), "overdue" if t["due"] < td.isoformat() else "", "Overdue, " + esc(fdate(t["due"])) if t["due"] < td.isoformat() else "Today", t["id"]) for t in t_today)
    meet_html = "".join('<tr><td>%s<br><span class="muted">%s</span></td><td><strong>%s</strong><div class="muted" style="font-size:12.5px">%s</div></td><td>%s</td></tr>' % (
        esc(fdate(m["at"])), esc(ftime(m["at"])), esc(m["subject"]), esc(m["account"] or ""), avatar(user(db, m["user_id"]), True)) for m in meets)
    close_html = "".join('<tr><td><a href="/deals/%d">%s</a></td><td>%s</td><td class="num">%s</td><td class="%s">%s</td></tr>' % (
        d["id"], esc(d["name"]), stage_badge(db, d["stage"]), usd(d["amount"]), "overdue" if d["close_date"] < td.isoformat() else "", esc(fdate(d["close_date"]))) for d in closing)
    body = """<div class="pagehead"><div><h1>%s, %s</h1><div class="sub">%s | %s%s</div></div></div>
<div class="kpis"><div class="kpi"><div class="k">Open pipeline</div><div class="v">%s</div><div class="s">%s</div></div>
<div class="kpi"><div class="k">Won in %s</div><div class="v">%s</div><div class="bar"><span style="width:%d%%"></span></div><div class="s">%d%% of the %s quota</div></div>
<div class="kpi"><div class="k">Weighted, closing in %s</div><div class="v">%s</div><div class="s">Probability times amount</div></div>
<div class="kpi"><div class="k">My tasks</div><div class="v">%d</div><div class="s">%s overdue</div></div></div>
<div class="cols-r"><div><div class="card"><h2>Due today and overdue</h2><table class="data"><tbody>%s</tbody></table><p><a href="/tasks">All my tasks</a></p></div>
<div class="card"><h2>Closing in the next 30 days or overdue</h2><div class="tablewrap"><table class="data"><thead><tr><th>Deal</th><th>Stage</th><th class="num">Amount</th><th>Close date</th></tr></thead><tbody>%s</tbody></table></div></div>
<div class="card"><h2>Recent activity</h2>%s</div></div>
<div><div class="card"><h2>New leads (%d)</h2><table class="data"><tbody>%s</tbody></table><p><a href="/leads?status=New">All new leads</a></p></div>
<div class="card"><h2>Pipeline</h2>%s<p><a href="/pipeline">Open the board</a></p></div><div class="card"><h2>Coming up</h2><table class="data"><tbody>%s</tbody></table><p><a href="/calendar">Calendar</a></p></div></div></div>""" % (
        greet, esc(me["name"].split()[0]), esc(td.strftime("%A, ") + fdate(td)), "Team view" if team else "My view", (" | " + esc(me["territory"])) if me["territory"] else "",
        usd(open_v), plural(open_n, "open deal"), esc(q.replace("-", " ")), usd(won_q), min(100, int(pct)), int(round(pct)), usd(quota), esc(q.replace("-", " ")), usd(weighted_q),
        len(t_today), t_over, task_html or '<tr><td class="muted">Nothing due today.</td></tr>', close_html or '<tr><td colspan="4" class="muted">Nothing closing soon.</td></tr>',
        timeline(db, recent), n_new, lead_html or '<tr><td class="muted">No new leads.</td></tr>', chart, meet_html or '<tr><td class="muted">No meetings this week.</td></tr>')
    return page(req, "Home", body, active="home")


@app.get("/search")
def search(req):
    db = req.db
    q = req.arg("q")
    if not q:
        return page(req, "Search", '<h1>Search</h1><p class="muted">Type a name, a company, an email or a deal in the search box.</p>')
    t = "%" + q.lower() + "%"
    accs = db.q("SELECT * FROM accounts WHERE LOWER(name) LIKE ? OR LOWER(website) LIKE ? OR LOWER(city) LIKE ? ORDER BY name LIMIT 25", (t, t, t))
    cons = db.q("SELECT c.*, a.name AS account FROM contacts c LEFT JOIN accounts a ON a.id = c.account_id WHERE LOWER(c.first || ' ' || c.last) LIKE ? OR LOWER(c.email) LIKE ? ORDER BY c.last LIMIT 25", (t, t))
    deals = db.q("SELECT d.*, a.name AS account FROM deals d JOIN accounts a ON a.id = d.account_id WHERE LOWER(d.name) LIKE ? ORDER BY d.close_date DESC LIMIT 25", (t,))
    sec = []
    sec.append('<div class="card"><h2>Accounts (%d)</h2><table class="data"><tbody>%s</tbody></table></div>' % (len(accs), "".join(
        '<tr><td><a href="/accounts/%d">%s</a></td><td>%s</td><td>%s, %s</td><td>%s</td></tr>' % (a["id"], esc(a["name"]), esc(a["type"]), esc(a["city"]), esc(a["state"]), esc(who(db, a["owner_id"]))) for a in accs)
        or '<tr><td class="muted">No accounts.</td></tr>'))
    sec.append('<div class="card"><h2>Contacts (%d)</h2><table class="data"><tbody>%s</tbody></table></div>' % (len(cons), "".join(
        '<tr><td><a href="/contacts/%d">%s %s</a></td><td>%s</td><td>%s</td><td>%s</td></tr>' % (c["id"], esc(c["first"]), esc(c["last"]), esc(c["title"] or ""), esc(c["account"] or ""), esc(c["email"] or "")) for c in cons)
        or '<tr><td class="muted">No contacts.</td></tr>'))
    sec.append('<div class="card"><h2>Deals (%d)</h2><table class="data"><tbody>%s</tbody></table></div>' % (len(deals), "".join(
        '<tr><td><a href="/deals/%d">%s</a></td><td>%s</td><td class="num">%s</td><td>%s</td></tr>' % (d["id"], esc(d["name"]), stage_badge(db, d["stage"]), usd(d["amount"]), esc(fdate(d["close_date"]))) for d in deals)
        or '<tr><td class="muted">No deals.</td></tr>'))
    return page(req, "Search: %s" % q, '<div class="pagehead"><h1>Results for “%s”</h1></div>%s' % (esc(q), "".join(sec)), q=q)


@app.get("/team")
def team(req):
    db = req.db
    q = quarter_of(today(db))
    qs, qe = quarter_bounds(q)
    rows = []
    for u in users(db):
        quota = db.val("SELECT amount FROM quotas WHERE user_id = ? AND quarter = ?", (u["id"], q))
        won = db.val("SELECT IFNULL(SUM(amount),0) FROM deals WHERE owner_id = ? AND stage = 'Closed won' AND close_date BETWEEN ? AND ?", (u["id"], qs.isoformat(), qe.isoformat()), 0)
        openv = db.val("SELECT IFNULL(SUM(amount),0) FROM deals WHERE owner_id = ? AND stage IN ('Qualified','Discovery','Proposal','Negotiation')", (u["id"],), 0)
        rows.append('<tr><td>%s <strong>%s</strong><div class="muted" style="font-size:12.5px">%s</div></td><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td></tr>' % (
            avatar(u, True), esc(u["name"]), esc(u["title"] or ""), esc(u["role"]), esc(u["territory"] or "All"), esc(u["email"]), usd(quota) if quota else "",
            usd(won) if quota else "", usd(openv) if openv else ""))
    terrs = "".join('<tr><td>%s</td><td>%s</td><td>%s</td><td class="num">%d</td></tr>' % (esc(t["name"]), esc(t["description"] or ""), esc(who(db, t["manager_id"])),
                    db.val("SELECT COUNT(*) FROM accounts WHERE territory = ?", (t["name"],), 0)) for t in db.q("SELECT * FROM territories ORDER BY name"))
    body = """<div class="pagehead"><div><h1>Team</h1><div class="sub">%s</div></div></div><div class="tablewrap"><table class="data"><thead><tr><th>Name</th><th>Role</th><th>Territory</th><th>Email</th><th class="num">%s quota</th><th class="num">Won</th><th class="num">Open pipeline</th></tr></thead><tbody>%s</tbody></table></div>
<div class="card" style="margin-top:16px"><h2>Territories</h2><table class="data"><thead><tr><th>Territory</th><th>Covers</th><th>Manager</th><th class="num">Accounts</th></tr></thead><tbody>%s</tbody></table></div>""" % (
        esc(db.val("SELECT plan FROM org WHERE id = 1")), esc(q.replace("-", " ")), "".join(rows), terrs)
    return page(req, "Team", body, active="team")


PREFS = [("notify_task_due", "Email me when a task is due"), ("notify_deal_won", "Tell the team when I win a deal"), ("notify_weekly_digest", "Send me the weekly pipeline digest")]


@app.get("/settings")
def settings(req, errs=None):
    db = req.db
    me = req.account
    errs = errs or {}

    def pref(k, d="0"):
        return db.val("SELECT value FROM prefs WHERE user_id = ? AND key = ?", (me["id"], k), d)
    body = """<div class="pagehead"><h1>Settings</h1><div class="actions"><a class="btn" href="/settings/export">Data export</a><a class="btn" href="/settings/templates">Email templates</a></div></div><form method="post" action="/settings"><div class="grid2"><div class="card"><h2>Profile</h2>%s%s%s%s</div>
<div class="card"><h2>Notifications and display</h2>%s%s%s</div></div><div class="actions"><button class="btn primary" type="submit">Save settings</button></div></form>""" % (
        field("Full name", "name", me["name"], required=True, error=errs.get("name")), field("Title", "title", me["title"] or ""),
        field("Phone", "phone", me["phone"] or "", type_="tel", error=errs.get("phone")), textarea("Email signature", "signature", me["signature"] or "", rows=4),
        "".join(checkbox(lbl, k, pref(k) == "1") for k, lbl in PREFS), select("Pipeline opens as", "default_pipeline_view", [("board", "Board"), ("list", "List")], pref("default_pipeline_view", "board")),
        select("Rows per page", "deals_per_page", ["25", "50", "100"], pref("deals_per_page", "25")))
    return page(req, "Settings", body, active="settings")


@app.post("/settings")
def settings_post(req):
    import re
    db = req.db
    me = req.account
    name, phone = req.field("name"), req.field("phone")
    errs = {}
    if not name:
        errs["name"] = "Enter your name."
    if phone and not re.match(r"^\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}$", phone):
        errs["phone"] = "Use a 10-digit phone number."
    if errs:
        return settings(req, errs)
    db.ex("UPDATE users SET name = ?, title = ?, phone = ?, signature = ? WHERE id = ?", (name, req.field("title") or None, phone or None, req.field("signature") or None, me["id"]))
    changed = {}
    for k, _ in PREFS:
        v = "1" if req.field(k) else "0"
        db.ex("INSERT OR REPLACE INTO prefs (user_id, key, value) VALUES (?, ?, ?)", (me["id"], k, v))
        changed[k] = v
    for k, allowed in (("default_pipeline_view", ("board", "list")), ("deals_per_page", ("25", "50", "100"))):
        v = req.field(k)
        if v in allowed:
            db.ex("INSERT OR REPLACE INTO prefs (user_id, key, value) VALUES (?, ?, ?)", (me["id"], k, v))
            changed[k] = v
    db.log(actor(req), "settings.saved", "users", me["id"], changed)
    req.flash("ok", "Saved your settings.")
    return redirect("/settings")
