# Tarnwick Supply invoices, payments, statements and quote requests
"""Money and quotes.

Plain words: the invoice list with balances and ageing, each invoice with its PDF and a way to pay it, the
statement of open items, and quote requests: asking for prices on a set of items (or custom work), reading the
answer, downloading it and accepting it, which turns it into an order.
"""
import datetime as dt

from sitekit.app import redirect, not_found, download
from sitekit.html import (esc, money, fdate, fdatetime, field, textarea, select, radios, pager, paginate, parse_date, parse_money,
                          plural, sort_link, csv_bytes)
from core import (app, page, badge, customer, can_order, can_approve, user_name, today, now_iso, next_quote_no, next_order_no,
                  addr_text, open_balance, unbilled, cart_lines, PAY_METHODS, add_business_days, allocate_stock)
import docs
import emails
import pricing

INV_STATUSES = ["Open", "Overdue", "Partially paid", "Paid"]


def _inv(req, no):
    i = req.db.q1("SELECT * FROM invoices WHERE invoice_no = ?", (no.upper(),))
    if not i:
        raise not_found("We could not find invoice %s." % no)
    return i


def _inv_filter(req):
    st = req.arg("status")
    q = req.arg("q")
    where, args = [], []
    if st == "Unpaid":
        where.append("i.status IN ('Open', 'Overdue', 'Partially paid')")
    elif st:
        where.append("i.status = ?")
        args.append(st)
    if q:
        t = "%" + q.lower() + "%"
        where.append("(LOWER(i.invoice_no) LIKE ? OR LOWER(i.order_no) LIKE ? OR LOWER(o.po_number) LIKE ? OR LOWER(o.job_ref) LIKE ?)")
        args += [t, t, t, t]
    d1, d2 = parse_date(req.arg("from")), parse_date(req.arg("to"))
    if d1:
        where.append("i.issued >= ?")
        args.append(d1.isoformat())
    if d2:
        where.append("i.issued <= ?")
        args.append(d2.isoformat())
    sort = req.arg("sort") or "issued:desc"
    key, _, dr = sort.partition(":")
    col = {"issued": "i.issued", "due": "i.due", "total": "i.total_cents", "invoice": "i.invoice_no", "balance": "(i.total_cents - i.paid_cents)"}.get(key, "i.issued")
    return (" WHERE " + " AND ".join(where)) if where else "", args, "%s %s, i.invoice_no DESC" % (col, "ASC" if dr == "asc" else "DESC"), sort


