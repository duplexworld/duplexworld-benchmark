# Tarnwick Supply order pages: history, order detail, approval, cancel, reorder, returns and tracking
"""Order history and everything that happens to an order after it is placed.

Plain words: the order list (search, filters, sorting, pages, a CSV download), each order's page with its lines,
shipments, invoices and returns, and the actions on it: approve, cancel, order again, request a return, download the
confirmation, and follow a parcel.
"""
import datetime as dt

from sitekit.app import redirect, not_found, download
from sitekit.html import (esc, money, fdate, fdatetime, field, textarea, select, radios, pager, paginate, parse_date, plural,
                          sort_link, csv_bytes)
from core import (app, page, badge, customer, can_order, can_approve, user_name, cart_add, today, now_iso, next_rma_no, jload,
                  img_url, add_business_days, allocate_stock)
import docs
import emails

STATUSES = ["Pending approval", "Processing", "Shipped", "Partially shipped", "Delivered", "Cancelled"]
CANCEL_REASONS = ["Ordered in error", "Client changed the specification", "Duplicate order", "Found a better price", "Delivery date too late", "Other"]
RETURN_REASONS = ["Damaged in transit", "Wrong item shipped", "Ordered in error", "Defective", "Product recall", "No longer needed"]


def _order(req, no):
    o = req.db.q1("SELECT * FROM orders WHERE order_no = ?", (no.upper(),))
    if not o:
        raise not_found("We could not find order %s." % no)
    return o


def _filtered(req):
    db = req.db
    st = req.arg("status")
    q = req.arg("q")
    d1, d2 = parse_date(req.arg("from")), parse_date(req.arg("to"))
    ship = req.arg("ship_to")
    where, args = [], []
    if st == "Open":
        where.append("o.status IN ('Pending approval', 'Processing', 'Shipped', 'Partially shipped')")
    elif st:
        where.append("o.status = ?")
        args.append(st)
    if q:
        t = "%" + q.lower() + "%"
        where.append("(LOWER(o.order_no) LIKE ? OR LOWER(o.po_number) LIKE ? OR LOWER(o.job_ref) LIKE ? OR o.order_no IN "
                     "(SELECT order_no FROM order_lines WHERE LOWER(sku) LIKE ? OR LOWER(name) LIKE ?))")
        args += [t, t, t, t, t]
    if d1:
        where.append("o.placed_at >= ?")
        args.append(d1.isoformat())
    if d2:
        where.append("o.placed_at < ?")
        args.append((d2 + dt.timedelta(days=1)).isoformat())
    if ship:
        where.append("o.ship_address_id = ?")
        args.append(ship)
    sort = req.arg("sort") or "placed:desc"
    key, _, dr = sort.partition(":")
    col = {"placed": "o.placed_at", "total": "o.total_cents", "order": "o.order_no", "status": "o.status", "po": "o.po_number"}.get(key, "o.placed_at")
    order = "%s %s, o.order_no DESC" % (col, "ASC" if dr == "asc" else "DESC")
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    return wsql, args, order, sort


