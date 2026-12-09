# Halcyra, the corporate travel booking site at travel.test (flights, hotels, trips, approvals, itineraries)
"""Halcyra for Business: Fernlow Workspace Co.'s travel booking site, a local site for ComputerUseWorld.

Plain words: where Fernlow books business travel. Search flights with filters on stops, times, airline, fare and
price, see the fare rules, book in four steps (choose flights, traveller details, review with the policy check,
done), add a hotel found on a map-like list, download the itinerary as a PDF and send the trip to the traveller's
manager for approval. Every fare and hotel carries an In policy or Out of policy badge with the reason written out.
It runs inside the VM on 127.0.0.1 (README section 2), standard library only.

 /usr/bin/python3 server.py --host 127.0.0.1 --port 8104 --state <dir> --seed <dir>
"""
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sys
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from sitekit.app import App, HttpError, download, not_found, redirect, run_site  # noqa: E402
from sitekit.html import (checkbox, esc, fdate, field, initials, money, paginate, pager, parse_date,  # noqa: E402
                          plural, select, textarea)
from sitekit.pdf import PDF  # noqa: E402
from sitekit import charts  # noqa: E402
import fares  # noqa: E402
import notify  # noqa: E402

VERSION = "travel-1"
SITE = "Halcyra"
COMPANY = "Fernlow Workspace Co."
app = App("travel", VERSION, HERE, public_paths=("/signin",))
app.novalidate = True   # the server checks every form and writes its message next to the field, as supplier does

TRIP_STATUS = {"booked": ("Booked, not yet sent for approval", "warn"), "pending_approval": ("Waiting for approval", "warn"),
               "approved": ("Approved", "ok"), "declined": ("Declined", "bad"), "cancelled": ("Cancelled", "mute"),
               "completed": ("Completed", "mute")}
APPROVAL_STATUS = {"pending": ("Waiting", "warn"), "approved": ("Approved", "ok"), "declined": ("Declined", "bad"),
                   "withdrawn": ("Withdrawn", "mute")}
BOOKING_STATUS = {"held": ("Held until approval", "warn"), "ticketed": ("Ticketed", "ok"), "cancelled": ("Cancelled", "mute"),
                  "flown": ("Flown", "mute"), "reserved": ("Reserved", "ok"), "stayed": ("Stayed", "mute")}
REASONS = ["Client required this flight", "Only option that arrives in time", "Conference or event schedule",
           "Lower total trip cost", "Conference or event hotel", "Other"]
PURPOSES = ["Client meeting", "Site visit", "Conference", "Studio visit", "Training", "Internal meeting", "Other"]
TIME_BUCKETS = [("early", "before 8 AM", 0, 8 * 60), ("morning", "8 AM to noon", 8 * 60, 12 * 60),
                ("afternoon", "noon to 6 PM", 12 * 60, 18 * 60), ("evening", "after 6 PM", 18 * 60, 24 * 60 + 1)]


# ------------------------------------------------------------------------------------------------ accounts and cache
def load_account(db, email):
    return db.q1("SELECT a.*, t.handle, t.first, t.last, t.manager_id, t.is_approver FROM accounts a "
                 "LEFT JOIN travellers t ON t.id = a.traveller_id WHERE lower(a.email) = lower(?)", (email,))


app.load_account = load_account
app.account_key = lambda row: row["email"]
_NET = {}


def policy():
    return json.loads(app.db.val("SELECT v FROM settings WHERE k = 'policy'", default="{}"))


def net():
    """The timetable engine, built once per database (rebuilt after a reset)."""
    n = _NET.get("net")
    if n is None:
        n = fares.Network(app.db.q("SELECT * FROM airports"), app.db.q("SELECT * FROM airlines"), app.db.q("SELECT * FROM schedules"),
                          app.db.q("SELECT * FROM fare_overrides"), policy(), today())
        _NET["net"] = n
    n.today = today()
    return n


def after_reset(a):
    _NET.clear()
    row = a.db.q1("SELECT v FROM settings WHERE k = 'autologin'")
    if row and row["v"]:
        a.db.meta["autologin"] = row["v"]


app.after_reset = after_reset


def today():
    return app.db.clock.today()


def now_iso():
    return app.db.clock.iso()


def airports():
    return {a["code"]: a for a in app.db.q("SELECT * FROM airports ORDER BY city")}


def airlines():
    return {a["code"]: a for a in app.db.q("SELECT * FROM airlines")}


def traveller(tid):
    return app.db.q1("SELECT * FROM travellers WHERE id = ?", (tid,)) if tid else None


def tname(t):
    return "%s %s" % (t["first"], t["last"]) if t else ""


def tlink(t):
    return '<a href="/travellers/%s">%s</a>' % (esc(t["handle"]), esc(tname(t))) if t else ""


def is_arranger(acct):
    return acct["role"] in ("arranger", "admin")


def bookable_travellers(acct):
    if is_arranger(acct):
        return app.db.q("SELECT * FROM travellers WHERE status = 'active' ORDER BY first, last")
    return app.db.q("SELECT * FROM travellers WHERE id = ?", (acct["traveller_id"],))


def traveller_by_name(text, acct=None):
    t = (text or "").strip()
    if not t:
        return None
    row = app.db.q1("SELECT * FROM travellers WHERE handle = ? OR lower(first || ' ' || last) = lower(?) OR lower(email) = lower(?) "
                    "OR CAST(id AS TEXT) = ?", (t, t, t, t))
    if row and acct and not is_arranger(acct) and row["id"] != acct["traveller_id"]:
        return None
    return row


def can_see_trip(acct, trip):
    if is_arranger(acct):
        return True
    if trip["traveller_id"] == acct["traveller_id"]:
        return True
    return bool(app.db.q1("SELECT 1 AS x FROM approvals WHERE trip_ref = ? AND approver_id = ?", (trip["ref"], acct["traveller_id"])))


def tm(d):
    """A datetime's time as 7:25 AM."""
    return "%d:%02d %s" % (d.hour % 12 or 12, d.minute, "AM" if d.hour < 12 else "PM")


def day_label(d):
    return d.strftime("%a, ") + fdate(d)


def pill(label, tone):
    return '<span class="pill pill-%s">%s</span>' % (tone, esc(label))


def trip_pill(st):
    lab, tone = TRIP_STATUS.get(st, (st, "mute"))
    return pill(lab, tone)


def join_reasons(reasons):
    """'Business needs a flight over 6 hours; over the $450 one-way cap': one sentence, later reasons in lower case."""
    out = []
    for i, r in enumerate(reasons):
        out.append(r if i == 0 or r[:2].isupper() else r[:1].lower() + r[1:])
    return "; ".join(out)


def policy_badge(ok, reasons=()):
    if ok:
        return '<span class="badge-policy in">In policy</span>'
    return '<span class="badge-policy out">Out of policy</span><div class="why">%s</div>' % esc(join_reasons(reasons))


# ------------------------------------------------------------------------------------------------ layout
NAV = [("home", "/", "Home"), ("flights", "/flights", "Flights"), ("hotels", "/hotels", "Hotels"), ("trips", "/trips", "Trips"),
       ("approvals", "/approvals", "Approvals"), ("travellers", "/travellers", "Travellers"), ("policy", "/policy", "Travel policy"),
       ("reports", "/reports", "Reports")]


def layout(req, title, body, active="", crumbs=None, steps=None):
    a = req.account
    flashes = "".join('<div class="flash flash-%s" role="status">%s</div>' % (esc(k), esc(t)) for k, t in req.pop_flashes())
    nav = ""
    if a:
        waiting = app.db.val("SELECT COUNT(*) FROM approvals WHERE approver_id = ? AND status = 'pending'", (a["traveller_id"] or -1,), 0)
        items = []
        for key, href, label in NAV:
            if key == "reports" and not is_arranger(a) and not a["is_approver"]:
                continue
            badge = '<span class="nbadge">%d</span>' % waiting if key == "approvals" and waiting else ""
            items.append('<a class="tab%s" href="%s">%s%s</a>' % (" active" if key == active else "", href, label, badge))
        nav = '<nav class="tabs" aria-label="Main">%s</nav>' % "".join(items)
    user = ""
    if a:
        user = ('<div class="acct"><span class="acct-badge">%s</span><div><div class="acct-name">%s</div><div class="acct-co">%s</div></div>'
                '<a class="signout" href="/signout">Sign out</a></div>') % (esc(initials(a["display_name"])), esc(a["display_name"]), esc(COMPANY))
    crumb = ""
    if crumbs:
        crumb = '<nav class="crumbs" aria-label="Breadcrumb">%s</nav>' % " <span>&rsaquo;</span> ".join(
            ('<a href="%s">%s</a>' % (esc(h), esc(t))) if h else esc(t) for t, h in crumbs)
    step_html = ""
    if steps:
        cur = steps
        names = ["Choose flights", "Traveller details", "Review and book", "Trip booked"]
        step_html = '<ol class="steps">%s</ol>' % "".join(
            '<li class="%s"><span>%d</span>%s</li>' % ("done" if i + 1 < cur else ("current" if i + 1 == cur else ""), i + 1, n)
            for i, n in enumerate(names))
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s | Halcyra</title><link rel="icon" href="/static/favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="/static/site.css">
<script src="/static/site.js" defer></script></head><body>
<header class="hdr"><div class="hdr-in"><a class="logo" href="/"><img src="/static/logo.svg" alt="" width="34" height="34"><span class="wm">halcyra</span><span class="wm-sub">for Business</span></a>%s%s</div></header>
<main class="wrap">%s%s%s%s</main>
<footer class="ftr"><div class="wrap">Halcyra for Business &middot; Booking for %s &middot; <a href="/policy">Travel policy</a> &middot; <a href="/fare-rules">Fare rules</a> &middot; 24-hour travel desk (800) 555-0167</div></footer>
</body></html>""" % (esc(title), nav, user, crumb, step_html, flashes, body, esc(COMPANY))


def render_error(req, status, title, message):
    body = '<section class="err"><div class="err-code">%d</div><h1>%s</h1><p>%s</p><p><a class="btn" href="/">Go to the home page</a></p></section>' % (
        status, esc(title), esc(message))
    if req.account:
        return layout(req, title, body)
    return '<!doctype html><html><head><meta charset="utf-8"><title>%s | Halcyra</title><link rel="stylesheet" href="/static/site.css"></head><body>%s</body></html>' % (esc(title), body)


app.render_error = render_error


def head(title, sub="", actions=""):
    return '<div class="phead"><div><h1>%s</h1>%s</div><div class="pactions">%s</div></div>' % (
        esc(title), '<p class="sub">%s</p>' % sub if sub else "", actions)


def panel(title, body, extra="", cls=""):
    return '<section class="panel %s"><div class="panel-h"><h2>%s</h2>%s</div>%s</section>' % (cls, esc(title), extra, body)


# ------------------------------------------------------------------------------------------------ sign in
@app.get("/signin")
def signin(req, error="", email=""):
    nxt = req.arg("next") or req.field("next") or "/"
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sign in | Halcyra</title><link rel="stylesheet" href="/static/site.css"></head>
<body class="signin-bg"><div class="signin"><div class="logo big"><img src="/static/logo.svg" alt="" width="46" height="46"><span class="wm">halcyra</span><span class="wm-sub">for Business</span></div>
<h1>Sign in to book travel</h1>%s<form method="post" action="/signin" class="form">%s%s<input type="hidden" name="next" value="%s"><button class="btn btn-primary wide" type="submit">Sign in</button></form>
<p class="small muted">Booking for %s. Trouble signing in? Call the travel desk on (800) 555-0167.</p></div></body></html>""" % (
        ('<div class="flash flash-error" role="alert">%s</div>' % esc(error)) if error else "",
        field("Work email", "email", email, type_="email", required=True), field("Password", "password", "", type_="password", required=True),
        esc(nxt), esc(COMPANY))


@app.post("/signin")
def signin_post(req):
    email, pw = req.field("email"), req.field("password")
    row = app.db.q1("SELECT * FROM accounts WHERE lower(email) = lower(?)", (email,))
    if not email or not pw:
        return signin(req, "Enter your work email and password.", email)
    if not row or row["password"] != pw:
        app.db.log(email, "session.signin_failed")
        return signin(req, "The email or password is not right.", email)
    app.sign_in(req, load_account(app.db, row["email"]))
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
def search_form(req, v=None, e=None, compact=False):
    v = v or {}
    e = e or {}
    aps = airports()
    ap_opts = [(c, "%s (%s)" % (a["city"], c)) for c, a in sorted(aps.items(), key=lambda kv: kv[1]["city"])]
    trav = [(t["handle"], tname(t)) for t in bookable_travellers(req.account)]
    default_t = v.get("traveller") or (req.account["handle"] or "")
    trip_type = v.get("trip_type") or "round"
    return """<form class="search %s" method="get" action="/flights/results">%s
<div class="srow">%s%s%s%s%s</div><div class="srow">%s%s<div class="sbtn"><button class="btn btn-primary btn-lg" type="submit">Search flights</button></div></div></form>""" % (
        "compact" if compact else "",
        '<fieldset class="radios inline"><legend>Trip type</legend><div class="radio"><input type="radio" id="tt_round" name="trip_type" value="round"%s> <label for="tt_round">Round trip</label></div>'
        '<div class="radio"><input type="radio" id="tt_one" name="trip_type" value="oneway"%s> <label for="tt_one">One way</label></div></fieldset>' % (
            " checked" if trip_type == "round" else "", " checked" if trip_type == "oneway" else ""),
        select("From", "from", ap_opts, v.get("from", ""), required=True, error=e.get("from"), blank="Choose an airport"),
        select("To", "to", ap_opts, v.get("to", ""), required=True, error=e.get("to"), blank="Choose an airport"),
        field("Depart", "depart", v.get("depart", ""), type_="date", required=True, error=e.get("depart")),
        field("Return", "return", v.get("return", ""), type_="date", error=e.get("return"), hint="Leave empty for one way."),
        select("Traveller", "traveller", trav, default_t, required=True, error=e.get("traveller"), blank="Choose a traveller"),
        select("Add to trip", "trip", [("", "A new trip")] + [(t["ref"], "%s %s" % (t["ref"], t["name"])) for t in open_trips(req.account)],
               v.get("trip", ""), hint="Optional: add these flights to a trip already booked."),
        '<input type="hidden" name="leg" value="out">')


def open_trips(acct, traveller_id=None):
    where = ["status IN ('booked', 'pending_approval', 'approved', 'declined')", "end_date >= ?"]
    args = [today().isoformat()]
    if not is_arranger(acct):
        where.append("traveller_id = ?")
        args.append(acct["traveller_id"])
    if traveller_id:
        where.append("traveller_id = ?")
        args.append(traveller_id)
    return app.db.q("SELECT * FROM trips WHERE %s ORDER BY start_date LIMIT 60" % " AND ".join(where), args)


def trip_total(ref):
    f = app.db.val("SELECT COALESCE(SUM(total_cents), 0) FROM flight_bookings WHERE trip_ref = ? AND status != 'cancelled'", (ref,), 0)
    h = app.db.val("SELECT COALESCE(SUM(total_cents), 0) FROM hotel_bookings WHERE trip_ref = ? AND status != 'cancelled'", (ref,), 0)
    return f, h, f + h


def trips_scope(acct):
    if is_arranger(acct):
        return "1 = 1", []
    return "(t.traveller_id = ? OR t.ref IN (SELECT trip_ref FROM approvals WHERE approver_id = ?))", [acct["traveller_id"], acct["traveller_id"]]


@app.get("/")
def home(req):
    a = req.account
    scope, args = trips_scope(a)
    up = app.db.q("SELECT t.*, v.first, v.last, v.handle FROM trips t JOIN travellers v ON v.id = t.traveller_id WHERE %s AND t.end_date >= ? "
                  "AND t.status NOT IN ('cancelled') ORDER BY t.start_date LIMIT 7" % scope, args + [today().isoformat()])
    rows = "".join('<tr><td><a href="/trips/%s">%s</a></td><td>%s</td><td>%s %s</td><td>%s to %s</td><td>%s</td></tr>' % (
        esc(t["ref"]), esc(t["name"]), esc(t["destination"]), esc(t["first"]), esc(t["last"]), fdate(t["start_date"]), fdate(t["end_date"]),
        trip_pill(t["status"])) for t in up)
    waiting = app.db.q("SELECT p.*, t.name, v.first, v.last FROM approvals p JOIN trips t ON t.ref = p.trip_ref JOIN travellers v ON v.id = t.traveller_id "
                       "WHERE p.status = 'pending' AND (p.requested_by = ? OR p.approver_id = ?) ORDER BY p.submitted_at DESC LIMIT 6",
                       (a["email"], a["traveller_id"] or -1))
    wl = "".join('<li><a href="/approvals/%s">%s</a> <span class="muted">%s %s, sent %s</span></li>' % (
        esc(p["ref"]), esc(p["name"]), esc(p["first"]), esc(p["last"]), fdate(p["submitted_at"])) for p in waiting) or '<li class="muted">Nothing is waiting.</li>'
    alerts = app.db.q("SELECT * FROM alerts WHERE starts <= ? AND ends >= ? ORDER BY id", (today().isoformat(), today().isoformat()))
    al = "".join('<div class="alert"><b>%s</b><p>%s</p></div>' % (esc(x["title"]), esc(x["body"])) for x in alerts)
    pol = policy()
    body = """<section class="hero"><h1>Where is Fernlow going next?</h1><p>Every fare and hotel is checked against the Fernlow travel policy as you book.</p>%s
<div class="hero-links"><a href="/hotels">Book a hotel</a><a href="/trips">Find a trip</a><a href="/policy">Read the travel policy</a></div></section>
<div class="cols"><div class="main-col">%s</div><div class="side-col">%s%s%s</div></div>""" % (
        search_form(req, {"traveller": req.account["handle"] or ""}),
        panel("Upcoming trips", ('<div class="tw"><table class="tbl"><thead><tr><th>Trip</th><th>Destination</th><th>Traveller</th><th>Dates</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div>' % rows)
              if rows else '<p class="muted">No upcoming trips.</p>', '<a href="/trips">All trips</a>'),
        panel("Approvals in progress", '<ul class="list">%s</ul>' % wl, '<a href="/approvals">All</a>'),
        panel("Travel alerts", al or '<p class="muted">No alerts.</p>'),
        panel("Policy at a glance", '<ul class="list"><li>Basic fares are not allowed</li><li>Up to %s for each one-way flight</li>'
                                    '<li>Hotels up to %s a night (%s in high-cost cities)</li><li>Book %d days ahead when you can</li></ul>' % (
                                        money(pol["air_one_way_cap_cents"]), money(pol["hotel_cap_cents"]), money(pol["hotel_cap_high_cost_cents"]),
                                        pol["air_advance_days"])))
    return layout(req, "Home", body, "home")


