# Tarnwick Supply core: the app object, the page shell, and the catalog, pricing and delivery rules
"""The parts every Tarnwick Supply page uses.

Plain words: this holds the site object, the frame around every page (the header with search and cart, the menu,
the footer), and the business rules: what a product costs at a quantity for this customer, how much is in stock
where, when an order would arrive, and how order, quote and return numbers are handed out.
"""
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.dirname(HERE) not in sys.path:
    sys.path.insert(0, os.path.dirname(HERE))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from sitekit.app import App, HttpError, not_found, redirect  # noqa: E402,F401
from sitekit.html import esc, money, fdate, fdatetime, plural, stars  # noqa: E402,F401
import pricing  # noqa: E402

VERSION = "supplier-2"
SITE_NAME = "Tarnwick Supply"
REP_PHONE = "(503) 555-0187"
PAY_METHODS = ["ACH from checking ending 4471 (Tidewell Bank)", "Company card ending 2208"]
ROLES_ORDER = ("Administrator", "Approver", "Buyer")
ROLES_APPROVE = ("Administrator", "Approver")

app = App("supplier", VERSION, HERE, public_paths=("/signin", "/signin/help"))
app.novalidate = True   # the server checks every form and writes its message next to the field


def load_account(db, key):
    return db.q1("SELECT * FROM users WHERE email = ? AND active = 1", (key,))


app.load_account = load_account
app.account_key = lambda row: row["email"]


# section: small helpers
def today(db):
    return db.clock.today()


def now_iso(db):
    return db.clock.iso()


def jload(v, default=None):
    if v is None or v == "":
        return default
    if isinstance(v, (list, dict)):
        return v
    try:
        return json.loads(v)
    except ValueError:
        return default


def slug_status(s):
    return "st st-" + (s or "").lower().replace(" ", "-")


def badge(s):
    return '<span class="%s">%s</span>' % (slug_status(s), esc(s))


def customer(db):
    return db.q1("SELECT * FROM customer WHERE id = 1")


def can_order(req):
    return bool(req.account) and req.account["role"] in ROLES_ORDER


def can_approve(req):
    return bool(req.account) and req.account["role"] in ROLES_APPROVE


def user_name(db, uid):
    if uid is None:
        return ""
    return db.val("SELECT name FROM users WHERE id = ?", (uid,), "") or ""


def setting(db, uid, key, default=None):
    v = db.val("SELECT value FROM settings WHERE user_id = ? AND key = ?", (uid, key))
    return default if v is None else v


def add_business_days(d, n):
    while n > 0:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def next_business_day(d):
    d += dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


# section: catalog rules
def product(db, sku):
    p = db.q1("SELECT p.*, b.name AS brand, b.slug AS brand_slug, c.name AS category, c.slug AS category_slug, "
              "c.parent_id AS dept_id FROM products p JOIN brands b ON b.id = p.brand_id "
              "JOIN categories c ON c.id = p.category_id WHERE p.sku = ?", (sku,))
    if p:
        p["features"] = jload(p["features"], [])
        p["specs"] = jload(p["specs"], [])
        p["dims"] = jload(p["dims"], {})
    return p


def tiers(db, sku):
    return [(r["min_qty"], r["unit_cents"]) for r in db.q("SELECT min_qty, unit_cents FROM price_tiers WHERE sku = ? ORDER BY min_qty", (sku,))]


def contract(db, sku):
    """The contract price row when it is valid today, else None."""
    c = db.q1("SELECT * FROM contract_prices WHERE sku = ?", (sku,))
    if c and c["valid_to"] and c["valid_to"] < today(db).isoformat():
        return None
    return c


def unit_price(db, sku, qty):
    c = contract(db, sku)
    return pricing.unit_price(tiers(db, sku), max(1, qty), c["unit_cents"] if c else None)


def your_price(db, sku):
    """The price for one unit: the contract price when it is lower than the list price."""
    return unit_price(db, sku, 1)