@app.get("/invoices")
def invoices(req):
    db = req.db
    cust = customer(db)
    wsql, args, order, sort = _inv_filter(req)
    frm = " FROM invoices i JOIN orders o ON o.order_no = i.order_no"
    total = db.val("SELECT COUNT(*)" + frm + wsql, args, 0)
    per = 25
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    rows = db.q("SELECT i.*, o.po_number, o.job_ref" + frm + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?", args + [per, off])
    bal = open_balance(db)
    overdue = db.val("SELECT SUM(total_cents - paid_cents) FROM invoices WHERE status = 'Overdue'", default=0)
    avail = (cust["credit_limit_cents"] or 0) - bal - unbilled(db)
    trs = "".join('<tr><td><a href="/invoices/%s"><strong>%s</strong></a></td><td>%s</td><td>%s</td><td><a href="/orders/%s">%s</a></td><td>%s</td><td>%s</td>'
                  '<td class="num">%s</td><td class="num">%s</td><td><a href="/invoices/%s/pdf">Download PDF</a></td></tr>'
                  % (esc(i["invoice_no"]), esc(i["invoice_no"]), esc(fdate(i["issued"])), esc(fdate(i["due"])), esc(i["order_no"]), esc(i["order_no"]),
                     esc(i["po_number"] or ""), badge(i["status"]), money(i["total_cents"]), money(i["total_cents"] - i["paid_cents"]), esc(i["invoice_no"])) for i in rows)
    head = "".join("<th%s>%s</th>" % (cls, sort_link(req, k, t, sort) if k else t) for k, t, cls in (
        ("invoice", "Invoice", ""), ("issued", "Date", ""), ("due", "Due", ""), (None, "Order", ""), (None, "PO number", ""), (None, "Status", ""),
        ("total", "Amount", ' class="num"'), ("balance", "Balance", ' class="num"'), (None, "", "")))
    exp = "/invoices/export.csv" + (("?" + req.query_string) if req.query_string else "")
    body = """<div class="doc-head"><h1>Invoices and payments</h1><div class="actions" style="margin:0"><a class="btn" href="/invoices/statement.pdf">Download statement (PDF)</a><a class="btn" href="%s">Export CSV</a></div></div>
<div class="tiles"><div class="tile"><div class="k">Open balance</div><div class="v">%s</div><div class="s">%s unpaid</div></div><div class="tile%s"><div class="k">Overdue</div><div class="v">%s</div><div class="s">Past the due date</div></div>
<div class="tile"><div class="k">Credit limit</div><div class="v">%s</div><div class="s">Terms %s</div></div><div class="tile"><div class="k">Available credit</div><div class="v">%s</div><div class="s">After open orders</div></div></div>
<form class="filterbar" method="get" action="/invoices">%s%s%s%s<div class="field"><button class="btn dark" type="submit">Filter</button> <a href="/invoices">Reset</a></div></form>
<div class="tablewrap"><table class="data"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>%s""" % (
        esc(exp), money(bal), plural(db.val("SELECT COUNT(*) FROM invoices WHERE status IN ('Open','Overdue','Partially paid')", default=0), "invoice"),
        " warn" if overdue else "", money(overdue), money(cust["credit_limit_cents"]), esc(cust["terms"]), money(max(0, avail)),
        field("Search invoices", "q", req.arg("q"), placeholder="Invoice, order, PO or job"),
        select("Status", "status", [("Unpaid", "All unpaid")] + INV_STATUSES, req.arg("status"), blank="Any status"),
        field("Issued from", "from", req.arg("from"), type_="date"), field("Issued to", "to", req.arg("to"), type_="date"),
        head, trs or '<tr><td colspan="9" class="muted">No invoices match.</td></tr>', pager(req, pg, pages, total, per, "invoices"))
    return page(req, "Invoices", body, active="invoices", crumbs=[("Invoices",)])


@app.get("/invoices/export.csv")
def invoices_csv(req):
    db = req.db
    wsql, args, order, _ = _inv_filter(req)
    rows = db.q("SELECT i.*, o.po_number, o.job_ref FROM invoices i JOIN orders o ON o.order_no = i.order_no" + wsql + " ORDER BY " + order, args)
    out = [[i["invoice_no"], i["issued"], i["due"], i["order_no"], i["po_number"] or "", i["job_ref"] or "", i["status"],
            "%.2f" % (i["total_cents"] / 100.0), "%.2f" % (i["paid_cents"] / 100.0), "%.2f" % ((i["total_cents"] - i["paid_cents"]) / 100.0)] for i in rows]
    db.log(req.account["email"], "invoices.exported", "invoices", None, {"rows": len(out), "query": req.query_string})
    return download(csv_bytes(["Invoice", "Date", "Due", "Order", "PO number", "Job reference", "Status", "Amount", "Paid", "Balance"], out),
                    "text/csv; charset=utf-8", "tarnwick-invoices-%s.csv" % today(db).isoformat())


@app.get("/invoices/statement.pdf")
def statement(req):
    req.db.log(req.account["email"], "statement.downloaded", None, None)
    return download(docs.statement_pdf(req.db), "application/pdf", "Tarnwick-statement-%s.pdf" % today(req.db).isoformat())


@app.get("/invoices/<no>")
def invoice_page(req, no):
    db = req.db
    i = _inv(req, no)
    o = db.q1("SELECT * FROM orders WHERE order_no = ?", (i["order_no"],))
    lines = db.q("SELECT * FROM order_lines WHERE order_no = ? ORDER BY line_no", (i["order_no"],))
    pays = db.q("SELECT * FROM payments WHERE invoice_no = ? ORDER BY paid_at", (i["invoice_no"],))
    bal = i["total_cents"] - i["paid_cents"]
    trs = "".join('<tr><td>%s</td><td>%s</td><td class="num">%d</td><td class="num">%s</td><td class="num">%s</td></tr>' % (
        esc(l["sku"]), esc(l["name"]), l["qty_shipped"] or l["qty"], money(l["unit_cents"]), money((l["qty_shipped"] or l["qty"]) * l["unit_cents"])) for l in lines)
    pay_rows = "".join('<tr><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td></tr>' % (esc(fdate(p["paid_at"])), esc(p["method"]), esc(p["reference"] or ""), money(p["amount_cents"])) for p in pays)
    if i["paid_at"] and not pays:
        pay_rows = '<tr><td>%s</td><td>ACH</td><td>%s</td><td class="num">%s</td></tr>' % (esc(fdate(i["paid_at"])), esc(i["pay_ref"] or ""), money(i["paid_cents"]))
    elif i["status"] == "Partially paid" and not pays:
        pay_rows = '<tr><td></td><td>ACH</td><td>%s</td><td class="num">%s</td></tr>' % (esc(i["pay_ref"] or ""), money(i["paid_cents"]))
    pay_form = ""
    if bal > 0 and can_approve(req):
        pay_form = """<div class="card"><h2>Pay this invoice</h2><form method="post" action="/invoices/%s/pay"><div class="form-row">%s%s</div>%s%s
<button class="btn primary" type="submit">Submit payment</button></form></div>""" % (
            esc(i["invoice_no"]), field("Payment amount", "amount", "%.2f" % (bal / 100.0), required=True, hint="Up to the balance of %s" % money(bal)),
            field("Payment date", "date", today(db).isoformat(), type_="date", required=True),
            select("Pay from", "method", PAY_METHODS, PAY_METHODS[0], required=True),
            field("Your reference", "reference", "", hint="Optional, for example your check run or remittance number"))
    elif bal > 0:
        pay_form = '<p class="muted">Only administrators and approvers can pay invoices online.</p>'
    late = ""
    if i["status"] == "Overdue":
        late = '<div class="flash error">This invoice is %s overdue.</div>' % plural((today(db) - dt.date.fromisoformat(i["due"])).days, "day")
    body = """%s<div class="doc-head"><div><h1>Invoice %s</h1><div class="sub">Issued %s, due %s | Order <a href="/orders/%s">%s</a> | PO %s</div></div><div>%s</div></div>
<div class="actions"><a class="btn dark" href="/invoices/%s/pdf">Download invoice (PDF)</a></div>
<div class="cols-r" style="margin-top:14px"><div><div class="card"><h2>Lines billed</h2><table class="data"><thead><tr><th>Item</th><th>Description</th><th class="num">Qty</th><th class="num">Unit price</th><th class="num">Amount</th></tr></thead><tbody>%s</tbody></table>
<table class="totals" style="margin-top:12px"><tr><td>Subtotal</td><td class="num">%s</td></tr><tr><td>Freight</td><td class="num">%s</td></tr><tr><td>Sales tax</td><td class="num">%s</td></tr><tr class="grand"><td>Invoice total</td><td class="num">%s</td></tr><tr><td>Paid</td><td class="num">%s</td></tr><tr><td><strong>Balance due</strong></td><td class="num"><strong>%s</strong></td></tr></table></div>
<div class="card"><h2>Payments</h2><table class="data"><thead><tr><th>Date</th><th>Method</th><th>Reference</th><th class="num">Amount</th></tr></thead><tbody>%s</tbody></table></div></div>
<div>%s<div class="card"><h3>Remit to</h3><p class="addr">%s</p></div></div></div>""" % (
        late, esc(i["invoice_no"]), esc(fdate(i["issued"])), esc(fdate(i["due"])), esc(i["order_no"]), esc(i["order_no"]), esc(o["po_number"] or "none"),
        badge(i["status"]), esc(i["invoice_no"]), trs, money(i["subtotal_cents"]), money(i["freight_cents"]), money(i["tax_cents"]), money(i["total_cents"]),
        money(i["paid_cents"]), money(bal), pay_rows or '<tr><td colspan="4" class="muted">No payments yet.</td></tr>', pay_form, esc("\n".join(docs.REMIT)))
    return page(req, "Invoice %s" % i["invoice_no"], body, active="invoices", crumbs=[("Invoices", "/invoices"), (i["invoice_no"],)])


@app.get("/invoices/<no>/pdf")
def invoice_pdf(req, no):
    i = _inv(req, no)
    req.db.log(req.account["email"], "invoice.downloaded", "invoices", i["invoice_no"])
    return download(docs.invoice_pdf(req.db, i), "application/pdf", "Tarnwick-invoice-%s.pdf" % i["invoice_no"])


@app.post("/invoices/<no>/pay")
def invoice_pay(req, no):
    db = req.db
    i = _inv(req, no)
    bal = i["total_cents"] - i["paid_cents"]
    if not can_approve(req) or bal <= 0:
        req.flash("error", "This invoice cannot be paid online.")
        return redirect("/invoices/%s" % i["invoice_no"])
    amt = parse_money(req.field("amount"))
    d = parse_date(req.field("date"))
    method = req.field("method")
    if amt is None or amt <= 0:
        req.flash("error", "Enter a payment amount, for example %.2f." % (bal / 100.0))
    elif amt > bal:
        req.flash("error", "The payment (%s) is more than the balance due (%s)." % (money(amt), money(bal)))
    elif not d or d < today(db) or d > today(db) + dt.timedelta(days=60):
        req.flash("error", "Choose a payment date from today up to 60 days ahead.")
    elif method not in PAY_METHODS:
        req.flash("error", "Choose an account to pay from.")
    else:
        paid = i["paid_cents"] + amt
        st = "Paid" if paid >= i["total_cents"] else "Partially paid"
        ref = req.field("reference") or None
        db.insert("payments", {"invoice_no": i["invoice_no"], "user_id": req.account["id"], "paid_at": d.isoformat(), "amount_cents": amt, "method": method, "reference": ref})
        db.ex("UPDATE invoices SET paid_cents = ?, status = ?, paid_at = ?, pay_ref = ? WHERE invoice_no = ?",
              (paid, st, d.isoformat() if st == "Paid" else i["paid_at"], ref or i["pay_ref"], i["invoice_no"]))
        db.log(req.account["email"], "invoice.paid", "invoices", i["invoice_no"], {"amount_cents": amt, "status": st, "date": d.isoformat(), "reference": ref})
        emails.payment_received(db, req.account["email"], req.account["id"], i["invoice_no"], amt, ref)
        req.flash("ok", "Payment of %s scheduled for %s. Invoice %s is now %s." % (money(amt), fdate(d), i["invoice_no"], st.lower()))
    return redirect("/invoices/%s" % i["invoice_no"])


# section: quotes
@app.get("/quotes")
def quotes(req):
    db = req.db
    st = req.arg("status")
    where, args = "", []
    if st:
        where, args = " WHERE status = ?", [st]
    rows = db.q("SELECT q.*, (SELECT COUNT(*) FROM quote_lines l WHERE l.quote_no = q.quote_no) AS n, "
                "(SELECT SUM(quoted_cents * qty) FROM quote_lines l WHERE l.quote_no = q.quote_no) AS goods FROM quotes q" + where + " ORDER BY created DESC", args)
    trs = "".join('<tr><td><a href="/quotes/%s"><strong>%s</strong></a></td><td>%s<div class="muted" style="font-size:12.5px">%s</div></td><td>%s</td><td>%s</td><td class="num">%d</td><td>%s</td><td class="num">%s</td></tr>'
                  % (esc(q["quote_no"]), esc(q["quote_no"]), esc(q["title"] or ""), esc(q["job_ref"] or ""), esc(fdate(q["created"])), esc(fdate(q["valid_until"]) or ""),
                     q["n"], badge(q["status"]), money((q["goods"] or 0) + (q["freight_cents"] or 0)) if q["goods"] else "") for q in rows)
    sts = ["Submitted", "In review", "Quoted", "Accepted", "Declined", "Expired"]
    body = """<div class="doc-head"><h1>Quotes</h1><div class="actions" style="margin:0"><a class="btn primary" href="/quotes/new">Request a quote</a></div></div>
<form class="filterbar" method="get" action="/quotes">%s<div class="field"><button class="btn dark" type="submit">Filter</button></div></form>
<div class="tablewrap"><table class="data"><thead><tr><th>Quote</th><th>Project</th><th>Requested</th><th>Valid until</th><th class="num">Lines</th><th>Status</th><th class="num">Total</th></tr></thead><tbody>%s</tbody></table></div>""" % (
        select("Status", "status", sts, st, blank="Any status"), trs or '<tr><td colspan="7" class="muted">No quotes.</td></tr>')
    return page(req, "Quotes", body, active="quotes", crumbs=[("Quotes",)])


def _quote_form(req, v, errs, n_lines=6):
    db = req.db
    addrs = db.q("SELECT * FROM addresses WHERE active = 1 AND kind LIKE '%Ship%' ORDER BY label")
    n = max(n_lines, int(v.get("line_count") or 0))
    rows = "".join('<tr><td class="line-no">%d</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
        i, field("Item number or description %d" % i, "desc_%d" % i, v.get("desc_%d" % i, ""), error=errs.get("desc_%d" % i)),
        field("Quantity %d" % i, "qty_%d" % i, v.get("qty_%d" % i, ""), type_="number", min="1", error=errs.get("qty_%d" % i)),
        field("Target unit price %d" % i, "target_%d" % i, v.get("target_%d" % i, ""), error=errs.get("target_%d" % i))) for i in range(1, n + 1))
    body = """<h1>Request a quote</h1><p class="muted">For volume pricing, custom pieces or anything not in the catalog. Your account manager answers within two business days.</p>
<form method="post" action="/quotes/new"><input type="hidden" name="line_count" value="%d"><div class="card"><h2>Project</h2><div class="form-row">%s%s</div><div class="form-row">%s%s</div></div>
<div class="card"><h2>Items</h2>%s<table class="data"><thead><tr><th>#</th><th>Item number or description</th><th>Quantity</th><th>Target unit price (optional)</th></tr></thead><tbody id="qlines">%s</tbody></table>
<div class="actions"><button class="btn small" type="button" data-add-line="#qlines">Add another line</button></div></div>
<div class="card">%s<div class="actions"><button class="btn primary" type="submit">Submit quote request</button><a class="btn" href="/quotes">Cancel</a></div></div></form>""" % (
        n, field("Project name", "title", v.get("title", ""), required=True, error=errs.get("title")),
        field("Job reference", "job", v.get("job", ""), error=errs.get("job")),
        field("Needed by", "needed", v.get("needed", ""), type_="date", required=True, error=errs.get("needed")),
        select("Deliver to", "address", [(a["id"], a["label"]) for a in addrs], v.get("address", ""), required=True, blank="Choose an address", error=errs.get("address")),
        ('<div class="flash error">%s</div>' % esc(errs["lines"])) if errs.get("lines") else "", rows,
        textarea("Notes for your account manager", "notes", v.get("notes", ""), rows=4, hint="Finishes, phasing, site access, anything that affects the price."))
    return page(req, "Request a quote", body, active="quotes", crumbs=[("Quotes", "/quotes"), ("Request a quote",)])


