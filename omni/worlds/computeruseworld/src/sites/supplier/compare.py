# Tarnwick Supply product comparison, recently viewed products and "often bought together"
"""Comparing products side by side, and the product strips that help a buyer find things again.

Plain words: a buyer can tick up to four products for comparison and see them in one table (price, contract price,
stock, delivery and every specification, with an option to show only the rows that differ). The site also remembers
the last products this browser looked at, and shows what Tarnwick's customers usually order together with a product.
"""
from sitekit.app import redirect, not_found
from sitekit.html import esc, money, fdate
from core import (app, page, product, your_price, contract, tiers, unit_price, on_hand, avail_html, estimate_delivery,
                  img_url, customer)
import reviews

MAX_COMPARE = 4
MAX_RECENT = 12


def compare_list(req):
    return list((req.session or {}).get("compare") or [])


def recent_list(req):
    return list((req.session or {}).get("recent") or [])


def remember_view(req, sku):
    if req.session is None:
        return
    r = [s for s in recent_list(req) if s != sku]
    req.session["recent"] = ([sku] + r)[:MAX_RECENT]


def _safe_next(v, default):
    return v if (v or "").startswith("/") and not v.startswith("//") else default


@app.post("/compare/add")
def compare_add(req):
    db = req.db
    sku = req.field("sku").upper()
    nxt = _safe_next(req.field("next"), "/compare")
    p = db.q1("SELECT sku, name FROM products WHERE sku = ?", (sku,))
    if not p:
        req.flash("error", "Item %s was not found." % sku)
        return redirect(nxt)
    cur = compare_list(req)
    if sku in cur:
        req.flash("info", "%s is already in your comparison." % p["name"])
    elif len(cur) >= MAX_COMPARE:
        req.flash("error", "You can compare up to %d products. Remove one from the comparison first." % MAX_COMPARE)
    else:
        cur.append(sku)
        req.session["compare"] = cur
        db.log(req.account["email"], "compare.added", "products", sku, {"sku": sku, "count": len(cur)})
        req.flash("ok", "Added %s to the comparison (%d of %d). Compare them on the Compare page." % (p["name"], len(cur), MAX_COMPARE))
    return redirect(nxt)


@app.post("/compare/remove")
def compare_remove(req):
    sku = req.field("sku").upper()
    cur = [s for s in compare_list(req) if s != sku]
    req.session["compare"] = cur
    req.db.log(req.account["email"], "compare.removed", "products", sku, {"sku": sku, "count": len(cur)})
    return redirect(_safe_next(req.field("next"), "/compare"))


@app.post("/compare/clear")
def compare_clear(req):
    req.session["compare"] = []
    req.db.log(req.account["email"], "compare.cleared", None, None)
    return redirect(_safe_next(req.field("next"), "/compare"))


def compare_bar(req):
    """The strip under a listing that names the products picked for comparison."""
    cur = compare_list(req)
    if not cur:
        return ""
    db = req.db
    names = [db.val("SELECT name FROM products WHERE sku = ?", (s,), s) for s in cur]
    return ('<div class="compare-bar"><strong>Compare (%d of %d):</strong> %s <a class="btn small primary" href="/compare">Compare now</a>'
            '<form class="inline-form" method="post" action="/compare/clear"><input type="hidden" name="next" value="%s">'
            '<button class="btn small link" type="submit">Clear comparison</button></form></div>') % (
        len(cur), MAX_COMPARE, ", ".join(esc(n) for n in names), esc(req.url_with()))


