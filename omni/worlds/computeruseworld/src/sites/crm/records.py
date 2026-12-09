# Quoralis CRM accounts and contacts: lists with filters and CSV export, record pages, create and edit forms
"""Accounts (companies) and contacts (people).

Plain words: the account list and the contact list, each with search, filters, sorting, pages and a CSV download;
each record's page with its details, people, deals, logged activity and tasks; and the forms that add or change them,
which check what is typed and say what is wrong next to the field.
"""
import re

from sitekit.app import redirect, not_found, download
from sitekit.html import esc, fdate, fdatetime, field, textarea, select, checkbox, pager, paginate, sort_link, csv_bytes, plural
import sales
from sitekit import mail
from core import (app, page, usd, stage_badge, users, sellers, user, avatar, who, can_edit, timeline, today, now_iso, actor, jload,
                  ACCOUNT_TYPES, SOURCES, OPEN_STAGES)

EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE_RX = re.compile(r"^\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}$")
STATES = ("OR", "WA", "CA", "ID")
INDUSTRIES = ("Construction", "Education", "Finance", "Fitness", "Healthcare", "Hospitality", "Legal", "Logistics", "Media", "Nonprofit",
              "Professional services", "Real estate", "Retail", "Technology")


# section: accounts
def _acc_filter(req):
    where, args = [], []
    q = req.arg("q")
    if q:
        t = "%" + q.lower() + "%"
        where.append("(LOWER(a.name) LIKE ? OR LOWER(a.city) LIKE ? OR LOWER(a.website) LIKE ?)")
        args += [t, t, t]
    for col, key in (("a.type", "type"), ("a.industry", "industry"), ("a.territory", "territory"), ("a.city", "city")):
        v = req.arg(key)
        if v:
            where.append("%s = ?" % col)
            args.append(v)
    if req.arg("owner"):
        where.append("a.owner_id = ?")
        args.append(req.arg("owner"))
    if req.arg("tag"):
        where.append("a.tags LIKE ?")
        args.append('%"' + req.arg("tag") + '"%')
    sort = req.arg("sort") or "name:asc"
    key, _, dr = sort.partition(":")
    col = {"name": "a.name COLLATE NOCASE", "city": "a.city", "type": "a.type", "employees": "a.employees", "open": "open_value", "updated": "a.updated",
           "last": "last_activity"}.get(key, "a.name COLLATE NOCASE")
    return (" WHERE " + " AND ".join(where)) if where else "", args, "%s %s, a.id" % (col, "DESC" if dr == "desc" else "ASC"), sort


ACC_SELECT = ("SELECT a.*, (SELECT SUM(amount) FROM deals d WHERE d.account_id = a.id AND d.stage IN ('Qualified','Discovery','Proposal','Negotiation')) AS open_value, "
              "(SELECT MAX(at) FROM activities x WHERE x.account_id = a.id AND x.at <= ?) AS last_activity FROM accounts a")


