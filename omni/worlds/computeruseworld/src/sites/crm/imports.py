# Quoralis CRM contact import: upload a CSV or.xlsx file, map its columns, choose what happens to duplicates, import
"""Importing contacts from a spreadsheet.

Plain words: a salesperson comes back from an event with a spreadsheet of people, or a client sends their team list.
Quoralis takes a .csv or .xlsx file, guesses which column is which (first name, last name, email, company and so on)
and lets the person correct it, asks what to do when an email address is already in the CRM (skip the row, or update
that contact) and whether to create the companies it does not know, then imports and reports every row: created,
updated, skipped, or the exact reason it failed.
"""
import hashlib
import json
import re

from sitekit.app import redirect, not_found
from sitekit.html import esc, select, checkbox, radios, plural
from sitekit import tabular
from core import app, page, sellers, today, now_iso, actor, can_edit

TARGETS = [("skip", "Do not import"), ("first", "First name"), ("last", "Last name"), ("full", "Full name"), ("email", "Email"),
           ("phone", "Phone"), ("mobile", "Mobile"), ("title", "Title"), ("account", "Account"), ("notes", "Notes")]
GUESS = {"first": ["first name", "first", "given name", "firstname"], "last": ["last name", "last", "surname", "family name", "lastname"],
         "full": ["name", "full name", "contact name", "contact"], "email": ["email", "e-mail", "email address", "work email"],
         "phone": ["phone", "phone number", "work phone", "office phone"], "mobile": ["mobile", "cell", "mobile phone", "cell phone"],
         "title": ["title", "job title", "role", "position"], "account": ["company", "account", "organization", "organisation", "employer", "account name"],
         "notes": ["notes", "note", "comments", "comment"]}
EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
MAX_BYTES = 2 * 1024 * 1024


def _norm(s):
    return re.sub(r"[^a-z]+", " ", (s or "").lower()).strip()


def guess_mapping(header):
    out = []
    used = set()
    for h in header:
        n = _norm(h)
        pick = "skip"
        for key, names in GUESS.items():
            if key not in used and n in [_norm(x) for x in names]:
                pick = key
                break
        used.add(pick)
        out.append(pick)
    return out


