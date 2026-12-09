# Tarnwick Supply account pages: sign-in, notices, company, addresses, users, settings, password, support
"""The account side of the portal.

Plain words: signing in and out, the supplier's notices (recalls, price changes, holiday schedules), the company's
account details, delivery addresses, logins, notification settings, password, and support tickets.
"""
import re

from sitekit.app import redirect, not_found
from sitekit.html import esc, money, fdate, fdatetime, field, textarea, select, radios, checkbox, plural
import pricing
from core import (app, page, badge, customer, can_approve, user_name, today, now_iso, next_ticket_no, jload, addr_text, open_balance,
                  unbilled, img_url, setting)

STATES = ["OR", "WA", "CA", "ID", "NV", "MT"]
ZIP_RX = re.compile(r"^\d{5}(-\d{4})?$")
PHONE_RX = re.compile(r"^\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}$")


# section: sign in
def _signin_page(req, email="", error=None, status=200):
    nxt = req.arg("next") or req.field("next") or "/"
    body = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sign in | Tarnwick Supply</title><link rel="icon" href="/static/favicon.svg"><link rel="stylesheet" href="/static/site.css"></head>
<body class="signin-page"><div class="signin-card"><img src="/static/logo.svg" alt="Tarnwick Supply"><h1 style="font-size:22px">Sign in to your business account</h1>
%s<form method="post" action="/signin"><input type="hidden" name="next" value="%s">%s%s%s<button class="btn primary" style="width:100%%" type="submit">Sign in</button></form>
<p class="muted" style="font-size:13px;margin-top:14px">Trouble signing in? Call customer care at (800) 555-0123. <a href="/signin/help">Forgot your password?</a></p></div></body></html>""" % (
        ('<div class="flash error">%s</div>' % esc(error)) if error else "", esc(nxt), field("Email", "email", email, type_="email", required=True, autocomplete="username"),
        field("Password", "password", "", type_="password", required=True, autocomplete="current-password"), checkbox("Keep me signed in on this computer", "remember", True))
    from sitekit.app import Response
    return Response(body, status)


@app.get("/signin")
def signin(req):
    if req.account:
        return redirect("/")
    return _signin_page(req)


@app.post("/signin")
def signin_post(req):
    db = req.db
    email = req.field("email").lower()
    pw = req.field("password")
    u = db.q1("SELECT * FROM users WHERE LOWER(email) = ? AND active = 1", (email,))
    if not email or not pw:
        return _signin_page(req, email, "Enter your email and password.", 400)
    if not u or u["password"] != pw:
        db.log(email, "session.failed_signin")
        return _signin_page(req, email, "That email and password do not match an account.", 400)
    app.sign_in(req, u)
    db.ex("UPDATE users SET last_signin = ? WHERE id = ?", (now_iso(db), u["id"]))
    nxt = req.field("next") or "/"
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")


@app.get("/signin/help")
def signin_help(req):
    from sitekit.app import Response
    return Response("""<!doctype html><html><head><meta charset="utf-8"><title>Password help | Tarnwick Supply</title><link rel="stylesheet" href="/static/site.css"></head>
<body class="signin-page"><div class="signin-card"><img src="/static/logo.svg" alt="Tarnwick Supply"><h1 style="font-size:20px">Password help</h1>
<p>Your company's portal administrator can reset your password from Account settings, Users. Or call customer care at (800) 555-0123, Monday to Friday, 6 AM to 6 PM Pacific.</p><p><a class="btn" href="/signin">Back to sign in</a></p></div></body></html>""")


@app.get("/signout")
def signout(req):
    app.sign_out(req)
    return redirect("/signin")


