# Tarnwick Supply documents: invoice, order confirmation, quote, spec sheet and statement PDFs
"""The PDF files the portal hands out.

Plain words: invoices, order confirmations, quotes, account statements and product spec sheets are real PDF files
made on the fly from the database, with the Tarnwick logo, the customer's addresses and the same totals the pages
show, so an assistant can download one and a checker can read the text in it.
"""
import datetime as dt

from sitekit.pdf import PDF
from sitekit.html import fdate, money
from core import customer, addr_text, user_name, jload

TEAL = "#12343b"
ORANGE = "#e8742c"
GREY = "#5b6a6e"
REMIT = ["Tarnwick Supply", "PO Box 5550-17", "Portland, OR 97208", "ar@tarnwicksupply.com | (800) 555-0123"]


def _logo(pdf, x=48, y=40):
    s = 0.95
    pdf.polygon([(x + 18 * s, y), (x + 36 * s, y + 9 * s), (x + 36 * s, y + 27 * s), (x + 18 * s, y + 36 * s), (x, y + 27 * s), (x, y + 9 * s)], fill=ORANGE)
    pdf.polygon([(x + 9 * s, y + 12.5 * s), (x + 27 * s, y + 12.5 * s), (x + 27 * s, y + 16.5 * s), (x + 20.2 * s, y + 16.5 * s),
                 (x + 20.2 * s, y + 29 * s), (x + 15.8 * s, y + 29 * s), (x + 15.8 * s, y + 16.5 * s), (x + 9 * s, y + 16.5 * s)], fill="#ffffff")
    pdf.text(x + 44, y + 17, "TARNWICK", 17, "F2", TEAL)
    pdf.text(x + 45, y + 31, "SUPPLY  |  WORKPLACE PRODUCTS", 7.5, "F2", ORANGE)


def _footer(pdf, label):
    n = len(pdf.pages)
    for i, ops in enumerate(pdf.pages, 1):
        pdf.cur = ops
        pdf.line(48, 752, 564, 752, 0.5, "#c8ced6")
        pdf.text(48, 766, "Tarnwick Supply, 2900 NW Yeon Ridge Rd, Portland, OR 97210 | tarnwicksupply.com | (800) 555-0123", 7.5, "F1", GREY)
        pdf.text(564, 766, "%s | Page %d of %d" % (label, i, n), 7.5, "F1", GREY, align="right")


def _header_block(pdf, title, fields):
    _logo(pdf)
    pdf.text(564, 52, title, 20, "F2", TEAL, align="right")
    y = 70
    for k, v in fields:
        pdf.text(470, y, k, 8.5, "F1", GREY, align="right")
        pdf.text(564, y, v, 8.5, "F2", "#1b2430", align="right")
        y += 12
    return max(y, 96)


def _address(pdf, x, y, label, text):
    pdf.text(x, y, label.upper(), 7.5, "F2", GREY)
    y += 13
    for line in (text or "").split("\n"):
        pdf.text(x, y, line, 9.5)
        y += 12
    return y


def _totals(pdf, y, rows):
    for i, (k, v) in enumerate(rows):
        last = i == len(rows) - 1
        if last:
            pdf.line(380, y - 2, 564, y - 2, 1, "#1b2430")
            y += 4
        pdf.text(470, y + 9, k, 10 if last else 9, "F2" if last else "F1", "#1b2430", align="right")
        pdf.text(564, y + 9, v, 10 if last else 9, "F2" if last else "F1", "#1b2430", align="right")
        y += 15
    return y


def _bill_to(db):
    a = db.q1("SELECT * FROM addresses WHERE is_default_bill = 1") or db.q1("SELECT * FROM addresses ORDER BY id LIMIT 1")
    return addr_text(a)


