# Tarnwick Supply shopping pages: home, departments, search, product pages, cart, quick order, lists, checkout
"""The pages a buyer uses to find and order products.

Plain words: the home page, the department and search listings (with filters, sorting and pages), each product's
page (price breaks, contract price, stock by warehouse, delivery estimate), the cart, quick order by item number,
saved lists, and checkout, which places the order.
"""
import datetime as dt
import math
import re

from sitekit.app import Response, redirect, not_found, download
from sitekit.html import (esc, money, fdate, fdatetime, field, textarea, select, radios, checkbox, pager, paginate,
                          parse_date, plural, stars, csv_bytes)
import emails
import pricing
from core import (app, page, product, tiers, contract, unit_price, your_price, stock_rows, on_hand, avail_html,
                  product_card, img_url, cart_lines, cart_add, cart_count, default_method, estimate_delivery,
                  customer, badge, can_order, can_approve, next_order_no, addr_text, open_balance, unbilled, today,
                  now_iso, departments, user_name, setting, jload, next_arrival, allocate_stock, estimate_first_delivery)
import images
import compare
import promos
import reviews
from sitekit import tabular

SORTS = [("relevance", "Best match"), ("price_asc", "Price: low to high"), ("price_desc", "Price: high to low"),
         ("name", "Name: A to Z"), ("newest", "Newest first"), ("stock", "Most in stock")]


def _actor(req):
    return req.account["email"] if req.account else None


def _uid(req):
    return req.account["id"]


# section: home
@app.get("/")
def home(req):
    db = req.db
    uid = _uid(req)
    cust = customer(db)
    hour = db.clock.now().hour
    greet = "Good morning" if hour < 12 else ("Good afternoon" if hour < 17 else "Good evening")
    banners = ""
    for n in db.q("SELECT * FROM notices WHERE pinned = 1 ORDER BY posted DESC"):
        tag = "Recall" if n["kind"] == "Product recall" else n["kind"]
        banners += ('<div class="banner high"><span class="tag">%s</span><div><strong>%s</strong><br>%s <a href="/notices/%d">Read the notice</a></div></div>'
                    % (esc(tag), esc(n["title"]), esc(n["summary"]), n["id"]))
    n_open = db.val("SELECT COUNT(*) FROM orders WHERE status IN ('Processing', 'Shipped', 'Partially shipped')", default=0)
    n_pend = db.val("SELECT COUNT(*) FROM orders WHERE status = 'Pending approval'", default=0)
    bal = open_balance(db)
    overdue = db.val("SELECT SUM(total_cents - paid_cents) FROM invoices WHERE status = 'Overdue'", default=0)
    n_over = db.val("SELECT COUNT(*) FROM invoices WHERE status = 'Overdue'", default=0)
    tiles = ('<div class="tiles"><div class="tile"><div class="k">Open orders</div><div class="v">%d</div><div class="s"><a href="/orders?status=Open">View open orders</a></div></div>'
             '<div class="tile"><div class="k">Waiting for approval</div><div class="v">%d</div><div class="s"><a href="/orders?status=Pending+approval">Review orders</a></div></div>'
             '<div class="tile"><div class="k">Open balance</div><div class="v">%s</div><div class="s">Credit limit %s</div></div>'
             '<div class="tile%s"><div class="k">Overdue</div><div class="v">%s</div><div class="s">%s <a href="/invoices?status=Overdue">See invoices</a></div></div></div>'
             % (n_open, n_pend, money(bal), money(cust["credit_limit_cents"]), " warn" if overdue else "", money(overdue),
                plural(n_over, "invoice")))
    recent = db.q("SELECT * FROM orders ORDER BY placed_at DESC LIMIT 6")
    rows = "".join('<tr><td><a href="/orders/%s">%s</a></td><td>%s</td><td>%s</td><td>%s</td><td class="num">%s</td></tr>'
                   % (esc(o["order_no"]), esc(o["order_no"]), esc(fdate(o["placed_at"])), esc(o["po_number"] or ""), badge(o["status"]),
                      money(o["total_cents"])) for o in recent)
    buy_again = db.q("SELECT p.*, b.name AS brand, COUNT(*) AS n FROM order_lines l JOIN orders o ON o.order_no = l.order_no "
                     "JOIN products p ON p.sku = l.sku JOIN brands b ON b.id = p.brand_id WHERE p.status != 'Discontinued' "
                     "AND o.placed_at >= ? GROUP BY p.sku ORDER BY n DESC, p.sku LIMIT 5",
                     ((today(db) - dt.timedelta(days=120)).isoformat(),))
    lists = db.q("SELECT l.*, (SELECT COUNT(*) FROM list_items i WHERE i.list_id = l.id) AS n FROM lists l ORDER BY l.name")
    list_html = "".join('<li><a href="/lists/%d">%s</a> <span class="muted">(%s)</span></li>' % (l["id"], esc(l["name"]), plural(l["n"], "item"))
                        for l in lists)
    depts = "".join('<a class="chip" href="/c/%s">%s</a>' % (esc(d["slug"]), esc(d["name"])) for d in departments(db))
    banners += promos.banner_html(db)
    recent = compare.strip(req, "Recently viewed", compare.recent_list(req)[:5], "/", "recent")
    body = """<h1>%s, %s</h1>%s%s
<div class="cols-r"><div>
<div class="card"><h2>Recent orders</h2><div class="tablewrap"><table class="data"><thead><tr><th>Order</th><th>Placed</th><th>PO number</th><th>Status</th><th class="num">Total</th></tr></thead><tbody>%s</tbody></table></div>
<div class="actions"><a class="btn" href="/orders">All orders</a><a class="btn" href="/invoices">Invoices</a></div></div>
<div class="card"><h2>Buy again</h2><div class="pgrid">%s</div></div>%s
</div><div>
<div class="card"><h2>Quick order</h2><form method="post" action="/quick-order"><input type="hidden" name="from" value="home">
%s%s<button class="btn primary" type="submit">Add to cart</button> <a href="/quick-order">More lines</a></form></div>
<div class="card"><h2>Saved lists</h2><ul>%s</ul><a href="/lists">Manage lists</a></div>
<div class="card"><h2>Departments</h2><div class="chips">%s</div></div>
<div class="card"><h2>Your account manager</h2><p><strong>%s</strong><br><a href="mailto:%s">%s</a><br>%s</p><a class="btn small" href="/quotes/new">Request a quote</a></div>
</div></div>""" % (greet, esc(req.account["name"].split()[0] if req.account["name"] else ""), banners, tiles, rows,
                   "".join(product_card(db, p, "/") for p in buy_again), recent,
                   field("Item number", "sku_1", "", placeholder="TW-12345"), field("Quantity", "qty_1", "1", type_="number", min="1"),
                   list_html, depts, esc(cust["rep_name"]), esc(cust["rep_email"]), esc(cust["rep_email"]), esc(cust["rep_phone"]))
    return page(req, "Home", body, active="home")


# section: departments and listings
@app.get("/catalog")
def catalog(req):
    db = req.db
    cards = []
    for d in departments(db):
        subs = db.q("SELECT c.*, (SELECT COUNT(*) FROM products p WHERE p.category_id = c.id) AS n FROM categories c WHERE parent_id = ? ORDER BY sort", (d["id"],))
        sample = db.q1("SELECT p.* FROM products p JOIN categories c ON c.id = p.category_id WHERE c.parent_id = ? ORDER BY p.sku LIMIT 1", (d["id"],))
        total = sum(s["n"] for s in subs)
        cards.append('<div class="dept-card"><img src="%s" alt=""><div><h3><a href="/c/%s">%s</a></h3><div class="muted" style="font-size:13px">%s</div><ul>%s</ul></div></div>'
                     % (img_url(sample["sku"]) if sample else "", esc(d["slug"]), esc(d["name"]), plural(total, "product"),
                        "".join('<li><a href="/c/%s">%s</a> <span class="muted">(%d)</span></li>' % (esc(s["slug"]), esc(s["name"]), s["n"]) for s in subs)))
    body = '<h1>Shop by department</h1><p class="muted">%s from %s brands, stocked in Portland, Kent and West Sacramento.</p><div class="depts">%s</div>' % (
        plural(db.val("SELECT COUNT(*) FROM products"), "product"), db.val("SELECT COUNT(*) FROM brands"), "".join(cards))
    return page(req, "Shop by department", body, active="catalog", crumbs=[("Shop by department",)])


