# Quoralis CRM daily work: activities (log and list), tasks (list, add, complete) and the week calendar
"""Activities, tasks and the calendar.

Plain words: everything a salesperson logs (calls, emails, meetings, site visits, notes), the to-do list with what
is overdue, due today and coming up, and a week view of meetings and tasks.
"""
import datetime as dt

from sitekit.app import redirect, not_found, download
from sitekit.html import esc, fdate, fdatetime, ftime, field, textarea, select, pager, paginate, csv_bytes, plural, parse_date
import admin
from core import (app, page, usd, users, sellers, user, avatar, who, timeline, today, now, now_iso, actor, ACT_TYPES)

PRIOS = ("High", "Normal", "Low")


# section: activities
def _act_filter(req):
    where, args = [], []
    if req.arg("type"):
        where.append("x.type = ?")
        args.append(req.arg("type"))
    if req.arg("owner"):
        where.append("x.user_id = ?")
        args.append(req.arg("owner"))
    if req.arg("account"):
        where.append("x.account_id = ?")
        args.append(req.arg("account"))
    d1, d2 = parse_date(req.arg("from")), parse_date(req.arg("to"))
    if d1:
        where.append("x.at >= ?")
        args.append(d1.isoformat())
    if d2:
        where.append("x.at < ?")
        args.append((d2 + dt.timedelta(days=1)).isoformat())
    if req.arg("q"):
        t = "%" + req.arg("q").lower() + "%"
        where.append("(LOWER(x.subject) LIKE ? OR LOWER(x.body) LIKE ? OR LOWER(a.name) LIKE ?)")
        args += [t, t, t]
    when = req.arg("when")
    if when == "upcoming":
        where.append("x.at > ?")
        args.append(now_iso(req.db))
    elif when != "all":
        where.append("x.at <= ?")
        args.append(now_iso(req.db))
    return (" WHERE " + " AND ".join(where)) if where else "", args


@app.get("/activities")
def activities(req):
    db = req.db
    wsql, args = _act_filter(req)
    frm = " FROM activities x LEFT JOIN accounts a ON a.id = x.account_id"
    total = db.val("SELECT COUNT(*)" + frm + wsql, args, 0)
    per = 30
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    order = "x.at ASC" if req.arg("when") == "upcoming" else "x.at DESC"
    rows = db.q("SELECT x.*, a.name AS account" + frm + wsql + " ORDER BY " + order + ", x.id DESC LIMIT ? OFFSET ?", args + [per, off])
    trs = "".join('<tr><td>%s</td><td><span class="pill">%s</span></td><td><strong>%s</strong><div class="muted" style="font-size:12.5px">%s</div></td><td>%s</td><td>%s</td><td>%s %s</td></tr>' % (
        esc(fdatetime(r["at"])), esc(r["type"]), esc(r["subject"]), esc((r["body"] or "")[:140]), ('<a href="/accounts/%d">%s</a>' % (r["account_id"], esc(r["account"]))) if r["account_id"] else "",
        ('<a href="/deals/%d">Deal</a>' % r["deal_id"]) if r["deal_id"] else "", avatar(user(db, r["user_id"]), True), esc(who(db, r["user_id"]))) for r in rows)
    exp = "/activities/export.csv" + (("?" + req.query_string) if req.query_string else "")
    w = req.arg("when")
    tabs = '<div class="tabs"><a href="/activities"%s>Logged</a><a href="/activities?when=upcoming"%s>Upcoming</a><a href="/activities?when=all"%s>All</a></div>' % (
        ' class="on"' if not w else "", ' class="on"' if w == "upcoming" else "", ' class="on"' if w == "all" else "")
    body = """<div class="pagehead"><div><h1>Activities</h1><div class="sub">%s</div></div><div class="actions"><a class="btn" href="%s">Export CSV</a><a class="btn primary" href="/activities/new">Log activity</a></div></div>%s
<form class="filterbar" method="get" action="/activities"><input type="hidden" name="when" value="%s">%s%s%s%s%s<div class="field"><button class="btn primary" type="submit">Apply</button> <a href="/activities">Clear</a></div></form>
<div class="tablewrap"><table class="data"><thead><tr><th>When</th><th>Type</th><th>Subject</th><th>Account</th><th></th><th>By</th></tr></thead><tbody>%s</tbody></table></div>%s""" % (
        plural(total, "activity", "activities"), esc(exp), tabs, esc(w), field("Search activities", "q", req.arg("q")), select("Type", "type", ACT_TYPES, req.arg("type"), blank="Any type"),
        select("By", "owner", [(u["id"], u["name"]) for u in users(db)], req.arg("owner"), blank="Anyone"), field("From", "from", req.arg("from"), type_="date"),
        field("To", "to", req.arg("to"), type_="date"), trs or '<tr><td colspan="6" class="muted">Nothing matches.</td></tr>', pager(req, pg, pages, total, per, "activities"))
    return page(req, "Activities", body, active="activities")