@app.get("/compare")
def compare_page(req):
    db = req.db
    cur = [s for s in compare_list(req) if db.q1("SELECT 1 FROM products WHERE sku = ?", (s,))]
    if not cur:
        body = ('<h1>Compare products</h1><div class="empty"><h3>Nothing to compare yet</h3><p>Use <strong>Compare</strong> on '
                'product cards or product pages to add up to four products.</p><p><a class="btn primary" href="/catalog">Shop by department</a></p></div>')
        return page(req, "Compare products", body, crumbs=[("Compare products",)])
    only_diff = req.arg("diff") == "1"
    ps = [product(db, s) for s in cur]
    rows = []

    def row(label, vals, always=False):
        same = len(set(vals)) <= 1
        if only_diff and same and not always:
            return
        rows.append('<tr%s><th scope="row">%s</th>%s</tr>' % ("" if same else ' class="differs"', esc(label),
                                                               "".join("<td>%s</td>" % v for v in vals)))
    head = "".join('<th scope="col"><img src="%s" alt="" width="120" height="120"><div><a href="/product/%s">%s</a></div>'
                   '<div class="muted" style="font-size:12.5px;font-weight:400">Item %s</div></th>' % (
                       img_url(p["sku"]), esc(p["sku"]), esc(p["name"]), esc(p["sku"])) for p in ps)
    row("Brand", [esc(p["brand"]) for p in ps])
    row("Your price (1)", ["<strong>%s</strong> / %s" % (money(your_price(db, p["sku"])), esc(p["unit"])) for p in ps], always=True)
    row("List price", [money(p["list_cents"]) for p in ps])
    row("Contract price", [money(contract(db, p["sku"])["unit_cents"]) if contract(db, p["sku"]) else "None" for p in ps])
    row("Price at 10", [money(unit_price(db, p["sku"], 10)) for p in ps])
    row("Rating", [reviews.rating_line(db, p["sku"], link=False) for p in ps])
    row("Availability", [avail_html(db, p) for p in ps])
    row("Ground delivery by", [fdate(estimate_delivery(db, [(p["sku"], 1)], "LTL Freight" if p["freight_class"] == "LTL" else "Ground"))
                               if p["status"] != "Discontinued" else "Not available" for p in ps])
    row("Ships by", [esc(p["freight_class"]) for p in ps])
    keys = []
    for p in ps:
        for k, _v in p["specs"]:
            if k not in keys and k != "Brand":
                keys.append(k)
    for k in keys:
        row(k, [esc(dict((a, b) for a, b in p["specs"]).get(k, "")) or '<span class="muted">Not listed</span>' for p in ps])
    acts = "".join('<td><form method="post" action="/cart/add"><input type="hidden" name="sku" value="%s"><input type="hidden" name="next" value="/compare">'
                   '<label class="qty-label" for="cmp_q_%s">Quantity</label><input class="qtybox" type="number" min="1" id="cmp_q_%s" name="qty" value="1"> '
                   '<button class="btn primary small" type="submit"%s>Add to cart</button></form>'
                   '<form method="post" action="/compare/remove" style="margin-top:6px"><input type="hidden" name="sku" value="%s">'
                   '<button class="btn small link" type="submit" aria-label="Remove %s from the comparison">Remove</button></form></td>' % (
                       esc(p["sku"]), esc(p["sku"]), esc(p["sku"]), " disabled" if p["status"] == "Discontinued" else "", esc(p["sku"]),
                       esc(p["name"])) for p in ps)
    body = ('<h1>Compare products</h1><form class="toolbar" method="get" action="/compare" style="justify-content:flex-start;gap:12px">'
            '<div class="check"><input type="checkbox" id="cmp_diff" name="diff" value="1"%s> <label for="cmp_diff">Show only differences</label></div>'
            '<button class="btn small dark" type="submit">Apply</button>'
            '</form><div class="tablewrap"><table class="data compare"><thead><tr><th></th>%s</tr></thead><tbody>%s<tr><th></th>%s</tr></tbody></table></div>'
            '<form method="post" action="/compare/clear" style="margin-top:12px"><button class="btn" type="submit">Clear comparison</button></form>') % (
        " checked" if only_diff else "", head, "".join(rows), acts)
    db.log(req.account["email"], "compare.viewed", None, None, {"skus": cur, "diff": only_diff})
    return page(req, "Compare products", body, crumbs=[("Compare products",)])


def often_bought(db, sku, limit=4):
    rows = db.q("SELECT l2.sku, COUNT(*) AS n FROM order_lines l1 JOIN order_lines l2 ON l2.order_no = l1.order_no AND l2.sku != l1.sku "
                "JOIN products p ON p.sku = l2.sku WHERE l1.sku = ? AND p.status != 'Discontinued' GROUP BY l2.sku "
                "ORDER BY n DESC, l2.sku LIMIT ?", (sku, limit))
    out = [r["sku"] for r in rows]
    if len(out) < limit:
        p = db.q1("SELECT category_id, family FROM products WHERE sku = ?", (sku,))
        more = db.q("SELECT p.sku FROM products p LEFT JOIN order_lines l ON l.sku = p.sku WHERE p.category_id = ? AND p.sku != ? "
                    "AND p.family != ? AND p.status != 'Discontinued' GROUP BY p.sku ORDER BY COUNT(l.sku) DESC, p.sku LIMIT ?",
                    (p["category_id"], sku, p["family"] or "", limit))
        for r in more:
            if r["sku"] not in out and len(out) < limit:
                out.append(r["sku"])
    return out


def strip(req, title, skus, return_to, sid):
    """A row of small product cards (name, price, availability, Add to cart)."""
    db = req.db
    if not skus:
        return ""
    from core import product_card
    cards = []
    for s in skus:
        p = db.q1("SELECT p.*, b.name AS brand FROM products p JOIN brands b ON b.id = p.brand_id WHERE p.sku = ?", (s,))
        if p:
            cards.append(product_card(db, p, return_to))
    return '<div class="card" id="%s"><h2>%s</h2><div class="pgrid">%s</div></div>' % (sid, esc(title), "".join(cards))