@app.get("/quotes/new")
def quote_new(req):
    return _quote_form(req, {}, {})


@app.post("/quotes/new")
def quote_new_post(req):
    db = req.db
    v = {k: vs[0] for k, vs in req.form.items()}
    errs = {}
    if not v.get("title", "").strip():
        errs["title"] = "Give the project a name."
    d = parse_date(v.get("needed", ""))
    if not d:
        errs["needed"] = "Enter the date you need the items by."
    elif d < add_business_days(today(db), 3):
        errs["needed"] = "Quotes need at least three business days; choose %s or later." % fdate(add_business_days(today(db), 3))
    addr = None
    try:
        addr = db.q1("SELECT * FROM addresses WHERE id = ? AND active = 1", (int(v.get("address") or 0),))
    except ValueError:
        pass
    if not addr:
        errs["address"] = "Choose where the items go."
    n = int(v.get("line_count") or 6) if str(v.get("line_count") or "6").isdigit() else 6
    lines = []
    for i in range(1, min(n, 40) + 1):
        desc = (v.get("desc_%d" % i) or "").strip()
        qty_t = (v.get("qty_%d" % i) or "").strip()
        tgt_t = (v.get("target_%d" % i) or "").strip()
        if not desc and not qty_t and not tgt_t:
            continue
        if not desc:
            errs["desc_%d" % i] = "Enter an item number or a description."
            continue
        try:
            qty = int(qty_t)
            if qty < 1:
                raise ValueError
        except ValueError:
            errs["qty_%d" % i] = "Enter a whole number of 1 or more."
            continue
        tgt = None
        if tgt_t:
            tgt = parse_money(tgt_t)
            if tgt is None or tgt <= 0:
                errs["target_%d" % i] = "Enter a price such as 125.00, or leave it empty."
                continue
        sku = None
        up = desc.upper()
        if up.startswith("TW-"):
            p = db.q1("SELECT sku, name FROM products WHERE sku = ?", (up.split()[0],))
            if not p:
                errs["desc_%d" % i] = "Item %s is not in the catalog. Describe it instead." % up.split()[0]
                continue
            sku, desc = p["sku"], p["name"]
        lines.append((sku, desc[:200], qty, tgt))
    if not lines and not any(k.startswith(("desc_", "qty_", "target_")) for k in errs):
        errs["lines"] = "Add at least one item."
    if errs:
        return _quote_form(req, v, errs)
    qno = next_quote_no(db)
    with db.transaction():
        db.insert("quotes", {"quote_no": qno, "user_id": req.account["id"], "created": now_iso(db), "status": "Submitted", "title": v["title"].strip()[:120],
                             "job_ref": (v.get("job") or "").strip() or None, "needed_by": d.isoformat(), "ship_address_id": addr["id"],
                             "notes": (v.get("notes") or "").strip() or None, "valid_until": None, "rep_note": None, "responded_at": None,
                             "freight_cents": None, "order_no": None})
        for n_, (sku, desc, qty, tgt) in enumerate(lines, 1):
            db.insert("quote_lines", {"quote_no": qno, "line_no": n_, "sku": sku, "description": desc, "qty": qty, "target_cents": tgt, "quoted_cents": None})
    db.log(req.account["email"], "quote.requested", "quotes", qno, {"title": v["title"].strip(), "needed_by": d.isoformat(), "ship_to": addr["label"],
                                                                    "lines": [{"sku": s, "description": de, "qty": q, "target_cents": t} for s, de, q, t in lines]})
    emails.quote_requested(db, req.account["email"], req.account["id"], qno)
    req.flash("ok", "Quote request %s is sent to your account manager." % qno)
    return redirect("/quotes/%s" % qno)