# section: notices
@app.get("/notices")
def notices(req):
    db = req.db
    kind = req.arg("kind")
    rows = db.q("SELECT n.*, (SELECT read_at FROM notice_reads r WHERE r.notice_id = n.id AND r.user_id = ?) AS read_at FROM notices n"
                + (" WHERE kind = ?" if kind else "") + " ORDER BY pinned DESC, posted DESC", (req.account["id"], kind) if kind else (req.account["id"],))
    kinds = [r["kind"] for r in db.q("SELECT DISTINCT kind FROM notices ORDER BY kind")]
    items = "".join('<div class="item%s"><div class="kind">%s%s</div><h3 style="margin:4px 0"><a href="/notices/%d">%s</a></h3><p style="margin:0">%s</p><div class="muted" style="font-size:13px">Posted %s%s</div></div>'
                    % ("" if n["read_at"] else " unread", esc(n["kind"]), " | Pinned" if n["pinned"] else "", n["id"], esc(n["title"]), esc(n["summary"]),
                       esc(fdate(n["posted"])), "" if n["read_at"] else " | Unread") for n in rows)
    body = """<h1>Notices</h1><form class="filterbar" method="get" action="/notices">%s<div class="field"><button class="btn dark" type="submit">Show</button></div></form><div class="notice-list">%s</div>""" % (
        select("Type", "kind", kinds, kind, blank="All notices"), items)
    return page(req, "Notices", body, crumbs=[("Notices",)])


@app.get("/notices/<int:nid>")
def notice(req, nid):
    db = req.db
    try:
        n = db.q1("SELECT * FROM notices WHERE id = ?", (int(nid),))
    except ValueError:
        n = None
    if not n:
        raise not_found()
    if not db.q1("SELECT 1 AS x FROM notice_reads WHERE notice_id = ? AND user_id = ?", (n["id"], req.account["id"])):
        db.insert("notice_reads", {"notice_id": n["id"], "user_id": req.account["id"], "read_at": now_iso(db)})
        db.log(req.account["email"], "notice.read", "notice_reads", n["id"])
    skus = jload(n["skus"], []) or []
    prods = db.q("SELECT sku, name, status FROM products WHERE sku IN (%s) ORDER BY name" % ",".join("?" * len(skus)), skus) if skus else []
    plist = "".join('<tr><td><img src="%s" alt="" width="44" height="44"></td><td><a href="/product/%s">%s</a></td><td>%s</td><td>%s</td></tr>' % (
        img_url(p["sku"]), esc(p["sku"]), esc(p["sku"]), esc(p["name"]), badge(p["status"])) for p in prods)
    body = """<div class="card" style="max-width:860px"><div class="kind">%s</div><h1>%s</h1><div class="muted">Posted %s</div><p style="font-size:16px">%s</p><p>%s</p>%s</div>""" % (
        esc(n["kind"]), esc(n["title"]), esc(fdate(n["posted"])), esc(n["summary"]), esc(n["body"]),
        ('<h2>Products in this notice</h2><table class="data"><tbody>%s</tbody></table>' % plist) if prods else "")
    return page(req, n["title"], body, crumbs=[("Notices", "/notices"), (n["title"],)])


