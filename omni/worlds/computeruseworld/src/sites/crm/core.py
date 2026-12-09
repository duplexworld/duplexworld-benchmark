# Quoralis CRM core: the app object, the page shell (sidebar, search bar) and shared CRM helpers
"""The parts every Quoralis page uses.

Plain words: the site object, the frame around each page (the dark sidebar with the main sections, the search bar
and the signed-in user at the top), and small helpers: money in dollars, stage badges, people's initials, the fiscal
quarter of a date, and what counts as "open".
"""
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.dirname(HERE) not in sys.path:
    sys.path.insert(0, os.path.dirname(HERE))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from sitekit.app import App, redirect, not_found  # noqa: E402,F401
from sitekit.html import esc, fdate, fdatetime, initials  # noqa: E402

VERSION = "crm-2"
app = App("crm", VERSION, HERE, public_paths=("/signin",))
app.novalidate = True   # the server checks every form and writes its message next to the field
OPEN_STAGES = ("Qualified", "Discovery", "Proposal", "Negotiation")
ALL_STAGES = OPEN_STAGES + ("Closed won", "Closed lost")
ACT_TYPES = ("Call", "Email", "Meeting", "Site visit", "Note")
DEAL_TYPES = ("Office fit-out", "Furniture package", "Design consultation", "Clinic build-out", "Move management", "Reconfiguration")
SOURCES = ("Referral", "Repeat client", "Architect partner", "Broker partner", "Website", "Trade show", "Cold outreach", "Social media", "Partner program")
ACCOUNT_TYPES = ("Prospect", "Customer", "Partner", "Former customer")
LOST_REASONS = ("Chose a competitor", "Budget cut", "Project postponed", "No decision", "Went with the landlord's contractor", "Price")


def load_account(db, key):
    return db.q1("SELECT * FROM users WHERE email = ? AND active = 1", (key,))


app.load_account = load_account
app.account_key = lambda row: row["email"]


def usd(v):
    if v is None:
        return ""
    v = int(round(v))
    return ("-$" if v < 0 else "$") + "{:,}".format(abs(v))


def usd_short(v):
    v = v or 0
    if abs(v) >= 1000000:
        return "$%.2fM" % (v / 1e6)
    if abs(v) >= 1000:
        return "$%dk" % round(v / 1000.0)
    return "$%d" % v


def parse_usd(text):
    t = (text or "").replace(",", "").replace("$", "").strip()
    if not t:
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    if v != v or v < 0 or v > 1e9:
        return None
    return int(round(v))


def today(db):
    return db.clock.today()


def now(db):
    return db.clock.now()


def now_iso(db):
    return db.clock.iso()


