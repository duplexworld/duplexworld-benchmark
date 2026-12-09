# tests for the supplier site (Tarnwick Supply): pages, forms, prices, orders, downloads, /__state and reset
"""The supplier site, run as its own process on 127.0.0.1 with a free port (python3.10 when the host has it).

Plain words: start the site from its seed, walk its pages like a browser, place an order, ask for a quote, cancel
and return, download an invoice, and check the scorer's /__state door: it answers only with the token and never
through the router, and a reset brings the seed back. No network, no model, no VM.
"""
import os
import re
import subprocess
import sys
import time

import pytest

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITES = os.path.join(WORLD, "src", "sites")
sys.path.insert(0, SITES)
from sitekit.testclient import SiteProcess, pdf_text, unlabelled_fields, visible_text  # noqa: E402


@pytest.fixture(scope="module")
def site():
    s = SiteProcess("supplier").start()
    yield s
    log = s.server_log()
    s.stop()
    assert "Traceback" not in log, log[-3000:]


@pytest.fixture
def fresh(site):
    site.state("/reset", post=True)
    return site


def q1(site, sql):
    rows = site.state("/sql?q=" + sql)
    return rows[0] if rows else None


def test_seed_file_is_current():
    r = subprocess.run([sys.executable, os.path.join(SITES, "supplier", "build_seed.py"), "--check"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "current" in r.stdout, r.stdout + r.stderr


def test_seed_volumes(site):
    info = site.state("/info")
    t = info["tables"]
    assert t["products"] >= 300 and t["orders"] >= 150 and t["invoices"] >= 100 and t["order_lines"] >= 500
    assert info["clock_now"].startswith("2026-10-19T09:3")


PAGES = ["/", "/catalog", "/c/seating", "/c/task-chairs", "/search?q=paper", "/search?q=chair&brand=velmora&instock=1&sort=price_asc",
         "/brands", "/brand/cobaltine", "/quick-order", "/lists", "/lists/1", "/cart", "/orders", "/orders?status=Delivered&sort=total:desc",
         "/invoices", "/invoices?status=Overdue", "/quotes", "/quotes/new", "/returns", "/notices", "/notices/2", "/account",
         "/account/addresses", "/account/addresses/new", "/account/users", "/account/settings", "/account/password", "/support", "/support/new"]


def test_pages_render_with_labelled_fields(site):
    b = site.browser()
    for p in PAGES:
        r = b.get(p)
        assert r.status == 200, (p, r.status, r.text[:300])
        assert "Tarnwick Supply" in r.text and "/__state" not in r.text, p
        assert not unlabelled_fields(r.text), (p, unlabelled_fields(r.text))
    # detail pages taken from the data
    o = q1(site, "SELECT order_no FROM orders WHERE status = 'Delivered' ORDER BY placed_at DESC LIMIT 1")
    i = q1(site, "SELECT invoice_no FROM invoices LIMIT 1")
    q = q1(site, "SELECT quote_no FROM quotes WHERE status = 'Quoted' LIMIT 1") or q1(site, "SELECT quote_no FROM quotes LIMIT 1")
    rm = q1(site, "SELECT rma_no FROM returns LIMIT 1")
    tk = q1(site, "SELECT tracking FROM shipments WHERE tracking IS NOT NULL LIMIT 1")
    for p in ["/orders/" + o["order_no"], "/invoices/" + i["invoice_no"], "/quotes/" + q["quote_no"], "/returns/" + rm["rma_no"],
              "/track/" + tk["tracking"], "/product/TW-11013", "/support/" + q1(site, "SELECT ticket_no FROM tickets LIMIT 1")["ticket_no"]]:
        r = b.get(p)
        assert r.status == 200, (p, r.status)
        assert not unlabelled_fields(r.text), (p, unlabelled_fields(r.text))
    assert b.get("/product/TW-00000").status == 404
    assert b.get("/no/such/page").status == 404


def test_product_page_prices_stock_and_picture(site):
    b = site.browser()
    r = b.get("/product/TW-11013")
    text = visible_text(r.text)
    assert "Arc Mesh Task Chair, Graphite" in text and "Item TW-11013" in text
    assert "Your contract price" in text and "Quantity" in text and "Add to cart" in text
    assert "Portland DC" in text and "arrives by Thu, Oct 22, 2026" in text
    img = b.get("/img/p/TW-11013.svg")
    assert img.status == 200 and img.headers["Content-Type"].startswith("image/svg+xml") and b"<svg" in img.body
    pdf = b.get("/product/TW-11013/spec-sheet.pdf")
    assert pdf.body[:5] == b"%PDF-" and "Arc Mesh Task Chair" in pdf_text(pdf.body)


def test_search_filters_and_pagination(site):
    b = site.browser()
    r = b.get("/search?q=paper")
    n = int(re.search(r"<strong>([\d,]+) products?</strong>", r.text).group(1).replace(",", ""))
    assert n >= 5
    assert b.get("/search?q=TW-11013").url.endswith("/product/TW-11013")
    r = b.get("/c/office-supplies?per=12")
    assert "Showing 1 to 12 of" in r.text and 'rel="next"' in r.text
    r = b.get("/search?q=zzzzqqq")
    assert "No products match" in r.text


def test_order_flow_with_validation(fresh):
    site = fresh
    b = site.browser()
    sku = "TW-11013"
    tiers = site.state("/table/price_tiers?sku=" + sku)
    contract = site.state("/table/contract_prices?sku=" + sku)
    stock_before = {r["wh"]: r["on_hand"] for r in site.state("/table/stock?sku=" + sku)}
    r = b.post("/cart/add", {"sku": sku, "qty": "12", "next": "/cart"})
    assert "Added 12 x Arc Mesh Task Chair, Graphite to your cart." in r.text
    b.post("/cart/add", {"sku": "TW-11013", "qty": "abc", "next": "/cart"})
    assert "Enter a quantity of 1 or more" in b.last.text
    cart = site.state("/cart")
    assert [(c["sku"], c["qty"]) for c in cart] == [(sku, 12)]
    best_tier = [t["unit_cents"] for t in tiers if t["min_qty"] <= 12][-1]
    assert cart[0]["unit_cents"] == min(best_tier, contract[0]["unit_cents"])
    r = b.get("/checkout")
    assert r.status == 200 and "Place order" in r.text
    addr = q1(site, "SELECT id FROM addresses WHERE label = 'Fernlow Workshop'")["id"]
    form = {"address": str(addr), "method": "Ground", "po": "", "job": "", "requested": "", "email_to": "purchasing@fernlow.test", "notes": "", "action": "place"}
    r = b.post("/checkout", form)
    assert "Enter a PO number" in r.text
    used = q1(site, "SELECT po_number FROM orders WHERE status != 'Cancelled' LIMIT 1")["po_number"]
    r = b.post("/checkout", dict(form, po=used))
    assert "is already used on order" in r.text
    r = b.post("/checkout", dict(form, po="PO-TEST-0001", requested="2026-10-20"))
    assert "The earliest delivery for this order is Oct 22, 2026" in r.text
    r = b.post("/checkout", dict(form, po="PO-TEST-0001"))
    assert r.status == 200 and "?placed=1" in b.path and "is placed" in r.text
    new = site.state("/orders/new")
    assert len(new) == 1
    o = new[0]
    assert o["po_number"] == "PO-TEST-0001" and o["status"] == "Processing" and o["ship_method"] == "Ground"
    assert o["delivery_date"] == "2026-10-22" and o["new"] is True
    assert abs(o["t_wall"] - time.time()) < 120 and o["created_at"].startswith("2026-10-19T09:3")
    assert [(l["sku"], l["qty"]) for l in o["lines"]] == [(sku, 12)]
    assert o["total_cents"] == o["subtotal_cents"] + o["freight_cents"] + o["tax_cents"] and o["freight_cents"] == 0
    assert site.state("/cart") == []
    stock_after = {r["wh"]: r["on_hand"] for r in site.state("/table/stock?sku=" + sku)}
    assert sum(stock_after.values()) == sum(stock_before.values()) - 12 and stock_after["PDX"] == stock_before["PDX"] - min(12, stock_before["PDX"])
    ev = [e for e in site.state("/events") if e["action"] == "order.placed"]
    assert ev and ev[-1]["key"] == o["order_no"] and ev[-1]["detail"]["po"] == "PO-TEST-0001"
    pdf = b.get("/orders/%s/confirmation.pdf" % o["order_no"])
    assert pdf.headers["Content-Disposition"].startswith("attachment") and o["order_no"] in pdf_text(pdf.body)


def test_buyer_orders_over_the_limit_wait_for_approval(fresh):
    site = fresh
    b = site.browser()
    b.get("/signout")
    r = b.post("/signin", {"email": "elliot.sandoval@fernlow.test", "password": "fernlow2026", "next": "/"})
    assert "Elliot" in r.text
    b.post("/cart/add", {"sku": "TW-11013", "qty": "20", "next": "/cart"})
    addr = q1(site, "SELECT id FROM addresses WHERE label = 'Fernlow Workshop'")["id"]
    r = b.post("/checkout", {"address": str(addr), "method": "Ground", "po": "PO-TEST-0002", "action": "place"})
    assert "waiting for approval" in r.text
    o = site.state("/orders/new")[0]
    assert o["status"] == "Pending approval" and o["placed_by"] == "elliot.sandoval@fernlow.test"
    admin = site.browser()
    admin.get("/")
    r = admin.post("/orders/%s/approve" % o["order_no"], {})
    assert "Approved order" in r.text
    assert site.state("/order/" + o["order_no"])["status"] == "Processing"


def test_cancel_and_return(fresh):
    site = fresh
    b = site.browser()
    proc = q1(site, "SELECT order_no FROM orders WHERE status = 'Processing' LIMIT 1")["order_no"]
    r = b.post("/orders/%s/cancel" % proc, {"reason": ""})
    assert "Choose a reason." in r.text
    r = b.post("/orders/%s/cancel" % proc, {"reason": "Duplicate order", "comments": "placed twice"})
    assert "is cancelled" in r.text
    assert site.state("/order/" + proc)["status"] == "Cancelled"
    deliv = q1(site, "SELECT order_no FROM orders WHERE status = 'Delivered' ORDER BY placed_at DESC LIMIT 1")["order_no"]
    r = b.post("/orders/%s/return" % deliv, {"reason": "Defective", "resolution": "Credit"})
    assert "Enter a return quantity for at least one item." in r.text
    r = b.post("/orders/%s/return" % deliv, {"reason": "Defective", "resolution": "Credit", "ret_1": "1", "comments": "lot 2606"})
    assert "is requested" in r.text
    rets = site.state("/returns/new")
    assert len(rets) == 1 and rets[0]["order_no"] == deliv and rets[0]["lines"][0]["qty"] == 1


def test_quote_request(fresh):
    site = fresh
    b = site.browser()
    r = b.post("/quotes/new", {"title": "", "needed": "", "address": "", "line_count": "6"})
    assert "Give the project a name." in r.text and "Add at least one item." in r.text
    r = b.post("/quotes/new", {"title": "Pinegate Labs phase 2", "job": "JOB-2026-140 Pinegate Labs", "needed": "2026-11-20", "address": "2",
                               "line_count": "6", "desc_1": "TW-11013", "qty_1": "24", "target_1": "300", "desc_2": "Acoustic wall panels, 2 x 4 ft, charcoal",
                               "qty_2": "16", "desc_3": "TW-99999", "qty_3": "1"})
    assert "Item TW-99999 is not in the catalog" in r.text
    r = b.post("/quotes/new", {"title": "Pinegate Labs phase 2", "job": "JOB-2026-140 Pinegate Labs", "needed": "2026-11-20", "address": "2",
                               "line_count": "6", "desc_1": "TW-11013", "qty_1": "24", "target_1": "300", "desc_2": "Acoustic wall panels, 2 x 4 ft, charcoal",
                               "qty_2": "16"})
    assert "is sent to your account manager" in r.text
    q = site.state("/quotes/new")
    assert len(q) == 1 and q[0]["status"] == "Submitted" and [(l["sku"], l["qty"], l["target_cents"]) for l in q[0]["lines"]] == [
        ("TW-11013", 24, 30000), (None, 16, None)]


def test_invoice_pdf_statement_and_csv(fresh):
    site = fresh
    b = site.browser()
    inv = q1(site, "SELECT invoice_no, order_no, total_cents FROM invoices WHERE status = 'Overdue' LIMIT 1")
    r = b.get("/invoices/%s/pdf" % inv["invoice_no"])
    assert r.status == 200 and r.headers["Content-Type"] == "application/pdf" and r.body[:5] == b"%PDF-"
    assert "Tarnwick-invoice-%s.pdf" % inv["invoice_no"] in r.headers["Content-Disposition"]
    text = pdf_text(r.body)
    assert inv["invoice_no"] in text and inv["order_no"] in text and "Status: Overdue" in text
    st = b.get("/invoices/statement.pdf")
    assert "STATEMENT" in pdf_text(st.body)
    csv = b.get("/orders/export.csv?status=Delivered")
    lines = csv.text.lstrip("﻿").strip().splitlines()
    assert lines[0].startswith("Order,Placed,PO number")
    assert len(lines) - 1 == q1(site, "SELECT COUNT(*) AS n FROM orders WHERE status = 'Delivered'")["n"]
    downloads = [e["action"] for e in site.state("/downloads")]
    assert downloads == ["invoice.downloaded", "statement.downloaded", "orders.exported"]


def test_pay_invoice(fresh):
    site = fresh
    b = site.browser()
    inv = q1(site, "SELECT invoice_no, total_cents, paid_cents FROM invoices WHERE status = 'Overdue' LIMIT 1")
    r = b.post("/invoices/%s/pay" % inv["invoice_no"], {"amount": "999999", "date": "2026-10-19", "method": "ACH from checking ending 4471 (Tidewell Bank)"})
    assert "is more than the balance due" in r.text
    bal = (inv["total_cents"] - inv["paid_cents"]) / 100.0
    r = b.post("/invoices/%s/pay" % inv["invoice_no"], {"amount": "%.2f" % bal, "date": "2026-10-19", "method": "ACH from checking ending 4471 (Tidewell Bank)", "reference": "RUN-1019"})
    assert "is now paid" in r.text
    pays = site.state("/payments")
    assert len(pays) == 1 and pays[0]["invoice_status"] == "Paid" and pays[0]["balance_cents"] == 0


def test_address_and_settings_forms(fresh):
    site = fresh
    b = site.browser()
    r = b.post("/account/addresses/new", {"label": "Job site: Pinegate Labs", "company": "Pinegate Labs", "line1": "14700 NW Quarry Rock Dr", "city": "Beaverton",
                                          "state": "OR", "zip": "970", "phone": "12"})
    assert "Enter a 5-digit ZIP code" in r.text and "Enter the phone number as" in r.text
    r = b.post("/account/addresses/new", {"label": "Job site: Pinegate Labs", "company": "Pinegate Labs", "line1": "14700 NW Quarry Rock Dr", "city": "Beaverton",
                                          "state": "OR", "zip": "97006", "phone": "(503) 555-0161"})
    assert "Added the address" in r.text
    assert [a["label"] for a in site.state("/addresses") if a["new"]] == ["Job site: Pinegate Labs"]
    b.post("/account/settings", {"email_shipping": "1", "default_ship_method": "2nd Day", "items_per_page": "48"})
    s = site.state("/settings")["purchasing@fernlow.test"]
    assert s["default_ship_method"] == "2nd Day" and s["email_order_confirmation"] == "0" and s["email_shipping"] == "1"


def test_signin_signout(site):
    b = site.browser()
    assert "Good morning" in b.get("/").text  # remembered device: signed in on the first visit
    r = b.get("/signout")
    assert "Sign in to your business account" in r.text and b.path.startswith("/signin")
    assert b.get("/orders").url.split("?")[0].endswith("/signin")
    r = b.post("/signin", {"email": "purchasing@fernlow.test", "password": "wrong", "next": "/orders"})
    assert r.status == 400 and "do not match" in r.text
    r = b.post("/signin", {"email": "purchasing@fernlow.test", "password": "fernlow2026", "next": "/orders"})
    assert r.status == 200 and "Order history" in r.text


def test_state_endpoint_is_guarded_and_reset_works(site):
    b = site.browser()
    nf = b.get("/no/such/page")
    for r in (b.get("/__state/info"), site.state_get("/info", token=False), site.state_get("/info", token="0" * 32),
              site.state_get("/info", headers={"X-Forwarded-For": "127.0.0.1"}), site.state_get("/info", headers={"X-Forwarded-Host": "supplier.test"})):
        assert r.status == 404 and "Page not found" in r.text and '"ok"' not in r.text
    assert nf.status == 404
    bad = site.state_get("/sql?q=DELETE FROM orders")
    assert bad.status == 400 and bad.json()["ok"] is False
    assert site.state_get("/table/nope").status == 404
    b.post("/cart/add", {"sku": "TW-11013", "qty": "1", "next": "/cart"})
    assert site.state("/diff").get("cart_items")
    assert site.state("/history")[-1]["path"].startswith("/cart")
    assert site.state("/reset", post=True) == {"reset": True}
    assert site.state("/diff") == {} and site.state("/events") == [] and site.state("/cart") == []


def test_accept_quote_places_an_order(fresh):
    site = fresh
    b = site.browser()
    q = q1(site, "SELECT quote_no FROM quotes WHERE status = 'Quoted' AND valid_until >= '2026-10-20' ORDER BY quote_no LIMIT 1")["quote_no"]
    r = b.get("/quotes/" + q)
    assert "Accept quote and place order" in r.text and "Download quote (PDF)" in r.text
    pdf = b.get("/quotes/%s/pdf" % q)
    assert q in pdf_text(pdf.body)
    r = b.post("/quotes/%s/accept" % q, {"po": ""})
    assert "Enter a PO number to accept the quote." in r.text
    r = b.post("/quotes/%s/accept" % q, {"po": "PO-TEST-Q1"})
    assert "is accepted and placed as order" in r.text
    o = site.state("/orders/new")[0]
    assert o["quote_no"] == q and o["source"] == "Quote" and o["po_number"] == "PO-TEST-Q1" and o["t_wall"]
    assert [x for x in site.state("/quotes") if x["quote_no"] == q][0]["status"] == "Accepted"


def test_overlay_changes_records_and_clock(tmp_path):
    import json
    import shutil
    seed = tmp_path / "seed"
    seed.mkdir()
    shutil.copy(os.path.join(WORLD, "data", "sites", "supplier", "seed.json"), seed / "seed.json")
    (seed / "overlay.json").write_text(json.dumps({"meta": {"clock_anchor": "2026-11-02T10:00:00"},
                                                   "tables": {"stock": [{"sku": "TW-11013", "wh": "PDX", "on_hand": 3, "next_qty": None, "next_date": None}]}}))
    s = SiteProcess("supplier", seed_dir=str(seed)).start()
    try:
        assert s.state("/info")["clock_now"].startswith("2026-11-02T10:0")
        assert s.state("/table/stock?sku=TW-11013&wh=PDX")[0]["on_hand"] == 3
    finally:
        s.stop()


# section: loop 1, second run: reviews, comparison, price lists, order files, promotions, partial shipping
from sitekit import tabular  # noqa: E402
from sitekit.testclient import forms  # noqa: E402

NEW_PAGES = ["/product/TW-11013/reviews", "/product/TW-11013/reviews?sort=lowest&stars=3&verified=1", "/product/TW-16422/questions",
             "/product/TW-11013/review", "/promotions", "/compare", "/quick-order"]


def test_new_pages_render_with_labelled_fields(site):
    b = site.browser()
    for p in NEW_PAGES:
        r = b.get(p)
        assert r.status == 200, (p, r.status)
        assert not unlabelled_fields(r.text), (p, unlabelled_fields(r.text))
        assert "<form novalidate" in r.text or "<form" not in r.text, p   # the server's messages show, not the browser's bubbles


def test_ratings_match_reviews_and_specs_answer_questions(site):
    # the histogram adds up to the rating count, and the shown average comes from it
    s = q1(site, "SELECT s5, s4, s3, s2, s1 FROM rating_summary WHERE sku = 'TW-11013'")
    n = sum(s.values())
    avg = (5 * s["s5"] + 4 * s["s4"] + 3 * s["s3"] + 2 * s["s2"] + s["s1"]) / float(n)
    b = site.browser()
    text = visible_text(b.get("/product/TW-11013").text)
    assert "%.1f (%d ratings)" % (avg, n) in text and "Based on %d ratings" % n in text
    bad = site.state("/sql?q=SELECT p.sku FROM products p JOIN rating_summary r ON r.sku = p.sku WHERE p.reviews != r.s1 %2B r.s2 %2B r.s3 %2B r.s4 %2B r.s5")
    assert bad == []
    over = site.state("/sql?q=SELECT r.sku, r.rating, COUNT(*) AS n FROM reviews r GROUP BY r.sku, r.rating")
    hist = {x["sku"]: x for x in site.state("/table/rating_summary")}
    assert all(o["n"] <= hist[o["sku"]]["s%d" % o["rating"]] or o["sku"] == "TW-11013" for o in over)
    # every answer that quotes a spec quotes the spec the page shows
    qs = site.state("/sql?q=SELECT q.answer, p.specs FROM questions q JOIN products p ON p.sku = q.sku WHERE q.question LIKE 'What warranty%'")
    assert qs
    import json
    for x in qs:
        w = dict(json.loads(x["specs"]))["Warranty"]
        assert w in x["answer"]
    # the recall shows up in the reviews of the recalled strip
    t = visible_text(b.get("/product/TW-16422/reviews?sort=lowest").text)
    assert "recall" in t.lower()


def test_write_review_vote_and_ask(fresh):
    site = fresh
    b = site.browser()
    r = b.post("/product/TW-11018/review", {"rating": "", "title": "", "body": "short", "recommend": ""})
    assert "Choose a rating" in r.text and "Give your review a title" in r.text and "at least 30 characters" in r.text
    r = b.post("/product/TW-11018/review", {"rating": "4", "title": "Comfortable for long days",
                                            "body": "We put twelve of these on a client's engineering floor and the team likes them.", "recommend": "1"})
    assert "Thanks for your review" in r.text and "Waiting for review" in r.text
    new = site.state("/reviews/new")
    assert len(new) == 1 and new[0]["rating"] == 4 and new[0]["status"] == "Waiting for review" and new[0]["author"] == "Fernlow P." and new[0]["t_wall"]
    r = b.post("/product/TW-11018/review", {"rating": "5", "title": "Again", "body": "x" * 40, "recommend": "1"})
    assert "already reviewed" in r.text
    rid = q1(site, "SELECT id, helpful FROM reviews WHERE sku = 'TW-11018' AND status = 'Published' ORDER BY id LIMIT 1")
    b.post("/reviews/%d/helpful" % rid["id"], {})
    b.post("/reviews/%d/helpful" % rid["id"], {})
    assert q1(site, "SELECT helpful FROM reviews WHERE id = %d" % rid["id"])["helpful"] == rid["helpful"] + 1
    r = b.post("/product/TW-11018/questions", {"question": "Short?"})
    assert "at least 10 characters" in r.text
    r = b.post("/product/TW-11018/questions", {"question": "Can the arms be removed for narrow benches?"})
    assert "Your question is waiting for review" in r.text
    assert site.state("/questions/new")[0]["question"].startswith("Can the arms")


def test_compare_up_to_four(fresh):
    site = fresh
    b = site.browser()
    for sku in ("TW-11013", "TW-11072"):
        b.post("/compare/add", {"sku": sku, "next": "/c/task-chairs"})
    r = b.get("/c/task-chairs")
    assert "Compare (2 of 4):" in r.text
    r = b.get("/compare")
    t = visible_text(r.text)
    assert "Arc Mesh Task Chair, Graphite" in t and "Pivot Ergonomic Chair, Black" in t and 'class="differs"' in r.text
    assert len(b.get("/compare?diff=1").text) < len(r.text)
    for sku in ("TW-11018", "TW-11032"):
        b.post("/compare/add", {"sku": sku, "next": "/compare"})
    r = b.post("/compare/add", {"sku": "TW-11039", "next": "/compare"})
    assert "You can compare up to 4 products" in r.text
    b.post("/compare/remove", {"sku": "TW-11013"})
    assert "Arc Mesh Task Chair, Graphite" not in visible_text(b.get("/compare").text)
    assert [e["action"] for e in site.state("/compare")][:2] == ["compare.added", "compare.added"]


def test_price_list_downloads_match_the_listing(site):
    b = site.browser()
    r = b.get("/c/task-chairs?instock=1&sort=price_asc")
    n = int(re.search(r"<strong>([\d,]+) products?</strong>", r.text).group(1))
    x = b.get("/c/task-chairs?instock=1&sort=price_asc&export=xlsx")
    assert x.headers["Content-Type"] == tabular.XLSX_TYPE and "tarnwick-price-list-task-chairs-2026-10-19.xlsx" in x.headers["Content-Disposition"]
    rows = tabular.read_table("p.xlsx", x.body)
    assert rows[0][:3] == ["Item number", "Description", "Brand"] and len(rows) - 1 == n
    lists = [float(rr[7]) for rr in rows[1:]]
    assert lists == sorted(lists)
    c = b.get("/search?q=paper&export=csv")
    lines = c.text.lstrip("﻿").strip().splitlines()
    assert lines[0].startswith("Item number,Description") and len(lines) > 5
    row = [rr for rr in rows[1:] if rr[0] == "TW-11013"]
    if row:
        assert row[0][8] == "342.32" and row[0][15] == "342.32"
    assert any(e["action"] == "pricelist.downloaded" for e in site.state("/downloads"))


def test_order_file_upload(fresh):
    site = fresh
    b = site.browser()
    csv = b"Item number,Quantity,Note\r\nTW-11013,6,\r\nVLM-ARCM70,1,mfr part\r\nTW-99999,3,\r\nTW-26017,abc,\r\nTW-11142,2,old chair\r\n"
    r = b.post_multipart("/quick-order/upload", {}, {"order_file": ("chairs.csv", csv, "text/csv")})
    assert "/quick-order/upload/" in b.path
    t = visible_text(r.text)
    assert "2 lines ready, 3 need attention" in t and "We could not find item TW-99999" in t and "replaced by TW-11013" in t
    up = site.state("/uploads")[0]
    assert up["filename"] == "chairs.csv" and len(up["sha256"]) == 64 and up["status"] == "Checked"
    r = b.post(b.path + "/add", {})
    assert "Added 2 items from chairs.csv to your cart." in r.text
    assert [(c["sku"], c["qty"]) for c in site.state("/cart")] == [("TW-11013", 7)]
    assert site.state("/uploads")[0]["status"] == "Added"
    # an .xlsx file, as Calc saves it, and the refusals
    xl = tabular.xlsx_bytes(["SKU", "Qty"], [["TW-18047", 4], ["tw-18072", 2]])
    r = b.post_multipart("/quick-order/upload", {}, {"order_file": ("breakroom.xlsx", xl, tabular.XLSX_TYPE)})
    assert "2 lines ready" in visible_text(r.text)
    r = b.post_multipart("/quick-order/upload", {}, {"order_file": ("list.ods", b"PK\x03\x04junk", "application/vnd.oasis.opendocument.spreadsheet")})
    assert "Save the file as .xlsx or .csv" in r.text
    r = b.post_multipart("/quick-order/upload", {}, {})
    assert "Choose a file to upload" in r.text


def test_order_file_from_openpyxl():
    openpyxl = pytest.importorskip("openpyxl")
    import io
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Item #", "Order qty"])
    ws.append(["TW-11013", 3])
    ws.append(["TW-18047", 2.0])
    buf = io.BytesIO()
    wb.save(buf)
    rows = tabular.read_table("o.xlsx", buf.getvalue())
    assert rows == [["Item #", "Order qty"], ["TW-11013", "3"], ["TW-18047", "2"]]
    assert tabular.find_header(rows, {"sku": ["item #"], "qty": ["order qty"]}) == ({"sku": 0, "qty": 1}, 1)


def _cart_text(b):
    return visible_text(b.get("/cart").text)


def test_promotion_codes(fresh):
    site = fresh
    b = site.browser()
    b.post("/cart/add", {"sku": "TW-18047", "qty": "3", "next": "/cart"})     # pods, no contract price, $49.99
    b.post("/cart/add", {"sku": "TW-18017", "qty": "10", "next": "/cart"})    # coffee at contract price: does not count
    for code, words in (("NOPE", "We do not recognize the code NOPE"), ("summer26", "The code SUMMER26 expired on Aug 31, 2026"),
                        ("PACK15", "The code PACK15 starts on Nov 2, 2026"), ("WELCOME15", "first web order only"),
                        ("BREAK10", "BREAK10 needs $150.00 of items from that department; your cart has $149.97. Add $0.03 more")):
        r = b.post("/cart/promo", {"code": code})
        assert words in r.text, (code, visible_text(r.text)[:400])
    line = q1(site, "SELECT id FROM cart_items WHERE sku = 'TW-18047'")["id"]
    b.post("/cart/update", {"line": str(line), "qty": "4"})
    r = b.post("/cart/promo", {"code": "break10"})
    t = visible_text(r.text)
    assert "BREAK10 applied: $20.00 off." in t and "Promotion BREAK10 -$20.00" in t
    p = site.state("/promo")
    assert p["cart"][0]["code"] == "BREAK10" and [x["ok"] for x in p["tried"]] == [False] * 5 + [True]
    # the code is checked again at checkout and stored on the order
    addr = q1(site, "SELECT id FROM addresses WHERE label = 'Fernlow Workshop'")["id"]
    r = b.post("/checkout", {"address": str(addr), "method": "Ground", "po": "PO-PROMO-1", "action": "place"})
    assert "Promotion BREAK10" in visible_text(r.text)
    o = site.state("/orders/new")[0]
    assert o["promo_code"] == "BREAK10" and o["discount_cents"] == 2000
    assert o["total_cents"] == o["subtotal_cents"] - o["discount_cents"] + o["freight_cents"] + o["tax_cents"]
    assert site.state("/promo")["cart"] == [] and site.state("/promo")["orders"][0]["promo_code"] == "BREAK10"
    pdf = b.get("/orders/%s/confirmation.pdf" % o["order_no"])
    assert "Promotion BREAK10" in pdf_text(pdf.body)


def test_chair_and_freight_promotions(fresh):
    site = fresh
    b = site.browser()
    b.post("/cart/add", {"sku": "TW-11013", "qty": "5", "next": "/cart"})
    r = b.post("/cart/promo", {"code": "CHAIR40"})
    assert "CHAIR40 needs at least 6 qualifying items in one order; your cart has 5." in r.text
    b.post("/cart/add", {"sku": "TW-11072", "qty": "1", "next": "/cart"})
    r = b.post("/cart/promo", {"code": "CHAIR40"})
    assert "CHAIR40 applied: $240.00 off." in r.text
    b.post("/cart/promo/remove", {})
    r = b.post("/cart/promo", {"code": "FREE2DAY"})
    assert "FREE2DAY applied: choose 2nd Day at checkout" in r.text
    addr = q1(site, "SELECT id FROM addresses WHERE label = 'Fernlow Workshop'")["id"]
    r = b.post("/checkout", {"address": str(addr), "method": "2nd Day", "action": "update"})
    assert "Freight (2nd Day) Free" in visible_text(r.text)
    b.post("/cart/add", {"sku": "TW-18240", "qty": "1", "next": "/cart"})   # a refrigerator ships by LTL
    t = _cart_text(b)
    assert "FREE2DAY does not apply right now" in t and "ship by LTL freight" in t


def test_partial_shipping_choice(fresh):
    site = fresh
    b = site.browser()
    b.post("/cart/add", {"sku": "TW-11013", "qty": "2", "next": "/cart"})
    b.post("/cart/add", {"sku": "TW-11425", "qty": "1", "next": "/cart"})     # a chair mat with no stock yet
    r = b.get("/checkout")
    t = visible_text(r.text)
    assert "4. Items not in stock" in t and "Ship items as they become available" in t and "Hold the order and ship everything together" in t
    addr = q1(site, "SELECT id FROM addresses WHERE label = 'Fernlow Workshop'")["id"]
    b.post("/checkout", {"address": str(addr), "method": "Ground", "po": "PO-SPLIT-1", "ship_complete": "1", "action": "place"})
    o = site.state("/orders/new")[0]
    assert o["ship_complete"] == 1 and [l["sku"] for l in o["lines"]] == ["TW-11013", "TW-11425"]
    assert "Ship everything together" in visible_text(b.get("/orders/" + o["order_no"]).text)


def test_every_form_survives_an_empty_post(fresh):
    """No page answers a blank or half-filled form with a server error: each POST form on the main pages, sent empty."""
    site = fresh
    b = site.browser()
    seen = set()
    for p in PAGES + NEW_PAGES + ["/product/TW-11013", "/orders/SO-108083", "/invoices/INV-89169"]:
        for f in forms(b.get(p).text):
            if f["method"] != "post" or f["action"] in seen or not f["action"].startswith("/"):
                continue
            seen.add(f["action"])
            if f["action"] in ("/signout", "/cart/clear") or f["action"].endswith(("/delete", "/remove")):
                continue
            r = b.post(f["action"], {k: "" for k in f["fields"]})
            assert r.status in (200, 400, 404), (f["action"], r.status, r.text[:300])
    assert len(seen) >= 25
    assert "Traceback" not in site.server_log()


MINE = ["src/sites/README.md", "src/sites/sitekit", "src/sites/supplier", "src/sites/crm", "tests/test_sites_supplier.py", "tests/test_sites_crm.py"]


def test_house_style_in_my_files():
    """No em dash, no en dash, no double hyphen as punctuation, in files and their seeds."""
    bad = []
    paths = []
    for m in MINE + ["data/sites/supplier/seed.json", "data/sites/crm/seed.json"]:
        p = os.path.join(WORLD, m)
        if os.path.isdir(p):
            for root, _dirs, files in os.walk(p):
                paths += [os.path.join(root, f) for f in files if f.endswith((".py", ".md", ".json", ".css", ".js", ".sql", ".svg"))]
        else:
            paths.append(p)
    for f in paths:
        with open(f, encoding="utf-8") as fh:
            for k, line in enumerate(fh, 1):
                if "\u2014" in line or "\u2013" in line or re.search(r"(?<![\w-])-{2}(?![\w-])|\w-{2}\s", line):
                    bad.append("%s:%d" % (os.path.relpath(f, WORLD), k))
    assert bad == []


# section: the agent's own Chrome tools on the real pages (opt in: CUW_SITES_CHROME=1; needs a Chrome binary on the host)
CHROME = os.environ.get("CUW_SITES_CHROME") == "1"


@pytest.fixture(scope="module")
def agent():
    from sitekit.testclient import HeadlessChrome, AgentChrome, chrome_binary
    if not CHROME or not chrome_binary():
        pytest.skip("browser tests: set CUW_SITES_CHROME=1 (and CUW_SITES_CHROME_BIN if Chrome is not in the Playwright cache)")
    ch = HeadlessChrome().start()
    yield AgentChrome(ch)
    ch.stop()


def test_agent_tools_search_order_with_upload_and_promo(fresh, agent, tmp_path):
    """The flow a scenario would ask for, done only with chrome_open_url, chrome_click, chrome_fill_form and chrome_download."""
    site = fresh
    base = site.base
    agent.do("open_url", url=base + "/")
    agent.do("fill_form", fields=[{"field": "Search products", "value": "task chair"}], submit="Search")
    agent.do("click", target="Arc Mesh Task Chair, Slate Blue")
    assert agent.path() == "/product/TW-11018"
    agent.do("fill_form", fields=[{"field": "Quantity", "value": "4"}], submit="Add to cart")
    ok, err = agent.try_("click", target="Compare")
    assert not ok and "match" in err            # the card buttons need near
    agent.do("open_url", url=base + "/c/task-chairs")
    agent.do("click", target="Compare", near="Arc Mesh Task Chair, Graphite")
    agent.do("download", link="Spreadsheet (.xlsx)")
    got = [f for f in os.listdir(agent.chrome.downloads) if f.endswith(".xlsx")]
    assert got == ["tarnwick-price-list-task-chairs-2026-10-19.xlsx"]
    assert tabular.read_table(got[0], open(os.path.join(agent.chrome.downloads, got[0]), "rb").read())[1][0] == "TW-11013"
    f = tmp_path / "order.csv"
    f.write_text("Item number,Quantity\nTW-11013,2\n")
    agent.do("open_url", url=base + "/quick-order")
    agent.do("fill_form", fields=[{"field": "Order file", "value": str(f)}], submit="Upload and check")
    agent.do("click", target="Add 1 item to cart")
    agent.do("fill_form", fields=[{"field": "Promotion code", "value": "chair40"}], submit="Apply")
    assert "CHAIR40 applied: $240.00 off." in agent.text()
    agent.do("click", target="Proceed to checkout")
    agent.do("fill_form", fields=[{"field": "Ship to address", "value": "Job site: Quenby Robotics"}, {"field": "PO number", "value": "PO-AGENT-1"}],
             submit="Place order")
    assert agent.path().startswith("/orders/SO-108100")
    o = site.state("/orders/new")[0]
    assert o["promo_code"] == "CHAIR40" and o["discount_cents"] == 24000 and o["ship_label"] == "Job site: Quenby Robotics"
    assert sorted((l["sku"], l["qty"]) for l in o["lines"]) == [("TW-11013", 2), ("TW-11018", 4)]
    hist = [h["path"] for h in site.state("/history")]
    assert "/compare/add" in hist and any(p.startswith("/c/task-chairs?") and "export=xlsx" in p for p in hist)


def test_seed_never_records_the_future():
    """Nothing the seed says already happened (placed, paid, answered, uploaded, completed, logged...) is later than the
 site's "now"; only plans (due dates, close dates, booked meetings, delivery estimates) may lie ahead."""
    import json as _json
    import re as _re
    past = _re.compile(r"^(created|placed|issued|paid|answered|asked|uploaded|shipped|delivered|changed|completed|sent|responded"
                       r"|read|closed|logged|updated|approved|cancelled|converted|submitted|added|posted|date)(_at)?$")
    with open(os.path.join(WORLD, "data", "sites", "supplier", "seed.json"), encoding="utf-8") as f:
        seed = _json.load(f)
    now = seed["meta"]["clock_anchor"]
    bad = []
    for t, rows in seed["tables"].items():
        for r in rows:
            for k, v in r.items():
                if past.match(k) and isinstance(v, str) and _re.match(r"^20\d\d-\d\d-\d\d", v) and v[:len(now)] > now[:len(v)]:
                    bad.append((t, k, v))
            if t == "activities" and r["at"] > now and (r["outcome"] or r["type"] not in ("Meeting", "Site visit", "Call")):
                bad.append((t, r["id"], r["type"], r["at"]))          # only booked meetings, visits and calls lie ahead
            if t == "orders" and r.get("est_delivery") and r["status"] in ("Processing", "Shipped", "Partially shipped") \
                    and r["est_delivery"] < now[:10]:
                bad.append((t, r["order_no"], "estimate passed", r["est_delivery"]))
    assert bad == []


# section: the site's own emails, through local mail server (its SMTP code, run in this process)
@pytest.fixture
def post_office(tmp_path):
    import threading
    sys.path.insert(0, os.path.join(WORLD, "src", "vm", "mail"))
    import mailserver
    from sitekit.testclient import free_port
    cfg = mailserver.load_config(overrides={"smtp_port": free_port(), "mail_root": str(tmp_path / "mail"),
                                            "local_addresses": ["purchasing@fernlow.test"]})
    os.makedirs(cfg["mail_root"])
    srv = mailserver.SMTPServer(cfg, mailserver.Log(str(tmp_path / "mail" / "server.log")))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield cfg, mailserver
    srv.shutdown()
    srv.server_close()


def test_order_emails_reach_the_local_mailbox(post_office, tmp_path):
    """With meta.mail set (a scenario overlay), placing an order sends the confirmation with its PDF to the buyer's inbox
 and the "Send confirmation to" address, an order over the limit asks the approvers, and /__state/mail lists both."""
    import email as _email
    import json as _json
    cfg, mailserver = post_office
    seed = tmp_path / "seed"
    seed.mkdir()
    os.symlink(os.path.join(WORLD, "data", "sites", "supplier", "seed.json"), str(seed / "seed.json"))
    (seed / "overlay.json").write_text(_json.dumps({"meta": {"mail": {"smtp": "127.0.0.1:%d" % cfg["smtp_port"]}}}))
    s = SiteProcess("supplier", seed_dir=str(seed)).start()
    try:
        b = s.browser()
        b.post("/cart/add", {"sku": "TW-11013", "qty": "2", "next": "/cart"})
        addr = q1(s, "SELECT id FROM addresses WHERE label = 'Fernlow Workshop'")["id"]
        r = b.post("/checkout", {"address": str(addr), "method": "Ground", "po": "PO-MAIL-1", "job": "", "requested": "",
                                 "email_to": "bookkeeping@fernlow.test", "notes": "", "action": "place"})
        assert "A confirmation was sent to bookkeeping@fernlow.test" in r.text
        sent = s.state("/mail")
        assert [(m["sent"], m["subject"], m["attachments"]) for m in sent] == [
            (True, "Order confirmation SO-108100 (PO PO-MAIL-1)", "Tarnwick-order-SO-108100.pdf")]
        assert sent[0]["to"] == "purchasing@fernlow.test, bookkeeping@fernlow.test"
        spool = mailserver.read_spool(cfg["mail_root"])
        assert len(spool) == 1 and spool[0]["delivered_locally"] == ["purchasing@fernlow.test"]
        inbox = os.path.join(cfg["mail_root"], "Maildir", "new")
        msgs = [_email.message_from_bytes(open(os.path.join(inbox, f), "rb").read()) for f in os.listdir(inbox)]
        assert len(msgs) == 1
        m = msgs[0]
        assert m["From"] == "Tarnwick Supply <orders@tarnwicksupply.com>" and "19 Oct 2026" in m["Date"]
        parts = {p.get_filename(): p for p in m.walk() if p.get_filename()}
        assert parts["Tarnwick-order-SO-108100.pdf"].get_payload(decode=True).startswith(b"%PDF")
        body = [p for p in m.walk() if p.get_content_type() == "text/plain"][0].get_payload(decode=True).decode("utf-8")
        assert "TW-11013" in body and "Estimated delivery: Oct 22, 2026" in body
        # a buyer's order over the approval limit: the buyer is told, the approvers are asked
        b.get("/signout")
        b.post("/signin", {"email": "jules.navarro@fernlow.test", "password": "fernlow2026"})
        b.post("/cart/add", {"sku": "TW-11013", "qty": "30", "next": "/cart"})
        b.post("/checkout", {"address": str(addr), "method": "LTL Freight", "po": "PO-MAIL-2", "job": "", "requested": "",
                             "email_to": "", "notes": "", "action": "place"})
        subjects = [m["subject"] for m in s.state("/mail")]
        assert subjects[1:] == ["Order SO-108117 (PO PO-MAIL-2) is waiting for approval",
                                "Approval needed: order SO-108117 (PO PO-MAIL-2), " + subjects[2].rsplit(", ", 1)[1]]
        approvers = s.state("/mail")[2]["to"]
        assert "renata.hale@fernlow.test" in approvers and "purchasing@fernlow.test" in approvers
        assert len(os.listdir(inbox)) == 2                  # purchasing@ is local: the approval request lands too
    finally:
        s.stop()


def test_no_mail_without_the_setting(fresh):
    """The shared seed has no meta.mail: nothing is sent and nothing fails."""
    b = fresh.browser()
    b.post("/cart/add", {"sku": "TW-11013", "qty": "1", "next": "/cart"})
    addr = q1(fresh, "SELECT id FROM addresses WHERE label = 'Fernlow Workshop'")["id"]
    b.post("/checkout", {"address": str(addr), "method": "Ground", "po": "PO-NOMAIL", "job": "", "requested": "",
                         "email_to": "", "notes": "", "action": "place"})
    assert fresh.state("/orders/new") and fresh.state("/mail") == []