@app.get("/activities/export.csv")
def activities_csv(req):
    db = req.db
    wsql, args = _act_filter(req)
    rows = db.q("SELECT x.*, a.name AS account FROM activities x LEFT JOIN accounts a ON a.id = x.account_id" + wsql + " ORDER BY x.at DESC", args)
    out = [[r["id"], r["at"], r["type"], r["subject"], r["body"] or "", r["outcome"] or "", r["duration_min"] or "", r["account"] or "", r["deal_id"] or "", who(db, r["user_id"])] for r in rows]
    db.log(actor(req), "activities.exported", "activities", None, {"rows": len(out), "query": req.query_string})
    return download(csv_bytes(["Activity ID", "When", "Type", "Subject", "Notes", "Outcome", "Minutes", "Account", "Deal ID", "By"], out),
                    "text/csv; charset=utf-8", "activities-%s.csv" % today(db).isoformat())


def _act_form(req, v, errs):
    db = req.db
    accs = [(a["id"], a["name"]) for a in db.q("SELECT id, name FROM accounts ORDER BY name COLLATE NOCASE")]
    acc = v.get("account_id") or req.arg("account")
    con = v.get("contact_id") or req.arg("contact")
    if con and not acc:
        acc = str(db.val("SELECT account_id FROM contacts WHERE id = ?", (con,), "") or "")
    cons = [(c["id"], "%s %s" % (c["first"], c["last"])) for c in db.q("SELECT id, first, last FROM contacts WHERE account_id = ? ORDER BY last", (acc or 0,))]
    deals = [(d["id"], d["name"]) for d in db.q("SELECT id, name FROM deals WHERE account_id = ? ORDER BY created DESC", (acc or 0,))]
    body = """<div class="pagehead"><h1>Log activity</h1></div><form method="post" action="/activities/new"><input type="hidden" name="next" value="%s"><div class="card" style="max-width:860px">
<div class="form-row3">%s%s%s</div>%s%s<div class="form-row3">%s%s%s</div><div class="form-row">%s%s</div>
<div class="actions"><button class="btn primary" type="submit">Save activity</button><a class="btn" href="/activities">Cancel</a></div></div></form>""" % (
        esc(v.get("next", "")), select("Type", "type", ACT_TYPES, v.get("type", "Call"), required=True, error=errs.get("type")),
        field("Date", "date", v.get("date", today(db).isoformat()), type_="date", required=True, error=errs.get("date")),
        field("Time", "time", v.get("time", ""), type_="time", error=errs.get("time"), hint="Leave empty for now"),
        field("Subject", "subject", v.get("subject", ""), required=True, error=errs.get("subject")), textarea("Notes", "body", v.get("body", ""), rows=4),
        select("Account", "account_id", accs, acc, required=True, blank="Choose an account", error=errs.get("account_id")),
        select("Contact", "contact_id", cons, con, blank="No contact" if cons else "Choose the account first"),
        select("Deal", "deal_id", deals, v.get("deal_id", req.arg("deal")), blank="No deal" if deals else "Choose the account first"),
        select("Outcome", "outcome", ["Connected", "Left voicemail", "No answer"], v.get("outcome", ""), blank="Not a call"),
        field("Duration (minutes)", "duration", v.get("duration", ""), type_="number", min="1", error=errs.get("duration")))
    return page(req, "Log activity", body, active="activities")


