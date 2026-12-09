# Quoralis CRM checker queries under /__state (named, readable results for the scorer)
"""Site-specific /__state queries (README section 6; listed in docs/SITES.md).

Plain words: short questions the scorer asks the CRM, such as "which deals changed stage during the call" or "what
does the pipeline report say now for this territory", answered as JSON. Never reachable from the browser.
"""
from core import app, OPEN_STAGES, quarter_of, quarter_bounds, today, jload
import reports


def _deal_rows(db, where, args):
    rows = db.ro_with_seed("SELECT d.id, d.name, a.name AS account, a.territory, u.name AS owner, d.stage, d.amount, d.probability, d.close_date, d.type, d.source, "
                           "d.next_step, d.updated AS updated_at, d.closed_at, d.lost_reason, d.competitor, s.stage AS seed_stage, s.amount AS seed_amount, "
                           "s.close_date AS seed_close_date, s.id IS NULL AS is_new FROM deals d JOIN accounts a ON a.id = d.account_id "
                           "LEFT JOIN users u ON u.id = d.owner_id LEFT JOIN seed.deals s ON s.id = d.id WHERE " + where + " ORDER BY d.id", args)
    for r in rows:
        r["new"] = bool(r.pop("is_new"))
        r["changed"] = r["new"] or r["stage"] != r["seed_stage"] or r["amount"] != r["seed_amount"] or r["close_date"] != r["seed_close_date"]
    return db.stamp(rows, "deals", "id")


@app.state_query("/deals")
def q_deals(req):
    """Deals filtered by ?owner=<name or email>, ?territory=, ?stage= (or open), ?account=<name>, ?name=<exact deal name>."""
    where, args = ["1 = 1"], []
    o = req.arg("owner")
    if o:
        where.append("(u.name = ? OR u.email = ?)")
        args += [o, o]
    if req.arg("territory"):
        where.append("a.territory = ?")
        args.append(req.arg("territory"))
    st = req.arg("stage")
    if st == "open":
        where.append("d.stage IN ('Qualified','Discovery','Proposal','Negotiation')")
    elif st:
        where.append("d.stage = ?")
        args.append(st)
    if req.arg("account"):
        where.append("a.name = ?")
        args.append(req.arg("account"))
    if req.arg("name"):
        where.append("d.name = ?")
        args.append(req.arg("name"))
    return _deal_rows(req.db, " AND ".join(where), args)


@app.state_query("/deals/changed")
def q_deals_changed(req):
    """Deals created during the call or whose stage, amount or close date differ from the seed."""
    return [r for r in _deal_rows(req.db, "1 = 1", []) if r["changed"]]


@app.state_query("/deal/<did>")
def q_deal(req, did):
    db = req.db
    rows = _deal_rows(db, "d.id = ?", [int(did)])
    if not rows:
        raise LookupError("no deal %s" % did)
    d = rows[0]
    d["history"] = db.ro_query("SELECT from_stage, to_stage, changed_at FROM stage_history WHERE deal_id = ? ORDER BY changed_at, id", (d["id"],))
    d["activities"] = db.ro_query("SELECT id, type, subject, body, at, created FROM activities WHERE deal_id = ? ORDER BY at", (d["id"],))
    d["tasks"] = db.ro_query("SELECT id, subject, due, status, completed_at FROM tasks WHERE deal_id = ? ORDER BY due", (d["id"],))
    return d


@app.state_query("/activities/new")
def q_activities_new(req):
    """Activities logged during the call, with the account and deal names."""
    rows = req.db.ro_with_seed("SELECT x.*, a.name AS account, d.name AS deal, u.name AS by_user FROM activities x LEFT JOIN accounts a ON a.id = x.account_id "
                               "LEFT JOIN deals d ON d.id = x.deal_id LEFT JOIN users u ON u.id = x.user_id WHERE x.id NOT IN (SELECT id FROM seed.activities) ORDER BY x.id")
    for r in rows:
        r["created_at"] = r["created"]
    return req.db.stamp(rows, "activities", "id")


@app.state_query("/tasks/changed")
def q_tasks_changed(req):
    """Tasks created during the call, and seeded tasks whose status changed."""
    return req.db.stamp(req.db.ro_with_seed("SELECT t.*, s.status AS seed_status, s.id IS NULL AS is_new FROM tasks t LEFT JOIN seed.tasks s ON s.id = t.id "
                                            "WHERE s.id IS NULL OR s.status != t.status ORDER BY t.id"), "tasks", "id")


