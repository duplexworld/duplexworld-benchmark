# Tarnwick Supply promotions: the rules a promotion code follows, the cart's code box and the offers page
"""Promotion codes.

Plain words: Tarnwick runs a few offers at a time (10% off breakroom supplies in October, free 2nd Day Air over
$1,500, $40 off each Velmora task chair when you buy six). A buyer types a code in the cart; the site checks the
dates, what is in the cart and the minimums, and either takes the discount off or says exactly why it does not apply.
One code per order. The same rules run in the cart, at checkout and when the order is placed, so the numbers agree.
"""
import datetime as dt

from sitekit.app import redirect
from sitekit.html import esc, money, fdate, plural, field
from core import app, page, today, now_iso, contract, tiers, cart_lines
import pricing


def promo(db, code):
    return db.q1("SELECT * FROM promotions WHERE UPPER(code) = UPPER(?)", ((code or "").strip(),))


def _dept_and_cat(db, sku):
    return db.q1("SELECT c.slug AS cat, d.slug AS dept, b.slug AS brand, p.freight_class FROM products p "
                 "JOIN categories c ON c.id = p.category_id LEFT JOIN categories d ON d.id = c.parent_id "
                 "JOIN brands b ON b.id = p.brand_id WHERE p.sku = ?", (sku,)) or {}


def _at_contract(db, sku, qty, unit_cents):
    c = contract(db, sku)
    return bool(c) and c["unit_cents"] == unit_cents


def evaluate(db, code, lines, method=None):
    """Whether `code` applies to these cart lines, and how much it takes off.

 lines: dicts with sku, qty, unit_cents, line_cents (cart_lines). Returns {ok, code, title, message, discount,
 free_method, eligible} where message says what happened or exactly why the code does not apply."""
    p = promo(db, code)
    out = {"ok": False, "code": (code or "").strip().upper(), "title": "", "message": "", "discount": 0, "free_method": None,
           "eligible": []}
    if not (code or "").strip():
        out["message"] = "Enter a promotion code."
        return out
    if not p or not p["active"]:
        out["message"] = "We do not recognize the code %s. Check the spelling and try again." % out["code"]
        return out
    out["code"], out["title"] = p["code"], p["title"]
    d = today(db).isoformat()
    if d < p["starts"]:
        out["message"] = "The code %s starts on %s." % (p["code"], fdate(p["starts"]))
        return out
    if d > p["ends"]:
        out["message"] = "The code %s expired on %s." % (p["code"], fdate(p["ends"]))
        return out
    if p["once_per_account"] and db.val("SELECT COUNT(*) FROM orders", default=0):
        out["message"] = "The code %s is for a first web order only, and your account already has orders." % p["code"]
        return out
    elig = []
    for l in lines:
        info = _dept_and_cat(db, l["sku"])
        if p["scope"] == "department" and info.get("dept") != p["scope_value"]:
            continue
        if p["scope"] == "brand_category":
            brand, cat = (p["scope_value"] or "/").split("/", 1)
            if info.get("brand") != brand or info.get("cat") != cat:
                continue
        if p["excludes_contract"] and _at_contract(db, l["sku"], l["qty"], l["unit_cents"]):
            continue
        elig.append(l)
    out["eligible"] = [l["sku"] for l in elig]
    goods = sum(l["line_cents"] for l in elig)
    qty = sum(l["qty"] for l in elig)
    what = {"department": "items from that department", "brand_category": "qualifying items"}.get(p["scope"], "items")
    if p["scope"] in ("department", "brand_category") and not elig:
        extra = " Items at your contract price do not count." if p["excludes_contract"] else ""
        out["message"] = "Your cart has no items that %s applies to.%s" % (p["code"], extra)
        return out
    if p["min_qty"] and qty < p["min_qty"]:
        out["message"] = "%s needs at least %d qualifying items in one order; your cart has %d." % (p["code"], p["min_qty"], qty)
        return out
    if p["min_cents"] and goods < p["min_cents"]:
        out["message"] = "%s needs %s of %s; your cart has %s. Add %s more to use it." % (
            p["code"], money(p["min_cents"]), what, money(goods), money(p["min_cents"] - goods))
        return out
    if p["kind"] == "percent":
        out["discount"] = int(round(goods * p["value"] / 100.0))
    elif p["kind"] == "per_unit":
        out["discount"] = p["value"] * qty
    elif p["kind"] == "free_shipping":
        if any(_dept_and_cat(db, l["sku"]).get("freight_class") == "LTL" for l in lines):
            out["message"] = "Your cart has items that ship by LTL freight, so free %s does not apply." % p["scope_value"]
            return out
        out["free_method"] = p["scope_value"]
    out["ok"] = True
    if out["free_method"]:
        out["message"] = "%s applied: choose %s at checkout and its freight is free." % (p["code"], out["free_method"])
    else:
        out["message"] = "%s applied: %s off." % (p["code"], money(out["discount"]))
    return out