@app.get("/activities/new")
def activity_new(req):
    return _act_form(req, {}, {})


@app.post("/activities/new")
def activity_new_post(req):
    db = req.db
    v = {k: req.field(k) for k in ("type", "date", "time", "subject", "body", "account_id", "contact_id", "deal_id", "outcome", "duration", "next")}
    errs = {}
    if v["type"] not in ACT_TYPES:
        errs["type"] = "Choose a type."
    d = parse_date(v["date"])
    if not d:
        errs["date"] = "Enter a date."
    tm = None
    if v["time"]:
        try:
            tm = dt.time.fromisoformat(v["time"][:5])
        except ValueError:
            errs["time"] = "Enter a time such as 14:30."
    if not v["subject"]:
        errs["subject"] = "Enter a subject."
    deal = db.q1("SELECT * FROM deals WHERE id = ?", (v["deal_id"],)) if v["deal_id"] else None
    if deal and not v["account_id"]:
        v["account_id"] = str(deal["account_id"])
    if not v["account_id"] or not db.q1("SELECT id FROM accounts WHERE id = ?", (v["account_id"],)):
        errs["account_id"] = "Choose the account."
    if v["duration"]:
        try:
            if int(v["duration"]) < 1:
                raise ValueError
        except ValueError:
            errs["duration"] = "Enter minutes as a whole number."
    if errs:
        if v["next"].startswith("/deals/") and deal:
            for k, m in errs.items():
                req.flash("error", m)
            return redirect(v["next"])
        return _act_form(req, v, errs)
    if tm is None:
        at = now(db) if d == today(db) else dt.datetime.combine(d, dt.time(12, 0))
    else:
        at = dt.datetime.combine(d, tm)
    if v["contact_id"] and not db.q1("SELECT id FROM contacts WHERE id = ? AND account_id = ?", (v["contact_id"], v["account_id"])):
        v["contact_id"] = ""
    if deal and str(deal["account_id"]) != v["account_id"]:
        deal = None
    row = {"type": v["type"], "subject": v["subject"][:200], "body": v["body"] or None, "at": at.replace(microsecond=0).isoformat(),
           "duration_min": int(v["duration"]) if v["duration"] else None, "outcome": v["outcome"] if v["type"] == "Call" and v["outcome"] else None,
           "user_id": req.account["id"], "account_id": int(v["account_id"]), "contact_id": int(v["contact_id"]) if v["contact_id"] else None,
           "deal_id": deal["id"] if deal else None, "created": now_iso(db)}
    aid = db.insert("activities", row)
    if deal:
        db.ex("UPDATE deals SET updated = ? WHERE id = ?", (now_iso(db), deal["id"]))
    db.log(actor(req), "activity.logged", "activities", aid, {"type": row["type"], "subject": row["subject"], "deal_id": row["deal_id"], "account_id": row["account_id"], "at": row["at"]})
    req.flash("ok", "Logged the %s “%s”." % (row["type"].lower(), row["subject"]))
    nxt = v["next"] if v["next"].startswith("/") else ("/deals/%d" % deal["id"] if deal else "/accounts/%s" % v["account_id"])
    return redirect(nxt)


