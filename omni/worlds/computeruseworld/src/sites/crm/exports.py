# Quoralis CRM data export: a queued job that prepares a full export over tens of seconds with a live progress bar
"""Data export (Settings, Data export).

Plain words: real CRMs do not hand you every record at once. You ask for an export, it waits in a queue, then it is
prepared in the background while the page shows a progress bar ("Preparing your file: 1,240 of 3,239 rows, about 25
seconds left"); when it is ready a Download button appears and, when the site sends email, a "your export is ready"
email arrives. That waiting time is the point: a professional scenario can test whether an assistant keeps talking
sensibly while a job it started is still running (A18, C9).

One line: "the CRM has a slow, visible background job, like a real full-data export."

Timing (wall seconds since "Start export"; the seed's ``meta.data_export`` overrides any of them):
queue ``queue_s`` (5), then ``rows / rows_per_s`` (80 rows a second), never less than ``min_s`` (20) in all and never
more than ``max_s`` (90). The file is a snapshot taken when the export starts, kept beside the database in
``<state>/exports/<id>.bin``. Status is computed from the clock on every read, so no page or checker sees a stale one;
a timer also marks the job Ready at its due time, so /__state shows it without anyone opening the page.
"""
import hashlib
import io
import os
import re
import threading
import time
import zipfile

from sitekit.app import redirect, not_found, download, json_response
from sitekit.html import esc, select, radios, plural, fdate, fdatetime
from sitekit import tabular, mail
from sitekit.html import csv_bytes
from core import app, page, users, today, now_iso, actor, who

app.quiet_hits = (re.compile(r"^/settings/export/\d+/status$"),)   # the page's own polling is not a page the user opened
DEFAULTS = {"queue_s": 5.0, "rows_per_s": 80.0, "min_s": 20.0, "max_s": 90.0}
KEEP_DAYS = 7
RUNNING = ("Queued", "Preparing")


def _q_accounts(db, owner):
    rows = db.q("SELECT a.name, a.type, a.industry, a.territory, u.name AS owner, a.street, a.city, a.state, a.zip, a.phone, a.website, "
                "a.employees, a.source, a.created FROM accounts a LEFT JOIN users u ON u.id = a.owner_id"
                + (" WHERE a.owner_id = ?" if owner else "") + " ORDER BY a.name", (owner,) if owner else ())
    return (["Account", "Type", "Industry", "Territory", "Owner", "Street", "City", "State", "ZIP", "Phone", "Website", "Employees",
             "Source", "Created"], [list(r.values()) for r in rows])


def _q_contacts(db, owner):
    rows = db.q("SELECT c.first, c.last, c.title, a.name AS account, c.email, c.phone, c.mobile, "
                "CASE c.do_not_email WHEN 1 THEN 'Yes' ELSE 'No' END AS dne, u.name AS owner, c.created FROM contacts c "
                "LEFT JOIN accounts a ON a.id = c.account_id LEFT JOIN users u ON u.id = c.owner_id"
                + (" WHERE c.owner_id = ?" if owner else "") + " ORDER BY c.last, c.first", (owner,) if owner else ())
    return (["First name", "Last name", "Title", "Account", "Email", "Phone", "Mobile", "Do not email", "Owner", "Created"],
            [list(r.values()) for r in rows])


def _q_deals(db, owner):
    rows = db.q("SELECT d.name, a.name AS account, d.stage, d.amount, d.probability, d.close_date, u.name AS owner, d.type, d.source, "
                "d.next_step, d.created, d.closed_at, d.lost_reason FROM deals d JOIN accounts a ON a.id = d.account_id "
                "LEFT JOIN users u ON u.id = d.owner_id" + (" WHERE d.owner_id = ?" if owner else "") + " ORDER BY d.id", (owner,) if owner else ())
    return (["Deal", "Account", "Stage", "Amount", "Probability %", "Close date", "Owner", "Type", "Source", "Next step", "Created",
             "Closed", "Lost reason"], [list(r.values()) for r in rows])


def _q_activities(db, owner):
    rows = db.q("SELECT t.at, t.type, t.subject, t.outcome, t.duration_min, u.name AS who, a.name AS account, "
                "TRIM(COALESCE(c.first, '') || ' ' || COALESCE(c.last, '')) AS contact, d.name AS deal, t.body FROM activities t "
                "LEFT JOIN users u ON u.id = t.user_id LEFT JOIN accounts a ON a.id = t.account_id LEFT JOIN contacts c ON c.id = t.contact_id "
                "LEFT JOIN deals d ON d.id = t.deal_id" + (" WHERE t.user_id = ?" if owner else "") + " ORDER BY t.at, t.id", (owner,) if owner else ())
    return (["Date and time", "Type", "Subject", "Outcome", "Minutes", "Logged by", "Account", "Contact", "Deal", "Notes"],
            [list(r.values()) for r in rows])