@app.get("/contacts/import")
def import_start(req):
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/contacts">Contacts</a></div><h1>Import contacts</h1>
<div class="sub">From a .csv or .xlsx file with a header row. You choose what each column means before anything is imported.</div></div></div>
<div class="grid2"><form method="post" action="/contacts/import" enctype="multipart/form-data"><div class="card"><h2>1. Choose the file</h2>
<div class="field"><label for="imp_file">Contacts file</label><input type="file" id="imp_file" name="file" accept=".csv,.tsv,.txt,.xlsx"><div class="hint">Up to 2 MB and 5,000 rows.</div></div>
<button class="btn primary" type="submit">Upload and map columns</button></div></form>
<div class="card"><h2>What the file needs</h2><ul class="plain"><li>A header row naming the columns.</li><li>A first and last name (or one full name column) on every row.</li>
<li>An account (company) name, or choose to create accounts that do not exist yet.</li><li>Emails are used to find people who are already in Quoralis.</li></ul>
<p class="muted">Saving from a spreadsheet app? Choose CSV or the .xlsx spreadsheet format.</p></div></div>
<div class="card"><h2>Recent imports</h2>%s</div>""" % _recent(req)
    return page(req, "Import contacts", body, active="contacts")


def _recent(req):
    rows = req.db.q("SELECT * FROM imports ORDER BY id DESC LIMIT 8")
    if not rows:
        return '<p class="muted">No imports yet.</p>'
    trs = "".join('<tr><td><a href="/contacts/import/%d">%s</a></td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
        r["id"], esc(r["filename"]), esc(r["uploaded"][:16].replace("T", " ")), esc(r["status"]), esc(_result_line(r))) for r in rows)
    return '<table class="data"><thead><tr><th>File</th><th>Uploaded</th><th>Status</th><th>Result</th></tr></thead><tbody>%s</tbody></table>' % trs


def _result_line(r):
    res = json.loads(r["result"]) if r["result"] else None
    if not res:
        return ""
    return "%d created, %d updated, %d skipped, %d failed" % (res["created"], res["updated"], res["skipped"], len(res["errors"]))


@app.post("/contacts/import")
def import_upload(req):
    db = req.db
    if not can_edit(req):
        req.flash("error", "Your role cannot import contacts.")
        return redirect("/contacts")
    f = req.files.get("file")
    if not f or not f.get("filename"):
        req.flash("error", "Choose a file to upload.")
        return redirect("/contacts/import")
    if len(f["data"]) > MAX_BYTES:
        req.flash("error", "The file is larger than 2 MB.")
        return redirect("/contacts/import")
    try:
        rows = tabular.read_table(f["filename"], f["data"])
    except tabular.TableError as e:
        db.log(actor(req), "contacts.import_failed", "imports", None, {"filename": f["filename"], "error": str(e)})
        req.flash("error", "%s: %s" % (f["filename"], e))
        return redirect("/contacts/import")
    if len(rows) < 2:
        req.flash("error", "%s needs a header row and at least one contact." % f["filename"])
        return redirect("/contacts/import")
    header = rows[0]
    width = max(len(r) for r in rows)
    header = header + [""] * (width - len(header))
    data = [r + [""] * (width - len(r)) for r in rows[1:]]
    sha = hashlib.sha256(f["data"]).hexdigest()
    iid = db.insert("imports", {"user_id": req.account["id"], "filename": f["filename"], "sha256": sha, "size": len(f["data"]), "uploaded": now_iso(db),
                                "header": json.dumps(header), "rows": json.dumps(data), "mapping": json.dumps(guess_mapping(header)),
                                "options": None, "status": "Waiting for mapping", "result": None})
    db.log(actor(req), "contacts.import_uploaded", "imports", iid, {"filename": f["filename"], "sha256": sha, "rows": len(data)})
    return redirect("/contacts/import/%d" % iid)


def _imp(req, iid):
    r = req.db.q1("SELECT * FROM imports WHERE id = ?", (iid,))
    if not r:
        raise not_found()
    r["header"], r["rows"], r["mapping"] = json.loads(r["header"]), json.loads(r["rows"]), json.loads(r["mapping"] or "[]")
    r["options"] = json.loads(r["options"]) if r["options"] else {}
    return r


@app.get("/contacts/import/<int:iid>")
def import_map(req, iid, errs=None):
    db = req.db
    r = _imp(req, iid)
    if r["status"] == "Imported":
        return _result_page(req, r)
    errs = errs or []
    maps = []
    for i, h in enumerate(r["header"]):
        sample = ", ".join(x[i] for x in r["rows"][:3] if i < len(x) and x[i])[:80]
        maps.append('<tr><td><strong>%s</strong></td><td class="muted">%s</td><td>%s</td></tr>' % (
            esc(h or "(no heading)"), esc(sample), select("Column %d: %s" % (i + 1, h or "no heading"), "map_%d" % i, TARGETS, r["mapping"][i] if i < len(r["mapping"]) else "skip",
                                                         fid="map_%d" % i)))
    prev = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % esc(c) for c in row) for row in r["rows"][:5])
    opts = r["options"]
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/contacts/import">Import contacts</a></div><h1>Map the columns of %s</h1>
<div class="sub">%s found. Check what each column holds, then import.</div></div></div>%s
<form method="post" action="/contacts/import/%d"><div class="card"><h2>2. Columns</h2><table class="data"><thead><tr><th>Column in the file</th><th>Sample values</th><th>Import as</th></tr></thead><tbody>%s</tbody></table></div>
<div class="card"><h2>3. Options</h2>%s%s%s</div>
<div class="card"><h2>Preview: the first rows</h2><div class="tablewrap"><table class="data"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div></div>
<div class="actions"><button class="btn primary" type="submit">Import contacts</button><a class="btn" href="/contacts/import">Start over</a></div></form>""" % (
        esc(r["filename"]), plural(len(r["rows"]), "row"),
        "".join('<div class="flash error">%s</div>' % esc(e) for e in errs), r["id"], "".join(maps),
        radios("When the email address is already in Quoralis", "dupes", [("skip", "Skip the row"), ("update", "Update the existing contact")], opts.get("dupes", "skip")),
        checkbox("Create accounts that do not exist yet", "create_accounts", opts.get("create_accounts", False)),
        select("Owner of new contacts and accounts", "owner_id", [(u["id"], u["name"]) for u in sellers(db)], str(opts.get("owner_id") or req.account["id"]), fid="imp_owner"),
        "".join("<th>%s</th>" % esc(h) for h in r["header"]), prev)
    return page(req, "Map columns", body, active="contacts")