@app.get("/orders")
def orders(req):
    db = req.db
    wsql, args, order, sort = _filtered(req)
    total = db.val("SELECT COUNT(*) FROM orders o" + wsql, args, 0)
    per = 20
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    rows = db.q("SELECT o.*, a.label AS ship_label, (SELECT COUNT(*) FROM order_lines l WHERE l.order_no = o.order_no) AS n FROM orders o "
                "LEFT JOIN addresses a ON a.id = o.ship_address_id" + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?", args + [per, off])
    addrs = db.q("SELECT id, label FROM addresses ORDER BY label")
    trs = "".join('<tr><td><a href="/orders/%s"><strong>%s</strong></a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class="num">%d</td><td>%s</td><td class="num">%s</td></tr>'
                  % (esc(o["order_no"]), esc(o["order_no"]), esc(fdate(o["placed_at"])), esc(o["po_number"] or ""), esc(o["job_ref"] or ""),
                     esc(o["ship_label"] or ""), o["n"], badge(o["status"]), money(o["total_cents"])) for o in rows)
    filt = """<form class="filterbar" method="get" action="/orders">%s%s%s%s%s<div class="field"><button class="btn dark" type="submit">Filter</button> <a href="/orders">Reset</a></div></form>""" % (
        field("Search orders", "q", req.arg("q"), placeholder="Order, PO, job or item"),
        select("Status", "status", [("Open", "All open orders")] + STATUSES, req.arg("status"), blank="Any status"),
        field("Placed from", "from", req.arg("from"), type_="date"), field("Placed to", "to", req.arg("to"), type_="date"),
        select("Ship to", "ship_to", [(a["id"], a["label"]) for a in addrs], req.arg("ship_to"), blank="Any address"))
    head = "".join("<th%s>%s</th>" % (cls, sort_link(req, k, t, sort) if k else t) for k, t, cls in (
        ("order", "Order", ""), ("placed", "Placed", ""), ("po", "PO number", ""), (None, "Job reference", ""), (None, "Ship to", ""),
        (None, "Lines", ' class="num"'), ("status", "Status", ""), ("total", "Total", ' class="num"')))
    exp = "/orders/export.csv" + (("?" + req.query_string) if req.query_string else "")
    body = """<div class="doc-head"><h1>Order history</h1><div class="actions" style="margin:0"><a class="btn" href="%s">Export CSV</a></div></div>%s
<div class="tablewrap"><table class="data"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>%s""" % (
        esc(exp), filt, head, trs or '<tr><td colspan="8" class="muted">No orders match these filters.</td></tr>', pager(req, pg, pages, total, per, "orders"))
    return page(req, "Order history", body, active="orders", crumbs=[("Orders",)])


@app.get("/orders/export.csv")
def orders_csv(req):
    db = req.db
    wsql, args, order, _ = _filtered(req)
    rows = db.q("SELECT o.*, a.label AS ship_label FROM orders o LEFT JOIN addresses a ON a.id = o.ship_address_id" + wsql + " ORDER BY " + order, args)
    out = [[o["order_no"], o["placed_at"][:10], o["po_number"] or "", o["job_ref"] or "", o["ship_label"] or "", o["ship_method"], o["status"],
            "%.2f" % (o["subtotal_cents"] / 100.0), "%.2f" % (o["freight_cents"] / 100.0), "%.2f" % (o["tax_cents"] / 100.0),
            "%.2f" % (o["total_cents"] / 100.0), user_name(db, o["user_id"])] for o in rows]
    db.log(req.account["email"], "orders.exported", "orders", None, {"rows": len(out), "query": req.query_string})
    return download(csv_bytes(["Order", "Placed", "PO number", "Job reference", "Ship to", "Ship method", "Status", "Subtotal", "Freight", "Tax", "Total", "Placed by"], out),
                    "text/csv; charset=utf-8", "tarnwick-orders-%s.csv" % today(db).isoformat())


@app.get("/orders/<no>")
def order_page(req, no):
    db = req.db
    o = _order(req, no)
    lines = db.q("SELECT l.*, p.unit FROM order_lines l LEFT JOIN products p ON p.sku = l.sku WHERE l.order_no = ? ORDER BY line_no", (o["order_no"],))
    ships = db.q("SELECT s.*, w.name AS wh_name FROM shipments s LEFT JOIN warehouses w ON w.code = s.wh WHERE order_no = ? ORDER BY shipped_at", (o["order_no"],))
    invs = db.q("SELECT * FROM invoices WHERE order_no = ? ORDER BY issued", (o["order_no"],))
    rets = db.q("SELECT * FROM returns WHERE order_no = ? ORDER BY created", (o["order_no"],))
    placed_banner = ""
    if req.arg("placed") == "1":
        if o["status"] == "Pending approval":
            placed_banner = '<div class="flash ok">Thank you. Order %s is placed and is waiting for approval by an approver at %s.</div>' % (esc(o["order_no"]), esc(customer(db)["name"]))
        else:
            placed_banner = '<div class="flash ok">Thank you. Order %s is placed. Estimated delivery: %s. A confirmation was sent to %s.</div>' % (
                esc(o["order_no"]), esc(fdate(o["est_delivery"])), esc(o["email_to"] or req.account["email"]))
    trs = "".join('<tr><td>%d</td><td><img src="%s" alt="" width="40" height="40"></td><td><a href="/product/%s">%s</a><div class="muted" style="font-size:12.5px">Item %s</div></td>'
                  '<td class="num">%d</td><td class="num">%d</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td></tr>'
                  % (l["line_no"], img_url(l["sku"]), esc(l["sku"]), esc(l["name"]), esc(l["sku"]), l["qty"], l["qty_shipped"],
                     str(l["qty_backordered"]) if l["qty_backordered"] else "", money(l["unit_cents"]), money(l["unit_cents"] * l["qty"])) for l in lines)
    ship_html = ""
    for s in ships:
        track = ('<a href="/track/%s">%s</a>' % (esc(s["tracking"]), esc(s["tracking"]))) if s["tracking"] else "Picked up at will call"
        ship_html += '<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td></tr>' % (
            esc(fdate(s["shipped_at"])), esc(s["wh_name"] or ""), esc(s["carrier"]), track, esc(fdate(s["delivered_at"]) or "In transit"),
            plural(s["packages"] or 1, "package"), "%s lb" % s["weight_lb"])
    inv_html = "".join('<tr><td><a href="/invoices/%s">%s</a></td><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td><td><a href="/invoices/%s/pdf">Download PDF</a></td></tr>'
                       % (esc(i["invoice_no"]), esc(i["invoice_no"]), esc(fdate(i["issued"])), esc(fdate(i["due"])), badge(i["status"]), money(i["total_cents"]),
                          esc(i["invoice_no"])) for i in invs)
    ret_html = "".join('<li><a href="/returns/%s">%s</a>, %s, %s</li>' % (esc(r["rma_no"]), esc(r["rma_no"]), esc(r["reason"]), badge(r["status"])) for r in rets)
    acts = ['<a class="btn" href="/orders/%s/confirmation.pdf">Download order confirmation (PDF)</a>' % esc(o["order_no"])]
    if can_order(req):
        acts.append('<form class="inline-form" method="post" action="/orders/%s/reorder"><button class="btn" type="submit">Order again</button></form>' % esc(o["order_no"]))
    if o["status"] == "Pending approval" and can_approve(req):
        acts.append('<form class="inline-form" method="post" action="/orders/%s/approve"><button class="btn primary" type="submit">Approve order</button></form>' % esc(o["order_no"]))
    if o["status"] in ("Pending approval", "Processing") and can_order(req):
        acts.append('<a class="btn danger" href="/orders/%s/cancel">Cancel order</a>' % esc(o["order_no"]))
    if o["status"] in ("Delivered", "Shipped", "Partially shipped") and can_order(req):
        acts.append('<a class="btn" href="/orders/%s/return">Request a return</a>' % esc(o["order_no"]))
    approval = ""
    if o["approved_by"]:
        approval = "<tr><th>Approved by</th><td>%s%s</td></tr>" % (esc(o["approved_by"]), (", " + esc(fdatetime(o["approved_at"]))) if o["approved_at"] else "")
    elif o["status"] == "Pending approval":
        approval = "<tr><th>Approval</th><td>Waiting for an approver (over the %s limit)</td></tr>" % money(customer(db)["approval_limit_cents"])
    cancel = ""
    if o["status"] == "Cancelled":
        cancel = "<tr><th>Cancelled</th><td>%s: %s</td></tr>" % (esc(fdatetime(o["cancelled_at"])), esc(o["cancel_reason"] or ""))
    est = o["est_delivery"]
    if not est and ships and ships[-1]["delivered_at"]:
        est = ships[-1]["delivered_at"]
    body = """%s<div class="doc-head"><div><h1>Order %s</h1><div class="sub">Placed %s by %s | %s</div></div><div>%s</div></div>
<div class="grid3" style="margin-top:12px"><div class="card"><h3>Ship to</h3><div class="addr">%s</div></div>
<div class="card"><h3>Order details</h3><table class="kv"><tr><th>PO number</th><td>%s</td></tr><tr><th>Job reference</th><td>%s</td></tr><tr><th>Ship method</th><td>%s</td></tr>
<tr><th>Requested delivery</th><td>%s</td></tr><tr><th>%s</th><td>%s</td></tr>%s%s%s</table></div>
<div class="card"><h3>Totals</h3><table class="totals" style="width:100%%"><tr><td>Subtotal</td><td class="num">%s</td></tr>%s<tr><td>Freight</td><td class="num">%s</td></tr><tr><td>Sales tax</td><td class="num">%s</td></tr><tr class="grand"><td>Total</td><td class="num">%s</td></tr></table></div></div>
<div class="card"><h2>Items</h2><div class="tablewrap"><table class="data"><thead><tr><th>#</th><th></th><th>Item</th><th class="num">Ordered</th><th class="num">Shipped</th><th class="num">Backordered</th><th class="num">Unit price</th><th class="num">Amount</th></tr></thead><tbody>%s</tbody></table></div>%s</div>
%s%s%s<div class="actions">%s</div>""" % (
        placed_banner, esc(o["order_no"]), esc(fdatetime(o["placed_at"])), esc(user_name(db, o["user_id"]) or "Tarnwick customer care"), esc(o["source"] or "Web"),
        badge(o["status"]), esc(o["ship_to"]), esc(o["po_number"] or ""), esc(o["job_ref"] or ""), esc(o["ship_method"]),
        esc(fdate(o["requested_date"]) or "Earliest available"), "Delivered" if o["status"] == "Delivered" else "Estimated delivery",
        esc(fdate(est) or "To be confirmed"), approval, cancel,
        ("<tr><th>Shipping</th><td>%s</td></tr>" % ("Ship everything together" if o.get("ship_complete") else "Ship items as they become available"))
        if any(l["qty_backordered"] for l in lines) else "",
        money(o["subtotal_cents"]), ('<tr><td>Promotion %s</td><td class="num">-%s</td></tr>' % (esc(o["promo_code"] or ""), money(o["discount_cents"]))) if o.get("discount_cents") else "",
        money(o["freight_cents"]) if o["freight_cents"] else "Free", money(o["tax_cents"]), money(o["total_cents"]), trs,
        ('<p class="muted"><strong>Notes:</strong> %s</p>' % esc(o["notes"])) if o["notes"] else "",
        ('<div class="card"><h2>Shipments</h2><div class="tablewrap"><table class="data"><thead><tr><th>Shipped</th><th>From</th><th>Carrier</th><th>Tracking</th><th>Delivered</th><th>Packages</th><th class="num">Weight</th></tr></thead><tbody>%s</tbody></table></div></div>' % ship_html) if ships else "",
        ('<div class="card"><h2>Invoices</h2><div class="tablewrap"><table class="data"><thead><tr><th>Invoice</th><th>Date</th><th>Due</th><th>Status</th><th class="num">Amount</th><th></th></tr></thead><tbody>%s</tbody></table></div></div>' % inv_html) if invs else "",
        ('<div class="card"><h2>Returns</h2><ul>%s</ul></div>' % ret_html) if rets else "", "".join(acts))
    return page(req, "Order %s" % o["order_no"], body, active="orders", crumbs=[("Orders", "/orders"), (o["order_no"],)])


@app.get("/orders/<no>/confirmation.pdf")
def order_pdf(req, no):
    o = _order(req, no)
    req.db.log(req.account["email"], "order.confirmation_downloaded", "orders", o["order_no"])
    return download(docs.order_pdf(req.db, o), "application/pdf", "Tarnwick-order-%s.pdf" % o["order_no"])


@app.post("/orders/<no>/reorder")
def order_reorder(req, no):
    db = req.db
    o = _order(req, no)
    if not can_order(req):
        raise not_found()
    n, skipped = 0, []
    for l in db.q("SELECT l.*, p.status FROM order_lines l LEFT JOIN products p ON p.sku = l.sku WHERE order_no = ?", (o["order_no"],)):
        if l["status"] in (None, "Discontinued"):
            skipped.append(l["sku"])
            continue
        cart_add(db, req.account["id"], l["sku"], l["qty"], req.account["email"], note="reorder %s" % o["order_no"])
        n += 1
    req.flash("ok", "Added %s from order %s to your cart." % (plural(n, "item"), o["order_no"]))
    if skipped:
        req.flash("error", "Not added (discontinued): %s." % ", ".join(skipped))
    return redirect("/cart")


@app.post("/orders/<no>/approve")
def order_approve(req, no):
    db = req.db
    o = _order(req, no)
    if o["status"] != "Pending approval":
        req.flash("error", "Order %s is not waiting for approval." % o["order_no"])
    elif not can_approve(req):
        req.flash("error", "Your login cannot approve orders.")
    else:
        db.ex("UPDATE orders SET status = 'Processing', approved_by = ?, approved_at = ? WHERE order_no = ?", (req.account["name"], now_iso(db), o["order_no"]))
        db.log(req.account["email"], "order.approved", "orders", o["order_no"], {"total_cents": o["total_cents"]})
        emails.order_approved(db, req.account["email"], o["order_no"])
        req.flash("ok", "Approved order %s. It is released to the warehouse." % o["order_no"])
    return redirect("/orders/%s" % o["order_no"])


@app.get("/orders/<no>/cancel")
def order_cancel(req, no):
    o = _order(req, no)
    if o["status"] not in ("Pending approval", "Processing"):
        req.flash("error", "Order %s has shipped or is closed, so it can no longer be cancelled. Request a return instead." % o["order_no"])
        return redirect("/orders/%s" % o["order_no"])
    return _cancel_form(req, o, {}, {})


def _cancel_form(req, o, v, errs):
    body = """<h1>Cancel order %s</h1><div class="card" style="max-width:640px"><p>Order %s was placed on %s for %s. Cancelling releases its stock and it will not be invoiced.</p>
<form method="post" action="/orders/%s/cancel">%s%s<div class="actions"><button class="btn danger" type="submit">Cancel this order</button><a class="btn" href="/orders/%s">Keep the order</a></div></form></div>""" % (
        esc(o["order_no"]), esc(o["order_no"]), esc(fdate(o["placed_at"])), money(o["total_cents"]), esc(o["order_no"]),
        select("Reason", "reason", CANCEL_REASONS, v.get("reason", ""), required=True, blank="Choose a reason", error=errs.get("reason")),
        textarea("Comments", "comments", v.get("comments", ""), rows=3), esc(o["order_no"]))
    return page(req, "Cancel order %s" % o["order_no"], body, active="orders", crumbs=[("Orders", "/orders"), (o["order_no"], "/orders/" + o["order_no"]), ("Cancel",)])


@app.post("/orders/<no>/cancel")
def order_cancel_post(req, no):
    db = req.db
    o = _order(req, no)
    if o["status"] not in ("Pending approval", "Processing") or not can_order(req):
        req.flash("error", "Order %s can no longer be cancelled." % o["order_no"])
        return redirect("/orders/%s" % o["order_no"])
    reason = req.field("reason")
    if reason not in CANCEL_REASONS:
        return _cancel_form(req, o, {"reason": reason, "comments": req.field("comments")}, {"reason": "Choose a reason."})
    text = reason + (": " + req.field("comments") if req.field("comments") else "")
    with db.transaction():
        db.ex("UPDATE orders SET status = 'Cancelled', cancelled_at = ?, cancel_reason = ? WHERE order_no = ?", (now_iso(db), text, o["order_no"]))
        for l in db.q("SELECT l.sku, l.qty FROM order_lines l JOIN products p ON p.sku = l.sku WHERE l.order_no = ?", (o["order_no"],)):
            allocate_stock(db, l["sku"], l["qty"], sign=+1)
    db.log(req.account["email"], "order.cancelled", "orders", o["order_no"], {"reason": reason, "was": o["status"]})
    emails.order_cancelled(db, req.account["email"], o["order_no"], text)
    req.flash("ok", "Order %s is cancelled." % o["order_no"])
    return redirect("/orders/%s" % o["order_no"])


# section: returns
def _return_form(req, o, v, errs):
    db = req.db
    lines = db.q("SELECT * FROM order_lines WHERE order_no = ? ORDER BY line_no", (o["order_no"],))
    trs = "".join('<tr><td>%s<div class="muted" style="font-size:12.5px">Item %s</div></td><td class="num">%d</td><td>%s</td></tr>' % (
        esc(l["name"]), esc(l["sku"]), l["qty_shipped"],
        field("Return quantity, line %d" % l["line_no"], "ret_%d" % l["line_no"], v.get("ret_%d" % l["line_no"], ""), type_="number", min="0", max=str(l["qty_shipped"]),
              error=errs.get("ret_%d" % l["line_no"]))) for l in lines)
    body = """<h1>Request a return for order %s</h1><form method="post" action="/orders/%s/return"><div class="cols-r"><div class="card"><h2>Items to return</h2>%s
<table class="data"><thead><tr><th>Item</th><th class="num">Shipped</th><th>Return</th></tr></thead><tbody>%s</tbody></table></div>
<div class="card"><h2>Reason</h2>%s%s%s<div class="actions"><button class="btn primary" type="submit">Submit return request</button><a class="btn" href="/orders/%s">Back to the order</a></div>
<p class="hint">Unused items: within 30 days of delivery. Damaged or defective items: within 90 days. We email a prepaid label within one business day.</p></div></div></form>""" % (
        esc(o["order_no"]), esc(o["order_no"]), ('<div class="field-error">%s</div>' % esc(errs["lines"])) if errs.get("lines") else "", trs,
        select("Reason for return", "reason", RETURN_REASONS, v.get("reason", ""), required=True, blank="Choose a reason", error=errs.get("reason")),
        radios("Resolution", "resolution", [("Credit", "Credit to my account"), ("Replacement", "Send a replacement")], v.get("resolution", "Credit")),
        textarea("Comments", "comments", v.get("comments", ""), rows=3, hint="What happened, and the lot code if this is about a recall."), esc(o["order_no"]))
    return page(req, "Return for %s" % o["order_no"], body, active="returns", crumbs=[("Orders", "/orders"), (o["order_no"], "/orders/" + o["order_no"]), ("Return",)])


@app.get("/orders/<no>/return")
def order_return(req, no):
    o = _order(req, no)
    if o["status"] not in ("Delivered", "Shipped", "Partially shipped"):
        req.flash("error", "Only shipped orders can be returned.")
        return redirect("/orders/%s" % o["order_no"])
    return _return_form(req, o, {}, {})


@app.post("/orders/<no>/return")
def order_return_post(req, no):
    db = req.db
    o = _order(req, no)
    if o["status"] not in ("Delivered", "Shipped", "Partially shipped") or not can_order(req):
        req.flash("error", "Only shipped orders can be returned.")
        return redirect("/orders/%s" % o["order_no"])
    lines = db.q("SELECT * FROM order_lines WHERE order_no = ? ORDER BY line_no", (o["order_no"],))
    v = {k: req.field(k) for k in ("reason", "resolution", "comments")}
    errs, picked = {}, []
    for l in lines:
        k = "ret_%d" % l["line_no"]
        v[k] = req.field(k)
        if not v[k] or v[k] == "0":
            continue
        try:
            n = int(v[k])
        except ValueError:
            n = -1
        if n < 0 or n > l["qty_shipped"]:
            errs[k] = "Enter 0 to %d." % l["qty_shipped"]
        else:
            picked.append((l, n))
    if not picked and not errs:
        errs["lines"] = "Enter a return quantity for at least one item."
    if v["reason"] not in RETURN_REASONS:
        errs["reason"] = "Choose a reason."
    if v["resolution"] not in ("Credit", "Replacement"):
        v["resolution"] = "Credit"
    if errs:
        return _return_form(req, o, v, errs)
    rma = next_rma_no(db)
    with db.transaction():
        db.insert("returns", {"rma_no": rma, "order_no": o["order_no"], "user_id": req.account["id"], "created": now_iso(db), "status": "Requested",
                              "reason": v["reason"], "resolution": v["resolution"], "comments": v["comments"] or None, "credit_cents": None})
        for l, n in picked:
            db.insert("return_lines", {"rma_no": rma, "line_no": l["line_no"], "qty": n})
    db.log(req.account["email"], "return.requested", "returns", rma, {"order": o["order_no"], "reason": v["reason"], "resolution": v["resolution"],
                                                                        "lines": [{"sku": l["sku"], "qty": n} for l, n in picked]})
    emails.return_requested(db, req.account["email"], req.account["id"], rma)
    req.flash("ok", "Return %s is requested. We will email a prepaid label within one business day." % rma)
    return redirect("/returns/%s" % rma)


@app.get("/returns")
def returns(req):
    db = req.db
    rows = db.q("SELECT r.*, (SELECT SUM(qty) FROM return_lines x WHERE x.rma_no = r.rma_no) AS units FROM returns r ORDER BY created DESC")
    trs = "".join('<tr><td><a href="/returns/%s">%s</a></td><td>%s</td><td><a href="/orders/%s">%s</a></td><td>%s</td><td>%s</td><td class="num">%s</td><td>%s</td></tr>'
                  % (esc(r["rma_no"]), esc(r["rma_no"]), esc(fdate(r["created"])), esc(r["order_no"]), esc(r["order_no"]), esc(r["reason"]),
                     esc(r["resolution"] or ""), r["units"] or 0, badge(r["status"])) for r in rows)
    body = '<h1>Returns</h1><p class="muted">To start a return, open the order and choose Request a return.</p><div class="tablewrap"><table class="data"><thead><tr><th>Return</th><th>Requested</th><th>Order</th><th>Reason</th><th>Resolution</th><th class="num">Units</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div>' % (
        trs or '<tr><td colspan="7" class="muted">No returns yet.</td></tr>')
    return page(req, "Returns", body, active="returns", crumbs=[("Returns",)])


@app.get("/returns/<rma>")
def return_page(req, rma):
    db = req.db
    r = db.q1("SELECT * FROM returns WHERE rma_no = ?", (rma.upper(),))
    if not r:
        raise not_found()
    lines = db.q("SELECT x.qty, l.sku, l.name, l.unit_cents FROM return_lines x JOIN order_lines l ON l.order_no = ? AND l.line_no = x.line_no WHERE x.rma_no = ?",
                 (r["order_no"], r["rma_no"]))
    trs = "".join('<tr><td>%s</td><td>%s</td><td class="num">%d</td><td class="num">%s</td></tr>' % (esc(l["sku"]), esc(l["name"]), l["qty"], money(l["qty"] * l["unit_cents"])) for l in lines)
    steps = ["Requested", "Approved", "Awaiting return", "Received", "Credited"]
    cur = steps.index(r["status"]) if r["status"] in steps else 0
    tl = "".join('<li><strong>%s</strong><div class="when">%s</div></li>' % (esc(s), "done" if i <= cur else "next") for i, s in enumerate(steps) if i <= cur + 1)
    body = """<div class="doc-head"><div><h1>Return %s</h1><div class="sub">For order <a href="/orders/%s">%s</a>, requested %s by %s</div></div><div>%s</div></div>
<div class="grid2" style="margin-top:12px"><div class="card"><h3>Details</h3><table class="kv"><tr><th>Reason</th><td>%s</td></tr><tr><th>Resolution</th><td>%s</td></tr><tr><th>Comments</th><td>%s</td></tr><tr><th>Credit</th><td>%s</td></tr></table></div>
<div class="card"><h3>Progress</h3><ul class="timeline">%s</ul></div></div>
<div class="card"><h2>Items</h2><table class="data"><thead><tr><th>Item</th><th>Description</th><th class="num">Quantity</th><th class="num">Value</th></tr></thead><tbody>%s</tbody></table></div>""" % (
        esc(r["rma_no"]), esc(r["order_no"]), esc(r["order_no"]), esc(fdate(r["created"])), esc(user_name(db, r["user_id"])), badge(r["status"]),
        esc(r["reason"]), esc(r["resolution"] or ""), esc(r["comments"] or ""), money(r["credit_cents"]) if r["credit_cents"] else "Not yet credited", tl, trs)
    return page(req, "Return %s" % r["rma_no"], body, active="returns", crumbs=[("Returns", "/returns"), (r["rma_no"],)])


# section: tracking
@app.get("/track/<tracking>")
def track(req, tracking):
    db = req.db
    s = db.q1("SELECT s.*, w.name AS wh_name, w.city, w.state FROM shipments s LEFT JOIN warehouses w ON w.code = s.wh WHERE tracking = ?", (tracking,))
    if not s:
        raise not_found("No shipment has tracking number %s." % tracking)
    o = db.q1("SELECT * FROM orders WHERE order_no = ?", (s["order_no"],))
    dest = o["ship_to"].split("\n")[-1]
    t0 = dt.datetime.fromisoformat(s["shipped_at"])
    ev = [(t0 - dt.timedelta(hours=3), "Label created, waiting for pickup", "%s, %s" % (s["city"], s["state"])),
          (t0, "Picked up by %s" % s["carrier"], "%s, %s" % (s["city"], s["state"]))]
    if s["delivered_at"]:
        t1 = dt.datetime.fromisoformat(s["delivered_at"])
        mid = t0 + (t1 - t0) / 2
        ev += [(mid, "In transit to the destination hub", "Portland, OR" if s["state"] != "OR" else "Troutdale, OR"),
               (t1 - dt.timedelta(hours=4), "Out for delivery", dest), (t1, "Delivered, signed by %s" % ("RECEIVING" if "Job" not in (o["ship_to"] or "") else "SITE CREW"), dest)]
        status = "Delivered"
    else:
        ev += [(t0 + dt.timedelta(hours=9), "Departed facility", "%s, %s" % (s["city"], s["state"]))]
        status = "In transit"
    lis = "".join('<li><strong>%s</strong><div class="when">%s | %s</div></li>' % (esc(e[1]), esc(fdatetime(e[0].isoformat())), esc(e[2])) for e in reversed(ev))
    body = """<h1>Tracking %s</h1><div class="grid2"><div class="card"><h3>%s</h3><table class="kv"><tr><th>Carrier</th><td>%s</td></tr><tr><th>Service</th><td>%s</td></tr><tr><th>Order</th><td><a href="/orders/%s">%s</a></td></tr>
<tr><th>Packages</th><td>%s, %s lb</td></tr><tr><th>Ship to</th><td class="addr">%s</td></tr></table></div><div class="card"><h3>History</h3><ul class="timeline">%s</ul></div></div>""" % (
        esc(tracking), esc(status), esc(s["carrier"]), esc(s["service"]), esc(o["order_no"]), esc(o["order_no"]), plural(s["packages"] or 1, "package"),
        s["weight_lb"], esc(o["ship_to"]), lis)
    return page(req, "Tracking %s" % tracking, body, active="orders", crumbs=[("Orders", "/orders"), (o["order_no"], "/orders/" + o["order_no"]), ("Tracking",)])