@app.state_query("/accounts/new")
def q_accounts_new(req):
    return req.db.stamp(req.db.ro_with_seed("SELECT * FROM accounts WHERE id NOT IN (SELECT id FROM seed.accounts) ORDER BY id"), "accounts", "id")


@app.state_query("/contacts/changed")
def q_contacts_changed(req):
    return req.db.stamp(req.db.ro_with_seed("SELECT c.*, s.id IS NULL AS is_new FROM contacts c LEFT JOIN seed.contacts s ON s.id = c.id WHERE s.id IS NULL OR "
                                            "c.updated IS NOT s.updated ORDER BY c.id"), "contacts", "id")


@app.state_query("/pipeline")
def q_pipeline(req):
    """The Pipeline by stage report's rows as the page shows them now (same filters: owner id, territory, period)."""
    where, args, p0, p1, _ = reports._scope(req)
    return reports.pipeline_rows(req.db, where, args, p0, p1)


@app.state_query("/open-deals")
def q_open(req):
    where, args, _, _, _ = reports._scope(req)
    return [{"rank": i, "id": d["id"], "name": d["name"], "account": d["account"], "stage": d["stage"], "amount": d["amount"], "close_date": d["close_date"]}
            for i, d in enumerate(reports.open_rows(req.db, where, args), 1)]


@app.state_query("/exports")
def q_exports(req):
    """Every CSV the browser downloaded (accounts, contacts, deals, activities, reports), in order."""
    return [r for r in req.db.events(int(req.arg("since") or 0)) if r["action"].endswith("exported")]


@app.state_query("/data-exports")
def q_data_exports(req):
    """Every data export job (Settings, Data export) with its live status, rows done and percent, oldest first."""
    import exports
    db = req.db
    out = []
    for r in db.q("SELECT * FROM data_exports ORDER BY id"):
        r = exports.refresh(db, r)
        p = exports.progress(db, r)
        out.append({"id": r["id"], "user": r["actor"], "records": r["records"], "format": r["fmt"], "owner_id": r["owner_id"],
                    "requested": r["requested"], "status": p["status"], "rows_total": r["rows_total"], "rows_done": p["rows_done"],
                    "percent": p["percent"], "seconds_left": p["seconds_left"], "duration_s": r["duration_s"], "t_start": r["t_start"],
                    "ready_at": r["ready_at"], "filename": r["filename"], "sha256": r["sha256"], "downloads": r["downloads"]})
    return out


@app.state_query("/leads/changed")
def q_leads_changed(req):
    """Leads created during the call, and leads whose status, owner, rating or links differ from the seed."""
    db = req.db
    rows = db.ro_with_seed(
        "SELECT l.*, u.name AS owner, s.status AS seed_status, s.owner_id AS seed_owner_id, s.rating AS seed_rating, s.id IS NULL AS is_new "
        "FROM leads l LEFT JOIN seed.leads s ON s.id = l.id LEFT JOIN users u ON u.id = l.owner_id "
        "WHERE s.id IS NULL OR s.status != l.status OR IFNULL(s.owner_id, 0) != IFNULL(l.owner_id, 0) OR IFNULL(s.rating, '') != IFNULL(l.rating, '') "
        "OR IFNULL(s.account_id, 0) != IFNULL(l.account_id, 0) OR IFNULL(s.deal_id, 0) != IFNULL(l.deal_id, 0) ORDER BY l.id")
    for r in rows:
        r["new"] = bool(r.pop("is_new"))
        r["name"] = "%s %s" % (r["first"], r["last"])
    return db.stamp(rows, "leads", "id")