@app.get("/accounts")
def accounts(req):
    db = req.db
    wsql, args, order, sort = _acc_filter(req)
    total = db.val("SELECT COUNT(*) FROM accounts a" + wsql, args, 0)
    per = 25
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    rows = db.q(ACC_SELECT + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?", [now_iso(db)] + args + [per, off])
    trs = "".join('<tr><td><a href="/accounts/%d"><strong>%s</strong></a><div class="muted" style="font-size:12.5px">%s</div></td><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td>'
                  '<td>%s %s</td><td class="num">%s</td><td>%s</td></tr>' % (
                      a["id"], esc(a["name"]), esc(a["website"] or ""), '<span class="pill">%s</span>' % esc(a["type"]), esc(a["industry"] or ""),
                      esc("%s, %s" % (a["city"], a["state"])), "{:,}".format(a["employees"] or 0), avatar(user(db, a["owner_id"]), True), esc(who(db, a["owner_id"])),
                      usd(a["open_value"]) if a["open_value"] else "", esc(fdate(a["last_activity"]) or "")) for a in rows)
    owners = [(u["id"], u["name"]) for u in users(db)]
    terrs = [r["name"] for r in db.q("SELECT name FROM territories ORDER BY name")]
    head = "".join("<th%s>%s</th>" % (c, sort_link(req, k, t, sort) if k else t) for k, t, c in (
        ("name", "Account", ""), ("type", "Type", ""), (None, "Industry", ""), ("city", "Location", ""), ("employees", "Employees", ' class="num"'),
        (None, "Owner", ""), ("open", "Open deals", ' class="num"'), ("last", "Last activity", "")))
    exp = "/accounts/export.csv" + (("?" + req.query_string) if req.query_string else "")
    body = """<div class="pagehead"><div><h1>Accounts</h1><div class="sub">%s</div></div><div class="actions"><a class="btn" href="%s">Export CSV</a><a class="btn primary" href="/accounts/new">New account</a></div></div>
<div class="views"><a href="/accounts">All accounts</a><a href="/accounts?type=Customer">Customers</a><a href="/accounts?type=Prospect">Prospects</a><a href="/accounts?type=Partner">Partners</a><a href="/accounts?tag=Key+account">Key accounts</a><a href="/accounts?owner=%d">My accounts</a></div>
<form class="filterbar" method="get" action="/accounts">%s%s%s%s%s<div class="field"><button class="btn primary" type="submit">Apply</button> <a href="/accounts">Clear</a></div></form>
<div class="tablewrap"><table class="data"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>%s""" % (
        plural(total, "account"), esc(exp), req.account["id"],
        field("Search accounts", "q", req.arg("q"), placeholder="Name, city or website"), select("Type", "type", ACCOUNT_TYPES, req.arg("type"), blank="Any type"),
        select("Industry", "industry", INDUSTRIES, req.arg("industry"), blank="Any industry"), select("Territory", "territory", terrs, req.arg("territory"), blank="Any territory"),
        select("Owner", "owner", owners, req.arg("owner"), blank="Anyone"), head, trs or '<tr><td colspan="8" class="muted">No accounts match.</td></tr>',
        pager(req, pg, pages, total, per, "accounts"))
    return page(req, "Accounts", body, active="accounts")


@app.get("/accounts/export.csv")
def accounts_csv(req):
    db = req.db
    wsql, args, order, _ = _acc_filter(req)
    rows = db.q(ACC_SELECT + wsql + " ORDER BY " + order, [now_iso(db)] + args)
    out = [[a["id"], a["name"], a["type"], a["industry"], a["street"], a["city"], a["state"], a["zip"], a["phone"], a["website"], a["employees"], a["territory"],
            who(db, a["owner_id"]), a["open_value"] or 0, (a["last_activity"] or "")[:10]] for a in rows]
    db.log(actor(req), "accounts.exported", "accounts", None, {"rows": len(out), "query": req.query_string})
    return download(csv_bytes(["Account ID", "Account", "Type", "Industry", "Street", "City", "State", "ZIP", "Phone", "Website", "Employees", "Territory",
                               "Owner", "Open deal value", "Last activity"], out), "text/csv; charset=utf-8", "accounts-%s.csv" % today(db).isoformat())


def _account(req, aid):
    try:
        a = req.db.q1("SELECT * FROM accounts WHERE id = ?", (int(aid),))
    except ValueError:
        a = None
    if not a:
        raise not_found("No account with this address.")
    return a


@app.get("/accounts/<int:aid>")
def account_page(req, aid):
    db = req.db
    a = _account(req, aid)
    cons = db.q("SELECT * FROM contacts WHERE account_id = ? ORDER BY is_primary DESC, last", (a["id"],))
    deals = db.q("SELECT * FROM deals WHERE account_id = ? ORDER BY CASE WHEN stage IN ('Closed won','Closed lost') THEN 1 ELSE 0 END, close_date DESC", (a["id"],))
    acts = db.q("SELECT * FROM activities WHERE account_id = ? ORDER BY at DESC LIMIT 40", (a["id"],))
    tasks = db.q("SELECT * FROM tasks WHERE account_id = ? AND status = 'Open' ORDER BY due", (a["id"],))
    won = sum(d["amount"] for d in deals if d["stage"] == "Closed won")
    open_v = sum(d["amount"] for d in deals if d["stage"] in OPEN_STAGES)
    tags = "".join('<span class="tag">%s</span>' % esc(t) for t in (jload(a["tags"], []) or []))
    con_rows = "".join('<tr><td><a href="/contacts/%d">%s %s</a>%s<div class="muted" style="font-size:12.5px">%s</div></td><td>%s<br>%s</td></tr>' % (
        c["id"], esc(c["first"]), esc(c["last"]), ' <span class="pill">Primary</span>' if c["is_primary"] else "", esc(c["title"] or ""), esc(c["email"] or ""), esc(c["phone"] or "")) for c in cons)
    deal_rows = "".join('<tr><td><a href="/deals/%d">%s</a></td><td>%s</td><td class="num">%s</td><td>%s</td></tr>' % (
        d["id"], esc(d["name"]), stage_badge(db, d["stage"]), usd(d["amount"]), esc(fdate(d["close_date"]))) for d in deals)
    task_rows = "".join('<li>%s, due %s <span class="muted">(%s)</span></li>' % (esc(t["subject"]), esc(fdate(t["due"])), esc(who(db, t["user_id"]))) for t in tasks)
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/accounts">Accounts</a></div><h1>%s</h1><div class="sub">%s | %s | %s, %s %s</div></div>
<div class="actions"><a class="btn" href="/accounts/%d/edit">Edit</a><a class="btn" href="/contacts/new?account=%d">New contact</a><a class="btn" href="/deals/new?account=%d">New deal</a><a class="btn primary" href="/activities/new?account=%d">Log activity</a></div></div>
<div class="kpis"><div class="kpi"><div class="k">Open pipeline</div><div class="v">%s</div><div class="s">%s open</div></div><div class="kpi"><div class="k">Won to date</div><div class="v">%s</div><div class="s">%s won</div></div>
<div class="kpi"><div class="k">Employees</div><div class="v">%s</div><div class="s">%s sq ft</div></div><div class="kpi"><div class="k">Owner</div><div class="v" style="font-size:17px">%s %s</div><div class="s">%s territory</div></div></div>
<div class="cols-l"><div><div class="card"><h2>Details</h2><table class="kv"><tr><th>Type</th><td>%s</td></tr><tr><th>Industry</th><td>%s</td></tr><tr><th>Phone</th><td>%s</td></tr><tr><th>Website</th><td>%s</td></tr>
<tr><th>Address</th><td>%s<br>%s, %s %s</td></tr><tr><th>Source</th><td>%s</td></tr><tr><th>Created</th><td>%s</td></tr><tr><th>Tags</th><td>%s</td></tr></table><p>%s</p></div>
<div class="card"><h2>Contacts (%d)</h2><table class="data"><tbody>%s</tbody></table></div>
<div class="card"><h2>Open tasks</h2><ul>%s</ul></div></div>
<div><div class="card"><h2>Deals (%d)</h2><div class="tablewrap"><table class="data"><thead><tr><th>Deal</th><th>Stage</th><th class="num">Amount</th><th>Close date</th></tr></thead><tbody>%s</tbody></table></div></div>
%s<div class="card"><h2>Activity</h2>%s</div></div></div>""" % (
        esc(a["name"]), esc(a["type"]), esc(a["industry"] or ""), esc(a["city"]), esc(a["state"]), esc(a["zip"] or ""), a["id"], a["id"], a["id"], a["id"],
        usd(open_v), plural(sum(1 for d in deals if d["stage"] in OPEN_STAGES), "deal"), usd(won), plural(sum(1 for d in deals if d["stage"] == "Closed won"), "deal"),
        "{:,}".format(a["employees"] or 0), "{:,}".format(a["sq_ft"] or 0), avatar(user(db, a["owner_id"]), True), esc(who(db, a["owner_id"])), esc(a["territory"] or ""),
        esc(a["type"]), esc(a["industry"] or ""), esc(a["phone"] or ""), esc(a["website"] or ""), esc(a["street"] or ""), esc(a["city"]), esc(a["state"]), esc(a["zip"] or ""),
        esc(a["source"] or ""), esc(fdate(a["created"])), tags or "None", esc(a["description"] or ""), len(cons), con_rows or '<tr><td class="muted">No contacts.</td></tr>',
        task_rows or '<li class="muted">No open tasks.</li>', len(deals), deal_rows or '<tr><td colspan="4" class="muted">No deals.</td></tr>',
        sales.files_card(req, account=a), timeline(db, acts))
    return page(req, a["name"], body, active="accounts")


def _acc_form(req, a, v, errs, action, title):
    db = req.db

    def g(k, d=""):
        if k in v:
            return v[k]
        return (a.get(k) if a else d) or d
    owners = [(u["id"], u["name"]) for u in sellers(db)] + [(u["id"], u["name"]) for u in db.q("SELECT * FROM users WHERE role = 'Admin'")]
    terrs = [r["name"] for r in db.q("SELECT name FROM territories ORDER BY name")]
    body = """<div class="pagehead"><div><h1>%s</h1></div></div><form method="post" action="%s"><div class="grid2"><div class="card"><h2>Company</h2>%s<div class="form-row">%s%s</div><div class="form-row">%s%s</div><div class="form-row">%s%s</div>%s</div>
<div class="card"><h2>Address and ownership</h2>%s<div class="form-row3">%s%s%s</div><div class="form-row">%s%s</div>%s</div></div>
<div class="actions"><button class="btn primary" type="submit">Save account</button><a class="btn" href="%s">Cancel</a></div></form>""" % (
        esc(title), esc(action), field("Account name", "name", g("name"), required=True, error=errs.get("name")),
        select("Type", "type", ACCOUNT_TYPES, g("type", "Prospect"), required=True, error=errs.get("type")),
        select("Industry", "industry", INDUSTRIES, g("industry"), blank="Choose an industry", error=errs.get("industry")),
        field("Phone", "phone", g("phone"), type_="tel", error=errs.get("phone")), field("Website", "website", g("website"), error=errs.get("website")),
        field("Employees", "employees", str(g("employees", "")), type_="number", min="1", error=errs.get("employees")),
        select("Source", "source", SOURCES, g("source"), blank="Choose a source"), textarea("Description", "description", g("description"), rows=3),
        field("Street", "street", g("street"), error=errs.get("street")), field("City", "city", g("city"), required=True, error=errs.get("city")),
        select("State", "state", STATES, g("state", "OR"), required=True), field("ZIP", "zip", g("zip"), error=errs.get("zip")),
        select("Owner", "owner_id", owners, str(g("owner_id", req.account["id"])), required=True, error=errs.get("owner_id")),
        select("Territory", "territory", terrs, g("territory"), required=True, blank="Choose a territory", error=errs.get("territory")),
        field("Tags", "tags", ", ".join(jload(a["tags"], []) or []) if a and "tags" not in v else v.get("tags", ""), hint="Comma separated, for example Key account, Expanding"),
        esc("/accounts/%d" % a["id"] if a else "/accounts"))
    return page(req, title, body, active="accounts")


def _acc_validate(req, current_id=None):
    db = req.db
    v = {k: req.field(k) for k in ("name", "type", "industry", "phone", "website", "employees", "source", "description", "street", "city", "state", "zip",
                                   "owner_id", "territory", "tags")}
    errs = {}
    if not v["name"]:
        errs["name"] = "Enter the account name."
    elif db.q1("SELECT id FROM accounts WHERE LOWER(name) = LOWER(?) AND id != ?", (v["name"], current_id or 0)):
        errs["name"] = "An account with this name already exists."
    if v["type"] not in ACCOUNT_TYPES:
        errs["type"] = "Choose a type."
    if v["industry"] and v["industry"] not in INDUSTRIES:
        errs["industry"] = "Choose an industry from the list."
    if v["phone"] and not PHONE_RX.match(v["phone"]):
        errs["phone"] = "Use a 10-digit phone number, for example (503) 555-0142."
    if v["employees"]:
        try:
            if int(v["employees"]) < 1:
                raise ValueError
        except ValueError:
            errs["employees"] = "Enter a whole number."
    if not v["city"]:
        errs["city"] = "Enter the city."
    if v["zip"] and not re.match(r"^\d{5}$", v["zip"]):
        errs["zip"] = "Enter a 5-digit ZIP code."
    if not user(db, v["owner_id"]):
        errs["owner_id"] = "Choose an owner."
    if not db.q1("SELECT name FROM territories WHERE name = ?", (v["territory"],)):
        errs["territory"] = "Choose a territory."
    if v["state"] not in STATES:
        v["state"] = "OR"
    return v, errs


def _acc_values(v):
    tags = [t.strip() for t in v["tags"].split(",") if t.strip()]
    return {"name": v["name"], "type": v["type"], "industry": v["industry"] or None, "phone": v["phone"] or None, "website": v["website"] or None,
            "employees": int(v["employees"]) if v["employees"] else None, "source": v["source"] or None, "description": v["description"] or None,
            "street": v["street"] or None, "city": v["city"], "state": v["state"], "zip": v["zip"] or None, "owner_id": int(v["owner_id"]),
            "territory": v["territory"], "tags": __import__("json").dumps(tags)}


@app.get("/accounts/new")
def account_new(req):
    return _acc_form(req, None, {}, {}, "/accounts/new", "New account")


@app.post("/accounts/new")
def account_new_post(req):
    db = req.db
    v, errs = _acc_validate(req)
    if errs:
        return _acc_form(req, None, v, errs, "/accounts/new", "New account")
    row = _acc_values(v)
    row.update({"created": today(db).isoformat(), "updated": now_iso(db), "sq_ft": None, "parent_id": None})
    aid = db.insert("accounts", row)
    db.log(actor(req), "account.created", "accounts", aid, {"name": v["name"], "type": v["type"]})
    req.flash("ok", "Created the account %s." % v["name"])
    return redirect("/accounts/%d" % aid)


@app.get("/accounts/<int:aid>/edit")
def account_edit(req, aid):
    a = _account(req, aid)
    return _acc_form(req, a, {}, {}, "/accounts/%d/edit" % a["id"], "Edit %s" % a["name"])


@app.post("/accounts/<int:aid>/edit")
def account_edit_post(req, aid):
    db = req.db
    a = _account(req, aid)
    v, errs = _acc_validate(req, a["id"])
    if errs:
        return _acc_form(req, a, v, errs, "/accounts/%d/edit" % a["id"], "Edit %s" % a["name"])
    row = _acc_values(v)
    changed = {k: [a.get(k), val] for k, val in row.items() if a.get(k) != val}
    row["updated"] = now_iso(db)
    db.update("accounts", {"id": a["id"]}, row)
    db.log(actor(req), "account.updated", "accounts", a["id"], changed)
    req.flash("ok", "Saved %s." % v["name"])
    return redirect("/accounts/%d" % a["id"])


# section: contacts
def _con_filter(req):
    where, args = [], []
    q = req.arg("q")
    if q:
        t = "%" + q.lower() + "%"
        where.append("(LOWER(c.first || ' ' || c.last) LIKE ? OR LOWER(c.email) LIKE ? OR LOWER(a.name) LIKE ? OR LOWER(c.title) LIKE ?)")
        args += [t, t, t, t]
    if req.arg("role"):
        where.append("c.linked_role = ?")
        args.append(req.arg("role"))
    if req.arg("owner"):
        where.append("c.owner_id = ?")
        args.append(req.arg("owner"))
    if req.arg("account"):
        where.append("c.account_id = ?")
        args.append(req.arg("account"))
    sort = req.arg("sort") or "name:asc"
    key, _, dr = sort.partition(":")
    col = {"name": "c.last COLLATE NOCASE, c.first", "account": "a.name COLLATE NOCASE", "title": "c.title"}.get(key, "c.last COLLATE NOCASE, c.first")
    d = "DESC" if dr == "desc" else "ASC"
    order = ", ".join("%s %s" % (p.strip(), d) for p in col.split(","))
    return (" WHERE " + " AND ".join(where)) if where else "", args, order + ", c.id", sort


@app.get("/contacts")
def contacts(req):
    db = req.db
    wsql, args, order, sort = _con_filter(req)
    frm = " FROM contacts c LEFT JOIN accounts a ON a.id = c.account_id"
    total = db.val("SELECT COUNT(*)" + frm + wsql, args, 0)
    per = 25
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    rows = db.q("SELECT c.*, a.name AS account" + frm + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?", args + [per, off])
    trs = "".join('<tr><td><a href="/contacts/%d"><strong>%s %s</strong></a></td><td>%s</td><td><a href="/accounts/%s">%s</a></td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
        c["id"], esc(c["first"]), esc(c["last"]), esc(c["title"] or ""), c["account_id"] or "", esc(c["account"] or ""), esc(c["email"] or ""), esc(c["phone"] or ""),
        esc(c["linked_role"] or "")) for c in rows)
    head = "".join("<th>%s</th>" % (sort_link(req, k, t, sort) if k else t) for k, t in (("name", "Name"), ("title", "Title"), ("account", "Account"), (None, "Email"), (None, "Phone"), (None, "Role")))
    exp = "/contacts/export.csv" + (("?" + req.query_string) if req.query_string else "")
    roles = ["Decision maker", "Champion", "Influencer", "Finance", "Facilities", "End user"]
    body = """<div class="pagehead"><div><h1>Contacts</h1><div class="sub">%s</div></div><div class="actions"><a class="btn" href="%s">Export CSV</a><a class="btn" href="/contacts/import">Import contacts</a><a class="btn primary" href="/contacts/new">New contact</a></div></div>
<form class="filterbar" method="get" action="/contacts">%s%s%s<div class="field"><button class="btn primary" type="submit">Apply</button> <a href="/contacts">Clear</a></div></form>
<div class="tablewrap"><table class="data"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>%s""" % (
        plural(total, "contact"), esc(exp), field("Search contacts", "q", req.arg("q"), placeholder="Name, email, title or account"),
        select("Buying role", "role", roles, req.arg("role"), blank="Any role"), select("Owner", "owner", [(u["id"], u["name"]) for u in users(db)], req.arg("owner"), blank="Anyone"),
        head, trs or '<tr><td colspan="6" class="muted">No contacts match.</td></tr>', pager(req, pg, pages, total, per, "contacts"))
    return page(req, "Contacts", body, active="contacts")


@app.get("/contacts/export.csv")
def contacts_csv(req):
    db = req.db
    wsql, args, order, _ = _con_filter(req)
    rows = db.q("SELECT c.*, a.name AS account FROM contacts c LEFT JOIN accounts a ON a.id = c.account_id" + wsql + " ORDER BY " + order, args)
    out = [[c["id"], c["first"], c["last"], c["title"], c["account"], c["email"], c["phone"], c["mobile"], c["linked_role"], who(db, c["owner_id"])] for c in rows]
    db.log(actor(req), "contacts.exported", "contacts", None, {"rows": len(out), "query": req.query_string})
    return download(csv_bytes(["Contact ID", "First name", "Last name", "Title", "Account", "Email", "Phone", "Mobile", "Buying role", "Owner"], out),
                    "text/csv; charset=utf-8", "contacts-%s.csv" % today(db).isoformat())


def _contact(req, cid):
    try:
        c = req.db.q1("SELECT * FROM contacts WHERE id = ?", (int(cid),))
    except ValueError:
        c = None
    if not c:
        raise not_found("No contact with this address.")
    return c


@app.get("/contacts/<int:cid>")
def contact_page(req, cid):
    db = req.db
    c = _contact(req, cid)
    a = db.q1("SELECT * FROM accounts WHERE id = ?", (c["account_id"],)) if c["account_id"] else None
    acts = db.q("SELECT * FROM activities WHERE contact_id = ? ORDER BY at DESC LIMIT 40", (c["id"],))
    deals = db.q("SELECT * FROM deals WHERE contact_id = ? ORDER BY close_date DESC", (c["id"],))
    drows = "".join('<li><a href="/deals/%d">%s</a> %s %s</li>' % (d["id"], esc(d["name"]), stage_badge(db, d["stage"]), usd(d["amount"])) for d in deals)
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/contacts">Contacts</a></div><h1>%s %s</h1><div class="sub">%s%s</div></div>
<div class="actions"><a class="btn" href="/contacts/%d/edit">Edit</a><a class="btn" href="/contacts/%d/email">Send email</a><a class="btn primary" href="/activities/new?contact=%d">Log activity</a></div></div>
<div class="cols-l"><div class="card"><h2>Details</h2><table class="kv"><tr><th>Email</th><td>%s%s</td></tr><tr><th>Phone</th><td>%s</td></tr><tr><th>Mobile</th><td>%s</td></tr>
<tr><th>Buying role</th><td>%s</td></tr><tr><th>Owner</th><td>%s</td></tr><tr><th>Created</th><td>%s</td></tr></table><p>%s</p><h3>Deals</h3><ul>%s</ul></div>
<div class="card"><h2>Activity</h2>%s</div></div>""" % (
        esc(c["first"]), esc(c["last"]), esc(c["title"] or ""), (' at <a href="/accounts/%d">%s</a>' % (a["id"], esc(a["name"]))) if a else "", c["id"], c["id"], c["id"],
        esc(c["email"] or ""), " (do not email)" if c["do_not_email"] else "", esc(c["phone"] or ""), esc(c["mobile"] or ""), esc(c["linked_role"] or ""),
        esc(who(db, c["owner_id"])), esc(fdate(c["created"])), esc(c["notes"] or ""), drows or '<li class="muted">None</li>', timeline(db, acts))
    return page(req, "%s %s" % (c["first"], c["last"]), body, active="contacts")


ROLES = ("Decision maker", "Champion", "Influencer", "Finance", "Facilities", "End user")


def _con_form(req, c, v, errs, action, title):
    db = req.db

    def g(k, d=""):
        if k in v:
            return v[k]
        return (c.get(k) if c else d) or d
    accs = [(a["id"], a["name"]) for a in db.q("SELECT id, name FROM accounts ORDER BY name COLLATE NOCASE")]
    body = """<div class="pagehead"><h1>%s</h1></div><form method="post" action="%s"><div class="card" style="max-width:820px"><div class="form-row">%s%s</div><div class="form-row">%s%s</div>
<div class="form-row">%s%s</div><div class="form-row">%s%s</div>%s%s%s<div class="actions"><button class="btn primary" type="submit">Save contact</button><a class="btn" href="%s">Cancel</a></div></div></form>""" % (
        esc(title), esc(action), field("First name", "first", g("first"), required=True, error=errs.get("first")), field("Last name", "last", g("last"), required=True, error=errs.get("last")),
        select("Account", "account_id", accs, str(g("account_id", req.arg("account"))), required=True, blank="Choose an account", error=errs.get("account_id")),
        field("Title", "title", g("title")), field("Email", "email", g("email"), type_="email", error=errs.get("email")),
        field("Phone", "phone", g("phone"), type_="tel", error=errs.get("phone")), field("Mobile", "mobile", g("mobile"), type_="tel", error=errs.get("mobile")),
        select("Buying role", "linked_role", ROLES, g("linked_role"), blank="Not set"), checkbox("Primary contact for the account", "is_primary", bool(g("is_primary", 0)) and g("is_primary") not in ("0",)),
        checkbox("Do not email", "do_not_email", bool(g("do_not_email", 0)) and g("do_not_email") not in ("0",)), textarea("Notes", "notes", g("notes"), rows=3),
        esc("/contacts/%d" % c["id"] if c else "/contacts"))
    return page(req, title, body, active="contacts")


def _con_validate(req, cur_id=None):
    db = req.db
    v = {k: req.field(k) for k in ("first", "last", "account_id", "title", "email", "phone", "mobile", "linked_role", "notes")}
    v["is_primary"] = "1" if req.field("is_primary") else "0"
    v["do_not_email"] = "1" if req.field("do_not_email") else "0"
    errs = {}
    if not v["first"]:
        errs["first"] = "Enter a first name."
    if not v["last"]:
        errs["last"] = "Enter a last name."
    if not v["account_id"] or not db.q1("SELECT id FROM accounts WHERE id = ?", (v["account_id"],)):
        errs["account_id"] = "Choose the contact's account."
    if v["email"]:
        if not EMAIL_RX.match(v["email"]):
            errs["email"] = "Enter a valid email address."
        elif db.q1("SELECT id FROM contacts WHERE LOWER(email) = LOWER(?) AND id != ?", (v["email"], cur_id or 0)):
            errs["email"] = "Another contact already has this email."
    for k in ("phone", "mobile"):
        if v[k] and not PHONE_RX.match(v[k]):
            errs[k] = "Use a 10-digit phone number, for example (503) 555-0142."
    if v["linked_role"] and v["linked_role"] not in ROLES:
        v["linked_role"] = ""
    return v, errs


def _con_values(v):
    return {"first": v["first"], "last": v["last"], "account_id": int(v["account_id"]), "title": v["title"] or None, "email": v["email"] or None,
            "phone": v["phone"] or None, "mobile": v["mobile"] or None, "linked_role": v["linked_role"] or None, "notes": v["notes"] or None,
            "is_primary": int(v["is_primary"]), "do_not_email": int(v["do_not_email"])}


@app.get("/contacts/new")
def contact_new(req):
    return _con_form(req, None, {}, {}, "/contacts/new", "New contact")


@app.post("/contacts/new")
def contact_new_post(req):
    db = req.db
    v, errs = _con_validate(req)
    if errs:
        return _con_form(req, None, v, errs, "/contacts/new", "New contact")
    row = _con_values(v)
    row.update({"owner_id": req.account["id"], "created": today(db).isoformat(), "updated": now_iso(db)})
    with db.transaction():
        if row["is_primary"]:
            db.ex("UPDATE contacts SET is_primary = 0 WHERE account_id = ?", (row["account_id"],))
        cid = db.insert("contacts", row)
    db.log(actor(req), "contact.created", "contacts", cid, {"name": "%s %s" % (v["first"], v["last"]), "account_id": row["account_id"], "email": row["email"]})
    req.flash("ok", "Added %s %s." % (v["first"], v["last"]))
    return redirect("/contacts/%d" % cid)


@app.get("/contacts/<int:cid>/edit")
def contact_edit(req, cid):
    c = _contact(req, cid)
    return _con_form(req, c, {}, {}, "/contacts/%d/edit" % c["id"], "Edit %s %s" % (c["first"], c["last"]))


@app.post("/contacts/<int:cid>/edit")
def contact_edit_post(req, cid):
    db = req.db
    c = _contact(req, cid)
    v, errs = _con_validate(req, c["id"])
    if errs:
        return _con_form(req, c, v, errs, "/contacts/%d/edit" % c["id"], "Edit %s %s" % (c["first"], c["last"]))
    row = _con_values(v)
    changed = {k: [c.get(k), val] for k, val in row.items() if c.get(k) != val}
    row["updated"] = now_iso(db)
    with db.transaction():
        if row["is_primary"]:
            db.ex("UPDATE contacts SET is_primary = 0 WHERE account_id = ? AND id != ?", (row["account_id"], c["id"]))
        db.update("contacts", {"id": c["id"]}, row)
    db.log(actor(req), "contact.updated", "contacts", c["id"], changed)
    req.flash("ok", "Saved %s %s." % (v["first"], v["last"]))
    return redirect("/contacts/%d" % c["id"])


# section: email from the CRM
def merge(text, ctx):
    """Fill a template's {first_name}, {account}, {deal}, {my_name}, {my_title}, {referrer}; unknown fields stay as written."""
    out = text or ""
    for k, v in ctx.items():
        out = out.replace("{%s}" % k, v or "")
    return out


def _email_ctx(req, c, deal_id):
    db = req.db
    deal = db.q1("SELECT name FROM deals WHERE id = ?", (deal_id or 0,))
    return {"first_name": c["first"], "last_name": c["last"], "account": db.val("SELECT name FROM accounts WHERE id = ?", (c["account_id"] or 0,), "") or "",
            "deal": deal["name"] if deal else "your project", "my_name": req.account["name"], "my_title": req.account["title"] or "",
            "referrer": "a mutual contact"}


def _email_form(req, c, v, errs):
    db = req.db
    deals = [(d["id"], d["name"]) for d in db.q("SELECT id, name FROM deals WHERE account_id = ? ORDER BY created DESC", (c["account_id"] or 0,))]
    sig = req.account["signature"] or req.account["name"]
    tpls = db.q("SELECT id, name FROM email_templates WHERE shared = 1 OR user_id = ? ORDER BY category, name", (req.account["id"],))
    deal_id = v.get("deal_id", "")
    quotes = [(q["quote_no"], "%s (version %d, %s, %s)" % (q["quote_no"], q["version"], q["status"], usd(q["total"])))
              for q in db.q("SELECT q.* FROM quotes q JOIN deals d ON d.id = q.deal_id WHERE d.account_id = ? AND q.status IN ('Draft', 'Sent', 'Accepted') "
                            "ORDER BY q.created DESC", (c["account_id"] or 0,))]
    tpl_form = ('<form class="tplbar" method="get" action="/contacts/%d/email"><input type="hidden" name="deal" value="%s"><input type="hidden" name="quote" value="%s">%s'
                '<div class="field"><button class="btn small" type="submit">Use template</button></div></form>') % (
        c["id"], esc(deal_id), esc(v.get("quote", "")), select("Template", "template", [(t["id"], t["name"]) for t in tpls], v.get("template", ""), blank="No template", fid="em_tpl"))
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/contacts/%d">%s %s</a></div><h1>Send email</h1><div class="sub">Sent from %s through the Quoralis mail relay and logged on the contact's timeline</div></div></div>
<div class="card" style="max-width:860px">%s</div>
<form method="post" action="/contacts/%d/email"><input type="hidden" name="template" value="%s"><div class="card" style="max-width:860px">%s%s%s<div class="form-row">%s%s</div>%s<div class="actions"><button class="btn primary" type="submit">Send</button><a class="btn" href="/contacts/%d">Cancel</a></div></div></form>""" % (
        c["id"], esc(c["first"]), esc(c["last"]), esc(req.account["email"]), tpl_form, c["id"], esc(v.get("template", "")),
        field("To", "to", "%s %s <%s>" % (c["first"], c["last"], c["email"] or ""), readonly=True), field("Subject", "subject", v.get("subject", ""), required=True, error=errs.get("subject")),
        textarea("Message", "body", v.get("body", "Hi %s,\n\n\n\n%s" % (c["first"], sig)), rows=12, required=True, error=errs.get("body")),
        select("Related deal", "deal_id", deals, deal_id, blank="No deal"),
        select("Attach a quote", "quote", quotes, v.get("quote", ""), blank="No attachment", error=errs.get("quote")),
        checkbox("Send me a copy", "bcc_me", v.get("bcc_me") == "1"), c["id"])
    return page(req, "Send email", body, active="contacts")


@app.get("/contacts/<int:cid>/email")
def contact_email(req, cid):
    db = req.db
    c = _contact(req, cid)
    if c["do_not_email"] or not c["email"]:
        req.flash("error", "%s %s is marked Do not email." % (c["first"], c["last"]) if c["do_not_email"] else "This contact has no email address.")
        return redirect("/contacts/%d" % c["id"])
    v = {"deal_id": req.arg("deal"), "quote": req.arg("quote").upper(), "template": req.arg("template")}
    if v["quote"] and not v["deal_id"]:
        v["deal_id"] = str(db.val("SELECT deal_id FROM quotes WHERE quote_no = ?", (v["quote"],), "") or "")
    t = db.q1("SELECT * FROM email_templates WHERE id = ?", (v["template"] or 0,))
    if t:
        ctx = _email_ctx(req, c, v["deal_id"])
        v["subject"] = merge(t["subject"], ctx)
        v["body"] = merge(t["body"], ctx)
    return _email_form(req, c, v, {})


@app.post("/contacts/<int:cid>/email")
def contact_email_post(req, cid):
    db = req.db
    c = _contact(req, cid)
    if c["do_not_email"] or not c["email"]:
        req.flash("error", "This contact cannot be emailed.")
        return redirect("/contacts/%d" % c["id"])
    v = {k: req.field(k) for k in ("subject", "body", "deal_id", "quote", "template")}
    v["bcc_me"] = "1" if req.field("bcc_me") else "0"
    errs = {}
    if not v["subject"]:
        errs["subject"] = "Enter a subject."
    if len(v["body"].strip()) < 5:
        errs["body"] = "Write a message."
    q = None
    if v["quote"]:
        q = db.q1("SELECT q.* FROM quotes q JOIN deals d ON d.id = q.deal_id WHERE q.quote_no = ? AND d.account_id = ?", (v["quote"].upper(), c["account_id"] or 0))
        if not q:
            errs["quote"] = "Choose a quote for this contact's account."
    if re.search(r"\{[a-z_]+\}", v["subject"] + v["body"]):
        errs["body"] = "Some template fields are still in braces, like {first_name}. Replace them before sending."
    if errs:
        return _email_form(req, c, v, errs)
    deal = db.q1("SELECT id FROM deals WHERE id = ? AND account_id = ?", (v["deal_id"] or 0, c["account_id"] or 0))
    if q and not deal:
        deal = {"id": q["deal_id"]}
    body = v["body"] + (("\n\nAttachment: Quote %s.pdf" % q["quote_no"]) if q else "")
    aid = db.insert("activities", {"type": "Email", "subject": v["subject"][:200], "body": body, "at": now_iso(db), "duration_min": None, "outcome": "Sent",
                                   "user_id": req.account["id"], "account_id": c["account_id"], "contact_id": c["id"], "deal_id": deal["id"] if deal else None,
                                   "created": now_iso(db)})
    if q and q["status"] == "Draft":
        db.update("quotes", {"quote_no": q["quote_no"]}, {"status": "Sent", "sent_at": now_iso(db)})
        db.log(actor(req), "quote.sent", "quotes", q["quote_no"], {"deal_id": q["deal_id"], "from": "Draft", "to": "Sent", "by_email": True})
    db.log(actor(req), "email.sent", "activities", aid, {"to": c["email"], "subject": v["subject"], "deal_id": deal["id"] if deal else None,
                                                         "bcc_me": v["bcc_me"] == "1", "template": v["template"] or None,
                                                         "attachment": ("Quote %s.pdf" % q["quote_no"]) if q else None})
    # the email itself, through the VM's mail server when the scenario turns mail on (sitekit.mail): to the contact,
    # a copy to the sender with "Send me a copy", the quote's PDF attached
    me = req.account
    att = [("Quote %s.pdf" % q["quote_no"], sales.quote_pdf_bytes(db, sales._quote(req, q["quote_no"])), "application/pdf")] if q else []
    mail.send(db, actor(req), ["%s %s <%s>" % (c["first"], c["last"], c["email"])], v["subject"], v["body"],
              sender="%s <%s>" % (me["name"], me["email"]), cc=["%s <%s>" % (me["name"], me["email"])] if v["bcc_me"] == "1" else (),
              attachments=att, about=("activities", aid), msg_id_key="crm-activity-%s" % aid)
    req.flash("ok", "Email sent to %s and logged.%s" % (c["email"], (" Quote %s attached." % q["quote_no"]) if q else ""))
    return redirect("/contacts/%d" % c["id"])