def _listing(req, base_where, base_args, title, crumbs, intro="", q="", cat_nav="", dept=""):
    db = req.db
    brands_sel = req.args("brand")
    instock = req.arg("instock") == "1"
    contract_only = req.arg("contract") == "1"
    new_only = req.arg("new") == "1"
    pmin = req.arg("min")
    pmax = req.arg("max")
    sort = req.arg("sort") or "relevance"
    view = req.arg("view") or "grid"
    per = req.int_arg("per", 24, 12, 96)
    where, args = list(base_where), list(base_args)
    if brands_sel:
        where.append("b.slug IN (%s)" % ",".join("?" * len(brands_sel)))
        args += brands_sel
    if instock:
        where.append("(SELECT SUM(on_hand) FROM stock s WHERE s.sku = p.sku) > 0")
    if contract_only:
        where.append("p.sku IN (SELECT sku FROM contract_prices)")
    if new_only:
        where.append("p.status = 'New'")
    errs = []
    for key, val, op in (("min", pmin, ">="), ("max", pmax, "<=")):
        if val:
            try:
                cents = int(round(float(val.replace("$", "").replace(",", "")) * 100))
                where.append("p.list_cents %s ?" % op)
                args.append(cents)
            except ValueError:
                errs.append("The %s price must be a number." % ("lowest" if key == "min" else "highest"))
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    order = {"price_asc": "p.list_cents ASC, p.sku", "price_desc": "p.list_cents DESC, p.sku", "name": "p.name COLLATE NOCASE, p.sku",
             "newest": "p.added DESC, p.sku", "stock": "(SELECT SUM(on_hand) FROM stock s WHERE s.sku = p.sku) DESC, p.sku"}.get(
        sort, "CASE p.status WHEN 'Discontinued' THEN 1 ELSE 0 END, p.category_id, p.family, p.sku")
    frm = " FROM products p JOIN brands b ON b.id = p.brand_id JOIN categories c ON c.id = p.category_id"
    fmt = req.arg("export")
    if fmt in ("csv", "xlsx") and not errs:
        allrows = db.q("SELECT p.*, b.name AS brand, c.name AS category" + frm + wsql + " ORDER BY " + order, args)
        return _price_list(req, allrows, fmt, title)
    total = db.val("SELECT COUNT(*)" + frm + wsql, args, 0)
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), per)
    rows = db.q("SELECT p.*, b.name AS brand" + frm + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?", args + [per, off])
    # brand facet over the base set
    bwhere = (" WHERE " + " AND ".join(base_where)) if base_where else ""
    facet = db.q("SELECT b.slug, b.name, COUNT(*) AS n" + frm + bwhere + " GROUP BY b.slug ORDER BY b.name", base_args)
    hidden = "".join('<input type="hidden" name="%s" value="%s">' % (esc(k), esc(v)) for k, v in (("q", q), ("dept", dept)) if v)
    brand_boxes = "".join('<div class="check"><input type="checkbox" id="fb_%s" name="brand" value="%s"%s> <label for="fb_%s">%s <span class="count">(%d)</span></label></div>'
                          % (esc(f["slug"]), esc(f["slug"]), " checked" if f["slug"] in brands_sel else "", esc(f["slug"]), esc(f["name"]), f["n"]) for f in facet)
    filters = """<aside class="filters card" style="padding:14px 16px"><form method="get" action="%s">%s%s
<h3>Brand</h3>%s
<h3>Price (list)</h3><div class="form-row">%s%s</div>
<h3>Availability</h3>%s%s%s
<input type="hidden" name="sort" value="%s"><input type="hidden" name="view" value="%s">
<div class="actions"><button class="btn dark small" type="submit">Apply filters</button><a href="%s">Clear all</a></div></form></aside>""" % (
        esc(req.path), hidden, cat_nav, brand_boxes, field("Min $", "min", pmin, cls="mini"), field("Max $", "max", pmax, cls="mini"),
        checkbox("In stock only", "instock", instock), checkbox("Contract price items", "contract", contract_only),
        checkbox("New arrivals", "new", new_only), esc(sort), esc(view),
        esc(req.path + (("?q=" + q) if q else "")))
    sort_opts = "".join('<option value="%s"%s>%s</option>' % (k, " selected" if k == sort else "", esc(t)) for k, t in SORTS)
    keep = "".join('<input type="hidden" name="%s" value="%s">' % (esc(k), esc(v)) for k, vs in req.query.items() for v in vs
                   if k not in ("sort", "page", "per"))
    toolbar = ('<div class="toolbar"><div><strong>%s</strong>%s</div><form method="get" action="%s" style="display:flex;gap:14px">%s'
               '<div class="field"><label for="f_sort">Sort by</label><select id="f_sort" name="sort" data-autosubmit>%s</select></div>'
               '<div class="field"><label for="f_per">Show</label><select id="f_per" name="per" data-autosubmit>%s</select></div>'
               '<noscript><button class="btn small" type="submit">Go</button></noscript></form>'
               '<div><a href="%s">Grid</a> | <a href="%s">List</a></div></div>'
               '<div class="dl-row">Download price list: <a href="%s">Spreadsheet (.xlsx)</a> | <a href="%s">CSV</a> '
               '<span class="muted">(all %s, with your prices)</span></div>') % (
        plural(total, "product"), (" for &ldquo;%s&rdquo;" % esc(q)) if q else "", esc(req.path), keep, sort_opts,
        "".join('<option value="%d"%s>%d per page</option>' % (n, " selected" if n == per else "", n) for n in (12, 24, 48, 96)),
        esc(req.url_with(view="grid")), esc(req.url_with(view="list")), esc(req.url_with(export="xlsx", page=None)),
        esc(req.url_with(export="csv", page=None)), plural(total, "product"))
    chips = []
    for b in brands_sel:
        nm = next((f["name"] for f in facet if f["slug"] == b), b)
        chips.append('<span class="chip">Brand: %s</span>' % esc(nm))
    if instock:
        chips.append('<span class="chip">In stock only</span>')
    if contract_only:
        chips.append('<span class="chip">Contract price items</span>')
    if new_only:
        chips.append('<span class="chip">New arrivals</span>')
    if pmin or pmax:
        chips.append('<span class="chip">Price %s to %s</span>' % (esc(pmin or "0"), esc(pmax or "any")))
    err_html = "".join('<div class="flash error">%s</div>' % esc(e) for e in errs)
    back = req.url_with()
    if not rows:
        listing = '<div class="empty"><h3>No products match</h3><p>Try fewer filters or another search, or <a href="/quotes/new">ask us for a quote</a> on something we do not list.</p></div>'
    elif view == "list":
        listing = '<div class="plist">%s</div>' % "".join(
            '<div class="row"><img src="%s" alt=""><div><div class="muted" style="font-size:12px;text-transform:uppercase">%s</div><a href="/product/%s"><strong>%s</strong></a>'
            '<div class="muted" style="font-size:13px">Item %s | Mfr. part %s</div><div style="font-size:13.5px">%s</div></div>'
            '<div><div style="font-size:18px;font-weight:800">%s</div><div class="muted" style="font-size:12.5px">per %s</div>%s</div>'
            '<form method="post" action="/cart/add"><input type="hidden" name="sku" value="%s"><input type="hidden" name="next" value="%s">'
            '<label class="qty-label" for="lq_%s">Qty</label><input class="qtybox" id="lq_%s" type="number" min="1" name="qty" value="1"> '
            '<button class="btn primary small" type="submit">Add to cart</button></form></div>' % (
                img_url(p["sku"]), esc(p["brand"]), esc(p["sku"]), esc(p["name"]), esc(p["sku"]), esc(p["mfr_part"]), esc(p["short"] or ""),
                money(your_price(db, p["sku"])), esc(p["unit"]), avail_html(db, p), esc(p["sku"]), esc(back), esc(p["sku"]), esc(p["sku"]))
            for p in rows)
    else:
        listing = '<div class="pgrid">%s</div>' % "".join(product_card(db, p, back) for p in rows)
    body = '<h1>%s</h1>%s%s<div class="cols">%s<div>%s%s<div class="chips">%s</div>%s%s</div></div>' % (
        esc(title), intro, err_html, filters, toolbar, compare.compare_bar(req), "".join(chips), listing, pager(req, pg, pages, total, per, "products"))
    return body


def _price_list(req, rows, fmt, title):
    """Every product of a listing (all pages, the same filters and order) as a price list with this customer's prices."""
    db = req.db
    head = ["Item number", "Description", "Brand", "Category", "Mfr. part", "Unit", "Pack quantity", "List price", "Your price",
            "Break 2 quantity", "Break 2 price", "Break 3 quantity", "Break 3 price", "Break 4 quantity", "Break 4 price",
            "Contract price", "Contract valid to", "In stock", "Status"]
    out = []
    for p in rows:
        tl = tiers(db, p["sku"])
        c = contract(db, p["sku"])
        brk = []
        for mq, cents in tl[1:4]:
            brk += [mq, round(cents / 100.0, 2)]
        brk += [None] * (6 - len(brk))
        out.append([p["sku"], p["name"], p["brand"], p["category"], p["mfr_part"], p["unit"], p["pack_qty"],
                    round(p["list_cents"] / 100.0, 2), round(your_price(db, p["sku"]) / 100.0, 2)] + brk +
                   [round(c["unit_cents"] / 100.0, 2) if c else None, c["valid_to"] if c else None, on_hand(db, p["sku"]), p["status"]])
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    name = "tarnwick-price-list-%s-%s" % (slug[:40] or "products", today(db).isoformat())
    db.log(req.account["email"], "pricelist.downloaded", None, None, {"format": fmt, "rows": len(out), "listing": req.path,
                                                                        "query": req.query_string})
    if fmt == "xlsx":
        return download(tabular.xlsx_bytes(head, out, sheet=title[:31]), tabular.XLSX_TYPE, name + ".xlsx")
    return download(csv_bytes(head, [["" if v is None else v for v in r] for r in out]), "text/csv; charset=utf-8", name + ".csv")


@app.get("/c/<slug>")
def category(req, slug):
    db = req.db
    c = db.q1("SELECT * FROM categories WHERE slug = ?", (slug,))
    if not c:
        raise not_found()
    if c["parent_id"] is None:
        subs = db.q("SELECT * FROM categories WHERE parent_id = ? ORDER BY sort", (c["id"],))
        where, args = ["c.parent_id = ?"], [c["id"]]
        dept = c
        crumbs = [("Shop by department", "/catalog"), (c["name"],)]
    else:
        dept = db.q1("SELECT * FROM categories WHERE id = ?", (c["parent_id"],))
        subs = db.q("SELECT * FROM categories WHERE parent_id = ? ORDER BY sort", (dept["id"],))
        where, args = ["p.category_id = ?"], [c["id"]]
        crumbs = [("Shop by department", "/catalog"), (dept["name"], "/c/" + dept["slug"]), (c["name"],)]
    nav = '<h3>Category</h3><div class="catlist"><a href="/c/%s"%s>All %s</a>%s</div>' % (
        esc(dept["slug"]), ' class="on"' if c["id"] == dept["id"] else "", esc(dept["name"]),
        "".join('<a href="/c/%s"%s>%s</a>' % (esc(s["slug"]), ' class="on"' if s["id"] == c["id"] else "", esc(s["name"])) for s in subs))
    intro = '<p class="muted">%s</p>' % esc(dept["description"]) if dept.get("description") else ""
    body = _listing(req, where, args, c["name"], crumbs, intro=intro, cat_nav=nav)
    if isinstance(body, Response):
        return body
    return page(req, c["name"], body, active="catalog", crumbs=crumbs)


@app.get("/search")
def search(req):
    db = req.db
    q = req.arg("q")
    dept = req.arg("dept")
    if q and db.q1("SELECT sku FROM products WHERE UPPER(sku) = ?", (q.upper(),)):
        return redirect("/product/" + q.upper())
    where, args = [], []
    for tok in q.split():
        t = "%" + tok.lower().strip(",.") + "%"
        where.append("(LOWER(p.name) LIKE ? OR LOWER(p.sku) LIKE ? OR LOWER(p.mfr_part) LIKE ? OR LOWER(b.name) LIKE ? "
                     "OR LOWER(p.description) LIKE ? OR LOWER(c.name) LIKE ? OR p.upc = ?)")
        args += [t, t, t, t, t, t, tok]
    if dept:
        d = db.q1("SELECT id FROM categories WHERE slug = ? AND parent_id IS NULL", (dept,))
        if d:
            where.append("c.parent_id = ?")
            args.append(d["id"])
    title = ("Search results for “%s”" % q) if q else "All products"
    crumbs = [("Search",)]
    body = _listing(req, where, args, title, crumbs, q=q, dept=dept)
    if isinstance(body, Response):
        return body
    return page(req, title, body, crumbs=crumbs, q=q, dept=dept)


@app.get("/brands")
def brands(req):
    db = req.db
    rows = db.q("SELECT b.*, COUNT(p.sku) AS n FROM brands b LEFT JOIN products p ON p.brand_id = b.id GROUP BY b.id ORDER BY b.name")
    cards = "".join('<div class="card"><h3><a href="/brand/%s">%s</a></h3><p>%s</p><p class="muted">%s | Made in %s</p></div>'
                    % (esc(b["slug"]), esc(b["name"]), esc(b["blurb"]), plural(b["n"], "product"), esc(b["origin"])) for b in rows)
    return page(req, "Brands", '<h1>Our brands</h1><div class="grid3">%s</div>' % cards, crumbs=[("Brands",)])


@app.get("/brand/<slug>")
def brand(req, slug):
    db = req.db
    b = db.q1("SELECT * FROM brands WHERE slug = ?", (slug,))
    if not b:
        raise not_found()
    crumbs = [("Brands", "/brands"), (b["name"],)]
    body = _listing(req, ["b.id = ?"], [b["id"]], b["name"], crumbs, intro='<p class="muted">%s</p>' % esc(b["blurb"]))
    if isinstance(body, Response):
        return body
    return page(req, b["name"], body, crumbs=crumbs)


# section: product page
@app.get("/img/p/<name>")
def product_image(req, name):
    sku = name[:-4] if name.endswith(".svg") else name
    p = req.db.q1("SELECT p.*, b.name AS brand_name FROM products p JOIN brands b ON b.id = p.brand_id WHERE p.sku = ?", (sku,))
    if not p:
        raise not_found()
    return Response(images.product_svg(p), 200, "image/svg+xml; charset=utf-8", [("Cache-Control", "max-age=600")])


@app.get("/product/<sku>")
def product_page(req, sku):
    db = req.db
    p = product(db, sku)
    if not p:
        p2 = db.q1("SELECT sku FROM products WHERE UPPER(sku) = ?", (sku.upper(),))
        if p2:
            return redirect("/product/" + p2["sku"])
        raise not_found("We could not find item %s. It may have been renumbered; try searching for it." % sku)
    dept = db.q1("SELECT * FROM categories WHERE id = ?", (p["dept_id"],))
    crumbs = [("Shop by department", "/catalog"), (dept["name"], "/c/" + dept["slug"]), (p["category"], "/c/" + p["category_slug"]), (p["name"],)]
    seen_before = [x for x in compare.recent_list(req) if x != sku][:5]
    compare.remember_view(req, sku)
    tl = tiers(db, sku)
    c = contract(db, sku)
    qty_sel = req.int_arg("qty", 1, 1, 99999)
    unit_now = unit_price(db, sku, qty_sel)
    trs = []
    for i, (mq, cents) in enumerate(tl):
        hi = (tl[i + 1][0] - 1) if i + 1 < len(tl) else None
        rng_txt = ("%d+" % mq) if hi is None else ("%d" % mq if hi == mq else "%d to %d" % (mq, hi))
        on = qty_sel >= mq and (hi is None or qty_sel <= hi)
        trs.append('<tr%s><td>%s</td><td class="num">%s</td><td class="num">%s</td></tr>' % (
            ' class="on"' if on else "", rng_txt, money(cents), ("save %d%%" % round(100 - 100.0 * cents / tl[0][1])) if i else ""))
    tier_html = '<table class="tiers"><thead><tr><th>Quantity</th><th class="num">Unit price</th><th class="num"></th></tr></thead><tbody>%s</tbody></table>' % "".join(trs)
    contract_html = ""
    if c:
        contract_html = ('<div class="flash ok" style="font-weight:400;margin:8px 0">Your contract price: <strong>%s</strong> / %s<br>'
                         '<span style="font-size:13px">%s, valid to %s. Applies when it is lower than the quantity price.</span></div>'
                         % (money(c["unit_cents"]), esc(p["unit"]), esc(c["contract"]), esc(fdate(c["valid_to"]))))
    srows = stock_rows(db, sku)
    st_html = "".join('<tr><td>%s</td><td class="num">%s</td><td>%s</td></tr>' % (
        esc(r["wh_name"]), "{:,}".format(r["on_hand"]),
        ("%s more on %s" % ("{:,}".format(r["next_qty"]), fdate(r["next_date"]))) if r["next_date"] else "") for r in srows)
    est = estimate_delivery(db, [(sku, qty_sel)], "Ground")
    ship_txt = ""
    if p["status"] != "Discontinued":
        ship_txt = ('<p style="font-size:14px">Ground delivery to Fernlow Workshop: <strong>arrives by %s</strong>. Order before 3:00 PM Pacific for same-day dispatch from Portland.</p>'
                    % esc(est.strftime("%a, ") + fdate(est))) if p["freight_class"] != "LTL" else (
                    '<p style="font-size:14px">Ships by LTL freight with liftgate. Estimated delivery <strong>%s</strong>.</p>' % esc(fdate(estimate_delivery(db, [(sku, qty_sel)], "LTL Freight"))))
    siblings = db.q("SELECT sku, variant, color_hex, status FROM products WHERE family = ? ORDER BY sku", (p["family"],))
    var_html = ""
    if len(siblings) > 1:
        var_html = '<div><strong style="font-size:14px">%s:</strong> %s</div><div class="variants">%s</div>' % (
            "Option", esc(p["variant"] or ""), "".join('<a href="/product/%s"%s><span class="sw" style="background:%s"></span>%s</a>' % (
                esc(s["sku"]), ' class="on"' if s["sku"] == sku else "", esc(s["color_hex"] or "#ccc"), esc(s["variant"] or s["sku"])) for s in siblings))
    lists = db.q("SELECT id, name FROM lists ORDER BY name")
    notices = [n for n in db.q("SELECT * FROM notices ORDER BY posted DESC") if sku in (jload(n["skus"], []) or [])]
    notice_html = "".join('<div class="banner high"><span class="tag">%s</span><div><strong>%s</strong><br>%s <a href="/notices/%d">Read the notice</a></div></div>'
                          % (esc(n["kind"]), esc(n["title"]), esc(n["summary"]), n["id"]) for n in notices if n["severity"] == "high" or n["kind"] == "Price change"
                          or (n["kind"] == "Discontinued" and p["status"] == "Discontinued"))
    last = db.q1("SELECT o.order_no, o.placed_at, l.qty FROM order_lines l JOIN orders o ON o.order_no = l.order_no WHERE l.sku = ? "
                 "AND o.status != 'Cancelled' ORDER BY o.placed_at DESC LIMIT 1", (sku,))
    last_html = ('<p class="muted" style="font-size:13.5px">You last ordered this on %s (<a href="/orders/%s">%s</a>), %d %s.</p>'
                 % (esc(fdate(last["placed_at"])), esc(last["order_no"]), esc(last["order_no"]), last["qty"], esc(p["unit"]))) if last else ""
    status_html = ""
    if p["status"] == "Discontinued":
        status_html = '<div class="flash error">This item is discontinued and can no longer be ordered.%s</div>' % (
            (' It is replaced by <a href="/product/%s">%s</a>.' % (esc(p["replacement_sku"]), esc(p["replacement_sku"]))) if p["replacement_sku"] else "")
    elif p["status"] == "New":
        status_html = '<span class="st st-new">New arrival</span> '
    if p["status"] != "Discontinued":
        buy = ('<form method="post" action="/cart/add"><input type="hidden" name="sku" value="%s"><input type="hidden" name="next" value="/product/%s">'
               '<div class="form-row" style="align-items:end">%s<div class="field"><button class="btn primary" style="width:100%%" type="submit">Add to cart</button></div></div></form>'
               '<form method="post" action="/lists/add"><input type="hidden" name="sku" value="%s">%s'
               '<button class="btn small" style="width:100%%" type="submit">Add to list</button></form>') % (
            esc(sku), esc(sku), field("Quantity", "qty", str(qty_sel), type_="number", min="1", fid="pq"), esc(sku),
            select("Saved list", "list_id", [(l["id"], l["name"]) for l in lists], fid="pl"))
    else:
        buy = ""
    in_cmp = sku in compare.compare_list(req)
    buy += ('<form method="post" action="/compare/%s" style="margin-top:10px"><input type="hidden" name="sku" value="%s"><input type="hidden" name="next" value="/product/%s">'
            '<button class="btn small link" type="submit">%s</button></form>' % (
                "remove" if in_cmp else "add", esc(sku), esc(sku), "Remove from comparison" if in_cmp else "Add to comparison"))
    feats = "".join("<li>%s</li>" % esc(f) for f in p["features"])
    specs = "".join('<tr><th>%s</th><td>%s</td></tr>' % (esc(k), esc(v)) for k, v in p["specs"])
    body = """%s<div class="pp">
<div class="pic"><img src="%s" alt="%s"></div>
<div class="title"><a href="/brand/%s" class="kind">%s</a><h1>%s</h1>
<div class="meta"><span>Item <strong>%s</strong></span><span>Mfr. part %s</span><span>UPC %s</span><span>%s</span><span><a href="#questions">%s</a></span></div>
<p>%s%s</p>%s
<ul>%s</ul>%s
<p><a href="/product/%s/spec-sheet.pdf">Download spec sheet (PDF)</a></p></div>
<div class="buybox"><div class="muted" style="font-size:13px">Your price at quantity %d</div><div class="bigprice">%s <span style="font-size:14px;font-weight:400">/ %s</span></div>
%s%s%s<div style="margin:6px 0">%s</div>%s%s</div>
</div>
<nav class="section-tabs" aria-label="Product sections"><a href="#specifications">Specifications</a><a href="#availability">Availability</a><a href="#reviews">Reviews</a><a href="#questions">Questions</a><a href="#shipping">Shipping and returns</a></nav>
<div class="grid2" style="margin-top:14px"><div class="card" id="specifications"><h2>Specifications</h2><table class="kv">%s<tr><th>Sold as</th><td>%s%s</td></tr><tr><th>Freight</th><td>%s</td></tr></table></div>
<div><div class="card" id="availability"><h2>Availability by warehouse</h2><div class="tablewrap"><table class="data"><thead><tr><th>Warehouse</th><th class="num">On hand</th><th>Next delivery</th></tr></thead><tbody>%s</tbody></table></div></div>
<div class="card" id="shipping"><h2>Shipping and returns</h2><p>Ground freight is free on orders of $750 or more in goods. Furniture over 70 lb ships by LTL freight with liftgate. Unused items in their original packaging can be returned within 30 days of delivery; damaged or defective items within 90 days.</p></div></div></div>
<div class="grid2" style="margin-top:14px">%s</div>%s%s""" % (
        notice_html, img_url(sku), esc(p["name"]), esc(p["brand_slug"]), esc(p["brand"]), esc(p["name"]), esc(sku), esc(p["mfr_part"]),
        esc(p["upc"]), reviews.rating_line(db, sku), plural(db.val("SELECT COUNT(*) FROM questions WHERE sku = ? AND status IN ('Answered', 'Waiting for an answer')", (sku,), 0), "question"),
        status_html, esc(p["description"] or ""),
        var_html, feats, last_html, esc(sku), qty_sel, money(unit_now), esc(p["unit"]),
        ('<div class="list">List %s</div>' % money(p["list_cents"])) if unit_now < p["list_cents"] else "", contract_html, tier_html,
        avail_html(db, p), ship_txt, buy, specs, esc(p["unit"]), (" of %d" % p["pack_qty"]) if p["pack_qty"] > 1 else "",
        esc(p["freight_class"]), st_html, reviews.product_sections(req, p),
        compare.strip(req, "Often bought together", compare.often_bought(db, sku), "/product/" + sku, "together"),
        compare.strip(req, "Recently viewed", seen_before, "/product/" + sku, "recent"))
    return page(req, p["name"], body, active="catalog", crumbs=crumbs)


# section: cart
def _qty(text):
    try:
        v = int(str(text).strip())
    except ValueError:
        return None
    return v if 1 <= v <= 99999 else None


@app.post("/cart/add")
def cart_add_post(req):
    db = req.db
    nxt = req.field("next") or "/cart"
    if not nxt.startswith("/"):
        nxt = "/cart"
    if not can_order(req):
        req.flash("error", "Your login can view orders but cannot place them. Ask your account administrator for buyer access.")
        return redirect(nxt)
    sku = req.field("sku").upper()
    p = db.q1("SELECT * FROM products WHERE sku = ?", (sku,))
    qty = _qty(req.field("qty") or "1")
    if not p:
        req.flash("error", "Item %s was not found." % sku)
    elif p["status"] == "Discontinued":
        req.flash("error", "%s is discontinued and cannot be ordered." % p["name"])
    elif qty is None:
        req.flash("error", "Enter a quantity of 1 or more for %s." % p["name"])
    else:
        cart_add(db, _uid(req), sku, qty, req.account["email"])
        req.flash("ok", "Added %d x %s to your cart." % (qty, p["name"]))
    return redirect(nxt)


@app.get("/cart")
def cart(req):
    db = req.db
    lines = cart_lines(db, _uid(req))
    if not lines:
        body = '<h1>Your cart</h1><div class="empty"><h3>Your cart is empty</h3><p><a class="btn primary" href="/catalog">Shop by department</a> <a class="btn" href="/quick-order">Quick order</a> <a class="btn" href="/lists">Saved lists</a></p></div>'
        return page(req, "Cart", body, crumbs=[("Cart",)])
    rows = []
    for l in lines:
        warn = ""
        n = on_hand(db, l["sku"])
        if n < l["qty"]:
            na = next_arrival(db, l["sku"])
            warn = '<div class="avail out">Only %d in stock; the rest ships when more arrive%s.</div>' % (
                n, (" on " + fdate(na["next_date"])) if na else "")
        rows.append("""<tr><td><img src="%s" alt="" width="64" height="64" style="border-radius:6px"></td>
<td><a href="/product/%s"><strong>%s</strong></a><div class="muted" style="font-size:13px">Item %s | %s</div>%s</td>
<td class="num">%s</td>
<td><form method="post" action="/cart/update" style="display:flex;gap:6px;align-items:end"><input type="hidden" name="line" value="%d">
<div><label class="qty-label" for="cq_%d">Quantity</label><input class="qtybox" type="number" min="0" id="cq_%d" name="qty" value="%d"></div>
<button class="btn small" type="submit">Update</button></form></td>
<td class="num"><strong>%s</strong></td>
<td><form method="post" action="/cart/remove"><input type="hidden" name="line" value="%d"><button class="btn link" type="submit">Remove</button></form></td></tr>""" % (
            img_url(l["sku"]), esc(l["sku"]), esc(l["name"]), esc(l["sku"]), esc(l["brand"]), warn, money(l["unit_cents"]),
            l["id"], l["id"], l["id"], l["qty"], money(l["line_cents"]), l["id"]))
    sub = sum(l["line_cents"] for l in lines)
    method = default_method(db, lines)
    tot, ev = promos.totals_with_promo(db, _uid(req), lines, method, "OR")
    fr = tot["freight"]
    goods = sub - tot["discount"]
    free_note = ""
    if method == "Ground" and goods < pricing.FREE_GROUND_CENTS:
        free_note = '<p class="muted" style="font-size:13.5px">Add %s more in goods for free ground shipping.</p>' % money(pricing.FREE_GROUND_CENTS - goods)
    disc_row = ('<tr><td>Promotion %s</td><td class="num">-%s</td></tr>' % (esc(ev["code"]), money(tot["discount"]))) if tot["discount"] else ""
    body = """<h1>Your cart</h1><div class="cols-r"><div><div class="tablewrap"><table class="data"><thead><tr><th></th><th>Item</th><th class="num">Unit price</th><th>Quantity</th><th class="num">Total</th><th></th></tr></thead>
<tbody>%s</tbody></table></div>
<div class="actions"><a class="btn" href="/catalog">Continue shopping</a>
<form class="inline-form" method="post" action="/cart/save-list">%s<button class="btn" type="submit">Save cart as a list</button></form>
<form class="inline-form" method="post" action="/quotes/from-cart"><button class="btn" type="submit">Request a quote for this cart</button></form>
<form class="inline-form" method="post" action="/cart/clear"><button class="btn danger" type="submit">Empty cart</button></form></div></div>
<div class="card"><h2>Order summary</h2><table class="totals" style="width:100%%"><tr><td>Items (%d)</td><td class="num">%s</td></tr>%s
<tr><td>Estimated freight (%s)</td><td class="num">%s</td></tr><tr><td>Estimated tax</td><td class="num">Calculated at checkout</td></tr>
<tr class="grand"><td>Estimated total</td><td class="num">%s</td></tr></table>%s%s
<a class="btn primary" style="display:block;text-align:center;margin-top:12px" href="/checkout">Proceed to checkout</a>
<p class="hint" style="margin-top:10px"><a href="/promotions">See current offers</a></p></div></div>""" % (
        "".join(rows), field("List name", "name", "Cart %s" % fdate(today(db)), fid="cl_name"), len(lines), money(sub), disc_row, esc(method),
        money(fr) if fr else "Free", money(goods + fr), free_note, promos.promo_box(req, lines, method))
    return page(req, "Cart", body, crumbs=[("Cart",)])


def _cart_line(req):
    try:
        lid = int(req.field("line"))
    except ValueError:
        return None
    return req.db.q1("SELECT * FROM cart_items WHERE id = ? AND user_id = ?", (lid, _uid(req)))


@app.post("/cart/update")
def cart_update(req):
    db = req.db
    l = _cart_line(req)
    if not l:
        req.flash("error", "That cart line no longer exists.")
        return redirect("/cart")
    t = req.field("qty")
    if t.strip() == "0":
        db.ex("DELETE FROM cart_items WHERE id = ?", (l["id"],))
        db.log(req.account["email"], "cart.remove", "cart_items", l["sku"], {"sku": l["sku"]})
        req.flash("ok", "Removed %s from your cart." % l["sku"])
        return redirect("/cart")
    q = _qty(t)
    if q is None:
        req.flash("error", "Enter a whole number of 1 or more (or 0 to remove the line).")
        return redirect("/cart")
    db.ex("UPDATE cart_items SET qty = ? WHERE id = ?", (q, l["id"]))
    db.log(req.account["email"], "cart.update", "cart_items", l["sku"], {"sku": l["sku"], "qty": q, "was": l["qty"]})
    name = db.val("SELECT name FROM products WHERE sku = ?", (l["sku"],))
    req.flash("ok", "Updated %s to %d." % (name, q))
    return redirect("/cart")


@app.post("/cart/remove")
def cart_remove(req):
    db = req.db
    l = _cart_line(req)
    if l:
        db.ex("DELETE FROM cart_items WHERE id = ?", (l["id"],))
        db.log(req.account["email"], "cart.remove", "cart_items", l["sku"], {"sku": l["sku"]})
        req.flash("ok", "Removed %s from your cart." % db.val("SELECT name FROM products WHERE sku = ?", (l["sku"],)))
    return redirect("/cart")


@app.post("/cart/clear")
def cart_clear(req):
    db = req.db
    db.ex("DELETE FROM cart_items WHERE user_id = ?", (_uid(req),))
    db.log(req.account["email"], "cart.clear", "cart_items", None)
    req.flash("ok", "Your cart is empty.")
    return redirect("/cart")


@app.post("/cart/save-list")
def cart_save_list(req):
    db = req.db
    name = req.field("name")
    lines = cart_lines(db, _uid(req))
    if not name:
        req.flash("error", "Give the list a name.")
        return redirect("/cart")
    if not lines:
        return redirect("/cart")
    lid = db.insert("lists", {"name": name[:80], "user_id": _uid(req), "created": today(db).isoformat(), "shared": 1, "note": None})
    for l in lines:
        db.ex("INSERT OR REPLACE INTO list_items (list_id, sku, qty) VALUES (?, ?, ?)", (lid, l["sku"], l["qty"]))
    db.log(req.account["email"], "list.created", "lists", lid, {"name": name, "from": "cart", "items": len(lines)})
    req.flash("ok", "Saved your cart as the list “%s”." % name)
    return redirect("/lists/%d" % lid)


# section: quick order
@app.get("/quick-order")
def quick_order(req):
    rows = "".join('<tr><td class="line-no">%d</td><td>%s</td><td>%s</td></tr>' % (
        i, field("Item number %d" % i, "sku_%d" % i, "", placeholder="TW-12345"), field("Quantity %d" % i, "qty_%d" % i, "", type_="number", min="1"))
        for i in range(1, 11))
    body = """<h1>Quick order</h1><div class="grid2"><div class="card"><h2>Enter item numbers</h2><form method="post" action="/quick-order">
<table class="data"><thead><tr><th>#</th><th>Item number</th><th>Quantity</th></tr></thead><tbody>%s</tbody></table>
<div class="actions"><button class="btn primary" type="submit">Add to cart</button></div></form></div>
<div class="card"><h2>Paste a list</h2><form method="post" action="/quick-order">%s<div class="actions"><button class="btn primary" type="submit">Add pasted items to cart</button></div></form>
<p class="muted" style="font-size:13.5px">One item per line: the item number, a comma or a space, then the quantity. Example:<br><code>TW-11013, 4</code><br><code>TW-26017 12</code></p></div>
<div class="card" id="upload"><h2>Upload a file</h2><p style="font-size:14px">Order from a spreadsheet: a .csv or .xlsx file with an <strong>Item number</strong> column and a <strong>Quantity</strong> column. Tarnwick or manufacturer part numbers both work. You can check every line before anything goes into your cart.</p>
<form method="post" action="/quick-order/upload" enctype="multipart/form-data">%s<div class="actions"><button class="btn primary" type="submit">Upload and check</button></div></form>
<p class="muted" style="font-size:13.5px"><a href="/quick-order/template.csv">Download the template (CSV)</a>. Saving from a spreadsheet app? Choose CSV or the .xlsx spreadsheet format when you save.</p></div></div>""" % (
        rows, textarea("Items and quantities", "paste", "", rows=12, hint="Item numbers start with TW-."),
        field("Order file", "order_file", None, type_="file", fid="order_file", accept=".csv,.tsv,.txt,.xlsx", hint="Up to 2 MB, at most 5,000 lines."))
    return page(req, "Quick order", body, active="quick", crumbs=[("Quick order",)])


@app.post("/quick-order")
def quick_order_post(req):
    db = req.db
    if not can_order(req):
        req.flash("error", "Your login cannot place orders.")
        return redirect("/quick-order")
    pairs = []
    for i in range(1, 31):
        s = req.field("sku_%d" % i)
        if s:
            pairs.append((s, req.field("qty_%d" % i) or "1"))
    for line in req.field("paste").splitlines():
        parts = [x for x in line.replace(",", " ").replace("\t", " ").split() if x]
        if parts:
            pairs.append((parts[0], parts[1] if len(parts) > 1 else "1"))
    added, errs = 0, []
    for s, q in pairs:
        sku = s.strip().upper()
        p = db.q1("SELECT * FROM products WHERE sku = ? OR mfr_part = ?", (sku, sku))
        qty = _qty(q)
        if not p:
            errs.append("%s: no such item" % s)
        elif p["status"] == "Discontinued":
            errs.append("%s: discontinued" % s)
        elif qty is None:
            errs.append("%s: the quantity must be a whole number of 1 or more" % s)
        else:
            cart_add(db, _uid(req), p["sku"], qty, req.account["email"])
            added += 1
    if not pairs:
        req.flash("error", "Enter at least one item number.")
        return redirect("/" if req.field("from") == "home" else "/quick-order")
    if added:
        req.flash("ok", "Added %s to your cart." % plural(added, "item"))
    for e in errs:
        req.flash("error", e)
    return redirect("/cart" if added and not errs else ("/" if req.field("from") == "home" else "/quick-order"))


# section: saved lists
@app.get("/lists")
def lists_page(req):
    db = req.db
    rows = db.q("SELECT l.*, (SELECT COUNT(*) FROM list_items i WHERE i.list_id = l.id) AS n FROM lists l ORDER BY l.name")
    trs = "".join('<tr><td><a href="/lists/%d"><strong>%s</strong></a><div class="muted" style="font-size:13px">%s</div></td><td>%s</td><td>%s</td><td class="num">%d</td></tr>'
                  % (l["id"], esc(l["name"]), esc(l["note"] or ""), esc(user_name(db, l["user_id"])), esc(fdate(l["created"])), l["n"]) for l in rows)
    body = """<h1>Saved lists</h1><div class="cols-r"><div class="tablewrap"><table class="data"><thead><tr><th>List</th><th>Owner</th><th>Created</th><th class="num">Items</th></tr></thead><tbody>%s</tbody></table></div>
<div class="card"><h2>Create a list</h2><form method="post" action="/lists/new">%s%s<button class="btn primary" type="submit">Create list</button></form></div></div>""" % (
        trs, field("List name", "name", "", required=True), textarea("Note", "note", "", rows=2))
    return page(req, "Saved lists", body, active="lists", crumbs=[("Saved lists",)])


@app.post("/lists/new")
def lists_new(req):
    db = req.db
    name = req.field("name")
    if not name:
        req.flash("error", "Give the list a name.")
        return redirect("/lists")
    if db.q1("SELECT id FROM lists WHERE LOWER(name) = LOWER(?)", (name,)):
        req.flash("error", "A list called “%s” already exists." % name)
        return redirect("/lists")
    lid = db.insert("lists", {"name": name[:80], "user_id": _uid(req), "created": today(db).isoformat(), "shared": 1, "note": req.field("note") or None})
    db.log(req.account["email"], "list.created", "lists", lid, {"name": name})
    req.flash("ok", "Created the list “%s”." % name)
    return redirect("/lists/%d" % lid)


@app.post("/lists/add")
def lists_add(req):
    db = req.db
    sku = req.field("sku")
    try:
        lid = int(req.field("list_id"))
    except ValueError:
        lid = 0
    l = db.q1("SELECT * FROM lists WHERE id = ?", (lid,))
    if not l or not db.q1("SELECT sku FROM products WHERE sku = ?", (sku,)):
        req.flash("error", "Choose a list to add the item to.")
        return redirect("/product/" + sku)
    cur = db.q1("SELECT qty FROM list_items WHERE list_id = ? AND sku = ?", (lid, sku))
    if cur:
        req.flash("info", "%s is already on “%s”." % (sku, l["name"]))
    else:
        db.insert("list_items", {"list_id": lid, "sku": sku, "qty": 1})
        db.log(req.account["email"], "list.item_added", "list_items", "%d/%s" % (lid, sku), {"list": l["name"], "sku": sku})
        req.flash("ok", "Added %s to “%s”." % (sku, l["name"]))
    return redirect("/product/" + sku)


def _list(req, lid):
    try:
        l = req.db.q1("SELECT * FROM lists WHERE id = ?", (int(lid),))
    except ValueError:
        l = None
    if not l:
        raise not_found()
    return l


@app.get("/lists/<int:lid>")
def list_page(req, lid):
    db = req.db
    l = _list(req, lid)
    items = db.q("SELECT i.*, p.name, p.unit, p.status, b.name AS brand FROM list_items i JOIN products p ON p.sku = i.sku "
                 "JOIN brands b ON b.id = p.brand_id WHERE i.list_id = ? ORDER BY p.name", (l["id"],))
    trs = []
    total = 0
    for i in items:
        u = unit_price(db, i["sku"], i["qty"])
        total += u * i["qty"]
        trs.append('<tr><td><img src="%s" alt="" width="48" height="48"></td><td><a href="/product/%s">%s</a><div class="muted" style="font-size:13px">Item %s | %s</div></td>'
                   '<td class="num">%s</td><td><form method="post" action="/lists/%d/item" style="display:flex;gap:6px;align-items:end"><input type="hidden" name="sku" value="%s">'
                   '<div><label class="qty-label" for="lq_%s">Quantity</label><input class="qtybox" type="number" min="0" id="lq_%s" name="qty" value="%d"></div>'
                   '<button class="btn small" type="submit">Save</button></form></td><td class="num">%s</td>'
                   '<td><form method="post" action="/lists/%d/item"><input type="hidden" name="sku" value="%s"><input type="hidden" name="qty" value="0"><button class="btn link" type="submit">Remove</button></form></td></tr>'
                   % (img_url(i["sku"]), esc(i["sku"]), esc(i["name"]), esc(i["sku"]), esc(i["brand"]), money(u), l["id"], esc(i["sku"]),
                      esc(i["sku"]), esc(i["sku"]), i["qty"], money(u * i["qty"]), l["id"], esc(i["sku"])))
    body = """<h1>%s</h1><p class="muted">%s Owner: %s. Created %s.</p>
<div class="tablewrap"><table class="data"><thead><tr><th></th><th>Item</th><th class="num">Unit price</th><th>Quantity</th><th class="num">Total</th><th></th></tr></thead><tbody>%s</tbody>
<tfoot><tr><td></td><td colspan="3">List total at today's prices</td><td class="num">%s</td><td></td></tr></tfoot></table></div>
<div class="actions"><form class="inline-form" method="post" action="/lists/%d/to-cart"><button class="btn primary" type="submit">Add all to cart</button></form>
<a class="btn" href="/lists/%d/export.csv">Download CSV</a>
<form class="inline-form" method="post" action="/lists/%d/delete"><button class="btn danger" type="submit">Delete list</button></form></div>
<div class="card" style="margin-top:16px;max-width:520px"><h3>Rename list</h3><form method="post" action="/lists/%d/rename">%s<button class="btn" type="submit">Rename</button></form></div>""" % (
        esc(l["name"]), esc((l["note"] or "") + (" " if l["note"] else "")), esc(user_name(db, l["user_id"])), esc(fdate(l["created"])),
        "".join(trs) or '<tr><td colspan="6" class="muted">No items yet. Use Add to list on a product page.</td></tr>', money(total),
        l["id"], l["id"], l["id"], l["id"], field("New name", "name", l["name"]))
    return page(req, l["name"], body, active="lists", crumbs=[("Saved lists", "/lists"), (l["name"],)])


@app.post("/lists/<int:lid>/item")
def list_item(req, lid):
    db = req.db
    l = _list(req, lid)
    sku = req.field("sku")
    t = req.field("qty").strip()
    if t == "0":
        db.ex("DELETE FROM list_items WHERE list_id = ? AND sku = ?", (l["id"], sku))
        db.log(req.account["email"], "list.item_removed", "list_items", "%d/%s" % (l["id"], sku), {"list": l["name"], "sku": sku})
        req.flash("ok", "Removed %s from the list." % sku)
    else:
        q = _qty(t)
        if q is None:
            req.flash("error", "Enter a whole number of 1 or more.")
        else:
            db.ex("UPDATE list_items SET qty = ? WHERE list_id = ? AND sku = ?", (q, l["id"], sku))
            db.log(req.account["email"], "list.item_updated", "list_items", "%d/%s" % (l["id"], sku), {"list": l["name"], "sku": sku, "qty": q})
            req.flash("ok", "Saved the quantity of %s." % sku)
    return redirect("/lists/%d" % l["id"])


@app.post("/lists/<int:lid>/to-cart")
def list_to_cart(req, lid):
    db = req.db
    l = _list(req, lid)
    if not can_order(req):
        req.flash("error", "Your login cannot place orders.")
        return redirect("/lists/%d" % l["id"])
    items = db.q("SELECT i.* FROM list_items i JOIN products p ON p.sku = i.sku WHERE i.list_id = ? AND p.status != 'Discontinued'", (l["id"],))
    for i in items:
        cart_add(db, _uid(req), i["sku"], i["qty"], req.account["email"], note="list %d" % l["id"])
    req.flash("ok", "Added %s from “%s” to your cart." % (plural(len(items), "item"), l["name"]))
    return redirect("/cart")


@app.post("/lists/<int:lid>/rename")
def list_rename(req, lid):
    db = req.db
    l = _list(req, lid)
    name = req.field("name")
    if not name:
        req.flash("error", "The new name cannot be empty.")
    else:
        db.ex("UPDATE lists SET name = ? WHERE id = ?", (name[:80], l["id"]))
        db.log(req.account["email"], "list.renamed", "lists", l["id"], {"from": l["name"], "to": name})
        req.flash("ok", "Renamed the list.")
    return redirect("/lists/%d" % l["id"])


@app.post("/lists/<int:lid>/delete")
def list_delete(req, lid):
    db = req.db
    l = _list(req, lid)
    db.ex("DELETE FROM list_items WHERE list_id = ?", (l["id"],))
    db.ex("DELETE FROM lists WHERE id = ?", (l["id"],))
    db.log(req.account["email"], "list.deleted", "lists", l["id"], {"name": l["name"]})
    req.flash("ok", "Deleted the list “%s”." % l["name"])
    return redirect("/lists")


@app.get("/lists/<int:lid>/export.csv")
def list_csv(req, lid):
    db = req.db
    l = _list(req, lid)
    items = db.q("SELECT i.sku, p.name, i.qty, p.unit FROM list_items i JOIN products p ON p.sku = i.sku WHERE i.list_id = ? ORDER BY p.name", (l["id"],))
    rows = [[i["sku"], i["name"], i["qty"], i["unit"], "%.2f" % (unit_price(db, i["sku"], i["qty"]) / 100.0)] for i in items]
    db.log(req.account["email"], "list.downloaded", "lists", l["id"], {"format": "csv"})
    fn = "".join(ch if ch.isalnum() else "-" for ch in l["name"]).strip("-").lower() or "list"
    return download(csv_bytes(["Item number", "Description", "Quantity", "Unit", "Unit price"], rows), "text/csv; charset=utf-8", fn + ".csv")


# section: checkout
def _checkout_form(req, values, errors, lines):
    db = req.db
    cust = customer(db)
    addrs = db.q("SELECT * FROM addresses WHERE active = 1 AND kind LIKE '%Ship%' ORDER BY is_default_ship DESC, label")
    method = values.get("method") or default_method(db, lines)
    addr_id = values.get("address") or str(next((a["id"] for a in addrs if a["is_default_ship"]), addrs[0]["id"]))
    addr = next((a for a in addrs if str(a["id"]) == str(addr_id)), addrs[0])
    sub = sum(l["line_cents"] for l in lines)
    tot, ev = promos.totals_with_promo(db, _uid(req), lines, method, addr["state"])
    sq = [(l["sku"], l["qty"]) for l in lines]
    est = estimate_delivery(db, sq, method)
    short = [l for l in lines if on_hand(db, l["sku"]) < l["qty"]]
    opts = []
    for m, label in pricing.SHIP_METHODS:
        f = promos.totals_with_promo(db, _uid(req), lines, m, addr["state"])[0]["freight"]
        e = estimate_delivery(db, sq, m)
        sub_txt = "%s, %s %s" % ("Free" if f == 0 else money(f), "ready" if m == "Will Call" else "arrives by", fdate(e))
        opts.append((m, label, sub_txt))
    promo_note = ""
    if ev and not ev["ok"]:
        promo_note = '<div class="flash error">The code %s on your cart does not apply: %s</div>' % (esc(ev["code"]), esc(ev["message"]))
    elif ev and ev["free_method"] and method != ev["free_method"]:
        promo_note = '<div class="flash info">%s gives free %s on this order. Choose %s below to use it.</div>' % (
            esc(ev["code"]), esc(ev["free_method"]), esc(ev["free_method"]))
    split_html = ""
    if short:
        first = estimate_first_delivery(db, sq, method)
        split_html = ('<div class="card"><h2>4. Items not in stock</h2><p style="font-size:14px">%s %s not fully in stock. '
                      'Ship as available: the first delivery arrives by <strong>%s</strong>, the rest by <strong>%s</strong> (extra freight may apply). '
                      'Ship together: everything arrives by <strong>%s</strong>.</p>%s</div>') % (
            ", ".join(esc(l["name"]) for l in short), "is" if len(short) == 1 else "are", esc(fdate(first)), esc(fdate(est)), esc(fdate(est)),
            radios("When some items are not in stock", "ship_complete", [("0", "Ship items as they become available"),
                                                                         ("1", "Hold the order and ship everything together")],
                   values.get("ship_complete") or "0"))
    items = "".join('<tr><td>%s<div class="muted" style="font-size:12.5px">Item %s</div></td><td class="num">%d</td><td class="num">%s</td><td class="num">%s</td></tr>'
                    % (esc(l["name"]), esc(l["sku"]), l["qty"], money(l["unit_cents"]), money(l["line_cents"])) for l in lines)
    approval = ""
    if tot["total"] > (cust["approval_limit_cents"] or 0):
        if req.account["role"] in ("Administrator", "Approver"):
            approval = '<div class="flash info">This order is over your company\'s %s approval limit. Your login can approve it, so it is released when you place it.</div>' % money(cust["approval_limit_cents"])
        else:
            approval = '<div class="flash info">This order is over your company\'s %s approval limit, so it waits for an approver before it is released.</div>' % money(cust["approval_limit_cents"])
    err_top = '<div class="flash error">Please correct the fields marked below.</div>' if errors else ""
    body = """<h1>Checkout</h1>%s%s%s<form method="post" action="/checkout"><div class="cols-r"><div>
<div class="card"><h2>1. Ship to</h2>%s<div class="addr" style="margin-top:-6px">%s</div><p class="hint">Delivery instructions: %s</p></div>
<div class="card"><h2>2. Shipping method</h2>%s</div>
<div class="card"><h2>3. Order details</h2><div class="form-row">%s%s</div><div class="form-row">%s%s</div>%s</div>%s
</div><div><div class="card"><h2>Order summary</h2><table class="data"><thead><tr><th>Item</th><th class="num">Qty</th><th class="num">Unit</th><th class="num">Total</th></tr></thead><tbody>%s</tbody></table>
<table class="totals" style="width:100%%;margin-top:10px"><tr><td>Subtotal</td><td class="num">%s</td></tr>%s<tr><td>Freight (%s)</td><td class="num">%s</td></tr><tr><td>Sales tax</td><td class="num">%s</td></tr>
<tr class="grand"><td>Order total</td><td class="num">%s</td></tr></table>
<p style="font-size:14px">Estimated delivery: <strong>%s</strong></p>
<div class="actions"><button class="btn" type="submit" name="action" value="update">Update totals</button><button class="btn primary" type="submit" name="action" value="place">Place order</button></div>
<p class="hint">Payment terms: %s. Invoices are emailed to %s.</p></div></div></div></form>""" % (
        err_top, approval, promo_note,
        select("Ship to address", "address", [(a["id"], a["label"]) for a in addrs], addr_id, required=True, error=errors.get("address")),
        esc(addr_text(addr)), esc(addr["instructions"] or "none"),
        radios("Shipping method", "method", opts, method) + ('<div class="field-error">%s</div>' % esc(errors["method"]) if errors.get("method") else ""),
        field("PO number", "po", values.get("po", ""), required=bool(cust["require_po"]), error=errors.get("po"), hint="Your purchase order number, printed on the invoice."),
        field("Job reference", "job", values.get("job", ""), error=errors.get("job"), hint="Optional, for example JOB-2026-118 Quenby Robotics"),
        field("Requested delivery date", "requested", values.get("requested", ""), type_="date", error=errors.get("requested"), hint="Optional. Leave empty for the earliest date."),
        field("Send confirmation to", "email_to", values.get("email_to", req.account["email"]), type_="email", error=errors.get("email_to")),
        textarea("Order notes", "notes", values.get("notes", ""), rows=3, hint="Delivery instructions or anything our team should know.", error=errors.get("notes")),
        split_html, items, money(tot["subtotal"]),
        ('<tr><td>Promotion %s</td><td class="num">-%s</td></tr>' % (esc(ev["code"]), money(tot["discount"]))) if tot["discount"] else "",
        esc(method), money(tot["freight"]) if tot["freight"] else "Free", money(tot["tax"]),
        money(tot["total"]), esc(est.strftime("%A, ") + fdate(est)), esc(cust["terms"]), esc(cust["email"]))
    return page(req, "Checkout", body, crumbs=[("Cart", "/cart"), ("Checkout",)])


@app.get("/checkout")
def checkout(req):
    db = req.db
    lines = cart_lines(db, _uid(req))
    if not lines:
        req.flash("info", "Your cart is empty.")
        return redirect("/cart")
    if not can_order(req):
        req.flash("error", "Your login cannot place orders.")
        return redirect("/cart")
    return _checkout_form(req, {}, {}, lines)


@app.post("/checkout")
def checkout_post(req):
    db = req.db
    lines = cart_lines(db, _uid(req))
    if not lines:
        req.flash("info", "Your cart is empty.")
        return redirect("/cart")
    if not can_order(req):
        req.flash("error", "Your login cannot place orders.")
        return redirect("/cart")
    cust = customer(db)
    v = {k: req.field(k) for k in ("address", "method", "po", "job", "requested", "email_to", "notes", "ship_complete")}
    errors = {}
    addr = None
    try:
        addr = db.q1("SELECT * FROM addresses WHERE id = ? AND active = 1", (int(v["address"]),))
    except ValueError:
        pass
    if not addr:
        errors["address"] = "Choose an address to ship to."
    if v["method"] not in pricing.SHIP_METHOD_NAMES:
        errors["method"] = "Choose a shipping method."
    elif v["method"] != "LTL Freight" and v["method"] != "Will Call" and any(l["freight_class"] == "LTL" for l in lines):
        errors["method"] = "Your cart has furniture that ships by LTL freight. Choose LTL Freight or Will call pickup."
    if req.field("action") != "update":
        if cust["require_po"] and not v["po"]:
            errors["po"] = "Enter a PO number. Your account requires one on every order."
        elif v["po"]:
            if len(v["po"]) > 24:
                errors["po"] = "A PO number can have at most 24 characters."
            else:
                dup = db.q1("SELECT order_no FROM orders WHERE UPPER(po_number) = UPPER(?) AND status != 'Cancelled'", (v["po"],))
                if dup:
                    errors["po"] = "PO number %s is already used on order %s. Use a new PO number." % (v["po"], dup["order_no"])
        if v["requested"]:
            d = parse_date(v["requested"])
            earliest = estimate_delivery(db, [(l["sku"], l["qty"]) for l in lines], v["method"] if v["method"] in pricing.SHIP_METHOD_NAMES else "Ground")
            if not d:
                errors["requested"] = "Enter the date as YYYY-MM-DD, for example 2026-10-30."
            elif d < earliest:
                errors["requested"] = "The earliest delivery for this order is %s." % fdate(earliest)
            elif d.weekday() >= 5:
                errors["requested"] = "We deliver Monday to Friday. Choose a weekday."
            elif d > today(db) + dt.timedelta(days=120):
                errors["requested"] = "Choose a date within 120 days."
        if v["email_to"] and ("@" not in v["email_to"] or "." not in v["email_to"].split("@")[-1]):
            errors["email_to"] = "Enter a valid email address."
        if len(v["notes"]) > 500:
            errors["notes"] = "Notes can have at most 500 characters."
    if errors or req.field("action") == "update":
        return _checkout_form(req, v, errors, lines)
    tot, ev = promos.totals_with_promo(db, _uid(req), lines, v["method"], addr["state"])
    promo_code = ev["code"] if ev and ev["ok"] else None
    avail = (cust["credit_limit_cents"] or 0) - open_balance(db) - unbilled(db)
    if tot["total"] > avail:
        errors["po"] = None
        req.flash("error", "This order (%s) is more than your available credit (%s). Pay open invoices or call your account manager." % (money(tot["total"]), money(max(0, avail))))
        return _checkout_form(req, v, {}, lines)
    ono = next_order_no(db)
    over = tot["total"] > (cust["approval_limit_cents"] or 0)
    status, approved_by, approved_at = "Processing", None, None
    if over:
        if req.account["role"] in ("Administrator", "Approver"):
            approved_by, approved_at = req.account["name"], now_iso(db)
        else:
            status = "Pending approval"
    est = estimate_delivery(db, [(l["sku"], l["qty"]) for l in lines], v["method"])
    with db.transaction():
        db.insert("orders", {"order_no": ono, "po_number": v["po"] or None, "job_ref": v["job"] or None, "user_id": _uid(req),
                             "placed_at": now_iso(db), "status": status, "ship_address_id": addr["id"], "ship_to": addr_text(addr),
                             "ship_method": v["method"], "requested_date": v["requested"] or None, "subtotal_cents": tot["subtotal"],
                             "freight_cents": tot["freight"], "tax_cents": tot["tax"], "total_cents": tot["total"], "notes": v["notes"] or None,
                             "quote_no": None, "source": "Web", "approved_by": approved_by, "cancelled_at": None, "cancel_reason": None,
                             "est_delivery": (v["requested"] or est.isoformat()), "email_to": v["email_to"] or None, "approved_at": approved_at,
                             "promo_code": promo_code, "discount_cents": tot["discount"], "ship_complete": 1 if v["ship_complete"] == "1" else 0})
        for n, l in enumerate(lines, 1):
            backordered = max(0, l["qty"] - on_hand(db, l["sku"]))
            db.insert("order_lines", {"order_no": ono, "line_no": n, "sku": l["sku"], "name": l["name"], "qty": l["qty"],
                                      "unit_cents": l["unit_cents"], "qty_shipped": 0, "qty_backordered": backordered})
            allocate_stock(db, l["sku"], l["qty"])
        db.ex("DELETE FROM cart_items WHERE user_id = ?", (_uid(req),))
        db.ex("DELETE FROM cart_promos WHERE user_id = ?", (_uid(req),))
    db.log(req.account["email"], "order.placed", "orders", ono, {
        "po": v["po"], "total_cents": tot["total"], "status": status, "method": v["method"], "ship_to": addr["label"],
        "promo_code": promo_code, "discount_cents": tot["discount"], "ship_complete": v["ship_complete"] == "1",
        "lines": [{"sku": l["sku"], "qty": l["qty"], "unit_cents": l["unit_cents"]} for l in lines]})
    emails.order_placed(db, req.account["email"], ono)
    return redirect("/orders/%s?placed=1" % ono)


@app.get("/product/<sku>/spec-sheet.pdf")
def spec_sheet(req, sku):
    import docs
    p = product(req.db, sku)
    if not p:
        raise not_found()
    req.db.log(req.account["email"], "spec_sheet.downloaded", "products", sku)
    return download(docs.spec_pdf(req.db, p), "application/pdf", "%s-spec-sheet.pdf" % sku)