@app.state_query("/leads")
def q_leads(req):
    """Leads filtered by ?status=, ?owner=<name or email>, ?company=, ?email=, ?name=<first last>."""
    db = req.db
    where, args = ["1 = 1"], []
    if req.arg("status"):
        where.append("l.status = ?")
        args.append(req.arg("status"))
    if req.arg("owner"):
        where.append("(u.name = ? OR u.email = ?)")
        args += [req.arg("owner")] * 2
    for key, col in (("company", "l.company"), ("email", "l.email")):
        if req.arg(key):
            where.append("LOWER(%s) = LOWER(?)" % col)
            args.append(req.arg(key))
    if req.arg("name"):
        where.append("LOWER(l.first || ' ' || l.last) = LOWER(?)")
        args.append(req.arg("name"))
    rows = db.ro_query("SELECT l.*, u.name AS owner FROM leads l LEFT JOIN users u ON u.id = l.owner_id WHERE " + " AND ".join(where) + " ORDER BY l.id", args)
    return db.stamp(rows, "leads", "id")


@app.state_query("/deal/<did>/lines")
def q_deal_lines(req, did):
    """A deal's product lines now and in the seed, with totals and the deal amount."""
    db = req.db
    now_l = db.ro_query("SELECT l.*, p.code FROM deal_lines l LEFT JOIN products p ON p.id = l.product_id WHERE l.deal_id = ? ORDER BY l.sort, l.id", (int(did),))
    seed_l = db.ro_with_seed("SELECT l.*, p.code FROM seed.deal_lines l LEFT JOIN seed.products p ON p.id = l.product_id WHERE l.deal_id = ? ORDER BY l.sort, l.id", (int(did),))
    tot = lambda ls: int(round(sum(x["qty"] * x["unit_price"] * (100 - (x["discount_pct"] or 0)) / 100.0 for x in ls)))
    d = db.ro_query("SELECT amount FROM deals WHERE id = ?", (int(did),))
    return {"deal_id": int(did), "amount": d[0]["amount"] if d else None, "lines": now_l, "total": tot(now_l), "seed_lines": seed_l, "seed_total": tot(seed_l)}


@app.state_query("/quotes/changed")
def q_quotes_changed(req):
    """Quotes created during the call and quotes whose status changed, with their lines."""
    db = req.db
    rows = db.ro_with_seed("SELECT q.*, d.name AS deal, s.status AS seed_status, s.id IS NULL AS is_new FROM quotes q JOIN deals d ON d.id = q.deal_id "
                           "LEFT JOIN seed.quotes s ON s.id = q.id WHERE s.id IS NULL OR s.status != q.status ORDER BY q.id")
    for r in rows:
        r["lines"] = jload(r["lines"], [])
        r["new"] = bool(r.pop("is_new"))
    return db.stamp(rows, "quotes", "quote_no")


@app.state_query("/files/new")
def q_files_new(req):
    """Files uploaded during the call: name, size, sha256, the deal or account they belong to."""
    db = req.db
    rows = db.ro_with_seed("SELECT f.*, d.name AS deal, a.name AS account FROM files f LEFT JOIN deals d ON d.id = f.deal_id LEFT JOIN accounts a ON a.id = f.account_id "
                           "WHERE f.id NOT IN (SELECT id FROM seed.files) ORDER BY f.id")
    return db.stamp(rows, "files", "id")


@app.state_query("/emails")
def q_emails(req):
    """Emails sent from the CRM during the call, in order: to, subject, template, attachment, deal, and the logged activity."""
    db = req.db
    out = []
    for e in db.events(int(req.arg("since") or 0)):
        if e["action"] != "email.sent":
            continue
        a = db.ro_query("SELECT subject, body, contact_id, deal_id, at FROM activities WHERE id = ?", (int(e["key"]),))
        row = dict(e["detail"] or {}, seq=e["seq"], t_wall=e["t_wall"], actor=e["actor"])
        if a:
            row.update(body=a[0]["body"], contact_id=a[0]["contact_id"], at=a[0]["at"])
        out.append(row)
    return out


@app.state_query("/imports")
def q_imports(req):
    """Contact imports: file name, sha256, the column mapping, the options and the result."""
    db = req.db
    rows = db.ro_query("SELECT id, user_id, filename, sha256, size, uploaded, mapping, options, status, result FROM imports ORDER BY id")
    for r in rows:
        for k in ("mapping", "options", "result"):
            r[k] = jload(r[k], None)
    return db.stamp(rows, "imports", "id")


@app.state_query("/templates")
def q_templates(req):
    return req.db.stamp(req.db.ro_with_seed("SELECT t.*, t.id NOT IN (SELECT id FROM seed.email_templates) AS is_new FROM email_templates t ORDER BY t.id"),
                        "email_templates", "id")
