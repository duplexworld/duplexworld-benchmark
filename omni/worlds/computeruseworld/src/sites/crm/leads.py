# Quoralis CRM leads: the lead list with bulk actions, each lead's page, logging touches, converting and disqualifying
"""Leads: people who asked about Fernlow but are not yet a client or a deal.

Plain words: web form enquiries, people met at the Oregon Workplace Expo, webinar sign-ups and referrals land here as
leads. A salesperson works them (calls, emails, a status), then either converts a lead, which creates the account,
the contact and usually a deal in one step (or adds them to an account that already exists), or disqualifies it with
a reason. The list has saved views, filters, a CSV download and bulk actions (assign an owner, change the status,
disqualify several at once).
"""
import datetime as dt

from sitekit.app import redirect, not_found, download
from sitekit.html import esc, fdate, fdatetime, field, textarea, select, radios, checkbox, pager, paginate, sort_link, csv_bytes, plural, parse_date
from core import (app, page, usd, parse_usd, users, sellers, user, avatar, who, timeline, today, now, now_iso, actor, can_edit,
                  OPEN_STAGES, DEAL_TYPES, ACT_TYPES)

LEAD_STATUSES = ("New", "Working", "Nurturing", "Converted", "Disqualified")
OPEN_LEAD = ("New", "Working", "Nurturing")
LEAD_SOURCES = ("Website form", "Trade show: Oregon Workplace Expo", "Webinar: Designing for hybrid teams", "Referral", "Cold list", "Partner", "Social media")
RATINGS = ("Hot", "Warm", "Cold")
DISQUALIFY_REASONS = ("No budget this year", "Too small for us", "Outside our service area", "Student or job seeker",
                      "Duplicate of an existing account", "Chose to do it themselves", "Chose a competitor")
SOURCE_TO_ACCOUNT = {"Website form": "Website", "Trade show: Oregon Workplace Expo": "Trade show", "Webinar: Designing for hybrid teams": "Website",
                     "Referral": "Referral", "Cold list": "Cold outreach", "Partner": "Partner program", "Social media": "Social media"}


def lead_badge(status):
    return '<span class="lstatus ls-%s">%s</span>' % (esc(status.lower()), esc(status))


def rating_badge(r):
    return '<span class="rating r-%s">%s</span>' % (esc((r or "").lower()), esc(r or ""))


def _lead(req, lid):
    ld = req.db.q1("SELECT * FROM leads WHERE id = ?", (lid,))
    if not ld:
        raise not_found("No lead with this address.")
    return ld


def territory_for(db, city, state):
    t = db.val("SELECT territory FROM accounts WHERE LOWER(city) = LOWER(?) GROUP BY territory ORDER BY COUNT(*) DESC LIMIT 1", (city or "",))
    if t:
        return t
    return "Southwest Washington" if (state or "").upper() == "WA" else "Portland Metro"


def lead_filter(req):
    db = req.db
    where, args = [], []
    q = req.arg("q")
    if q:
        t = "%" + q.lower() + "%"
        where.append("(LOWER(l.first || ' ' || l.last) LIKE ? OR LOWER(l.company) LIKE ? OR LOWER(IFNULL(l.email, '')) LIKE ?)")
        args += [t, t, t]
    st = req.arg("status")
    if st == "open":
        where.append("l.status IN ('New', 'Working', 'Nurturing')")
    elif st:
        where.append("l.status = ?")
        args.append(st)
    for key, col in (("source", "l.source"), ("rating", "l.rating"), ("interest", "l.interest")):
        if req.arg(key):
            where.append("%s = ?" % col)
            args.append(req.arg(key))
    ow = req.arg("owner")
    if ow == "none":
        where.append("l.owner_id IS NULL")
    elif ow:
        where.append("l.owner_id = ?")
        args.append(ow)
    d1, d2 = parse_date(req.arg("created_from")), parse_date(req.arg("created_to"))
    if d1:
        where.append("l.created >= ?")
        args.append(d1.isoformat())
    if d2:
        where.append("l.created < ?")
        args.append((d2 + dt.timedelta(days=1)).isoformat())
    sort = req.arg("sort") or "created:desc"
    key, _, dr = sort.partition(":")
    col = {"name": "l.last COLLATE NOCASE, l.first", "company": "l.company COLLATE NOCASE", "created": "l.created", "value": "l.est_value",
           "status": "CASE l.status WHEN 'New' THEN 0 WHEN 'Working' THEN 1 WHEN 'Nurturing' THEN 2 WHEN 'Converted' THEN 3 ELSE 4 END",
           "activity": "IFNULL(l.last_activity, '')"}.get(key, "l.created")
    return (" WHERE " + " AND ".join(where)) if where else "", args, "%s %s, l.id" % (col, "DESC" if dr == "desc" else "ASC"), sort