# section: account
@app.get("/account")
def account(req):
    db = req.db
    c = customer(db)
    bal = open_balance(db)
    avail = (c["credit_limit_cents"] or 0) - bal - unbilled(db)
    edit = can_approve(req)
    form = ""
    if edit:
        form = """<div class="card"><h2>Company contact details</h2><form method="post" action="/account">%s%s<button class="btn primary" type="submit">Save contact details</button></form></div>""" % (
            field("Main phone", "phone", c["phone"], type_="tel", required=True), field("Accounts payable email", "email", c["email"], type_="email", required=True,
                                                                                         hint="Invoices and statements are emailed here."))
    body = """<h1>Account settings</h1><div class="chips"><a class="chip" href="/account">Company</a><a class="chip" href="/account/addresses">Addresses</a><a class="chip" href="/account/users">Users</a><a class="chip" href="/account/settings">Notifications and preferences</a><a class="chip" href="/account/password">Password</a></div>
<div class="grid2"><div class="card"><h2>%s</h2><table class="kv"><tr><th>Account number</th><td>%s</td></tr><tr><th>Legal name</th><td>%s</td></tr><tr><th>Tax ID</th><td>%s</td></tr>
<tr><th>Customer since</th><td>%s</td></tr><tr><th>Pricing tier</th><td>%s</td></tr><tr><th>Payment terms</th><td>%s</td></tr><tr><th>Credit limit</th><td>%s</td></tr>
<tr><th>Open balance</th><td>%s</td></tr><tr><th>Available credit</th><td>%s</td></tr><tr><th>Order approval limit</th><td>%s per order</td></tr><tr><th>PO number required</th><td>%s</td></tr>
<tr><th>Main phone</th><td>%s</td></tr><tr><th>Accounts payable email</th><td>%s</td></tr><tr><th>Sales tax</th><td>Oregon addresses exempt; Washington 8.7%%</td></tr></table></div>
<div><div class="card"><h2>Your account manager</h2><p><strong>%s</strong><br>%s<br>%s</p></div>%s
<div class="card"><h2>Signed in as</h2><p><strong>%s</strong>, %s<br>%s<br>Role: %s</p><a class="btn small" href="/signout">Sign out</a></div></div></div>""" % (
        esc(c["name"]), esc(c["account_no"]), esc(c["legal_name"]), esc(c["tax_id"]), esc(fdate(c["since"])), esc(c["tier"]), esc(c["terms"]),
        money(c["credit_limit_cents"]), money(bal), money(max(0, avail)), money(c["approval_limit_cents"]), "Yes" if c["require_po"] else "No",
        esc(c["phone"]), esc(c["email"]), esc(c["rep_name"]), esc(c["rep_email"]), esc(c["rep_phone"]), form,
        esc(req.account["name"]), esc(req.account["title"] or ""), esc(req.account["email"]), esc(req.account["role"]))
    return page(req, "Account settings", body, active="account", crumbs=[("Account settings",)])


@app.post("/account")
def account_post(req):
    db = req.db
    if not can_approve(req):
        req.flash("error", "Only administrators can change company details.")
        return redirect("/account")
    phone, email = req.field("phone"), req.field("email")
    if not PHONE_RX.match(phone):
        req.flash("error", "Enter the phone number as (503) 555-0142.")
    elif "@" not in email or "." not in email.split("@")[-1]:
        req.flash("error", "Enter a valid email address.")
    else:
        old = customer(db)
        db.ex("UPDATE customer SET phone = ?, email = ? WHERE id = 1", (phone, email))
        db.log(req.account["email"], "account.updated", "customer", 1, {"phone": [old["phone"], phone], "email": [old["email"], email]})
        req.flash("ok", "Saved the company contact details.")
    return redirect("/account")


# section: addresses
@app.get("/account/addresses")
def addresses(req):
    db = req.db
    rows = db.q("SELECT * FROM addresses ORDER BY active DESC, is_default_bill DESC, is_default_ship DESC, label")
    cards = []
    for a in rows:
        tags = []
        if a["is_default_ship"]:
            tags.append('<span class="st st-active">Default shipping</span>')
        if a["is_default_bill"]:
            tags.append('<span class="st st-shipped">Billing</span>')
        if not a["active"]:
            tags.append('<span class="st st-inactive">Removed</span>')
        acts = ""
        if a["active"]:
            acts = '<div class="actions"><a class="btn small" href="/account/addresses/%d/edit">Edit</a>' % a["id"]
            if not a["is_default_ship"] and "Ship" in a["kind"]:
                acts += '<form class="inline-form" method="post" action="/account/addresses/%d/default"><button class="btn small" type="submit">Make default for shipping</button></form>' % a["id"]
            if not a["is_default_ship"] and not a["is_default_bill"]:
                acts += '<form class="inline-form" method="post" action="/account/addresses/%d/remove"><button class="btn small danger" type="submit">Remove</button></form>' % a["id"]
            acts += "</div>"
        cards.append('<div class="card"><h3>%s %s</h3><div class="addr">%s</div><p class="muted" style="font-size:13px">%s | %s<br>%s</p>%s</div>' % (
            esc(a["label"]), "".join(tags), esc(addr_text(a)), esc(a["kind"]), esc(a["phone"] or ""), esc(a["instructions"] or ""), acts))
    body = """<div class="doc-head"><h1>Addresses</h1><div class="actions" style="margin:0"><a class="btn primary" href="/account/addresses/new">Add an address</a></div></div><div class="grid3">%s</div>""" % "".join(cards)
    return page(req, "Addresses", body, active="account", crumbs=[("Account settings", "/account"), ("Addresses",)])


