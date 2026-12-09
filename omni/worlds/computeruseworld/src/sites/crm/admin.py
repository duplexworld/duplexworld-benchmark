# Quoralis CRM bulk actions on deals and tasks, and the shared email templates under Settings
"""Doing one thing to many records, and the team's email templates.

Plain words: on the deals list a manager can tick several deals and give them a new owner, move them to a stage or
push their close date in one go; on the task list, complete or reassign several tasks at once. Settings also holds
the email templates salespeople start their emails from (with fields such as {first_name} filled in when used).
"""
from sitekit.app import redirect, not_found
from sitekit.html import esc, fdate, field, textarea, select, plural, parse_date
from core import app, page, sellers, users, who, today, now_iso, actor, can_edit, OPEN_STAGES
import deals as deals_mod

DEAL_BULK = [("owner", "Assign an owner"), ("stage", "Move to a stage"), ("close", "Change the close date")]
TASK_BULK = [("complete", "Complete"), ("reassign", "Reassign"), ("due", "Change the due date")]


def deal_bulk_bar(req):
    db = req.db
    if not can_edit(req):
        return ""
    return ('<form id="bulk" class="bulkbar" method="post" action="/deals/bulk"><input type="hidden" name="next" value="%s"><strong>With selected deals:</strong>%s%s%s%s'
            '<div class="field"><button class="btn" type="submit">Apply to selected</button></div></form>') % (
        esc(req.raw_path), select("Bulk action", "action", DEAL_BULK, "", blank="Choose an action", fid="bulk_action"),
        select("New owner", "owner_id", [(u["id"], u["name"]) for u in sellers(db)], "", blank="Choose a person", fid="bulk_owner"),
        select("New stage", "stage", OPEN_STAGES, "", blank="Choose a stage", fid="bulk_stage"),
        field("New close date", "close_date", "", type_="date", fid="bulk_close"))


@app.post("/deals/bulk")
def deals_bulk(req):
    db = req.db
    nxt = req.field("next") if req.field("next").startswith("/deals") else "/deals"
    ids = [int(x) for x in req.fields("ids") if x.isdigit()]
    action = req.field("action")
    if not ids:
        req.flash("error", "Select at least one deal with the check boxes.")
        return redirect(nxt)
    rows = db.q("SELECT * FROM deals WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)
    open_rows = [d for d in rows if d["stage"] in OPEN_STAGES]
    skipped = len(rows) - len(open_rows)
    if not open_rows:
        req.flash("error", "Closed deals cannot be changed in bulk. Reopen a deal from its page first.")
        return redirect(nxt)
    me = actor(req)
    if action == "owner":
        u = db.q1("SELECT * FROM users WHERE id = ? AND role IN ('Sales', 'Manager')", (req.field("owner_id") or 0,))
        if not u:
            req.flash("error", "Choose the new owner.")
            return redirect(nxt)
        for d in open_rows:
            db.update("deals", {"id": d["id"]}, {"owner_id": u["id"], "updated": now_iso(db)})
            db.log(me, "deal.updated", "deals", d["id"], {"changed": {"owner_id": {"from": d["owner_id"], "to": u["id"]}}, "bulk": True})
        msg = "Gave %s to %s." % (plural(len(open_rows), "deal"), u["name"])
    elif action == "stage":
        st = req.field("stage")
        if st not in OPEN_STAGES:
            req.flash("error", "Choose an open stage. To win or lose a deal, open it.")
            return redirect(nxt)
        n = 0
        for d in open_rows:
            if d["stage"] != st:
                deals_mod.set_stage(db, d, st, req.account)
                n += 1
        msg = "Moved %s to %s." % (plural(n, "deal"), st)
    elif action == "close":
        nd = parse_date(req.field("close_date"))
        if not nd:
            req.flash("error", "Enter the new close date.")
            return redirect(nxt)
        if nd < today(db):
            req.flash("error", "An open deal cannot close in the past.")
            return redirect(nxt)
        for d in open_rows:
            db.update("deals", {"id": d["id"]}, {"close_date": nd.isoformat(), "updated": now_iso(db)})
            db.log(me, "deal.updated", "deals", d["id"], {"changed": {"close_date": {"from": d["close_date"], "to": nd.isoformat()}}, "bulk": True})
        msg = "Set the close date of %s to %s." % (plural(len(open_rows), "deal"), fdate(nd))
    else:
        req.flash("error", "Choose a bulk action.")
        return redirect(nxt)
    if skipped:
        msg += " %d closed deal%s left as %s." % (skipped, "" if skipped == 1 else "s", "it was" if skipped == 1 else "they were")
    req.flash("ok", msg)
    return redirect(nxt)


def task_bulk_bar(req):
    db = req.db
    return ('<form id="tbulk" class="bulkbar" method="post" action="/tasks/bulk"><input type="hidden" name="next" value="%s"><strong>With selected tasks:</strong>%s%s%s'
            '<div class="field"><button class="btn" type="submit">Apply to selected</button></div></form>') % (
        esc(req.raw_path), select("Bulk action", "action", TASK_BULK, "", blank="Choose an action", fid="tb_action"),
        select("Assign to", "user_id", [(u["id"], u["name"]) for u in users(db)], "", blank="Choose a person", fid="tb_user"),
        field("New due date", "due", "", type_="date", fid="tb_due"))


@app.post("/tasks/bulk")
def tasks_bulk(req):
    db = req.db
    nxt = req.field("next") if req.field("next").startswith("/tasks") else "/tasks"
    ids = [int(x) for x in req.fields("ids") if x.isdigit()]
    action = req.field("action")
    if not ids:
        req.flash("error", "Select at least one task with the check boxes.")
        return redirect(nxt)
    rows = db.q("SELECT * FROM tasks WHERE id IN (%s) AND status = 'Open'" % ",".join("?" * len(ids)), ids)
    if not rows:
        req.flash("error", "Only open tasks can be changed.")
        return redirect(nxt)
    me = actor(req)
    if action == "complete":
        for t in rows:
            db.update("tasks", {"id": t["id"]}, {"status": "Completed", "completed_at": now_iso(db)})
            db.log(me, "task.completed", "tasks", t["id"], {"subject": t["subject"], "bulk": True})
        msg = "Completed %s." % plural(len(rows), "task")
    elif action == "reassign":
        u = db.q1("SELECT * FROM users WHERE id = ?", (req.field("user_id") or 0,))
        if not u:
            req.flash("error", "Choose who the tasks go to.")
            return redirect(nxt)
        for t in rows:
            db.update("tasks", {"id": t["id"]}, {"user_id": u["id"]})
            db.log(me, "task.reassigned", "tasks", t["id"], {"subject": t["subject"], "from": who(db, t["user_id"]), "to": u["name"], "bulk": True})
        msg = "Gave %s to %s." % (plural(len(rows), "task"), u["name"])
    elif action == "due":
        nd = parse_date(req.field("due"))
        if not nd:
            req.flash("error", "Enter the new due date.")
            return redirect(nxt)
        for t in rows:
            db.update("tasks", {"id": t["id"]}, {"due": nd.isoformat()})
            db.log(me, "task.rescheduled", "tasks", t["id"], {"subject": t["subject"], "from": t["due"], "to": nd.isoformat(), "bulk": True})
        msg = "Moved %s to %s." % (plural(len(rows), "task"), fdate(nd))
    else:
        req.flash("error", "Choose a bulk action.")
        return redirect(nxt)
    req.flash("ok", msg)
    return redirect(nxt)


# section: email templates
@app.get("/settings/templates")
def templates(req):
    db = req.db
    rows = db.q("SELECT * FROM email_templates ORDER BY category, name")
    trs = "".join('<tr><td><a href="/settings/templates/%d"><strong>%s</strong></a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
        t["id"], esc(t["name"]), esc(t["category"] or ""), esc(t["subject"]), esc(who(db, t["user_id"])), esc(fdate(t["updated"]))) for t in rows)
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/settings">Settings</a></div><h1>Email templates</h1>
<div class="sub">Shared with the team. Fields you can use: {first_name}, {last_name}, {account}, {deal}, {my_name}, {my_title}, {referrer}.</div></div>
<div class="actions"><a class="btn primary" href="/settings/templates/new">New template</a></div></div>
<div class="tablewrap"><table class="data"><thead><tr><th>Template</th><th>Category</th><th>Subject</th><th>Owner</th><th>Updated</th></tr></thead><tbody>%s</tbody></table></div>""" % trs
    return page(req, "Email templates", body, active="settings")


def _tpl_form(req, t, v, errs):
    g = lambda k: v.get(k, (t or {}).get(k) or "")
    action = "/settings/templates/%d" % t["id"] if t else "/settings/templates/new"
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/settings/templates">Email templates</a></div><h1>%s</h1></div></div>
<form method="post" action="%s"><div class="card" style="max-width:860px"><div class="form-row">%s%s</div>%s%s
<div class="actions"><button class="btn primary" type="submit">Save template</button><a class="btn" href="/settings/templates">Cancel</a></div></div></form>""" % (
        esc(t["name"] if t else "New template"), action, field("Template name", "name", g("name"), required=True, error=errs.get("name")),
        select("Category", "category", ["Introductions", "Follow-up", "Proposals", "Scheduling", "Customers"], g("category")),
        field("Subject", "subject", g("subject"), required=True, error=errs.get("subject")),
        textarea("Body", "body", g("body"), rows=12, required=True, error=errs.get("body")))
    return page(req, "Email template", body, active="settings")


