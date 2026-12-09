# Quoralis CRM selling tools: the price book, products on a deal, quotes with versions and PDFs, files on deals and accounts
"""What a salesperson builds a proposal from.

Plain words: Fernlow's price book lists its services and furniture packages with prices. A deal at proposal stage
carries product lines (quantity, unit price, discount) whose total can set the deal amount. From those lines the
salesperson creates a quote, a numbered and versioned document with a PDF, which is marked sent, accepted or
declined; a new version supersedes the old one. Deals and accounts also hold files (floor plans, survey notes, signed
agreements), and anyone can upload one.
"""
import datetime as dt
import hashlib
import json
import os

from sitekit.app import redirect, not_found, download
from sitekit.html import esc, fdate, fdatetime, field, textarea, select, checkbox, plural, parse_date, pager, paginate
from sitekit.pdf import PDF
from core import app, page, usd, parse_usd, who, today, now_iso, actor, can_edit, OPEN_STAGES

MAX_UPLOAD = 10 * 1024 * 1024
QUOTE_STATUSES = ("Draft", "Sent", "Accepted", "Declined", "Superseded", "Expired")


def _deal(req, did):
    d = req.db.q1("SELECT d.*, a.name AS account FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.id = ?", (did,))
    if not d:
        raise not_found("No deal with this address.")
    return d


def line_total(l):
    return int(round(l["qty"] * l["unit_price"] * (100 - (l["discount_pct"] or 0)) / 100.0))


def deal_lines(db, did):
    rows = db.q("SELECT l.*, p.code, p.unit, p.name AS product FROM deal_lines l LEFT JOIN products p ON p.id = l.product_id WHERE l.deal_id = ? "
                "ORDER BY l.sort, l.id", (did,))
    for r in rows:
        r["total"] = line_total(r)
    return rows


def qty_text(q):
    return ("%d" % q) if float(q) == int(q) else ("%g" % q)


# section: the price book
@app.get("/products")
def products(req):
    db = req.db
    rows = db.q("SELECT p.*, (SELECT COUNT(DISTINCT deal_id) FROM deal_lines l WHERE l.product_id = p.id) AS deals FROM products p ORDER BY family, name")
    fams = []
    for r in rows:
        if r["family"] not in fams:
            fams.append(r["family"])
    out = []
    for f in fams:
        trs = "".join('<tr><td><code>%s</code></td><td><strong>%s</strong><div class="muted" style="font-size:12.5px">%s</div></td><td>%s</td><td class="num">%s</td><td class="num">%d</td></tr>'
                      % (esc(r["code"]), esc(r["name"]), esc(r["description"] or ""), esc(r["unit"]), usd(r["price"]) if r["code"] != "ALLOW" else "Set per deal",
                         r["deals"]) for r in rows if r["family"] == f)
        out.append('<h2>%s</h2><div class="tablewrap"><table class="data"><thead><tr><th>Code</th><th>Product</th><th>Unit</th><th class="num">List price</th>'
                   '<th class="num">On deals</th></tr></thead><tbody>%s</tbody></table></div>' % (esc(f), trs))
    body = ('<div class="pagehead"><div><h1>Price book</h1><div class="sub">Fernlow Workspace Co. standard prices, 2026. Salespeople can discount a line up to 15%%; '
            'more needs the sales manager.</div></div></div>%s') % "".join(out)
    return page(req, "Price book", body, active="products")


# section: products on a deal
def products_card(req, d):
    db = req.db
    lines = deal_lines(db, d["id"])
    if not lines:
        inner = '<p class="muted">No products yet. Add them to build a quote.</p>'
    else:
        tot = sum(l["total"] for l in lines)
        trs = "".join('<tr><td>%s<div class="muted" style="font-size:12px">%s</div></td><td class="num">%s %s</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td></tr>' % (
            esc(l["description"]), esc(l["code"] or ""), qty_text(l["qty"]), esc(l["unit"] or ""), usd(l["unit_price"]),
            ("%g%%" % l["discount_pct"]) if l["discount_pct"] else "", usd(l["total"])) for l in lines)
        note = ""
        if tot != d["amount"]:
            note = '<div class="flash info" style="margin-top:8px">The deal amount (%s) differs from the product total (%s).</div>' % (usd(d["amount"]), usd(tot))
        inner = ('<div class="tablewrap"><table class="data"><thead><tr><th>Product</th><th class="num">Quantity</th><th class="num">Unit price</th>'
                 '<th class="num">Discount</th><th class="num">Total</th></tr></thead><tbody>%s</tbody><tfoot><tr><td colspan="4">Product total</td>'
                 '<td class="num"><strong>%s</strong></td></tr></tfoot></table></div>%s') % (trs, usd(tot), note)
    btn = ('<a class="btn small" href="/deals/%d/products">Edit products</a>' % d["id"]) if can_edit(req) and d["stage"] in OPEN_STAGES else ""
    return '<div class="card" id="products"><div class="card-head"><h2>Products</h2>%s</div>%s</div>' % (btn, inner)