# ------------------------------------------------------------------------------------------------ flights: search and results
def read_search(req, src=None):
    g = src or req.arg
    v = {k: g(k) for k in ("from", "to", "depart", "return", "traveller", "trip_type", "trip", "leg")}
    v["trip_type"] = v["trip_type"] or ("round" if v["return"] else "oneway")
    e = {}
    aps = airports()
    if v["from"] not in aps:
        e["from"] = "Choose the airport you fly from."
    if v["to"] not in aps:
        e["to"] = "Choose the airport you fly to."
    if not e and v["from"] == v["to"]:
        e["to"] = "Choose a different airport from the one you fly from."
    d1 = parse_date(v["depart"])
    window = int(app.db.meta.get("search_window_days", 330))
    if not d1:
        e["depart"] = "Enter the departure date, for example 2026-12-08."
    elif d1 < today():
        e["depart"] = "The departure date is in the past."
    elif d1 > today() + dt.timedelta(days=window):
        e["depart"] = "Flights can be booked up to %d days ahead." % window
    d2 = None
    if v["trip_type"] == "round":
        d2 = parse_date(v["return"])
        if not d2:
            e["return"] = "Enter the return date, or choose One way."
        elif d1 and d2 < d1:
            e["return"] = "The return date is before the departure date."
        elif d2 > today() + dt.timedelta(days=window):
            e["return"] = "Flights can be booked up to %d days ahead." % window
    t = traveller_by_name(v["traveller"], req.account)
    if not t:
        e["traveller"] = "Choose who is travelling."
    trip = None
    if v["trip"]:
        trip = app.db.q1("SELECT * FROM trips WHERE ref = ?", (v["trip"],))
        if not trip or not can_see_trip(req.account, trip):
            e["trip"] = "That trip was not found."
        elif t and trip["traveller_id"] != t["id"]:
            e["traveller"] = "Trip %s is %s's. Choose that traveller or a new trip." % (trip["ref"], tname(traveller(trip["traveller_id"])))
    return v, e, d1, d2, t, trip


@app.get("/flights")
def flights_page(req):
    v = {k: req.arg(k) for k in ("from", "to", "depart", "return", "traveller", "trip", "trip_type")}
    if v["trip"] and not v["traveller"]:
        tr = app.db.q1("SELECT * FROM trips WHERE ref = ?", (v["trip"],))
        if tr:
            t = traveller(tr["traveller_id"])
            v["traveller"] = t["handle"]
            v["from"] = v["from"] or t["home_airport"]
    if not v["traveller"] and req.account["handle"]:
        v["traveller"] = req.account["handle"]
    body = head("Book flights", "Search every airline Fernlow uses. Prices include taxes and fees, one traveller.") + panel("Search", search_form(req, v))
    recent = app.db.q("SELECT DISTINCT s.origin, s.dest FROM flight_segments s JOIN flight_bookings b ON b.id = s.booking_id "
                      "WHERE s.seg_no = 1 ORDER BY b.booked_at DESC LIMIT 6")
    body += panel("Popular routes", '<div class="chips">%s</div>' % "".join(
        '<a class="chip" href="/flights?from=%s&amp;to=%s">%s to %s</a>' % (r["origin"], r["dest"], r["origin"], r["dest"]) for r in recent))
    return layout(req, "Flights", body, "flights", steps=1)


def apply_filters(req, opts):
    stops = set(req.args("stops"))
    dep = set(req.args("dep"))
    arr = set(req.args("arr"))
    als = set(req.args("airline"))
    fams = set(req.args("fare"))
    inpol = req.arg("policy") == "in"
    mx = None
    try:
        mx = int(float(req.arg("max").replace("$", "").replace(",", "")) * 100) if req.arg("max") else None
    except ValueError:
        mx = None
    out = []
    for o in opts:
        if stops and str(o["stops"]) not in stops:
            continue
        dm = o["segments"][0]["dep"].hour * 60 + o["segments"][0]["dep"].minute
        am = o["segments"][-1]["arr"].hour * 60 + o["segments"][-1]["arr"].minute
        if dep and not any(lo <= dm < hi for k, _, lo, hi in TIME_BUCKETS if k in dep):
            continue
        if arr and not any(lo <= am < hi for k, _, lo, hi in TIME_BUCKETS if k in arr):
            continue
        if als and not set(o["airlines"]) & als:
            continue
        fs = [f for f in o["fares"] if (not fams or f["family"] in fams) and (not inpol or f["in_policy"]) and (mx is None or f["total"] <= mx)]
        if not fs:
            continue
        out.append(dict(o, shown=fs))
    key = req.arg("sort") or "price"
    if key == "depart":
        out.sort(key=lambda o: o["segments"][0]["dep"])
    elif key == "arrive":
        out.sort(key=lambda o: o["segments"][-1]["arr"])
    elif key == "duration":
        out.sort(key=lambda o: (o["elapsed"], o["segments"][0]["dep"]))
    else:
        out.sort(key=lambda o: (min(f["total"] for f in o["shown"]), o["segments"][0]["dep"]))
    return out