@app.get("/settings/templates/new")
def template_new(req):
    return _tpl_form(req, None, {}, {})


@app.get("/settings/templates/<int:tid>")
def template_edit(req, tid):
    t = req.db.q1("SELECT * FROM email_templates WHERE id = ?", (tid,))
    if not t:
        raise not_found()
    return _tpl_form(req, t, {}, {})


def _tpl_save(req, t):
    db = req.db
    v = {k: req.field(k) for k in ("name", "category", "subject", "body")}
    errs = {}
    if not v["name"]:
        errs["name"] = "Name the template."
    elif db.q1("SELECT id FROM email_templates WHERE LOWER(name) = LOWER(?) AND id != ?", (v["name"], t["id"] if t else 0)):
        errs["name"] = "Another template has this name."
    if not v["subject"]:
        errs["subject"] = "Enter the subject."
    if len(v["body"]) < 10:
        errs["body"] = "Write the body of the email."
    if errs:
        return _tpl_form(req, t, v, errs)
    row = {"name": v["name"], "category": v["category"] or None, "subject": v["subject"], "body": v["body"], "updated": today(db).isoformat(),
           "user_id": req.account["id"], "shared": 1}
    if t:
        db.update("email_templates", {"id": t["id"]}, row)
        db.log(actor(req), "template.updated", "email_templates", t["id"], {"name": v["name"]})
        tid = t["id"]
    else:
        tid = db.insert("email_templates", row)
        db.log(actor(req), "template.created", "email_templates", tid, {"name": v["name"]})
    req.flash("ok", "Saved the template %s." % v["name"])
    return redirect("/settings/templates")


@app.post("/settings/templates/new")
def template_new_post(req):
    return _tpl_save(req, None)


@app.post("/settings/templates/<int:tid>")
def template_edit_post(req, tid):
    t = req.db.q1("SELECT * FROM email_templates WHERE id = ?", (tid,))
    if not t:
        raise not_found()
    return _tpl_save(req, t)
