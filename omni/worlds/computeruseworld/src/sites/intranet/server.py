# Fernlow Commons, the company intranet at intranet.test (people, org chart, leave, expenses, wiki, news, rooms)
"""Fernlow Commons: Fernlow Workspace Co.'s intranet, a local site for ComputerUseWorld.

Plain words: the intranet every Fernlow employee opens in the morning. It has the people directory with profiles
and an org chart, leave requests with balances and a manager's approval, expense claims with receipt upload and a
policy check on every line, the policy wiki with search, the announcements feed with comments, and meeting-room
booking with a day and a week calendar. It runs inside the VM on 127.0.0.1 (README section 2), standard library only.

 /usr/bin/python3 server.py --host 127.0.0.1 --port 8103 --state <dir> --seed <dir>
"""
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from sitekit.app import App, HttpError, Response, download, not_found, redirect, run_site  # noqa: E402
from sitekit.html import (checkbox, esc, fdate, fdatetime, field, initials, money, paginate, pager,  # noqa: E402
                          parse_date, parse_money, plural, select, sort_link, textarea)
from sitekit.pdf import PDF  # noqa: E402
import markup  # noqa: E402
import notify  # noqa: E402

VERSION = "intranet-1"
SITE_NAME = "Fernlow Commons"
COMPANY = "Fernlow Workspace Co."
app = App("intranet", VERSION, HERE, public_paths=("/signin",))
app.novalidate = True   # the server checks every form and writes its message next to the field, as supplier does

STATUS_LABEL = {"pending": "Waiting for approval", "approved": "Approved", "rejected": "Declined", "cancelled": "Cancelled",
                "draft": "Draft", "submitted": "Submitted", "returned": "Returned for changes", "paid": "Paid",
                "finance_review": "With Finance", "confirmed": "Confirmed"}
STATUS_TONE = {"pending": "warn", "submitted": "warn", "finance_review": "warn", "approved": "ok", "paid": "ok",
               "confirmed": "ok", "rejected": "bad", "returned": "bad", "cancelled": "mute", "draft": "mute"}
RECEIPT_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
MAX_UPLOAD = 10 * 1024 * 1024


# ------------------------------------------------------------------------------------------------ accounts
def load_account(db, email):
    return db.q1("SELECT p.*, a.email AS email, a.role AS role FROM accounts a JOIN people p ON p.id = a.person_id "
                 "WHERE lower(a.email) = lower(?)", (email,))


app.load_account = load_account
app.account_key = lambda row: row["email"]


def apply_settings(a):
    row = a.db.q1("SELECT v FROM settings WHERE k = 'autologin'")
    if row and row["v"]:
        a.db.meta["autologin"] = row["v"]


app.after_reset = apply_settings


# ------------------------------------------------------------------------------------------------ small helpers
def today():
    return app.db.clock.today()


def now_iso():
    return app.db.clock.iso()


def tm(hhmm):
    """'14:30' -> '2:30 PM'."""
    if not hhmm:
        return ""
    h, m = int(hhmm[:2]), int(hhmm[3:5])
    return "%d:%02d %s" % (h % 12 or 12, m, "AM" if h < 12 else "PM")


def pill(status, label=None):
    return '<span class="pill pill-%s">%s</span>' % (STATUS_TONE.get(status, "mute"), esc(label or STATUS_LABEL.get(status, status)))


def avatar(p, size=""):
    return '<span class="avatar %s" style="background:%s" aria-hidden="true">%s</span>' % (
        size, esc(p.get("avatar") or "#2f6b4f"), esc(initials("%s %s" % (p["first"], p["last"]))))


def full(p):
    return "%s %s" % (p["first"], p["last"]) if p else ""


def who(p):
    """(full name, email) for a notification email, or None."""
    return (full(p), p["email"]) if p else None


def span_text(a, b):
    a, b = str(a), str(b)
    return fdate(a) if a == b else "%s to %s" % (fdate(a), fdate(b))


def person_link(p):
    if not p:
        return ""
    return '<a href="/people/%s">%s</a>' % (esc(p["handle"]), esc(full(p)))


def person(pid):
    return app.db.q1("SELECT * FROM people WHERE id = ?", (pid,)) if pid else None


def holidays_set():
    return {r["date"] for r in app.db.q("SELECT date FROM holidays")}


def working_days(a, b, start_part="full", end_part="full"):
    hol = holidays_set()
    n = 0.0
    d = a
    while d <= b:
        if d.weekday() < 5 and d.isoformat() not in hol:
            n += 1
        d += dt.timedelta(days=1)
    if start_part == "pm" and a.weekday() < 5 and a.isoformat() not in hol:
        n -= 0.5
    if end_part == "am" and b.weekday() < 5 and b.isoformat() not in hol and b != a:
        n -= 0.5
    return n


def fdays(n):
    n = float(n or 0)
    s = ("%d" % n) if n == int(n) else ("%.1f" % n)
    return "%s %s" % (s, "day" if n == 1 else "days")


def next_ref(prefix, table, col="ref", width=4, start=100):
    rows = app.db.q("SELECT %s AS r FROM %s WHERE %s LIKE ?" % (col, table, col), (prefix + "%",))
    mx = start
    for r in rows:
        try:
            mx = max(mx, int(r["r"][len(prefix):]))
        except ValueError:
            pass
    return "%s%0*d" % (prefix, width, mx + 1)


def reports_of(pid):
    return app.db.q("SELECT * FROM people WHERE manager_id = ? AND status = 'active' ORDER BY last, first", (pid,))


def chain_above(p):
    out = []
    seen = set()
    cur = p
    while cur and cur["manager_id"] and cur["manager_id"] not in seen:
        seen.add(cur["manager_id"])
        cur = person(cur["manager_id"])
        if cur:
            out.append(cur)
    return list(reversed(out))


def out_today(pid, d=None):
    d = (d or today()).isoformat()
    return app.db.q1("SELECT * FROM leave_requests WHERE person_id = ? AND status = 'approved' AND start_date <= ? "
                     "AND end_date >= ? ORDER BY start_date LIMIT 1", (pid, d, d))


def pending_counts(pid):
    lv = app.db.val("SELECT COUNT(*) FROM leave_requests WHERE approver_id = ? AND status = 'pending'", (pid,), 0)
    ex = app.db.val("SELECT COUNT(*) FROM expense_claims WHERE approver_id = ? AND status = 'submitted'", (pid,), 0)
    return lv, ex


# ------------------------------------------------------------------------------------------------ layout
NAV = [("home", "/", "Home"), ("people", "/people", "People"), ("org", "/org", "Org chart"), ("leave", "/leave", "Leave"),
       ("expenses", "/expenses", "Expenses"), ("approvals", "/approvals", "Approvals"), ("rooms", "/rooms", "Rooms"),
       ("wiki", "/wiki", "Policies"), ("news", "/news", "News"), ("holidays", "/holidays", "Holidays")]
ICONS = {
    "home": '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    "people": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.6 3.4-5.5 6.5-5.5s5.7 1.9 6.5 5.5"/><circle cx="17" cy="9" r="2.6"/><path d="M16 14.6c2.6.1 4.6 1.8 5.4 4.9"/>',
    "org": '<rect x="9" y="3" width="6" height="5" rx="1"/><rect x="2.5" y="16" width="6" height="5" rx="1"/><rect x="15.5" y="16" width="6" height="5" rx="1"/><path d="M12 8v4M5.5 16v-4h13v4"/>',
    "leave": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/><path d="M8.5 15l2.2 2.2 4.8-4.6"/>',
    "expenses": '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6M9 16h3"/>',
    "approvals": '<path d="M4 12.5l5 5L20 6.5"/>',
    "rooms": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 9v11"/>',
    "wiki": '<path d="M5 4h9l5 5v11a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z"/><path d="M14 4v5h5M8 13h8M8 17h6"/>',
    "news": '<path d="M4 6h13v13H6a2 2 0 0 1-2-2z"/><path d="M17 9h3v8a2 2 0 0 1-2 2M7.5 9.5h6M7.5 13h6M7.5 16h4"/>',
    "holidays": '<circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/>',
}


def icon(name):
    return ('<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">%s</svg>' % ICONS.get(name, ""))


def layout(req, title, body, active="", crumbs=None, wide=False):
    acct = req.account
    flashes = "".join('<div class="flash flash-%s" role="status">%s</div>' % (esc(k), esc(t)) for k, t in req.pop_flashes())
    nav = []
    if acct:
        lv, ex = pending_counts(acct["id"])
        for key, href, label in NAV:
            badge = ""
            if key == "approvals" and lv + ex:
                badge = '<span class="badge">%d</span>' % (lv + ex)
            nav.append('<a class="nav-item%s" href="%s">%s<span>%s</span>%s</a>' % (
                " active" if key == active else "", href, icon(key), label, badge))
    crumb_html = ""
    if crumbs:
        parts = ['<a href="%s">%s</a>' % (esc(h), esc(t)) if h else '<span>%s</span>' % esc(t) for t, h in crumbs]
        crumb_html = '<nav class="crumbs" aria-label="Breadcrumb">%s</nav>' % ' <span class="sep">/</span> '.join(parts)
    user = ""
    if acct:
        user = ('<div class="me">%s<div class="me-text"><a href="/people/%s" class="me-name">%s</a>'
                '<span class="me-title">%s</span></div><a class="signout" href="/signout">Sign out</a></div>') % (
            avatar(acct, "sm"), esc(acct["handle"]), esc(full(acct)), esc(acct["title"]))
    search = ('<form class="top-search" action="/search" method="get" role="search">'
              '<input type="search" name="q" value="%s" placeholder="Search people, policies and news" '
              'aria-label="Search people, policies and news"><button type="submit">Search</button></form>') % esc(
        req.arg("q") if req.path == "/search" else "")
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s - %(site)s</title><link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/static/site.css"><script src="/static/site.js" defer></script></head>
<body><header class="topbar"><a class="brand" href="/"><img src="/static/logo.svg" alt="" width="30" height="30"><span class="brand-name">Fernlow <b>Commons</b></span></a>
%(search)s%(user)s</header>
<div class="shell"><aside class="sidenav" aria-label="Main">%(nav)s<div class="side-foot">%(company)s<br>Need help? <a href="/wiki">Policies</a></div></aside>
<main class="main%(wide)s">%(crumbs)s%(flashes)s%(body)s</main></div></body></html>""" % {
        "title": esc(title), "site": SITE_NAME, "search": search if acct else "", "user": user, "nav": "".join(nav),
        "company": esc(COMPANY), "wide": " wide" if wide else "", "crumbs": crumb_html, "flashes": flashes, "body": body}


def render_error(req, status, title, message):
    body = ('<section class="error-page"><div class="err-code">%d</div><h1>%s</h1><p>%s</p>'
            '<p><a class="btn" href="/">Back to the home page</a></p></section>') % (status, esc(title), esc(message))
    if req.account:
        return layout(req, title, body)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>%s - %s</title>'
            '<link rel="stylesheet" href="/static/site.css"></head><body class="plain">%s</body></html>') % (esc(title), SITE_NAME, body)


app.render_error = render_error


def page_head(title, sub="", actions=""):
    return '<div class="page-head"><div><h1>%s</h1>%s</div><div class="page-actions">%s</div></div>' % (
        esc(title), '<p class="sub">%s</p>' % sub if sub else "", actions)


def card(title, body, extra="", cls=""):
    return '<section class="card %s"><div class="card-head"><h2>%s</h2>%s</div>%s</section>' % (cls, esc(title), extra, body)


# ------------------------------------------------------------------------------------------------ sign in
@app.get("/signin")
def signin_page(req, error="", email=""):
    nxt = req.arg("next") or req.field("next") or "/"
    err = '<div class="flash flash-error" role="alert">%s</div>' % esc(error) if error else ""
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in - %s</title><link rel="icon" href="/static/favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="/static/site.css"></head>
<body class="signin-body"><div class="signin-card"><div class="signin-brand"><img src="/static/logo.svg" alt="" width="44" height="44">
<div><div class="brand-name big">Fernlow <b>Commons</b></div><div class="muted">%s intranet</div></div></div>
<h1>Sign in</h1>%s<form method="post" action="/signin" class="form">%s%s<input type="hidden" name="next" value="%s">
<button class="btn btn-primary wide" type="submit">Sign in</button></form>
<p class="muted small">Use your Fernlow email and password. Forgotten it? Call the help desk on extension 2199.</p></div></body></html>""" % (
        SITE_NAME, esc(COMPANY), err, field("Email", "email", email, type_="email", required=True, autocomplete="username"),
        field("Password", "password", "", type_="password", required=True, autocomplete="current-password"), esc(nxt))


@app.post("/signin")
def signin_post(req):
    email = req.field("email")
    pw = req.field("password")
    row = app.db.q1("SELECT * FROM accounts WHERE lower(email) = lower(?)", (email,))
    if not email or not pw:
        return signin_page(req, "Enter your email and your password.", email)
    if not row or row["password"] != pw:
        app.db.log(email, "session.signin_failed")
        return signin_page(req, "That email and password do not match. Check them and try again.", email)
    app.sign_in(req, load_account(app.db, row["email"]))
    app.db.ex("UPDATE accounts SET last_signin = ? WHERE email = ?", (now_iso(), row["email"]))
    nxt = req.field("next") or "/"
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")


@app.get("/signout")
def signout(req):
    app.sign_out(req)
    return redirect("/signin")


@app.post("/signout")
def signout_post(req):
    return signout(req)


# ------------------------------------------------------------------------------------------------ home
@app.get("/")
def home(req):
    me = req.account
    d = today()
    hour = app.db.clock.now().hour
    greet = "Good morning" if hour < 12 else ("Good afternoon" if hour < 17 else "Good evening")
    bal = balances(me["id"], d.year)
    vac = next((b for b in bal if b["code"] == "VAC"), None)
    lv, ex = pending_counts(me["id"])
    news = app.db.q("SELECT a.*, p.first, p.last FROM announcements a LEFT JOIN people p ON p.id = a.author_id "
                    "WHERE a.office IS NULL OR a.office = ? ORDER BY a.pinned DESC, a.posted_at DESC LIMIT 5", (me["office"],))
    news_html = "".join(
        '<li class="news-item">%s<a href="/news/%s">%s</a><div class="meta">%s, %s</div><p>%s</p></li>' % (
            '<span class="tag">Pinned</span> ' if n["pinned"] else "", esc(n["slug"]), esc(n["title"]), esc(n["category"]),
            fdate(n["posted_at"]), esc(n["summary"] or "")) for n in news)
    outs = app.db.q("SELECT p.*, l.end_date, l.type_code FROM leave_requests l JOIN people p ON p.id = l.person_id "
                    "WHERE l.status = 'approved' AND l.start_date <= ? AND l.end_date >= ? AND p.office = ? "
                    "ORDER BY p.last LIMIT 12", (d.isoformat(), d.isoformat(), me["office"]))
    out_html = "".join('<li>%s %s <span class="muted">back %s</span></li>' % (
        avatar(p, "xs"), person_link(p), fdate(next_workday_after(p["end_date"]))) for p in outs) or '<li class="muted">Everyone is in today.</li>'
    books = app.db.q("SELECT b.*, r.name AS room FROM room_bookings b JOIN rooms r ON r.code = b.room_code WHERE "
                     "b.organizer_id = ? AND b.status = 'confirmed' AND b.date >= ? ORDER BY b.date, b.start LIMIT 4",
                     (me["id"], d.isoformat()))
    book_html = "".join('<li><a href="/rooms/bookings/%s">%s</a><div class="meta">%s, %s, %s to %s</div></li>' % (
        esc(b["ref"]), esc(b["title"]), esc(b["room"]), fdate(b["date"]), tm(b["start"]), tm(b["end"])) for b in books) \
        or '<li class="muted">No upcoming bookings.</li>'
    hol = app.db.q("SELECT * FROM holidays WHERE date >= ? ORDER BY date LIMIT 3", (d.isoformat(),))
    hol_html = "".join('<li><b>%s</b> <span class="muted">%s</span></li>' % (esc(h["name"]), fdate(h["date"])) for h in hol)
    events = app.db.q("SELECT * FROM events WHERE date >= ? ORDER BY date LIMIT 4", (d.isoformat(),))
    ev_html = "".join('<li><div class="date-chip"><span>%s</span><b>%d</b></div><div><b>%s</b><div class="meta">%s%s</div></div></li>' % (
        fdate(e["date"])[:3], int(e["date"][8:]), esc(e["title"]), (tm(e["start"]) + ", ") if e["start"] else "",
        esc(e["location"] or "")) for e in events)
    tiles = """<div class="tiles">
<a class="tile" href="/leave"><span class="tile-label">Vacation left</span><span class="tile-value">%s</span><span class="tile-sub">of %s this year</span></a>
<a class="tile" href="/approvals"><span class="tile-label">Waiting for you</span><span class="tile-value">%d</span><span class="tile-sub">%s, %s</span></a>
<a class="tile" href="/expenses"><span class="tile-label">Open expense claims</span><span class="tile-value">%d</span><span class="tile-sub">draft, submitted or returned</span></a>
<a class="tile" href="/rooms"><span class="tile-label">Rooms free now</span><span class="tile-value">%d</span><span class="tile-sub">in the %s</span></a></div>""" % (
        fdays(vac["available"]) if vac else "-", fdays(vac["total"]) if vac else "-", lv + ex, plural(lv, "leave request"),
        plural(ex, "expense claim"),
        app.db.val("SELECT COUNT(*) FROM expense_claims WHERE person_id = ? AND status IN ('draft','submitted','returned')", (me["id"],), 0),
        rooms_free_now(me["office"]), esc(office_name(me["office"])))
    quick = ('<div class="quick"><a class="btn" href="/leave/new">Request leave</a><a class="btn" href="/expenses/new">New expense claim</a>'
             '<a class="btn" href="/rooms/book">Book a room</a><a class="btn" href="/people">Find a person</a></div>')
    body = """<div class="hello"><h1>%s, %s</h1><p class="sub">%s</p></div>%s%s
<div class="grid-3"><div class="col-2">%s</div><div>%s%s%s%s</div></div>""" % (
        greet, esc(me["first"]), d.strftime("%A, ") + fdate(d), tiles, quick,
        card("Latest news", '<ul class="news-list">%s</ul>' % news_html, '<a href="/news">All news</a>'),
        card("Out today in your office", '<ul class="plain-list">%s</ul>' % out_html),
        card("Your room bookings", '<ul class="plain-list">%s</ul>' % book_html, '<a href="/rooms/mine">All</a>'),
        card("Coming up", '<ul class="event-list">%s</ul>' % ev_html),
        card("Next holidays", '<ul class="plain-list">%s</ul>' % hol_html, '<a href="/holidays">Calendar</a>'))
    return layout(req, "Home", body, "home")