def stock_rows(db, sku):
    return db.q("SELECT s.*, w.name AS wh_name, w.cutoff FROM stock s JOIN warehouses w ON w.code = s.wh WHERE s.sku = ? "
                "ORDER BY CASE s.wh WHEN 'PDX' THEN 0 WHEN 'KNT' THEN 1 ELSE 2 END", (sku,))


def on_hand(db, sku):
    return db.val("SELECT SUM(on_hand) FROM stock WHERE sku = ?", (sku,), 0)


def next_arrival(db, sku):
    return db.q1("SELECT next_qty, next_date, wh FROM stock WHERE sku = ? AND next_date IS NOT NULL ORDER BY next_date LIMIT 1", (sku,))


def avail_html(db, p, qty=None):
    n = on_hand(db, p["sku"])
    if p["status"] == "Discontinued":
        return '<span class="avail out">Discontinued</span>'
    if n <= 0:
        na = next_arrival(db, p["sku"])
        if na:
            return '<span class="avail out">Backordered, more expected %s</span>' % esc(fdate(na["next_date"]))
        return '<span class="avail out">Out of stock</span>'
    if n < 10:
        return '<span class="avail low">Only %d left</span>' % n
    return '<span class="avail in">In stock (%s)</span>' % "{:,}".format(n)


TRANSIT = {"Ground": 3, "2nd Day": 2, "Next Day": 1, "LTL Freight": 5, "Will Call": 0}


def ship_date(db, sku, qty):
    """The day the line can leave a warehouse: today before the cutoff when stock covers it, else later."""
    now = db.clock.now()
    d = now.date()
    rows = stock_rows(db, sku)
    p = db.q1("SELECT lead_days, freight_class FROM products WHERE sku = ?", (sku,)) or {}
    lead = p.get("lead_days") or 1
    best = None
    for r in rows:
        if r["on_hand"] >= qty:
            hh = int((r["cutoff"] or "3:00 PM").split(":")[0]) + 12
            cand = d if (now.hour < hh and d.weekday() < 5) else next_business_day(d)
            if best is None or cand < best:
                best = cand
    if best is None:
        nd = [r["next_date"] for r in rows if r["next_date"]]
        best = next_business_day(dt.date.fromisoformat(min(nd))) if nd else add_business_days(d, 10)
    if lead > 5:
        best = add_business_days(d, lead)
    return best


def estimate_delivery(db, skus_qty, method):
    """When the whole order arrives (every line in stock or received), by this shipping method."""
    if not skus_qty:
        return None
    leave = max(ship_date(db, s, q) for s, q in skus_qty)
    return add_business_days(leave, TRANSIT.get(method, 3)) if TRANSIT.get(method, 3) else leave


def estimate_first_delivery(db, skus_qty, method):
    """When the first shipment arrives if lines ship as they become available."""
    if not skus_qty:
        return None
    leave = min(ship_date(db, s, min(q, max(1, on_hand(db, s)))) for s, q in skus_qty)
    return add_business_days(leave, TRANSIT.get(method, 3)) if TRANSIT.get(method, 3) else leave


# section: cart
def cart_lines(db, uid):
    rows = db.q("SELECT c.id, c.sku, c.qty, c.note, c.added, p.name, p.unit, p.pack_qty, p.weight_lb, p.status, p.list_cents, "
                "p.shape, p.color_hex, p.accent_hex, p.freight_class, p.moq, b.name AS brand FROM cart_items c "
                "JOIN products p ON p.sku = c.sku JOIN brands b ON b.id = p.brand_id WHERE c.user_id = ? ORDER BY c.id", (uid,))
    for r in rows:
        r["unit_cents"] = unit_price(db, r["sku"], r["qty"])
        r["line_cents"] = r["unit_cents"] * r["qty"]
    return rows


def cart_count(db, uid):
    return db.val("SELECT COUNT(*) FROM cart_items WHERE user_id = ?", (uid,), 0)