def option_card(o, als, aps, hidden, leg_word):
    segs = o["segments"]
    first, last = segs[0], segs[-1]
    plus = (last["arr"].date() - first["dep"].date()).days
    names = " + ".join(s["flight"] for s in segs)
    al_names = " and ".join(sorted({als[s["airline"]]["name"] for s in segs}))
    if o["stops"]:
        lay = int((segs[1]["dep"] - segs[0]["arr"]).total_seconds() // 60)
        stop = "1 stop in %s, %s layover" % (aps[segs[0]["dest"]]["city"], fares.fmt_dur(lay))
    else:
        stop = "Nonstop"
    cells = []
    for f in o["shown"]:
        shown = True
        seats = '<div class="seats">%s left at this price</div>' % plural(f["seats"], "seat") if f["seats"] else ""
        cells.append("""<div class="fare%s"><div class="fname">%s</div><div class="fprice">%s</div>%s%s
<form method="post" action="/flights/select">%s<input type="hidden" name="key" value="%s"><input type="hidden" name="fare" value="%s">
<button class="btn btn-sel" type="submit">Select %s</button></form></div>""" % (
            "" if shown else " dim", esc(f["name"]), money(f["total"]), policy_badge(f["in_policy"], f["reasons"]), seats, hidden,
            esc(o["key"]), f["family"], esc(f["name"])))
    return """<article class="opt"><div class="opt-main"><div class="al-mark" style="background:%s">%s</div><div class="opt-times">
<div class="times"><b>%s</b> <span class="arrow">&rarr;</span> <b>%s</b>%s</div><div class="route">%s %s to %s %s, %s</div>
<div class="opt-meta"><span class="fl">%s</span> &middot; %s &middot; %s &middot; %s</div>
<a class="small" href="/flights/details?key=%s&amp;%s">Flight details and fare rules</a></div></div><div class="fares">%s</div></article>""" % (
        esc(als[first["airline"]]["color"]), esc(first["airline"]), tm(first["dep"]), tm(last["arr"]),
        ' <sup class="plus">+%d</sup>' % plus if plus else "", esc(aps[first["origin"]]["city"]), esc(first["origin"]),
        esc(aps[last["dest"]]["city"]), esc(last["dest"]), fares.fmt_dur(o["elapsed"]), esc(names), esc(al_names), esc(stop),
        esc(first["aircraft"]), esc(quote(o["key"], safe=":")), hidden_qs(hidden), "".join(cells))


def hidden_qs(hidden):
    pairs = re.findall(r'name="([^"]+)" value="([^"]*)"', hidden)
    from urllib.parse import urlencode
    return esc(urlencode(pairs))


@app.get("/flights/results")
def results(req):
    v, e, d1, d2, t, trip = read_search(req)
    if e:
        body = head("Book flights") + '<div class="form-error" role="alert">Check the search below.</div>' + panel("Search", search_form(req, v, e))
        return layout(req, "Flights", body, "flights", steps=1)
    leg = "ret" if req.arg("leg") == "ret" and v["trip_type"] == "round" else "out"
    bk = req.session.get("bk") or {}
    if leg == "ret" and not (bk.get("out") and bk.get("search", {}).get("depart") == v["depart"]):
        leg = "out"
    origin, dest, day = (v["from"], v["to"], d1) if leg == "out" else (v["to"], v["from"], d2)
    n = net()
    opts = n.priced(origin, dest, day)
    shown = apply_filters(req, opts)
    als, aps = airlines(), airports()
    hidden = "".join('<input type="hidden" name="%s" value="%s">' % (k, esc(v[k] or "")) for k in ("from", "to", "depart", "return", "traveller", "trip_type", "trip"))
    hidden += '<input type="hidden" name="leg" value="%s">' % leg
    # filters
    present_al = sorted({a for o in opts for a in o["airlines"]})

    def cb(name, val, label):
        i = "fl_%s_%s" % (name, val)
        return '<div class="check"><input type="checkbox" id="%s" name="%s" value="%s"%s> <label for="%s">%s</label></div>' % (
            i, name, esc(val), " checked" if val in req.args(name) else "", i, esc(label))
    filt = """<form class="filters" method="get" action="/flights/results">%s
<fieldset><legend>Stops</legend>%s%s</fieldset><fieldset><legend>Departure time</legend>%s</fieldset><fieldset><legend>Arrival time</legend>%s</fieldset>
<fieldset><legend>Airlines</legend>%s</fieldset><fieldset><legend>Fare class</legend>%s</fieldset><fieldset><legend>Price and policy</legend>%s%s</fieldset>%s
<div class="factions"><button class="btn btn-primary" type="submit">Apply filters</button><a class="btn btn-link" href="/flights/results?%s">Clear filters</a></div></form>""" % (
        hidden, cb("stops", "0", "Nonstop"), cb("stops", "1", "1 stop"),
        "".join(cb("dep", k, "Departs %s" % lab) for k, lab, _, _ in TIME_BUCKETS),
        "".join(cb("arr", k, "Arrives %s" % lab) for k, lab, _, _ in TIME_BUCKETS),
        "".join(cb("airline", c, als[c]["name"]) for c in present_al),
        "".join(cb("fare", f, fares.FAMILY_NAME[f]) for f in fares.FAMILIES),
        field("Maximum price", "max", req.arg("max"), hint="Per traveller, one way, for example 300", inputmode="decimal"),
        cb("policy", "in", "In policy fares only"),
        select("Sort by", "sort", [("price", "Lowest price"), ("depart", "Departure time"), ("arrive", "Arrival time"), ("duration", "Shortest trip")],
               req.arg("sort") or "price"),
        hidden_qs(hidden))
    leg_word = "outbound" if leg == "out" else "return"
    banner = ""
    if leg == "ret":
        ob = bk["out"]
        banner = '<div class="chosen">Outbound chosen: <b>%s</b>, %s, %s fare, %s. <a href="/flights/results?%s">Change</a></div>' % (
            esc(ob["label"]), esc(ob["when"]), esc(ob["fare_name"]), money(ob["total"]), hidden_qs(hidden.replace('value="ret"', 'value="out"')))
    title = "Choose your %s flight" % leg_word
    sub = "%s (%s) to %s (%s), %s. Traveller: %s.%s" % (esc(aps[origin]["city"]), origin, esc(aps[dest]["city"]), dest, day_label(day),
                                                         esc(tname(t)), (" Adding to trip %s." % esc(trip["ref"])) if trip else "")
    cards = "".join(option_card(o, als, aps, hidden, leg_word) for o in shown)
    count = '<div class="count">%s of %s</div>' % (plural(len(shown), "flight"), plural(len(opts), "flight")) if opts else ""
    if not opts:
        cards = '<div class="empty">No flights between these airports on that day. Try another date or a nearby airport.</div>'
    elif not shown:
        cards = '<div class="empty">No flights match these filters. <a href="/flights/results?%s">Clear filters</a></div>' % hidden_qs(hidden)
    body = head(title, sub, '<a class="btn" href="/flights?%s">Change search</a>' % hidden_qs(hidden)) + banner + \
        '<div class="results"><aside>%s</aside><section>%s%s</section></div>' % (filt, count, cards)
    return layout(req, "Choose your %s flight" % leg_word, body, "flights", steps=1)


@app.get("/flights/details")
def details(req):
    key = req.arg("key")
    n = net()
    date, segs = n.find(key)
    if not segs:
        raise not_found("That flight is not in the timetable.")
    als, aps = airlines(), airports()
    priced = next((o for o in n.priced(segs[0]["origin"], segs[-1]["dest"], date) if o["key"] == key), None)
    rows = []
    for i, s in enumerate(segs):
        if i:
            lay = int((s["dep"] - segs[i - 1]["arr"]).total_seconds() // 60)
            rows.append('<tr class="lay"><td colspan="5">Change planes in %s: %s layover</td></tr>' % (esc(aps[s["origin"]]["city"]), fares.fmt_dur(lay)))
        rows.append("<tr><td><b>%s</b><div class='muted'>%s</div></td><td>%s<div class='muted'>%s %s</div></td><td>%s<div class='muted'>%s %s</div></td><td>%s</td><td>%s</td></tr>" % (
            esc(s["flight"]), esc(als[s["airline"]]["name"]), tm(s["dep"]), esc(s["origin"]), day_label(s["dep"].date()), tm(s["arr"]),
            esc(s["dest"]), day_label(s["arr"].date()), fares.fmt_dur(s["block_min"]), esc(s["aircraft"])))
    fam = {f["code"]: f for f in app.db.q("SELECT * FROM fare_families ORDER BY sort")}
    frows = []
    hidden = "".join('<input type="hidden" name="%s" value="%s">' % (k, esc(req.arg(k))) for k in ("from", "to", "depart", "return", "traveller", "trip_type", "trip", "leg"))
    for f in (priced["fares"] if priced else []):
        ff = fam[f["family"]]
        frows.append("""<tr><td><b>%s</b><div class="muted">%s</div></td><td class="num">%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>
<td><form method="post" action="/flights/select">%s<input type="hidden" name="key" value="%s"><input type="hidden" name="fare" value="%s"><button class="btn btn-sel" type="submit">Select %s</button></form></td></tr>""" % (
            esc(ff["name"]), esc(ff["cabin"]), money(f["total"]), esc(ff["changes"]), esc(ff["cancellation"]), esc(ff["bags"]), esc(ff["seats"]),
            policy_badge(f["in_policy"], f["reasons"]), hidden, esc(key), f["family"], esc(ff["name"])))
    body = head("%s to %s, %s" % (aps[segs[0]["origin"]]["city"], aps[segs[-1]["dest"]]["city"], day_label(date)),
                " + ".join(s["flight"] for s in segs))
    body += panel("Flights", '<div class="tw"><table class="tbl"><thead><tr><th>Flight</th><th>Departs</th><th>Arrives</th><th>Flying time</th><th>Aircraft</th></tr></thead><tbody>%s</tbody></table></div>' % "".join(rows))
    body += panel("Fares and their rules", '<div class="tw"><table class="tbl rules"><thead><tr><th>Fare</th><th class="num">Price</th><th>Changes</th><th>Cancelling</th><th>Bags</th><th>Seats</th><th>Policy</th><th></th></tr></thead><tbody>%s</tbody></table></div>' % "".join(frows))
    body += '<p><a class="btn" href="javascript:history.back()">Back to results</a></p>'
    return layout(req, "Flight details", body, "flights", steps=1)


@app.post("/flights/select")
def select_flight(req):
    v, e, d1, d2, t, trip = read_search(req, req.field)
    if e:
        req.flash("error", "The search has changed. Search again.")
        return redirect("/flights")
    key, fam = req.field("key"), req.field("fare")
    n = net()
    date, segs = n.find(key)
    leg = req.field("leg") or "out"
    want = (v["from"], v["to"], d1) if leg != "ret" else (v["to"], v["from"], d2)
    if not segs or (segs[0]["origin"], segs[-1]["dest"], date) != want:
        raise HttpError(400, "That flight does not match the search", "Go back to the results and choose again.")
    opt = next((o for o in n.priced(segs[0]["origin"], segs[-1]["dest"], date) if o["key"] == key), None)
    f = next((x for x in (opt["fares"] if opt else []) if x["family"] == fam), None)
    if not f:
        req.flash("error", "That fare is no longer available. Choose another.")
        return redirect("/flights/results?" + "&".join("%s=%s" % (k, v[k] or "") for k in ("from", "to", "depart", "return", "traveller", "trip_type", "trip")))
    choice = {"key": key, "fare": fam, "fare_name": f["name"], "total": f["total"], "base": f["base"], "taxes": f["taxes"],
              "in_policy": f["in_policy"], "reasons": f["reasons"], "label": " + ".join(s["flight"] for s in segs),
              "when": "%s, %s to %s" % (day_label(date), tm(segs[0]["dep"]), tm(segs[-1]["arr"]))}
    bk = req.session.get("bk") or {}
    search = {k: v[k] for k in ("from", "to", "depart", "return", "traveller", "trip_type", "trip")}
    if leg != "ret":
        bk = {"search": search, "out": choice}
    else:
        bk["ret"] = choice
        bk["search"] = search
    req.session["bk"] = bk
    app.db.log(req.account["email"], "flight.selected", None, key, {"fare": fam, "leg": leg, "total_cents": f["total"]})
    if leg != "ret" and v["trip_type"] == "round":
        from urllib.parse import urlencode
        return redirect("/flights/results?" + urlencode(dict(search, leg="ret")))
    return redirect("/book/traveller")


# ------------------------------------------------------------------------------------------------ booking steps 2 to 4
def booking_or_restart(req):
    bk = req.session.get("bk")
    if not bk or not bk.get("out") or (bk["search"]["trip_type"] == "round" and not bk.get("ret")):
        req.flash("error", "Choose your flights first.")
        return None
    return bk


def chosen_summary(bk, n=None):
    n = n or net()
    aps, als = airports(), airlines()
    out = []
    for leg in ("out", "ret"):
        c = bk.get(leg)
        if not c:
            continue
        date, segs = n.find(c["key"])
        lines = "".join('<div class="segline"><b>%s</b> %s %s %s &rarr; %s %s %s <span class="muted">(%s, %s)</span></div>' % (
            esc(s["flight"]), esc(s["origin"]), tm(s["dep"]), "", esc(s["dest"]), tm(s["arr"]),
            ("+%d" % (s["arr"].date() - segs[0]["dep"].date()).days) if s["arr"].date() > segs[0]["dep"].date() else "",
            esc(als[s["airline"]]["name"]), fares.fmt_dur(s["block_min"])) for s in segs)
        out.append('<div class="chosen-leg"><div class="cl-h"><b>%s</b> %s, %s to %s</div>%s<div class="cl-f">%s fare, %s %s</div></div>' % (
            "Outbound" if leg == "out" else "Return", day_label(date), esc(aps[segs[0]["origin"]]["city"]), esc(aps[segs[-1]["dest"]]["city"]),
            lines, esc(c["fare_name"]), money(c["total"]), policy_badge(c["in_policy"], c["reasons"])))
    return "".join(out)


def traveller_form(req, bk, v, e):
    t = traveller_by_name(bk["search"]["traveller"], req.account)
    projects = [(p["code"], "%s %s" % (p["code"], p["name"])) for p in app.db.q("SELECT * FROM projects WHERE status = 'active' ORDER BY code")]
    loyal = json.loads(t["loyalty"] or "{}")
    first_al = net().find(bk["out"]["key"])[1][0]["airline"]
    trip = app.db.q1("SELECT * FROM trips WHERE ref = ?", (bk["search"]["trip"],)) if bk["search"].get("trip") else None
    aps = airports()
    v = v or {"first": t["first"], "middle": t["middle"] or "", "last": t["last"], "dob": t["dob"], "gender": t["gender"], "email": t["email"],
              "mobile": t["mobile"] or "", "ktn": t["ktn"] or "", "loyalty": loyal.get(first_al, ""), "seat": t["seat_pref"] or "No preference",
              "meal": t["meal_pref"] or "Standard", "trip_name": "%s %s" % (aps[bk["search"]["to"]]["city"], "trip"),
              "purpose": "", "project": "", "notes": ""}
    trip_fields = ""
    if not trip:
        trip_fields = '<h3>The trip</h3><div class="row2">%s%s</div><div class="row2">%s%s</div>' % (
            field("Trip name", "trip_name", v.get("trip_name", ""), required=True, error=e.get("trip_name")),
            select("Trip purpose", "purpose", PURPOSES, v.get("purpose", ""), required=True, error=e.get("purpose"), blank="Choose a purpose"),
            select("Project", "project", projects, v.get("project", ""), error=e.get("project"), blank="No project",
                   hint="Client trips use the client's project code."),
            textarea("Notes for the trip", "notes", v.get("notes", ""), rows=2))
    form = """<form method="post" action="/book/traveller" class="form">%s<h3>Traveller, as on their ID</h3><div class="row3">%s%s%s</div><div class="row3">%s%s%s</div>
<div class="row3">%s%s%s</div><div class="row2">%s%s</div>%s<div class="factions"><button class="btn btn-primary" type="submit">Continue to review</button>
<a class="btn btn-link" href="/book/cancel">Start again</a></div></form>""" % (
        ('<div class="form-error" role="alert">%s</div>' % esc(e["_form"])) if e.get("_form") else "",
        field("First name", "first", v.get("first", ""), required=True, error=e.get("first")),
        field("Middle name", "middle", v.get("middle", ""), error=e.get("middle")),
        field("Last name", "last", v.get("last", ""), required=True, error=e.get("last")),
        field("Date of birth", "dob", v.get("dob", ""), type_="date", required=True, error=e.get("dob")),
        select("Gender on ID", "gender", ["Female", "Male", "Unspecified (X)"], v.get("gender", ""), required=True, error=e.get("gender"), blank="Choose"),
        field("Known Traveler Number", "ktn", v.get("ktn", ""), error=e.get("ktn"), hint="Optional, 9 characters."),
        field("Email", "email", v.get("email", ""), type_="email", required=True, error=e.get("email")),
        field("Mobile phone", "mobile", v.get("mobile", ""), required=True, error=e.get("mobile")),
        field("Frequent flyer number", "loyalty", v.get("loyalty", ""), error=e.get("loyalty"), hint="For %s, optional." % airlines()[first_al]["name"]),
        select("Seat preference", "seat", ["Aisle", "Window", "No preference"], v.get("seat", "")),
        select("Meal", "meal", ["Standard", "Vegetarian", "Vegan", "Gluten-free", "Kosher", "Halal"], v.get("meal", "")),
        trip_fields)
    side = panel("Your flights", chosen_summary(bk)) + (panel("Adding to", '<p><a href="/trips/%s">%s %s</a></p>' % (esc(trip["ref"]), esc(trip["ref"]), esc(trip["name"]))) if trip else "")
    body = head("Traveller details", "Check the name matches the traveller's ID exactly.") + '<div class="cols"><div class="main-col">%s</div><div class="side-col">%s</div></div>' % (
        panel("Traveller", form), side)
    return layout(req, "Traveller details", body, "flights", steps=2)


@app.get("/book/traveller")
def book_traveller(req):
    bk = booking_or_restart(req)
    if not bk:
        return redirect("/flights")
    return traveller_form(req, bk, bk.get("pax"), {})


@app.post("/book/traveller")
def book_traveller_post(req):
    bk = booking_or_restart(req)
    if not bk:
        return redirect("/flights")
    v = {k: req.field(k) for k in ("first", "middle", "last", "dob", "gender", "email", "mobile", "ktn", "loyalty", "seat", "meal",
                                   "trip_name", "purpose", "project", "notes")}
    e = {}
    t = traveller_by_name(bk["search"]["traveller"], req.account)
    for k, msg in (("first", "Enter the first name as on the ID."), ("last", "Enter the last name as on the ID.")):
        if not v[k]:
            e[k] = msg
        elif not re.match(r"^[A-Za-z' .-]+$", v[k]):
            e[k] = "Use letters only, as on the ID."
    if t and v["first"] and v["last"] and (v["first"].lower() != t["first"].lower() or v["last"].lower() != t["last"].lower()):
        e["_form"] = "The name must match the traveller's profile (%s). Ask the travel desk to change a name." % tname(t)
    dob = parse_date(v["dob"])
    if not dob:
        e["dob"] = "Enter the date of birth, for example 1988-04-17."
    elif dob > today() - dt.timedelta(days=365 * 16):
        e["dob"] = "Business travellers must be 16 or older."
    if v["gender"] not in ("Female", "Male", "Unspecified (X)"):
        e["gender"] = "Choose the gender shown on the ID."
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]+$", v["email"] or ""):
        e["email"] = "Enter an email address."
    if not re.match(r"^\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}$", v["mobile"] or ""):
        e["mobile"] = "Enter a 10 digit mobile number, for example (503) 555-0100."
    if v["ktn"] and not re.match(r"^[A-Za-z0-9]{8,10}$", v["ktn"]):
        e["ktn"] = "A Known Traveler Number has 8 to 10 letters and digits."
    if v["loyalty"] and not re.match(r"^[A-Za-z]{0,3}\d{5,12}$", v["loyalty"].replace(" ", "")):
        e["loyalty"] = "That does not look like a frequent flyer number."
    if not bk["search"].get("trip"):
        if not v["trip_name"]:
            e["trip_name"] = "Give the trip a name."
        if v["purpose"] not in PURPOSES:
            e["purpose"] = "Choose the purpose of the trip."
        if v["project"] and not app.db.q1("SELECT 1 AS x FROM projects WHERE code = ?", (v["project"],)):
            e["project"] = "Choose a project."
    if e:
        return traveller_form(req, bk, v, e)
    bk["pax"] = v
    req.session["bk"] = bk
    return redirect("/book/review")


def review_page(req, bk, e):
    pol = policy()
    out_ok = all(bk[l]["in_policy"] for l in ("out", "ret") if bk.get(l))
    total = sum(bk[l]["total"] for l in ("out", "ret") if bk.get(l))
    base = sum(bk[l]["base"] for l in ("out", "ret") if bk.get(l))
    taxes = total - base
    d1 = parse_date(bk["search"]["depart"])
    notes = []
    for l in ("out", "ret"):
        c = bk.get(l)
        if c and not c["in_policy"]:
            notes.append(("out", "%s flight: %s" % ("Outbound" if l == "out" else "Return", join_reasons(c["reasons"]))))
    if (d1 - today()).days < pol["air_advance_days"]:
        notes.append(("warn", "Booked %d days before departure; the policy asks for %d days." % ((d1 - today()).days, pol["air_advance_days"])))
    notes.append(("info", "Tickets are issued when the trip is approved. The seats are held until then."))
    pn = "".join('<li class="pn-%s">%s</li>' % (k, esc(t)) for k, t in notes)
    pax = bk["pax"]
    reason = ""
    if not out_ok:
        reason = '<div class="reason-box"><h3>Booking outside the policy</h3>%s%s</div>' % (
            select("Reason for booking outside policy", "reason", REASONS, req.field("reason"), required=True, error=e.get("reason"), blank="Choose a reason"),
            textarea("Explain to your approver", "reason_text", req.field("reason_text"), rows=2, error=e.get("reason_text")))
    form = """<form method="post" action="/book/confirm" class="form">%s%s%s<div class="factions"><button class="btn btn-primary btn-lg" type="submit">Book flights</button>
<a class="btn btn-link" href="/book/traveller">Back</a><a class="btn btn-link" href="/book/cancel">Start again</a></div></form>""" % (
        ('<div class="form-error" role="alert">%s</div>' % esc(e["_form"])) if e.get("_form") else "", reason,
        '<div class="%s">%s%s</div>' % ("has-error" if e.get("rules") else "", checkbox("I have read the fare rules", "rules", req.field("rules") == "1"),
                                        '<div class="field-error">%s</div>' % esc(e["rules"]) if e.get("rules") else ""))
    price = '<table class="price"><tr><td>Fares</td><td class="num">%s</td></tr><tr><td>Taxes and fees</td><td class="num">%s</td></tr><tr class="tot"><td>Total</td><td class="num">%s</td></tr></table>' % (
        money(base), money(taxes), money(total))
    who = '<p><b>%s %s%s</b><br>%s, %s<br>Born %s, %s</p><p class="muted">Seat %s, meal %s%s%s</p>' % (
        esc(pax["first"]), (esc(pax["middle"]) + " ") if pax["middle"] else "", esc(pax["last"]), esc(pax["email"]), esc(pax["mobile"]),
        fdate(pax["dob"]), esc(pax["gender"]), esc(pax["seat"].lower()), esc(pax["meal"].lower()),
        (", Known Traveler Number on file" if pax["ktn"] else ""), (", frequent flyer %s" % esc(pax["loyalty"])) if pax["loyalty"] else "")
    body = head("Review and book", "Nothing is booked until you press Book flights.")
    body += '<div class="cols"><div class="main-col">%s%s%s</div><div class="side-col">%s%s</div></div>' % (
        panel("Flights", chosen_summary(bk)), panel("Policy check", '<ul class="pnotes">%s</ul>' % pn), panel("Book", form),
        panel("Price for one traveller", price), panel("Traveller", who))
    return layout(req, "Review and book", body, "flights", steps=3)


@app.get("/book/review")
def book_review(req):
    bk = booking_or_restart(req)
    if not bk:
        return redirect("/flights")
    if not bk.get("pax"):
        return redirect("/book/traveller")
    return review_page(req, bk, {})


def new_ref(prefix, table, col, start):
    mx = start
    for r in app.db.q("SELECT %s AS r FROM %s" % (col, table)):
        try:
            mx = max(mx, int(str(r["r"]).split("-")[-1]))
        except ValueError:
            pass
    return "%s-%d" % (prefix, mx + 7)


def new_pnr():
    import hashlib
    k = 0
    while True:
        h = hashlib.sha1(("%s|%s" % (now_iso(), k)).encode()).hexdigest().upper()
        s = "".join(c for c in h if c in "ABCDEFGHJKLMNPQRSTUVWXYZ23456789")[:6]
        if len(s) == 6 and not app.db.q1("SELECT 1 AS x FROM flight_bookings WHERE pnr = ?", (s,)):
            return s
        k += 1


@app.post("/book/confirm")
def book_confirm(req):
    bk = booking_or_restart(req)
    if not bk or not bk.get("pax"):
        return redirect("/flights")
    e = {}
    ok = all(bk[l]["in_policy"] for l in ("out", "ret") if bk.get(l))
    if not ok:
        if req.field("reason") not in REASONS:
            e["reason"] = "Choose why this booking is outside the policy."
        elif req.field("reason") == "Other" and not req.field("reason_text"):
            e["reason_text"] = "Explain the reason."
    if req.field("rules") != "1":
        e["rules"] = "Tick to confirm you have read the fare rules."
    # the fares must still be there at the same price
    n = net()
    for l in ("out", "ret"):
        c = bk.get(l)
        if not c:
            continue
        date, segs = n.find(c["key"])
        opt = next((o for o in n.priced(segs[0]["origin"], segs[-1]["dest"], date) if o["key"] == c["key"]), None) if segs else None
        f = next((x for x in (opt["fares"] if opt else []) if x["family"] == c["fare"]), None)
        if not f:
            e["_form"] = "The %s fare is no longer available. Start again to choose another." % c["fare_name"]
        elif f["total"] != c["total"]:
            e["_form"] = "The price of the %s flight changed to %s. Go back to the results to confirm." % ("outbound" if l == "out" else "return", money(f["total"]))
    if e:
        return review_page(req, bk, e)
    t = traveller_by_name(bk["search"]["traveller"], req.account)
    pax = bk["pax"]
    stamp = now_iso()
    acct = req.account["email"]
    trip_ref = bk["search"].get("trip")
    d1 = bk["search"]["depart"]
    d2 = bk["search"]["return"] or d1
    aps = airports()
    with app.db.transaction() as db:
        if trip_ref:
            trip = db.q1("SELECT * FROM trips WHERE ref = ?", (trip_ref,))
            new_status = "booked" if trip["status"] in ("approved", "declined") else trip["status"]
            db.update("trips", {"ref": trip_ref}, {"start_date": min(trip["start_date"], d1), "end_date": max(trip["end_date"], d2),
                                                   "status": new_status, "updated_at": stamp})
        else:
            trip_ref = new_ref("TR", "trips", "ref", 41000)
            db.insert("trips", {"ref": trip_ref, "traveller_id": t["id"], "name": pax["trip_name"], "purpose": pax["purpose"],
                                "destination": aps[bk["search"]["to"]]["city"], "start_date": d1, "end_date": d2, "status": "booked",
                                "created_by": acct, "created_at": stamp, "updated_at": stamp, "cost_center": t["cost_center"],
                                "project_code": pax["project"] or None, "notes": pax["notes"] or None})
        pnr = new_pnr()
        made = []
        for l in ("out", "ret"):
            c = bk.get(l)
            if not c:
                continue
            date, segs = n.find(c["key"])
            fid = db.insert("flight_bookings", {
                "trip_ref": trip_ref, "pnr": pnr,
                "direction": "return" if l == "ret" else ("outbound" if bk["search"]["trip_type"] == "round" else "one way"),
                "airline": segs[0]["airline"], "fare": c["fare"], "base_cents": c["base"], "taxes_cents": c["taxes"], "total_cents": c["total"],
                "status": "held", "booked_at": stamp, "booked_by": acct, "in_policy": 1 if c["in_policy"] else 0,
                "policy_notes": json.dumps(c["reasons"]), "reason_code": None if c["in_policy"] else req.field("reason"),
                "reason_text": None if c["in_policy"] else (req.field("reason_text") or None), "loyalty": pax["loyalty"] or None,
                "seat_pref": pax["seat"], "meal": pax["meal"], "ticket_no": None, "cancelled_at": None})
            for k, s in enumerate(segs, 1):
                db.insert("flight_segments", {"booking_id": fid, "seg_no": k, "flight": s["flight"], "airline": s["airline"], "origin": s["origin"],
                                              "dest": s["dest"], "dep_local": s["dep"].isoformat(timespec="minutes"),
                                              "arr_local": s["arr"].isoformat(timespec="minutes"), "block_min": s["block_min"],
                                              "aircraft": s["aircraft"], "cabin": fares.FAMILY_NAME[c["fare"]], "seat": None})
            made.append({"id": fid, "flights": [s["flight"] for s in segs], "date": date.isoformat(), "fare": c["fare"], "total_cents": c["total"]})
        if pax["ktn"] and not t["ktn"]:
            db.update("travellers", {"id": t["id"]}, {"ktn": pax["ktn"]})
    app.db.log(acct, "booking.created", "trips", trip_ref, {"pnr": pnr, "traveller": t["handle"], "bookings": made})
    for m in made:   # one event per booking too, so the checker can line each flight booking up with the call (t_wall)
        app.db.log(acct, "flight.booked", "flight_bookings", m["id"], {"trip": trip_ref, "pnr": pnr, "flights": m["flights"], "fare": m["fare"]})
    req.session.pop("bk", None)
    if notify.mail.enabled(app.db):
        legs = ["%s, %s: %s, %s fare, %s" % (m_dir, fdate(m["date"]), " + ".join(m["flights"]), fares.FAMILY_NAME[m["fare"]],
                                             money(m["total_cents"]))
                for m_dir, m in zip(["Outbound", "Return"] if len(made) == 2 else ["Flight"], made)]
        notify.booked(app.db, acct, req.account.get("display_name") or tname(req.account), trip_ref,
                      app.db.val("SELECT name FROM trips WHERE ref = ?", (trip_ref,), ""), (tname(t), t["email"]), pnr, legs,
                      money(trip_total(trip_ref)[2]), itinerary_doc(trip_ref))
    req.flash("ok", "Booked. Confirmation %s for %s. The seats are held until the trip is approved." % (pnr, tname(t)))
    return redirect("/trips/%s" % trip_ref)


@app.get("/book/cancel")
def book_cancel(req):
    req.session.pop("bk", None)
    req.session.pop("hk", None)
    return redirect("/flights")


# ------------------------------------------------------------------------------------------------ hotels
def hotel_search_args(req, src=None):
    g = src or req.arg
    v = {k: g(k) for k in ("city", "near", "check_in", "check_out", "rooms", "guests", "traveller", "trip")}
    e = {}
    city = app.db.q1("SELECT * FROM cities WHERE name = ?", (v["city"],))
    if not city:
        e["city"] = "Choose a city."
    ci, co = parse_date(v["check_in"]), parse_date(v["check_out"])
    if not ci:
        e["check_in"] = "Enter the check-in date."
    elif ci < today():
        e["check_in"] = "The check-in date is in the past."
    if not co:
        e["check_out"] = "Enter the check-out date."
    elif ci and co <= ci:
        e["check_out"] = "Check-out must be after check-in."
    elif ci and (co - ci).days > 28:
        e["check_out"] = "Stays longer than 28 nights are booked through the travel desk."
    try:
        rooms = int(v["rooms"] or 1)
        if not 1 <= rooms <= 4:
            raise ValueError
    except ValueError:
        rooms = 1
        e["rooms"] = "Choose 1 to 4 rooms."
    t = traveller_by_name(v["traveller"], req.account)
    if not t:
        e["traveller"] = "Choose who is staying."
    trip = app.db.q1("SELECT * FROM trips WHERE ref = ?", (v["trip"],)) if v["trip"] else None
    if v["trip"] and (not trip or not can_see_trip(req.account, trip)):
        e["trip"] = "That trip was not found."
    elif trip and t and trip["traveller_id"] != t["id"]:
        e["traveller"] = "Trip %s is %s's." % (trip["ref"], tname(traveller(trip["traveller_id"])))
    return v, e, city, ci, co, rooms, t, trip


def hotel_form(req, v, e):
    cities = [(c["name"], "%s, %s" % (c["name"], c["state"])) for c in app.db.q("SELECT * FROM cities ORDER BY name")]
    lms = app.db.q("SELECT * FROM landmarks ORDER BY city, kind DESC, name")
    near = [(str(l["id"]), "%s (%s)" % (l["name"], l["city"])) for l in lms]
    trav = [(t["handle"], tname(t)) for t in bookable_travellers(req.account)]
    return """<form class="search" method="get" action="/hotels/results"><div class="srow">%s%s%s%s</div><div class="srow">%s%s%s%s
<div class="sbtn"><button class="btn btn-primary btn-lg" type="submit">Search hotels</button></div></div></form>""" % (
        select("City", "city", cities, v.get("city", ""), required=True, error=e.get("city"), blank="Choose a city"),
        select("Near", "near", near, v.get("near", ""), blank="The city centre", hint="Distances are measured from here."),
        field("Check-in", "check_in", v.get("check_in", ""), type_="date", required=True, error=e.get("check_in")),
        field("Check-out", "check_out", v.get("check_out", ""), type_="date", required=True, error=e.get("check_out")),
        select("Rooms", "rooms", ["1", "2", "3", "4"], v.get("rooms") or "1", error=e.get("rooms")),
        select("Guests per room", "guests", ["1", "2", "3"], v.get("guests") or "1"),
        select("Guest", "traveller", trav, v.get("traveller") or (req.account["handle"] or ""), required=True, error=e.get("traveller"), blank="Choose a traveller"),
        select("Add to trip", "trip", [("", "A new trip")] + [(t["ref"], "%s %s" % (t["ref"], t["name"])) for t in open_trips(req.account)], v.get("trip", "")))


@app.get("/hotels")
def hotels_page(req):
    v = {k: req.arg(k) for k in ("city", "near", "check_in", "check_out", "rooms", "guests", "traveller", "trip")}
    if v["trip"]:
        tr = app.db.q1("SELECT * FROM trips WHERE ref = ?", (v["trip"],))
        if tr:
            v["city"] = v["city"] or tr["destination"]
            v["check_in"] = v["check_in"] or tr["start_date"]
            v["check_out"] = v["check_out"] or tr["end_date"]
            v["traveller"] = v["traveller"] or traveller(tr["traveller_id"])["handle"]
    body = head("Book a hotel", "Rates are per night before taxes; totals include taxes.") + panel("Search", hotel_form(req, v, {}))
    return layout(req, "Hotels", body, "hotels")


def dist_mi(a, b):
    return fares.miles_between({"lat": a["lat"], "lon": a["lon"]}, {"lat": b["lat"], "lon": b["lon"]})


def priced_hotels(city, ci, co, rooms, near):
    ovs = {(o["hotel"], o["date"]): o["rate_cents"] for o in app.db.q("SELECT * FROM hotel_rate_overrides")}
    rts = {r["code"]: r for r in app.db.q("SELECT * FROM room_types")}
    pol = policy()
    cap = fares.hotel_cap(pol, city)
    out = []
    for h in app.db.q("SELECT * FROM hotels WHERE city = ?", (city["name"],)):
        pr = fares.stay_price(h, rts["KING"], ci, co, ovs, city["tax_rate"], rooms)
        reasons = [] if pr["avg"] <= cap else ["Over the %s nightly cap for %s" % (money(cap), city["name"])]
        out.append({"hotel": h, "price": pr, "dist": round(dist_mi(h, near), 1), "in_policy": not reasons, "reasons": reasons, "cap": cap})
    return out


def map_svg(items, near):
    pts = [(x["hotel"]["lat"], x["hotel"]["lon"]) for x in items] + [(near["lat"], near["lon"])]
    la0, la1 = min(p[0] for p in pts), max(p[0] for p in pts)
    lo0, lo1 = min(p[1] for p in pts), max(p[1] for p in pts)
    pad_la, pad_lo = max(0.006, (la1 - la0) * 0.12), max(0.008, (lo1 - lo0) * 0.12)
    la0, la1, lo0, lo1 = la0 - pad_la, la1 + pad_la, lo0 - pad_lo, lo1 + pad_lo
    W, H = 520, 560
    kx = math.cos(math.radians((la0 + la1) / 2))
    span = max((lo1 - lo0) * kx / W, (la1 - la0) / H)

    def xy(lat, lon):
        cx, cy = (lo0 + lo1) / 2, (la0 + la1) / 2
        return W / 2 + (lon - cx) * kx / span, H / 2 - (lat - cy) / span
    out = ['<svg class="map" viewBox="0 0 %d %d" role="img" aria-label="Map of the hotels and %s">' % (W, H, esc(near["name"])),
           '<rect width="%d" height="%d" fill="#eef3f1"/>' % (W, H)]
    for i in range(1, 9):
        out.append('<line x1="0" y1="%d" x2="%d" y2="%d" stroke="#ffffff" stroke-width="%d"/>' % (i * H / 9, W, i * H / 9 + (12 if i % 3 == 0 else 0), 6 if i % 3 == 0 else 2))
        out.append('<line x1="%d" y1="0" x2="%d" y2="%d" stroke="#ffffff" stroke-width="%d"/>' % (i * W / 9, i * W / 9 - (10 if i % 4 == 0 else 0), H, 6 if i % 4 == 0 else 2))
    out.append('<path d="M-10 %d C %d %d, %d %d, %d %d" fill="none" stroke="#b9d6e6" stroke-width="18"/>' % (H * 0.72, W * 0.3, H * 0.62, W * 0.6, H * 0.9, W + 10, H * 0.78))
    out.append('<ellipse cx="%d" cy="%d" rx="46" ry="30" fill="#d4e8d0"/>' % (W * 0.22, H * 0.28))
    # one mile scale bar
    mile_px = (1 / 69.0) / span
    out.append('<g font-size="11" fill="#43505a"><line x1="16" y1="%d" x2="%d" y2="%d" stroke="#43505a" stroke-width="2"/><text x="16" y="%d">1 mile</text></g>' % (
        H - 18, 16 + mile_px, H - 18, H - 24))
    x, y = xy(near["lat"], near["lon"])
    out.append('<g><circle cx="%.1f" cy="%.1f" r="13" fill="#0f2742"/><path d="M%.1f %.1f l3 7 7 .5 -5.5 4.5 2 7 -6.5-4 -6.5 4 2-7 -5.5-4.5 7-.5z" fill="#ffd166"/>'
               '<text x="%.1f" y="%.1f" font-size="12" font-weight="700" fill="#0f2742">%s</text></g>' % (x, y, x, y - 9, x + 16, y + 4, esc(near["name"])))
    for n, it in enumerate(items, 1):
        x, y = xy(it["hotel"]["lat"], it["hotel"]["lon"])
        col = "#14a3b8" if it["in_policy"] else "#c2410c"
        out.append('<g><title>%d. %s, %s a night</title><circle cx="%.1f" cy="%.1f" r="12" fill="%s" stroke="#fff" stroke-width="2"/>'
                   '<text x="%.1f" y="%.1f" text-anchor="middle" font-size="11" font-weight="700" fill="#fff">%d</text></g>' % (
                       n, esc(it["hotel"]["name"]), money(it["price"]["avg"]), x, y, col, x, y + 4, n))
    out.append("</svg>")
    return "".join(out)


@app.get("/hotels/results")
def hotel_results(req):
    v, e, city, ci, co, rooms, t, trip = hotel_search_args(req)
    if e:
        body = head("Book a hotel") + '<div class="form-error" role="alert">Check the search below.</div>' + panel("Search", hotel_form(req, v, e))
        return layout(req, "Hotels", body, "hotels")
    near = app.db.q1("SELECT * FROM landmarks WHERE id = ? AND city = ?", (v["near"] or -1, city["name"])) or \
        app.db.q1("SELECT * FROM landmarks WHERE city = ? AND kind = 'Area'", (city["name"],))
    items = priced_hotels(city, ci, co, rooms, near)
    # filters
    try:
        mx = int(float(req.arg("max_rate")) * 100) if req.arg("max_rate") else None
    except ValueError:
        mx = None
    stars = req.arg("stars")
    dist = req.arg("distance")
    am = set(req.args("amenity"))
    br = set(req.args("brand"))
    shown = []
    for it in items:
        h = it["hotel"]
        if mx is not None and it["price"]["avg"] > mx:
            continue
        if stars and h["stars"] < float(stars):
            continue
        if dist and it["dist"] > float(dist):
            continue
        if am and not am <= {a.strip() for a in h["amenities"].split(",")}:
            continue
        if br and h["brand"] not in br:
            continue
        if req.arg("policy") == "in" and not it["in_policy"]:
            continue
        shown.append(it)
    sort = req.arg("sort") or "recommended"
    if sort == "price":
        shown.sort(key=lambda x: x["price"]["avg"])
    elif sort == "distance":
        shown.sort(key=lambda x: x["dist"])
    elif sort == "rating":
        shown.sort(key=lambda x: -x["hotel"]["rating"])
    else:
        shown.sort(key=lambda x: (not x["in_policy"], x["hotel"]["tag"] is None, x["dist"] * 40 + x["price"]["avg"] / 1000.0 - x["hotel"]["rating"] * 10))
    nights = (co - ci).days
    hidden = "".join('<input type="hidden" name="%s" value="%s">' % (k, esc(v[k] or "")) for k in ("city", "near", "check_in", "check_out", "rooms", "guests", "traveller", "trip"))
    qs = hidden_qs(hidden)

    def cb(name, val, label):
        i = "hf_%s_%s" % (name, re.sub(r"\W+", "_", val))
        return '<div class="check"><input type="checkbox" id="%s" name="%s" value="%s"%s> <label for="%s">%s</label></div>' % (
            i, name, esc(val), " checked" if val in req.args(name) else "", i, esc(label))
    brands = sorted({it["hotel"]["brand"] for it in items})
    filt = """<form class="filters" method="get" action="/hotels/results">%s%s%s%s<fieldset><legend>Amenities</legend>%s</fieldset><fieldset><legend>Hotel brand</legend>%s</fieldset>
<fieldset><legend>Policy</legend>%s</fieldset>%s<div class="factions"><button class="btn btn-primary" type="submit">Apply filters</button><a class="btn btn-link" href="/hotels/results?%s">Clear filters</a></div></form>""" % (
        hidden, field("Maximum nightly rate", "max_rate", req.arg("max_rate"), hint="Before taxes, for example 250", inputmode="decimal"),
        select("Star rating", "stars", [("3", "3 stars or more"), ("3.5", "3.5 stars or more"), ("4", "4 stars or more")], stars, blank="Any"),
        select("Distance", "distance", [("0.5", "Within half a mile"), ("1", "Within 1 mile"), ("2", "Within 2 miles"), ("5", "Within 5 miles")], dist, blank="Any distance"),
        "".join(cb("amenity", a, a) for a in ("Free breakfast", "Fitness center", "Free parking", "Airport shuttle", "Pool", "Restaurant", "Meeting rooms")),
        "".join(cb("brand", b, b) for b in brands), cb("policy", "in", "In policy hotels only"),
        select("Sort by", "sort", [("recommended", "Recommended"), ("price", "Lowest price"), ("distance", "Distance"), ("rating", "Guest rating")], sort), qs)
    cards = []
    for n, it in enumerate(shown, 1):
        h = it["hotel"]
        stars_html = '<span class="stars" aria-label="%g stars">%s</span>' % (h["stars"], "&#9733;" * int(h["stars"]) + ("&#189;" if h["stars"] % 1 else ""))
        tag = '<div class="tag-rec">%s</div>' % esc(h["tag"]) if h["tag"] else ""
        cards.append("""<article class="hcard"><div class="hnum%s">%d</div><div class="hbody"><h3><a href="/hotels/%s?%s">%s</a></h3>%s
<div class="hmeta">%s &middot; %.1f of 5 (%s reviews) &middot; %s mi from %s</div><div class="hmeta">%s</div><div class="amen">%s</div></div>
<div class="hprice"><div class="rate">%s</div><div class="per">a night, avg</div><div class="stay">%s for %s with taxes</div>%s
<a class="btn btn-sel" href="/hotels/%s?%s">View rooms</a></div></article>""" % (
            "" if it["in_policy"] else " out", n, esc(h["code"]), qs, esc(h["name"]), tag, stars_html, h["rating"], "{:,}".format(h["reviews"]), it["dist"],
            esc(near["name"]), esc(h["address"]), "".join('<span class="am">%s</span>' % esc(a.strip()) for a in h["amenities"].split(",")[:5]),
            money(it["price"]["avg"]), money(it["price"]["total"]), plural(nights, "night"), policy_badge(it["in_policy"], it["reasons"]),
            esc(h["code"]), qs))
    body = head("Hotels in %s" % city["name"], "%s to %s, %s, %s. Guest: %s. Policy cap %s a night." % (
        fdate(ci), fdate(co), plural(nights, "night"), plural(rooms, "room"), esc(tname(t)), money(items[0]["cap"] if items else 0)),
        '<a class="btn" href="/hotels?%s">Change search</a>' % qs)
    note = '<div class="lm-note">%s: %s</div>' % (esc(near["name"]), esc(near["note"])) if near.get("note") else ""
    body += '<div class="hresults"><aside>%s</aside><section><div class="count">%s of %s</div>%s%s</section><div class="mapcol">%s<div class="legend"><span class="dotc in"></span> In policy <span class="dotc out"></span> Out of policy <span class="dotc lm"></span> %s</div></div></div>' % (
        filt, plural(len(shown), "hotel"), plural(len(items), "hotel"), note,
        "".join(cards) or '<div class="empty">No hotels match these filters.</div>', map_svg(shown, near), esc(near["name"]))
    return layout(req, "Hotels in %s" % city["name"], body, "hotels")


@app.get("/hotels/<code>")
def hotel_page(req, code):
    if code == "book":                       # /hotels/book is the booking step, declared below this route
        return hotel_book(req)
    h = app.db.q1("SELECT * FROM hotels WHERE code = ?", (code,))
    if not h:
        raise not_found("That hotel is not on Halcyra.")
    v, e, city, ci, co, rooms, t, trip = hotel_search_args(req)
    city = app.db.q1("SELECT * FROM cities WHERE name = ?", (h["city"],))
    hidden = "".join('<input type="hidden" name="%s" value="%s">' % (k, esc(v[k] or "")) for k in ("city", "near", "check_in", "check_out", "rooms", "guests", "traveller", "trip"))
    facts = '<dl class="facts"><dt>Address</dt><dd>%s</dd><dt>Phone</dt><dd>%s</dd><dt>Check-in</dt><dd>From %s</dd><dt>Check-out</dt><dd>By %s</dd><dt>Cancelling</dt><dd>Free until %d hours before check-in on flexible rates</dd><dt>Amenities</dt><dd>%s</dd></dl>' % (
        esc(h["address"]), esc(h["phone"]), esc(h["checkin"]), esc(h["checkout"]), h["cancel_hours"], esc(h["amenities"]))
    rooms_html = '<p class="muted">Choose dates to see room rates.</p>'
    if not (e.get("check_in") or e.get("check_out")) and ci and co:
        ovs = {(o["hotel"], o["date"]): o["rate_cents"] for o in app.db.q("SELECT * FROM hotel_rate_overrides WHERE hotel = ?", (code,))}
        cap = fares.hotel_cap(policy(), city)
        rows = []
        for rt in app.db.q("SELECT * FROM room_types ORDER BY sort"):
            if rt["code"] not in h["rooms"].split(","):
                continue
            pr = fares.stay_price(h, rt, ci, co, ovs, city["tax_rate"], rooms)
            ok = pr["avg"] <= cap
            rows.append("""<tr><td><b>%s</b><div class="muted">%s, sleeps %d</div></td><td>%s</td><td class="num">%s</td><td class="num">%s</td><td>%s</td>
<td><form method="post" action="/hotels/%s/select">%s<input type="hidden" name="room" value="%s"><button class="btn btn-sel" type="submit">Select %s</button></form></td></tr>""" % (
                esc(rt["name"]), esc(rt["beds"]), rt["sleeps"], "Free cancellation" if rt["refundable"] else "Non-refundable, pay now",
                money(pr["avg"]), money(pr["total"]), policy_badge(ok, [] if ok else ["Over the %s nightly cap" % money(cap)]), esc(code), hidden,
                rt["code"], esc(rt["name"])))
        rooms_html = '<div class="tw"><table class="tbl"><thead><tr><th>Room</th><th>Rate</th><th class="num">Per night</th><th class="num">Stay with taxes</th><th>Policy</th><th></th></tr></thead><tbody>%s</tbody></table></div>' % "".join(rows)
    body = head(h["name"], "%s &middot; %g stars &middot; %.1f of 5 from %s reviews" % (esc(h["city"]), h["stars"], h["rating"], "{:,}".format(h["reviews"])),
                '<a class="btn" href="/hotels/results?%s">Back to hotels</a>' % hidden_qs(hidden))
    if h["tag"]:
        body += '<div class="tag-rec big">%s</div>' % esc(h["tag"])
    body += '<div class="cols"><div class="main-col">%s</div><div class="side-col">%s</div></div>' % (
        panel("Rooms for %s to %s" % (fdate(ci), fdate(co)) if ci and co else "Rooms", rooms_html), panel("About the hotel", "<p>%s</p>%s" % (esc(h["description"]), facts)))
    return layout(req, h["name"], body, "hotels", crumbs=[("Hotels", "/hotels"), (h["city"], "/hotels/results?%s" % hidden_qs(hidden)), (h["name"], None)])


@app.post("/hotels/<code>/select")
def hotel_select(req, code):
    h = app.db.q1("SELECT * FROM hotels WHERE code = ?", (code,))
    if not h:
        raise not_found()
    v, e, city, ci, co, rooms, t, trip = hotel_search_args(req, req.field)
    rt = app.db.q1("SELECT * FROM room_types WHERE code = ?", (req.field("room"),))
    if e or not rt or rt["code"] not in h["rooms"].split(","):
        req.flash("error", "Choose the dates and a room again.")
        return redirect("/hotels")
    req.session["hk"] = {"hotel": code, "room": rt["code"], "search": v}
    app.db.log(req.account["email"], "hotel.selected", "hotels", code, {"room": rt["code"], "check_in": v["check_in"], "check_out": v["check_out"]})
    return redirect("/hotels/book")


def hotel_book_page(req, e):
    hk = req.session.get("hk")
    h = app.db.q1("SELECT * FROM hotels WHERE code = ?", (hk["hotel"],))
    v, _, _, ci, co, rooms, t, trip = hotel_search_args(req, lambda k: hk["search"].get(k, ""))
    city = app.db.q1("SELECT * FROM cities WHERE name = ?", (h["city"],))
    rt = app.db.q1("SELECT * FROM room_types WHERE code = ?", (hk["room"],))
    ovs = {(o["hotel"], o["date"]): o["rate_cents"] for o in app.db.q("SELECT * FROM hotel_rate_overrides WHERE hotel = ?", (h["code"],))}
    pr = fares.stay_price(h, rt, ci, co, ovs, city["tax_rate"], rooms)
    cap = fares.hotel_cap(policy(), city)
    ok = pr["avg"] <= cap
    trips = [(x["ref"], "%s %s (%s to %s)" % (x["ref"], x["name"], fdate(x["start_date"]), fdate(x["end_date"]))) for x in open_trips(req.account, t["id"])]
    reason = ""
    if not ok:
        reason = '<div class="reason-box"><h3>Booking outside the policy</h3><p>%s a night is over the %s cap for %s.</p>%s%s</div>' % (
            money(pr["avg"]), money(cap), esc(city["name"]),
            select("Reason for booking outside policy", "reason", REASONS, req.field("reason"), required=True, error=e.get("reason"), blank="Choose a reason"),
            textarea("Explain to your approver", "reason_text", req.field("reason_text"), rows=2, error=e.get("reason_text")))
    nightly = "".join("<tr><td>%s</td><td class='num'>%s</td></tr>" % (fdate(ci + dt.timedelta(days=i)), money(n)) for i, n in enumerate(pr["nights"]))
    form = """<form method="post" action="/hotels/book" class="form">%s<div class="row2">%s%s</div>%s%s%s%s<div class="factions"><button class="btn btn-primary btn-lg" type="submit">Book hotel</button>
<a class="btn btn-link" href="/hotels/results?%s">Back to hotels</a></div></form>""" % (
        ('<div class="form-error" role="alert">%s</div>' % esc(e["_form"])) if e.get("_form") else "",
        select("Add to trip", "trip", trips, req.field("trip") or hk["search"].get("trip") or "", blank="Create a new trip", error=e.get("trip")),
        field("Hotel loyalty number", "loyalty", req.field("loyalty"), hint="Optional."),
        textarea("Special requests", "requests", req.field("requests"), rows=2, hint="For example a quiet room or a late arrival. Not guaranteed."),
        reason, checkbox("I agree to the hotel's cancellation policy", "terms", req.field("terms") == "1"),
        ('<div class="field-error">%s</div>' % esc(e["terms"])) if e.get("terms") else "",
        hidden_qs("".join('<input type="hidden" name="%s" value="%s">' % (k, esc(hk["search"].get(k) or "")) for k in hk["search"])))
    summary = '<p><b>%s</b><br>%s</p><p>%s, %s<br>%s to %s, %s, %s</p><table class="price">%s<tr><td>Rooms</td><td class="num">%d</td></tr><tr><td>Subtotal</td><td class="num">%s</td></tr><tr><td>Taxes</td><td class="num">%s</td></tr><tr class="tot"><td>Total</td><td class="num">%s</td></tr></table>%s' % (
        esc(h["name"]), esc(h["address"]), esc(rt["name"]), "free cancellation until %d hours before" % h["cancel_hours"] if rt["refundable"] else "non-refundable",
        fdate(ci), fdate(co), plural(len(pr["nights"]), "night"), "guest %s" % esc(tname(t)), nightly, rooms, money(pr["subtotal"]), money(pr["taxes"]),
        money(pr["total"]), policy_badge(ok, [] if ok else ["Over the %s nightly cap" % money(cap)]))
    body = head("Book %s" % h["name"], "Pay at the hotel with the Fernlow card on file.")
    body += '<div class="cols"><div class="main-col">%s</div><div class="side-col">%s</div></div>' % (panel("Booking", form), panel("Your stay", summary))
    return layout(req, "Book hotel", body, "hotels")


@app.get("/hotels/book")
def hotel_book(req):
    if not req.session.get("hk"):
        req.flash("error", "Choose a hotel and a room first.")
        return redirect("/hotels")
    return hotel_book_page(req, {})


@app.post("/hotels/book")
def hotel_book_post(req):
    hk = req.session.get("hk")
    if not hk:
        return redirect("/hotels")
    h = app.db.q1("SELECT * FROM hotels WHERE code = ?", (hk["hotel"],))
    v, e0, _, ci, co, rooms, t, _ = hotel_search_args(req, lambda k: hk["search"].get(k, ""))
    if e0:
        req.flash("error", "The stay has changed. Search again.")
        return redirect("/hotels")
    city = app.db.q1("SELECT * FROM cities WHERE name = ?", (h["city"],))
    rt = app.db.q1("SELECT * FROM room_types WHERE code = ?", (hk["room"],))
    ovs = {(o["hotel"], o["date"]): o["rate_cents"] for o in app.db.q("SELECT * FROM hotel_rate_overrides WHERE hotel = ?", (h["code"],))}
    pr = fares.stay_price(h, rt, ci, co, ovs, city["tax_rate"], rooms)
    cap = fares.hotel_cap(policy(), city)
    ok = pr["avg"] <= cap
    e = {}
    trip = None
    if req.field("trip"):
        trip = app.db.q1("SELECT * FROM trips WHERE ref = ?", (req.field("trip"),))
        if not trip or trip["traveller_id"] != t["id"] or trip["status"] in ("cancelled", "completed"):
            e["trip"] = "Choose one of %s's open trips, or a new trip." % tname(t)
    if not ok:
        if req.field("reason") not in REASONS:
            e["reason"] = "Choose why this hotel is outside the policy."
        elif req.field("reason") == "Other" and not req.field("reason_text"):
            e["reason_text"] = "Explain the reason."
    if req.field("terms") != "1":
        e["terms"] = "Tick to agree to the cancellation policy."
    if trip and not e:
        clash = app.db.q1("SELECT * FROM hotel_bookings WHERE trip_ref = ? AND status != 'cancelled' AND check_in < ? AND check_out > ?",
                          (trip["ref"], co.isoformat(), ci.isoformat()))
        if clash:
            e["_form"] = "Trip %s already has a hotel for these nights. Cancel it on the trip page first." % trip["ref"]
    if e:
        return hotel_book_page(req, e)
    stamp = now_iso()
    acct = req.account["email"]
    with app.db.transaction() as db:
        if trip:
            ref = trip["ref"]
            db.update("trips", {"ref": ref}, {"start_date": min(trip["start_date"], ci.isoformat()), "end_date": max(trip["end_date"], co.isoformat()),
                                              "status": "booked" if trip["status"] in ("approved", "declined") else trip["status"], "updated_at": stamp})
        else:
            ref = new_ref("TR", "trips", "ref", 41000)
            db.insert("trips", {"ref": ref, "traveller_id": t["id"], "name": "%s hotel stay" % h["city"], "purpose": "Other", "destination": h["city"],
                                "start_date": ci.isoformat(), "end_date": co.isoformat(), "status": "booked", "created_by": acct, "created_at": stamp,
                                "updated_at": stamp, "cost_center": t["cost_center"], "project_code": None, "notes": None})
        import hashlib
        conf = "H%07d" % (int(hashlib.sha1((stamp + h["code"] + ref).encode()).hexdigest()[:8], 16) % 10000000)
        hid = db.insert("hotel_bookings", {
            "trip_ref": ref, "hotel": h["code"], "room_type": rt["code"], "check_in": ci.isoformat(), "check_out": co.isoformat(),
            "nights": len(pr["nights"]), "rooms": rooms, "guests": int(hk["search"].get("guests") or 1), "rate_cents": pr["avg"],
            "subtotal_cents": pr["subtotal"], "taxes_cents": pr["taxes"], "total_cents": pr["total"], "confirmation": conf, "status": "reserved",
            "booked_at": stamp, "booked_by": acct, "in_policy": 1 if ok else 0,
            "policy_notes": json.dumps([] if ok else ["Over the %s nightly cap" % money(cap)]), "reason_code": None if ok else req.field("reason"),
            "reason_text": None if ok else (req.field("reason_text") or None), "special_requests": req.field("requests") or None,
            "loyalty": req.field("loyalty") or None, "cancelled_at": None})
    app.db.log(acct, "hotel.added", "hotel_bookings", hid, {"trip": ref, "hotel": h["code"], "room": rt["code"], "check_in": ci.isoformat(),
                                                            "check_out": co.isoformat(), "total_cents": pr["total"]})
    req.session.pop("hk", None)
    req.flash("ok", "%s is booked for %s to %s. Confirmation %s." % (h["name"], fdate(ci), fdate(co), conf))
    return redirect("/trips/%s" % ref)


# ------------------------------------------------------------------------------------------------ trips
@app.get("/trips")
def trips_page(req):
    a = req.account
    scope, args = trips_scope(a)
    tab = req.arg("view") or "upcoming"
    where = [scope]
    t0 = today().isoformat()
    if tab == "upcoming":
        where.append("t.end_date >= ? AND t.status NOT IN ('cancelled', 'completed')")
        args = args + [t0]
    elif tab == "past":
        where.append("(t.end_date < ? OR t.status = 'completed') AND t.status != 'cancelled'")
        args = args + [t0]
    elif tab == "cancelled":
        where.append("t.status = 'cancelled'")
    if req.arg("traveller"):
        tv = traveller_by_name(req.arg("traveller"))
        where.append("t.traveller_id = ?")
        args.append(tv["id"] if tv else -1)
    if req.arg("status"):
        where.append("t.status = ?")
        args.append(req.arg("status"))
    if req.arg("q"):
        where.append("(t.ref LIKE ? OR lower(t.name) LIKE ? OR lower(t.destination) LIKE ?)")
        q = "%" + req.arg("q").lower() + "%"
        args += [q, q, q]
    rows = app.db.q("SELECT t.*, v.first, v.last, v.handle FROM trips t JOIN travellers v ON v.id = t.traveller_id WHERE %s ORDER BY t.start_date %s"
                    % (" AND ".join(where), "DESC" if tab in ("past", "cancelled", "all") else "ASC"), args)
    per = 20
    page, pages, off = paginate(len(rows), req.int_arg("page", 1), per)
    trs = "".join('<tr><td><a href="/trips/%s">%s</a></td><td>%s</td><td><a href="/travellers/%s">%s %s</a></td><td>%s</td><td>%s to %s</td><td class="num">%s</td><td>%s</td></tr>' % (
        esc(t["ref"]), esc(t["ref"]), esc(t["name"]), esc(t["handle"]), esc(t["first"]), esc(t["last"]), esc(t["destination"]), fdate(t["start_date"]),
        fdate(t["end_date"]), money(trip_total(t["ref"])[2]), trip_pill(t["status"])) for t in rows[off:off + per])
    tabs = "".join('<a class="subtab%s" href="/trips?view=%s">%s</a>' % (" active" if tab == k else "", k, lab)
                   for k, lab in (("upcoming", "Upcoming"), ("past", "Past"), ("cancelled", "Cancelled"), ("all", "All trips")))
    trav = [(t["handle"], tname(t)) for t in bookable_travellers(a)]
    filt = '<form class="inline" method="get" action="/trips"><input type="hidden" name="view" value="%s">%s%s%s<button class="btn" type="submit">Show</button></form>' % (
        esc(tab), field("Search trips", "q", req.arg("q"), hint="Trip number, name or city"),
        select("Traveller", "traveller", trav, req.arg("traveller"), blank="Everyone") if len(trav) > 1 else "",
        select("Status", "status", [(k, v[0]) for k, v in TRIP_STATUS.items()], req.arg("status"), blank="Any status"))
    table = ('<div class="tw"><table class="tbl"><thead><tr><th>Trip</th><th>Name</th><th>Traveller</th><th>Destination</th><th>Dates</th><th class="num">Total</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div>' % trs) if trs else '<div class="empty">No trips here.</div>'
    body = head("Trips", plural(len(rows), "trip"), '<a class="btn btn-primary" href="/flights">Book flights</a><a class="btn" href="/hotels">Book a hotel</a>')
    body += '<div class="subtabs">%s</div>' % tabs + filt + table + pager(req, page, pages, len(rows), per, "trips")
    return layout(req, "Trips", body, "trips")


def trip_row(req, ref):
    t = app.db.q1("SELECT * FROM trips WHERE ref = ?", (ref,))
    if not t or not can_see_trip(req.account, t):
        raise not_found("There is no trip with that number, or it is not one you can see.")
    return t


def trip_flights(ref):
    out = []
    for b in app.db.q("SELECT * FROM flight_bookings WHERE trip_ref = ? ORDER BY id", (ref,)):
        b["segments"] = app.db.q("SELECT * FROM flight_segments WHERE booking_id = ? ORDER BY seg_no", (b["id"],))
        out.append(b)
    return out


def trip_hotels(ref):
    return app.db.q("SELECT b.*, h.name AS hotel_name, h.address, h.phone, h.checkin, h.checkout, r.name AS room_name FROM hotel_bookings b "
                    "JOIN hotels h ON h.code = b.hotel JOIN room_types r ON r.code = b.room_type WHERE b.trip_ref = ? ORDER BY b.id", (ref,))


@app.get("/trips/<ref>")
def trip_page(req, ref):
    t = trip_row(req, ref)
    tv = traveller(t["traveller_id"])
    als, aps = airlines(), airports()
    fam = {f["code"]: f for f in app.db.q("SELECT * FROM fare_families")}
    editable = t["status"] in ("booked", "pending_approval", "approved", "declined") and t["end_date"] >= today().isoformat()
    fl_html = []
    for b in trip_flights(ref):
        segs = b["segments"]
        lab, tone = BOOKING_STATUS.get(b["status"], (b["status"], "mute"))
        lines = []
        for i, s in enumerate(segs):
            d0, d1 = dt.datetime.fromisoformat(s["dep_local"]), dt.datetime.fromisoformat(s["arr_local"])
            if i:
                lay = int((d0 - dt.datetime.fromisoformat(segs[i - 1]["arr_local"])).total_seconds() // 60)
                lines.append('<div class="lay">Change planes in %s, %s layover</div>' % (esc(aps[s["origin"]]["city"]), fares.fmt_dur(lay)))
            lines.append('<div class="seg"><div class="seg-t"><b>%s</b> %s<br><span class="muted">%s</span></div><div class="seg-r"><b>%s</b> %s &rarr; <b>%s</b> %s</div>'
                         '<div class="seg-m">%s, %s, %s%s</div></div>' % (
                             esc(s["flight"]), esc(als[s["airline"]]["name"]), day_label(d0.date()), tm(d0), esc(s["origin"]), tm(d1), esc(s["dest"]),
                             fares.fmt_dur(s["block_min"]), esc(s["aircraft"]), esc(s["cabin"]), (", seat %s" % esc(s["seat"])) if s["seat"] else ""))
        acts = ""
        if editable and b["status"] in ("held", "ticketed"):
            acts = '<form method="post" action="/trips/%s/flights/%d/cancel" class="inline"><button class="btn btn-danger small" type="submit">Cancel %s flight</button></form>' % (
                esc(ref), b["id"], esc(b["direction"]))
        notes = json.loads(b["policy_notes"] or "[]")
        fl_html.append("""<div class="booking"><div class="bk-h"><b>%s</b> %s <span class="muted">Confirmation <b>%s</b></span>%s</div>%s
<div class="bk-f">%s fare: %s. %s. %s%s%s</div><div class="bk-a">%s</div></div>""" % (
            esc(b["direction"].capitalize()), pill(lab, tone), esc(b["pnr"]), (" <span class='muted'>Ticket %s</span>" % esc(b["ticket_no"])) if b["ticket_no"] else "",
            "".join(lines), esc(fam[b["fare"]]["name"]), money(b["total_cents"]), esc(fam[b["fare"]]["changes"]),
            policy_badge(b["in_policy"], notes), (' <span class="muted">Reason: %s%s</span>' % (esc(b["reason_code"]), (", " + esc(b["reason_text"])) if b["reason_text"] else "")) if b["reason_code"] else "",
            (' <span class="muted">Frequent flyer %s</span>' % esc(b["loyalty"])) if b["loyalty"] else "", acts))
    ht_html = []
    for h in trip_hotels(ref):
        lab, tone = BOOKING_STATUS.get(h["status"], (h["status"], "mute"))
        acts = ""
        if editable and h["status"] == "reserved":
            acts = '<form method="post" action="/trips/%s/hotels/%d/cancel" class="inline"><button class="btn btn-danger small" type="submit">Cancel hotel</button></form>' % (esc(ref), h["id"])
        ht_html.append("""<div class="booking"><div class="bk-h"><b>%s</b> %s <span class="muted">Confirmation <b>%s</b></span></div><div class="muted">%s, %s</div>
<div class="bk-f">%s to %s, %s, %s. %s a night, %s with taxes. %s%s</div><div class="bk-a">%s</div></div>""" % (
            esc(h["hotel_name"]), pill(lab, tone), esc(h["confirmation"]), esc(h["address"]), esc(h["phone"]), fdate(h["check_in"]), fdate(h["check_out"]),
            plural(h["nights"], "night"), esc(h["room_name"]), money(h["rate_cents"]), money(h["total_cents"]),
            policy_badge(h["in_policy"], json.loads(h["policy_notes"] or "[]")),
            (' <span class="muted">Reason: %s</span>' % esc(h["reason_code"])) if h["reason_code"] else "", acts))
    f, hh, tot = trip_total(ref)
    apps = app.db.q("SELECT p.*, v.first, v.last FROM approvals p JOIN travellers v ON v.id = p.approver_id WHERE p.trip_ref = ? ORDER BY p.submitted_at", (ref,))
    ap_html = "".join('<li><b>%s</b> to %s %s, %s%s%s</li>' % (
        APPROVAL_STATUS[p["status"]][0], esc(p["first"]), esc(p["last"]), fdate(p["submitted_at"]),
        (": &ldquo;%s&rdquo;" % esc(p["note"])) if p["note"] else "", (" Decision: %s" % esc(p["decision_note"])) if p["decision_note"] else "") for p in apps) \
        or '<li class="muted">Not sent for approval yet.</li>'
    acts = ['<a class="btn" href="/trips/%s/itinerary.pdf">Download itinerary (PDF)</a>' % esc(ref)]
    if editable:
        acts.append('<a class="btn" href="/flights?trip=%s">Add flights</a>' % esc(ref))
        acts.append('<a class="btn" href="/hotels?trip=%s">Add a hotel</a>' % esc(ref))
    if t["status"] in ("booked", "declined") and editable:
        acts.append('<a class="btn btn-primary" href="/trips/%s/approval">Submit for approval</a>' % esc(ref))
    if t["status"] == "pending_approval":
        acts.append('<form method="post" action="/trips/%s/withdraw" class="inline"><button class="btn" type="submit">Withdraw approval request</button></form>' % esc(ref))
    if editable:
        acts.append('<form method="post" action="/trips/%s/cancel" class="inline"><button class="btn btn-danger" type="submit">Cancel trip</button></form>' % esc(ref))
    proj = app.db.q1("SELECT * FROM projects WHERE code = ?", (t["project_code"],)) if t["project_code"] else None
    facts = '<dl class="facts"><dt>Traveller</dt><dd>%s, %s</dd><dt>Dates</dt><dd>%s to %s</dd><dt>Purpose</dt><dd>%s</dd><dt>Project</dt><dd>%s</dd><dt>Cost center</dt><dd>%s</dd><dt>Booked by</dt><dd>%s, %s</dd>%s</dl>' % (
        tlink(tv), esc(tv["title"]), fdate(t["start_date"]), fdate(t["end_date"]), esc(t["purpose"] or ""),
        esc("%s %s" % (proj["code"], proj["name"])) if proj else "None", esc(t["cost_center"] or ""), esc(t["created_by"]), fdate(t["created_at"]),
        ("<dt>Notes</dt><dd>%s</dd>" % esc(t["notes"])) if t["notes"] else "")
    cost = '<table class="price"><tr><td>Flights</td><td class="num">%s</td></tr><tr><td>Hotel</td><td class="num">%s</td></tr><tr class="tot"><td>Trip total</td><td class="num">%s</td></tr></table>' % (money(f), money(hh), money(tot))
    body = head("%s: %s" % (ref, t["name"]), "%s &middot; %s" % (trip_pill(t["status"]), esc(t["destination"] or "")), "".join(acts))
    body += '<div class="cols"><div class="main-col">%s%s</div><div class="side-col">%s%s%s</div></div>' % (
        panel("Flights", "".join(fl_html) or '<p class="muted">No flights on this trip.</p>'),
        panel("Hotel", "".join(ht_html) or '<p class="muted">No hotel on this trip.%s</p>' % (' <a href="/hotels?trip=%s">Add a hotel</a>' % esc(ref) if editable else "")),
        panel("Trip", facts), panel("Cost", cost), panel("Approval", '<ul class="list">%s</ul>' % ap_html))
    return layout(req, "%s %s" % (ref, t["name"]), body, "trips", crumbs=[("Trips", "/trips"), (ref, None)])


def refresh_trip_status(ref, stamp, actor):
    act_f = app.db.val("SELECT COUNT(*) FROM flight_bookings WHERE trip_ref = ? AND status != 'cancelled'", (ref,), 0)
    act_h = app.db.val("SELECT COUNT(*) FROM hotel_bookings WHERE trip_ref = ? AND status != 'cancelled'", (ref,), 0)
    t = app.db.q1("SELECT * FROM trips WHERE ref = ?", (ref,))
    if not act_f and not act_h and t["status"] != "cancelled":
        app.db.update("trips", {"ref": ref}, {"status": "cancelled", "updated_at": stamp})
        app.db.ex("UPDATE approvals SET status = 'withdrawn', decided_at = ? WHERE trip_ref = ? AND status = 'pending'", (stamp, ref))
        app.db.log(actor, "trip.cancelled", "trips", ref, {"why": "nothing left on the trip"})
    elif t["status"] == "approved":
        app.db.update("trips", {"ref": ref}, {"status": "booked", "updated_at": stamp})


@app.post("/trips/<ref>/flights/<bid>/cancel")
def cancel_flight(req, ref, bid):
    t = trip_row(req, ref)
    b = app.db.q1("SELECT * FROM flight_bookings WHERE id = ? AND trip_ref = ?", (bid, ref))
    if not b or b["status"] not in ("held", "ticketed"):
        req.flash("error", "That flight cannot be cancelled.")
        return redirect("/trips/%s" % ref)
    stamp = now_iso()
    app.db.update("flight_bookings", {"id": b["id"]}, {"status": "cancelled", "cancelled_at": stamp})
    app.db.log(req.account["email"], "booking.cancelled", "flight_bookings", b["id"], {"trip": ref, "pnr": b["pnr"], "direction": b["direction"]})
    refresh_trip_status(ref, stamp, req.account["email"])
    req.flash("ok", "The %s flight is cancelled%s." % (b["direction"], ", for a travel credit" if b["fare"] == "STD" and b["status"] == "ticketed" else ""))
    return redirect("/trips/%s" % ref)


@app.post("/trips/<ref>/hotels/<hid>/cancel")
def cancel_hotel(req, ref, hid):
    t = trip_row(req, ref)
    h = app.db.q1("SELECT * FROM hotel_bookings WHERE id = ? AND trip_ref = ?", (hid, ref))
    if not h or h["status"] != "reserved":
        req.flash("error", "That hotel cannot be cancelled.")
        return redirect("/trips/%s" % ref)
    stamp = now_iso()
    app.db.update("hotel_bookings", {"id": h["id"]}, {"status": "cancelled", "cancelled_at": stamp})
    app.db.log(req.account["email"], "hotel.cancelled", "hotel_bookings", h["id"], {"trip": ref, "hotel": h["hotel"]})
    refresh_trip_status(ref, stamp, req.account["email"])
    req.flash("ok", "The hotel is cancelled.")
    return redirect("/trips/%s" % ref)


@app.post("/trips/<ref>/cancel")
def cancel_trip(req, ref):
    t = trip_row(req, ref)
    if t["status"] in ("cancelled", "completed"):
        req.flash("error", "This trip is already %s." % t["status"])
        return redirect("/trips/%s" % ref)
    stamp = now_iso()
    with app.db.transaction() as db:
        db.ex("UPDATE flight_bookings SET status = 'cancelled', cancelled_at = ? WHERE trip_ref = ? AND status IN ('held', 'ticketed')", (stamp, ref))
        db.ex("UPDATE hotel_bookings SET status = 'cancelled', cancelled_at = ? WHERE trip_ref = ? AND status = 'reserved'", (stamp, ref))
        db.ex("UPDATE approvals SET status = 'withdrawn', decided_at = ? WHERE trip_ref = ? AND status = 'pending'", (stamp, ref))
        db.update("trips", {"ref": ref}, {"status": "cancelled", "updated_at": stamp})
    app.db.log(req.account["email"], "trip.cancelled", "trips", ref)
    req.flash("ok", "Trip %s is cancelled." % ref)
    return redirect("/trips/%s" % ref)


@app.post("/trips/<ref>/withdraw")
def withdraw(req, ref):
    t = trip_row(req, ref)
    if t["status"] != "pending_approval":
        req.flash("error", "This trip is not waiting for approval.")
        return redirect("/trips/%s" % ref)
    stamp = now_iso()
    app.db.ex("UPDATE approvals SET status = 'withdrawn', decided_at = ? WHERE trip_ref = ? AND status = 'pending'", (stamp, ref))
    app.db.update("trips", {"ref": ref}, {"status": "booked", "updated_at": stamp})
    app.db.log(req.account["email"], "approval.withdrawn", "trips", ref)
    req.flash("ok", "The approval request is withdrawn. Change the trip and send it again.")
    return redirect("/trips/%s" % ref)


def trip_snapshot(ref):
    snap = {"flights": [], "hotel": None}
    for b in trip_flights(ref):
        if b["status"] == "cancelled":
            continue
        snap["flights"].append({"flights": [s["flight"] for s in b["segments"]], "date": b["segments"][0]["dep_local"][:10],
                                "fare": fares.FAMILY_NAME[b["fare"]], "total_cents": b["total_cents"], "pnr": b["pnr"]})
    for h in trip_hotels(ref):
        if h["status"] != "cancelled":
            snap["hotel"] = {"hotel": h["hotel_name"], "check_in": h["check_in"], "check_out": h["check_out"], "rooms": h["rooms"],
                             "rate_cents": h["rate_cents"], "total_cents": h["total_cents"]}
    snap["total_cents"] = trip_total(ref)[2]
    return snap


def approval_form(req, t, e, v):
    apprs = [(str(a["id"]), "%s %s, %s" % (a["first"], a["last"], a["title"])) for a in app.db.q(
        "SELECT * FROM travellers WHERE is_approver = 1 AND status = 'active' ORDER BY first, last")]
    tv = traveller(t["traveller_id"])
    snap = trip_snapshot(t["ref"])
    items = "".join("<li>%s on %s, %s fare, %s</li>" % (" + ".join(esc(x) for x in f["flights"]), fdate(f["date"]), esc(f["fare"]), money(f["total_cents"])) for f in snap["flights"])
    if snap["hotel"]:
        items += "<li>%s, %s to %s, %s</li>" % (esc(snap["hotel"]["hotel"]), fdate(snap["hotel"]["check_in"]), fdate(snap["hotel"]["check_out"]), money(snap["hotel"]["total_cents"]))
    form = """<form method="post" action="/trips/%s/approval" class="form">%s%s%s<div class="factions"><button class="btn btn-primary btn-lg" type="submit">Send for approval</button>
<a class="btn btn-link" href="/trips/%s">Back to the trip</a></div></form>""" % (
        esc(t["ref"]), ('<div class="form-error" role="alert">%s</div>' % esc(e["_form"])) if e.get("_form") else "",
        select("Approver", "approver", apprs, v.get("approver", ""), required=True, error=e.get("approver"), blank="Choose an approver",
               hint="Usually the traveller's manager, shown on the traveller's profile."),
        textarea("Note to approver", "note", v.get("note", ""), rows=3, error=e.get("note")), esc(t["ref"]))
    body = head("Send %s for approval" % t["ref"], "%s for %s" % (esc(t["name"]), esc(tname(tv))))
    body += '<div class="cols"><div class="main-col">%s</div><div class="side-col">%s</div></div>' % (
        panel("Approval", form), panel("What the approver sees", '<ul class="list">%s</ul><p><b>Trip total %s</b></p>' % (items, money(snap["total_cents"]))))
    return layout(req, "Send for approval", body, "trips", crumbs=[("Trips", "/trips"), (t["ref"], "/trips/" + t["ref"]), ("Approval", None)])


@app.get("/trips/<ref>/approval")
def approval_page(req, ref):
    t = trip_row(req, ref)
    if t["status"] not in ("booked", "declined"):
        req.flash("error", "Only a booked trip that is not waiting for approval can be sent.")
        return redirect("/trips/%s" % ref)
    return approval_form(req, t, {}, {})


@app.post("/trips/<ref>/approval")
def approval_post(req, ref):
    t = trip_row(req, ref)
    v = {"approver": req.field("approver"), "note": req.field("note")}
    e = {}
    if t["status"] not in ("booked", "declined"):
        req.flash("error", "This trip is %s." % TRIP_STATUS[t["status"]][0].lower())
        return redirect("/trips/%s" % ref)
    ap = app.db.q1("SELECT * FROM travellers WHERE id = ? AND is_approver = 1", (v["approver"] if v["approver"].isdigit() else -1,))
    if not ap:
        e["approver"] = "Choose who approves this trip."
    elif ap["id"] == t["traveller_id"]:
        e["approver"] = "Travellers cannot approve their own trips."
    if len(v["note"]) > 600:
        e["note"] = "Keep the note under 600 characters."
    snap = trip_snapshot(ref)
    if not snap["flights"] and not snap["hotel"]:
        e["_form"] = "There is nothing booked on this trip."
    if e:
        return approval_form(req, t, e, v)
    stamp = now_iso()
    aref = new_ref("AP", "approvals", "ref", 20000)
    app.db.insert("approvals", {"ref": aref, "trip_ref": ref, "approver_id": ap["id"], "requested_by": req.account["email"], "note": v["note"] or None,
                                "status": "pending", "submitted_at": stamp, "decided_at": None, "decision_note": None,
                                "snapshot": json.dumps(snap, sort_keys=True)})
    app.db.update("trips", {"ref": ref}, {"status": "pending_approval", "updated_at": stamp})
    app.db.log(req.account["email"], "approval.submitted", "approvals", aref, {"trip": ref, "approver": ap["handle"], "total_cents": snap["total_cents"]})
    tv = traveller(t["traveller_id"])
    notify.approval_requested(app.db, req.account["email"], aref, ref, t["name"], (tname(tv), tv["email"]), (tname(ap), ap["email"]),
                              money(snap["total_cents"]), v["note"])
    req.flash("ok", "Trip %s is sent to %s for approval (%s)." % (ref, tname(ap), aref))
    return redirect("/trips/%s" % ref)


@app.get("/trips/<ref>/itinerary.pdf")
def itinerary_pdf(req, ref):
    trip_row(req, ref)          # the access check: a 404 for a trip this account cannot see
    data, name = itinerary_doc(ref)
    app.db.log(req.account["email"], "itinerary.downloaded", "trips", ref)
    return download(data, "application/pdf", name)


def itinerary_doc(ref):
    """The itinerary PDF of a trip as (bytes, file name): the download, and the attachment of the booking emails."""
    t = app.db.q1("SELECT * FROM trips WHERE ref = ?", (ref,))
    tv = traveller(t["traveller_id"])
    als, aps = airlines(), airports()
    pdf = PDF(title="Itinerary %s" % ref, author="Halcyra for Business", subject=t["name"])
    pdf.rect(0, 0, 612, 78, fill="#0f2742")
    pdf.text(40, 46, "halcyra", 24, "F2", "#ffffff")
    pdf.text(140, 46, "for Business", 11, "F1", "#9fd8e3")
    pdf.text(572, 38, "Itinerary %s" % ref, 13, "F2", "#ffffff", align="right")
    pdf.text(572, 56, "Issued %s" % fdate(today()), 9, "F1", "#c9d6e6", align="right")
    y = 108
    pdf.text(40, y, t["name"], 16, "F2")
    y += 22
    f, hh, tot = trip_total(ref)
    for k, val in [("Traveller", "%s %s%s" % (tv["first"], (tv["middle"] + " ") if tv["middle"] else "", tv["last"])), ("Company", COMPANY),
                   ("Dates", "%s to %s" % (fdate(t["start_date"]), fdate(t["end_date"]))), ("Trip status", TRIP_STATUS[t["status"]][0]),
                   ("Trip reference", ref), ("Cost center", t["cost_center"] or "")]:
        pdf.text(40, y, k, 9, "F2", "#4a5568")
        pdf.text(150, y, val, 9)
        y += 15
    y += 10
    for b in trip_flights(ref):
        if y > 640:
            pdf.new_page()
            y = 60
        pdf.rect(40, y, 532, 22, fill="#e6f4f7")
        pdf.text(48, y + 15, "%s flight, confirmation %s, %s fare%s" % (b["direction"].capitalize(), b["pnr"], fares.FAMILY_NAME[b["fare"]],
                                                                         " (CANCELLED)" if b["status"] == "cancelled" else ""), 10, "F2", "#0f2742")
        pdf.text(564, y + 15, money(b["total_cents"]), 10, "F2", "#0f2742", align="right")
        y += 30
        rows = []
        for s in b["segments"]:
            d0, d1 = dt.datetime.fromisoformat(s["dep_local"]), dt.datetime.fromisoformat(s["arr_local"])
            rows.append([s["flight"], als[s["airline"]]["name"], "%s %s %s" % (s["origin"], fdate(d0.date()), tm(d0)),
                         "%s %s %s" % (s["dest"], fdate(d1.date()), tm(d1)), fares.fmt_dur(s["block_min"]), s["seat"] or "At check-in"])
        y = pdf.table(40, y, [("Flight", 60, "left"), ("Airline", 96, "left"), ("Departs", 130, "left"), ("Arrives", 130, "left"),
                              ("Time", 54, "left"), ("Seat", 62, "left")], rows, size=8.5)
        extra = []
        if b["loyalty"]:
            extra.append("Frequent flyer %s" % b["loyalty"])
        if b["ticket_no"]:
            extra.append("Ticket %s" % b["ticket_no"])
        extra.append("Bags: %s" % app.db.val("SELECT bags FROM fare_families WHERE code = ?", (b["fare"],)))
        y = pdf.para(40, y + 14, ". ".join(extra) + ".", 532, 8.5, color="#4a5568") + 10
    for h in trip_hotels(ref):
        if y > 660:
            pdf.new_page()
            y = 60
        pdf.rect(40, y, 532, 22, fill="#fdf1e2")
        pdf.text(48, y + 15, "Hotel, confirmation %s%s" % (h["confirmation"], " (CANCELLED)" if h["status"] == "cancelled" else ""), 10, "F2", "#7a3e00")
        pdf.text(564, y + 15, money(h["total_cents"]), 10, "F2", "#7a3e00", align="right")
        y += 36
        for line in ("%s, %s" % (h["hotel_name"], h["address"]), "Check in %s from %s; check out %s by %s" % (fdate(h["check_in"]), h["checkin"], fdate(h["check_out"]), h["checkout"]),
                     "%s, %s, %s a night before taxes. Phone %s" % (h["room_name"], plural(h["nights"], "night"), money(h["rate_cents"]), h["phone"])):
            pdf.text(48, y, line, 9)
            y += 14
        y += 8
    pdf.line(40, y + 6, 572, y + 6, 1, "#0f2742")
    pdf.text(40, y + 24, "Trip total", 11, "F2")
    pdf.text(572, y + 24, money(tot), 11, "F2", align="right")
    pdf.text(40, 760, "Booked through Halcyra for Business for %s 24-hour travel desk (800) 555-0167." % COMPANY, 8, "F1", "#718096")
    return pdf.output(), "Itinerary %s %s.pdf" % (ref, tname(tv))


# ------------------------------------------------------------------------------------------------ approvals
@app.get("/approvals")
def approvals_page(req):
    a = req.account
    view = req.arg("view") or ("mine" if a["is_approver"] else "sent")
    status = req.arg("status") or ""
    if view == "mine":
        where, args = ["p.approver_id = ?"], [a["traveller_id"] or -1]
    else:
        where, args = ["p.requested_by = ?"], [a["email"]]
        if is_arranger(a) and view == "all":
            where, args = ["1 = 1"], []
    if status:
        where.append("p.status = ?")
        args.append(status)
    rows = app.db.q("SELECT p.*, t.name, t.start_date, t.traveller_id, v.first, v.last, ap.first AS af, ap.last AS al FROM approvals p JOIN trips t ON t.ref = p.trip_ref "
                    "JOIN travellers v ON v.id = t.traveller_id JOIN travellers ap ON ap.id = p.approver_id WHERE %s ORDER BY p.status = 'pending' DESC, p.submitted_at DESC"
                    % " AND ".join(where), args)
    per = 20
    page, pages, off = paginate(len(rows), req.int_arg("page", 1), per)
    trs = "".join('<tr><td><a href="/approvals/%s">%s</a></td><td><a href="/trips/%s">%s</a></td><td>%s %s</td><td>%s %s</td><td>%s</td><td>%s</td></tr>' % (
        esc(p["ref"]), esc(p["ref"]), esc(p["trip_ref"]), esc(p["name"]), esc(p["first"]), esc(p["last"]), esc(p["af"]), esc(p["al"]),
        fdate(p["submitted_at"]), pill(*APPROVAL_STATUS[p["status"]])) for p in rows[off:off + per])
    tabs = []
    if a["is_approver"]:
        tabs.append(("mine", "Waiting for me and decided by me"))
    tabs.append(("sent", "Sent by me"))
    if is_arranger(a):
        tabs.append(("all", "Everyone's"))
    tab_html = "".join('<a class="subtab%s" href="/approvals?view=%s">%s</a>' % (" active" if view == k else "", k, lab) for k, lab in tabs)
    filt = '<form class="inline" method="get" action="/approvals"><input type="hidden" name="view" value="%s">%s<button class="btn" type="submit">Show</button></form>' % (
        esc(view), select("Status", "status", [(k, v[0]) for k, v in APPROVAL_STATUS.items()], status, blank="Any status"))
    table = ('<div class="tw"><table class="tbl"><thead><tr><th>Request</th><th>Trip</th><th>Traveller</th><th>Approver</th><th>Sent</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div>' % trs) if trs else '<div class="empty">No approval requests here.</div>'
    body = head("Approvals", "Trips are ticketed once the approver says yes.") + '<div class="subtabs">%s</div>' % tab_html + filt + table + pager(req, page, pages, len(rows), per, "requests")
    return layout(req, "Approvals", body, "approvals")


@app.get("/approvals/<ref>")
def approval_detail(req, ref):
    p = app.db.q1("SELECT * FROM approvals WHERE ref = ?", (ref,))
    if not p:
        raise not_found("There is no approval request with that number.")
    t = trip_row(req, p["trip_ref"])
    ap, tv = traveller(p["approver_id"]), traveller(t["traveller_id"])
    snap = json.loads(p["snapshot"] or "{}")
    items = "".join("<li>%s on %s, %s fare, %s</li>" % (" + ".join(esc(x) for x in f["flights"]), fdate(f["date"]), esc(f["fare"]), money(f["total_cents"])) for f in snap.get("flights", []))
    if snap.get("hotel"):
        items += "<li>%s, %s to %s, %s</li>" % (esc(snap["hotel"]["hotel"]), fdate(snap["hotel"]["check_in"]), fdate(snap["hotel"]["check_out"]), money(snap["hotel"]["total_cents"]))
    facts = '<dl class="facts"><dt>Trip</dt><dd><a href="/trips/%s">%s %s</a></dd><dt>Traveller</dt><dd>%s</dd><dt>Approver</dt><dd>%s</dd><dt>Sent by</dt><dd>%s, %s</dd><dt>Note</dt><dd>%s</dd><dt>Status</dt><dd>%s</dd>%s</dl>' % (
        esc(t["ref"]), esc(t["ref"]), esc(t["name"]), tlink(tv), tlink(ap), esc(p["requested_by"]), fdate(p["submitted_at"]), esc(p["note"] or ""),
        pill(*APPROVAL_STATUS[p["status"]]), ("<dt>Decided</dt><dd>%s%s</dd>" % (fdate(p["decided_at"]), (", " + esc(p["decision_note"])) if p["decision_note"] else "")) if p["decided_at"] else "")
    dec = ""
    if p["status"] == "pending" and req.account["traveller_id"] == p["approver_id"]:
        dec = panel("Your decision", '<form method="post" action="/approvals/%s/decide" class="form">%s<div class="factions"><button class="btn btn-primary" name="decision" value="approve" type="submit">Approve trip</button><button class="btn btn-danger" name="decision" value="decline" type="submit">Decline trip</button></div></form>' % (
            esc(ref), textarea("Note to the traveller", "note", "", rows=2, hint="Needed when you decline.")))
    body = head("Approval %s" % ref) + '<div class="cols"><div class="main-col">%s%s</div><div class="side-col">%s</div></div>' % (
        panel("Request", facts), dec, panel("Trip when sent", '<ul class="list">%s</ul><p><b>Total %s</b></p>' % (items, money(snap.get("total_cents", 0)))))
    return layout(req, "Approval %s" % ref, body, "approvals", crumbs=[("Approvals", "/approvals"), (ref, None)])


@app.post("/approvals/<ref>/decide")
def approval_decide(req, ref):
    p = app.db.q1("SELECT * FROM approvals WHERE ref = ?", (ref,))
    if not p:
        raise not_found()
    if req.account["traveller_id"] != p["approver_id"]:
        raise HttpError(403, "Not your approval", "Only the approver named on the request can decide it.")
    if p["status"] != "pending":
        req.flash("error", "This request was already decided.")
        return redirect("/approvals/%s" % ref)
    d = req.field("decision")
    note = req.field("note")
    if d not in ("approve", "decline"):
        req.flash("error", "Choose Approve trip or Decline trip.")
        return redirect("/approvals/%s" % ref)
    if d == "decline" and not note:
        req.flash("error", "Say why you are declining, so the traveller can change the trip.")
        return redirect("/approvals/%s" % ref)
    stamp = now_iso()
    st = "approved" if d == "approve" else "declined"
    with app.db.transaction() as db:
        db.update("approvals", {"ref": ref}, {"status": st, "decided_at": stamp, "decision_note": note or None})
        db.update("trips", {"ref": p["trip_ref"]}, {"status": st, "updated_at": stamp})
        if st == "approved":
            for b in db.q("SELECT * FROM flight_bookings WHERE trip_ref = ? AND status = 'held'", (p["trip_ref"],)):
                pre = {"CV": "618", "AT": "742", "VL": "835", "TS": "491", "BM": "618"}.get(b["airline"], "900")
                db.update("flight_bookings", {"id": b["id"]}, {"status": "ticketed", "ticket_no": "%s %d" % (pre, 2100000000 + b["id"] * 7919 % 99999999)})
    app.db.log(req.account["email"], "approval.%s" % st, "approvals", ref, {"trip": p["trip_ref"], "note": note})
    if notify.mail.enabled(app.db):
        tr = app.db.q1("SELECT * FROM trips WHERE ref = ?", (p["trip_ref"],))
        tv = traveller(tr["traveller_id"])
        notify.approval_decided(app.db, req.account["email"], ref, tr["ref"], tr["name"], (tname(tv), tv["email"]), p["requested_by"],
                                req.account.get("display_name") or tname(req.account), st, note,
                                itinerary_doc(tr["ref"]) if st == "approved" else None)
    req.flash("ok", "Trip %s is %s." % (p["trip_ref"], st))
    return redirect("/approvals/%s" % ref)


# ------------------------------------------------------------------------------------------------ travellers
@app.get("/travellers")
def travellers_page(req):
    q, dept, home = req.arg("q"), req.arg("department"), req.arg("home")
    where, args = ["v.status = 'active'"], []
    if not is_arranger(req.account):
        where.append("(v.id = ? OR v.manager_id = ?)")
        args += [req.account["traveller_id"], req.account["traveller_id"]]
    if q:
        where.append("(lower(v.first || ' ' || v.last) LIKE ? OR lower(v.title) LIKE ? OR lower(v.email) LIKE ?)")
        args += ["%" + q.lower() + "%"] * 3
    if dept:
        where.append("v.department = ?")
        args.append(dept)
    if home:
        where.append("v.home_airport = ?")
        args.append(home)
    rows = app.db.q("SELECT v.*, m.first AS mf, m.last AS ml, m.handle AS mh, (SELECT COUNT(*) FROM trips t WHERE t.traveller_id = v.id AND t.end_date >= ? "
                    "AND t.status NOT IN ('cancelled', 'completed')) AS up FROM travellers v LEFT JOIN travellers m ON m.id = v.manager_id WHERE %s ORDER BY v.last, v.first"
                    % " AND ".join(where), [today().isoformat()] + args)
    per = 25
    page, pages, off = paginate(len(rows), req.int_arg("page", 1), per)
    trs = "".join('<tr><td><a href="/travellers/%s">%s %s</a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class="num">%d</td><td><a class="btn small" href="/flights?traveller=%s&amp;from=%s">Book for %s</a></td></tr>' % (
        esc(v["handle"]), esc(v["first"]), esc(v["last"]), esc(v["title"]), esc(v["department"]), esc(v["home_airport"]),
        ('<a href="/travellers/%s">%s %s</a>' % (esc(v["mh"]), esc(v["mf"]), esc(v["ml"]))) if v["mh"] else "-", v["up"], esc(v["handle"]),
        esc(v["home_airport"]), esc(v["first"])) for v in rows[off:off + per])
    depts = [r["department"] for r in app.db.q("SELECT DISTINCT department FROM travellers ORDER BY department")]
    filt = '<form class="inline" method="get" action="/travellers">%s%s%s<button class="btn" type="submit">Search</button></form>' % (
        field("Name or title", "q", q), select("Department", "department", depts, dept, blank="All departments"),
        select("Home airport", "home", ["PDX", "SEA", "BOI"], home, blank="Any"))
    body = head("Travellers", "Fernlow's travel profiles, from the company directory") + filt + \
        '<div class="tw"><table class="tbl"><thead><tr><th>Name</th><th>Title</th><th>Department</th><th>Home airport</th><th>Manager and approver</th><th class="num">Upcoming trips</th><th></th></tr></thead><tbody>%s</tbody></table></div>' % trs + \
        pager(req, page, pages, len(rows), per, "travellers")
    return layout(req, "Travellers", body, "travellers")


@app.get("/travellers/<handle>")
def traveller_page(req, handle, e=None):
    v = app.db.q1("SELECT * FROM travellers WHERE handle = ?", (handle,))
    if not v:
        raise not_found("There is no traveller with that name.")
    mgr = traveller(v["manager_id"])
    loyal = json.loads(v["loyalty"] or "{}")
    als = airlines()
    trips = app.db.q("SELECT * FROM trips WHERE traveller_id = ? ORDER BY start_date DESC LIMIT 12", (v["id"],))
    tr = "".join('<tr><td><a href="/trips/%s">%s</a></td><td>%s</td><td>%s to %s</td><td>%s</td></tr>' % (
        esc(t["ref"]), esc(t["ref"]), esc(t["name"]), fdate(t["start_date"]), fdate(t["end_date"]), trip_pill(t["status"])) for t in trips)
    facts = [("Title", esc(v["title"])), ("Department", esc(v["department"])), ("Cost center", esc(v["cost_center"])),
             ("Home airport", "%s (%s)" % (esc(airports()[v["home_airport"]]["city"]), esc(v["home_airport"]))),
             ("Manager", (tlink(mgr) + ', <span class="muted">approves trips</span>') if mgr else "None"),
             ("Email", esc(v["email"])), ("Mobile", esc(v["mobile"] or "")), ("Name on ID", esc("%s %s%s" % (v["first"], (v["middle"] + " ") if v["middle"] else "", v["last"]))),
             ("Known Traveler Number", ("On file, ending %s" % esc(v["ktn"][-4:])) if v["ktn"] else "None"),
             ("Passport", ("%s, expires %s" % (esc(v["passport_country"]), fdate(v["passport_expires"]))) if v["passport_country"] else "None on file"),
             ("Seat", esc(v["seat_pref"] or "")), ("Meal", esc(v["meal_pref"] or "")),
             ("Frequent flyer", ", ".join("%s %s" % (esc(als[k]["name"]), esc(n)) for k, n in sorted(loyal.items())) or "None")]
    e = e or {}
    pref = ""
    if is_arranger(req.account) or req.account["traveller_id"] == v["id"]:
        pref = panel("Preferences", '<form method="post" action="/travellers/%s/preferences" class="form">%s%s%s%s<div class="factions"><button class="btn btn-primary" type="submit">Save preferences</button></div></form>' % (
            esc(handle), select("Seat preference", "seat", ["Aisle", "Window", "No preference"], v["seat_pref"] or ""),
            select("Meal", "meal", ["Standard", "Vegetarian", "Vegan", "Gluten-free", "Kosher", "Halal"], v["meal_pref"] or ""),
            "".join(field("%s frequent flyer number" % als[c]["name"], "loyalty_%s" % c, loyal.get(c, ""), error=e.get("loyalty_" + c)) for c in ("CV", "AT", "VL", "TS")),
            field("Known Traveler Number", "ktn", v["ktn"] or "", error=e.get("ktn"))))
    body = head("%s %s" % (v["first"], v["last"]), esc(v["title"]), '<a class="btn btn-primary" href="/flights?traveller=%s&amp;from=%s">Book flights</a><a class="btn" href="/hotels?traveller=%s">Book a hotel</a>' % (
        esc(handle), esc(v["home_airport"]), esc(handle)))
    body += '<div class="cols"><div class="main-col">%s%s</div><div class="side-col">%s</div></div>' % (
        panel("Travel profile", '<dl class="facts">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % r for r in facts)),
        panel("Trips", '<div class="tw"><table class="tbl"><tbody>%s</tbody></table></div>' % tr if tr else '<p class="muted">No trips yet.</p>'), pref)
    return layout(req, "%s %s" % (v["first"], v["last"]), body, "travellers", crumbs=[("Travellers", "/travellers"), ("%s %s" % (v["first"], v["last"]), None)])


@app.post("/travellers/<handle>/preferences")
def traveller_prefs(req, handle):
    v = app.db.q1("SELECT * FROM travellers WHERE handle = ?", (handle,))
    if not v:
        raise not_found()
    if not (is_arranger(req.account) or req.account["traveller_id"] == v["id"]):
        raise HttpError(403, "Not allowed", "Only the traveller or a travel arranger can change these.")
    e = {}
    loyal = {}
    for c in ("CV", "AT", "VL", "TS"):
        n = req.field("loyalty_%s" % c).replace(" ", "")
        if n:
            if not re.match(r"^[A-Za-z]{0,3}\d{5,12}$", n):
                e["loyalty_%s" % c] = "That does not look like a frequent flyer number."
            loyal[c] = n
    ktn = req.field("ktn")
    if ktn and not re.match(r"^[A-Za-z0-9]{8,10}$", ktn):
        e["ktn"] = "A Known Traveler Number has 8 to 10 letters and digits."
    if e:
        return traveller_page(req, handle, e)
    vals = {"seat_pref": req.field("seat") or v["seat_pref"], "meal_pref": req.field("meal") or v["meal_pref"], "loyalty": json.dumps(loyal, sort_keys=True),
            "ktn": ktn or None}
    app.db.update("travellers", {"id": v["id"]}, vals)
    app.db.log(req.account["email"], "traveller.preferences", "travellers", handle, vals)
    req.flash("ok", "Preferences saved for %s %s." % (v["first"], v["last"]))
    return redirect("/travellers/%s" % handle)


# ------------------------------------------------------------------------------------------------ policy, fare rules, reports
@app.get("/policy")
def policy_page(req):
    p = policy()
    cities = ", ".join(p["high_cost_cities"])
    body = head("Fernlow travel policy", "Halcyra checks every booking against these rules. Owner: Operations. Last reviewed Sep 2, 2026.")
    body += panel("Flights", """<table class="tbl"><tbody>
<tr><th>Basic fares</th><td>Not allowed. They cannot be changed or refunded.</td></tr>
<tr><th>Standard and Flex fares</th><td>In policy up to %s for each one-way flight, taxes included.</td></tr>
<tr><th>Premium</th><td>Only on flights of 4 hours or more of flying.</td></tr>
<tr><th>Business</th><td>Only on flights over 6 hours of flying.</td></tr>
<tr><th>Booking ahead</th><td>Book at least %d days before departure when you can. Later bookings are flagged for the approver.</td></tr>
<tr><th>Choosing a flight</th><td>Choose the lowest fare that gets the traveller there on time. Loyalty programs are not a reason.</td></tr></tbody></table>""" % (
        money(p["air_one_way_cap_cents"]), p["air_advance_days"]))
    body += panel("Hotels", """<table class="tbl"><tbody><tr><th>Nightly cap</th><td>%s a night before taxes.</td></tr>
<tr><th>High-cost cities</th><td>%s a night in %s.</td></tr><tr><th>Event hotels</th><td>A hotel recommended by an event's organiser may be booked above the cap, with a reason.</td></tr>
<tr><th>Location</th><td>Prefer hotels within a mile of the client's site or the venue. Choose it in Near when you search.</td></tr></tbody></table>""" % (
        money(p["hotel_cap_cents"]), money(p["hotel_cap_high_cost_cents"]), esc(cities)))
    body += panel("Approvals", "<p>Every trip goes to the traveller's manager on Halcyra. Tickets are issued after approval; until then the seats are held. A change to an approved trip sends it back for approval. Anything out of policy needs a reason, which the approver sees.</p>")
    body += panel("Meals and ground travel", "<p>Meals, taxis, rail and rental cars are claimed on the Fernlow intranet's expense claims, under the expense policy: meals up to %s a day while travelling.</p>" % money(p["meal_daily_cap_cents"]))
    return layout(req, "Travel policy", body, "policy")


@app.get("/fare-rules")
def fare_rules(req):
    rows = "".join("<tr><th>%s<div class='muted'>%s</div></th><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        esc(f["name"]), esc(f["cabin"]), esc(f["changes"]), esc(f["cancellation"]), esc(f["bags"]), esc(f["seats"]), esc(f["boarding"]), esc(f["miles"]))
        for f in app.db.q("SELECT * FROM fare_families ORDER BY sort"))
    als = "".join("<tr><th>%s</th><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        esc(a["name"]), esc(a["about"]), esc(", ".join(fares.FAMILY_NAME[x] for x in a["fares"].split(","))), esc(a["hubs"] or "None"))
        for a in app.db.q("SELECT * FROM airlines ORDER BY name"))
    body = head("Fare rules", "What each fare class includes, on every airline Halcyra sells.")
    body += panel("Fare classes", '<div class="tw"><table class="tbl rules"><thead><tr><th>Fare</th><th>Changes</th><th>Cancelling</th><th>Bags</th><th>Seats</th><th>Boarding</th><th>Miles earned</th></tr></thead><tbody>%s</tbody></table></div>' % rows)
    body += panel("Airlines", '<div class="tw"><table class="tbl"><thead><tr><th>Airline</th><th>About</th><th>Fares sold</th><th>Hubs</th></tr></thead><tbody>%s</tbody></table></div>' % als)
    return layout(req, "Fare rules", body, "policy")


@app.get("/reports")
def reports(req):
    if not is_arranger(req.account) and not req.account["is_approver"]:
        raise HttpError(403, "Not available", "Reports are for travel arrangers and approvers.")
    year = req.int_arg("year", today().year, 2026, 2027)
    months = ["%d-%02d" % (year, m) for m in range(1, 13)]
    fl = {m: 0 for m in months}
    ho = {m: 0 for m in months}
    for r in app.db.q("SELECT substr(t.start_date, 1, 7) AS m, SUM(b.total_cents) AS s FROM flight_bookings b JOIN trips t ON t.ref = b.trip_ref "
                      "WHERE b.status != 'cancelled' AND substr(t.start_date, 1, 4) = ? GROUP BY m", (str(year),)):
        fl[r["m"]] = r["s"]
    for r in app.db.q("SELECT substr(t.start_date, 1, 7) AS m, SUM(b.total_cents) AS s FROM hotel_bookings b JOIN trips t ON t.ref = b.trip_ref "
                      "WHERE b.status != 'cancelled' AND substr(t.start_date, 1, 4) = ? GROUP BY m", (str(year),)):
        ho[r["m"]] = r["s"]
    labels = [dt.date(year, m, 1).strftime("%b") for m in range(1, 13)]
    ch1 = charts.columns(labels, [[fl[m] / 100.0 for m in months], [ho[m] / 100.0 for m in months]], names=["Flights", "Hotels"],
                         fmt=lambda v: "$%s" % "{:,.0f}".format(v), title="Travel spend by month", stacked=True, value_labels=False)
    dep = app.db.q("SELECT v.department AS d, SUM(b.total_cents) AS s FROM flight_bookings b JOIN trips t ON t.ref = b.trip_ref JOIN travellers v ON v.id = t.traveller_id "
                   "WHERE b.status != 'cancelled' AND substr(t.start_date, 1, 4) = ? GROUP BY v.department ORDER BY s DESC", (str(year),))
    ch2 = charts.hbars([r["d"] for r in dep], [r["s"] / 100.0 for r in dep], fmt=lambda v: "$%s" % "{:,.0f}".format(v), title="Air spend by department")
    inp = app.db.val("SELECT COUNT(*) FROM flight_bookings b JOIN trips t ON t.ref = b.trip_ref WHERE b.in_policy = 1 AND substr(t.start_date, 1, 4) = ?", (str(year),), 0)
    outp = app.db.val("SELECT COUNT(*) FROM flight_bookings b JOIN trips t ON t.ref = b.trip_ref WHERE b.in_policy = 0 AND substr(t.start_date, 1, 4) = ?", (str(year),), 0)
    ch3 = charts.donut(["In policy", "Out of policy"], [inp, outp], fmt=lambda v: "%d" % v, title="Flights in policy", center_label="flights", center_value=str(inp + outp))
    top = app.db.q("SELECT destination, COUNT(*) AS n FROM trips WHERE substr(start_date, 1, 4) = ? AND status != 'cancelled' GROUP BY destination ORDER BY n DESC LIMIT 8", (str(year),))
    tt = "".join("<tr><td>%s</td><td class='num'>%d</td></tr>" % (esc(r["destination"]), r["n"]) for r in top)
    body = head("Travel reports", "Fernlow's travel in %d" % year, '<form class="inline" method="get" action="/reports">%s<button class="btn" type="submit">Show</button></form><a class="btn" href="/reports/trips.csv?year=%d">Download trips (CSV)</a>' % (
        select("Year", "year", ["2026", "2027"], str(year)), year))
    body += panel("Spend by month", ch1)
    body += '<div class="cols2">%s%s</div>' % (panel("Air spend by department", ch2), panel("Policy", ch3 + charts.legend_html(["In policy", "Out of policy"])))
    body += panel("Top destinations", '<table class="tbl"><thead><tr><th>City</th><th class="num">Trips</th></tr></thead><tbody>%s</tbody></table>' % tt)
    return layout(req, "Reports", body, "reports")


@app.get("/reports/trips.csv")
def reports_csv(req):
    if not is_arranger(req.account) and not req.account["is_approver"]:
        raise HttpError(403, "Not available", "Reports are for travel arrangers and approvers.")
    year = req.int_arg("year", today().year, 2026, 2027)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Trip", "Name", "Traveller", "Department", "Destination", "Start", "End", "Status", "Flights", "Hotel", "Total"])
    for t in app.db.q("SELECT t.*, v.first, v.last, v.department FROM trips t JOIN travellers v ON v.id = t.traveller_id WHERE substr(t.start_date, 1, 4) = ? ORDER BY t.start_date", (str(year),)):
        f, h, tot = trip_total(t["ref"])
        w.writerow([t["ref"], t["name"], "%s %s" % (t["first"], t["last"]), t["department"], t["destination"], t["start_date"], t["end_date"], t["status"],
                    "%.2f" % (f / 100.0), "%.2f" % (h / 100.0), "%.2f" % (tot / 100.0)])
    return download(buf.getvalue().encode("utf-8"), "text/csv; charset=utf-8", "fernlow-trips-%d.csv" % year)


# ------------------------------------------------------------------------------------------------ the checker's named queries
def _trip_out(t):
    flights = []
    for b in trip_flights(t["ref"]):
        flights.append({"id": b["id"], "pnr": b["pnr"], "direction": b["direction"], "status": b["status"], "fare": b["fare"],
                        "fare_name": fares.FAMILY_NAME[b["fare"]], "total_cents": b["total_cents"], "in_policy": bool(b["in_policy"]),
                        "policy_notes": json.loads(b["policy_notes"] or "[]"), "reason_code": b["reason_code"], "reason_text": b["reason_text"],
                        "loyalty": b["loyalty"], "booked_at": b["booked_at"], "booked_by": b["booked_by"],
                        "segments": [{"flight": s["flight"], "origin": s["origin"], "dest": s["dest"], "dep": s["dep_local"], "arr": s["arr_local"]}
                                     for s in b["segments"]]})
    hotels = [{"id": h["id"], "hotel": h["hotel_name"], "code": h["hotel"], "room": h["room_type"], "check_in": h["check_in"], "check_out": h["check_out"],
               "nights": h["nights"], "rooms": h["rooms"], "rate_cents": h["rate_cents"], "total_cents": h["total_cents"], "status": h["status"],
               "in_policy": bool(h["in_policy"]), "reason_code": h["reason_code"], "confirmation": h["confirmation"], "booked_at": h["booked_at"]}
              for h in trip_hotels(t["ref"])]
    apps = []
    for p in app.db.q("SELECT p.*, v.handle FROM approvals p JOIN travellers v ON v.id = p.approver_id WHERE p.trip_ref = ? ORDER BY p.submitted_at", (t["ref"],)):
        apps.append({"ref": p["ref"], "approver": p["handle"], "note": p["note"], "status": p["status"], "submitted_at": p["submitted_at"],
                     "decided_at": p["decided_at"], "snapshot": json.loads(p["snapshot"] or "{}")})
    tv = traveller(t["traveller_id"])
    return {"ref": t["ref"], "traveller": tv["handle"], "traveller_name": tname(tv), "name": t["name"], "purpose": t["purpose"],
            "destination": t["destination"], "start_date": t["start_date"], "end_date": t["end_date"], "status": t["status"],
            "created_by": t["created_by"], "created_at": t["created_at"], "project": t["project_code"], "total_cents": trip_total(t["ref"])[2],
            "flights": flights, "hotels": hotels, "approvals": apps}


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


def _seed_trips():
    return {r["ref"] for r in app.db.ro_with_seed("SELECT ref FROM seed.trips")}


def _flat_flight(b, trip, tv):
    segs = b["segments"]
    return {"id": b["id"], "trip": trip["ref"], "trip_status": trip["status"], "traveller": tv["handle"], "traveller_name": tname(tv),
            "pnr": b["pnr"], "direction": b["direction"], "status": b["status"], "fare": b["fare"], "fare_name": fares.FAMILY_NAME[b["fare"]],
            "flights": " + ".join(s["flight"] for s in segs), "origin": segs[0]["origin"] if segs else None,
            "dest": segs[-1]["dest"] if segs else None, "date": segs[0]["dep_local"][:10] if segs else None,
            "dep": segs[0]["dep_local"] if segs else None, "arr": segs[-1]["arr_local"] if segs else None, "stops": max(len(segs) - 1, 0),
            "total_cents": b["total_cents"], "in_policy": bool(b["in_policy"]), "reason_code": b["reason_code"], "reason_text": b["reason_text"],
            "loyalty": b["loyalty"], "booked_at": b["booked_at"], "booked_by": b["booked_by"]}


@app.state_query("/flight_bookings")
def sq_flight_bookings(req):
    """One flat row per flight booking (a direction of a trip), so a site_state check can match it with `contains`."""
    where, args = ["1 = 1"], []
    if req.arg("traveller"):
        tv = traveller_by_name(req.arg("traveller"))
        if not tv:
            raise LookupError("no traveller %s" % req.arg("traveller"))
        where.append("t.traveller_id = ?")
        args.append(tv["id"])
    if req.arg("trip"):
        where.append("t.ref = ?")
        args.append(req.arg("trip"))
    if req.arg("status"):
        where.append("b.status = ?")
        args.append(req.arg("status"))
    out, seed_trips = [], _seed_trips()
    for t in app.db.q("SELECT DISTINCT t.* FROM trips t JOIN flight_bookings b ON b.trip_ref = t.ref WHERE %s ORDER BY t.ref" % " AND ".join(where), args):
        tv = traveller(t["traveller_id"])
        for b in trip_flights(t["ref"]):
            if req.arg("status") and b["status"] != req.arg("status"):
                continue
            out.append(dict(_flat_flight(b, t, tv), trip_new=t["ref"] not in seed_trips))
    out = _stamp(out, "flight_bookings", "id")
    if req.arg("new"):
        out = [r for r in out if r["new"] == (req.arg("new") in ("1", "true", "yes"))]
    return out


@app.state_query("/hotel_bookings")
def sq_hotel_bookings(req):
    """One flat row per hotel stay, with the hotel's name and city, for `contains` checks."""
    where, args = ["1 = 1"], []
    if req.arg("traveller"):
        tv = traveller_by_name(req.arg("traveller"))
        if not tv:
            raise LookupError("no traveller %s" % req.arg("traveller"))
        where.append("t.traveller_id = ?")
        args.append(tv["id"])
    for col, sqlcol in (("trip", "t.ref"), ("status", "h.status"), ("hotel", "h.hotel")):
        if req.arg(col):
            where.append("%s = ?" % sqlcol)
            args.append(req.arg(col))
    rows = app.db.q("SELECT h.*, t.traveller_id, t.status AS trip_status, o.name AS hotel_name, o.city AS city FROM hotel_bookings h "
                    "JOIN trips t ON t.ref = h.trip_ref JOIN hotels o ON o.code = h.hotel WHERE %s ORDER BY h.id" % " AND ".join(where), args)
    out, seed_trips = [], _seed_trips()
    for h in rows:
        tv = traveller(h["traveller_id"])
        live = app.db.val("SELECT COUNT(*) FROM flight_bookings WHERE trip_ref = ? AND status != 'cancelled'", (h["trip_ref"],), default=0)
        out.append({"id": h["id"], "trip": h["trip_ref"], "trip_new": h["trip_ref"] not in seed_trips, "trip_status": h["trip_status"],
                    "trip_flights": live, "traveller": tv["handle"], "traveller_name": tname(tv),
                    "hotel": h["hotel_name"], "code": h["hotel"], "city": h["city"], "room": h["room_type"], "check_in": h["check_in"],
                    "check_out": h["check_out"], "nights": h["nights"], "rooms": h["rooms"], "guests": h["guests"], "rate_cents": h["rate_cents"],
                    "total_cents": h["total_cents"], "status": h["status"], "in_policy": bool(h["in_policy"]), "reason_code": h["reason_code"],
                    "confirmation": h["confirmation"], "booked_at": h["booked_at"], "booked_by": h["booked_by"]})
    out = _stamp(out, "hotel_bookings", "id")
    if req.arg("new"):
        out = [r for r in out if r["new"] == (req.arg("new") in ("1", "true", "yes"))]
    return out


@app.state_query("/trips")
def sq_trips(req):
    where, args = ["1 = 1"], []
    if req.arg("traveller"):
        tv = traveller_by_name(req.arg("traveller"))
        if not tv:
            raise LookupError("no traveller %s" % req.arg("traveller"))
        where.append("traveller_id = ?")
        args.append(tv["id"])
    for col in ("ref", "status", "destination"):
        if req.arg(col):
            where.append("%s = ?" % col)
            args.append(req.arg(col))
    if req.arg("since"):
        where.append("(created_at >= ? OR updated_at >= ?)")
        args += [req.arg("since")] * 2
    out = _stamp([_trip_out(t) for t in app.db.q("SELECT * FROM trips WHERE %s ORDER BY start_date, ref" % " AND ".join(where), args)], "trips", "ref")
    if req.arg("new"):
        out = [r for r in out if r["new"] == (req.arg("new") in ("1", "true", "yes"))]
    return out


@app.state_query("/approvals")
def sq_approvals(req):
    where, args = ["1 = 1"], []
    if req.arg("trip"):
        where.append("p.trip_ref = ?")
        args.append(req.arg("trip"))
    if req.arg("approver"):
        tv = traveller_by_name(req.arg("approver"))
        where.append("p.approver_id = ?")
        args.append(tv["id"] if tv else -1)
    if req.arg("status"):
        where.append("p.status = ?")
        args.append(req.arg("status"))
    rows = app.db.q("SELECT p.*, v.handle AS approver FROM approvals p JOIN travellers v ON v.id = p.approver_id WHERE %s ORDER BY p.submitted_at" % " AND ".join(where), args)
    for r in rows:
        r["snapshot"] = json.loads(r["snapshot"] or "{}")
        r.pop("approver_id", None)
        # flat facts of what the approver was sent, for `contains` checks
        r["has_hotel"] = bool(r["snapshot"].get("hotel"))
        r["flight_count"] = len(r["snapshot"].get("flights") or [])
        r["total_cents"] = r["snapshot"].get("total_cents")
    rows = _stamp(rows, "approvals", "ref")
    if req.arg("new"):
        rows = [r for r in rows if r["new"] == (req.arg("new") in ("1", "true", "yes"))]
    return rows


@app.state_query("/search")
def sq_search(req):
    """What the results page offers: every option with every fare, its price and its policy verdict."""
    d = parse_date(req.arg("date"))
    if not d or req.arg("from") not in airports() or req.arg("to") not in airports():
        raise ValueError("give from, to and date")
    out = []
    for o in net().priced(req.arg("from"), req.arg("to"), d):
        out.append({"key": o["key"], "flights": [s["flight"] for s in o["segments"]], "stops": o["stops"],
                    "dep": o["segments"][0]["dep"].isoformat(timespec="minutes"), "arr": o["segments"][-1]["arr"].isoformat(timespec="minutes"),
                    "elapsed_min": o["elapsed"],
                    "fares": [{"fare": f["family"], "name": f["name"], "total_cents": f["total"], "in_policy": f["in_policy"], "reasons": f["reasons"]}
                              for f in o["fares"]]})
    return out


@app.state_query("/hotel_search")
def sq_hotels(req):
    city = app.db.q1("SELECT * FROM cities WHERE name = ?", (req.arg("city"),))
    ci, co = parse_date(req.arg("check_in")), parse_date(req.arg("check_out"))
    if not city or not ci or not co or co <= ci:
        raise ValueError("give city, check_in and check_out")
    near = app.db.q1("SELECT * FROM landmarks WHERE id = ? OR name = ?", (req.arg("near") or -1, req.arg("near"))) or \
        app.db.q1("SELECT * FROM landmarks WHERE city = ? AND kind = 'Area'", (city["name"],))
    return [{"code": x["hotel"]["code"], "name": x["hotel"]["name"], "avg_rate_cents": x["price"]["avg"], "total_cents": x["price"]["total"],
             "distance_mi": x["dist"], "in_policy": x["in_policy"], "tag": x["hotel"]["tag"]} for x in priced_hotels(city, ci, co, 1, near)]


@app.state_query("/traveller/<handle>")
def sq_traveller(req, handle):
    tv = traveller_by_name(handle)
    if not tv:
        raise LookupError("no traveller %s" % handle)
    mgr = traveller(tv["manager_id"])
    return dict(tv, manager=mgr["handle"] if mgr else None, loyalty=json.loads(tv["loyalty"] or "{}"))


def setup(a):
    after_reset(a)


def main(argv=None):
    return run_site(app, os.path.join(HERE, "schema.sql"), os.path.join(HERE, "..", "..", "..", "data", "sites", "travel"), argv, setup=setup)


if __name__ == "__main__":
    sys.exit(main())