@app.post("/contacts/import/<int:iid>")
def import_run(req, iid):
    db = req.db
    r = _imp(req, iid)
    if r["status"] == "Imported":
        return redirect("/contacts/import/%d" % r["id"])
    mapping = [req.field("map_%d" % i) or "skip" for i in range(len(r["header"]))]
    mapping = [m if m in dict(TARGETS) else "skip" for m in mapping]
    opts = {"dupes": req.field("dupes") if req.field("dupes") in ("skip", "update") else "skip", "create_accounts": bool(req.field("create_accounts")),
            "owner_id": int(req.field("owner_id")) if req.field("owner_id").isdigit() else req.account["id"]}
    db.update("imports", {"id": r["id"]}, {"mapping": json.dumps(mapping), "options": json.dumps(opts)})
    r["mapping"], r["options"] = mapping, opts
    errs = []
    used = [m for m in mapping if m != "skip"]
    for m in set(used):
        if used.count(m) > 1:
            errs.append("Two columns are set to %s. Choose it for one column only." % dict(TARGETS)[m])
    if not ("full" in used or ("first" in used and "last" in used)):
        errs.append("Map a First name and a Last name column, or one Full name column.")
    if "account" not in used:
        errs.append("Map the column that holds the account (company) name.")
    if errs:
        return import_map(req, iid, errs)
    owner = opts["owner_id"]
    res = {"created": 0, "updated": 0, "skipped": 0, "accounts_created": [], "errors": [], "skipped_rows": []}
    ts = now_iso(db)
    with db.transaction():
        for n, row in enumerate(r["rows"], 2):
            v = {m: (row[i].strip() if i < len(row) else "") for i, m in enumerate(mapping) if m != "skip"}
            if "full" in v and v["full"] and not (v.get("first") or v.get("last")):
                parts = v["full"].split()
                v["first"], v["last"] = (parts[0], " ".join(parts[1:])) if len(parts) > 1 else (parts[0], "")
            if not v.get("first") or not v.get("last"):
                res["errors"].append([n, "A first and a last name are needed."])
                continue
            email = v.get("email") or ""
            if email and not EMAIL_RX.match(email):
                res["errors"].append([n, "%s is not a valid email address." % email])
                continue
            acc_name = v.get("account") or ""
            if not acc_name:
                res["errors"].append([n, "No account name."])
                continue
            acc = db.q1("SELECT * FROM accounts WHERE LOWER(name) = LOWER(?)", (acc_name,))
            if not acc:
                if not opts["create_accounts"]:
                    res["errors"].append([n, "No account named %s. Create it first, or tick Create accounts that do not exist yet." % acc_name])
                    continue
                aid = db.insert("accounts", {"name": acc_name, "type": "Prospect", "industry": None, "website": email.split("@")[-1] if email else None,
                                             "phone": v.get("phone") or None, "street": None, "city": None, "state": None, "zip": None, "employees": None,
                                             "sq_ft": None, "owner_id": owner, "territory": "Portland Metro", "source": "Trade show", "created": ts, "updated": ts,
                                             "description": "Created by the contact import of %s." % r["filename"], "tags": "[]", "parent_id": None})
                db.log(actor(req), "account.created", "accounts", aid, {"name": acc_name, "from_import": r["id"]})
                acc = db.q1("SELECT * FROM accounts WHERE id = ?", (aid,))
                res["accounts_created"].append(acc_name)
            existing = db.q1("SELECT * FROM contacts WHERE LOWER(email) = LOWER(?) AND email IS NOT NULL", (email,)) if email else None
            if existing:
                if opts["dupes"] == "skip":
                    res["skipped"] += 1
                    res["skipped_rows"].append([n, "%s is already %s %s." % (email, existing["first"], existing["last"])])
                    continue
                upd = {k: v[k] for k in ("title", "phone", "mobile", "notes") if v.get(k)}
                upd.update(first=v["first"], last=v["last"], updated=ts)
                db.update("contacts", {"id": existing["id"]}, upd)
                db.log(actor(req), "contact.updated", "contacts", existing["id"], {"changed": sorted(upd), "from_import": r["id"]})
                res["updated"] += 1
                continue
            primary = 0 if db.q1("SELECT 1 FROM contacts WHERE account_id = ? AND is_primary = 1", (acc["id"],)) else 1
            cid = db.insert("contacts", {"account_id": acc["id"], "first": v["first"], "last": v["last"], "title": v.get("title") or None,
                                         "email": email or None, "phone": v.get("phone") or None, "mobile": v.get("mobile") or None, "is_primary": primary,
                                         "owner_id": owner, "created": ts, "updated": ts, "notes": v.get("notes") or None, "do_not_email": 0, "linked_role": None})
            db.log(actor(req), "contact.created", "contacts", cid, {"name": "%s %s" % (v["first"], v["last"]), "account": acc["name"], "from_import": r["id"]})
            res["created"] += 1
        db.update("imports", {"id": r["id"]}, {"status": "Imported", "result": json.dumps(res)})
    db.log(actor(req), "contacts.imported", "imports", r["id"], {"filename": r["filename"], "sha256": r["sha256"], "created": res["created"],
                                                                 "updated": res["updated"], "skipped": res["skipped"], "failed": len(res["errors"]),
                                                                 "accounts_created": res["accounts_created"], "mapping": mapping, "options": opts})
    req.flash("ok" if not res["errors"] else "info", "Import finished: %d created, %d updated, %d skipped, %d failed." % (
        res["created"], res["updated"], res["skipped"], len(res["errors"])))
    return redirect("/contacts/import/%d" % r["id"])