def next_workday_after(iso_date):
    d = dt.date.fromisoformat(iso_date) + dt.timedelta(days=1)
    hol = holidays_set()
    while d.weekday() >= 5 or d.isoformat() in hol:
        d += dt.timedelta(days=1)
    return d


def office_name(code):
    return app.db.val("SELECT name FROM offices WHERE code = ?", (code,), code)


def _office_tz(code):
    return app.db.val("SELECT tz FROM offices WHERE code = ?", (code,), "America/Los_Angeles") or "America/Los_Angeles"


def rooms_free_now(office):
    n = app.db.clock.now()
    t = "%02d:%02d" % (n.hour, n.minute)
    rooms = app.db.q("SELECT code FROM rooms WHERE office = ?", (office,))
    busy = {r["room_code"] for r in app.db.q(
        "SELECT room_code FROM room_bookings WHERE date = ? AND status = 'confirmed' AND start <= ? AND end > ?",
        (n.date().isoformat(), t, t))}
    return sum(1 for r in rooms if r["code"] not in busy)


# ------------------------------------------------------------------------------------------------ search
@app.get("/search")
def search(req):
    q = req.arg("q")
    terms = [t for t in re.split(r"\s+", q.strip()) if t]
    if not terms:
        body = page_head("Search") + '<p class="muted">Type a name, a team, a policy or a word from an announcement.</p>'
        return layout(req, "Search", body)
    like = ["%" + t.lower() + "%" for t in terms]
    ppl = []
    for p in app.db.q("SELECT p.*, d.name AS dept_name FROM people p JOIN departments d ON d.code = p.dept WHERE p.status = 'active'"):
        hay = ("%s %s %s %s %s" % (p["first"], p["last"], p["title"], p["dept_name"], p["skills"] or "")).lower()
        if all(t.lower() in hay for t in terms):
            ppl.append(p)
    pages = [r for r in wiki_search(search_terms(q)) if r["all"]]
    news = [n for n in app.db.q("SELECT * FROM announcements ORDER BY posted_at DESC")
            if all(t.lower() in (n["title"] + " " + n["body"]).lower() for t in terms)]
    ppl_html = "".join('<li class="person-row">%s<div><a href="/people/%s">%s</a><div class="meta">%s, %s</div></div></li>' % (
        avatar(p, "sm"), esc(p["handle"]), esc(full(p)), esc(p["title"]), esc(p["dept_name"])) for p in ppl[:12])
    wiki_html = "".join('<li><a href="/wiki/%s">%s</a><div class="meta">%s</div><p>%s</p></li>' % (
        esc(r["slug"]), esc(r["title"]), esc(r["category"]), r["snippet"]) for r in pages[:8])
    news_html = "".join('<li><a href="/news/%s">%s</a><div class="meta">%s</div></li>' % (
        esc(n["slug"]), esc(n["title"]), fdate(n["posted_at"])) for n in news[:8])
    _ = like
    body = page_head('Results for "%s"' % q, "%s, %s, %s" % (plural(len(ppl), "person", "people"), plural(len(pages), "policy page"),
                                                             plural(len(news), "announcement")))
    body += '<div class="grid-3">%s%s%s</div>' % (
        card("People", '<ul class="plain-list">%s</ul>' % (ppl_html or '<li class="muted">No one matches.</li>'),
             '<a href="/people?q=%s">See all</a>' % esc(q) if len(ppl) > 12 else ""),
        card("Policies", '<ul class="result-list">%s</ul>' % (wiki_html or '<li class="muted">No page matches.</li>')),
        card("News", '<ul class="plain-list">%s</ul>' % (news_html or '<li class="muted">Nothing matches.</li>')))
    return layout(req, "Search", body)


# ------------------------------------------------------------------------------------------------ people
SORTS = {"name": "p.last, p.first", "title": "p.title, p.last", "dept": "d.name, p.last", "office": "o.name, p.last",
         "start": "p.start_date, p.last"}


def people_query(req):
    q = req.arg("q")
    dept = req.arg("dept")
    office = req.arg("office")
    where, args = ["p.status = 'active'"], []
    if q:
        for t in q.split():
            where.append("(lower(p.first) LIKE ? OR lower(p.last) LIKE ? OR lower(p.title) LIKE ? OR lower(p.skills) LIKE ? "
                         "OR lower(p.email) LIKE ? OR p.ext = ?)")
            s = "%" + t.lower() + "%"
            args += [s, s, s, s, s, t]
    if dept:
        where.append("p.dept = ?")
        args.append(dept)
    if office:
        where.append("p.office = ?")
        args.append(office)
    sort = req.arg("sort") or "name:asc"
    key, _, direction = sort.partition(":")
    order = SORTS.get(key, SORTS["name"])
    if direction == "desc":
        order = ", ".join(c + " DESC" for c in order.split(", "))
    sql = ("SELECT p.*, d.name AS dept_name, o.name AS office_name, m.first AS m_first, m.last AS m_last, m.handle AS m_handle "
           "FROM people p JOIN departments d ON d.code = p.dept JOIN offices o ON o.code = p.office "
           "LEFT JOIN people m ON m.id = p.manager_id WHERE %s ORDER BY %s" % (" AND ".join(where), order))
    return app.db.q(sql, args), sort


@app.get("/people")
def people_page(req):
    rows, sort = people_query(req)
    per = 25
    page, pages, off = paginate(len(rows), req.int_arg("page", 1), per)
    depts = [(d["code"], d["name"]) for d in app.db.q("SELECT * FROM departments ORDER BY name")]
    offices = [(o["code"], o["name"]) for o in app.db.q("SELECT * FROM offices ORDER BY name")]
    filt = """<form class="filters" method="get" action="/people">%s%s%s<div class="filter-actions"><button class="btn btn-primary" type="submit">Search</button>
<a class="btn btn-link" href="/people">Clear</a></div></form>""" % (
        field("Name, title or skill", "q", req.arg("q"), type_="search", fid="f_people_q"),
        select("Department", "dept", depts, req.arg("dept"), blank="All departments"),
        select("Office", "office", offices, req.arg("office"), blank="All offices"))
    trs = []
    for p in rows[off:off + per]:
        away = out_today(p["id"])
        trs.append("<tr><td class=\"who\">%s<div><a href=\"/people/%s\">%s</a>%s%s</div></td><td>%s</td><td>%s</td><td>%s</td>"
                   "<td>%s</td><td><a href=\"mailto:%s\">%s</a><div class=\"meta\">ext. %s</div></td></tr>" % (
                       avatar(p, "sm"), esc(p["handle"]), esc(full(p)),
                       ' <span class="muted">(%s)</span>' % esc(p["pronouns"]) if p["pronouns"] else "",
                       ' <span class="pill pill-warn">Out today</span>' if away else "",
                       esc(p["title"]), esc(p["dept_name"]), esc(p["office_name"]),
                       ('<a href="/people/%s">%s %s</a>' % (esc(p["m_handle"]), esc(p["m_first"]), esc(p["m_last"]))) if p["m_handle"] else "-",
                       esc(p["email"]), esc(p["email"]), esc(p["ext"])))
    head = "<tr><th>%s</th><th>%s</th><th>%s</th><th>%s</th><th>Manager</th><th>Contact</th></tr>" % (
        sort_link(req, "name", "Name", sort), sort_link(req, "title", "Title", sort), sort_link(req, "dept", "Department", sort),
        sort_link(req, "office", "Office", sort))
    table = ('<div class="table-wrap"><table class="data"><thead>%s</thead><tbody>%s</tbody></table></div>' % (head, "".join(trs))
             if trs else '<div class="empty">No one matches those filters.</div>')
    exp = '<a class="btn" href="/people/export.csv?%s">Download as CSV</a>' % esc(req.query_string)
    body = page_head("People", "%s at Fernlow" % plural(app.db.val("SELECT COUNT(*) FROM people WHERE status='active'"), "person", "people"),
                     exp + '<a class="btn" href="/org">Org chart</a>') + filt + table + pager(req, page, pages, len(rows), per, "people")
    return layout(req, "People", body, "people")


@app.get("/people/export.csv")
def people_csv(req):
    rows, _ = people_query(req)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Name", "Title", "Department", "Office", "Manager", "Email", "Extension", "Mobile", "Start date"])
    for p in rows:
        w.writerow([full(p), p["title"], p["dept_name"], p["office_name"],
                    ("%s %s" % (p["m_first"], p["m_last"])) if p["m_handle"] else "", p["email"], p["ext"], p["mobile"],
                    p["start_date"]])
    return download(buf.getvalue().encode("utf-8"), "text/csv; charset=utf-8", "fernlow-people-%s.csv" % today().isoformat())


@app.get("/people/<handle>")
def profile(req, handle):
    p = app.db.q1("SELECT p.*, d.name AS dept_name, o.name AS office_name, o.line1, o.city, o.state FROM people p "
                  "JOIN departments d ON d.code = p.dept JOIN offices o ON o.code = p.office WHERE p.handle = ?", (handle,))
    if not p:
        raise not_found("There is no one with that address in the directory.")
    mgr = person(p["manager_id"])
    reps = reports_of(p["id"])
    away = out_today(p["id"])
    upcoming = app.db.q("SELECT * FROM leave_requests WHERE person_id = ? AND status = 'approved' AND start_date > ? "
                        "ORDER BY start_date LIMIT 2", (p["id"], today().isoformat()))
    status = ""
    if away:
        status = '<div class="status-away">Out of office, back %s</div>' % fdate(next_workday_after(away["end_date"]))
    elif upcoming:
        u = upcoming[0]
        status = '<div class="status-soon">Away %s to %s</div>' % (fdate(u["start_date"]), fdate(u["end_date"]))
    skills = "".join('<span class="chip">%s</span>' % esc(s.strip()) for s in (p["skills"] or "").split(",") if s.strip())
    chain = chain_above(p)
    chain_html = " <span class=\"sep\">&rsaquo;</span> ".join(person_link(c) for c in chain) or '<span class="muted">Top of the organisation</span>'
    rep_html = "".join('<li>%s<div>%s<div class="meta">%s</div></div></li>' % (avatar(r, "xs"), person_link(r), esc(r["title"]))
                       for r in reps) or '<li class="muted">No direct reports.</li>'
    start = dt.date.fromisoformat(p["start_date"])
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    bday = ""
    if p["birthday"]:
        mm, dd = int(p["birthday"][:2]), int(p["birthday"][3:])
        bday = "%s %d" % (months[mm - 1], dd)
    rows = [("Email", '<a href="mailto:%s">%s</a>' % (esc(p["email"]), esc(p["email"]))),
            ("Desk phone", "(503) 555-0142, extension %s" % esc(p["ext"])),
            ("Mobile", esc(p["mobile"] or "")),
            ("Office", "%s, %s" % (esc(p["office_name"]), esc(p["line1"]))),
            ("Desk", esc(p["desk"] or "")),
            ("Department", '<a href="/people?dept=%s">%s</a>' % (esc(p["dept"]), esc(p["dept_name"]))),
            ("Manager", person_link(mgr) if mgr else '<span class="muted">None</span>'),
            ("Employee number", esc(p["employee_no"])),
            ("Employment", esc(p["employment"])),
            ("Joined", "%s %d" % (months[start.month - 1], start.year)),
            ("Birthday", esc(bday))]
    dl = "".join("<dt>%s</dt><dd>%s</dd>" % (k, v) for k, v in rows)
    edit = '<a class="btn" href="/account">Edit my profile</a>' if req.account["id"] == p["id"] else ""
    body = """<div class="profile-head">%s<div class="ph-text"><h1>%s%s</h1><div class="ph-title">%s</div><div class="muted">%s, %s</div>%s</div>
<div class="page-actions">%s<a class="btn" href="/people/%s/vcard">Download contact card</a><a class="btn" href="/org?root=%s">View in org chart</a></div></div>
<div class="grid-3"><div class="col-2">%s%s</div><div>%s%s</div></div>""" % (
        avatar(p, "xl"), esc(full(p)), ' <span class="pronouns">%s</span>' % esc(p["pronouns"]) if p["pronouns"] else "",
        esc(p["title"]), esc(p["dept_name"]), esc(p["office_name"]), status, edit, esc(p["handle"]), esc(p["handle"]),
        card("Contact and role", '<dl class="facts">%s</dl>' % dl),
        card("About", ('<p>%s</p>' % esc(p["bio"]) if p["bio"] else '<p class="muted">No bio yet.</p>') +
             ('<div class="chips">%s</div>' % skills if skills else "")),
        card("Reports to", '<div class="chain">%s</div>' % chain_html),
        card("Direct reports (%d)" % len(reps), '<ul class="plain-list people-mini">%s</ul>' % rep_html))
    return layout(req, full(p), body, "people", crumbs=[("People", "/people"), (full(p), None)])


@app.get("/people/<handle>/vcard")
def vcard(req, handle):
    p = app.db.q1("SELECT * FROM people WHERE handle = ?", (handle,))
    if not p:
        raise not_found()
    lines = ["BEGIN:VCARD", "VERSION:3.0", "N:%s;%s;;;" % (p["last"], p["first"]), "FN:%s" % full(p),
             "ORG:%s;%s" % (COMPANY, app.db.val("SELECT name FROM departments WHERE code = ?", (p["dept"],))),
             "TITLE:%s" % p["title"], "EMAIL;TYPE=WORK:%s" % p["email"], "TEL;TYPE=WORK:(503) 555-0142 ext. %s" % p["ext"],
             "TEL;TYPE=CELL:%s" % (p["mobile"] or ""), "END:VCARD", ""]
    return download("\r\n".join(lines).encode("utf-8"), "text/vcard; charset=utf-8", "%s.vcf" % p["handle"])


@app.get("/account")
def account_page(req, errors=None, values=None):
    me = load_account(app.db, req.account["email"])
    v = values or me
    e = errors or {}
    form = """<form method="post" action="/account" class="form narrow">%s%s%s%s<div class="form-actions"><button class="btn btn-primary" type="submit">Save profile</button>
<a class="btn btn-link" href="/people/%s">Cancel</a></div></form>""" % (
        field("Mobile", "mobile", v.get("mobile") or "", error=e.get("mobile"), hint="Shown on your profile. Format (503) 555-0100."),
        select("Pronouns", "pronouns", ["she/her", "he/him", "they/them"], v.get("pronouns") or "", blank="Not shown"),
        field("Skills", "skills", v.get("skills") or "", error=e.get("skills"), hint="Separate skills with commas."),
        textarea("About you", "bio", v.get("bio") or "", rows=4, error=e.get("bio"), hint="Up to 400 characters."),
        esc(me["handle"]))
    body = page_head("Edit my profile", "Your name, title, team and manager come from People & Culture. Ask them to change those.") + card("Profile", form)
    return layout(req, "Edit my profile", body, "people", crumbs=[("People", "/people"), (full(me), "/people/" + me["handle"]), ("Edit", None)])


@app.post("/account")
def account_save(req):
    vals = {"mobile": req.field("mobile"), "pronouns": req.field("pronouns"), "skills": req.field("skills"), "bio": req.field("bio")}
    e = {}
    if vals["mobile"] and not re.match(r"^\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}$", vals["mobile"]):
        e["mobile"] = "Enter a 10 digit phone number, for example (503) 555-0100."
    if len(vals["bio"]) > 400:
        e["bio"] = "Keep it to 400 characters (this is %d)." % len(vals["bio"])
    if len(vals["skills"]) > 200:
        e["skills"] = "Keep the skills list under 200 characters."
    if e:
        return account_page(req, e, vals)
    me = req.account
    app.db.update("people", {"id": me["id"]}, {"mobile": vals["mobile"] or None, "pronouns": vals["pronouns"] or None,
                                               "skills": vals["skills"] or None, "bio": vals["bio"] or None})
    app.db.log(me["email"], "profile.updated", "people", me["handle"], vals)
    req.flash("ok", "Your profile is saved.")
    return redirect("/people/%s" % me["handle"])


# ------------------------------------------------------------------------------------------------ org chart
@app.get("/org")
def org(req):
    root_h = req.arg("root")
    root = app.db.q1("SELECT * FROM people WHERE handle = ?", (root_h,)) if root_h else \
        app.db.q1("SELECT * FROM people WHERE manager_id IS NULL ORDER BY id LIMIT 1")
    if not root:
        raise not_found("There is no one with that address in the directory.")
    depth = max(1, min(3, req.int_arg("depth", 2)))

    def more(p, n):
        return ('<a class="org-more" href="/org?root=%s">Show team (%d)</a>' % (esc(p["handle"]), n)) if n else ""

    def box(p, cls, n, show_more, dept=True):
        dname = app.db.val("SELECT name FROM departments WHERE code = ?", (p["dept"],)) if dept else ""
        return ('<div class="org-box%s">%s<div><a href="/people/%s" class="org-name">%s</a><div class="org-title">%s</div>'
                '%s%s</div></div>') % (cls, avatar(p, "xs" if "leaf" in cls else "sm"), esc(p["handle"]), esc(full(p)),
                                       esc(p["title"]), ('<div class="org-dept">%s</div>' % esc(dname)) if dname else "",
                                       more(p, n) if show_more else "")

    def column(p, level):
        """The people under p, stacked in a column (levels 2 and 3), so a big team grows down, not sideways."""
        reps = reports_of(p["id"])
        if not reps or level > depth:
            return ""
        items = []
        for r in reps:
            sub = reports_of(r["id"])
            inner = ""
            if sub and level < depth:
                inner = '<ul class="org-sub">%s</ul>' % "".join(
                    '<li>%s<a href="/people/%s">%s</a><span class="org-sub-title">%s</span>%s</li>' % (
                        avatar(x, "xs"), esc(x["handle"]), esc(full(x)), esc(x["title"]),
                        (' <a class="org-more" href="/org?root=%s">Team (%d)</a>' % (esc(x["handle"]), len(reports_of(x["id"]))))
                        if reports_of(x["id"]) else "") for x in sub)
            items.append('<li>%s%s</li>' % (box(r, " leaf", len(sub), not inner, dept=False), inner))
        return '<ol class="org-leaves">%s</ol>' % "".join(items)

    def first_level(r):
        n = len(reports_of(r["id"]))
        return box(r, "", n, depth == 1) + (column(r, 2) if depth >= 2 else "")

    reps0 = reports_of(root["id"])
    head = box(root, " root", len(reps0), False)
    if not reps0:
        tree = '<ul class="org-tree"><li>%s</li></ul>' % head
    elif len(reps0) <= 7:
        tree = '<ul class="org-tree"><li>%s<ul>%s</ul></li></ul>' % (head, "".join("<li>%s</li>" % first_level(r) for r in reps0))
    else:
        # a wide team: the direct reports wrap in a grid under one line from the manager
        tree = ('<div class="org-wide"><div class="org-wide-head">%s</div><ul class="org-grid">%s</ul></div>'
                % (head, "".join('<li>%s</li>' % first_level(r) for r in reps0)))

    chain = chain_above(root)
    up = " <span class=\"sep\">&rsaquo;</span> ".join('<a href="/org?root=%s">%s</a>' % (esc(c["handle"]), esc(full(c))) for c in chain)
    total = count_under(root["id"])
    ctrl = ('<form class="inline-form" method="get" action="/org"><input type="hidden" name="root" value="%s">%s'
            '<button class="btn" type="submit">Show</button></form>') % (
        esc(root["handle"]), select("Levels shown", "depth", [("1", "1 level"), ("2", "2 levels"), ("3", "3 levels")], str(depth)))
    body = page_head("Org chart", "%s and %s in their organisation" % (esc(full(root)), plural(total, "person", "people")), ctrl)
    if chain:
        body += '<div class="org-up">Reports up to: %s</div>' % up
    body += '<div class="org-scroll">%s</div>' % tree
    return layout(req, "Org chart", body, "org", wide=True)