def cart_add(db, uid, sku, qty, actor, note=None):
    row = db.q1("SELECT id, qty FROM cart_items WHERE user_id = ? AND sku = ?", (uid, sku))
    if row:
        db.ex("UPDATE cart_items SET qty = ? WHERE id = ?", (row["qty"] + qty, row["id"]))
    else:
        db.insert("cart_items", {"user_id": uid, "sku": sku, "qty": qty, "added": now_iso(db), "note": note})
    db.log(actor, "cart.add", "cart_items", sku, {"sku": sku, "qty": qty})


def allocate_stock(db, sku, qty, sign=-1):
    """Take an order's quantity out of stock (Portland first, then Kent, then West Sacramento), or put it back on a
 cancel (sign=+1, into Portland). Stock never goes below zero; the rest is a backorder."""
    if sign > 0:
        db.ex("UPDATE stock SET on_hand = on_hand + ? WHERE sku = ? AND wh = 'PDX'", (qty, sku))
        return
    left = qty
    for r in stock_rows(db, sku):
        if left <= 0:
            break
        take = min(left, r["on_hand"])
        if take > 0:
            db.ex("UPDATE stock SET on_hand = on_hand - ? WHERE sku = ? AND wh = ?", (take, sku, r["wh"]))
            left -= take


def default_method(db, lines):
    return "LTL Freight" if any(l["freight_class"] == "LTL" for l in lines) else "Ground"


# section: numbers
def next_order_no(db):
    last = db.val("SELECT MAX(CAST(SUBSTR(order_no, 4) AS INTEGER)) FROM orders", default=108000)
    return "SO-%d" % (last + 17)


def next_quote_no(db):
    last = db.val("SELECT MAX(CAST(SUBSTR(quote_no, 6) AS INTEGER)) FROM quotes WHERE quote_no LIKE 'Q-26-%'", default=2800)
    return "Q-26-%04d" % (last + 9)


def next_rma_no(db):
    last = db.val("SELECT MAX(CAST(SUBSTR(rma_no, 5) AS INTEGER)) FROM returns", default=5100)
    return "RMA-%d" % (last + 11)


def next_ticket_no(db):
    last = db.val("SELECT MAX(CAST(SUBSTR(ticket_no, 5) AS INTEGER)) FROM tickets", default=31200)
    return "TKT-%d" % (last + 13)


def addr_text(a):
    parts = [a["company"], ("Attn: " + a["attention"]) if a.get("attention") else None, a["line1"], a.get("line2"),
             "%s, %s %s" % (a["city"], a["state"], a["zip"])]
    return "\n".join(p for p in parts if p)


def open_balance(db):
    return db.val("SELECT SUM(total_cents - paid_cents) FROM invoices WHERE status IN ('Open', 'Overdue', 'Partially paid')", default=0)


def unbilled(db):
    return db.val("SELECT SUM(total_cents) FROM orders WHERE status IN ('Processing', 'Pending approval')", default=0)


# section: the page shell
NAV = [("catalog", "/catalog", "Shop by department"), ("quick", "/quick-order", "Quick order"), ("lists", "/lists", "Saved lists"),
       ("orders", "/orders", "Orders"), ("quotes", "/quotes", "Quotes"), ("invoices", "/invoices", "Invoices"),
       ("returns", "/returns", "Returns")]


def departments(db):
    return db.q("SELECT * FROM categories WHERE parent_id IS NULL ORDER BY sort")