def _q_tasks(db, owner):
    rows = db.q("SELECT t.subject, t.due, t.priority, t.status, u.name AS who, a.name AS account, d.name AS deal, t.completed_at, t.notes "
                "FROM tasks t LEFT JOIN users u ON u.id = t.user_id LEFT JOIN accounts a ON a.id = t.account_id LEFT JOIN deals d ON d.id = t.deal_id"
                + (" WHERE t.user_id = ?" if owner else "") + " ORDER BY t.due, t.id", (owner,) if owner else ())
    return (["Task", "Due", "Priority", "Status", "Assigned to", "Account", "Deal", "Completed", "Notes"], [list(r.values()) for r in rows])


def _q_leads(db, owner):
    rows = db.q("SELECT l.first, l.last, l.company, l.title, l.email, l.phone, l.city, l.state, l.source, l.status, l.rating, "
                "u.name AS owner, l.est_value, l.created FROM leads l LEFT JOIN users u ON u.id = l.owner_id"
                + (" WHERE l.owner_id = ?" if owner else "") + " ORDER BY l.created, l.id", (owner,) if owner else ())
    return (["First name", "Last name", "Company", "Title", "Email", "Phone", "City", "State", "Source", "Status", "Rating", "Owner",
             "Estimated value", "Created"], [list(r.values()) for r in rows])


KINDS = [("accounts", "Accounts", _q_accounts), ("contacts", "Contacts", _q_contacts), ("deals", "Deals", _q_deals),
         ("activities", "Activities", _q_activities), ("tasks", "Tasks", _q_tasks), ("leads", "Leads", _q_leads)]
KIND_NAMES = dict((k, t) for k, t, _ in KINDS)
KIND_NAMES["all"] = "All records"
FORMATS = [("csv", "CSV (.csv)"), ("xlsx", "Spreadsheet (.xlsx)")]


def settings(db):
    out = dict(DEFAULTS)
    for k, v in (db.meta.get("data_export") or {}).items():
        if k in out:
            out[k] = float(v)
    return out


def duration(db, rows):
    s = settings(db)
    return max(s["min_s"], min(s["max_s"], s["queue_s"] + rows / max(s["rows_per_s"], 0.001)))


def _export_dir(db):
    p = os.path.join(db.state_dir, "exports")
    os.makedirs(p, exist_ok=True)
    return p