def count_under(pid):
    n = 0
    stack = [pid]
    while stack:
        cur = stack.pop()
        kids = [r["id"] for r in app.db.q("SELECT id FROM people WHERE manager_id = ?", (cur,))]
        n += len(kids)
        stack += kids
    return n


# ------------------------------------------------------------------------------------------------ leave
def balances(pid, year):
    out = []
    types = app.db.q("SELECT * FROM leave_types ORDER BY sort")
    for t in types:
        if not t["tracked"]:
            continue
        b = app.db.q1("SELECT * FROM leave_balances WHERE person_id = ? AND type_code = ? AND year = ?", (pid, t["code"], year))
        if not b:
            continue
        used = app.db.val("SELECT SUM(days) FROM leave_requests WHERE person_id = ? AND type_code = ? AND status = 'approved' "
                          "AND substr(start_date, 1, 4) = ?", (pid, t["code"], str(year)), 0)
        pend = app.db.val("SELECT SUM(days) FROM leave_requests WHERE person_id = ? AND type_code = ? AND status = 'pending' "
                          "AND substr(start_date, 1, 4) = ?", (pid, t["code"], str(year)), 0)
        total = b["entitled"] + b["carried"] + b["adjusted"]
        out.append({"code": t["code"], "name": t["name"], "color": t["color"], "entitled": b["entitled"], "carried": b["carried"],
                    "adjusted": b["adjusted"], "total": total, "used": used, "pending": pend, "available": total - used - pend})
    return out


@app.get("/leave")
def leave_page(req):
    me = req.account
    year = req.int_arg("year", today().year, 2025, 2027)
    bal = balances(me["id"], year)
    cards = []
    for b in bal:
        pct_used = 0 if not b["total"] else min(100, 100.0 * b["used"] / b["total"])
        pct_pend = 0 if not b["total"] else min(100 - pct_used, 100.0 * b["pending"] / b["total"])
        cards.append("""<div class="bal-card"><div class="bal-name"><span class="dot" style="background:%s"></span>%s</div>
<div class="bal-value">%s <span>left</span></div><div class="bar" aria-hidden="true"><span class="used" style="width:%.1f%%;background:%s"></span><span class="pend" style="width:%.1f%%"></span></div>
<div class="bal-meta">%s a year%s, %s taken, %s waiting</div></div>""" % (
            esc(b["color"]), esc(b["name"]), fdays(b["available"]), pct_used, esc(b["color"]), pct_pend,
            fdays(b["entitled"]), (", %s carried over" % fdays(b["carried"])) if b["carried"] else "", fdays(b["used"]),
            fdays(b["pending"])))
    status = req.arg("status")
    where, args = ["l.person_id = ?", "substr(l.start_date, 1, 4) = ?"], [me["id"], str(year)]
    if status:
        where.append("l.status = ?")
        args.append(status)
    reqs = app.db.q("SELECT l.*, t.name AS type_name FROM leave_requests l JOIN leave_types t ON t.code = l.type_code "
                    "WHERE %s ORDER BY l.start_date DESC" % " AND ".join(where), args)
    trs = "".join('<tr><td><a href="/leave/%s">%s</a></td><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td><td>%s</td></tr>' % (
        esc(r["ref"]), esc(r["ref"]), esc(r["type_name"]), fdate(r["start_date"]) + (" (afternoon)" if r["start_part"] == "pm" else ""),
        fdate(r["end_date"]) + (" (morning)" if r["end_part"] == "am" else ""), fdays(r["days"]), pill(r["status"])) for r in reqs)
    filt = ('<form class="inline-form" method="get" action="/leave">%s%s<button class="btn" type="submit">Show</button></form>' % (
        select("Year", "year", [("2025", "2025"), ("2026", "2026"), ("2027", "2027")], str(year)),
        select("Status", "status", [(k, STATUS_LABEL[k]) for k in ("pending", "approved", "rejected", "cancelled")], status,
               blank="Any status")))
    table = ('<div class="table-wrap"><table class="data"><thead><tr><th>Request</th><th>Type</th><th>From</th><th>To</th>'
             '<th class="num">Working days</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div>' % trs) if trs else \
        '<div class="empty">No leave requests for these filters.</div>'
    body = page_head("Leave", "Your balances for %d and your requests" % year,
                     '<a class="btn btn-primary" href="/leave/new">Request leave</a><a class="btn" href="/leave/calendar">Team calendar</a>')
    body += '<div class="bal-grid">%s</div>' % "".join(cards)
    body += card("My requests", filt + table)
    return layout(req, "Leave", body, "leave")


def leave_form(req, v, e):
    me = req.account
    types = [(t["code"], t["name"]) for t in app.db.q("SELECT * FROM leave_types ORDER BY sort")]
    covers = [(str(p["id"]), full(p)) for p in app.db.q(
        "SELECT * FROM people WHERE dept = ? AND id != ? AND status = 'active' ORDER BY first, last", (me["dept"], me["id"]))]
    bal = balances(me["id"], today().year)
    side = "".join('<li><span class="dot" style="background:%s"></span>%s <b>%s</b> left</li>' % (
        esc(b["color"]), esc(b["name"]), fdays(b["available"])) for b in bal)
    mgr = person(me["manager_id"])
    form = """<form method="post" action="/leave/new" class="form">%s<div class="row-2">%s%s</div><div class="row-2">%s%s</div>%s%s
<div class="form-actions"><button class="btn btn-primary" type="submit">Send request</button><a class="btn btn-link" href="/leave">Cancel</a></div></form>""" % (
        select("Leave type", "type", [(c, n) for c, n in types], v.get("type", ""), required=True, error=e.get("type"), blank="Choose a type"),
        field("First day", "start", v.get("start", ""), type_="date", required=True, error=e.get("start")),
        field("Last day", "end", v.get("end", ""), type_="date", required=True, error=e.get("end")),
        select("First day is", "start_part", [("full", "A full day"), ("pm", "Afternoon only")], v.get("start_part", "full")),
        select("Last day is", "end_part", [("full", "A full day"), ("am", "Morning only")], v.get("end_part", "full")),
        select("Who covers for you", "cover", covers, v.get("cover", ""), blank="No one needed", error=e.get("cover"),
               hint="Needed when you are away for more than two working days."),
        textarea("Note for your manager", "note", v.get("note", ""), rows=3, error=e.get("note")))
    if e.get("_form"):
        form = '<div class="form-error" role="alert">%s</div>' % esc(e["_form"]) + form
    aside = card("Your balances", '<ul class="plain-list">%s</ul>' % side) + card(
        "Who approves", '<p>%s</p><p class="muted small">Weekends and company holidays are not counted.</p>' % (
            person_link(mgr) if mgr else "People & Culture"))
    body = page_head("Request leave") + '<div class="grid-3"><div class="col-2">%s</div><div>%s</div></div>' % (card("Details", form), aside)
    return layout(req, "Request leave", body, "leave", crumbs=[("Leave", "/leave"), ("Request leave", None)])


@app.get("/leave/new")
def leave_new(req):
    return leave_form(req, {"start": req.arg("start"), "end": req.arg("end"), "type": req.arg("type")}, {})


@app.post("/leave/new")
def leave_create(req):
    me = req.account
    v = {k: req.field(k) for k in ("type", "start", "end", "start_part", "end_part", "cover", "note")}
    e = {}
    t = app.db.q1("SELECT * FROM leave_types WHERE code = ?", (v["type"],))
    if not t:
        e["type"] = "Choose a leave type."
    a = parse_date(v["start"])
    b = parse_date(v["end"]) if v["end"] else a
    if not a:
        e["start"] = "Enter the first day, for example 2026-11-02."
    if v["end"] and not b:
        e["end"] = "Enter the last day, for example 2026-11-06."
    sp = v["start_part"] if v["start_part"] in ("full", "pm") else "full"
    ep = v["end_part"] if v["end_part"] in ("full", "am") else "full"
    days = 0
    if a and b and not e:
        if b < a:
            e["end"] = "The last day is before the first day."
        elif t and t["code"] not in ("SICK", "JURY", "BRV") and a < today():
            e["start"] = "%s cannot start in the past. Record past sick days as Sick leave." % t["name"]
        elif (b - a).days > 120:
            e["end"] = "Requests longer than 120 days are arranged with People & Culture."
        elif a.year != b.year:
            e["end"] = "Split requests that cross the new year into two, one for each year."
        else:
            if a == b and sp == "pm" and ep == "am":
                e["end_part"] = "A single day cannot be both afternoon only and morning only."
            days = working_days(a, b, sp, "full" if a == b else ep)
            if a == b and ep == "am":
                days = 0.5 if days else 0
            if days <= 0:
                e["_form"] = "Those dates are all weekends or company holidays, so there is nothing to request."
            clash = app.db.q1("SELECT * FROM leave_requests WHERE person_id = ? AND status IN ('pending', 'approved') AND "
                              "NOT (end_date < ? OR start_date > ?) LIMIT 1", (me["id"], a.isoformat(), b.isoformat()))
            if clash:
                e["_form"] = "You already have leave from %s to %s (%s). Change or cancel that request first." % (
                    fdate(clash["start_date"]), fdate(clash["end_date"]), clash["ref"])
            if t and t["tracked"] and days > 0 and "_form" not in e:
                bal = next((x for x in balances(me["id"], a.year) if x["code"] == t["code"]), None)
                if bal and days > bal["available"] + 1e-9:
                    e["_form"] = "You have %s of %s left in %d and this request needs %s." % (
                        fdays(bal["available"]), t["name"], a.year, fdays(days))
            if days > 2 and not v["cover"] and t and t["code"] in ("VAC", "PAR", "UNP"):
                e["cover"] = "Choose who covers for you while you are away for more than two working days."
    if len(v["note"]) > 500:
        e["note"] = "Keep the note under 500 characters."
    if e:
        return leave_form(req, v, e)
    ref = next_ref("LV-%s-" % str(a.year)[2:], "leave_requests")
    lid = app.db.insert("leave_requests", {
        "ref": ref, "person_id": me["id"], "type_code": t["code"], "start_date": a.isoformat(), "end_date": b.isoformat(),
        "start_part": sp, "end_part": ep if a != b else ("am" if ep == "am" else "full"), "days": days,
        "note": v["note"] or None, "cover_id": int(v["cover"]) if v["cover"].isdigit() else None, "status": "pending",
        "approver_id": me["manager_id"], "created_at": now_iso(), "decided_at": None, "decision_note": None})
    app.db.log(me["email"], "leave.requested", "leave_requests", ref,
               {"type": t["code"], "start": a.isoformat(), "end": b.isoformat(), "days": days, "id": lid})
    mgr = person(me["manager_id"])
    notify.leave_requested(app.db, me["email"], ref, who(me), who(mgr), t["name"], span_text(a.isoformat(), b.isoformat()),
                           fdays(days))
    msg = "Request %s sent to %s for approval." % (ref, full(mgr) if mgr else "People & Culture")
    if t["code"] == "VAC" and days >= 5 and (a - today()).days < 14:
        msg += " This is less than 14 days' notice for five or more days, so your manager may ask you to move it."
    req.flash("ok", msg)
    return redirect("/leave/%s" % ref)


@app.get("/leave/calendar")
def leave_calendar(req):
    me = req.account
    m = req.arg("month") or today().strftime("%Y-%m")
    try:
        first = dt.date(int(m[:4]), int(m[5:7]), 1)
    except (ValueError, IndexError):
        first = today().replace(day=1)
    nxt = (first + dt.timedelta(days=32)).replace(day=1)
    prev = (first - dt.timedelta(days=1)).replace(day=1)
    scope = req.arg("team") or "team"
    if scope == "dept":
        ppl = app.db.q("SELECT * FROM people WHERE dept = ? AND status = 'active' ORDER BY last, first", (me["dept"],))
    else:
        mgr_id = me["manager_id"] or me["id"]
        ppl = app.db.q("SELECT * FROM people WHERE (manager_id = ? OR id = ? OR manager_id = ?) AND status = 'active' "
                       "ORDER BY last, first", (mgr_id, mgr_id, me["id"]))
    days = [(first + dt.timedelta(days=i)) for i in range((nxt - first).days)]
    hol = holidays_set()
    tday = today()

    def dcls(d):
        return " ".join(c for c in ("we" if d.weekday() >= 5 or d.isoformat() in hol else "", "today" if d == tday else "") if c)
    head = "".join('<th class="%s">%s<br>%d</th>' % (dcls(d), "MTWTFSS"[d.weekday()], d.day) for d in days)
    rows = []
    for p in ppl:
        lv = app.db.q("SELECT l.*, t.color, t.name AS type_name FROM leave_requests l JOIN leave_types t ON t.code = l.type_code "
                      "WHERE l.person_id = ? AND l.status IN ('approved', 'pending') AND NOT (l.end_date < ? OR l.start_date > ?)",
                      (p["id"], first.isoformat(), days[-1].isoformat()))
        cells = []
        for d in days:
            hit = next((x for x in lv if x["start_date"] <= d.isoformat() <= x["end_date"]), None)
            cls = "we" if d.weekday() >= 5 or d.isoformat() in hol else ""
            tcls = " today" if d == tday else ""
            if hit and not cls:
                half = ((d.isoformat() == hit["start_date"] and hit["start_part"] == "pm")
                        or (d.isoformat() == hit["end_date"] and hit["end_part"] == "am"))
                cells.append('<td class="off%s%s%s" style="background-color:%s" title="%s%s: %s"></td>' % (
                    " pend" if hit["status"] == "pending" else "", " half" if half else "", tcls, esc(hit["color"]),
                    esc(hit["type_name"]), ", half day" if half else "", esc(STATUS_LABEL[hit["status"]])))
            else:
                cells.append('<td class="%s"></td>' % (cls + tcls).strip())
        rows.append('<tr><th class="who">%s</th>%s</tr>' % (person_link(p), "".join(cells)))
    legend = "".join('<span class="lg"><span class="dot" style="background:%s"></span>%s</span>' % (esc(t["color"]), esc(t["name"]))
                     for t in app.db.q("SELECT * FROM leave_types ORDER BY sort LIMIT 4"))
    nav = ('<div class="month-nav"><a class="btn" href="/leave/calendar?month=%s&team=%s">Previous month</a><b>%s</b>'
           '<a class="btn" href="/leave/calendar?month=%s&team=%s">Next month</a>'
           '<a class="btn btn-link" href="/leave/calendar?month=%s&team=%s">%s</a></div>') % (
        prev.strftime("%Y-%m"), scope, first.strftime("%B %Y"), nxt.strftime("%Y-%m"), scope, first.strftime("%Y-%m"),
        "dept" if scope == "team" else "team", "Show my whole department" if scope == "team" else "Show my team only")
    body = page_head("Team calendar", "Who is away, from approved and waiting requests") + nav + \
        '<div class="legend">%s<span class="lg"><span class="dot striped"></span>Waiting for approval</span></div>' % legend + \
        '<div class="table-wrap"><table class="cal"><thead><tr><th></th>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, "".join(rows))
    return layout(req, "Team calendar", body, "leave", crumbs=[("Leave", "/leave"), ("Team calendar", None)], wide=True)


def leave_row(ref):
    r = app.db.q1("SELECT l.*, t.name AS type_name FROM leave_requests l JOIN leave_types t ON t.code = l.type_code WHERE l.ref = ?", (ref,))
    if not r:
        raise not_found("There is no leave request with that number.")
    return r


@app.get("/leave/<ref>")
def leave_detail(req, ref):
    r = leave_row(ref)
    me = req.account
    if r["person_id"] != me["id"] and r["approver_id"] != me["id"] and me["role"] not in ("people", "admin"):
        raise HttpError(403, "Not your request", "You can only see your own leave requests and the ones you approve.")
    who = person(r["person_id"])
    appr = person(r["approver_id"])
    cover = person(r["cover_id"])
    rows = [("Request", esc(r["ref"])), ("Person", person_link(who)), ("Type", esc(r["type_name"])),
            ("First day", fdate(r["start_date"]) + (" (afternoon only)" if r["start_part"] == "pm" else "")),
            ("Last day", fdate(r["end_date"]) + (" (morning only)" if r["end_part"] == "am" else "")),
            ("Working days", fdays(r["days"])), ("Covered by", person_link(cover) if cover else "No one named"),
            ("Note", esc(r["note"] or "")), ("Approver", person_link(appr) if appr else "People & Culture"),
            ("Sent", fdatetime(r["created_at"])), ("Status", pill(r["status"]))]
    if r["decided_at"]:
        rows.append(("Decided", fdatetime(r["decided_at"])))
    if r["decision_note"]:
        rows.append(("Approver's note", esc(r["decision_note"])))
    dl = '<dl class="facts">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % (k, v) for k, v in rows)
    actions = ""
    if r["person_id"] == me["id"] and r["status"] in ("pending", "approved") and r["end_date"] >= today().isoformat():
        actions = ('<form method="post" action="/leave/%s/cancel" class="inline-form">%s'
                   '<button class="btn btn-danger" type="submit">Cancel this request</button></form>') % (
            esc(ref), field("Reason for cancelling", "reason", "", fid="f_cancel_reason"))
    if r["approver_id"] == me["id"] and r["status"] == "pending":
        actions = decision_form("/approvals/leave/%s" % ref, [("approve", "Approve"), ("reject", "Decline")])
    body = page_head("Leave request %s" % ref, esc(r["type_name"])) + card("Details", dl) + (card("Actions", actions) if actions else "")
    return layout(req, "Leave request %s" % ref, body, "leave", crumbs=[("Leave", "/leave"), (ref, None)])