# section: tasks
@app.get("/tasks")
def tasks(req):
    db = req.db
    view = req.arg("view") or "open"
    owner = req.arg("owner") or str(req.account["id"])
    td = today(db).isoformat()
    where, args = [], []
    if owner != "all":
        where.append("t.user_id = ?")
        args.append(owner)
    if view == "overdue":
        where.append("t.status = 'Open' AND t.due < ?")
        args.append(td)
    elif view == "today":
        where.append("t.status = 'Open' AND t.due = ?")
        args.append(td)
    elif view == "upcoming":
        where.append("t.status = 'Open' AND t.due > ?")
        args.append(td)
    elif view == "completed":
        where.append("t.status = 'Completed'")
    else:
        where.append("t.status = 'Open'")
    wsql = " WHERE " + " AND ".join(where)
    frm = " FROM tasks t LEFT JOIN accounts a ON a.id = t.account_id LEFT JOIN deals d ON d.id = t.deal_id"
    total = db.val("SELECT COUNT(*)" + frm + wsql, args, 0)
    per = 30
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    order = "t.completed_at DESC" if view == "completed" else "t.due, CASE t.priority WHEN 'High' THEN 0 WHEN 'Normal' THEN 1 ELSE 2 END, t.id"
    rows = db.q("SELECT t.*, a.name AS account, d.name AS deal" + frm + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?", args + [per, off])
    trs = []
    for t in rows:
        act = ""
        if t["status"] == "Open":
            act = '<form class="inline-form" method="post" action="/tasks/%d/complete"><input type="hidden" name="next" value="%s"><button class="btn small" type="submit">Complete</button></form>' % (t["id"], esc(req.raw_path))
        else:
            act = '<form class="inline-form" method="post" action="/tasks/%d/reopen"><input type="hidden" name="next" value="%s"><button class="btn small" type="submit">Reopen</button></form>' % (t["id"], esc(req.raw_path))
        sel = ('<input type="checkbox" form="tbulk" name="ids" value="%d" id="tsel_%d" aria-label="Select %s">' % (t["id"], t["id"], esc(t["subject"]))) if t["status"] == "Open" else ""
        trs.append('<tr><td>%s</td><td><strong>%s</strong>%s</td><td%s>%s</td><td class="prio-%s">%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
            sel, esc(t["subject"]), ('<div class="muted" style="font-size:12.5px">%s</div>' % esc(t["notes"])) if t["notes"] else "",
            ' class="overdue"' if t["status"] == "Open" and t["due"] < td else "", esc(fdate(t["due"])), esc(t["priority"]), esc(t["priority"]),
            ('<a href="/accounts/%d">%s</a>' % (t["account_id"], esc(t["account"]))) if t["account_id"] else (
                ('<a href="/leads/%d">Lead</a>' % t["lead_id"]) if t.get("lead_id") else ""),
            ('<a href="/deals/%d">%s</a>' % (t["deal_id"], esc(t["deal"]))) if t["deal_id"] else "", esc(who(db, t["user_id"])), act))
    base = "/tasks?owner=%s" % owner
    counts = {k: db.val("SELECT COUNT(*) FROM tasks t WHERE t.status = 'Open'" + ("" if owner == "all" else " AND t.user_id = %d" % int(owner)) + c, (td,) if "?" in c else (), 0)
              for k, c in (("overdue", " AND t.due < ?"), ("today", " AND t.due = ?"), ("upcoming", " AND t.due > ?"), ("open", ""))}
    tabs = "".join('<a href="%s&amp;view=%s"%s>%s (%d)</a>' % (esc(base), k, ' class="on"' if view == k else "", lbl, counts[k]) for k, lbl in (
        ("open", "All open"), ("overdue", "Overdue"), ("today", "Due today"), ("upcoming", "Upcoming"))) + '<a href="%s&amp;view=completed"%s>Completed</a>' % (esc(base), ' class="on"' if view == "completed" else "")
    owners = [("all", "Everyone")] + [(str(u["id"]), u["name"]) for u in users(db)]
    body = """<div class="pagehead"><div><h1>Tasks</h1><div class="sub">%s</div></div><div class="actions"><a class="btn primary" href="/tasks/new">New task</a></div></div>
<form class="filterbar" method="get" action="/tasks"><input type="hidden" name="view" value="%s">%s<div class="field"><button class="btn primary" type="submit">Show</button></div></form>
<div class="tabs">%s</div>%s<div class="tablewrap"><table class="data"><thead><tr><th></th><th>Task</th><th>Due</th><th>Priority</th><th>Account</th><th>Deal</th><th>Assigned to</th><th></th></tr></thead><tbody>%s</tbody></table></div>%s""" % (
        plural(total, "task"), esc(view), select("Assigned to", "owner", owners, owner), tabs, admin.task_bulk_bar(req) if view != "completed" else "",
        "".join(trs) or '<tr><td colspan="8" class="muted">Nothing here.</td></tr>',
        pager(req, pg, pages, total, per, "tasks"))
    return page(req, "Tasks", body, active="tasks")