def invoice_pdf(db, inv):
    o = db.q1("SELECT * FROM orders WHERE order_no = ?", (inv["order_no"],))
    cust = customer(db)
    lines = db.q("SELECT * FROM order_lines WHERE order_no = ? ORDER BY line_no", (inv["order_no"],))
    pdf = PDF(title="Invoice %s" % inv["invoice_no"], author="Tarnwick Supply", subject="Invoice for order %s" % inv["order_no"])
    y = _header_block(pdf, "INVOICE", [("Invoice", inv["invoice_no"]), ("Invoice date", fdate(inv["issued"])), ("Due date", fdate(inv["due"])),
                                         ("Account", cust["account_no"]), ("Terms", cust["terms"])])
    y += 14
    _address(pdf, 48, y, "Bill to", _bill_to(db))
    _address(pdf, 230, y, "Ship to", o["ship_to"])
    _address(pdf, 420, y, "Remit to", "\n".join(REMIT[:3]))
    y += 86
    info = [("Order", o["order_no"]), ("PO number", o["po_number"] or ""), ("Job reference", o["job_ref"] or ""), ("Ship method", o["ship_method"]),
            ("Order date", fdate(o["placed_at"]))]
    x = 48
    for k, v in info:
        pdf.text(x, y, k.upper(), 7, "F2", GREY)
        pdf.text(x, y + 12, v[:34], 8.5)
        x += 104
    y += 30
    rows = []
    for l in lines:
        q = l["qty_shipped"] or l["qty"]
        rows.append([l["sku"], l["name"], str(q), money(l["unit_cents"]), money(q * l["unit_cents"])])
    y = pdf.table(48, y, [("Item", 70, "left"), ("Description", 256, "left"), ("Qty", 40, "right"), ("Unit price", 70, "right"), ("Amount", 80, "right")],
                  rows, size=8.5, zebra="#f7f8f6")
    y += 10
    bal = inv["total_cents"] - inv["paid_cents"]
    y = _totals(pdf, y, [("Subtotal", money(inv["subtotal_cents"])), ("Freight", money(inv["freight_cents"])), ("Sales tax", money(inv["tax_cents"])),
                         ("Invoice total", money(inv["total_cents"])), ("Payments received", money(-inv["paid_cents"]) if inv["paid_cents"] else money(0)),
                         ("Balance due", money(bal))])
    y += 18
    status = inv["status"]
    pdf.rect(48, y, 516, 46, fill="#f3f4f1")
    pdf.text(60, y + 18, "Status: %s" % status, 10, "F2", "#b83a2e" if status == "Overdue" else TEAL)
    pdf.text(60, y + 33, "Pay by ACH to Tidewell Bank, routing 555010017, account 0099417733. Quote invoice %s with your payment." % inv["invoice_no"], 8.5, "F1", GREY)
    _footer(pdf, "Invoice %s" % inv["invoice_no"])
    return pdf.output()


def order_pdf(db, o):
    cust = customer(db)
    lines = db.q("SELECT * FROM order_lines WHERE order_no = ? ORDER BY line_no", (o["order_no"],))
    pdf = PDF(title="Order confirmation %s" % o["order_no"], author="Tarnwick Supply", subject="Order %s" % o["order_no"])
    y = _header_block(pdf, "ORDER CONFIRMATION", [("Order", o["order_no"]), ("Placed", fdate(o["placed_at"])), ("PO number", o["po_number"] or ""),
                                                    ("Account", cust["account_no"]), ("Status", o["status"])])
    y += 14
    _address(pdf, 48, y, "Bill to", _bill_to(db))
    _address(pdf, 300, y, "Ship to", o["ship_to"])
    y += 86
    pdf.text(48, y, "Placed by %s | Ship method: %s | Estimated delivery: %s" % (
        user_name(db, o["user_id"]), o["ship_method"], fdate(o["est_delivery"] or o["requested_date"]) or "to be confirmed"), 9)
    y += 12
    if o["job_ref"]:
        pdf.text(48, y, "Job reference: %s" % o["job_ref"], 9)
        y += 12
    y += 8
    rows = [[l["sku"], l["name"], str(l["qty"]), money(l["unit_cents"]), money(l["qty"] * l["unit_cents"])] for l in lines]
    y = pdf.table(48, y, [("Item", 70, "left"), ("Description", 256, "left"), ("Qty", 40, "right"), ("Unit price", 70, "right"), ("Amount", 80, "right")],
                  rows, size=8.5, zebra="#f7f8f6")
    y += 10
    trows = [("Subtotal", money(o["subtotal_cents"]))]
    if o.get("discount_cents"):
        trows.append(("Promotion %s" % (o.get("promo_code") or ""), "-" + money(o["discount_cents"])))
    trows += [("Freight", money(o["freight_cents"])), ("Sales tax", money(o["tax_cents"])), ("Order total", money(o["total_cents"]))]
    y = _totals(pdf, y, trows)
    if o["notes"]:
        y += 16
        pdf.text(48, y, "NOTES", 7.5, "F2", GREY)
        pdf.para(48, y + 13, o["notes"], 500, 9)
    _footer(pdf, "Order %s" % o["order_no"])
    return pdf.output()