def _result_page(req, r):
    res = json.loads(r["result"])
    errs = "".join("<tr><td>%d</td><td>%s</td></tr>" % (n, esc(m)) for n, m in res["errors"])
    sk = "".join("<tr><td>%d</td><td>%s</td></tr>" % (n, esc(m)) for n, m in res.get("skipped_rows", []))
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/contacts/import">Import contacts</a></div><h1>Import of %s</h1><div class="sub">Imported %s</div></div>
<div class="actions"><a class="btn" href="/contacts?sort=created:desc">See the contacts</a><a class="btn primary" href="/contacts/import">Import another file</a></div></div>
<div class="kpis"><div class="kpi"><div class="k">Created</div><div class="v">%d</div></div><div class="kpi"><div class="k">Updated</div><div class="v">%d</div></div>
<div class="kpi"><div class="k">Skipped (already in Quoralis)</div><div class="v">%d</div></div><div class="kpi"><div class="k">Failed</div><div class="v">%d</div></div></div>
%s%s%s""" % (esc(r["filename"]), esc(r["uploaded"][:16].replace("T", " ")), res["created"], res["updated"], res["skipped"], len(res["errors"]),
            ('<div class="card"><h2>New accounts</h2><p>%s</p></div>' % esc(", ".join(res["accounts_created"]))) if res["accounts_created"] else "",
            ('<div class="card"><h2>Rows that failed</h2><table class="data"><thead><tr><th>Row</th><th>Why</th></tr></thead><tbody>%s</tbody></table></div>' % errs) if errs else "",
            ('<div class="card"><h2>Rows skipped</h2><table class="data"><thead><tr><th>Row</th><th>Why</th></tr></thead><tbody>%s</tbody></table></div>' % sk) if sk else "")
    return page(req, "Import result", body, active="contacts")