def _addr_form(req, a, v, errs, action, title):
    v = v or {}

    def g(k):
        return v.get(k, a.get(k) if a else "") or ""
    body = """<h1>%s</h1><div class="card" style="max-width:760px"><form method="post" action="%s">%s<div class="form-row">%s%s</div>%s%s<div class="form-row3">%s%s%s</div>%s%s%s
<div class="actions"><button class="btn primary" type="submit">Save address</button><a class="btn" href="/account/addresses">Cancel</a></div></form></div>""" % (
        esc(title), esc(action), field("Address name", "label", g("label"), required=True, error=errs.get("label"), hint="Shown in the Ship to list, for example Job site: Pinegate Labs"),
        field("Company", "company", g("company"), required=True, error=errs.get("company")), field("Attention", "attention", g("attention"), error=errs.get("attention")),
        field("Street address", "line1", g("line1"), required=True, error=errs.get("line1")), field("Suite, floor or dock (optional)", "line2", g("line2")),
        field("City", "city", g("city"), required=True, error=errs.get("city")), select("State", "state", STATES, g("state") or "OR", required=True, error=errs.get("state")),
        field("ZIP code", "zip", g("zip"), required=True, error=errs.get("zip")), field("Phone", "phone", g("phone"), type_="tel", error=errs.get("phone")),
        textarea("Delivery instructions", "instructions", g("instructions"), rows=2), checkbox("Use as the default shipping address", "default_ship", bool(g("is_default_ship"))))
    return page(req, title, body, active="account", crumbs=[("Account settings", "/account"), ("Addresses", "/account/addresses"), (title,)])


def _addr_validate(req):
    v = {k: req.field(k) for k in ("label", "company", "attention", "line1", "line2", "city", "state", "zip", "phone", "instructions")}
    v["is_default_ship"] = 1 if req.field("default_ship") else 0
    errs = {}
    for k, msg in (("label", "Give the address a name."), ("company", "Enter the company or site name."), ("line1", "Enter the street address."), ("city", "Enter the city.")):
        if not v[k]:
            errs[k] = msg
    if v["state"] not in STATES:
        errs["state"] = "We deliver to OR, WA, CA, ID, NV and MT."
    if not ZIP_RX.match(v["zip"]):
        errs["zip"] = "Enter a 5-digit ZIP code, for example 97209."
    if v["phone"] and not PHONE_RX.match(v["phone"]):
        errs["phone"] = "Enter the phone number as (503) 555-0142."
    return v, errs


@app.get("/account/addresses/new")
def address_new(req):
    return _addr_form(req, None, {}, {}, "/account/addresses/new", "Add an address")


@app.post("/account/addresses/new")
def address_new_post(req):
    db = req.db
    v, errs = _addr_validate(req)
    if not errs and db.q1("SELECT id FROM addresses WHERE LOWER(label) = LOWER(?) AND active = 1", (v["label"],)):
        errs["label"] = "Another address already has this name."
    if errs:
        return _addr_form(req, None, v, errs, "/account/addresses/new", "Add an address")
    with db.transaction():
        if v["is_default_ship"]:
            db.ex("UPDATE addresses SET is_default_ship = 0")
        aid = db.insert("addresses", {"label": v["label"], "kind": "Ship", "attention": v["attention"] or None, "company": v["company"], "line1": v["line1"],
                                      "line2": v["line2"] or None, "city": v["city"], "state": v["state"], "zip": v["zip"], "phone": v["phone"] or None,
                                      "instructions": v["instructions"] or None, "is_default_ship": v["is_default_ship"], "is_default_bill": 0, "active": 1})
    db.log(req.account["email"], "address.added", "addresses", aid, {"label": v["label"], "city": v["city"], "state": v["state"]})
    req.flash("ok", "Added the address “%s”." % v["label"])
    return redirect("/account/addresses")