@app.get("/leads")
def leads(req):
    db = req.db
    me = req.account["id"]
    wsql, args, order, sort = lead_filter(req)
    total = db.val("SELECT COUNT(*) FROM leads l" + wsql, args, 0)
    per = 25
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    rows = db.q("SELECT l.* FROM leads l" + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?", args + [per, off])
    week_ago = (today(db) - dt.timedelta(days=7)).isoformat()
    views = [("My open leads", "/leads?status=open&owner=%d" % me), ("All open leads", "/leads?status=open"), ("Unassigned", "/leads?status=open&owner=none"),
             ("New this week", "/leads?status=New&created_from=%s" % week_ago), ("Hot", "/leads?status=open&rating=Hot"),
             ("Converted", "/leads?status=Converted"), ("Disqualified", "/leads?status=Disqualified"), ("All leads", "/leads")]
    views_html = "".join('<a href="%s"%s>%s</a>' % (esc(h), ' class="on"' if h == req.raw_path else "", esc(t)) for t, h in views)
    trs = []
    for l in rows:
        nm = "%s %s" % (l["first"], l["last"])
        trs.append('<tr><td><input type="checkbox" form="bulk" name="ids" value="%d" id="sel_%d" aria-label="Select %s"></td>'
                   '<td><a href="/leads/%d"><strong>%s</strong></a><div class="muted" style="font-size:12.5px">%s</div></td><td>%s</td><td>%s</td><td>%s</td>'
                   '<td>%s</td><td>%s</td><td class="num">%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                       l["id"], l["id"], esc(nm), l["id"], esc(nm), esc(l["title"] or ""), esc(l["company"]), lead_badge(l["status"]), rating_badge(l["rating"]),
                       esc(l["source"] or ""), esc(l["interest"] or ""), usd(l["est_value"]) if l["est_value"] else "",
                       ("%s %s" % (avatar(user(db, l["owner_id"]), True), esc(who(db, l["owner_id"])))) if l["owner_id"] else '<span class="muted">Unassigned</span>',
                       esc(fdate(l["created"])), esc(fdate(l["last_activity"])) or '<span class="muted">None</span>'))
    head = "".join("<th%s>%s</th>" % (c, sort_link(req, k, t, sort) if k else t) for k, t, c in (
        (None, "", ""), ("name", "Name", ""), ("company", "Company", ""), ("status", "Status", ""), (None, "Rating", ""), (None, "Source", ""),
        (None, "Interest", ""), ("value", "Est. value", ' class="num"'), (None, "Owner", ""), ("created", "Created", ""), ("activity", "Last activity", "")))
    owners = [("none", "Unassigned")] + [(u["id"], u["name"]) for u in sellers(db)]
    exp = "/leads/export.csv" + (("?" + req.query_string) if req.query_string else "")
    bulk = ('<form id="bulk" class="bulkbar" method="post" action="/leads/bulk"><input type="hidden" name="next" value="%s"><strong>With selected leads:</strong>%s%s%s%s'
            '<div class="field"><button class="btn" type="submit">Apply to selected</button></div></form>') % (
        esc(req.raw_path), select("Bulk action", "action", [("assign", "Assign an owner"), ("status", "Change the status"), ("disqualify", "Disqualify")], "", blank="Choose an action", fid="bulk_action"),
        select("New owner", "owner_id", [(u["id"], u["name"]) for u in sellers(db)], "", blank="Choose a person", fid="bulk_owner"),
        select("New status", "status", OPEN_LEAD, "", blank="Choose a status", fid="bulk_status"),
        select("Reason", "reason", DISQUALIFY_REASONS, "", blank="Choose a reason", fid="bulk_reason"))
    body = """<div class="pagehead"><div><h1>Leads</h1><div class="sub">%s | %s open in total</div></div><div class="actions"><a class="btn" href="%s">Export CSV</a><a class="btn" href="/contacts/import">Import contacts</a><a class="btn primary" href="/leads/new">New lead</a></div></div>
<div class="views">%s</div>
<form class="filterbar" method="get" action="/leads">%s%s%s%s%s%s<div class="field"><button class="btn primary" type="submit">Apply</button> <a href="/leads">Clear</a></div></form>
%s<div class="tablewrap"><table class="data"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>%s""" % (
        plural(total, "lead"), "{:,}".format(db.val("SELECT COUNT(*) FROM leads WHERE status IN ('New', 'Working', 'Nurturing')", default=0)), esc(exp), views_html,
        field("Search leads", "q", req.arg("q"), placeholder="Name, company or email"),
        select("Status", "status", [("open", "All open")] + [(s, s) for s in LEAD_STATUSES], req.arg("status"), blank="Any status"),
        select("Owner", "owner", owners, req.arg("owner"), blank="Anyone"), select("Source", "source", LEAD_SOURCES, req.arg("source"), blank="Any source"),
        select("Rating", "rating", RATINGS, req.arg("rating"), blank="Any rating"), select("Interest", "interest", DEAL_TYPES, req.arg("interest"), blank="Any interest"),
        bulk, head, "".join(trs) or '<tr><td colspan="11" class="muted">No leads match.</td></tr>', pager(req, pg, pages, total, per, "leads"))
    return page(req, "Leads", body, active="leads")