def quarter_of(d):
    if isinstance(d, str):
        d = dt.date.fromisoformat(d[:10])
    return "%d-Q%d" % (d.year, (d.month - 1) // 3 + 1)


def quarter_bounds(q):
    y, n = int(q[:4]), int(q[-1])
    start = dt.date(y, 3 * (n - 1) + 1, 1)
    end = dt.date(y + (1 if n == 4 else 0), 1 if n == 4 else 3 * n + 1, 1) - dt.timedelta(days=1)
    return start, end


def stage_badge(db, stage):
    color = db.val("SELECT color FROM stages WHERE name = ?", (stage,), "#8a93a6")
    return '<span class="stage"><span class="dot" style="background:%s"></span>%s</span>' % (esc(color), esc(stage))


def users(db, active_only=True):
    return db.q("SELECT * FROM users%s ORDER BY CASE role WHEN 'Sales' THEN 0 WHEN 'Manager' THEN 1 ELSE 2 END, name" % (" WHERE active = 1" if active_only else ""))


def sellers(db):
    return db.q("SELECT * FROM users WHERE role IN ('Sales', 'Manager') AND active = 1 ORDER BY CASE role WHEN 'Sales' THEN 0 ELSE 1 END, name")


def user(db, uid):
    return db.q1("SELECT * FROM users WHERE id = ?", (uid,)) if uid else None


def avatar(u, small=False):
    if not u:
        return ""
    return '<span class="avatar%s" style="background:%s" title="%s">%s</span>' % (" sm" if small else "", esc(u["color"] or "#888"), esc(u["name"]), esc(initials(u["name"])))


def who(db, uid):
    u = user(db, uid)
    return u["name"] if u else ""


def can_edit(req):
    return req.account and req.account["role"] in ("Sales", "Manager", "Admin")


def jload(v, default=None):
    if v in (None, ""):
        return default
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return default


def actor(req):
    return req.account["email"]


NAV = [("home", "/", "Home", "&#8962;"), ("leads", "/leads", "Leads", "&#9733;"), ("pipeline", "/pipeline", "Pipeline", "&#9638;"),
       ("deals", "/deals", "Deals", "&#36;"), ("quotes", "/quotes", "Quotes", "&#9998;"),
       ("accounts", "/accounts", "Accounts", "&#9635;"), ("contacts", "/contacts", "Contacts", "&#9786;"), ("activities", "/activities", "Activities", "&#9990;"),
       ("tasks", "/tasks", "Tasks", "&#10003;"), ("calendar", "/calendar", "Calendar", "&#9636;"), ("reports", "/reports", "Reports", "&#9776;")]


def page(req, title, body, active=None, crumbs=None, q=""):
    db = req.db
    me = req.account
    n_tasks = db.val("SELECT COUNT(*) FROM tasks WHERE status = 'Open' AND user_id = ? AND due <= ?", (me["id"], today(db).isoformat()), 0) if me else 0
    n_leads = db.val("SELECT COUNT(*) FROM leads WHERE status = 'New' AND (owner_id = ? OR owner_id IS NULL)", (me["id"],), 0) if me else 0
    nav = []
    for key, href, text, ico in NAV:
        extra = ('<span class="count">%d</span>' % n_tasks) if key == "tasks" and n_tasks else ""
        if key == "leads" and n_leads:
            extra = '<span class="count">%d</span>' % n_leads
        nav.append('<a href="%s"%s><span class="ico" aria-hidden="true">%s</span>%s%s</a>' % (href, ' class="on"' if key == active else "", ico, esc(text), extra))
    flashes = "".join('<div class="flash %s" role="status">%s</div>' % (esc(k), esc(t)) for k, t in req.pop_flashes())
    running = ""
    if me:
        import exports   # the data export job, imported late (it imports this module)
        jobs = exports.running_for(db, me["id"])
        if jobs:
            j = jobs[-1]["id"]
            running = '<a class="btn small" href="/settings/export/%d" data-exp-running="/settings/export/%d/status">Export %d running</a>' % (j, j, j)
    crumb_html = ""
    if crumbs:
        crumb_html = '<nav class="crumbs" aria-label="Breadcrumb">%s</nav>' % " / ".join(
            ('<a href="%s">%s</a>' % (esc(c[1]), esc(c[0]))) if len(c) > 1 and c[1] else esc(c[0]) for c in crumbs)
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s | Quoralis</title><link rel="icon" href="/static/favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="/static/site.css"></head>
<body><div class="shell"><aside class="side"><a class="brand" href="/"><img src="/static/logo.svg" alt="Quoralis home" width="150"></a>
<nav aria-label="Main">%(nav)s<div class="sect">Workspace</div><a href="/products"%(prod_on)s><span class="ico" aria-hidden="true">&#9776;</span>Price book</a><a href="/team"%(team_on)s><span class="ico" aria-hidden="true">&#9737;</span>Team</a><a href="/settings"%(set_on)s><span class="ico" aria-hidden="true">&#9881;</span>Settings</a><a href="/signout"><span class="ico" aria-hidden="true">&#8617;</span>Sign out</a></nav>
<div class="sect">%(org)s</div></aside>
<div class="main"><header class="top"><form class="gsearch" action="/search" method="get" role="search"><label class="sr-only" for="gq">Search Quoralis</label>
<input id="gq" type="search" name="q" value="%(q)s" placeholder="Search accounts, contacts and deals"><button type="submit">Search</button></form>
<div class="quick">%(running)s<a class="btn small" href="/deals/new">New deal</a><a class="btn small" href="/activities/new">Log activity</a><a class="btn small" href="/tasks/new">New task</a>
<div class="me">%(avatar)s<div><strong>%(me)s</strong>%(mtitle)s</div></div></div></header>
<div class="content">%(crumbs)s%(flashes)s%(body)s</div></div></div>
<script src="/static/site.js"></script></body></html>""" % {
        "title": esc(title), "nav": "".join(nav), "team_on": ' class="on"' if active == "team" else "", "prod_on": ' class="on"' if active == "products" else "", "set_on": ' class="on"' if active == "settings" else "",
        "org": esc(db.val("SELECT name FROM org WHERE id = 1", default="")), "q": esc(q), "avatar": avatar(me), "me": esc(me["name"] if me else ""),
        "mtitle": esc(me["title"] if me else ""), "crumbs": crumb_html, "flashes": flashes, "body": body, "running": running}


def render_error(req, status, title, message):
    body = '<div class="card" style="max-width:600px;margin:40px auto;text-align:center"><h1>%s</h1><p>%s</p><p><a class="btn" href="/">Go to Home</a></p></div>' % (esc(title), esc(message))
    if req.account is None:
        return "<!doctype html><html><head><meta charset='utf-8'><title>%s</title><link rel='stylesheet' href='/static/site.css'></head><body>%s</body></html>" % (esc(title), body)
    return page(req, title, body)


app.render_error = render_error


def act_icon(t):
    return {"Call": "C", "Email": "@", "Meeting": "M", "Site visit": "S", "Note": "N", "Task": "T"}.get(t, "?")


def timeline(db, rows, show_deal=True):
    if not rows:
        return '<p class="muted">Nothing logged yet.</p>'
    out = []
    for r in rows:
        cls = "Site" if r["type"] == "Site visit" else r["type"]
        extra = []
        if r.get("outcome"):
            extra.append(esc(r["outcome"]))
        if r.get("duration_min"):
            extra.append("%d min" % r["duration_min"])
        links = []
        if show_deal and r.get("deal_id"):
            dn = db.val("SELECT name FROM deals WHERE id = ?", (r["deal_id"],), "")
            links.append('<a href="/deals/%d">%s</a>' % (r["deal_id"], esc(dn)))
        if r.get("contact_id"):
            c = db.q1("SELECT first, last FROM contacts WHERE id = ?", (r["contact_id"],))
            if c:
                links.append('<a href="/contacts/%d">%s %s</a>' % (r["contact_id"], esc(c["first"]), esc(c["last"])))
        future = r["at"] > now_iso(db)
        out.append('<li><span class="ic ic-%s" aria-hidden="true">%s</span><div><div class="subj">%s%s</div><div>%s</div><div class="when">%s %s | %s%s%s</div></div></li>' % (
            esc(cls), act_icon(r["type"]), esc(r["type"]) + ": " if r["type"] not in ("Note",) else "", esc(r["subject"]), esc(r.get("body") or ""),
            "Scheduled for" if future else "", esc(fdatetime(r["at"])), esc(who(db, r.get("user_id"))), (" | " + " | ".join(extra)) if extra else "",
            (" | " + " | ".join(links)) if links else ""))
    return '<ul class="tl">%s</ul>' % "".join(out)