def _addr(req, aid):
    try:
        a = req.db.q1("SELECT * FROM addresses WHERE id = ?", (int(aid),))
    except ValueError:
        a = None
    if not a:
        raise not_found()
    return a


@app.get("/account/addresses/<int:aid>/edit")
def address_edit(req, aid):
    a = _addr(req, aid)
    return _addr_form(req, a, {}, {}, "/account/addresses/%d/edit" % a["id"], "Edit address")


@app.post("/account/addresses/<int:aid>/edit")
def address_edit_post(req, aid):
    db = req.db
    a = _addr(req, aid)
    v, errs = _addr_validate(req)
    if errs:
        return _addr_form(req, a, v, errs, "/account/addresses/%d/edit" % a["id"], "Edit address")
    with db.transaction():
        if v["is_default_ship"]:
            db.ex("UPDATE addresses SET is_default_ship = 0")
        db.update("addresses", {"id": a["id"]}, {k: (v[k] or None) if k in ("attention", "line2", "phone", "instructions") else v[k]
                                               for k in ("label", "company", "attention", "line1", "line2", "city", "state", "zip", "phone", "instructions")})
        if v["is_default_ship"]:
            db.ex("UPDATE addresses SET is_default_ship = 1 WHERE id = ?", (a["id"],))
    db.log(req.account["email"], "address.updated", "addresses", a["id"], {"label": v["label"]})
    req.flash("ok", "Saved the address “%s”." % v["label"])
    return redirect("/account/addresses")


@app.post("/account/addresses/<int:aid>/default")
def address_default(req, aid):
    db = req.db
    a = _addr(req, aid)
    with db.transaction():
        db.ex("UPDATE addresses SET is_default_ship = 0")
        db.ex("UPDATE addresses SET is_default_ship = 1 WHERE id = ?", (a["id"],))
    db.log(req.account["email"], "address.default_ship", "addresses", a["id"], {"label": a["label"]})
    req.flash("ok", "“%s” is now the default shipping address." % a["label"])
    return redirect("/account/addresses")


@app.post("/account/addresses/<int:aid>/remove")
def address_remove(req, aid):
    db = req.db
    a = _addr(req, aid)
    if a["is_default_ship"] or a["is_default_bill"]:
        req.flash("error", "Choose another default address before removing this one.")
    else:
        db.ex("UPDATE addresses SET active = 0 WHERE id = ?", (a["id"],))
        db.log(req.account["email"], "address.removed", "addresses", a["id"], {"label": a["label"]})
        req.flash("ok", "Removed the address “%s”." % a["label"])
    return redirect("/account/addresses")


# section: users, settings, password
@app.get("/account/users")
def users(req):
    db = req.db
    rows = db.q("SELECT * FROM users ORDER BY active DESC, name")
    trs = "".join('<tr><td><strong>%s</strong><div class="muted" style="font-size:13px">%s</div></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
        esc(u["name"]), esc(u["title"] or ""), esc(u["email"]), esc(u["role"]), esc(u["phone"] or ""), esc(fdatetime(u["last_signin"]) or "Never"),
        badge("Active" if u["active"] else "Inactive")) for u in rows)
    form = ""
    if req.account["role"] == "Administrator":
        form = """<div class="card" style="max-width:640px"><h2>Invite a user</h2><form method="post" action="/account/users">%s%s%s<button class="btn primary" type="submit">Send invitation</button></form></div>""" % (
            field("Full name", "name", "", required=True), field("Email", "email", "", type_="email", required=True),
            select("Role", "role", ["Buyer", "Approver", "Viewer", "Administrator"], "Buyer", hint="Buyers order up to the approval limit; approvers release larger orders and pay invoices."))
    body = """<h1>Users</h1><div class="tablewrap"><table class="data"><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Phone</th><th>Last sign-in</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div><div style="margin-top:16px">%s</div>""" % (trs, form)
    return page(req, "Users", body, active="account", crumbs=[("Account settings", "/account"), ("Users",)])