@app.post("/quotes/from-cart")
def quote_from_cart(req):
    db = req.db
    lines = cart_lines(db, req.account["id"])
    if not lines:
        return redirect("/cart")
    v = {"line_count": str(max(6, len(lines)))}
    for i, l in enumerate(lines, 1):
        v["desc_%d" % i] = l["sku"]
        v["qty_%d" % i] = str(l["qty"])
    return _quote_form(req, v, {})


def _quote(req, no):
    q = req.db.q1("SELECT * FROM quotes WHERE quote_no = ?", (no.upper(),))
    if not q:
        raise not_found("We could not find quote %s." % no)
    return q


@app.get("/quotes/<no>")
def quote_page(req, no):
    db = req.db
    q = _quote(req, no)
    lines = db.q("SELECT * FROM quote_lines WHERE quote_no = ? ORDER BY line_no", (q["quote_no"],))
    addr = db.q1("SELECT * FROM addresses WHERE id = ?", (q["ship_address_id"],))
    goods = sum((l["quoted_cents"] or 0) * l["qty"] for l in lines)
    trs = "".join('<tr><td>%d</td><td>%s</td><td>%s</td><td class="num">%d</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td></tr>' % (
        l["line_no"], ('<a href="/product/%s">%s</a>' % (esc(l["sku"]), esc(l["sku"]))) if l["sku"] else "Custom", esc(l["description"]), l["qty"],
        money(l["target_cents"]) if l["target_cents"] else "", money(l["quoted_cents"]) if l["quoted_cents"] is not None else "Pending",
        money(l["quoted_cents"] * l["qty"]) if l["quoted_cents"] is not None else "") for l in lines)
    accept = ""
    if q["status"] == "Quoted" and can_order(req):
        accept = """<div class="card"><h2>Accept this quote</h2><p>Accepting places an order at the quoted prices, shipped to %s by LTL freight or ground as needed.</p>
<form method="post" action="/quotes/%s/accept">%s<div class="actions"><button class="btn primary" type="submit">Accept quote and place order</button></div></form>
<form method="post" action="/quotes/%s/decline" style="margin-top:10px">%s<button class="btn danger small" type="submit">Decline quote</button></form></div>""" % (
            esc(addr["label"] if addr else ""), esc(q["quote_no"]), field("PO number", "po", "", required=True), esc(q["quote_no"]),
            select("Reason for declining", "reason", ["Price too high", "Lead time too long", "Project cancelled", "Bought elsewhere", "Other"], "", blank="Choose a reason"))
    body = """<div class="doc-head"><div><h1>Quote %s</h1><div class="sub">%s | Requested %s by %s</div></div><div>%s</div></div>
<div class="actions">%s</div>
<div class="grid3" style="margin-top:12px"><div class="card"><h3>Project</h3><table class="kv"><tr><th>Job reference</th><td>%s</td></tr><tr><th>Needed by</th><td>%s</td></tr><tr><th>Deliver to</th><td>%s</td></tr></table></div>
<div class="card"><h3>Pricing</h3><table class="kv"><tr><th>Goods</th><td>%s</td></tr><tr><th>Freight to site</th><td>%s</td></tr><tr><th>Quote total</th><td><strong>%s</strong></td></tr><tr><th>Valid until</th><td>%s</td></tr></table></div>
<div class="card"><h3>Notes</h3><p>%s</p>%s</div></div>
<div class="card"><h2>Lines</h2><table class="data"><thead><tr><th>#</th><th>Item</th><th>Description</th><th class="num">Qty</th><th class="num">Your target</th><th class="num">Quoted price</th><th class="num">Amount</th></tr></thead><tbody>%s</tbody></table></div>%s""" % (
        esc(q["quote_no"]), esc(q["title"] or ""), esc(fdate(q["created"])), esc(user_name(db, q["user_id"])), badge(q["status"]),
        ('<a class="btn dark" href="/quotes/%s/pdf">Download quote (PDF)</a>' % esc(q["quote_no"])) if q["status"] not in ("Submitted", "In review") else "",
        esc(q["job_ref"] or ""), esc(fdate(q["needed_by"])), esc(addr["label"] if addr else ""), money(goods) if goods else "Pending",
        money(q["freight_cents"]) if q["freight_cents"] is not None else "Pending", money(goods + (q["freight_cents"] or 0)) if goods else "Pending",
        esc(fdate(q["valid_until"]) or "Pending"), esc(q["notes"] or "None"),
        ('<p><strong>From your account manager:</strong> %s</p>' % esc(q["rep_note"])) if q["rep_note"] else "", trs, accept)
    if q["order_no"]:
        body += '<p>Ordered as <a href="/orders/%s">%s</a>.</p>' % (esc(q["order_no"]), esc(q["order_no"]))
    return page(req, "Quote %s" % q["quote_no"], body, active="quotes", crumbs=[("Quotes", "/quotes"), (q["quote_no"],)])