@app.get("/deals/<int:did>/products")
def deal_products(req, did, errs=None):
    db = req.db
    d = _deal(req, did)
    lines = deal_lines(db, d["id"])
    errs = errs or {}
    rows = []
    for n, l in enumerate(lines, 1):
        rows.append('<tr><td class="num">%d</td><td>%s<div class="muted" style="font-size:12px">%s, %s</div></td><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td><td>%s</td></tr>' % (
            n, esc(l["description"]), esc(l["code"] or ""), esc(l["unit"] or ""),
            field("Quantity, line %d" % n, "qty_%d" % l["id"], qty_text(l["qty"]), type_="number", min="0", step="any", fid="pq_%d" % l["id"], cls="mini", error=errs.get("qty_%d" % l["id"])),
            field("Unit price, line %d" % n, "price_%d" % l["id"], str(l["unit_price"]), fid="pp_%d" % l["id"], cls="mini", error=errs.get("price_%d" % l["id"])),
            field("Discount %%, line %d" % n, "disc_%d" % l["id"], ("%g" % l["discount_pct"]) if l["discount_pct"] else "0", type_="number", min="0", max="100", step="any",
                  fid="pd_%d" % l["id"], cls="mini", error=errs.get("disc_%d" % l["id"])),
            usd(l["total"]), '<div class="check"><input type="checkbox" id="rm_%d" name="remove" value="%d"> <label for="rm_%d">Remove line %d</label></div>' % (l["id"], l["id"], l["id"], n)))
    tot = sum(l["total"] for l in lines)
    prods = [(p["id"], "%s (%s, %s / %s)" % (p["name"], p["code"], usd(p["price"]) if p["code"] != "ALLOW" else "price set on the deal", p["unit"]))
             for p in db.q("SELECT * FROM products WHERE active = 1 ORDER BY family, name")]
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/deals/%d">%s</a></div><h1>Products on this deal</h1><div class="sub">Deal amount %s | product total %s</div></div></div>
<form method="post" action="/deals/%d/products"><div class="card"><div class="tablewrap"><table class="data lines"><thead><tr><th class="num">#</th><th>Product</th><th>Quantity</th><th>Unit price ($)</th><th>Discount %%</th><th class="num">Total</th><th></th></tr></thead>
<tbody>%s</tbody></table></div>%s<div class="actions"><button class="btn primary" type="submit">Save products</button><a class="btn" href="/deals/%d">Back to the deal</a></div></div></form>
<form method="post" action="/deals/%d/products/add"><div class="card" style="max-width:860px"><h2>Add a product</h2><div class="form-row">%s%s</div>%s<button class="btn" type="submit">Add product</button></div></form>""" % (
        d["id"], esc(d["name"]), usd(d["amount"]), usd(tot), d["id"],
        "".join(rows) or '<tr><td colspan="7" class="muted">No products yet.</td></tr>',
        checkbox("Use the product total as the deal amount", "sync_amount", True), d["id"], d["id"],
        select("Product", "product_id", prods, "", blank="Choose a product", error=errs.get("product_id")),
        field("Quantity", "qty", "1", type_="number", min="0", step="any", fid="add_qty", error=errs.get("qty")),
        field("Description", "description", "", fid="add_desc", hint="Optional; the product name is used when empty. For an allowance, say what it covers."))
    return page(req, "Products on " + d["name"], body, active="deals")


def _sync_amount(req, d, tot):
    db = req.db
    if tot != d["amount"]:
        db.update("deals", {"id": d["id"]}, {"amount": tot, "updated": now_iso(db)})
        db.log(actor(req), "deal.updated", "deals", d["id"], {"changed": {"amount": {"from": d["amount"], "to": tot}}, "from": "products"})


@app.post("/deals/<int:did>/products")
def deal_products_post(req, did):
    db = req.db
    d = _deal(req, did)
    if d["stage"] not in OPEN_STAGES:
        req.flash("error", "Products on a closed deal cannot change. Reopen the deal first.")
        return redirect("/deals/%d" % d["id"])
    lines = deal_lines(db, d["id"])
    remove = set(int(x) for x in req.fields("remove") if x.isdigit())
    errs, new = {}, {}
    for l in lines:
        if l["id"] in remove:
            continue
        try:
            q = float(req.field("qty_%d" % l["id"]) or "0")
            if q < 0 or q > 100000:
                raise ValueError
        except ValueError:
            errs["qty_%d" % l["id"]] = "Enter a quantity."
            q = None
        p = parse_usd(req.field("price_%d" % l["id"]))
        if p is None:
            errs["price_%d" % l["id"]] = "Enter a price in dollars."
        try:
            dsc = float(req.field("disc_%d" % l["id"]) or "0")
            if dsc < 0 or dsc > 100:
                raise ValueError
            if dsc > 15 and req.account["role"] not in ("Manager", "Admin"):
                errs["disc_%d" % l["id"]] = "Discounts over 15% need the sales manager."
        except ValueError:
            errs["disc_%d" % l["id"]] = "Enter a discount from 0 to 100."
            dsc = None
        new[l["id"]] = (q, p, dsc)
    if errs:
        return deal_products(req, did, errs)
    changes = []
    for l in lines:
        if l["id"] in remove:
            db.ex("DELETE FROM deal_lines WHERE id = ?", (l["id"],))
            changes.append({"line": l["description"], "removed": True})
            continue
        q, p, dsc = new[l["id"]]
        if q == 0:
            db.ex("DELETE FROM deal_lines WHERE id = ?", (l["id"],))
            changes.append({"line": l["description"], "removed": True})
        elif (q, p, dsc) != (l["qty"], l["unit_price"], l["discount_pct"]):
            db.update("deal_lines", {"id": l["id"]}, {"qty": q, "unit_price": p, "discount_pct": dsc})
            changes.append({"line": l["description"], "qty": q, "unit_price": p, "discount_pct": dsc})
    tot = sum(line_total(l) for l in deal_lines(db, d["id"]))
    db.log(actor(req), "deal.products_saved", "deals", d["id"], {"changes": changes, "total": tot, "sync_amount": bool(req.field("sync_amount"))})
    if req.field("sync_amount"):
        _sync_amount(req, d, tot)
    req.flash("ok", "Saved the products. Product total %s%s." % (usd(tot), "; the deal amount now matches" if req.field("sync_amount") else ""))
    return redirect("/deals/%d#products" % d["id"])


@app.post("/deals/<int:did>/products/add")
def deal_products_add(req, did):
    db = req.db
    d = _deal(req, did)
    if d["stage"] not in OPEN_STAGES:
        req.flash("error", "Products on a closed deal cannot change. Reopen the deal first.")
        return redirect("/deals/%d" % d["id"])
    p = db.q1("SELECT * FROM products WHERE id = ? AND active = 1", (req.field("product_id") or 0,))
    errs = {}
    if not p:
        errs["product_id"] = "Choose a product from the price book."
    try:
        q = float(req.field("qty") or "0")
        if q <= 0 or q > 100000:
            raise ValueError
    except ValueError:
        errs["qty"] = "Enter a quantity greater than 0."
    if errs:
        return deal_products(req, did, errs)
    sort = db.val("SELECT MAX(sort) FROM deal_lines WHERE deal_id = ?", (d["id"],), 0) + 1
    lid = db.insert("deal_lines", {"deal_id": d["id"], "product_id": p["id"], "description": req.field("description") or p["name"], "qty": q,
                                   "unit_price": p["price"], "discount_pct": 0, "sort": sort})
    db.log(actor(req), "deal.product_added", "deal_lines", lid, {"deal_id": d["id"], "code": p["code"], "qty": q, "unit_price": p["price"]})
    req.flash("ok", "Added %s x %s. Save products to update the deal amount." % (qty_text(q), p["name"]))
    return redirect("/deals/%d/products" % d["id"])


# section: quotes
def quotes_card(req, d):
    db = req.db
    qs = db.q("SELECT * FROM quotes WHERE deal_id = ? ORDER BY version DESC", (d["id"],))
    trs = "".join('<tr><td><a href="/quotes/%s">%s</a></td><td>v%d</td><td>%s</td><td class="num">%s</td><td>%s</td><td><a href="/quotes/%s.pdf">Download PDF</a></td></tr>' % (
        esc(q["quote_no"]), esc(q["quote_no"]), q["version"], qbadge(q["status"]), usd(q["total"]), esc(fdate(q["valid_until"])), esc(q["quote_no"])) for q in qs)
    make = ""
    if can_edit(req) and d["stage"] in OPEN_STAGES:
        make = ('<form method="post" action="/deals/%d/quotes"><button class="btn small" type="submit">Create quote</button></form>' % d["id"])
    return ('<div class="card" id="quotes"><div class="card-head"><h2>Quotes</h2>%s</div>%s</div>' % (
        make, ('<div class="tablewrap"><table class="data"><thead><tr><th>Quote</th><th>Version</th><th>Status</th><th class="num">Total</th>'
               '<th>Valid until</th><th></th></tr></thead><tbody>%s</tbody></table></div>' % trs) if qs else '<p class="muted">No quotes yet.</p>'))


def qbadge(s):
    return '<span class="qstatus qs-%s">%s</span>' % (esc(s.lower()), esc(s))


def next_quote_no(db):
    last = db.val("SELECT MAX(CAST(SUBSTR(quote_no, 7) AS INTEGER)) FROM quotes WHERE quote_no LIKE 'FQ-26-%'", default=400)
    return "FQ-26-%04d" % (last + 7)


@app.post("/deals/<int:did>/quotes")
def quote_create(req, did):
    db = req.db
    d = _deal(req, did)
    lines = deal_lines(db, d["id"])
    if d["stage"] not in OPEN_STAGES:
        req.flash("error", "Quotes are made while a deal is open.")
        return redirect("/deals/%d#quotes" % d["id"])
    if not lines:
        req.flash("error", "Add products to the deal before creating a quote.")
        return redirect("/deals/%d/products" % d["id"])
    ver = db.val("SELECT MAX(version) FROM quotes WHERE deal_id = ?", (d["id"],), 0) + 1
    snap = [{"description": l["description"], "code": l["code"], "unit": l["unit"], "qty": l["qty"], "unit_price": l["unit_price"],
             "discount_pct": l["discount_pct"] or 0} for l in lines]
    tot = sum(l["total"] for l in lines)
    no = next_quote_no(db)
    created = now_iso(db)
    with db.transaction():
        for q in db.q("SELECT id, quote_no, status FROM quotes WHERE deal_id = ? AND status IN ('Draft', 'Sent')", (d["id"],)):
            db.update("quotes", {"id": q["id"]}, {"status": "Superseded"})
            db.log(actor(req), "quote.superseded", "quotes", q["quote_no"], {"by": no})
        qid = db.insert("quotes", {"quote_no": no, "deal_id": d["id"], "version": ver, "status": "Draft", "created": created,
                                   "valid_until": (today(db) + dt.timedelta(days=30)).isoformat(), "total": tot, "contact_id": d["contact_id"],
                                   "user_id": req.account["id"], "sent_at": None,
                                   "terms": "50% deposit on signature, balance on completion. Prices in US dollars, before tax.", "notes": None,
                                   "lines": json.dumps(snap)})
        db.insert("files", {"deal_id": d["id"], "account_id": d["account_id"], "name": "Quote %s.pdf" % no, "kind": "quote", "ref": no, "size": 0,
                            "ctype": "application/pdf", "sha256": None, "uploaded": created, "user_id": req.account["id"],
                            "description": "Quote version %d" % ver, "source": "quote"})
    db.log(actor(req), "quote.created", "quotes", no, {"deal_id": d["id"], "version": ver, "total": tot, "lines": len(snap)})
    req.flash("ok", "Created quote %s (version %d, %s). It is a draft until you mark it sent or email it." % (no, ver, usd(tot)))
    return redirect("/quotes/%s" % no)


def _quote(req, no):
    q = req.db.q1("SELECT q.*, d.name AS deal, d.account_id, a.name AS account FROM quotes q JOIN deals d ON d.id = q.deal_id "
                  "JOIN accounts a ON a.id = d.account_id WHERE q.quote_no = ?", (no.upper(),))
    if not q:
        raise not_found("No quote with this number.")
    q["lines"] = json.loads(q["lines"])
    for l in q["lines"]:
        l["total"] = line_total(l)
    return q


@app.get("/quotes")
def quotes_list(req):
    db = req.db
    where, args = [], []
    st = req.arg("status")
    if st:
        where.append("q.status = ?")
        args.append(st)
    if req.arg("owner"):
        where.append("q.user_id = ?")
        args.append(req.arg("owner"))
    if req.arg("q"):
        where.append("(LOWER(q.quote_no) LIKE ? OR LOWER(d.name) LIKE ?)")
        args += ["%" + req.arg("q").lower() + "%"] * 2
    w = (" WHERE " + " AND ".join(where)) if where else ""
    frm = " FROM quotes q JOIN deals d ON d.id = q.deal_id JOIN accounts a ON a.id = d.account_id"
    total = db.val("SELECT COUNT(*)" + frm + w, args, 0)
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), 25)
    rows = db.q("SELECT q.*, d.name AS deal, a.name AS account" + frm + w + " ORDER BY q.created DESC LIMIT 25 OFFSET ?", args + [off])
    trs = "".join('<tr><td><a href="/quotes/%s">%s</a></td><td><a href="/deals/%d">%s</a></td><td>v%d</td><td>%s</td><td class="num">%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
        esc(q["quote_no"]), esc(q["quote_no"]), q["deal_id"], esc(q["deal"]), q["version"], qbadge(q["status"]), usd(q["total"]), esc(fdate(q["created"])),
        esc(fdate(q["valid_until"])), esc(who(db, q["user_id"]))) for q in rows)
    body = """<div class="pagehead"><div><h1>Quotes</h1><div class="sub">%s</div></div></div>