@app.post("/account/users")
def users_post(req):
    db = req.db
    if req.account["role"] != "Administrator":
        req.flash("error", "Only administrators can invite users.")
        return redirect("/account/users")
    name, email, role = req.field("name"), req.field("email").lower(), req.field("role")
    if not name or "@" not in email:
        req.flash("error", "Enter a name and a valid email address.")
    elif not email.endswith("@fernlow.test"):
        req.flash("error", "Users must have a fernlow.test email address.")
    elif db.q1("SELECT id FROM users WHERE LOWER(email) = ?", (email,)):
        req.flash("error", "%s already has a login." % email)
    elif role not in ("Buyer", "Approver", "Viewer", "Administrator"):
        req.flash("error", "Choose a role.")
    else:
        uid = db.insert("users", {"email": email, "password": "invited", "name": name, "title": None, "role": role, "phone": None, "active": 1, "last_signin": None})
        db.log(req.account["email"], "user.invited", "users", uid, {"email": email, "role": role})
        req.flash("ok", "Invitation sent to %s." % email)
    return redirect("/account/users")


SETTING_LABELS = [("email_order_confirmation", "Email me an order confirmation"), ("email_shipping", "Email me when an order ships"),
                  ("email_invoice", "Email me each invoice"), ("email_promotions", "Send me product news and promotions")]


@app.get("/account/settings")
def settings(req):
    db = req.db
    uid = req.account["id"]
    boxes = "".join(checkbox(lbl, k, setting(db, uid, k, "0") == "1") for k, lbl in SETTING_LABELS)
    body = """<h1>Notifications and preferences</h1><div class="card" style="max-width:680px"><form method="post" action="/account/settings"><h2>Email notifications</h2>%s<h2>Ordering</h2>%s%s
<button class="btn primary" type="submit">Save settings</button></form></div>""" % (
        boxes, select("Default shipping method", "default_ship_method", pricing.SHIP_METHOD_NAMES, setting(db, uid, "default_ship_method", "Ground")),
        select("Products per page", "items_per_page", ["12", "24", "48", "96"], setting(db, uid, "items_per_page", "24")))
    return page(req, "Notifications and preferences", body, active="account", crumbs=[("Account settings", "/account"), ("Notifications and preferences",)])


@app.post("/account/settings")
def settings_post(req):
    db = req.db
    uid = req.account["id"]
    new = {k: ("1" if req.field(k) else "0") for k, _ in SETTING_LABELS}
    m = req.field("default_ship_method")
    new["default_ship_method"] = m if m in pricing.SHIP_METHOD_NAMES else "Ground"
    ipp = req.field("items_per_page")
    new["items_per_page"] = ipp if ipp in ("12", "24", "48", "96") else "24"
    changed = {}
    for k, v in new.items():
        old = setting(db, uid, k)
        if old != v:
            changed[k] = [old, v]
        db.ex("INSERT OR REPLACE INTO settings (user_id, key, value) VALUES (?, ?, ?)", (uid, k, v))
    db.log(req.account["email"], "settings.saved", "settings", uid, changed)
    req.flash("ok", "Saved your settings.")
    return redirect("/account/settings")


@app.get("/account/password")
def password(req, errs=None):
    errs = errs or {}
    body = """<h1>Change password</h1><div class="card" style="max-width:520px"><form method="post" action="/account/password">%s%s%s<button class="btn primary" type="submit">Change password</button></form></div>""" % (
        field("Current password", "current", "", type_="password", required=True, error=errs.get("current")),
        field("New password", "new", "", type_="password", required=True, error=errs.get("new"), hint="At least 10 characters, with a letter and a number."),
        field("Confirm new password", "confirm", "", type_="password", required=True, error=errs.get("confirm")))
    return page(req, "Change password", body, active="account", crumbs=[("Account settings", "/account"), ("Password",)])