def _task_form(req, v, errs):
    db = req.db
    deal = db.q1("SELECT * FROM deals WHERE id = ?", (v.get("deal_id") or req.arg("deal") or 0,))
    accs = [(a["id"], a["name"]) for a in db.q("SELECT id, name FROM accounts ORDER BY name COLLATE NOCASE")]
    acc = v.get("account_id") or (str(deal["account_id"]) if deal else req.arg("account"))
    deals = [(d["id"], d["name"]) for d in db.q("SELECT id, name FROM deals WHERE account_id = ? ORDER BY created DESC", (acc or 0,))]
    lead_id = v.get("lead_id") or req.arg("lead")
    body = """<div class="pagehead"><h1>New task</h1></div><form method="post" action="/tasks/new"><input type="hidden" name="lead_id" value="%s"><div class="card" style="max-width:820px">%s<div class="form-row3">%s%s%s</div><div class="form-row">%s%s</div>%s
<div class="actions"><button class="btn primary" type="submit">Save task</button><a class="btn" href="/tasks">Cancel</a></div></div></form>""" % (
        esc(lead_id or ""), field("Subject", "subject", v.get("subject", ""), required=True, error=errs.get("subject")),
        field("Due date", "due", v.get("due", today(db).isoformat()), type_="date", required=True, error=errs.get("due")),
        select("Priority", "priority", PRIOS, v.get("priority", "Normal")), select("Assigned to", "user_id", [(u["id"], u["name"]) for u in users(db)], v.get("user_id", str(req.account["id"]))),
        select("Account", "account_id", accs, acc, blank="No account"), select("Deal", "deal_id", deals, v.get("deal_id", str(deal["id"]) if deal else ""), blank="No deal"),
        textarea("Notes", "notes", v.get("notes", ""), rows=3))
    return page(req, "New task", body, active="tasks")


@app.get("/tasks/new")
def task_new(req):
    return _task_form(req, {}, {})


@app.post("/tasks/new")
def task_new_post(req):
    db = req.db
    v = {k: req.field(k) for k in ("subject", "due", "priority", "user_id", "account_id", "deal_id", "notes", "lead_id")}
    errs = {}
    if not v["subject"]:
        errs["subject"] = "Say what needs doing."
    d = parse_date(v["due"])
    if not d:
        errs["due"] = "Enter a due date."
    elif d < today(db) - dt.timedelta(days=1):
        errs["due"] = "The due date cannot be in the past."
    if v["priority"] not in PRIOS:
        v["priority"] = "Normal"
    if not user(db, v["user_id"]):
        v["user_id"] = str(req.account["id"])
    deal = db.q1("SELECT * FROM deals WHERE id = ?", (v["deal_id"],)) if v["deal_id"] else None
    if deal:
        v["account_id"] = str(deal["account_id"])
    if errs:
        return _task_form(req, v, errs)
    lead = db.q1("SELECT id FROM leads WHERE id = ?", (req.field("lead_id") or 0,))
    tid = db.insert("tasks", {"subject": v["subject"][:200], "due": d.isoformat(), "priority": v["priority"], "status": "Open", "user_id": int(v["user_id"]),
                              "account_id": int(v["account_id"]) if v["account_id"] else None, "contact_id": None, "deal_id": deal["id"] if deal else None,
                              "notes": v["notes"] or None, "created": now_iso(db), "completed_at": None, "lead_id": lead["id"] if lead else None})
    db.log(actor(req), "task.created", "tasks", tid, {"subject": v["subject"], "due": d.isoformat(), "user_id": int(v["user_id"]), "deal_id": deal["id"] if deal else None})
    req.flash("ok", "Added the task “%s”, due %s." % (v["subject"], fdate(d)))
    return redirect("/deals/%d" % deal["id"] if deal else ("/leads/%d" % lead["id"] if lead else "/tasks"))


def _task(req, tid):
    try:
        t = req.db.q1("SELECT * FROM tasks WHERE id = ?", (int(tid),))
    except ValueError:
        t = None
    if not t:
        raise not_found()
    return t