@app.get("/leads/export.csv")
def leads_csv(req):
    db = req.db
    wsql, args, order, _ = lead_filter(req)
    rows = db.q("SELECT l.* FROM leads l" + wsql + " ORDER BY " + order, args)
    out = [[l["id"], l["first"], l["last"], l["company"], l["title"] or "", l["email"] or "", l["phone"] or "", l["city"] or "", l["state"] or "",
            l["status"], l["rating"] or "", l["source"] or "", l["interest"] or "", l["est_value"] or "", who(db, l["owner_id"]), l["created"][:10],
            (l["last_activity"] or "")[:10], l["disqualified_reason"] or ""] for l in rows]
    db.log(actor(req), "leads.exported", "leads", None, {"rows": len(out), "query": req.query_string})
    return download(csv_bytes(["Lead ID", "First name", "Last name", "Company", "Title", "Email", "Phone", "City", "State", "Status", "Rating", "Source",
                               "Interest", "Estimated value", "Owner", "Created", "Last activity", "Disqualified reason"], out),
                    "text/csv; charset=utf-8", "leads-%s.csv" % today(db).isoformat())


@app.post("/leads/bulk")
def leads_bulk(req):
    db = req.db
    nxt = req.field("next") if req.field("next").startswith("/leads") else "/leads"
    ids = [int(x) for x in req.fields("ids") if x.isdigit()]
    action = req.field("action")
    if not ids:
        req.flash("error", "Select at least one lead with the check boxes.")
        return redirect(nxt)
    rows = db.q("SELECT * FROM leads WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)
    rows = [r for r in rows if r["status"] in OPEN_LEAD]
    if not rows:
        req.flash("error", "Converted and disqualified leads cannot be changed in bulk.")
        return redirect(nxt)
    if action == "assign":
        u = db.q1("SELECT * FROM users WHERE id = ? AND role IN ('Sales', 'Manager')", (req.field("owner_id") or 0,))
        if not u:
            req.flash("error", "Choose the new owner.")
            return redirect(nxt)
        for r in rows:
            db.ex("UPDATE leads SET owner_id = ?, updated = ? WHERE id = ?", (u["id"], now_iso(db), r["id"]))
            db.log(actor(req), "lead.assigned", "leads", r["id"], {"from": who(db, r["owner_id"]) or None, "to": u["name"], "bulk": True})
        req.flash("ok", "Assigned %s to %s." % (plural(len(rows), "lead"), u["name"]))
    elif action == "status":
        st = req.field("status")
        if st not in OPEN_LEAD:
            req.flash("error", "Choose the new status.")
            return redirect(nxt)
        for r in rows:
            db.ex("UPDATE leads SET status = ?, updated = ? WHERE id = ?", (st, now_iso(db), r["id"]))
            db.log(actor(req), "lead.status_changed", "leads", r["id"], {"from": r["status"], "to": st, "bulk": True})
        req.flash("ok", "Set %s to %s." % (plural(len(rows), "lead"), st))
    elif action == "disqualify":
        reason = req.field("reason")
        if reason not in DISQUALIFY_REASONS:
            req.flash("error", "Choose a reason for disqualifying.")
            return redirect(nxt)
        for r in rows:
            db.ex("UPDATE leads SET status = 'Disqualified', disqualified_reason = ?, updated = ? WHERE id = ?", (reason, now_iso(db), r["id"]))
            db.log(actor(req), "lead.disqualified", "leads", r["id"], {"from": r["status"], "reason": reason, "bulk": True})
        req.flash("ok", "Disqualified %s: %s." % (plural(len(rows), "lead"), reason))
    else:
        req.flash("error", "Choose a bulk action.")
    return redirect(nxt)


def duplicates(db, ld):
    out = []
    a = db.q1("SELECT id, name FROM accounts WHERE LOWER(name) = LOWER(?)", (ld["company"],))
    if a:
        out.append(('<a href="/accounts/%d">%s</a>' % (a["id"], esc(a["name"])), "an account with the same name"))
    if ld["email"]:
        c = db.q1("SELECT id, first, last FROM contacts WHERE LOWER(email) = LOWER(?)", (ld["email"],))
        if c:
            out.append(('<a href="/contacts/%d">%s %s</a>' % (c["id"], esc(c["first"]), esc(c["last"])), "a contact with the same email"))
    return out


@app.get("/leads/<int:lid>")
def lead_page(req, lid):
    db = req.db
    ld = _lead(req, lid)
    acts = db.q("SELECT * FROM activities WHERE lead_id = ? ORDER BY at DESC", (ld["id"],))
    tasks = db.q("SELECT * FROM tasks WHERE lead_id = ? ORDER BY status DESC, due", (ld["id"],))
    nm = "%s %s" % (ld["first"], ld["last"])
    dup = duplicates(db, ld) if ld["status"] in OPEN_LEAD else []
    dup_html = ('<div class="flash info">Possible duplicate: %s already exists (%s). When you convert, add this lead to the existing account.</div>'
                % (" and ".join(x[0] for x in dup), " and ".join(x[1] for x in dup))) if dup else ""
    acts_btns = []
    if ld["status"] in OPEN_LEAD and can_edit(req):
        acts_btns = ['<a class="btn primary" href="/leads/%d/convert">Convert lead</a>' % ld["id"], '<a class="btn" href="/leads/%d/edit">Edit lead</a>' % ld["id"]]
    conv = ""
    if ld["status"] == "Converted":
        parts = []
        if ld["account_id"]:
            parts.append('account <a href="/accounts/%d">%s</a>' % (ld["account_id"], esc(db.val("SELECT name FROM accounts WHERE id = ?", (ld["account_id"],), ""))))
        if ld["contact_id"]:
            c = db.q1("SELECT first, last FROM contacts WHERE id = ?", (ld["contact_id"],))
            if c:
                parts.append('contact <a href="/contacts/%d">%s %s</a>' % (ld["contact_id"], esc(c["first"]), esc(c["last"])))
        if ld["deal_id"]:
            parts.append('deal <a href="/deals/%d">%s</a>' % (ld["deal_id"], esc(db.val("SELECT name FROM deals WHERE id = ?", (ld["deal_id"],), ""))))
        conv = '<div class="flash ok">Converted on %s into %s.</div>' % (esc(fdate(ld["converted_at"])), ", ".join(parts))
    elif ld["status"] == "Disqualified":
        conv = '<div class="flash error">Disqualified: %s.</div>' % esc(ld["disqualified_reason"] or "no reason given")
    work = ""
    if ld["status"] in OPEN_LEAD and can_edit(req):
        work = ("""<div class="card"><h2>Log activity</h2><form method="post" action="/leads/%d/activity"><div class="form-row3">%s%s%s</div>%s%s%s
<button class="btn primary" type="submit">Save activity</button></form></div>""" % (
            ld["id"], select("Type", "type", ACT_TYPES, "Call", fid="ll_type"), field("Date", "date", today(db).isoformat(), type_="date", fid="ll_date"),
            field("Time", "time", "", type_="time", fid="ll_time", hint="Leave empty for now"), field("Subject", "subject", "", required=True, fid="ll_subject"),
            textarea("Notes", "body", "", rows=3, fid="ll_body"), select("Outcome", "outcome", ["Connected", "Left voicemail", "No answer"], "", blank="Not a call", fid="ll_outcome")))
    side_forms = ""
    if ld["status"] in OPEN_LEAD and can_edit(req):
        side_forms = ("""<div class="card"><h2>Status</h2><form method="post" action="/leads/%d/status">%s%s<button class="btn" type="submit">Update lead</button></form></div>
<div class="card"><h2>Disqualify</h2><form method="post" action="/leads/%d/disqualify">%s<button class="btn danger" type="submit">Disqualify lead</button></form></div>""" % (
            ld["id"], select("Lead status", "status", OPEN_LEAD, ld["status"], fid="ls_status"), select("Lead rating", "rating", RATINGS, ld["rating"] or "", fid="ls_rating"),
            ld["id"], select("Disqualify reason", "reason", DISQUALIFY_REASONS, "", blank="Choose a reason", fid="ls_reason")))
    task_rows = "".join('<li>%s <span class="muted">due %s</span> %s</li>' % (esc(t["subject"]), esc(fdate(t["due"])), esc(t["status"])) for t in tasks)
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/leads">Leads</a></div><h1>%s</h1><div class="sub">%s at %s | %s %s | %s</div></div><div class="actions">%s</div></div>
%s%s<div class="cols-r"><div>
<div class="card"><h2>What they asked</h2><p class="quote">%s</p><div class="muted" style="font-size:13px">%s, received %s</div></div>
%s<div class="card"><h2>Activity</h2>%s</div></div>
<div><div class="card"><h2>Details</h2><table class="kv"><tr><th>Email</th><td>%s</td></tr><tr><th>Phone</th><td>%s</td></tr><tr><th>Company</th><td>%s</td></tr>
<tr><th>City</th><td>%s</td></tr><tr><th>Employees</th><td>%s</td></tr><tr><th>Interest</th><td>%s</td></tr><tr><th>Estimated value</th><td>%s</td></tr>
<tr><th>Owner</th><td>%s</td></tr><tr><th>Created</th><td>%s</td></tr><tr><th>Last activity</th><td>%s</td></tr></table></div>
%s<div class="card"><h2>Follow-up tasks</h2>%s<a class="btn small" href="/tasks/new?lead=%d">New task</a></div></div></div>""" % (
        esc(nm), esc(ld["title"] or ""), esc(ld["company"]), lead_badge(ld["status"]), rating_badge(ld["rating"]), esc(ld["source"] or ""), "".join(acts_btns),
        conv, dup_html, esc(ld["notes"] or ""), esc(ld["source"] or ""), esc(fdatetime(ld["created"])), work, timeline(db, acts),
        ('<a href="mailto:%s">%s</a>' % (esc(ld["email"]), esc(ld["email"]))) if ld["email"] else "", esc(ld["phone"] or ""), esc(ld["company"]),
        esc(", ".join(x for x in (ld["city"], ld["state"]) if x)), ld["employees"] or "", esc(ld["interest"] or ""), usd(ld["est_value"]) if ld["est_value"] else "",
        esc(who(db, ld["owner_id"]) or "Unassigned"), esc(fdatetime(ld["created"])), esc(fdatetime(ld["last_activity"])) or "None", side_forms,
        ('<ul class="plain">%s</ul>' % task_rows) if task_rows else '<p class="muted">No tasks.</p>', ld["id"])
    return page(req, nm, body, active="leads")


@app.post("/leads/<int:lid>/activity")
def lead_activity(req, lid):
    db = req.db
    ld = _lead(req, lid)
    typ, subj = req.field("type"), req.field("subject")
    d = parse_date(req.field("date")) or today(db)
    errs = []
    if typ not in ACT_TYPES:
        errs.append("Choose the activity type.")
    if not subj:
        errs.append("Enter a subject for the activity.")
    tm = None
    if req.field("time"):
        try:
            tm = dt.time.fromisoformat(req.field("time")[:5])
        except ValueError:
            errs.append("Enter the time as 14:30.")
    if errs:
        for e in errs:
            req.flash("error", e)
        return redirect("/leads/%d" % ld["id"])
    at = (now(db) if d == today(db) else dt.datetime.combine(d, dt.time(12, 0))) if tm is None else dt.datetime.combine(d, tm)
    outcome = req.field("outcome") if typ == "Call" and req.field("outcome") in ("Connected", "Left voicemail", "No answer") else None
    aid = db.insert("activities", {"type": typ, "subject": subj[:200], "body": req.field("body") or None, "at": at.replace(microsecond=0).isoformat(),
                                   "duration_min": None, "outcome": outcome, "user_id": req.account["id"], "account_id": None, "contact_id": None,
                                   "deal_id": None, "created": now_iso(db), "lead_id": ld["id"]})
    upd = {"last_activity": at.replace(microsecond=0).isoformat(), "updated": now_iso(db)}
    if ld["status"] == "New":
        upd["status"] = "Working"
    db.update("leads", {"id": ld["id"]}, upd)
    db.log(actor(req), "activity.logged", "activities", aid, {"type": typ, "subject": subj, "lead_id": ld["id"], "at": upd["last_activity"]})
    if upd.get("status"):
        db.log(actor(req), "lead.status_changed", "leads", ld["id"], {"from": "New", "to": "Working"})
    req.flash("ok", "Logged the %s “%s”.%s" % (typ.lower(), subj, " The lead is now Working." if upd.get("status") else ""))
    return redirect("/leads/%d" % ld["id"])


@app.post("/leads/<int:lid>/status")
def lead_status(req, lid):
    db = req.db
    ld = _lead(req, lid)
    st, rating = req.field("status"), req.field("rating")
    if ld["status"] not in OPEN_LEAD or st not in OPEN_LEAD or (rating and rating not in RATINGS):
        req.flash("error", "Choose a status of New, Working or Nurturing.")
        return redirect("/leads/%d" % ld["id"])
    db.update("leads", {"id": ld["id"]}, {"status": st, "rating": rating or ld["rating"], "updated": now_iso(db)})
    db.log(actor(req), "lead.status_changed", "leads", ld["id"], {"from": ld["status"], "to": st, "rating": rating or ld["rating"]})
    req.flash("ok", "Updated the lead: %s, %s." % (st, rating or ld["rating"]))
    return redirect("/leads/%d" % ld["id"])


@app.post("/leads/<int:lid>/disqualify")
def lead_disqualify(req, lid):
    db = req.db
    ld = _lead(req, lid)
    reason = req.field("reason")
    if ld["status"] not in OPEN_LEAD:
        req.flash("error", "This lead is already %s." % ld["status"].lower())
    elif reason not in DISQUALIFY_REASONS:
        req.flash("error", "Choose a reason before disqualifying the lead.")
    else:
        db.update("leads", {"id": ld["id"]}, {"status": "Disqualified", "disqualified_reason": reason, "updated": now_iso(db)})
        db.log(actor(req), "lead.disqualified", "leads", ld["id"], {"from": ld["status"], "reason": reason})
        req.flash("ok", "Disqualified %s %s: %s." % (ld["first"], ld["last"], reason))
    return redirect("/leads/%d" % ld["id"])


# section: create and edit
LEAD_FIELDS = ("first", "last", "company", "title", "email", "phone", "city", "state", "employees", "source", "status", "rating", "owner_id",
               "interest", "est_value", "notes")


def _lead_form(req, ld, v, errs, action, title):
    db = req.db
    g = lambda k: v.get(k, "" if ld is None or ld.get(k) is None else str(ld[k]))
    body = """<div class="pagehead"><h1>%s</h1></div><form method="post" action="%s"><div class="card" style="max-width:900px">
<div class="form-row">%s%s</div><div class="form-row">%s%s</div><div class="form-row">%s%s</div><div class="form-row3">%s%s%s</div>
<div class="form-row3">%s%s%s</div><div class="form-row3">%s%s%s</div>%s
<div class="actions"><button class="btn primary" type="submit">Save lead</button><a class="btn" href="%s">Cancel</a></div></div></form>""" % (
        esc(title), esc(action), field("First name", "first", g("first"), required=True, error=errs.get("first")),
        field("Last name", "last", g("last"), required=True, error=errs.get("last")),
        field("Company", "company", g("company"), required=True, error=errs.get("company")), field("Title", "title", g("title")),
        field("Email", "email", g("email"), type_="email", error=errs.get("email")), field("Phone", "phone", g("phone"), error=errs.get("phone")),
        field("City", "city", g("city")), field("State", "state", g("state"), maxlength="2", error=errs.get("state")),
        field("Employees", "employees", g("employees"), type_="number", min="1", error=errs.get("employees")),
        select("Lead source", "source", LEAD_SOURCES, g("source") or "Website form", required=True, error=errs.get("source")),
        select("Lead status", "status", OPEN_LEAD, g("status") or "New", required=True, error=errs.get("status")),
        select("Lead rating", "rating", RATINGS, g("rating") or "Warm"),
        select("Owner", "owner_id", [(u["id"], u["name"]) for u in sellers(db)], g("owner_id"), blank="Unassigned"),
        select("Interest", "interest", DEAL_TYPES, g("interest"), blank="Not known yet"),
        field("Estimated value", "est_value", g("est_value"), error=errs.get("est_value"), placeholder="$"),
        textarea("Notes", "notes", g("notes"), rows=4), "/leads/%d" % ld["id"] if ld else "/leads")
    return page(req, title, body, active="leads")


def _lead_validate(req):
    db = req.db
    v = {k: req.field(k) for k in LEAD_FIELDS}
    errs = {}
    for k, m in (("first", "Enter a first name."), ("last", "Enter a last name."), ("company", "Enter the company.")):
        if not v[k]:
            errs[k] = m
    if v["email"] and ("@" not in v["email"] or "." not in v["email"].split("@")[-1]):
        errs["email"] = "Enter a valid email address."
    if v["state"] and (len(v["state"]) != 2 or not v["state"].isalpha()):
        errs["state"] = "Use the two-letter state code, for example OR."
    if v["employees"]:
        try:
            if int(v["employees"]) < 1:
                raise ValueError
        except ValueError:
            errs["employees"] = "Enter a whole number."
    if v["est_value"] and parse_usd(v["est_value"]) is None:
        errs["est_value"] = "Enter an amount in dollars."
    if v["source"] not in LEAD_SOURCES:
        errs["source"] = "Choose a source."
    if v["status"] not in OPEN_LEAD:
        errs["status"] = "Choose a status."
    if v["owner_id"] and not db.q1("SELECT id FROM users WHERE id = ?", (v["owner_id"],)):
        v["owner_id"] = ""
    return v, errs


def _lead_values(v):
    return {"first": v["first"], "last": v["last"], "company": v["company"], "title": v["title"] or None, "email": v["email"] or None,
            "phone": v["phone"] or None, "city": v["city"] or None, "state": v["state"].upper() or None,
            "employees": int(v["employees"]) if v["employees"] else None, "source": v["source"], "status": v["status"],
            "rating": v["rating"] if v["rating"] in RATINGS else "Warm", "owner_id": int(v["owner_id"]) if v["owner_id"] else None,
            "interest": v["interest"] if v["interest"] in DEAL_TYPES else None, "est_value": parse_usd(v["est_value"]) if v["est_value"] else None,
            "notes": v["notes"] or None}


@app.get("/leads/new")
def lead_new(req):
    return _lead_form(req, None, {"owner_id": str(req.account["id"])} if req.account["role"] == "Sales" else {}, {}, "/leads/new", "New lead")


@app.post("/leads/new")
def lead_new_post(req):
    db = req.db
    v, errs = _lead_validate(req)
    if errs:
        return _lead_form(req, None, v, errs, "/leads/new", "New lead")
    row = _lead_values(v)
    row.update(created=now_iso(db), updated=now_iso(db))
    lid = db.insert("leads", row)
    db.log(actor(req), "lead.created", "leads", lid, {"name": "%s %s" % (v["first"], v["last"]), "company": v["company"], "source": v["source"]})
    req.flash("ok", "Created the lead %s %s." % (v["first"], v["last"]))
    return redirect("/leads/%d" % lid)


@app.get("/leads/<int:lid>/edit")
def lead_edit(req, lid):
    ld = _lead(req, lid)
    return _lead_form(req, ld, {}, {}, "/leads/%d/edit" % ld["id"], "Edit lead")


@app.post("/leads/<int:lid>/edit")
def lead_edit_post(req, lid):
    db = req.db
    ld = _lead(req, lid)
    if ld["status"] not in OPEN_LEAD:
        req.flash("error", "A %s lead cannot be edited." % ld["status"].lower())
        return redirect("/leads/%d" % ld["id"])
    v, errs = _lead_validate(req)
    if errs:
        return _lead_form(req, ld, v, errs, "/leads/%d/edit" % ld["id"], "Edit lead")
    row = _lead_values(v)
    changed = {k: {"from": ld[k], "to": row[k]} for k in row if ld.get(k) != row[k]}
    row["updated"] = now_iso(db)
    db.update("leads", {"id": ld["id"]}, row)
    db.log(actor(req), "lead.updated", "leads", ld["id"], {"changed": changed})
    req.flash("ok", "Saved the lead.")
    return redirect("/leads/%d" % ld["id"])


# section: convert
def _convert_form(req, ld, v, errs):
    db = req.db
    accs = [(a["id"], a["name"]) for a in db.q("SELECT id, name FROM accounts ORDER BY name COLLATE NOCASE")]
    match = db.q1("SELECT id FROM accounts WHERE LOWER(name) = LOWER(?)", (ld["company"],))
    mode = v.get("account_mode") or ("existing" if match else "new")
    close = today(db) + dt.timedelta(days=60)
    while close.weekday() >= 5:
        close += dt.timedelta(days=1)
    interest = (ld["interest"] or "Office fit-out")
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/leads/%d">%s %s</a></div><h1>Convert lead</h1>
<div class="sub">Creates the contact, adds it to an account and, if you want, opens a deal. The lead's activity moves to the contact.</div></div></div>
<form method="post" action="/leads/%d/convert"><div class="card" style="max-width:900px"><h2>Account</h2>%s%s%s
<h2>Contact</h2><p>%s %s, %s, %s</p>
<h2>Deal</h2>%s<div class="form-row">%s%s</div><div class="form-row3">%s%s%s</div>
<h2>Owner</h2>%s
<div class="actions"><button class="btn primary" type="submit">Convert lead</button><a class="btn" href="/leads/%d">Cancel</a></div></div></form>""" % (
        ld["id"], esc(ld["first"]), esc(ld["last"]), ld["id"],
        radios("Account", "account_mode", [("new", "Create a new account named %s" % ld["company"]), ("existing", "Add to an existing account")], mode),
        select("Existing account", "account_id", accs, v.get("account_id") or (str(match["id"]) if match else ""), blank="Choose an account", error=errs.get("account_id")),
        ('<div class="field-error">%s</div>' % esc(errs["account_mode"])) if errs.get("account_mode") else "",
        esc(ld["first"]), esc(ld["last"]), esc(ld["title"] or "no title"), esc(ld["email"] or "no email"),
        checkbox("Create a deal for this lead", "create_deal", v.get("create_deal", "1") == "1"),
        field("Deal name", "deal_name", v.get("deal_name", "%s, %s" % (ld["company"], interest.lower())), error=errs.get("deal_name")),
        field("Amount", "amount", v.get("amount", str(ld["est_value"] or "")), error=errs.get("amount"), placeholder="$"),
        field("Close date", "close_date", v.get("close_date", close.isoformat()), type_="date", error=errs.get("close_date")),
        select("Stage", "stage", OPEN_STAGES[:2], v.get("stage", "Qualified")),
        select("Deal type", "type", DEAL_TYPES, v.get("type", interest if interest in DEAL_TYPES else "Office fit-out")),
        select("Owner", "owner_id", [(u["id"], u["name"]) for u in sellers(db)], v.get("owner_id", str(ld["owner_id"] or req.account["id"])), error=errs.get("owner_id")),
        ld["id"])
    return page(req, "Convert lead", body, active="leads")


@app.get("/leads/<int:lid>/convert")
def lead_convert(req, lid):
    ld = _lead(req, lid)
    if ld["status"] not in OPEN_LEAD:
        req.flash("error", "This lead is already %s." % ld["status"].lower())
        return redirect("/leads/%d" % ld["id"])
    return _convert_form(req, ld, {}, {})


@app.post("/leads/<int:lid>/convert")
def lead_convert_post(req, lid):
    db = req.db
    ld = _lead(req, lid)
    if ld["status"] not in OPEN_LEAD:
        req.flash("error", "This lead is already %s." % ld["status"].lower())
        return redirect("/leads/%d" % ld["id"])
    v = {k: req.field(k) for k in ("account_mode", "account_id", "deal_name", "amount", "close_date", "stage", "type", "owner_id")}
    v["create_deal"] = "1" if req.field("create_deal") else "0"
    errs = {}
    acc = None
    if v["account_mode"] == "existing":
        acc = db.q1("SELECT * FROM accounts WHERE id = ?", (v["account_id"] or 0,))
        if not acc:
            errs["account_id"] = "Choose the existing account."
    elif v["account_mode"] != "new":
        errs["account_mode"] = "Choose whether to create an account or use an existing one."
    elif db.q1("SELECT id FROM accounts WHERE LOWER(name) = LOWER(?)", (ld["company"],)):
        errs["account_mode"] = "An account named %s already exists. Choose Add to an existing account." % ld["company"]
    owner = db.q1("SELECT * FROM users WHERE id = ? AND role IN ('Sales', 'Manager')", (v["owner_id"] or 0,))
    if not owner:
        errs["owner_id"] = "Choose the owner."
    amount = close = None
    if v["create_deal"] == "1":
        if not v["deal_name"]:
            errs["deal_name"] = "Name the deal."
        elif db.q1("SELECT id FROM deals WHERE LOWER(name) = LOWER(?)", (v["deal_name"],)):
            errs["deal_name"] = "A deal with this name already exists."
        amount = parse_usd(v["amount"])
        if amount is None or amount <= 0:
            errs["amount"] = "Enter the deal amount in dollars."
        close = parse_date(v["close_date"])
        if not close:
            errs["close_date"] = "Enter the expected close date."
        elif close < today(db):
            errs["close_date"] = "An open deal cannot close in the past."
        if v["stage"] not in OPEN_STAGES[:2]:
            v["stage"] = "Qualified"
        if v["type"] not in DEAL_TYPES:
            v["type"] = "Office fit-out"
    if errs:
        return _convert_form(req, ld, v, errs)
    ts = now_iso(db)
    me = actor(req)
    with db.transaction():
        if acc is None:
            terr = territory_for(db, ld["city"], ld["state"])
            aid = db.insert("accounts", {"name": ld["company"], "type": "Prospect", "industry": None, "website": (ld["email"] or "@").split("@")[-1] or None,
                                         "phone": ld["phone"], "street": None, "city": ld["city"], "state": ld["state"], "zip": None,
                                         "employees": ld["employees"], "sq_ft": None, "owner_id": owner["id"], "territory": terr,
                                         "source": SOURCE_TO_ACCOUNT.get(ld["source"], "Website"), "created": ts, "updated": ts,
                                         "description": "Converted from a lead (%s)." % (ld["source"] or "unknown source"), "tags": "[]", "parent_id": None})
            acc = db.q1("SELECT * FROM accounts WHERE id = ?", (aid,))
            db.log(me, "account.created", "accounts", aid, {"name": acc["name"], "from_lead": ld["id"]})
        con = db.q1("SELECT * FROM contacts WHERE account_id = ? AND LOWER(IFNULL(email, '')) = LOWER(?) AND email IS NOT NULL", (acc["id"], ld["email"] or ""))
        if con is None:
            primary = 0 if db.q1("SELECT 1 FROM contacts WHERE account_id = ? AND is_primary = 1", (acc["id"],)) else 1
            cid = db.insert("contacts", {"account_id": acc["id"], "first": ld["first"], "last": ld["last"], "title": ld["title"], "email": ld["email"],
                                         "phone": ld["phone"], "mobile": None, "is_primary": primary, "owner_id": owner["id"], "created": ts, "updated": ts,
                                         "notes": ld["notes"], "do_not_email": 0, "linked_role": None})
            con = db.q1("SELECT * FROM contacts WHERE id = ?", (cid,))
            db.log(me, "contact.created", "contacts", cid, {"name": "%s %s" % (ld["first"], ld["last"]), "account": acc["name"], "from_lead": ld["id"]})
        deal_id = None
        if v["create_deal"] == "1":
            prob = db.val("SELECT probability FROM stages WHERE name = ?", (v["stage"],), 10)
            deal_id = db.insert("deals", {"name": v["deal_name"], "account_id": acc["id"], "contact_id": con["id"], "owner_id": owner["id"], "stage": v["stage"],
                                          "amount": amount, "probability": prob, "close_date": close.isoformat(), "type": v["type"],
                                          "source": SOURCE_TO_ACCOUNT.get(ld["source"], "Website"), "next_step": "Book a discovery call", "created": ts, "updated": ts,
                                          "closed_at": None, "lost_reason": None, "competitor": None, "headcount": ld["employees"], "sq_ft": None,
                                          "description": ld["notes"]})
            db.insert("stage_history", {"deal_id": deal_id, "from_stage": None, "to_stage": v["stage"], "changed_at": ts, "user_id": req.account["id"]})
            db.log(me, "deal.created", "deals", deal_id, {"name": v["deal_name"], "amount": amount, "stage": v["stage"], "from_lead": ld["id"]})
        db.ex("UPDATE activities SET account_id = ?, contact_id = ? WHERE lead_id = ?", (acc["id"], con["id"], ld["id"]))
        db.ex("UPDATE tasks SET account_id = ?, contact_id = ?, deal_id = IFNULL(deal_id, ?) WHERE lead_id = ?", (acc["id"], con["id"], deal_id, ld["id"]))
        db.update("leads", {"id": ld["id"]}, {"status": "Converted", "converted_at": ts, "updated": ts, "account_id": acc["id"], "contact_id": con["id"],
                                             "deal_id": deal_id, "owner_id": owner["id"]})
    db.log(me, "lead.converted", "leads", ld["id"], {"account_id": acc["id"], "account": acc["name"], "contact_id": con["id"], "deal_id": deal_id,
                                                    "new_account": v["account_mode"] == "new"})
    req.flash("ok", "Converted %s %s: %s%s." % (ld["first"], ld["last"], acc["name"], (", with the deal " + v["deal_name"]) if deal_id else ""))
    return redirect("/deals/%d" % deal_id if deal_id else "/accounts/%d" % acc["id"])
