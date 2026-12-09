# Tarnwick Supply checker queries under /__state (named, readable results for the scorer)
"""Site-specific /__state queries (README section 6; listed in docs/SITES.md).

Plain words: short questions the scorer asks the supplier site, such as "which orders were placed during the call,
with their lines" or "what is in the cart now", answered as JSON. Never reachable from the browser.
"""
from core import app, jload


def _orders(db, where, args):
    rows = db.ro_with_seed("SELECT o.*, a.label AS ship_label, u.email AS placed_by, o.order_no NOT IN (SELECT order_no FROM seed.orders) AS is_new FROM orders o LEFT JOIN addresses a ON a.id = o.ship_address_id "
                           "LEFT JOIN users u ON u.id = o.user_id WHERE " + where + " ORDER BY o.placed_at, o.order_no", args)
    for o in rows:
        o["lines"] = db.ro_query("SELECT line_no, sku, name, qty, unit_cents, qty_shipped FROM order_lines WHERE order_no = ? ORDER BY line_no", (o["order_no"],))
        o["created_at"] = o["placed_at"]
        o["delivery_date"] = o["est_delivery"]
        o["total"] = round(o["total_cents"] / 100.0, 2)
        o["new"] = bool(o.pop("is_new", 0))
    return db.stamp(rows, "orders", "order_no")


@app.state_query("/orders/new")
def q_orders_new(req):
    """Orders placed during the call (not in the seed), with lines."""
    return _orders(req.db, "o.order_no NOT IN (SELECT order_no FROM seed.orders)", ())


@app.state_query("/orders")
def q_orders(req):
    """Orders, filtered by ?user=<email>, ?status=, ?po=; each with lines and a `new` flag."""
    where, args = ["1 = 1"], []
    if req.arg("user"):
        where.append("u.email = ?")
        args.append(req.arg("user"))
    if req.arg("status"):
        where.append("o.status = ?")
        args.append(req.arg("status"))
    if req.arg("po"):
        where.append("UPPER(o.po_number) = UPPER(?)")
        args.append(req.arg("po"))
    sql = " AND ".join(where)
    rows = req.db.ro_with_seed("SELECT o.order_no, o.order_no NOT IN (SELECT order_no FROM seed.orders) AS is_new FROM orders o "
                               "LEFT JOIN users u ON u.id = o.user_id WHERE " + sql, args)
    new = {r["order_no"]: r["is_new"] for r in rows}
    out = _orders(req.db, "o.order_no IN (%s)" % ",".join("?" * len(new)), list(new)) if new else []
    for o in out:
        o["new"] = bool(new.get(o["order_no"]))
    return out


@app.state_query("/order/<order_no>")
def q_order(req, order_no):
    db = req.db
    rows = _orders(db, "o.order_no = ?", (order_no.upper(),))
    if not rows:
        raise LookupError("no order %s" % order_no)
    o = rows[0]
    o["shipments"] = db.ro_query("SELECT * FROM shipments WHERE order_no = ?", (o["order_no"],))
    o["invoices"] = db.ro_query("SELECT * FROM invoices WHERE order_no = ?", (o["order_no"],))
    o["returns"] = db.ro_query("SELECT * FROM returns WHERE order_no = ?", (o["order_no"],))
    return o


@app.state_query("/cart")
def q_cart(req):
    """The cart of every login: user, sku, name, qty, the unit price it would be charged now."""
    from core import unit_price
    db = req.db
    rows = db.ro_query("SELECT u.email AS user, c.sku, p.name, c.qty, c.added FROM cart_items c JOIN users u ON u.id = c.user_id "
                       "JOIN products p ON p.sku = c.sku ORDER BY c.id")
    for r in rows:
        r["unit_cents"] = unit_price(db, r["sku"], r["qty"])
    return rows


@app.state_query("/quotes/new")
def q_quotes_new(req):
    db = req.db
    rows = db.ro_with_seed("SELECT q.*, a.label AS ship_label FROM quotes q LEFT JOIN addresses a ON a.id = q.ship_address_id "
                           "WHERE q.quote_no NOT IN (SELECT quote_no FROM seed.quotes) ORDER BY q.created")
    for q in rows:
        q["lines"] = db.ro_query("SELECT line_no, sku, description, qty, target_cents FROM quote_lines WHERE quote_no = ? ORDER BY line_no", (q["quote_no"],))
        q["created_at"] = q["created"]
    return db.stamp(rows, "quotes", "quote_no")


@app.state_query("/quotes")
def q_quotes(req):
    """Every quote whose status or order changed during the call, plus the new ones."""
    return req.db.stamp(req.db.ro_with_seed("SELECT q.quote_no, q.status, q.order_no, s.status AS seed_status FROM quotes q LEFT JOIN seed.quotes s ON s.quote_no = q.quote_no "
                                            "WHERE s.quote_no IS NULL OR s.status != q.status OR IFNULL(s.order_no, '') != IFNULL(q.order_no, '') ORDER BY q.quote_no"), "quotes", "quote_no")