@app.post("/tasks/<int:tid>/complete")
def task_complete(req, tid):
    db = req.db
    t = _task(req, tid)
    if t["status"] != "Completed":
        db.ex("UPDATE tasks SET status = 'Completed', completed_at = ? WHERE id = ?", (now_iso(db), t["id"]))
        db.log(actor(req), "task.completed", "tasks", t["id"], {"subject": t["subject"]})
        req.flash("ok", "Completed “%s”." % t["subject"])
    nxt = req.field("next")
    return redirect(nxt if nxt.startswith("/") else "/tasks")


@app.post("/tasks/<int:tid>/reopen")
def task_reopen(req, tid):
    db = req.db
    t = _task(req, tid)
    if t["status"] == "Completed":
        db.ex("UPDATE tasks SET status = 'Open', completed_at = NULL WHERE id = ?", (t["id"],))
        db.log(actor(req), "task.reopened", "tasks", t["id"], {"subject": t["subject"]})
        req.flash("ok", "Reopened “%s”." % t["subject"])
    nxt = req.field("next")
    return redirect(nxt if nxt.startswith("/") else "/tasks")


# section: calendar
@app.get("/calendar")
def calendar(req):
    db = req.db
    td = today(db)
    start = parse_date(req.arg("week")) or td
    start = start - dt.timedelta(days=start.weekday())
    owner = req.arg("owner") or str(req.account["id"])
    days = [start + dt.timedelta(days=i) for i in range(5)]
    cond, cargs = ("", []) if owner == "all" else (" AND x.user_id = ?", [owner])
    evs = db.q("SELECT x.*, a.name AS account FROM activities x LEFT JOIN accounts a ON a.id = x.account_id WHERE x.type IN ('Meeting', 'Site visit') AND x.at >= ? AND x.at < ?" + cond + " ORDER BY x.at",
               [start.isoformat(), (start + dt.timedelta(days=7)).isoformat()] + cargs)
    tcond, targs = ("", []) if owner == "all" else (" AND user_id = ?", [owner])
    tks = db.q("SELECT * FROM tasks WHERE status = 'Open' AND due >= ? AND due <= ?" + tcond + " ORDER BY due", [start.isoformat(), days[-1].isoformat()] + targs)
    cols = []
    for d in days:
        items = "".join('<div class="ev"><strong>%s</strong> %s<br>%s<br><span class="muted">%s</span></div>' % (
            esc(ftime(e["at"])), esc(e["subject"]), ('<a href="/accounts/%d">%s</a>' % (e["account_id"], esc(e["account"]))) if e["account_id"] else "", esc(who(db, e["user_id"])))
            for e in evs if e["at"][:10] == d.isoformat())
        items += "".join('<div class="ev task">Task: %s<br><span class="muted">%s</span></div>' % (esc(t["subject"]), esc(who(db, t["user_id"]))) for t in tks if t["due"] == d.isoformat())
        cols.append('<div class="day%s"><h3>%s</h3>%s</div>' % (" today" if d == td else "", esc(d.strftime("%a ") + fdate(d)), items or '<div class="muted">Nothing booked</div>'))
    owners = [("all", "Everyone")] + [(str(u["id"]), u["name"]) for u in users(db)]
    body = """<div class="pagehead"><div><h1>Calendar</h1><div class="sub">Week of %s</div></div><div class="actions"><a class="btn" href="/calendar?week=%s&amp;owner=%s">Previous week</a><a class="btn" href="/calendar?owner=%s">This week</a><a class="btn" href="/calendar?week=%s&amp;owner=%s">Next week</a></div></div>
<form class="filterbar" method="get" action="/calendar"><input type="hidden" name="week" value="%s">%s<div class="field"><button class="btn primary" type="submit">Show</button></div></form><div class="cal">%s</div>""" % (
        esc(fdate(start)), (start - dt.timedelta(days=7)).isoformat(), esc(owner), esc(owner), (start + dt.timedelta(days=7)).isoformat(), esc(owner), start.isoformat(),
        select("Calendar of", "owner", owners, owner), "".join(cols))
    return page(req, "Calendar", body, active="calendar")