def cart_promo(db, uid, lines, method=None):
    """The code saved on this login's cart, evaluated against the cart now (None when there is none)."""
    row = db.q1("SELECT code FROM cart_promos WHERE user_id = ?", (uid,))
    if not row:
        return None
    return evaluate(db, row["code"], lines, method)


def totals_with_promo(db, uid, lines, method, state):
    """pricing.totals for cart lines with the saved promotion applied when it is valid."""
    ev = cart_promo(db, uid, lines, method)
    disc = ev["discount"] if ev and ev["ok"] else 0
    free = ev["free_method"] if ev and ev["ok"] else None
    tot = pricing.totals([(l["qty"], l["unit_cents"], l["weight_lb"]) for l in lines], method, state, discount=disc, free_method=free)
    return tot, ev


def promo_box(req, lines, method):
    """The cart's promotion code box: the field and Apply, or the applied code with Remove."""
    db = req.db
    ev = cart_promo(db, req.account["id"], lines, method)
    if ev:
        cls = "ok" if ev["ok"] else "error"
        msg = ev["message"] if ev["ok"] else ("%s does not apply right now. %s" % (ev["code"], ev["message"]))
        return ('<div class="promo-box"><div class="flash %s" style="margin:0 0 8px">%s</div>'
                '<form method="post" action="/cart/promo/remove"><button class="btn small" type="submit">Remove code %s</button></form></div>'
                % (cls, esc(msg), esc(ev["code"])))
    return ('<form class="promo-box" method="post" action="/cart/promo"><div class="form-row" style="align-items:end">%s'
            '<div class="field"><button class="btn small" type="submit">Apply</button></div></div></form>'
            % field("Promotion code", "code", "", fid="promo_code", placeholder="For example BREAK10"))


@app.post("/cart/promo")
def cart_promo_apply(req):
    db = req.db
    uid = req.account["id"]
    code = req.field("code").strip()
    lines = cart_lines(db, uid)
    ev = evaluate(db, code, lines)
    db.log(req.account["email"], "promo.tried", "cart_promos", uid, {"code": code.upper(), "ok": ev["ok"], "message": ev["message"]})
    if not ev["ok"]:
        req.flash("error", ev["message"])
        return redirect("/cart")
    db.ex("INSERT OR REPLACE INTO cart_promos (user_id, code, applied) VALUES (?, ?, ?)", (uid, ev["code"], now_iso(db)))
    db.log(req.account["email"], "promo.applied", "cart_promos", uid, {"code": ev["code"], "discount_cents": ev["discount"],
                                                                         "free_method": ev["free_method"]})
    req.flash("ok", ev["message"])
    return redirect("/cart")


@app.post("/cart/promo/remove")
def cart_promo_remove(req):
    db = req.db
    uid = req.account["id"]
    row = db.q1("SELECT code FROM cart_promos WHERE user_id = ?", (uid,))
    db.ex("DELETE FROM cart_promos WHERE user_id = ?", (uid,))
    if row:
        db.log(req.account["email"], "promo.removed", "cart_promos", uid, {"code": row["code"]})
        req.flash("ok", "Removed the code %s." % row["code"])
    return redirect("/cart")


def banner_html(db):
    rows = db.q("SELECT * FROM promotions WHERE banner = 1 AND active = 1 AND starts <= ? AND ends >= ? ORDER BY ends",
                (today(db).isoformat(), today(db).isoformat()))
    return "".join('<div class="banner promo"><span class="tag">Offer</span><div><strong>%s</strong> with code <strong>%s</strong> '
                   'until %s. <a href="/promotions">See the terms</a></div></div>' % (esc(p["title"]), esc(p["code"]), esc(fdate(p["ends"])))
                   for p in rows)


@app.get("/promotions")
def promotions(req):
    db = req.db
    d = today(db).isoformat()
    cur = db.q("SELECT * FROM promotions WHERE active = 1 AND starts <= ? AND ends >= ? AND once_per_account = 0 ORDER BY ends", (d, d))
    nxt = db.q("SELECT * FROM promotions WHERE active = 1 AND starts > ? ORDER BY starts", (d,))

    def card(p, upcoming=False):
        when = ("Starts %s, ends %s" % (fdate(p["starts"]), fdate(p["ends"]))) if upcoming else ("Ends %s" % fdate(p["ends"]))
        return ('<div class="card promo-card"><div class="promo-code">%s</div><h3>%s</h3><p>%s</p><p class="muted">%s</p></div>'
                % (esc(p["code"]), esc(p["title"]), esc(p["description"]), esc(when)))
    body = ('<h1>Current offers</h1><p class="muted">Enter a code in your cart. One code per order; codes cannot be combined. '
            'Discounts come off the goods before freight and tax.</p><div class="grid3">%s</div>%s') % (
        "".join(card(p) for p in cur) or '<p>No offers right now.</p>',
        ('<h2 style="margin-top:22px">Coming soon</h2><div class="grid3">%s</div>' % "".join(card(p, True) for p in nxt)) if nxt else "")
    return page(req, "Current offers", body, crumbs=[("Current offers",)])