def page(req, title, body, active=None, crumbs=None, q="", dept=""):
    db = req.db
    acct = req.account
    uid = acct["id"] if acct else 0
    cust = customer(db)
    n_cart = cart_count(db, uid)
    cart_total = sum(l["line_cents"] for l in cart_lines(db, uid)) if n_cart else 0
    unread = db.val("SELECT COUNT(*) FROM notices n WHERE NOT EXISTS (SELECT 1 FROM notice_reads r WHERE r.notice_id = n.id "
                    "AND r.user_id = ?)", (uid,), 0)
    depts = departments(db)
    dept_opts = "".join('<option value="%s"%s>%s</option>' % (esc(d["slug"]), " selected" if d["slug"] == dept else "", esc(d["name"]))
                        for d in depts)
    menu = "".join('<a href="/c/%s">%s</a>' % (esc(d["slug"]), esc(d["name"])) for d in depts)
    nav = "".join('<a href="%s"%s>%s</a>' % (href, ' class="on"' if key == active else "", esc(text)) for key, href, text in NAV[1:])
    flashes = "".join('<div class="flash %s" role="status">%s</div>' % (esc(k), esc(t)) for k, t in req.pop_flashes())
    crumb_html = ""
    if crumbs:
        parts = ['<a href="/">Home</a>']
        for c in crumbs:
            parts.append('<a href="%s">%s</a>' % (esc(c[1]), esc(c[0])) if len(c) > 1 and c[1] else esc(c[0]))
        crumb_html = '<nav class="crumbs" aria-label="Breadcrumb">%s</nav>' % '<span class="sep">/</span>'.join(parts)
    who = acct["name"] if acct else ""
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s | Tarnwick Supply</title>
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="/static/site.css"></head>
<body>
<div class="utility"><div class="wrap"><div>Account %(acct_no)s<span class="sep">|</span>%(cust)s<span class="sep">|</span>Terms: %(terms)s</div>
<div>Your account manager: %(rep)s, %(rep_phone)s<span class="sep">|</span><a href="/notices">Notices%(unread)s</a><span class="sep">|</span><a href="/support">Help and support</a><span class="sep">|</span><a href="/signout">Sign out</a></div></div></div>
<header class="masthead"><div class="wrap">
<a class="logo" href="/"><img src="/static/logo.svg" alt="Tarnwick Supply home"></a>
<form class="searchbar" action="/search" method="get" role="search">
<label class="sr-only" for="hdr_dept">Department</label><select id="hdr_dept" name="dept"><option value="">All departments</option>%(dept_opts)s</select>
<label class="sr-only" for="hdr_q">Search products</label><input id="hdr_q" type="search" name="q" value="%(q)s" placeholder="Search by product, brand, SKU or part number">
<button type="submit">Search</button></form>
<div class="acct-box"><strong>%(who)s</strong><a href="/account">My account</a></div>
<a class="cart-btn" href="/cart" aria-label="Cart">Cart <span class="count">%(n_cart)d</span><span class="sub">%(cart_total)s</span></a>
</div></header>
<nav class="mainnav" aria-label="Main"><div class="wrap">
<div class="dept"><a href="/catalog"%(cat_on)s>Shop by department</a><div class="menu">%(menu)s</div></div>
%(nav)s<a class="right%(support_on)s" href="/account">Account settings</a></div></nav>
<main><div class="wrap">%(crumbs)s%(flashes)s%(body)s</div></main>
<footer class="site"><div class="wrap">
<div><img src="/static/favicon.svg" alt="" width="28" height="28"><p><strong style="color:#fff">Tarnwick Supply</strong><br>Workplace products for businesses in the Pacific Northwest and California since 1987.<br>Portland DC: 2900 NW Yeon Ridge Rd, Portland, OR 97210</p></div>
<div><h4>Ordering</h4><ul><li><a href="/quick-order">Quick order</a></li><li><a href="/quotes/new">Request a quote</a></li><li><a href="/lists">Saved lists</a></li><li><a href="/brands">Brands</a></li></ul></div>
<div><h4>Your account</h4><ul><li><a href="/orders">Order history</a></li><li><a href="/invoices">Invoices and payments</a></li><li><a href="/returns">Returns</a></li><li><a href="/account/addresses">Addresses</a></li></ul></div>
<div><h4>Help</h4><ul><li><a href="/support">Contact support</a></li><li><a href="/notices">Notices</a></li><li>Customer care (800) 555-0123</li><li>Mon to Fri, 6 AM to 6 PM Pacific</li></ul></div>
</div></footer>
<script src="/static/site.js"></script>
</body></html>""" % {
        "title": esc(title), "acct_no": esc(cust["account_no"]), "cust": esc(cust["name"]), "terms": esc(cust["terms"]),
        "rep": esc(cust["rep_name"]), "rep_phone": esc(cust["rep_phone"]),
        "unread": ('<span class="badge-n">%d</span>' % unread) if unread else "", "dept_opts": dept_opts,
        "q": esc(q), "who": esc(who), "n_cart": n_cart, "cart_total": money(cart_total) if n_cart else "",
        "menu": menu, "nav": nav, "cat_on": ' class="on"' if active == "catalog" else "",
        "support_on": " on" if active == "account" else "", "crumbs": crumb_html, "flashes": flashes, "body": body}


def render_error(req, status, title, message):
    body = '<div class="card" style="max-width:640px;margin:30px auto;text-align:center"><h1>%s</h1><p>%s</p><p><a class="btn" href="/">Go to the home page</a> <a class="btn" href="/catalog">Shop by department</a></p></div>' % (esc(title), esc(message))
    if req.account is None:
        return "<!doctype html><html><head><meta charset='utf-8'><title>%s</title><link rel='stylesheet' href='/static/site.css'></head><body>%s</body></html>" % (esc(title), body)
    return page(req, title, body)


app.render_error = render_error


def img_url(sku):
    return "/img/p/%s.svg" % sku


def product_card(db, p, return_to="", show_add=True):
    yp = your_price(db, p["sku"])
    lc = p["list_cents"]
    c = contract(db, p["sku"])
    price = '<div class="price">%s <span class="unit">/ %s</span></div>' % (money(yp), esc(p["unit"]))
    if c and c["unit_cents"] <= yp:
        price += '<div class="yours">Contract price (list %s)</div>' % money(lc)
    elif len(tiers(db, p["sku"])) > 1:
        price += '<div class="yours" style="color:var(--ink2)">Volume pricing available</div>'
    add = ""
    if show_add and p["status"] != "Discontinued":
        add = ('<form method="post" action="/cart/add"><input type="hidden" name="sku" value="%s"><input type="hidden" name="next" value="%s">'
               '<div><label class="qty-label" for="qty_%s">Qty</label><input class="qtybox" style="width:58px!important;padding:6px" '
               'type="number" min="1" id="qty_%s" name="qty" value="1"></div><button class="btn primary small" type="submit">Add to cart</button></form>'
               % (esc(p["sku"]), esc(return_to), esc(p["sku"]), esc(p["sku"])))
    tag = ' <span class="st st-new">New</span>' if p["status"] == "New" else (' <span class="st st-discontinued">Discontinued</span>' if p["status"] == "Discontinued" else "")
    rating = ""
    s = db.q1("SELECT s1 + s2 + s3 + s4 + s5 AS n, (s1 + 2 * s2 + 3 * s3 + 4 * s4 + 5 * s5) * 1.0 / MAX(1, s1 + s2 + s3 + s4 + s5) AS avg "
              "FROM rating_summary WHERE sku = ?", (p["sku"],))
    if s and s["n"]:
        rating = '<div class="rating-mini">%s <span class="muted">(%s)</span></div>' % (stars(s["avg"]), "{:,}".format(s["n"]))
    cmp_btn = ""
    if show_add:
        cmp_btn = ('<form class="cmp" method="post" action="/compare/add"><input type="hidden" name="sku" value="%s"><input type="hidden" name="next" value="%s">'
                   '<button class="btn link small" type="submit">Compare</button></form>' % (esc(p["sku"]), esc(return_to or "/compare")))
    return ('<div class="pcard"><a class="img" href="/product/%s" tabindex="-1" aria-hidden="true"><img src="%s" alt="" loading="lazy"></a><div class="brand">%s</div>'
            '<a class="name" href="/product/%s">%s</a><div class="sku">Item %s%s</div>%s%s<div>%s</div>%s%s</div>') % (
        esc(p["sku"]), img_url(p["sku"]), esc(p["brand"]), esc(p["sku"]), esc(p["name"]), esc(p["sku"]), tag,
        rating, price, avail_html(db, p), add, cmp_btn)