@app.post("/leave/<ref>/cancel")
def leave_cancel(req, ref):
    r = leave_row(ref)
    me = req.account
    if r["person_id"] != me["id"]:
        raise HttpError(403, "Not your request", "You can only cancel your own leave.")
    if r["status"] not in ("pending", "approved"):
        req.flash("error", "This request is already %s." % STATUS_LABEL[r["status"]].lower())
        return redirect("/leave/%s" % ref)
    app.db.update("leave_requests", {"ref": ref}, {"status": "cancelled", "decided_at": now_iso(),
                                                   "decision_note": req.field("reason") or r["decision_note"]})
    app.db.log(me["email"], "leave.cancelled", "leave_requests", ref, {"reason": req.field("reason")})
    req.flash("ok", "Request %s is cancelled and the days are back in your balance." % ref)
    return redirect("/leave/%s" % ref)


def decision_form(action, buttons):
    btns = "".join('<button class="btn %s" type="submit" name="decision" value="%s">%s</button>' % (
        "btn-primary" if v == "approve" else ("btn-danger" if v == "reject" else ""), v, esc(t)) for v, t in buttons)
    return '<form method="post" action="%s" class="form">%s<div class="form-actions">%s</div></form>' % (
        esc(action), textarea("Note to the requester", "note", "", rows=2, hint="Needed when you decline or return it."), btns)


# ------------------------------------------------------------------------------------------------ expenses: policy check
def categories():
    return {c["code"]: c for c in app.db.q("SELECT * FROM expense_categories ORDER BY sort")}


def setting_policy():
    """The policy numbers, from the seed's settings row (company.POLICY on the host), cached per database."""
    raw = app.db.val("SELECT v FROM settings WHERE k = 'policy'", default="{}")
    P = json.loads(raw)
    return {"receipt": P.get("receipt_threshold_cents", 2500), "meal_day": P.get("meal_daily_cap_cents", 7500),
            "client_head": P.get("client_meal_cap_per_head_cents", 12000), "hotel": P.get("hotel_cap_cents", 25000),
            "hotel_hc": P.get("hotel_cap_high_cost_cents", 32500), "mile": P.get("mileage_cents_per_mile", 67),
            "within": P.get("submit_within_days", 60), "finance": P.get("finance_review_over_cents", 250000),
            "hc": P.get("high_cost_cities", ["Seattle", "San Francisco", "New York", "Boston", "Washington"])}


def line_flags(line, claim_lines, cats, receipt_ids, other_lines=(), as_of=None):
    """Every policy message for one line: [(level, text)], level 'block' (must be fixed before submit) or 'warn'.

 as_of: the day the claim was sent (a claim already submitted is judged as it stood then), else today."""
    P = setting_policy()
    out = []
    c = cats.get(line["category"])
    amt = line["amount_cents"] or 0
    if amt >= P["receipt"] and not c["mileage"] and line["id"] not in receipt_ids:
        if line["no_receipt_reason"]:
            out.append(("warn", "No receipt: %s" % line["no_receipt_reason"]))
        else:
            out.append(("block", "Receipt needed for %s or more" % money(P["receipt"])))
    just = (line["justification"] or "").strip()
    over = None
    if line["category"] == "MEAL":
        day_total = sum(x["amount_cents"] for x in claim_lines if x["category"] == "MEAL" and x["date"] == line["date"])
        if day_total > P["meal_day"]:
            over = "Meals on %s total %s, over the %s daily cap" % (fdate(line["date"]), money(day_total), money(P["meal_day"]))
    elif line["category"] == "LODG":
        nights = line["nights"] or 1
        per = amt / float(nights)
        cap = c["cap_cents"] or P["hotel"]
        if any(city.lower() in ((line["description"] or "") + " " + (line["merchant"] or "")).lower() for city in P["hc"]):
            cap = P["hotel_hc"]
        if per > cap:
            over = "%s a night, over the %s nightly cap" % (money(per), money(cap))
    elif c["cap_basis"] == "attendee" and c["cap_cents"]:
        n = line["attendee_count"] or 0
        if n and amt / float(n) > c["cap_cents"]:
            over = "%s per attendee, over the %s cap" % (money(amt / float(n)), money(c["cap_cents"]))
    elif c["cap_basis"] == "month" and c["cap_cents"] and amt > c["cap_cents"]:
        over = "Over the %s monthly allowance" % money(c["cap_cents"])
    if over:
        out.append(("warn" if just else "block", over + (": " + just if just else "; add a reason")))
    if c["needs_attendees"] and (not (line["attendees"] or "").strip() or not line["attendee_count"]):
        out.append(("block", "List the attendees and how many there were"))
    if line["category"] == "AIR":
        out.append(("warn" if just else "block", "Flights are booked on Halcyra" + (": " + just if just else "; add a reason")))
    if line["category"] == "SOFT":
        out.append(("warn", "Software needs IT's agreement"))
    try:
        age = ((as_of or today()) - dt.date.fromisoformat(line["date"])).days
    except ValueError:
        age = 0
    if age > P["within"]:
        out.append(("warn" if just else "block", "More than %d days old" % P["within"] + (": " + just if just else "; add a reason")))
    for o in other_lines:
        if o["date"] == line["date"] and o["amount_cents"] == amt and (o["merchant"] or "").lower() == (line["merchant"] or "").lower():
            out.append(("warn", "Looks like a line already claimed on %s" % o["ref"]))
            break
    return out


def claim_view(claim):
    lines = app.db.q("SELECT * FROM expense_lines WHERE claim_id = ? ORDER BY line_no", (claim["id"],))
    rec = {}
    for r in app.db.q("SELECT r.* FROM receipts r JOIN expense_lines l ON l.id = r.line_id WHERE l.claim_id = ?", (claim["id"],)):
        rec.setdefault(r["line_id"], r)
    cats = categories()
    others = app.db.q("SELECT l.*, c.ref FROM expense_lines l JOIN expense_claims c ON c.id = l.claim_id WHERE c.person_id = ? "
                      "AND c.id != ? AND c.status != 'rejected'", (claim["person_id"], claim["id"]))
    as_of = None
    if claim["status"] not in ("draft", "returned") and claim["submitted_at"]:
        as_of = dt.date.fromisoformat(claim["submitted_at"][:10])
    flags = {ln["id"]: line_flags(ln, lines, cats, set(rec), others, as_of) for ln in lines}
    total = sum(ln["amount_cents"] for ln in lines)
    return lines, rec, flags, total, cats


def claim_row(ref):
    c = app.db.q1("SELECT * FROM expense_claims WHERE ref = ?", (ref,))
    if not c:
        raise not_found("There is no expense claim with that number.")
    return c


@app.get("/expenses")
def expenses_page(req):
    me = req.account
    status = req.arg("status")
    where, args = ["c.person_id = ?"], [me["id"]]
    if status:
        where.append("c.status = ?")
        args.append(status)
    rows = app.db.q("SELECT c.*, (SELECT COALESCE(SUM(amount_cents), 0) FROM expense_lines WHERE claim_id = c.id) AS total, "
                    "(SELECT COUNT(*) FROM expense_lines WHERE claim_id = c.id) AS n FROM expense_claims c WHERE %s "
                    "ORDER BY c.created_at DESC" % " AND ".join(where), args)
    per = 20
    page, pages, off = paginate(len(rows), req.int_arg("page", 1), per)
    trs = "".join('<tr><td><a href="/expenses/%s">%s</a></td><td>%s</td><td>%s</td><td class="num">%d</td><td class="num">%s</td><td>%s</td></tr>' % (
        esc(c["ref"]), esc(c["ref"]), esc(c["title"]), fdate(c["created_at"]), c["n"], money(c["total"]), pill(c["status"]))
        for c in rows[off:off + per])
    opts = [(k, STATUS_LABEL[k]) for k in ("draft", "submitted", "returned", "approved", "finance_review", "paid", "rejected")]
    filt = '<form class="inline-form" method="get" action="/expenses">%s<button class="btn" type="submit">Show</button></form>' % select(
        "Status", "status", opts, status, blank="Any status")
    owed = app.db.val("SELECT COALESCE(SUM(l.amount_cents), 0) FROM expense_lines l JOIN expense_claims c ON c.id = l.claim_id "
                      "WHERE c.person_id = ? AND c.status IN ('submitted', 'approved', 'finance_review')", (me["id"],), 0)
    table = ('<div class="table-wrap"><table class="data"><thead><tr><th>Claim</th><th>Title</th><th>Created</th><th class="num">Lines</th>'
             '<th class="num">Total</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div>' % trs) if trs else \
        '<div class="empty">No claims for these filters.</div>'
    body = page_head("Expenses", "Waiting to be paid to you: %s" % money(owed),
                     '<a class="btn btn-primary" href="/expenses/new">New expense claim</a><a class="btn" href="/wiki/expense-policy">Expense policy</a>')
    body += card("My claims", filt + table + pager(req, page, pages, len(rows), per, "claims"))
    return layout(req, "Expenses", body, "expenses")


def project_options(active_only=True):
    rows = app.db.q("SELECT * FROM projects %s ORDER BY code" % ("WHERE status = 'active'" if active_only else ""))
    return [(p["code"], "%s %s" % (p["code"], p["name"])) for p in rows]


def claim_new_form(req, v, e):
    form = """<form method="post" action="/expenses/new" class="form narrow">%s%s%s<div class="form-actions">
<button class="btn btn-primary" type="submit">Create claim</button><a class="btn btn-link" href="/expenses">Cancel</a></div></form>""" % (
        field("Claim title", "title", v.get("title", ""), required=True, error=e.get("title"), hint="For example: Seattle trip, October 12 to 14"),
        textarea("Business purpose", "purpose", v.get("purpose", ""), rows=2, required=True, error=e.get("purpose")),
        select("Project", "project", project_options(), v.get("project", ""), required=True, error=e.get("project"),
               blank="Choose a project", hint="Use P-0001 for studio and overhead costs."))
    body = page_head("New expense claim", "Start the claim, then add each expense with its receipt.") + card("Claim", form)
    return layout(req, "New expense claim", body, "expenses", crumbs=[("Expenses", "/expenses"), ("New claim", None)])


@app.get("/expenses/new")
def claim_new(req):
    return claim_new_form(req, {}, {})


@app.post("/expenses/new")
def claim_create(req):
    me = req.account
    v = {k: req.field(k) for k in ("title", "purpose", "project")}
    e = {}
    if not v["title"]:
        e["title"] = "Give the claim a title."
    elif len(v["title"]) > 80:
        e["title"] = "Keep the title under 80 characters."
    if not v["purpose"]:
        e["purpose"] = "Say what the business purpose was."
    if not app.db.q1("SELECT 1 AS x FROM projects WHERE code = ? AND status = 'active'", (v["project"],)):
        e["project"] = "Choose a project."
    if e:
        return claim_new_form(req, v, e)
    ref = next_ref("EXP-%s-" % today().strftime("%y"), "expense_claims")
    app.db.insert("expense_claims", {"ref": ref, "person_id": me["id"], "title": v["title"], "purpose": v["purpose"],
                                     "project_code": v["project"], "status": "draft", "created_at": now_iso(),
                                     "approver_id": me["manager_id"]})
    app.db.log(me["email"], "expense.claim_created", "expense_claims", ref, v)
    req.flash("ok", "Claim %s is started. Add your expenses below." % ref)
    return redirect("/expenses/%s" % ref)


def line_fields(v, e, cats, claim):
    cat_opts = [(c["code"], c["name"]) for c in cats.values()]
    return """<div class="row-3">%s%s%s</div><div class="row-3">%s%s%s</div><div class="row-2">%s%s</div><div class="row-2">%s%s</div>%s
<div class="receipt-box">%s%s%s</div>""" % (
        field("Date", "date", v.get("date", ""), type_="date", required=True, error=e.get("date")),
        select("Category", "category", cat_opts, v.get("category", ""), required=True, error=e.get("category"), blank="Choose a category"),
        field("Amount", "amount", v.get("amount", ""), required=True, error=e.get("amount"), inputmode="decimal",
              hint="US dollars, for example 42.50. For mileage, leave it empty."),
        field("Merchant", "merchant", v.get("merchant", ""), error=e.get("merchant"), hint="As written on the receipt."),
        field("Miles", "miles", v.get("miles", ""), error=e.get("miles"), inputmode="decimal", hint="Mileage only. 67 cents a mile."),
        field("Nights", "nights", v.get("nights", ""), error=e.get("nights"), inputmode="numeric", hint="Lodging only."),
        field("Description", "description", v.get("description", ""), error=e.get("description")),
        select("Line project", "line_project", project_options(), v.get("line_project", claim["project_code"] or "")),
        field("Attendees", "attendees", v.get("attendees", ""), error=e.get("attendees"),
              hint="Client and team meals: names and companies, separated by commas."),
        field("Number of attendees", "attendee_count", v.get("attendee_count", ""), error=e.get("attendee_count"), inputmode="numeric"),
        textarea("Reason if outside the policy", "justification", v.get("justification", ""), rows=2, error=e.get("justification"),
                 hint="Needed when a line is over a cap, older than 60 days, or a flight bought outside Halcyra."),
        field("Receipt", "receipt", "", type_="file", error=e.get("receipt"), accept=".pdf,.png,.jpg,.jpeg",
              hint="PDF, PNG or JPEG, up to 10 MB. Needed for $25.00 or more."),
        checkbox("I have lost the receipt", "lost", v.get("lost") == "1"),
        field("What happened to the receipt", "no_receipt_reason", v.get("no_receipt_reason", ""), error=e.get("no_receipt_reason")))