@app.post("/account/password")
def password_post(req):
    db = req.db
    cur, new, conf = req.field("current"), req.field("new"), req.field("confirm")
    errs = {}
    if cur != req.account["password"]:
        errs["current"] = "That is not your current password."
    if len(new) < 10 or not re.search(r"[A-Za-z]", new) or not re.search(r"\d", new):
        errs["new"] = "Use at least 10 characters, with a letter and a number."
    elif new == cur:
        errs["new"] = "Choose a password you have not used here."
    if new != conf:
        errs["confirm"] = "The two new passwords do not match."
    if errs:
        return password(req, errs)
    db.ex("UPDATE users SET password = ? WHERE id = ?", (new, req.account["id"]))
    db.log(req.account["email"], "user.password_changed", "users", req.account["id"])
    req.flash("ok", "Your password is changed.")
    return redirect("/account")


# section: support
TOPICS = ["Order status", "Delivery", "Invoice", "Return", "Product", "Account", "Other"]


@app.get("/support")
def support(req):
    db = req.db
    rows = db.q("SELECT * FROM tickets ORDER BY created DESC")
    trs = "".join('<tr><td><a href="/support/%s">%s</a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
        esc(t["ticket_no"]), esc(t["ticket_no"]), esc(fdate(t["created"])), esc(t["topic"]), esc(t["subject"]), badge(t["status"])) for t in rows)
    faq = [("How do I change a delivery address on an order?", "If the order is still Processing, cancel it and place it again, or call us and we will change it before it ships."),
           ("When is ground shipping free?", "On orders with $750 or more in goods before tax. LTL freight and express services are charged."),
           ("How do I return an item?", "Open the order, choose Request a return, and pick the items and the reason. We email a prepaid label."),
           ("Why is my order waiting for approval?", "Orders over your company's approval limit are released by an approver from the order page.")]
    body = """<div class="doc-head"><h1>Help and support</h1><div class="actions" style="margin:0"><a class="btn primary" href="/support/new">Contact support</a></div></div>
<div class="cols-r"><div><div class="card"><h2>Your requests</h2><div class="tablewrap"><table class="data"><thead><tr><th>Request</th><th>Opened</th><th>Topic</th><th>Subject</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div></div>
<div class="card"><h2>Common questions</h2>%s</div></div><div class="card"><h2>Customer care</h2><p>(800) 555-0123<br>Monday to Friday, 6 AM to 6 PM Pacific<br>care@tarnwicksupply.com</p></div></div>""" % (
        trs, "".join("<h3>%s</h3><p>%s</p>" % (esc(q), esc(a)) for q, a in faq))
    return page(req, "Help and support", body, crumbs=[("Help and support",)])


def _ticket_form(req, v, errs):
    body = """<h1>Contact support</h1><div class="card" style="max-width:760px"><form method="post" action="/support/new">%s%s%s%s%s<div class="actions"><button class="btn primary" type="submit">Send request</button><a class="btn" href="/support">Cancel</a></div></form></div>""" % (
        select("Topic", "topic", TOPICS, v.get("topic", ""), required=True, blank="Choose a topic", error=errs.get("topic")),
        field("Subject", "subject", v.get("subject", ""), required=True, error=errs.get("subject")),
        field("Order number (if any)", "order_no", v.get("order_no", ""), placeholder="SO-108083", error=errs.get("order_no")),
        textarea("Message", "message", v.get("message", ""), required=True, rows=6, error=errs.get("message")),
        radios("Preferred contact", "contact", [("Email", "Email"), ("Phone", "Phone")], v.get("contact", "Email")))
    return page(req, "Contact support", body, crumbs=[("Help and support", "/support"), ("Contact support",)])


@app.get("/support/new")
def ticket_new(req):
    return _ticket_form(req, {"order_no": req.arg("order")}, {})