<form class="filterbar" method="get" action="/quotes">%s%s%s<div class="field"><button class="btn primary" type="submit">Apply</button> <a href="/quotes">Clear</a></div></form>
<div class="tablewrap"><table class="data"><thead><tr><th>Quote</th><th>Deal</th><th>Version</th><th>Status</th><th class="num">Total</th><th>Created</th><th>Valid until</th><th>Prepared by</th></tr></thead><tbody>%s</tbody></table></div>%s""" % (
        plural(total, "quote"), field("Search quotes", "q", req.arg("q"), placeholder="Quote number or deal"),
        select("Status", "status", QUOTE_STATUSES, st, blank="Any status"),
        select("Prepared by", "owner", [(u["id"], u["name"]) for u in db.q("SELECT * FROM users WHERE role IN ('Sales', 'Manager') ORDER BY name")], req.arg("owner"), blank="Anyone"),
        trs or '<tr><td colspan="8" class="muted">No quotes match.</td></tr>', pager(req, pg, pages, total, 25, "quotes"))
    return page(req, "Quotes", body, active="quotes")


@app.get("/quotes/<no>")
def quote_page(req, no):
    db = req.db
    if no.lower().endswith(".pdf"):
        return quote_pdf_dl(req, no[:-4])
    q = _quote(req, no)
    c = db.q1("SELECT * FROM contacts WHERE id = ?", (q["contact_id"],)) if q["contact_id"] else None
    trs = "".join('<tr><td>%s<div class="muted" style="font-size:12px">%s</div></td><td class="num">%s %s</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td></tr>' % (
        esc(l["description"]), esc(l.get("code") or ""), qty_text(l["qty"]), esc(l.get("unit") or ""), usd(l["unit_price"]),
        ("%g%%" % l["discount_pct"]) if l.get("discount_pct") else "", usd(l["total"])) for l in q["lines"])
    acts = ['<a class="btn" href="/quotes/%s.pdf">Download PDF</a>' % esc(q["quote_no"])]
    if q["status"] in ("Draft", "Sent") and can_edit(req):
        if c and c["email"] and not c["do_not_email"]:
            acts.append('<a class="btn primary" href="/contacts/%d/email?deal=%d&amp;quote=%s&amp;template=3">Email this quote</a>' % (c["id"], q["deal_id"], esc(q["quote_no"])))
        if q["status"] == "Draft":
            acts.append('<form class="inline-form" method="post" action="/quotes/%s/status"><input type="hidden" name="status" value="Sent"><button class="btn" type="submit">Mark as sent</button></form>' % esc(q["quote_no"]))
        acts.append('<form class="inline-form" method="post" action="/quotes/%s/status"><input type="hidden" name="status" value="Accepted"><button class="btn" type="submit">Mark as accepted</button></form>' % esc(q["quote_no"]))
        acts.append('<form class="inline-form" method="post" action="/quotes/%s/status"><input type="hidden" name="status" value="Declined"><button class="btn danger" type="submit">Mark as declined</button></form>' % esc(q["quote_no"]))
    body = """<div class="pagehead"><div><div class="crumbs"><a href="/quotes">Quotes</a> / <a href="/deals/%d">%s</a></div><h1>Quote %s</h1><div class="sub">Version %d | %s | prepared by %s on %s</div></div></div>