@app.get("/quotes/<no>/pdf")
def quote_pdf(req, no):
    q = _quote(req, no)
    if q["status"] in ("Submitted", "In review"):
        req.flash("info", "The quote document is ready once your account manager has priced it.")
        return redirect("/quotes/%s" % q["quote_no"])
    req.db.log(req.account["email"], "quote.downloaded", "quotes", q["quote_no"])
    return download(docs.quote_pdf(req.db, q), "application/pdf", "Tarnwick-quote-%s.pdf" % q["quote_no"])


@app.post("/quotes/<no>/accept")
def quote_accept(req, no):
    db = req.db
    q = _quote(req, no)
    if q["status"] != "Quoted" or not can_order(req):
        req.flash("error", "Quote %s cannot be accepted now." % q["quote_no"])
        return redirect("/quotes/%s" % q["quote_no"])
    if q["valid_until"] and q["valid_until"] < today(db).isoformat():
        req.flash("error", "Quote %s expired on %s. Ask for a new quote." % (q["quote_no"], fdate(q["valid_until"])))
        return redirect("/quotes/%s" % q["quote_no"])
    po = req.field("po")
    if not po:
        req.flash("error", "Enter a PO number to accept the quote.")
        return redirect("/quotes/%s" % q["quote_no"])
    dup = db.q1("SELECT order_no FROM orders WHERE UPPER(po_number) = UPPER(?) AND status != 'Cancelled'", (po,))
    if dup:
        req.flash("error", "PO number %s is already used on order %s." % (po, dup["order_no"]))
        return redirect("/quotes/%s" % q["quote_no"])
    lines = db.q("SELECT * FROM quote_lines WHERE quote_no = ? ORDER BY line_no", (q["quote_no"],))
    addr = db.q1("SELECT * FROM addresses WHERE id = ?", (q["ship_address_id"],))
    sub = sum(l["quoted_cents"] * l["qty"] for l in lines)
    fr = q["freight_cents"] or 0
    tx = pricing.tax(addr["state"], sub, fr)
    ono = next_order_no(db)
    with db.transaction():
        db.insert("orders", {"order_no": ono, "po_number": po, "job_ref": q["job_ref"], "user_id": req.account["id"], "placed_at": now_iso(db),
                             "status": "Processing", "ship_address_id": addr["id"], "ship_to": addr_text(addr), "ship_method": "LTL Freight",
                             "requested_date": q["needed_by"], "subtotal_cents": sub, "freight_cents": fr, "tax_cents": tx, "total_cents": sub + fr + tx,
                             "notes": "From quote %s" % q["quote_no"], "quote_no": q["quote_no"], "source": "Quote",
                             "approved_by": req.account["name"] if req.account["role"] in ("Administrator", "Approver") else None,
                             "cancelled_at": None, "cancel_reason": None, "est_delivery": q["needed_by"], "email_to": req.account["email"],
                             "approved_at": now_iso(db)})
        for n, l in enumerate(lines, 1):
            db.insert("order_lines", {"order_no": ono, "line_no": n, "sku": l["sku"] or "CUSTOM", "name": l["description"], "qty": l["qty"],
                                      "unit_cents": l["quoted_cents"], "qty_shipped": 0, "qty_backordered": 0})
            if l["sku"]:
                allocate_stock(db, l["sku"], l["qty"])
        db.ex("UPDATE quotes SET status = 'Accepted', order_no = ? WHERE quote_no = ?", (ono, q["quote_no"]))
    db.log(req.account["email"], "quote.accepted", "quotes", q["quote_no"], {"order": ono, "po": po, "total_cents": sub + fr + tx})
    db.log(req.account["email"], "order.placed", "orders", ono, {"po": po, "total_cents": sub + fr + tx, "status": "Processing", "source": "Quote",
                                                                 "quote": q["quote_no"], "lines": [{"sku": l["sku"], "qty": l["qty"], "unit_cents": l["quoted_cents"]} for l in lines]})
    emails.order_placed(db, req.account["email"], ono)
    req.flash("ok", "Quote %s is accepted and placed as order %s." % (q["quote_no"], ono))
    return redirect("/orders/%s" % ono)


@app.post("/quotes/<no>/decline")
def quote_decline(req, no):
    db = req.db
    q = _quote(req, no)
    if q["status"] != "Quoted":
        req.flash("error", "Quote %s cannot be declined now." % q["quote_no"])
    else:
        reason = req.field("reason") or "No reason given"
        db.ex("UPDATE quotes SET status = 'Declined' WHERE quote_no = ?", (q["quote_no"],))
        db.log(req.account["email"], "quote.declined", "quotes", q["quote_no"], {"reason": reason})
        req.flash("ok", "Quote %s is declined." % q["quote_no"])
    return redirect("/quotes/%s" % q["quote_no"])