@app.post("/support/new")
def ticket_new_post(req):
    db = req.db
    v = {k: req.field(k) for k in ("topic", "subject", "order_no", "message", "contact")}
    errs = {}
    if v["topic"] not in TOPICS:
        errs["topic"] = "Choose a topic."
    if not v["subject"]:
        errs["subject"] = "Enter a subject."
    if len(v["message"]) < 10:
        errs["message"] = "Tell us a little more (at least 10 characters)."
    if v["order_no"]:
        v["order_no"] = v["order_no"].upper()
        if not db.q1("SELECT order_no FROM orders WHERE order_no = ?", (v["order_no"],)):
            errs["order_no"] = "No order %s on this account." % v["order_no"]
    if errs:
        return _ticket_form(req, v, errs)
    tno = next_ticket_no(db)
    db.insert("tickets", {"ticket_no": tno, "user_id": req.account["id"], "created": now_iso(db), "topic": v["topic"], "subject": v["subject"][:140],
                          "order_no": v["order_no"] or None, "message": v["message"], "preferred_contact": v["contact"] or "Email", "status": "Open"})
    db.insert("ticket_messages", {"ticket_no": tno, "author": req.account["name"], "sent_at": now_iso(db), "body": v["message"]})
    db.log(req.account["email"], "ticket.opened", "tickets", tno, {"topic": v["topic"], "subject": v["subject"], "order": v["order_no"] or None})
    req.flash("ok", "Request %s is sent. Customer care answers within one business day." % tno)
    return redirect("/support/%s" % tno)


@app.get("/support/<tno>")
def ticket(req, tno):
    db = req.db
    t = db.q1("SELECT * FROM tickets WHERE ticket_no = ?", (tno.upper(),))
    if not t:
        raise not_found()
    msgs = db.q("SELECT * FROM ticket_messages WHERE ticket_no = ? ORDER BY sent_at, id", (t["ticket_no"],))
    if not msgs:
        msgs = [{"author": user_name(db, t["user_id"]), "sent_at": t["created"], "body": t["message"]}]
    lis = "".join('<li><strong>%s</strong><div class="when">%s</div><p>%s</p></li>' % (esc(m["author"]), esc(fdatetime(m["sent_at"])), esc(m["body"])) for m in msgs)
    reply = ""
    if t["status"] != "Resolved":
        reply = '<div class="card"><h2>Add a reply</h2><form method="post" action="/support/%s/reply">%s<button class="btn primary" type="submit">Send reply</button></form></div>' % (
            esc(t["ticket_no"]), textarea("Reply", "body", "", rows=4, required=True))
    body = """<div class="doc-head"><div><h1>%s</h1><div class="sub">Request %s | %s | Opened %s%s</div></div><div>%s</div></div><div class="card"><ul class="timeline">%s</ul></div>%s""" % (
        esc(t["subject"]), esc(t["ticket_no"]), esc(t["topic"]), esc(fdate(t["created"])),
        (' | Order <a href="/orders/%s">%s</a>' % (esc(t["order_no"]), esc(t["order_no"]))) if t["order_no"] else "", badge(t["status"]), lis, reply)
    return page(req, t["ticket_no"], body, crumbs=[("Help and support", "/support"), (t["ticket_no"],)])


@app.post("/support/<tno>/reply")
def ticket_reply(req, tno):
    db = req.db
    t = db.q1("SELECT * FROM tickets WHERE ticket_no = ?", (tno.upper(),))
    if not t:
        raise not_found()
    body = req.field("body")
    if len(body) < 2:
        req.flash("error", "Write a reply first.")
    else:
        db.insert("ticket_messages", {"ticket_no": t["ticket_no"], "author": req.account["name"], "sent_at": now_iso(db), "body": body})
        db.log(req.account["email"], "ticket.replied", "ticket_messages", t["ticket_no"])
        req.flash("ok", "Reply sent.")
    return redirect("/support/%s" % t["ticket_no"])