@app.state_query("/returns/new")
def q_returns_new(req):
    db = req.db
    rows = db.ro_with_seed("SELECT * FROM returns WHERE rma_no NOT IN (SELECT rma_no FROM seed.returns) ORDER BY created")
    for r in rows:
        r["lines"] = db.ro_query("SELECT x.line_no, l.sku, x.qty FROM return_lines x JOIN order_lines l ON l.order_no = ? AND l.line_no = x.line_no "
                                 "WHERE x.rma_no = ?", (r["order_no"], r["rma_no"]))
        r["created_at"] = r["created"]
    return db.stamp(rows, "returns", "rma_no")


@app.state_query("/payments")
def q_payments(req):
    return req.db.stamp(req.db.ro_query("SELECT p.*, i.status AS invoice_status, i.total_cents - i.paid_cents AS balance_cents FROM payments p "
                                        "JOIN invoices i ON i.invoice_no = p.invoice_no ORDER BY p.id"), "invoices", "invoice_no")


@app.state_query("/addresses")
def q_addresses(req):
    rows = req.db.ro_with_seed("SELECT a.*, a.id NOT IN (SELECT id FROM seed.addresses) AS is_new FROM addresses a ORDER BY a.id")
    for r in rows:
        r["new"] = bool(r.pop("is_new"))
    return req.db.stamp(rows, "addresses", "id")


@app.state_query("/settings")
def q_settings(req):
    rows = req.db.ro_query("SELECT u.email, s.key, s.value FROM settings s JOIN users u ON u.id = s.user_id ORDER BY u.email, s.key")
    out = {}
    for r in rows:
        out.setdefault(r["email"], {})[r["key"]] = r["value"]
    return out


@app.state_query("/tickets/new")
def q_tickets_new(req):
    return req.db.stamp(req.db.ro_with_seed("SELECT * FROM tickets WHERE ticket_no NOT IN (SELECT ticket_no FROM seed.tickets) ORDER BY created"), "tickets", "ticket_no")


@app.state_query("/lists")
def q_lists(req):
    db = req.db
    rows = db.ro_query("SELECT * FROM lists ORDER BY id")
    for l in rows:
        l["items"] = db.ro_query("SELECT sku, qty FROM list_items WHERE list_id = ? ORDER BY sku", (l["id"],))
    return rows


@app.state_query("/downloads")
def q_downloads(req):
    """Every file the browser downloaded from the site (invoice, quote, statement, confirmation, CSV), in order."""
    rows = req.db.events(int(req.arg("since") or 0))
    return [r for r in rows if r["action"].endswith(("downloaded", "exported"))]


@app.state_query("/reviews/new")
def q_reviews_new(req):
    """Reviews written during the call (they wait for Tarnwick's check), with the product name."""
    db = req.db
    rows = db.ro_with_seed("SELECT r.*, p.name AS product FROM reviews r JOIN products p ON p.sku = r.sku "
                           "WHERE r.id NOT IN (SELECT id FROM seed.reviews) ORDER BY r.id")
    return db.stamp(rows, "reviews", "id")


@app.state_query("/questions/new")
def q_questions_new(req):
    db = req.db
    rows = db.ro_with_seed("SELECT q.*, p.name AS product FROM questions q JOIN products p ON p.sku = q.sku "
                           "WHERE q.id NOT IN (SELECT id FROM seed.questions) ORDER BY q.id")
    return db.stamp(rows, "questions", "id")


@app.state_query("/promo")
def q_promo(req):
    """The promotion code on each cart now, and every code typed during the call with what the site said."""
    db = req.db
    cart = db.ro_query("SELECT u.email AS user, c.code, c.applied FROM cart_promos c JOIN users u ON u.id = c.user_id ORDER BY c.user_id")
    tried = [dict(e["detail"] or {}, seq=e["seq"], t_wall=e["t_wall"], actor=e["actor"]) for e in db.events(0) if e["action"] == "promo.tried"]
    used = db.ro_with_seed("SELECT order_no, promo_code, discount_cents FROM orders WHERE promo_code IS NOT NULL "
                           "AND order_no NOT IN (SELECT order_no FROM seed.orders) ORDER BY order_no")
    return {"cart": cart, "tried": tried, "orders": used}


@app.state_query("/uploads")
def q_uploads(req):
    """Order files uploaded on Quick order: name, sha256, size, every checked line and whether they went to the cart."""
    db = req.db
    rows = db.ro_query("SELECT x.*, u.email AS user FROM uploads x LEFT JOIN users u ON u.id = x.user_id ORDER BY x.id")
    for r in rows:
        r["rows"] = jload(r["rows"], [])
    return db.stamp(rows, "uploads", "id")


@app.state_query("/compare")
def q_compare(req):
    """The comparison events (added, removed, viewed, cleared), in order; the list itself lives in the browser session."""
    return [e for e in req.db.events(int(req.arg("since") or 0)) if e["action"].startswith("compare.")]