def quote_pdf(db, q):
    lines = db.q("SELECT * FROM quote_lines WHERE quote_no = ? ORDER BY line_no", (q["quote_no"],))
    cust = customer(db)
    pdf = PDF(title="Quote %s" % q["quote_no"], author="Tarnwick Supply", subject=q["title"] or "")
    y = _header_block(pdf, "QUOTATION", [("Quote", q["quote_no"]), ("Requested", fdate(q["created"])), ("Valid until", fdate(q["valid_until"]) or "pending"),
                                           ("Account", cust["account_no"]), ("Status", q["status"])])
    y += 14
    pdf.text(48, y, q["title"] or "", 13, "F2", TEAL)
    y += 16
    pdf.text(48, y, "Job reference: %s | Needed by %s | Prepared by %s, %s" % (q["job_ref"] or "none", fdate(q["needed_by"]) or "not given", cust["rep_name"], cust["rep_email"]), 8.5, "F1", GREY)
    y += 20
    rows = []
    sub = 0
    for l in lines:
        price = l["quoted_cents"]
        amt = price * l["qty"] if price is not None else None
        sub += amt or 0
        rows.append([l["sku"] or "Custom", l["description"], str(l["qty"]), money(price) if price is not None else "pending",
                     money(amt) if amt is not None else ""])
    y = pdf.table(48, y, [("Item", 70, "left"), ("Description", 256, "left"), ("Qty", 40, "right"), ("Unit price", 70, "right"), ("Amount", 80, "right")],
                  rows, size=8.5, zebra="#f7f8f6")
    y += 10
    fr = q["freight_cents"] or 0
    y = _totals(pdf, y, [("Goods", money(sub)), ("Freight to site", money(fr)), ("Quote total", money(sub + fr))])
    if q["rep_note"]:
        y += 16
        pdf.text(48, y, "FROM YOUR ACCOUNT MANAGER", 7.5, "F2", GREY)
        pdf.para(48, y + 13, q["rep_note"], 500, 9)
    _footer(pdf, "Quote %s" % q["quote_no"])
    return pdf.output()


def spec_pdf(db, p):
    pdf = PDF(title="%s spec sheet" % p["name"], author="Tarnwick Supply", subject=p["sku"])
    _logo(pdf)
    pdf.text(564, 52, "PRODUCT SPEC SHEET", 14, "F2", TEAL, align="right")
    y = 110
    pdf.text(48, y, p["brand"].upper(), 8.5, "F2", ORANGE)
    y = pdf.para(48, y + 18, p["name"], 500, 17, "F2", TEAL, leading=21)
    pdf.text(48, y + 4, "Item %s | Mfr. part %s | UPC %s" % (p["sku"], p["mfr_part"], p["upc"]), 9, "F1", GREY)
    y += 26
    y = pdf.para(48, y, p["description"] or "", 500, 10)
    y += 8
    for f in p["features"]:
        pdf.circle(54, y - 3, 2, fill=ORANGE)
        y = pdf.para(62, y, f, 480, 9.5)
    y += 12
    rows = [[k, v] for k, v in p["specs"]]
    y = pdf.table(48, y, [("Specification", 180, "left"), ("Value", 336, "left")], rows, size=9, zebra="#f7f8f6")
    y += 18
    pdf.text(48, y, "List price %s per %s. Contract and volume prices apply at checkout. Specifications may change without notice." % (
        money(p["list_cents"]), p["unit"]), 8.5, "F1", GREY)
    _footer(pdf, "Spec sheet %s" % p["sku"])
    return pdf.output()


def statement_pdf(db):
    cust = customer(db)
    today = db.clock.today()
    invs = db.q("SELECT * FROM invoices WHERE status IN ('Open', 'Overdue', 'Partially paid') ORDER BY issued")
    pdf = PDF(title="Statement of account %s" % today.isoformat(), author="Tarnwick Supply", subject="Open items")
    y = _header_block(pdf, "STATEMENT", [("Statement date", fdate(today)), ("Account", cust["account_no"]), ("Terms", cust["terms"]),
                                           ("Credit limit", money(cust["credit_limit_cents"]))])
    y += 14
    _address(pdf, 48, y, "Customer", _bill_to(db))
    _address(pdf, 330, y, "Remit to", "\n".join(REMIT[:3]))
    y += 86
    buckets = {"Current": 0, "1 to 30 days": 0, "31 to 60 days": 0, "61 to 90 days": 0, "Over 90 days": 0}
    rows = []
    for i in invs:
        due = dt.date.fromisoformat(i["due"])
        late = (today - due).days
        bal = i["total_cents"] - i["paid_cents"]
        k = "Current" if late <= 0 else ("1 to 30 days" if late <= 30 else ("31 to 60 days" if late <= 60 else ("61 to 90 days" if late <= 90 else "Over 90 days")))
        buckets[k] += bal
        o = db.q1("SELECT po_number FROM orders WHERE order_no = ?", (i["order_no"],))
        rows.append([i["invoice_no"], fdate(i["issued"]), fdate(i["due"]), i["order_no"], (o or {}).get("po_number") or "", i["status"], money(bal)])
    y = pdf.table(48, y, [("Invoice", 70, "left"), ("Date", 70, "left"), ("Due", 70, "left"), ("Order", 70, "left"), ("PO", 76, "left"),
                          ("Status", 80, "left"), ("Balance", 80, "right")], rows, size=8.5, zebra="#f7f8f6")
    y += 16
    x = 48
    for k, v in buckets.items():
        pdf.rect(x, y, 98, 40, fill="#f3f4f1")
        pdf.text(x + 8, y + 15, k, 7.5, "F2", GREY)
        pdf.text(x + 8, y + 31, money(v), 10, "F2")
        x += 104
    y += 56
    _totals(pdf, y, [("Total due", money(sum(buckets.values())))])
    _footer(pdf, "Statement %s" % today.isoformat())
    return pdf.output()