<div class="grid3"><div class="card"><h3>For</h3><p><a href="/accounts/%d">%s</a><br>%s</p></div><div class="card"><h3>Valid until</h3><p>%s</p><p class="muted">%s</p></div>
<div class="card"><h3>Total</h3><p class="bignum">%s</p><p class="muted">Before tax</p></div></div>
<div class="card"><h2>Lines</h2><div class="tablewrap"><table class="data"><thead><tr><th>Item</th><th class="num">Quantity</th><th class="num">Unit price</th><th class="num">Discount</th><th class="num">Total</th></tr></thead><tbody>%s</tbody>
<tfoot><tr><td colspan="4">Total</td><td class="num"><strong>%s</strong></td></tr></tfoot></table></div><p class="muted">Terms: %s</p>%s</div>
<div class="actions">%s</div>""" % (
        q["deal_id"], esc(q["deal"]), esc(q["quote_no"]), q["version"], qbadge(q["status"]), esc(who(db, q["user_id"])), esc(fdate(q["created"])),
        q["account_id"], esc(q["account"]), ("Attn: %s %s" % (esc(c["first"]), esc(c["last"]))) if c else "", esc(fdate(q["valid_until"])),
        ("Sent %s" % esc(fdatetime(q["sent_at"]))) if q["sent_at"] and q["status"] != "Draft" else "Not sent yet", usd(q["total"]), trs, usd(q["total"]),
        esc(q["terms"] or ""), ('<p>%s</p>' % esc(q["notes"])) if q["notes"] else "", "".join(acts))
    return page(req, "Quote " + q["quote_no"], body, active="quotes")


@app.post("/quotes/<no>/status")
def quote_status(req, no):
    db = req.db
    q = _quote(req, no)
    st = req.field("status")
    allowed = {"Draft": ("Sent", "Accepted", "Declined"), "Sent": ("Accepted", "Declined")}.get(q["status"], ())
    if st not in allowed:
        req.flash("error", "A %s quote cannot be marked %s." % (q["status"].lower(), st.lower() or "that"))
        return redirect("/quotes/%s" % q["quote_no"])
    upd = {"status": st}
    if st == "Sent" or (st in ("Accepted", "Declined") and not q["sent_at"]):
        upd["sent_at"] = now_iso(db)
    db.update("quotes", {"quote_no": q["quote_no"]}, upd)
    db.log(actor(req), "quote.%s" % st.lower(), "quotes", q["quote_no"], {"deal_id": q["deal_id"], "from": q["status"], "to": st})
    msg = {"Sent": "Marked %s as sent.", "Accepted": "Marked %s as accepted. Mark the deal won once the agreement is signed.",
           "Declined": "Marked %s as declined."}[st] % q["quote_no"]
    req.flash("ok", msg)
    return redirect("/quotes/%s" % q["quote_no"])


def quote_pdf_bytes(db, q):
    pdf = PDF(title="Quote %s" % q["quote_no"], author="Fernlow Workspace Co.", subject=q["deal"])
    pdf.rect(0, 0, 612, 70, fill="#2b2a6e")
    pdf.text(48, 42, "Fernlow Workspace Co.", 18, "F2", "#ffffff")
    pdf.text(564, 34, "QUOTE", 16, "F2", "#ffffff", align="right")
    pdf.text(564, 52, q["quote_no"] + "  |  version %d" % q["version"], 9, "F1", "#d9d7ff", align="right")
    y = 100
    c = db.q1("SELECT * FROM contacts WHERE id = ?", (q["contact_id"],)) if q["contact_id"] else None
    pdf.text(48, y, "PREPARED FOR", 7.5, "F2", "#6b7080")
    pdf.text(48, y + 14, q["account"], 11, "F2")
    if c:
        pdf.text(48, y + 28, "Attn: %s %s, %s" % (c["first"], c["last"], c["title"] or ""), 9)
    pdf.text(330, y, "DETAILS", 7.5, "F2", "#6b7080")
    for i, (k, v) in enumerate((("Project", q["deal"]), ("Date", fdate(q["created"])), ("Valid until", fdate(q["valid_until"])),
                                ("Prepared by", who(db, q["user_id"])), ("Status", q["status"]))):
        pdf.text(330, y + 14 + i * 13, k, 9, "F1", "#6b7080")
        pdf.text(410, y + 14 + i * 13, v[:42], 9)
    y += 100
    rows = [[l["description"][:60], "%s %s" % (qty_text(l["qty"]), l.get("unit") or ""), usd(l["unit_price"]),
             ("%g%%" % l["discount_pct"]) if l.get("discount_pct") else "", usd(l["total"])] for l in q["lines"]]
    y = pdf.table(48, y, [("Item", 236, "left"), ("Quantity", 80, "right"), ("Unit price", 70, "right"), ("Discount", 50, "right"), ("Total", 80, "right")],
                  rows, size=8.5, zebra="#f6f6fb")
    y += 14
    pdf.line(380, y, 564, y, 1.2, "#2b2a6e")
    pdf.text(380, y + 16, "Total before tax", 10, "F2")
    pdf.text(564, y + 16, usd(q["total"]), 11, "F2", align="right")
    y += 40
    pdf.text(48, y, "TERMS", 7.5, "F2", "#6b7080")
    pdf.para(48, y + 13, q["terms"] or "", 500, 9)
    if q["notes"]:
        pdf.text(48, y + 46, "NOTES", 7.5, "F2", "#6b7080")
        pdf.para(48, y + 59, q["notes"], 500, 9)
    pdf.text(48, 760, "Fernlow Workspace Co.  |  1418 NW Kestrel Ave, Suite 300, Portland, OR 97209  |  (503) 555-0142  |  fernlow.test", 7.5, "F1", "#6b7080")
    return pdf.output()


@app.get("/quotes/<no>.pdf")
def quote_pdf_dl(req, no):
    q = _quote(req, no)
    req.db.log(actor(req), "quote.downloaded", "quotes", q["quote_no"], {"deal_id": q["deal_id"]})
    return download(quote_pdf_bytes(req.db, q), "application/pdf", "Fernlow quote %s.pdf" % q["quote_no"])


# section: files
def _upload_dir(db):
    p = os.path.join(db.state_dir, "uploads")
    os.makedirs(p, exist_ok=True)
    return p


def files_card(req, deal=None, account=None):
    db = req.db
    if deal:
        rows = db.q("SELECT * FROM files WHERE deal_id = ? ORDER BY uploaded DESC", (deal["id"],))
        action = "/deals/%d/files" % deal["id"]
    else:
        rows = db.q("SELECT f.*, d.name AS deal FROM files f LEFT JOIN deals d ON d.id = f.deal_id WHERE f.account_id = ? ORDER BY f.uploaded DESC", (account["id"],))
        action = "/accounts/%d/files" % account["id"]
    trs = "".join('<tr><td><a href="/files/%d/download">%s</a><div class="muted" style="font-size:12px">%s</div></td><td>%s</td><td>%s</td></tr>' % (
        f["id"], esc(f["name"]), esc(f["description"] or "") + ((" | " + esc(f["deal"])) if account and f.get("deal") else ""),
        esc(who(db, f["user_id"])), esc(fdate(f["uploaded"]))) for f in rows)
    up = ""
    if can_edit(req):
        up = ('<form method="post" action="%s" enctype="multipart/form-data" class="upload-form">%s%s<button class="btn small" type="submit">Upload</button></form>'
              % (action, field("File", "file", None, type_="file", fid="up_file"), field("File description", "description", "", fid="up_desc")))
    return '<div class="card" id="files"><h2>Files</h2>%s%s</div>' % (
        ('<table class="data"><thead><tr><th>Name</th><th>Added by</th><th>Date</th></tr></thead><tbody>%s</tbody></table>' % trs) if rows else '<p class="muted">No files yet.</p>', up)


def _save_upload(req, deal_id, account_id):
    db = req.db
    f = req.files.get("file")
    if not f or not f.get("filename"):
        req.flash("error", "Choose a file to upload.")
        return False
    if len(f["data"]) > MAX_UPLOAD:
        req.flash("error", "Files can be at most 10 MB.")
        return False
    if not f["data"]:
        req.flash("error", "The file %s is empty." % f["filename"])
        return False
    sha = hashlib.sha256(f["data"]).hexdigest()
    fid = db.insert("files", {"deal_id": deal_id, "account_id": account_id, "name": os.path.basename(f["filename"])[:180], "kind": "upload", "ref": None,
                              "size": len(f["data"]), "ctype": f["ctype"] or "application/octet-stream", "sha256": sha, "uploaded": now_iso(db),
                              "user_id": req.account["id"], "description": req.field("description")[:200] or None, "source": "upload"})
    with open(os.path.join(_upload_dir(db), "%d.bin" % fid), "wb") as out:
        out.write(f["data"])
    db.log(actor(req), "file.uploaded", "files", fid, {"name": f["filename"], "size": len(f["data"]), "sha256": sha, "deal_id": deal_id, "account_id": account_id})
    req.flash("ok", "Uploaded %s." % f["filename"])
    return True


@app.post("/deals/<int:did>/files")
def deal_file_upload(req, did):
    d = _deal(req, did)
    _save_upload(req, d["id"], d["account_id"])
    return redirect("/deals/%d#files" % d["id"])


@app.post("/accounts/<int:aid>/files")
def account_file_upload(req, aid):
    a = req.db.q1("SELECT * FROM accounts WHERE id = ?", (aid,))
    if not a:
        raise not_found()
    _save_upload(req, None, a["id"])
    return redirect("/accounts/%d#files" % a["id"])


def _generated_pdf(db, f):
    d = db.q1("SELECT d.*, a.name AS account, a.city FROM deals d JOIN accounts a ON a.id = d.account_id WHERE d.id = ?", (f["deal_id"],)) if f["deal_id"] else None
    pdf = PDF(title=f["name"], author="Fernlow Workspace Co.")
    pdf.text(48, 60, f["name"][:-4] if f["name"].endswith(".pdf") else f["name"], 16, "F2")
    pdf.text(48, 80, "Fernlow Workspace Co.  |  %s" % (d["name"] if d else ""), 9, "F1", "#6b7080")
    y = 112
    if f["kind"] == "floorplan" and d:
        pdf.rect(48, y, 516, 360, stroke="#2b2a6e", width=1.4)
        n = max(4, min(30, (d["headcount"] or 12)))
        cols = 6
        for i in range(n):
            x0 = 70 + (i % cols) * 78
            y0 = y + 24 + (i // cols) * 48
            if y0 > y + 250:
                break
            pdf.rect(x0, y0, 60, 30, stroke="#7a7fa0")
        pdf.rect(400, y + 270, 150, 76, fill="#eceafd", stroke="#2b2a6e")
        pdf.text(410, y + 312, "Meeting room", 9, "F2")
        pdf.text(48, y + 386, "Layout for about %d people in %s sq ft. Workstations at 60 x 30 in; aisles 44 in." % (d["headcount"] or 0, "{:,}".format(d["sq_ft"] or 0)), 9)
        pdf.text(48, y + 400, "For pricing only. Not for construction.", 8, "F1", "#6b7080")
    elif f["kind"] == "survey" and d:
        rows = [["Usable area", "%s sq ft" % "{:,}".format(d["sq_ft"] or 0)], ["Headcount today", str(d["headcount"] or "")],
                ["Ceiling height", "9 ft 6 in"], ["Power and data", "Perimeter only; floor boxes needed in the open area"],
                ["Existing furniture", "About 60% reusable after cleaning"], ["Access", "Freight elevator, loading dock until 4 PM"]]
        pdf.table(48, y, [("Item", 160, "left"), ("Finding", 356, "left")], rows, size=9)
    elif f["kind"] == "agreement" and d:
        pdf.para(48, y, "This agreement between Fernlow Workspace Co. and %s covers %s for a fixed price of %s, as set out in the accepted quote. "
                 "A 50%% deposit is due on signature and the balance on completion. Both parties have signed below." % (d["account"], d["name"], usd(d["amount"])), 500, 10)
        pdf.text(48, y + 120, "Signed for Fernlow: Renata Hale, Principal", 10)
        pdf.text(48, y + 140, "Signed for the client: on file", 10)
    else:
        pdf.para(48, y, f["description"] or "", 500, 10)
    return pdf.output()


@app.get("/files/<int:fid>/download")
def file_download(req, fid):
    db = req.db
    f = db.q1("SELECT * FROM files WHERE id = ?", (fid,))
    if not f:
        raise not_found()
    if f["source"] == "upload":
        path = os.path.join(_upload_dir(db), "%d.bin" % f["id"])
        if not os.path.exists(path):
            raise not_found("The file is no longer available.")
        data = open(path, "rb").read()
        ctype = f["ctype"]
    elif f["kind"] == "quote":
        q = _quote(req, f["ref"])
        data, ctype = quote_pdf_bytes(db, q), "application/pdf"
    else:
        data, ctype = _generated_pdf(db, f), "application/pdf"
    db.log(actor(req), "file.downloaded", "files", f["id"], {"name": f["name"]})
    return download(data, ctype, f["name"])