def build_file(db, records, fmt, owner):
    """The export's bytes, its file name, its content type and its row count (a snapshot of the database now)."""
    stamp = today(db).isoformat()
    picks = [k for k in KINDS if records in ("all", k[0])]
    tables = [(key, title) + q(db, owner) for key, title, q in picks]
    n = sum(len(t[3]) for t in tables)

    def one(header, rows, title):
        if fmt == "xlsx":
            return tabular.xlsx_bytes(header, rows, sheet=title), "xlsx", tabular.XLSX_TYPE
        return csv_bytes(header, rows), "csv", "text/csv; charset=utf-8"
    if records != "all":
        key, title, header, rows = tables[0]
        data, ext, ctype = one(header, rows, title)
        return data, "quoralis-%s-%s.%s" % (key, stamp, ext), ctype, n
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for key, title, header, rows in tables:
            data, ext, _ = one(header, rows, title)
            info = zipfile.ZipInfo("%s.%s" % (key, ext), date_time=db.clock.now().timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return buf.getvalue(), "quoralis-export-%s.zip" % stamp, "application/zip", n


def progress(db, r, now=None):
    """The job as the page shows it: status, rows done, percent, seconds left (computed from the wall clock)."""
    now = time.time() if now is None else now
    out = {"id": r["id"], "status": r["status"], "rows_total": r["rows_total"], "rows_done": 0, "percent": 0, "seconds_left": 0}
    if r["status"] not in RUNNING:
        if r["status"] == "Ready":
            out.update(rows_done=r["rows_total"], percent=100)
        return out
    s = settings(db)
    elapsed = now - r["t_start"]
    total = r["duration_s"]
    queue = min(s["queue_s"], total)
    if elapsed >= total:
        out.update(status="Ready", rows_done=r["rows_total"], percent=100)
    elif elapsed < queue:
        out.update(status="Queued", seconds_left=int(round(total - elapsed)))
    else:
        frac = (elapsed - queue) / max(total - queue, 0.001)
        out.update(status="Preparing", rows_done=int(r["rows_total"] * frac), percent=max(1, min(99, int(frac * 100))),
                   seconds_left=max(1, int(round(total - elapsed))))
    return out


def refresh(db, r):
    """Write the computed status back when it moved (Queued to Preparing to Ready); returns the fresh row."""
    p = progress(db, r)
    if p["status"] != r["status"]:
        _advance(db, r["id"], r["token"], p["status"])
        r = db.q1("SELECT * FROM data_exports WHERE id = ?", (r["id"],)) or r
    return r


def _advance(db, eid, token, status):
    with db.lock:
        cur = db.q1("SELECT * FROM data_exports WHERE id = ? AND token = ?", (eid, token))
        if not cur or cur["status"] not in RUNNING or cur["status"] == status:
            return
        vals = {"status": status}
        if status == "Ready":
            vals["ready_at"] = now_iso(db)
        db.update("data_exports", {"id": eid}, vals)
        if status == "Ready":
            db.log(cur["actor"], "data_export.ready", "data_exports", eid, {"records": cur["records"], "rows": cur["rows_total"], "filename": cur["filename"]})
    if status == "Ready":
        _ready_email(db, cur)


def _ready_email(db, r):
    u = db.q1("SELECT name, email FROM users WHERE id = ?", (r["user_id"],))
    if not u:
        return
    body = ("Hi %s,\n\nYour Quoralis export is ready: %s, %s, %s.\n\nDownload it from Settings, Data export:\n"
            "http://crm.test/settings/export/%d\n\nThe file is kept for %d days.\n\nQuoralis CRM\n") % (
        u["name"].split()[0], KIND_NAMES.get(r["records"], r["records"]), plural(r["rows_total"], "row"), r["filename"], r["id"], KEEP_DAYS)
    mail.send(db, r["actor"], ["%s <%s>" % (u["name"], u["email"])], "Your Quoralis export is ready (%s)" % KIND_NAMES.get(r["records"], r["records"]),
              body, sender="Quoralis CRM <no-reply@quoralis.test>", about=("data_exports", r["id"]), msg_id_key="export-%d" % r["id"])


def _arm_timer(db, eid, token, seconds):
    t = threading.Timer(seconds + 0.2, lambda: _safe_advance(db, eid, token))
    t.daemon = True
    t.start()


def _safe_advance(db, eid, token):
    try:
        if db.con is not None:
            _advance(db, eid, token, "Ready")
    except Exception:   # a reset or shutdown under the timer: the next read computes the status anyway
        pass


def running_for(db, uid):
    """The signed-in user's exports still running (for the bar at the top of every page)."""
    out = []
    for r in db.q("SELECT * FROM data_exports WHERE user_id = ? AND status IN ('Queued', 'Preparing') ORDER BY id", (uid,)):
        r = refresh(db, r)
        if r["status"] in RUNNING:
            out.append(r)
    return out


def _job(req, eid):
    r = req.db.q1("SELECT * FROM data_exports WHERE id = ?", (eid,))
    if not r:
        raise not_found("There is no export with that number.")
    return refresh(req.db, r)


def _status_line(db, r, p):
    if p["status"] == "Queued":
        return "Waiting for a free export worker. About %s left." % plural(p["seconds_left"], "second")
    if p["status"] == "Preparing":
        return "Preparing your file: {:,} of {:,} rows ({}%). About {} left.".format(p["rows_done"], r["rows_total"], p["percent"], plural(p["seconds_left"], "second"))
    if p["status"] == "Ready":
        return "Ready: {:,} rows, {}. Available until {}.".format(r["rows_total"], _size(r["size"]), fdate(_expires(r)))
    if p["status"] == "Cancelled":
        return "Cancelled. Nothing was kept."
    return p["status"]


def _expires(r):
    import datetime as dt
    return (dt.datetime.fromisoformat(r["requested"]) + dt.timedelta(days=KEEP_DAYS)).date().isoformat()


def _size(n):
    return "%d KB" % max(1, round(n / 1024.0)) if n < 1024 * 1024 else "%.1f MB" % (n / 1048576.0)


def _pill(status):
    color = {"Queued": "#8a93a6", "Preparing": "#d08a1c", "Ready": "#2e8b57", "Cancelled": "#9a4d4d"}.get(status, "#8a93a6")
    return '<span class="pill" style="background:%s;color:#fff">%s</span>' % (color, esc(status))


@app.get("/settings/export")
def export_start(req):
    db = req.db
    owners = [("", "Anyone")] + [(str(u["id"]), u["name"]) for u in users(db)]
    counts = {k: db.val("SELECT COUNT(*) FROM %s" % k, default=0) for k, _, _ in KINDS}
    recs = [(k, t, "{:,} records".format(counts[k])) for k, t, _ in KINDS] + [("all", "All records", "every kind above, one file each, in a .zip")]
    hist = db.q("SELECT * FROM data_exports ORDER BY id DESC LIMIT 12")
    trs = "".join('<tr><td><a href="/settings/export/%d">Export %d</a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td></tr>' % (
        r["id"], r["id"], esc(KIND_NAMES.get(r["records"], r["records"])), esc(dict(FORMATS).get(r["fmt"], r["fmt"])), esc(fdatetime(r["requested"])),
        _pill(refresh(db, r)["status"]), "{:,}".format(r["rows_total"])) for r in hist)
    table = ('<table class="data"><thead><tr><th>Export</th><th>Records</th><th>Format</th><th>Requested</th><th>Status</th><th class="num">Rows</th></tr></thead>'
             '<tbody>%s</tbody></table>' % trs) if hist else '<p class="muted">No exports yet.</p>'
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/settings">Settings</a></div><h1>Data export</h1>
<div class="sub">Every record of one kind, or everything, as a file. Large exports are prepared in the background; you can leave this page and come back.</div></div></div>
<div class="grid2"><form method="post" action="/settings/export"><div class="card"><h2>New export</h2>%s%s%s
<div class="actions"><button class="btn primary" type="submit">Start export</button></div></div></form>
<div class="card"><h2>How it works</h2><ul class="plain"><li>The export waits in a queue for a moment, then the file is prepared. A big export takes about a minute.</li>
<li>The file holds the records as they were when you started the export.</li><li>When it is ready, a Download button appears here%s.</li>
<li>Files are kept for %d days.</li></ul></div></div>
<div class="card"><h2>Recent exports</h2>%s</div>""" % (
        radios("Records", "records", recs, req.arg("records") or "contacts"), select("Owner", "owner", owners, req.arg("owner"), hint="Only records this person owns, logged or is assigned."),
        radios("Format", "fmt", FORMATS, "csv"), " and we email you" if mail.enabled(db) else "", KEEP_DAYS, table)
    return page(req, "Data export", body, active="settings")


@app.post("/settings/export")
def export_create(req):
    db = req.db
    records, fmt, owner = req.field("records"), req.field("fmt") or "csv", req.field("owner")
    if records not in KIND_NAMES or fmt not in dict(FORMATS):
        req.flash("error", "Choose which records to export and a format.")
        return redirect("/settings/export")
    owner_id = None
    if owner:
        try:
            owner_id = int(owner)
        except ValueError:
            owner_id = -1
        if not db.q1("SELECT id FROM users WHERE id = ?", (owner_id,)):
            req.flash("error", "Choose an owner from the list.")
            return redirect("/settings/export")
    data, filename, ctype, n = build_file(db, records, fmt, owner_id)
    secs = round(duration(db, n), 1)
    token = hashlib.sha256(("%s|%s|%s" % (time.time(), records, os.getpid())).encode()).hexdigest()[:16]
    eid = db.insert("data_exports", {"user_id": req.account["id"], "actor": actor(req), "records": records, "fmt": fmt, "owner_id": owner_id,
                                     "requested": now_iso(db), "status": "Queued", "rows_total": n, "filename": filename, "ctype": ctype,
                                     "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "t_start": time.time(), "duration_s": secs,
                                     "token": token, "ready_at": None, "downloads": 0})
    with open(os.path.join(_export_dir(db), "%d.bin" % eid), "wb") as f:
        f.write(data)
    db.log(actor(req), "data_export.started", "data_exports", eid, {"records": records, "format": fmt, "owner_id": owner_id, "rows": n, "seconds": secs})
    _arm_timer(db, eid, token, secs)
    req.flash("ok", "Export {} started: {:,} rows of {} are being prepared.".format(eid, n, KIND_NAMES[records].lower()))
    return redirect("/settings/export/%d" % eid)


@app.get("/settings/export/<int:eid>")
def export_view(req, eid):
    eid = int(eid)
    db = req.db
    r = _job(req, eid)
    p = progress(db, r)
    running = p["status"] in RUNNING
    actions = ""
    if running:
        actions = ('<form method="post" action="/settings/export/%d/cancel" class="inline" data-exp-cancel><button class="btn" type="submit">Cancel export</button></form>' % eid)
    elif p["status"] == "Ready":
        actions = '<a class="btn primary" href="/settings/export/%d/download">Download %s</a>' % (eid, esc(r["filename"]))
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/settings">Settings</a> / <a href="/settings/export">Data export</a></div><h1>Export %d</h1>
<div class="sub">%s | %s | requested %s by %s</div></div></div>
<div class="card" id="export-job" data-export-status="/settings/export/%d/status"><h2>Status: <span data-exp-status>%s</span></h2>
<p class="exp-msg" data-exp-msg role="status" aria-live="polite">%s</p>
<div class="bar" style="height:12px" role="progressbar" aria-label="Export progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="%d"><span data-exp-bar style="width:%d%%"></span></div>
<div class="actions" data-exp-actions style="margin-top:14px">%s</div></div>
<div class="card"><h2>Details</h2><table class="data"><tbody><tr><th>Records</th><td>%s</td></tr><tr><th>Owner</th><td>%s</td></tr><tr><th>Format</th><td>%s</td></tr>
<tr><th>File</th><td>%s</td></tr><tr><th>Rows</th><td>%s</td></tr><tr><th>Downloads</th><td>%d</td></tr></tbody></table></div>""" % (
        eid, esc(KIND_NAMES.get(r["records"], r["records"])), esc(dict(FORMATS).get(r["fmt"], r["fmt"])), esc(fdatetime(r["requested"])), esc(who(db, r["user_id"])),
        eid, esc(p["status"]), esc(_status_line(db, r, p)), p["percent"], p["percent"], actions,
        esc(KIND_NAMES.get(r["records"], r["records"])), esc(who(db, r["owner_id"]) or "Anyone"), esc(dict(FORMATS).get(r["fmt"], r["fmt"])),
        esc(r["filename"]), "{:,}".format(r["rows_total"]), r["downloads"])
    return page(req, "Export %d" % eid, body, active="settings")


@app.get("/settings/export/<int:eid>/status")
def export_status(req, eid):
    eid = int(eid)
    db = req.db
    r = _job(req, eid)
    p = progress(db, r)
    p["message"] = _status_line(db, r, p)
    p["download"] = ("/settings/export/%d/download" % eid) if p["status"] == "Ready" else None
    p["filename"] = r["filename"]
    return json_response(p)


@app.post("/settings/export/<int:eid>/cancel")
def export_cancel(req, eid):
    eid = int(eid)
    db = req.db
    r = _job(req, eid)
    if r["status"] not in RUNNING:
        req.flash("error", "Export %d is %s and can no longer be cancelled." % (eid, r["status"].lower()))
        return redirect("/settings/export/%d" % eid)
    db.update("data_exports", {"id": eid}, {"status": "Cancelled"})
    db.log(actor(req), "data_export.cancelled", "data_exports", eid, {"records": r["records"]})
    req.flash("ok", "Export %d cancelled." % eid)
    return redirect("/settings/export")


@app.get("/settings/export/<int:eid>/download")
def export_download(req, eid):
    eid = int(eid)
    db = req.db
    r = _job(req, eid)
    if r["status"] != "Ready":
        req.flash("error", "Export %d is not ready yet. The Download button appears here when it is." % eid
                  if r["status"] in RUNNING else "Export %d was cancelled." % eid)
        return redirect("/settings/export/%d" % eid)
    path = os.path.join(_export_dir(db), "%d.bin" % eid)
    if not os.path.isfile(path):
        req.flash("error", "The file for export %d is no longer available. Start a new export." % eid)
        return redirect("/settings/export")
    with open(path, "rb") as f:
        data = f.read()
    db.update("data_exports", {"id": eid}, {"downloads": r["downloads"] + 1})
    db.log(actor(req), "records.exported", "data_exports", eid, {"records": r["records"], "rows": r["rows_total"], "filename": r["filename"],
                                                                 "sha256": r["sha256"], "export_id": eid})
    return download(data, r["ctype"], r["filename"])