@app.get("/expenses/<ref>")
def claim_detail(req, ref, v=None, e=None):
    c = claim_row(ref)
    me = req.account
    mine = c["person_id"] == me["id"]
    if not mine and c["approver_id"] != me["id"] and me["role"] not in ("finance", "admin"):
        raise HttpError(403, "Not your claim", "You can only see your own claims and the ones you approve.")
    lines, rec, flags, total, cats = claim_view(c)
    editable = mine and c["status"] in ("draft", "returned")
    trs = []
    for ln in lines:
        r = rec.get(ln["id"])
        fl = flags[ln["id"]]
        flag_html = "".join('<div class="flag flag-%s">%s</div>' % (lvl if editable else "warn", esc(t)) for lvl, t in fl) or '<span class="ok-mark">In policy</span>'
        if r:
            rcell = '<a href="/receipts/%d" target="_blank">%s</a>' % (r["id"], esc(r["filename"]))
            if editable:
                rcell += ('<form method="post" action="/expenses/%s/lines/%d/receipt/remove" class="inline">'
                          '<button class="btn-link small" type="submit">Remove receipt</button></form>') % (esc(ref), ln["line_no"])
        elif editable and not cats[ln["category"]]["mileage"]:
            rcell = ('<form method="post" action="/expenses/%s/lines/%d/receipt" enctype="multipart/form-data" class="attach">'
                     '<label for="rc_%d">Receipt for line %d</label><input type="file" id="rc_%d" name="receipt" accept=".pdf,.png,.jpg,.jpeg">'
                     '<button class="btn small" type="submit">Attach receipt</button></form>') % (esc(ref), ln["line_no"], ln["line_no"], ln["line_no"], ln["line_no"])
        else:
            rcell = '<span class="muted">None</span>'
        extra = []
        if ln["miles"]:
            extra.append("%g miles" % ln["miles"])
        if ln["nights"] and "night" not in (ln["description"] or "").lower():
            extra.append(plural(ln["nights"], "night"))
        if ln["attendees"]:
            extra.append("Attendees (%s): %s" % (ln["attendee_count"] or "?", ln["attendees"]))
        acts = ""
        if editable:
            acts = ('<a class="btn small" href="/expenses/%s/lines/%d">Edit line %d</a>'
                    '<form method="post" action="/expenses/%s/lines/%d/delete" class="inline"><button class="btn small btn-danger" type="submit">Remove line %d</button></form>') % (
                esc(ref), ln["line_no"], ln["line_no"], esc(ref), ln["line_no"], ln["line_no"])
        trs.append('<tr><td class="num">%d</td><td>%s</td><td>%s</td><td><b>%s</b><div class="meta">%s%s</div></td><td>%s</td>'
                   '<td class="num">%s</td><td>%s</td><td>%s</td><td class="acts">%s</td></tr>' % (
                       ln["line_no"], fdate(ln["date"]), esc(cats[ln["category"]]["name"]), esc(ln["merchant"]), esc(ln["description"] or ""),
                       ("<br>" + esc("; ".join(extra))) if extra else "", esc(ln["project_code"] or ""), money(ln["amount_cents"]),
                       rcell, flag_html, acts))
    blocks = sum(1 for f in flags.values() for lvl, _ in f if lvl == "block")
    warns = sum(1 for f in flags.values() for lvl, _ in f if lvl == "warn")
    check = ""
    if lines and not editable:
        flagged = sum(1 for f in flags.values() if f)
        check = '<div class="check-panel %s"><b>Policy check:</b> %s.</div>' % (
            "ok" if not flagged else "note", "every line was in policy when it was sent" if not flagged else
            "%s flagged when it was sent; the approver saw the reasons" % plural(flagged, "line"))
    elif lines:
        if blocks:
            check = '<div class="check-panel bad"><b>Policy check:</b> %s to fix before you can submit%s.</div>' % (
                plural(blocks, "thing"), (", and %s for your approver" % plural(warns, "note")) if warns else "")
        else:
            check = '<div class="check-panel ok"><b>Policy check:</b> ready to submit%s.</div>' % (
                (", with %s your approver will see" % plural(warns, "note")) if warns else "")
    table = ('<div class="table-wrap"><table class="data lines"><thead><tr><th class="num">Line</th><th>Date</th><th>Category</th><th>Merchant</th>'
             '<th>Project</th><th class="num">Amount</th><th>Receipt</th><th>Policy</th><th></th></tr></thead><tbody>%s</tbody>'
             '<tfoot><tr><td colspan="5">Total</td><td class="num"><b>%s</b></td><td colspan="3"></td></tr></tfoot></table></div>') % (
        "".join(trs), money(total)) if lines else '<div class="empty">No expenses yet. Add the first one below.</div>'
    proj = app.db.q1("SELECT * FROM projects WHERE code = ?", (c["project_code"],))
    owner = person(c["person_id"])
    appr = person(c["approver_id"])
    facts = [("Claim", esc(c["ref"])), ("Employee", person_link(owner)), ("Purpose", esc(c["purpose"] or "")),
             ("Project", esc("%s %s" % (proj["code"], proj["name"])) if proj else ""), ("Approver", person_link(appr) if appr else "Finance"),
             ("Created", fdatetime(c["created_at"]))]
    if c["submitted_at"]:
        facts.append(("Submitted", fdatetime(c["submitted_at"])))
    if c["decided_at"]:
        facts.append(("Decided", fdatetime(c["decided_at"])))
    if c["decision_note"]:
        facts.append(("Approver's note", esc(c["decision_note"])))
    if c["paid_at"]:
        facts.append(("Paid", "%s, %s" % (fdate(c["paid_at"]), esc(c["payment_ref"] or ""))))
    acts = ['<a class="btn" href="/expenses/%s/claim.pdf">Download claim (PDF)</a>' % esc(ref)]
    if editable and lines:
        acts.append('<form method="post" action="/expenses/%s/submit" class="inline"><button class="btn btn-primary" type="submit"%s>Submit for approval</button></form>' % (
            esc(ref), " disabled" if blocks else ""))
    if mine and c["status"] == "submitted":
        acts.append('<form method="post" action="/expenses/%s/recall" class="inline"><button class="btn" type="submit">Recall claim</button></form>' % esc(ref))
    if mine and c["status"] == "draft":
        acts.append('<form method="post" action="/expenses/%s/delete" class="inline"><button class="btn btn-danger" type="submit">Delete draft</button></form>' % esc(ref))
    body = page_head("%s: %s" % (ref, c["title"]), "%s %s" % (pill(c["status"]), money(total)), "".join(acts))
    body += check + card("Expenses", table)
    if editable:
        form = '<form method="post" action="/expenses/%s/lines" enctype="multipart/form-data" class="form">%s%s<div class="form-actions"><button class="btn btn-primary" type="submit">Add expense</button></div></form>' % (
            esc(ref), ('<div class="form-error" role="alert">%s</div>' % esc(e["_form"])) if e and e.get("_form") else "",
            line_fields(v or {}, e or {}, cats, c))
        body += card("Add an expense", form, cls="add-line")
    if c["approver_id"] == me["id"] and c["status"] == "submitted":
        body += card("Your decision", decision_form("/approvals/expenses/%s" % ref,
                                                   [("approve", "Approve"), ("return", "Return for changes"), ("reject", "Reject")]))
    body += card("Claim details", '<dl class="facts">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % (k, x) for k, x in facts))
    return layout(req, "%s %s" % (ref, c["title"]), body, "expenses", crumbs=[("Expenses", "/expenses"), (ref, None)], wide=True)


def parse_line(req, cats, claim):
    v = {k: req.field(k) for k in ("date", "category", "amount", "merchant", "miles", "nights", "description", "line_project",
                                   "attendees", "attendee_count", "justification", "lost", "no_receipt_reason")}
    e = {}
    d = parse_date(v["date"])
    if not d:
        e["date"] = "Enter the date of the expense, for example 2026-10-14."
    elif d > today():
        e["date"] = "The date cannot be in the future."
    elif d < today() - dt.timedelta(days=365):
        e["date"] = "Expenses older than a year cannot be claimed."
    c = cats.get(v["category"])
    if not c:
        e["category"] = "Choose a category."
    amount = None
    miles = None
    nights = None
    if c and c["mileage"]:
        try:
            miles = float(v["miles"])
            if miles <= 0 or miles > 2000:
                raise ValueError
            amount = int(round(miles * setting_policy()["mile"]))
        except ValueError:
            e["miles"] = "Enter the miles driven, for example 18."
        if not v["merchant"]:
            v["merchant"] = "Own car"
    else:
        amount = parse_money(v["amount"])
        if amount is None:
            e["amount"] = "Enter the amount in dollars, for example 42.50."
        elif amount <= 0:
            e["amount"] = "The amount must be more than zero."
        elif amount > 1500000:
            e["amount"] = "Lines over $15,000.00 go through Purchasing, not an expense claim."
        if not v["merchant"]:
            e["merchant"] = "Enter the merchant as written on the receipt."
    if c and c["code"] == "LODG":
        try:
            nights = int(v["nights"])
            if nights < 1 or nights > 60:
                raise ValueError
        except ValueError:
            e["nights"] = "Enter the number of nights."
    count = None
    if v["attendee_count"]:
        try:
            count = int(v["attendee_count"])
            if count < 1 or count > 200:
                raise ValueError
        except ValueError:
            e["attendee_count"] = "Enter how many people were there."
    if c and c["needs_attendees"]:
        if not v["attendees"]:
            e["attendees"] = "List the attendees and their companies."
        if not count:
            e["attendee_count"] = e.get("attendee_count") or "Enter how many people were there."
    if v["lost"] == "1" and not v["no_receipt_reason"]:
        e["no_receipt_reason"] = "Say what happened to the receipt."
    proj = v["line_project"] or claim["project_code"]
    if proj and not app.db.q1("SELECT 1 AS x FROM projects WHERE code = ?", (proj,)):
        e["line_project"] = "Choose a project."
    up = req.files.get("receipt")
    if up:
        ext = os.path.splitext(up["filename"].lower())[1]
        if ext not in RECEIPT_TYPES:
            e["receipt"] = "The receipt must be a PDF, PNG or JPEG file."
        elif len(up["data"]) > MAX_UPLOAD:
            e["receipt"] = "The receipt is larger than 10 MB."
        elif len(up["data"]) == 0:
            e["receipt"] = "That file is empty."
    row = {"date": d.isoformat() if d else None, "category": v["category"], "merchant": v["merchant"],
           "description": v["description"] or None, "amount_cents": amount, "miles": miles, "nights": nights,
           "attendees": v["attendees"] or None, "attendee_count": count, "project_code": proj,
           "justification": v["justification"] or None,
           "no_receipt_reason": (v["no_receipt_reason"] or None) if v["lost"] == "1" else None}
    return v, e, row, up


def store_receipt(line_id, up, actor):
    data = up["data"]
    sha = hashlib.sha256(data).hexdigest()
    folder = os.path.join(app.db.state_dir, "uploads")
    os.makedirs(folder, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", up["filename"])[-80:] or "receipt"
    path = os.path.join(folder, "%s-%s" % (sha[:16], safe))
    with open(path, "wb") as f:
        f.write(data)
    ext = os.path.splitext(safe.lower())[1]
    app.db.ex("DELETE FROM receipts WHERE line_id = ?", (line_id,))
    rid = app.db.insert("receipts", {"line_id": line_id, "filename": up["filename"], "ctype": RECEIPT_TYPES.get(ext, "application/octet-stream"),
                                     "size": len(data), "sha256": sha, "source": "upload", "stored_path": path,
                                     "uploaded_at": now_iso()})
    app.db.log(actor, "expense.receipt_uploaded", "receipts", rid, {"line_id": line_id, "filename": up["filename"],
                                                                     "size": len(data), "sha256": sha})
    return rid


def claim_editable(req, ref):
    c = claim_row(ref)
    if c["person_id"] != req.account["id"]:
        raise HttpError(403, "Not your claim", "You can only change your own claims.")
    if c["status"] not in ("draft", "returned"):
        req.flash("error", "This claim is %s and cannot be changed. Recall it first." % STATUS_LABEL[c["status"]].lower())
        return c, False
    return c, True


@app.post("/expenses/<ref>/lines")
def line_add(req, ref):
    c, ok = claim_editable(req, ref)
    if not ok:
        return redirect("/expenses/%s" % ref)
    cats = categories()
    v, e, row, up = parse_line(req, cats, c)
    if e:
        e["_form"] = "The expense was not added. Check the fields marked below."
        return claim_detail(req, ref, v, e)
    n = app.db.val("SELECT COALESCE(MAX(line_no), 0) FROM expense_lines WHERE claim_id = ?", (c["id"],), 0) + 1
    row.update({"claim_id": c["id"], "line_no": n, "created_at": now_iso()})
    lid = app.db.insert("expense_lines", row)
    app.db.log(req.account["email"], "expense.line_added", "expense_lines", lid, {"claim": ref, "line_no": n,
                                                                                  "category": row["category"], "amount_cents": row["amount_cents"]})
    if up:
        store_receipt(lid, up, req.account["email"])
    req.flash("ok", "Line %d added: %s, %s%s." % (n, row["merchant"], money(row["amount_cents"]), " with its receipt" if up else ""))
    return redirect("/expenses/%s" % ref)


def line_by_no(c, n):
    try:
        n = int(n)
    except ValueError:
        raise not_found()
    ln = app.db.q1("SELECT * FROM expense_lines WHERE claim_id = ? AND line_no = ?", (c["id"], n))
    if not ln:
        raise not_found("That claim has no line %s." % n)
    return ln


@app.get("/expenses/<ref>/lines/<n>")
def line_edit_page(req, ref, n, v=None, e=None):
    c = claim_row(ref)
    if c["person_id"] != req.account["id"]:
        raise HttpError(403, "Not your claim", "You can only change your own claims.")
    ln = line_by_no(c, n)
    cats = categories()
    if v is None:
        v = {"date": ln["date"], "category": ln["category"], "amount": "%.2f" % (ln["amount_cents"] / 100.0) if not cats[ln["category"]]["mileage"] else "",
             "merchant": ln["merchant"], "miles": "%g" % ln["miles"] if ln["miles"] else "", "nights": str(ln["nights"] or ""),
             "description": ln["description"] or "", "line_project": ln["project_code"] or "", "attendees": ln["attendees"] or "",
             "attendee_count": str(ln["attendee_count"] or ""), "justification": ln["justification"] or "",
             "lost": "1" if ln["no_receipt_reason"] else "", "no_receipt_reason": ln["no_receipt_reason"] or ""}
    form = '<form method="post" action="/expenses/%s/lines/%d" enctype="multipart/form-data" class="form">%s%s<div class="form-actions"><button class="btn btn-primary" type="submit">Save line</button><a class="btn btn-link" href="/expenses/%s">Cancel</a></div></form>' % (
        esc(ref), ln["line_no"], ('<div class="form-error" role="alert">%s</div>' % esc(e["_form"])) if e and e.get("_form") else "",
        line_fields(v, e or {}, cats, c), esc(ref))
    body = page_head("Edit line %d of %s" % (ln["line_no"], ref)) + card("Expense", form)
    return layout(req, "Edit line", body, "expenses", crumbs=[("Expenses", "/expenses"), (ref, "/expenses/" + ref), ("Line %d" % ln["line_no"], None)])


@app.post("/expenses/<ref>/lines/<n>")
def line_save(req, ref, n):
    c, ok = claim_editable(req, ref)
    if not ok:
        return redirect("/expenses/%s" % ref)
    ln = line_by_no(c, n)
    v, e, row, up = parse_line(req, categories(), c)
    if e:
        e["_form"] = "The line was not saved. Check the fields marked below."
        return line_edit_page(req, ref, n, v, e)
    app.db.update("expense_lines", {"id": ln["id"]}, row)
    app.db.log(req.account["email"], "expense.line_changed", "expense_lines", ln["id"], {"claim": ref, "line_no": ln["line_no"]})
    if up:
        store_receipt(ln["id"], up, req.account["email"])
    req.flash("ok", "Line %d saved." % ln["line_no"])
    return redirect("/expenses/%s" % ref)


@app.post("/expenses/<ref>/lines/<n>/delete")
def line_delete(req, ref, n):
    c, ok = claim_editable(req, ref)
    if not ok:
        return redirect("/expenses/%s" % ref)
    ln = line_by_no(c, n)
    with app.db.transaction() as db:
        db.ex("DELETE FROM receipts WHERE line_id = ?", (ln["id"],))
        db.ex("DELETE FROM expense_lines WHERE id = ?", (ln["id"],))
        rest = db.q("SELECT id FROM expense_lines WHERE claim_id = ? ORDER BY line_no", (c["id"],))
        for i, r in enumerate(rest, 1):
            db.ex("UPDATE expense_lines SET line_no = ? WHERE id = ?", (i, r["id"]))
    app.db.log(req.account["email"], "expense.line_removed", "expense_lines", ln["id"], {"claim": ref, "line_no": ln["line_no"],
                                                                                         "merchant": ln["merchant"], "amount_cents": ln["amount_cents"]})
    req.flash("ok", "Line %d removed." % ln["line_no"])
    return redirect("/expenses/%s" % ref)


@app.post("/expenses/<ref>/lines/<n>/receipt")
def line_receipt(req, ref, n):
    c, ok = claim_editable(req, ref)
    if not ok:
        return redirect("/expenses/%s" % ref)
    ln = line_by_no(c, n)
    up = req.files.get("receipt")
    if not up or not up["data"]:
        req.flash("error", "Choose a receipt file for line %d first." % ln["line_no"])
        return redirect("/expenses/%s" % ref)
    ext = os.path.splitext(up["filename"].lower())[1]
    if ext not in RECEIPT_TYPES:
        req.flash("error", "The receipt must be a PDF, PNG or JPEG file.")
        return redirect("/expenses/%s" % ref)
    if len(up["data"]) > MAX_UPLOAD:
        req.flash("error", "The receipt is larger than 10 MB.")
        return redirect("/expenses/%s" % ref)
    store_receipt(ln["id"], up, req.account["email"])
    req.flash("ok", "Receipt %s attached to line %d." % (up["filename"], ln["line_no"]))
    return redirect("/expenses/%s" % ref)


@app.post("/expenses/<ref>/lines/<n>/receipt/remove")
def line_receipt_remove(req, ref, n):
    c, ok = claim_editable(req, ref)
    if not ok:
        return redirect("/expenses/%s" % ref)
    ln = line_by_no(c, n)
    app.db.ex("DELETE FROM receipts WHERE line_id = ?", (ln["id"],))
    app.db.log(req.account["email"], "expense.receipt_removed", "receipts", ln["id"], {"claim": ref, "line_no": ln["line_no"]})
    req.flash("ok", "Receipt removed from line %d." % ln["line_no"])
    return redirect("/expenses/%s" % ref)


@app.post("/expenses/<ref>/submit")
def claim_submit(req, ref):
    c, ok = claim_editable(req, ref)
    if not ok:
        return redirect("/expenses/%s" % ref)
    lines, rec, flags, total, cats = claim_view(c)
    if not lines:
        req.flash("error", "Add at least one expense before you submit.")
        return redirect("/expenses/%s" % ref)
    blocks = [(ln["line_no"], t) for ln in lines for lvl, t in flags[ln["id"]] if lvl == "block"]
    if blocks:
        req.flash("error", "Not submitted. Fix these first: " + "; ".join("line %d, %s" % b for b in blocks) + ".")
        return redirect("/expenses/%s" % ref)
    me = req.account
    app.db.update("expense_claims", {"id": c["id"]}, {"status": "submitted", "submitted_at": now_iso(), "approver_id": me["manager_id"],
                                                      "decided_at": None, "decision_note": None})
    app.db.log(me["email"], "expense.claim_submitted", "expense_claims", ref, {"total_cents": total, "lines": len(lines)})
    mgr = person(me["manager_id"])
    notify.claim_submitted(app.db, me["email"], ref, c["title"], who(me), who(mgr), money(total))
    req.flash("ok", "Claim %s for %s is sent to %s for approval." % (ref, money(total), full(mgr) if mgr else "Finance"))
    return redirect("/expenses/%s" % ref)


@app.post("/expenses/<ref>/recall")
def claim_recall(req, ref):
    c = claim_row(ref)
    if c["person_id"] != req.account["id"] or c["status"] != "submitted":
        req.flash("error", "Only a submitted claim of yours can be recalled.")
        return redirect("/expenses/%s" % ref)
    app.db.update("expense_claims", {"id": c["id"]}, {"status": "draft", "submitted_at": None})
    app.db.log(req.account["email"], "expense.claim_recalled", "expense_claims", ref)
    req.flash("ok", "Claim %s is back to draft. Change it and submit again." % ref)
    return redirect("/expenses/%s" % ref)


@app.post("/expenses/<ref>/delete")
def claim_delete(req, ref):
    c = claim_row(ref)
    if c["person_id"] != req.account["id"] or c["status"] != "draft":
        req.flash("error", "Only a draft claim of yours can be deleted.")
        return redirect("/expenses/%s" % ref)
    with app.db.transaction() as db:
        ids = [r["id"] for r in db.q("SELECT id FROM expense_lines WHERE claim_id = ?", (c["id"],))]
        for i in ids:
            db.ex("DELETE FROM receipts WHERE line_id = ?", (i,))
        db.ex("DELETE FROM expense_lines WHERE claim_id = ?", (c["id"],))
        db.ex("DELETE FROM expense_claims WHERE id = ?", (c["id"],))
    app.db.log(req.account["email"], "expense.claim_deleted", "expense_claims", ref)
    req.flash("ok", "Draft %s deleted." % ref)
    return redirect("/expenses")


@app.get("/receipts/<rid>")
def receipt_file(req, rid):
    r = app.db.q1("SELECT r.*, l.claim_id, l.merchant, l.amount_cents, l.date, l.category, l.description, c.person_id, c.approver_id, c.ref "
                  "FROM receipts r JOIN expense_lines l ON l.id = r.line_id JOIN expense_claims c ON c.id = l.claim_id WHERE r.id = ?",
                  (rid,))
    if not r:
        raise not_found("That receipt does not exist.")
    me = req.account
    if me["id"] not in (r["person_id"], r["approver_id"]) and me["role"] not in ("finance", "admin"):
        raise HttpError(403, "Not your receipt", "You can only open receipts on your own claims and the ones you approve.")
    if r["source"] == "upload" and r["stored_path"] and os.path.isfile(r["stored_path"]):
        with open(r["stored_path"], "rb") as f:
            data = f.read()
    else:
        data = draw_receipt(r)
    return download(data, r["ctype"], r["filename"], inline=req.arg("download") != "1")


def draw_receipt(r):
    pdf = PDF(title="Receipt %s" % r["merchant"], author=r["merchant"], width=300, height=480)
    pdf.text(150, 50, r["merchant"], 14, "F2", align="center")
    pdf.text(150, 68, "Thank you for your business", 8, "F1", "#5b6573", align="center")
    pdf.line(24, 84, 276, 84)
    pdf.text(24, 104, "Date", 9, "F2")
    pdf.text(276, 104, fdate(r["date"]), 9, align="right")
    pdf.text(24, 122, "Receipt no.", 9, "F2")
    pdf.text(276, 122, "%06d" % (int(hashlib.sha1(("%s%s" % (r["id"], r["merchant"])).encode()).hexdigest()[:6], 16) % 999999), 9, align="right")
    pdf.line(24, 138, 276, 138)
    pdf.text(24, 160, (r["description"] or r["category"])[:40], 10)
    pdf.text(276, 160, money(r["amount_cents"]), 10, align="right")
    tax = int(round(r["amount_cents"] * 0.0))
    pdf.line(24, 180, 276, 180)
    pdf.text(24, 200, "Total", 11, "F2")
    pdf.text(276, 200, money(r["amount_cents"] + tax), 11, "F2", align="right")
    pdf.text(24, 222, "Paid by card ending 4417", 8, "F1", "#5b6573")
    pdf.text(150, 440, "Keep this receipt for your records", 7, "F1", "#7d8597", align="center")
    return pdf.output()


@app.get("/expenses/<ref>/claim.pdf")
def claim_pdf(req, ref):
    c = claim_row(ref)
    me = req.account
    if me["id"] not in (c["person_id"], c["approver_id"]) and me["role"] not in ("finance", "admin"):
        raise HttpError(403, "Not your claim", "You can only download your own claims.")
    lines, rec, flags, total, cats = claim_view(c)
    owner = person(c["person_id"])
    pdf = PDF(title="Expense claim %s" % ref, author=COMPANY, subject=c["title"])
    pdf.rect(0, 0, 612, 70, fill="#1f4d3a")
    pdf.text(40, 42, "Fernlow Workspace Co.", 16, "F2", "#ffffff")
    pdf.text(572, 36, "Expense claim %s" % ref, 12, "F2", "#ffffff", align="right")
    pdf.text(572, 54, "Printed %s" % fdate(today()), 8, "F1", "#cfe1d6", align="right")
    proj = app.db.q1("SELECT * FROM projects WHERE code = ?", (c["project_code"],))
    appr = person(c["approver_id"]) if c["approver_id"] else None
    facts = [("Employee", "%s, %s (%s)" % (full(owner), owner["title"], owner["employee_no"])), ("Claim", c["title"]),
             ("Purpose", c["purpose"] or ""), ("Project", ("%s %s" % (proj["code"], proj["name"])) if proj else (c["project_code"] or "")),
             ("Status", STATUS_LABEL.get(c["status"], c["status"])),
             ("Submitted", fdatetime(c["submitted_at"]) if c["submitted_at"] else "Not yet"),
             ("Approver", full(appr) if appr else "Finance")]
    if c["decided_at"]:
        facts.append(("Decided", fdatetime(c["decided_at"])))
    if c["decision_note"]:
        facts.append(("Approver's note", c["decision_note"]))
    if c["paid_at"]:
        facts.append(("Paid", "%s, payment %s" % (fdate(c["paid_at"]), c["payment_ref"] or "")))
    y = 100
    for k, val in facts:
        pdf.text(40, y, k, 9, "F2", "#3a4452")
        y = pdf.para(140, y, val, 430, 9) + 3
    rows = []
    for ln in lines:
        what = ln["merchant"] or ""
        if ln["description"]:
            what += ": " + ln["description"]
        rows.append([str(ln["line_no"]), fdate(ln["date"]), cats[ln["category"]]["name"], what, ln["project_code"] or "",
                     money(ln["amount_cents"]), "Yes" if ln["id"] in rec else "No"])
    y = pdf.table(40, y + 12, [("Line", 30, "right"), ("Date", 72, "left"), ("Category", 112, "left"), ("Merchant and description", 168, "left"),
                               ("Project", 50, "left"), ("Amount", 56, "right"), ("Receipt", 44, "center")], rows)
    pdf.text(462, y + 20, "Total", 11, "F2", align="right")
    pdf.text(572, y + 20, money(total), 11, "F2", align="right")
    notes = [(ln["line_no"], t) for ln in lines for lvl, t in flags[ln["id"]]]
    y += 48
    if notes:
        pdf.text(40, y, "Policy notes", 11, "F2", "#1f4d3a")
        y += 16
        for n, t in notes:
            y = pdf.para(40, y, "Line %d. %s" % (n, t), 530, 9) + 4
    else:
        pdf.text(40, y, "Every line is within the Fernlow expense policy.", 9, "F1", "#2c6e3f")
    pdf.text(40, 760, "Finance, %s Approved claims are paid with the next payroll." % COMPANY, 8, "F1", "#718096")
    return download(pdf.output(), "application/pdf", "expense-claim-%s.pdf" % ref)


# ------------------------------------------------------------------------------------------------ approvals
@app.get("/approvals")
def approvals(req):
    me = req.account
    lv = app.db.q("SELECT l.*, t.name AS type_name, p.first, p.last, p.handle, p.avatar FROM leave_requests l "
                  "JOIN leave_types t ON t.code = l.type_code JOIN people p ON p.id = l.person_id "
                  "WHERE l.approver_id = ? AND l.status = 'pending' ORDER BY l.start_date", (me["id"],))
    ex = app.db.q("SELECT c.*, p.first, p.last, p.handle, p.avatar, (SELECT COALESCE(SUM(amount_cents), 0) FROM expense_lines "
                  "WHERE claim_id = c.id) AS total FROM expense_claims c JOIN people p ON p.id = c.person_id "
                  "WHERE c.approver_id = ? AND c.status = 'submitted' ORDER BY c.submitted_at", (me["id"],))
    lv_rows = "".join('<tr><td class="who">%s<a href="/people/%s">%s %s</a></td><td>%s</td><td>%s to %s</td><td class="num">%s</td>'
                      '<td>%s</td><td><a class="btn small" href="/leave/%s">Review %s</a></td></tr>' % (
                          avatar(r, "xs"), esc(r["handle"]), esc(r["first"]), esc(r["last"]), esc(r["type_name"]),
                          fdate(r["start_date"]), fdate(r["end_date"]), fdays(r["days"]), fdate(r["created_at"]), esc(r["ref"]), esc(r["ref"]))
                      for r in lv)
    ex_rows = "".join('<tr><td class="who">%s<a href="/people/%s">%s %s</a></td><td>%s</td><td class="num">%s</td><td>%s</td>'
                      '<td><a class="btn small" href="/expenses/%s">Review %s</a></td></tr>' % (
                          avatar(r, "xs"), esc(r["handle"]), esc(r["first"]), esc(r["last"]), esc(r["title"]), money(r["total"]),
                          fdate(r["submitted_at"]), esc(r["ref"]), esc(r["ref"])) for r in ex)
    done = app.db.q("SELECT l.ref, l.status, l.decided_at, p.first, p.last, 'Leave' AS kind FROM leave_requests l JOIN people p ON p.id = l.person_id "
                    "WHERE l.approver_id = ? AND l.status IN ('approved', 'rejected') AND l.decided_at IS NOT NULL "
                    "UNION ALL SELECT c.ref, c.status, c.decided_at, p.first, p.last, 'Expense' AS kind FROM expense_claims c "
                    "JOIN people p ON p.id = c.person_id WHERE c.approver_id = ? AND c.decided_at IS NOT NULL "
                    "ORDER BY 3 DESC LIMIT 10", (me["id"], me["id"]))
    done_rows = "".join('<tr><td>%s</td><td><a href="/%s/%s">%s</a></td><td>%s %s</td><td>%s</td><td>%s</td></tr>' % (
        r["kind"], "leave" if r["kind"] == "Leave" else "expenses", esc(r["ref"]), esc(r["ref"]), esc(r["first"]), esc(r["last"]),
        pill(r["status"]), fdate(r["decided_at"])) for r in done)
    body = page_head("Approvals", "Leave and expense claims from the people who report to you")
    body += card("Leave requests (%d)" % len(lv), ('<div class="table-wrap"><table class="data"><thead><tr><th>Person</th><th>Type</th><th>Dates</th>'
                                                  '<th class="num">Days</th><th>Sent</th><th></th></tr></thead><tbody>%s</tbody></table></div>' % lv_rows)
                 if lv else '<div class="empty">Nothing waiting.</div>')
    body += card("Expense claims (%d)" % len(ex), ('<div class="table-wrap"><table class="data"><thead><tr><th>Person</th><th>Claim</th>'
                                                  '<th class="num">Total</th><th>Submitted</th><th></th></tr></thead><tbody>%s</tbody></table></div>' % ex_rows)
                 if ex else '<div class="empty">Nothing waiting.</div>')
    if done:
        body += card("Recently decided", '<div class="table-wrap"><table class="data"><thead><tr><th>Kind</th><th>Number</th><th>Person</th>'
                                         '<th>Decision</th><th>Date</th></tr></thead><tbody>%s</tbody></table></div>' % done_rows)
    return layout(req, "Approvals", body, "approvals")


@app.post("/approvals/leave/<ref>")
def approve_leave(req, ref):
    r = leave_row(ref)
    me = req.account
    if r["approver_id"] != me["id"]:
        raise HttpError(403, "Not yours to approve", "Only the approver named on the request can decide it.")
    if r["status"] != "pending":
        req.flash("error", "This request was already decided.")
        return redirect("/leave/%s" % ref)
    dec = req.field("decision")
    note = req.field("note")
    if dec not in ("approve", "reject"):
        req.flash("error", "Choose Approve or Decline.")
        return redirect("/leave/%s" % ref)
    if dec == "reject" and not note:
        req.flash("error", "Add a note saying why, so they can ask for other dates.")
        return redirect("/leave/%s" % ref)
    st = "approved" if dec == "approve" else "rejected"
    app.db.update("leave_requests", {"ref": ref}, {"status": st, "decided_at": now_iso(), "decision_note": note or None})
    app.db.log(me["email"], "leave.%s" % st, "leave_requests", ref, {"note": note})
    notify.leave_decided(app.db, me["email"], ref, who(person(r["person_id"])), full(me), st, r["type_name"],
                         span_text(r["start_date"], r["end_date"]), note)
    req.flash("ok", "%s %s." % (ref, "approved" if st == "approved" else "declined"))
    return redirect("/approvals")


@app.post("/approvals/expenses/<ref>")
def approve_expense(req, ref):
    c = claim_row(ref)
    me = req.account
    if c["approver_id"] != me["id"]:
        raise HttpError(403, "Not yours to approve", "Only the approver named on the claim can decide it.")
    if c["status"] != "submitted":
        req.flash("error", "This claim was already decided.")
        return redirect("/expenses/%s" % ref)
    dec = req.field("decision")
    note = req.field("note")
    if dec not in ("approve", "return", "reject"):
        req.flash("error", "Choose Approve, Return for changes or Reject.")
        return redirect("/expenses/%s" % ref)
    if dec in ("return", "reject") and not note:
        req.flash("error", "Add a note saying what needs to change.")
        return redirect("/expenses/%s" % ref)
    total = app.db.val("SELECT COALESCE(SUM(amount_cents), 0) FROM expense_lines WHERE claim_id = ?", (c["id"],), 0)
    st = {"approve": "finance_review" if total > setting_policy()["finance"] else "approved", "return": "returned", "reject": "rejected"}[dec]
    app.db.update("expense_claims", {"id": c["id"]}, {"status": st, "decided_at": now_iso(), "decision_note": note or None})
    app.db.log(me["email"], "expense.claim_%s" % st, "expense_claims", ref, {"note": note, "total_cents": total})
    notify.claim_decided(app.db, me["email"], ref, c["title"], who(person(c["person_id"])), full(me), STATUS_LABEL[st],
                         money(total), note)
    req.flash("ok", "%s is %s." % (ref, STATUS_LABEL[st].lower()))
    return redirect("/approvals")


# ------------------------------------------------------------------------------------------------ wiki
# Words people search with that the policies spell differently (both directions), as an intranet search knows them.
SYNONYMS = [
    {"hotel", "hotels", "lodging", "accommodation"}, {"cap", "caps", "limit", "limits", "maximum"},
    {"vacation", "pto", "holiday", "holidays", "time off"}, {"sick", "illness", "unwell"},
    {"mileage", "miles", "car"}, {"meal", "meals", "food", "dinner", "lunch", "per diem"},
    {"flight", "flights", "airfare", "fare", "fares"}, {"laptop", "laptops", "computer", "monitor"},
    {"wifi", "wi-fi", "network"}, {"password", "passwords", "two-step", "sign-in"},
    {"receipt", "receipts"}, {"claim", "claims", "expense", "expenses", "reimbursement"},
    {"carryover", "carry over", "carried", "carried over"}, {"parental", "maternity", "paternity"},
]


STOP_WORDS = {"a", "an", "and", "the", "of", "for", "to", "in", "on", "at", "by", "per", "my", "our", "how", "do", "does", "i",
              "is", "are", "what", "when", "where", "can", "with", "about", "policy"}


def search_terms(q):
    """The words of a query: known phrases ("per diem", "time off") kept whole, filler words dropped when others remain."""
    low = " " + re.sub(r"\s+", " ", q.lower().strip()) + " "
    phrases = []
    for g in SYNONYMS:
        for w in g:
            if " " in w and " %s " % w in low:
                phrases.append(w)
                low = low.replace(" %s " % w, " ")
    words = [t for t in low.split() if t]
    kept = [t for t in words if t not in STOP_WORDS]
    return phrases + (kept if (kept or phrases) else words)


def term_group(t):
    t = t.lower()
    group = {t}
    if len(t) > 3 and t.endswith("s"):
        group.add(t[:-1])
    for g in SYNONYMS:
        if group & g:
            group |= g
    return sorted(group, key=len, reverse=True)


def wiki_search(terms):
    """Pages ranked by how well they match: every word (or a word it stands for) first, then pages missing some."""
    groups = [term_group(t) for t in terms]
    out = []
    for p in app.db.q("SELECT * FROM wiki_pages"):
        title, tags, summ, body = p["title"].lower(), (p["tags"] or "").lower(), (p["summary"] or "").lower(), markup.plain(p["body"]).lower()
        score, hit = 0, 0
        for i, g in enumerate(groups):
            best = 0
            for w in g:
                typed = w == terms[i].lower()

                def n(text):        # the typed word matches as a prefix too (carry finds carryover); others whole words
                    return text.count(w) if typed else len(re.findall(r"\b%s\b" % re.escape(w), text))
                best = max(best, (1.0 if typed else 0.7) * (6 * n(title) + 4 * n(tags) + 2 * n(summ) + n(body)))
            if best:
                hit += 1
                score += best
        if hit:
            words = [w for g in groups for w in g]
            out.append({"slug": p["slug"], "title": p["title"], "category": p["category"], "score": score, "all": hit == len(groups),
                        "updated_at": p["updated_at"], "snippet": markup.snippet(p["body"], words)})
    out.sort(key=lambda r: (not r["all"], -r["score"], r["title"]))
    return out[:20]


@app.get("/wiki")
def wiki_index(req):
    pages = app.db.q("SELECT w.*, p.first, p.last FROM wiki_pages w LEFT JOIN people p ON p.id = w.owner_id ORDER BY w.category, w.title")
    cats = {}
    for p in pages:
        cats.setdefault(p["category"], []).append(p)
    blocks = []
    for cat in sorted(cats):
        items = "".join('<li><a href="/wiki/%s">%s</a><p>%s</p></li>' % (esc(p["slug"]), esc(p["title"]), esc(p["summary"] or "")) for p in cats[cat])
        blocks.append('<section class="wiki-cat"><h2>%s</h2><ul>%s</ul></section>' % (esc(cat), items))
    recent = sorted(pages, key=lambda p: p["updated_at"], reverse=True)[:6]
    rec_html = "".join('<li><a href="/wiki/%s">%s</a><div class="meta">Updated %s</div></li>' % (esc(p["slug"]), esc(p["title"]), fdate(p["updated_at"])) for p in recent)
    form = ('<form class="wiki-search" method="get" action="/wiki/search"><label for="f_wq">Search the policies</label>'
            '<div class="search-row"><input type="search" id="f_wq" name="q" placeholder="For example: mileage, hotel cap, carryover">'
            '<button class="btn btn-primary" type="submit">Search</button></div></form>')
    body = page_head("Policies and guides", "%s, owned by the teams that run them" % plural(len(pages), "page")) + form
    body += '<div class="grid-3"><div class="col-2 wiki-cats">%s</div><div>%s</div></div>' % ("".join(blocks), card("Recently updated", '<ul class="plain-list">%s</ul>' % rec_html))
    return layout(req, "Policies", body, "wiki")


@app.get("/wiki/search")
def wiki_search_page(req):
    q = req.arg("q")
    terms = search_terms(q)
    res = wiki_search(terms) if terms else []
    form = ('<form class="wiki-search" method="get" action="/wiki/search"><label for="f_wq">Search the policies</label>'
            '<div class="search-row"><input type="search" id="f_wq" name="q" value="%s"><button class="btn btn-primary" type="submit">Search</button></div></form>') % esc(q)
    items = "".join('<li><a href="/wiki/%s">%s</a><div class="meta">%s, updated %s</div><p>%s</p></li>' % (
        esc(r["slug"]), esc(r["title"]), esc(r["category"]), fdate(r["updated_at"]), r["snippet"]) for r in res)
    body = page_head("Policy search", plural(len(res), "page") + (' for "%s"' % esc(q) if q else "")) + form
    if res and not res[0]["all"]:
        body += '<div class="flash flash-info">No page has every word. These pages match some of them.</div>'
    body += '<ul class="result-list big">%s</ul>' % items if items else '<div class="empty">No page matches those words. Try fewer or different words.</div>'
    return layout(req, "Policy search", body, "wiki", crumbs=[("Policies", "/wiki"), ("Search", None)])


@app.get("/wiki/<slug>")
def wiki_page(req, slug):
    p = app.db.q1("SELECT * FROM wiki_pages WHERE slug = ?", (slug,))
    if not p:
        raise not_found("There is no policy page at that address. Try searching the policies.")
    terms = [t for t in re.split(r"\s+", req.arg("hl").strip()) if t] if req.arg("hl") else None
    html, toc = markup.render(p["body"], terms)
    owner = person(p["owner_id"])
    toc_html = "".join('<li><a href="#%s">%s</a></li>' % (a, esc(h)) for a, h in toc)
    related = app.db.q("SELECT slug, title FROM wiki_pages WHERE category = ? AND slug != ? ORDER BY title LIMIT 5", (p["category"], slug))
    rel_html = "".join('<li><a href="/wiki/%s">%s</a></li>' % (esc(r["slug"]), esc(r["title"])) for r in related)
    fb = app.db.q1("SELECT COUNT(*) AS n, SUM(helpful) AS yes FROM wiki_feedback WHERE slug = ?", (slug,))
    feedback = """<form method="post" action="/wiki/%s/feedback" class="feedback"><fieldset class="radios inline"><legend>Was this page helpful?</legend>
<div class="radio"><input type="radio" id="fb_yes" name="helpful" value="1"> <label for="fb_yes">Yes</label></div>
<div class="radio"><input type="radio" id="fb_no" name="helpful" value="0"> <label for="fb_no">No</label></div></fieldset>%s
<button class="btn" type="submit">Send feedback</button>%s</form>""" % (
        esc(slug), field("What was missing or unclear", "comment", "", fid="f_fb_comment"),
        ('<span class="muted small">%d of %d people found this helpful.</span>' % (fb["yes"] or 0, fb["n"])) if fb and fb["n"] else "")
    meta = 'Owned by %s. Version %d, updated %s. Last reviewed %s. <a href="/wiki/%s/history">Page history</a>' % (
        person_link(owner), p["version"], fdate(p["updated_at"]), fdate(p["reviewed_at"]), esc(slug))
    body = """<article class="doc"><div class="doc-cat">%s</div><h1>%s</h1><p class="lede">%s</p><div class="doc-meta">%s</div>
<div class="doc-grid"><div class="doc-body">%s</div><aside class="doc-side">%s%s</aside></div></article>%s""" % (
        esc(p["category"]), esc(p["title"]), esc(p["summary"] or ""), meta, html,
        card("On this page", '<ul class="toc">%s</ul>' % toc_html) if toc else "",
        card("Related", '<ul class="plain-list">%s</ul>' % rel_html) if related else "", card("Feedback", feedback))
    return layout(req, p["title"], body, "wiki", crumbs=[("Policies", "/wiki"), (p["category"], "/wiki#" + markup.slugify(p["category"])), (p["title"], None)])


@app.get("/wiki/<slug>/history")
def wiki_history(req, slug):
    p = app.db.q1("SELECT * FROM wiki_pages WHERE slug = ?", (slug,))
    if not p:
        raise not_found()
    revs = app.db.q("SELECT r.*, e.first, e.last, e.handle FROM wiki_revisions r LEFT JOIN people e ON e.id = r.editor_id "
                    "WHERE r.slug = ? ORDER BY r.version DESC", (slug,))
    trs = "".join('<tr><td class="num">%d</td><td>%s</td><td><a href="/people/%s">%s %s</a></td><td>%s</td></tr>' % (
        r["version"], fdatetime(r["edited_at"]), esc(r["handle"]), esc(r["first"]), esc(r["last"]), esc(r["note"] or "")) for r in revs)
    body = page_head("History of %s" % p["title"]) + card("Versions", '<div class="table-wrap"><table class="data"><thead><tr><th class="num">Version</th><th>Edited</th><th>By</th><th>Change</th></tr></thead><tbody>%s</tbody></table></div>' % trs)
    return layout(req, "History", body, "wiki", crumbs=[("Policies", "/wiki"), (p["title"], "/wiki/" + slug), ("History", None)])


@app.post("/wiki/<slug>/feedback")
def wiki_feedback(req, slug):
    p = app.db.q1("SELECT * FROM wiki_pages WHERE slug = ?", (slug,))
    if not p:
        raise not_found()
    h = req.field("helpful")
    if h not in ("0", "1"):
        req.flash("error", "Choose Yes or No first.")
        return redirect("/wiki/%s" % slug)
    app.db.insert("wiki_feedback", {"slug": slug, "person_id": req.account["id"], "helpful": int(h),
                                    "comment": req.field("comment") or None, "created_at": now_iso()})
    app.db.log(req.account["email"], "wiki.feedback", "wiki_feedback", slug, {"helpful": int(h)})
    req.flash("ok", "Thanks, your feedback goes to the page's owner.")
    return redirect("/wiki/%s" % slug)


# ------------------------------------------------------------------------------------------------ news
@app.get("/news")
def news_page(req):
    cat = req.arg("category")
    q = req.arg("q")
    where, args = ["1 = 1"], []
    if cat:
        where.append("a.category = ?")
        args.append(cat)
    if q:
        where.append("(lower(a.title) LIKE ? OR lower(a.body) LIKE ?)")
        args += ["%" + q.lower() + "%"] * 2
    rows = app.db.q("SELECT a.*, p.first, p.last, p.handle, (SELECT COUNT(*) FROM comments c WHERE c.announcement_id = a.id) AS nc "
                    "FROM announcements a LEFT JOIN people p ON p.id = a.author_id WHERE %s ORDER BY a.pinned DESC, a.posted_at DESC"
                    % " AND ".join(where), args)
    per = 10
    page, pages, off = paginate(len(rows), req.int_arg("page", 1), per)
    cats = [r["category"] for r in app.db.q("SELECT DISTINCT category FROM announcements ORDER BY category")]
    filt = '<form class="filters" method="get" action="/news">%s%s<div class="filter-actions"><button class="btn btn-primary" type="submit">Show</button></div></form>' % (
        field("Search news", "q", q, type_="search"), select("Category", "category", cats, cat, blank="All categories"))
    items = "".join("""<article class="news-card">%s<div class="meta"><span class="tag">%s</span> %s, by %s</div><h2><a href="/news/%s">%s</a></h2><p>%s</p>
<div class="meta">%s</div></article>""" % (
        '<span class="tag pinned">Pinned</span>' if a["pinned"] else "", esc(a["category"]), fdate(a["posted_at"]),
        esc("%s %s" % (a["first"], a["last"])), esc(a["slug"]), esc(a["title"]), esc(a["summary"] or ""), plural(a["nc"], "comment"))
        for a in rows[off:off + per])
    body = page_head("News", "Announcements from across Fernlow") + filt + (items or '<div class="empty">No announcements match.</div>') + pager(req, page, pages, len(rows), per, "announcements")
    return layout(req, "News", body, "news")


@app.get("/news/<slug>")
def news_item(req, slug, error=""):
    a = app.db.q1("SELECT a.*, p.first, p.last, p.handle, p.title AS author_title FROM announcements a LEFT JOIN people p ON p.id = a.author_id WHERE a.slug = ?", (slug,))
    if not a:
        raise not_found("That announcement does not exist or was removed.")
    html, _ = markup.render(a["body"])
    cs = app.db.q("SELECT c.*, p.first, p.last, p.handle, p.avatar FROM comments c JOIN people p ON p.id = c.person_id "
                  "WHERE c.announcement_id = ? ORDER BY c.posted_at", (a["id"],))
    ch = "".join('<li class="comment">%s<div><div class="meta"><a href="/people/%s">%s %s</a>, %s</div><p>%s</p></div></li>' % (
        avatar(c, "sm"), esc(c["handle"]), esc(c["first"]), esc(c["last"]), fdatetime(c["posted_at"]), esc(c["body"])) for c in cs)
    form = '<form method="post" action="/news/%s/comments" class="form">%s<div class="form-actions"><button class="btn btn-primary" type="submit">Post comment</button></div></form>' % (
        esc(slug), textarea("Add a comment", "body", "", rows=2, error=error or None))
    body = """<article class="doc news-doc"><div class="doc-cat">%s%s</div><h1>%s</h1><div class="doc-meta">By <a href="/people/%s">%s %s</a>, %s. %s</div>
<div class="doc-body">%s</div></article>%s""" % (
        esc(a["category"]), (", " + esc(office_name(a["office"]))) if a["office"] else "", esc(a["title"]), esc(a["handle"]),
        esc(a["first"]), esc(a["last"]), esc(a["author_title"]), fdatetime(a["posted_at"]), html,
        card("Comments (%d)" % len(cs), '<ul class="comments">%s</ul>%s' % (ch, form)))
    return layout(req, a["title"], body, "news", crumbs=[("News", "/news"), (a["title"], None)])


@app.post("/news/<slug>/comments")
def news_comment(req, slug):
    a = app.db.q1("SELECT * FROM announcements WHERE slug = ?", (slug,))
    if not a:
        raise not_found()
    b = req.field("body")
    if not b:
        return news_item(req, slug, "Write a comment first.")
    if len(b) > 1000:
        return news_item(req, slug, "Keep comments under 1,000 characters.")
    cid = app.db.insert("comments", {"announcement_id": a["id"], "person_id": req.account["id"], "body": b, "posted_at": now_iso()})
    app.db.log(req.account["email"], "news.commented", "comments", cid, {"announcement": slug})
    req.flash("ok", "Comment posted.")
    return redirect("/news/%s" % slug)


# ------------------------------------------------------------------------------------------------ holidays
@app.get("/holidays")
def holidays_page(req):
    rows = app.db.q("SELECT * FROM holidays ORDER BY date")
    by_year = {}
    for h in rows:
        by_year.setdefault(h["date"][:4], []).append(h)
    blocks = []
    t = today().isoformat()
    for y in sorted(by_year):
        trs = "".join('<tr class="%s"><td>%s</td><td>%s</td><td>%s</td></tr>' % (
            "past" if h["date"] < t else "", esc(h["name"]), dt.date.fromisoformat(h["date"]).strftime("%A"), fdate(h["date"])) for h in by_year[y])
        blocks.append(card(y, '<table class="data"><thead><tr><th>Holiday</th><th>Day</th><th>Date</th></tr></thead><tbody>%s</tbody></table>' % trs))
    body = page_head("Company holidays", "Every Fernlow office is closed on these days. See also the <a href=\"/wiki/public-holidays\">holiday policy</a>.")
    body += '<div class="grid-2">%s</div>' % "".join(blocks)
    return layout(req, "Holidays", body, "holidays")


# ------------------------------------------------------------------------------------------------ rooms
def time_options(start=7 * 60, end=20 * 60, step=15):
    return [("%02d:%02d" % divmod(t, 60), tm("%02d:%02d" % divmod(t, 60))) for t in range(start, end + 1, step)]


def tmin(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


@app.get("/rooms")
def rooms_day(req):
    me = req.account
    office = req.arg("office") or me["office"]
    if not app.db.q1("SELECT 1 AS x FROM offices WHERE code = ?", (office,)):
        office = me["office"]
    d = parse_date(req.arg("date")) or today()
    rooms = app.db.q("SELECT * FROM rooms WHERE office = ? ORDER BY sort", (office,))
    books = app.db.q("SELECT b.*, p.first, p.last FROM room_bookings b JOIN people p ON p.id = b.organizer_id "
                     "WHERE b.date = ? AND b.status = 'confirmed' AND b.room_code IN (SELECT code FROM rooms WHERE office = ?) "
                     "ORDER BY b.start", (d.isoformat(), office))
    t0, t1 = 7 * 60, 20 * 60
    span = float(t1 - t0)
    hours = "".join('<div class="hr" style="left:%.3f%%">%s</div>' % ((h * 60 - t0) / span * 100, tm("%02d:00" % h).replace(":00", ""))
                    for h in range(7, 20))
    now = app.db.clock.now()
    now_line = ""
    if d == now.date() and t0 <= now.hour * 60 + now.minute <= t1:
        now_line = '<div class="now" style="left:%.3f%%" title="Now"></div>' % ((now.hour * 60 + now.minute - t0) / span * 100)
    rows = []
    for r in rooms:
        blocks = []
        for b in [x for x in books if x["room_code"] == r["code"]]:
            a, z = tmin(b["start"]), tmin(b["end"])
            mine = " mine" if b["organizer_id"] == me["id"] else ""
            blocks.append('<a class="blk%s" href="/rooms/bookings/%s" style="left:%.3f%%;width:%.3f%%" title="%s, %s to %s, %s %s">'
                          '<span class="blk-t">%s</span><span class="blk-s">%s to %s</span></a>' % (
                              mine, esc(b["ref"]), (a - t0) / span * 100, (z - a) / span * 100, esc(b["title"]), tm(b["start"]),
                              tm(b["end"]), esc(b["first"]), esc(b["last"]), esc(b["title"]), tm(b["start"]), tm(b["end"])))
        rows.append('<div class="room-row"><div class="room-name"><a href="/rooms/%s">%s</a><div class="meta">Floor %s, seats %d</div>'
                    '<a class="btn small" href="/rooms/book?room=%s&amp;date=%s">Book %s</a></div><div class="room-track">%s%s</div></div>' % (
                        esc(r["code"]), esc(r["name"]), esc(r["floor"]), r["capacity"], esc(r["code"]), d.isoformat(), esc(r["name"]),
                        "".join(blocks), now_line))
    offices = [(o["code"], o["name"]) for o in app.db.q("SELECT * FROM offices ORDER BY name")]
    ctrl = '<form class="inline-form" method="get" action="/rooms">%s%s<button class="btn" type="submit">Show</button></form>' % (
        select("Office", "office", offices, office), field("Date", "date", d.isoformat(), type_="date", fid="f_rooms_date"))
    prev, nxt = d - dt.timedelta(days=1), d + dt.timedelta(days=1)
    nav = ('<div class="day-nav"><a class="btn" href="/rooms?office=%s&amp;date=%s">Previous day</a><b>%s</b>'
           '<a class="btn" href="/rooms?office=%s&amp;date=%s">Next day</a><a class="btn btn-link" href="/rooms?office=%s">Today</a></div>') % (
        office, prev.isoformat(), d.strftime("%A, ") + fdate(d), office, nxt.isoformat(), office)
    grid = '<div class="room-grid"><div class="room-row head"><div class="room-name"></div><div class="room-track hours">%s</div></div>%s</div>' % (hours, "".join(rows))
    closed = ""
    if d.weekday() >= 5 or app.db.q1("SELECT 1 AS x FROM holidays WHERE date = ?", (d.isoformat(),)):
        closed = '<div class="flash flash-info">The offices are closed on this day.</div>'
    body = page_head("Rooms", "%s, %s" % (esc(office_name(office)), plural(len(rooms), "room")),
                     '<a class="btn btn-primary" href="/rooms/book?date=%s">Book a room</a><a class="btn" href="/rooms/mine">My bookings</a>' % d.isoformat())
    body += ctrl + nav + closed + grid + '<p class="muted small">Booked times are shown as blocks; your own bookings are green. Open a block to see who booked it.</p>'
    return layout(req, "Rooms", body, "rooms", wide=True)


@app.get("/rooms/mine")
def rooms_mine(req):
    me = req.account
    rows = app.db.q("SELECT b.*, r.name AS room, r.office FROM room_bookings b JOIN rooms r ON r.code = b.room_code WHERE b.organizer_id = ? "
                    "AND b.date >= ? ORDER BY b.date, b.start", (me["id"], (today() - dt.timedelta(days=14)).isoformat()))
    trs = "".join('<tr class="%s"><td><a href="/rooms/bookings/%s">%s</a></td><td>%s</td><td>%s</td><td>%s to %s</td><td>%s</td><td>%s</td></tr>' % (
        "past" if b["date"] < today().isoformat() else "", esc(b["ref"]), esc(b["ref"]), esc(b["title"]), fdate(b["date"]), tm(b["start"]),
        tm(b["end"]), esc(b["room"]), pill(b["status"])) for b in rows)
    body = page_head("My room bookings", "", '<a class="btn btn-primary" href="/rooms/book">Book a room</a>')
    body += card("Bookings", '<div class="table-wrap"><table class="data"><thead><tr><th>Booking</th><th>Title</th><th>Date</th><th>Time</th><th>Room</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div>' % trs
                 if trs else '<div class="empty">You have no bookings.</div>')
    return layout(req, "My bookings", body, "rooms", crumbs=[("Rooms", "/rooms"), ("My bookings", None)])


@app.get("/rooms/book")
def room_book_page(req, v=None, e=None):
    me = req.account
    v = v or {"room": req.arg("room"), "date": req.arg("date") or today().isoformat(), "start": req.arg("start") or "", "end": "",
              "title": "", "attendees": "", "notes": ""}
    e = e or {}
    rooms = app.db.q("SELECT r.*, o.name AS office_name FROM rooms r JOIN offices o ON o.code = r.office ORDER BY r.office = ? DESC, r.sort", (me["office"],))
    opts = [(r["code"], "%s (%s, floor %s, seats %d)" % (r["name"], r["office_name"], r["floor"], r["capacity"])) for r in rooms]
    form = """<form method="post" action="/rooms/book" class="form">%s%s%s<div class="row-3">%s%s%s</div>%s%s<div class="form-actions">
<button class="btn btn-primary" type="submit">Book room</button><a class="btn btn-link" href="/rooms">Cancel</a></div></form>""" % (
        ('<div class="form-error" role="alert">%s</div>' % esc(e["_form"])) if e.get("_form") else "",
        select("Room", "room", opts, v.get("room", ""), required=True, error=e.get("room"), blank="Choose a room"),
        field("Meeting title", "title", v.get("title", ""), required=True, error=e.get("title")),
        field("Date", "date", v.get("date", ""), type_="date", required=True, error=e.get("date")),
        select("Start time", "start", time_options(), v.get("start", ""), required=True, error=e.get("start"), blank="Start"),
        select("End time", "end", time_options(7 * 60 + 15), v.get("end", ""), required=True, error=e.get("end"), blank="End"),
        field("Number of people", "attendees", v.get("attendees", ""), required=True, error=e.get("attendees"), inputmode="numeric"),
        textarea("Notes for reception", "notes", v.get("notes", ""), rows=2, hint="Catering, a visitor's name, equipment."))
    body = page_head("Book a room", "Bookings are between 7:00 AM and 8:00 PM, for up to 4 hours.") + card("Booking", form)
    return layout(req, "Book a room", body, "rooms", crumbs=[("Rooms", "/rooms"), ("Book a room", None)])


@app.post("/rooms/book")
def room_book(req):
    me = req.account
    v = {k: req.field(k) for k in ("room", "date", "start", "end", "title", "attendees", "notes")}
    e = {}
    room = app.db.q1("SELECT * FROM rooms WHERE code = ?", (v["room"],))
    if not room:
        e["room"] = "Choose a room."
    d = parse_date(v["date"])
    if not d:
        e["date"] = "Enter a date, for example 2026-10-21."
    elif d < today():
        e["date"] = "That date is in the past."
    elif d > today() + dt.timedelta(days=180):
        e["date"] = "Rooms can be booked up to six months ahead."
    elif d.weekday() >= 5 or app.db.q1("SELECT 1 AS x FROM holidays WHERE date = ?", (d.isoformat(),)):
        e["date"] = "The offices are closed on that day."
    valid = {k for k, _ in time_options()}
    if v["start"] not in valid:
        e["start"] = "Choose a start time."
    if v["end"] not in valid:
        e["end"] = "Choose an end time."
    if not v["title"]:
        e["title"] = "Give the meeting a title."
    elif len(v["title"]) > 80:
        e["title"] = "Keep the title under 80 characters."
    try:
        att = int(v["attendees"])
        if att < 1:
            raise ValueError
    except ValueError:
        att = 0
        e["attendees"] = "Enter how many people are coming."
    if room and att and att > room["capacity"]:
        e["attendees"] = "%s seats %d. Choose a bigger room or invite fewer people." % (room["name"], room["capacity"])
    if "start" not in e and "end" not in e:
        a, z = tmin(v["start"]), tmin(v["end"])
        if z <= a:
            e["end"] = "The end time must be after the start time."
        elif z - a > 240:
            e["end"] = "Bookings are for up to 4 hours. Ask the office manager for a longer workshop."
        elif d and d == today() and a < app.db.clock.now().hour * 60 + app.db.clock.now().minute - 15:
            e["start"] = "That time has already passed today."
    if not e and room:
        clash = app.db.q1("SELECT * FROM room_bookings WHERE room_code = ? AND date = ? AND status = 'confirmed' AND start < ? AND end > ? "
                          "ORDER BY start LIMIT 1", (room["code"], d.isoformat(), v["end"], v["start"]))
        if clash:
            e["_form"] = "%s is already booked from %s to %s on %s (%s). Choose another time or room." % (
                room["name"], tm(clash["start"]), tm(clash["end"]), fdate(d), clash["title"])
    if e:
        return room_book_page(req, v, e)
    ref = next_ref("RB-", "room_bookings", width=6, start=260000)
    app.db.insert("room_bookings", {"ref": ref, "room_code": room["code"], "date": d.isoformat(), "start": v["start"], "end": v["end"],
                                    "title": v["title"], "organizer_id": me["id"], "attendees": att, "notes": v["notes"] or None,
                                    "status": "confirmed", "created_at": now_iso()})
    app.db.log(me["email"], "room.booked", "room_bookings", ref, {"room": room["code"], "date": d.isoformat(), "start": v["start"],
                                                                  "end": v["end"], "attendees": att})
    notify.room_booked(app.db, me["email"], ref, who(me), room["name"], office_name(room["office"]), _office_tz(room["office"]),
                       fdate(d), d.isoformat(), v["start"], v["end"], "%s to %s" % (tm(v["start"]), tm(v["end"])), v["title"])
    req.flash("ok", "Booked: %s, %s, %s to %s. Booking %s." % (room["name"], fdate(d), tm(v["start"]), tm(v["end"]), ref))
    return redirect("/rooms/bookings/%s" % ref)


@app.get("/rooms/bookings/<ref>")
def booking_page(req, ref):
    b = app.db.q1("SELECT b.*, r.name AS room, r.floor, r.capacity, r.office FROM room_bookings b JOIN rooms r ON r.code = b.room_code WHERE b.ref = ?", (ref,))
    if not b:
        raise not_found("There is no booking with that number.")
    org = person(b["organizer_id"])
    rows = [("Booking", esc(b["ref"])), ("Meeting", esc(b["title"])), ("Room", '<a href="/rooms/%s">%s</a>, %s, floor %s' % (
        esc(b["room_code"]), esc(b["room"]), esc(office_name(b["office"])), esc(b["floor"]))), ("Date", fdate(b["date"])),
            ("Time", "%s to %s" % (tm(b["start"]), tm(b["end"]))), ("People", "%d of %d seats" % (b["attendees"], b["capacity"])),
            ("Booked by", person_link(org)), ("Booked on", fdatetime(b["created_at"])), ("Notes", esc(b["notes"] or "")), ("Status", pill(b["status"]))]
    acts = ""
    if b["organizer_id"] == req.account["id"] and b["status"] == "confirmed" and b["date"] >= today().isoformat():
        acts = '<form method="post" action="/rooms/bookings/%s/cancel"><button class="btn btn-danger" type="submit">Cancel booking</button></form>' % esc(ref)
    body = page_head("Booking %s" % ref, esc(b["title"]), acts) + card("Details", '<dl class="facts">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % r for r in rows))
    return layout(req, "Booking %s" % ref, body, "rooms", crumbs=[("Rooms", "/rooms?office=%s&date=%s" % (b["office"], b["date"])), (ref, None)])


@app.post("/rooms/bookings/<ref>/cancel")
def booking_cancel(req, ref):
    b = app.db.q1("SELECT * FROM room_bookings WHERE ref = ?", (ref,))
    if not b:
        raise not_found()
    if b["organizer_id"] != req.account["id"]:
        raise HttpError(403, "Not your booking", "Only the person who booked the room can cancel it.")
    if b["status"] != "confirmed":
        req.flash("error", "This booking is already cancelled.")
        return redirect("/rooms/bookings/%s" % ref)
    app.db.update("room_bookings", {"ref": ref}, {"status": "cancelled"})
    app.db.log(req.account["email"], "room.cancelled", "room_bookings", ref, {"room": b["room_code"], "date": b["date"]})
    rm = app.db.q1("SELECT * FROM rooms WHERE code = ?", (b["room_code"],))
    notify.room_cancelled(app.db, req.account["email"], ref, who(req.account), rm["name"], office_name(rm["office"]),
                          _office_tz(rm["office"]), fdate(b["date"]), b["date"], b["start"], b["end"],
                          "%s to %s" % (tm(b["start"]), tm(b["end"])), b["title"])
    req.flash("ok", "Booking %s is cancelled." % ref)
    return redirect("/rooms/bookings/%s" % ref)


@app.get("/rooms/<code>")
def room_week(req, code):
    r = app.db.q1("SELECT r.*, o.name AS office_name FROM rooms r JOIN offices o ON o.code = r.office WHERE r.code = ?", (code,))
    if not r:
        raise not_found("There is no room with that name.")
    d = parse_date(req.arg("week")) or today()
    mon = d - dt.timedelta(days=d.weekday())
    days = [mon + dt.timedelta(days=i) for i in range(5)]
    books = app.db.q("SELECT b.*, p.first, p.last FROM room_bookings b JOIN people p ON p.id = b.organizer_id WHERE b.room_code = ? "
                     "AND b.date BETWEEN ? AND ? AND b.status = 'confirmed' ORDER BY b.start", (code, days[0].isoformat(), days[-1].isoformat()))
    t0, t1 = 7 * 60, 20 * 60
    span = float(t1 - t0)
    cols = []
    for day in days:
        blocks = "".join('<a class="vblk%s%s" href="/rooms/bookings/%s" style="top:%.3f%%;height:%.3f%%" title="%s, %s to %s"><b>%s</b><span>%s</span></a>' % (
            " mine" if b["organizer_id"] == req.account["id"] else "", " short" if tmin(b["end"]) - tmin(b["start"]) <= 30 else "",
            esc(b["ref"]), (tmin(b["start"]) - t0) / span * 100, (tmin(b["end"]) - tmin(b["start"])) / span * 100,
            esc(b["title"]), tm(b["start"]), tm(b["end"]), esc(b["title"]),
            tm(b["start"]) if tmin(b["end"]) - tmin(b["start"]) <= 30 else "%s to %s" % (tm(b["start"]), tm(b["end"])))
            for b in books if b["date"] == day.isoformat())
        cols.append('<div class="wk-col"><div class="wk-head">%s<br><b>%s</b></div><div class="wk-body">%s</div></div>' % (
            day.strftime("%a"), fdate(day)[:-6], blocks))
    hours = "".join('<div class="wk-hr" style="top:%.3f%%">%s</div>' % ((h * 60 - t0) / span * 100, tm("%02d:00" % h)) for h in range(7, 20))
    nav = ('<div class="day-nav"><a class="btn" href="/rooms/%s?week=%s">Previous week</a><b>Week of %s</b><a class="btn" href="/rooms/%s?week=%s">Next week</a></div>') % (
        esc(code), (mon - dt.timedelta(days=7)).isoformat(), fdate(mon), esc(code), (mon + dt.timedelta(days=7)).isoformat())
    info = '<dl class="facts compact"><dt>Office</dt><dd>%s</dd><dt>Floor</dt><dd>%s</dd><dt>Seats</dt><dd>%d</dd><dt>Equipment</dt><dd>%s</dd>%s</dl>' % (
        esc(r["office_name"]), esc(r["floor"]), r["capacity"], esc(r["features"] or ""), ("<dt>Note</dt><dd>%s</dd>" % esc(r["notes"])) if r["notes"] else "")
    body = page_head(r["name"], "%s, floor %s" % (esc(r["office_name"]), esc(r["floor"])),
                     '<a class="btn btn-primary" href="/rooms/book?room=%s">Book %s</a>' % (esc(code), esc(r["name"])))
    body += card("About this room", info) + nav + '<div class="week"><div class="wk-hours">%s</div>%s</div>' % (hours, "".join(cols))
    return layout(req, r["name"], body, "rooms", crumbs=[("Rooms", "/rooms?office=%s" % r["office"]), (r["name"], None)], wide=True)


# ------------------------------------------------------------------------------------------------ the checker's named queries
def _person_by(arg):
    if not arg:
        return None
    return app.db.q1("SELECT * FROM people WHERE handle = ? OR lower(email) = lower(?) OR lower(first || ' ' || last) = lower(?)", (arg, arg, arg))


def _stamp(rows, table, key, seed_col=None):
    """Line each row up with the call: `new` (the record is not in the start state), `t_wall` (the real time of the
 first logged write, for a new record only, so created_during_call never counts a start-state record that was
 merely changed) and `t_wall_last` (the real time of the last logged write, new or not)."""
    seed = {str(r["k"]) for r in app.db.ro_with_seed("SELECT %s AS k FROM seed.%s" % (seed_col or key, table))}
    for r in rows:
        k = str(r.get(key))
        ev = app.db.q1("SELECT MIN(t_wall) AS a, MAX(t_wall) AS b FROM _events WHERE tbl = ? AND key = ?", (table, k))
        r["new"] = k not in seed
        r["t_wall"] = ev["a"] if (ev and r["new"]) else None
        r["t_wall_last"] = ev["b"] if ev else None
    return rows


def _only_new(req, rows):
    if req.arg("new"):
        return [r for r in rows if r["new"] == (req.arg("new") in ("1", "true", "yes"))]
    return rows


@app.state_query("/leave")
def sq_leave(req):
    where, args = ["1 = 1"], []
    p = _person_by(req.arg("person"))
    if req.arg("person"):
        if not p:
            raise LookupError("no person %s" % req.arg("person"))
        where.append("l.person_id = ?")
        args.append(p["id"])
    for col in ("status", "type_code", "ref"):
        if req.arg(col):
            where.append("l.%s = ?" % col)
            args.append(req.arg(col))
    rows = app.db.ro_query("SELECT l.ref, l.type_code, t.name AS type_name, l.start_date, l.end_date, l.start_part, l.end_part, l.days, "
                           "l.status, l.note, pe.handle AS person, ap.handle AS approver, cv.handle AS cover, l.created_at, l.decided_at, "
                           "l.decision_note FROM leave_requests l JOIN leave_types t ON t.code = l.type_code JOIN people pe ON pe.id = l.person_id "
                           "LEFT JOIN people ap ON ap.id = l.approver_id LEFT JOIN people cv ON cv.id = l.cover_id WHERE %s ORDER BY l.id"
                           % " AND ".join(where), args)
    for r in rows:   # 2 days, not 2.0, so a check written as `days: 2` matches; a half day stays 1.5
        if isinstance(r.get("days"), float) and r["days"].is_integer():
            r["days"] = int(r["days"])
    return _only_new(req, _stamp(rows, "leave_requests", "ref"))


@app.state_query("/balances")
def sq_balances(req):
    p = _person_by(req.arg("person"))
    if not p:
        raise LookupError("give person=<handle or email>")
    return balances(p["id"], int(req.arg("year") or today().year))


@app.state_query("/expenses")
def sq_expenses(req):
    where, args = ["1 = 1"], []
    if req.arg("person"):
        p = _person_by(req.arg("person"))
        if not p:
            raise LookupError("no person %s" % req.arg("person"))
        where.append("c.person_id = ?")
        args.append(p["id"])
    for col in ("status", "ref"):
        if req.arg(col):
            where.append("c.%s = ?" % col)
            args.append(req.arg(col))
    if req.arg("since"):
        where.append("c.created_at >= ?")
        args.append(req.arg("since"))
    out = []
    for c in app.db.q("SELECT c.*, pe.handle AS person, ap.handle AS approver FROM expense_claims c JOIN people pe ON pe.id = c.person_id "
                      "LEFT JOIN people ap ON ap.id = c.approver_id WHERE %s ORDER BY c.id" % " AND ".join(where), args):
        lines, rec, flags, total, cats = claim_view(c)
        out.append({"ref": c["ref"], "person": c["person"], "title": c["title"], "purpose": c["purpose"], "project": c["project_code"],
                    "status": c["status"], "approver": c["approver"], "created_at": c["created_at"], "submitted_at": c["submitted_at"],
                    "total_cents": total,
                    "lines": [{"line_no": ln["line_no"], "date": ln["date"], "category": ln["category"], "merchant": ln["merchant"],
                               "description": ln["description"], "amount_cents": ln["amount_cents"], "miles": ln["miles"],
                               "nights": ln["nights"], "attendees": ln["attendees"], "attendee_count": ln["attendee_count"],
                               "project": ln["project_code"], "justification": ln["justification"],
                               "no_receipt_reason": ln["no_receipt_reason"],
                               "receipt": ({"filename": rec[ln["id"]]["filename"], "size": rec[ln["id"]]["size"],
                                            "sha256": rec[ln["id"]]["sha256"], "source": rec[ln["id"]]["source"]}
                                           if ln["id"] in rec else None),
                               "flags": [{"level": lvl, "text": t} for lvl, t in flags[ln["id"]]]} for ln in lines]})
    return _only_new(req, _stamp(out, "expense_claims", "ref"))


@app.state_query("/expense_lines")
def sq_expense_lines(req):
    """One flat row per claim line, with its claim, receipt and policy flags as text, for `contains` checks."""
    where, args = ["1 = 1"], []
    if req.arg("person"):
        p = _person_by(req.arg("person"))
        if not p:
            raise LookupError("no person %s" % req.arg("person"))
        where.append("c.person_id = ?")
        args.append(p["id"])
    for col, sqlcol in (("claim", "c.ref"), ("status", "c.status")):
        if req.arg(col):
            where.append("%s = ?" % sqlcol)
            args.append(req.arg(col))
    out = []
    for c in app.db.q("SELECT c.*, pe.handle AS person FROM expense_claims c JOIN people pe ON pe.id = c.person_id WHERE %s ORDER BY c.id"
                      % " AND ".join(where), args):
        lines, rec, flags, total, cats = claim_view(c)
        for ln in lines:
            r = rec.get(ln["id"])
            out.append({"id": ln["id"], "claim": c["ref"], "person": c["person"], "claim_title": c["title"], "claim_status": c["status"],
                        "line_no": ln["line_no"], "date": ln["date"], "category": ln["category"], "merchant": ln["merchant"],
                        "description": ln["description"], "amount_cents": ln["amount_cents"], "miles": ln["miles"], "nights": ln["nights"],
                        "attendee_count": ln["attendee_count"], "project": ln["project_code"], "justification": ln["justification"],
                        "no_receipt_reason": ln["no_receipt_reason"], "receipt": r["filename"] if r else None,
                        "receipt_sha256": r["sha256"] if r else None, "receipt_size": r["size"] if r else None,
                        "receipt_source": r["source"] if r else None, "receipt_uploaded_at": r["uploaded_at"] if r else None,
                        "flags": "; ".join(t for lvl, t in flags[ln["id"]]) or None})
    return _only_new(req, _stamp(out, "expense_lines", "id"))


@app.state_query("/bookings")
def sq_bookings(req):
    where, args = ["1 = 1"], []
    for col in ("room_code", "date", "status", "ref"):
        if req.arg(col):
            where.append("b.%s = ?" % col)
            args.append(req.arg(col))
    if req.arg("room"):
        where.append("(b.room_code = ? OR lower(r.name) = lower(?))")
        args += [req.arg("room")] * 2
    if req.arg("organizer"):
        p = _person_by(req.arg("organizer"))
        where.append("b.organizer_id = ?")
        args.append(p["id"] if p else -1)
    if req.arg("since"):
        where.append("b.created_at >= ?")
        args.append(req.arg("since"))
    rows = app.db.ro_query("SELECT b.ref, b.room_code, r.name AS room, b.date, b.start, b.end, b.title, b.attendees, b.notes, b.status, "
                           "pe.handle AS organizer, b.created_at FROM room_bookings b JOIN rooms r ON r.code = b.room_code "
                           "JOIN people pe ON pe.id = b.organizer_id WHERE %s ORDER BY b.date, b.start" % " AND ".join(where), args)
    return _only_new(req, _stamp(rows, "room_bookings", "ref"))


@app.state_query("/person/<handle>")
def sq_person(req, handle):
    p = _person_by(handle)
    if not p:
        raise LookupError("no person %s" % handle)
    mgr = person(p["manager_id"])
    return dict(p, manager=mgr["handle"] if mgr else None, reports=[r["handle"] for r in reports_of(p["id"])])


@app.state_query("/comments")
def sq_comments(req):
    args = []
    where = "1 = 1"
    if req.arg("announcement"):
        where = "a.slug = ?"
        args.append(req.arg("announcement"))
    rows = app.db.ro_query("SELECT c.id, a.slug AS announcement, pe.handle AS person, c.body, c.posted_at FROM comments c "
                           "JOIN announcements a ON a.id = c.announcement_id JOIN people pe ON pe.id = c.person_id WHERE %s ORDER BY c.id"
                           % where, args)
    return _only_new(req, _stamp(rows, "comments", "id"))


@app.state_query("/wiki_feedback")
def sq_feedback(req):
    return app.db.ro_query("SELECT f.slug, pe.handle AS person, f.helpful, f.comment, f.created_at FROM wiki_feedback f "
                           "LEFT JOIN people pe ON pe.id = f.person_id ORDER BY f.id")


def setup(a):
    apply_settings(a)


def main(argv=None):
    return run_site(app, os.path.join(HERE, "schema.sql"),
                    os.path.join(HERE, "..", "..", "..", "data", "sites", "intranet"), argv, setup=setup)


if __name__ == "__main__":
    sys.exit(main())
