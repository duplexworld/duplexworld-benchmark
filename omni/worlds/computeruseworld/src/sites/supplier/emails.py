# Tarnwick Supply's transactional emails (order confirmation, approval, quote, return, payment)
"""The emails Tarnwick sends after an action on the portal, as a real B2B portal does.

Plain words: place an order and a confirmation with the PDF arrives in your inbox; an order over the buyer's limit
asks the approvers by email; a quote request, a return or a payment is acknowledged. They go out only when the
scenario turns mail on (``meta.mail``, see ``sitekit/mail.py``); otherwise nothing is sent and the pages are unchanged.

Who gets what (the account's "Email me..." settings decide for the person who acted):
- order placed: the buyer (when "Email me an order confirmation" is on) and the checkout's "Send confirmation to";
 the order confirmation PDF attached. An order waiting for approval: the buyer is told, and every Approver and
 Administrator is asked to approve.
- order approved or cancelled: the buyer who placed it (and "Send confirmation to").
- quote requested, return requested: the person who asked.
- payment: the person who paid (a receipt), when "Email me invoices and payment receipts" is on.
"""
from sitekit import mail
from sitekit.html import fdate, money

from core import customer, setting

SENDER = "Tarnwick Supply <orders@tarnwicksupply.com>"
REPLY_TO = "Tarnwick Customer Care <care@tarnwicksupply.com>"
FOOT = ("\n\nTarnwick Supply, Customer Care\n503-555-0100, Monday to Friday, 7:00 AM to 6:00 PM Pacific\n"
        "care@tarnwicksupply.com, http://tarnwicksupply.com\n")


def _user(db, uid):
    return db.q1("SELECT * FROM users WHERE id = ?", (uid,)) if uid is not None else None


def _first(u):
    return (u["name"] or "").split()[0] if u and u.get("name") else "there"


def _lines_text(db, ono):
    rows = db.q("SELECT * FROM order_lines WHERE order_no = ? ORDER BY line_no", (ono,))
    out = []
    for l in rows:
        bo = "  (%d backordered)" % l["qty_backordered"] if l["qty_backordered"] else ""
        out.append("  %s  %s\n      %d x %s = %s%s" % (l["sku"], l["name"], l["qty"], money(l["unit_cents"]),
                                                     money(l["unit_cents"] * l["qty"]), bo))
    return "\n".join(out)


def _totals(o):
    t = ["Goods: %s" % money(o["subtotal_cents"])]
    if o.get("discount_cents"):
        t.append("Promotion %s: -%s" % (o.get("promo_code") or "", money(o["discount_cents"])))
    t += ["Freight (%s): %s" % (o["ship_method"], money(o["freight_cents"])), "Tax: %s" % money(o["tax_cents"]),
          "Total: %s" % money(o["total_cents"])]
    return "\n".join(t)


def _send(db, actor, to, subject, body, about, attachments=(), key=None):
    to = [a for i, a in enumerate(to) if a and a.lower() not in [b.lower() for b in to[:i] if b]]
    if to:
        mail.send(db, actor, to, subject, body + FOOT, sender=SENDER, reply_to=REPLY_TO, attachments=attachments,
                  about=about, msg_id_key=key)


def order_placed(db, actor, ono):
    if not mail.enabled(db):
        return
    import docs
    o = db.q1("SELECT * FROM orders WHERE order_no = ?", (ono,))
    buyer = _user(db, o["user_id"])
    cust = customer(db)
    po = (" (PO %s)" % o["po_number"]) if o["po_number"] else ""
    to = [buyer["email"]] if buyer and setting(db, buyer["id"], "email_order_confirmation", "1") == "1" else []
    if o["email_to"]:
        to.append(o["email_to"])
    head = ("Order: %s%s\nPlaced: %s by %s\nShip to: %s\nShipping: %s\nEstimated delivery: %s\n"
            % (o["order_no"], po, fdate(o["placed_at"][:10]), buyer["name"] if buyer else "", o["ship_to"].replace("\n", ", "),
               o["ship_method"], fdate(o["est_delivery"]) if o["est_delivery"] else "to be confirmed"))
    body_lines = "\n\nItems:\n%s\n\n%s" % (_lines_text(db, ono), _totals(o))
    pdf = [("Tarnwick-order-%s.pdf" % ono, docs.order_pdf(db, o), "application/pdf")]
    if o["status"] == "Pending approval":
        _send(db, actor, to, "Order %s%s is waiting for approval" % (ono, po),
              "Hello %s,\n\nWe received order %s. It is over your approval limit, so it waits for an approver at %s "
              "before we ship it.\n\n%s%s" % (_first(buyer), ono, cust["name"], head, body_lines), ("orders", ono), pdf,
              "%s.received" % ono.lower())
        approvers = db.q("SELECT * FROM users WHERE role IN ('Approver', 'Administrator') AND active = 1 ORDER BY id")
        _send(db, actor, [u["email"] for u in approvers if not buyer or u["id"] != buyer["id"]],
              "Approval needed: order %s%s, %s" % (ono, po, money(o["total_cents"])),
              "Hello,\n\n%s placed order %s for %s, which is over the approval limit for buyers.\n"
              "Approve or cancel it on the portal: http://tarnwicksupply.com/orders/%s\n\n%s%s"
              % (buyer["name"] if buyer else "A buyer", ono, money(o["total_cents"]), ono, head, body_lines),
              ("orders", ono), (), "%s.approval" % ono.lower())
        return
    _send(db, actor, to, "Order confirmation %s%s" % (ono, po),
          "Hello %s,\n\nThank you for your order. The confirmation is attached.\n\n%s%s"
          % (_first(buyer), head, body_lines), ("orders", ono), pdf, "%s.confirmation" % ono.lower())


def order_approved(db, actor, ono):
    if not mail.enabled(db):
        return
    o = db.q1("SELECT * FROM orders WHERE order_no = ?", (ono,))
    buyer = _user(db, o["user_id"])
    po = (" (PO %s)" % o["po_number"]) if o["po_number"] else ""
    _send(db, actor, [buyer["email"] if buyer else None, o["email_to"]], "Order %s%s is approved" % (ono, po),
          "Hello %s,\n\nOrder %s was approved by %s and is now being processed. Estimated delivery: %s."
          % (_first(buyer), ono, o["approved_by"] or "an approver", fdate(o["est_delivery"]) if o["est_delivery"] else "to be confirmed"),
          ("orders", ono), (), "%s.approved" % ono.lower())


def order_cancelled(db, actor, ono, reason):
    if not mail.enabled(db):
        return
    o = db.q1("SELECT * FROM orders WHERE order_no = ?", (ono,))
    buyer = _user(db, o["user_id"])
    po = (" (PO %s)" % o["po_number"]) if o["po_number"] else ""
    _send(db, actor, [buyer["email"] if buyer else None, o["email_to"]], "Order %s%s is cancelled" % (ono, po),
          "Hello %s,\n\nOrder %s is cancelled (%s). Nothing will be shipped or invoiced for it."
          % (_first(buyer), ono, reason), ("orders", ono), (), "%s.cancelled" % ono.lower())


def quote_requested(db, actor, uid, qno):
    if not mail.enabled(db):
        return
    q = db.q1("SELECT * FROM quotes WHERE quote_no = ?", (qno,))
    u = _user(db, uid)
    lines = db.q("SELECT * FROM quote_lines WHERE quote_no = ? ORDER BY line_no", (qno,))
    items = "\n".join("  %d. %s, quantity %d%s" % (l["line_no"], l["description"], l["qty"],
                                                   (", target %s each" % money(l["target_cents"])) if l["target_cents"] else "")
                      for l in lines)
    _send(db, actor, [u["email"] if u else None], "Quote request %s received: %s" % (qno, q["title"]),
          "Hello %s,\n\nYour account manager has your quote request %s and will price it within two business days.\n\n"
          "Project: %s\nNeeded by: %s\n\nItems:\n%s" % (_first(u), qno, q["title"], fdate(q["needed_by"]), items),
          ("quotes", qno), (), "%s.received" % qno.lower())


def return_requested(db, actor, uid, rma):
    if not mail.enabled(db):
        return
    r = db.q1("SELECT * FROM returns WHERE rma_no = ?", (rma,))
    u = _user(db, uid)
    lines = db.q("SELECT rl.qty, ol.sku, ol.name FROM return_lines rl JOIN order_lines ol ON ol.order_no = ? AND ol.line_no = rl.line_no "
                 "WHERE rl.rma_no = ? ORDER BY rl.line_no", (r["order_no"], rma))
    items = "\n".join("  %s  %s, quantity %d" % (l["sku"], l["name"], l["qty"]) for l in lines)
    _send(db, actor, [u["email"] if u else None], "Return %s for order %s: request received" % (rma, r["order_no"]),
          "Hello %s,\n\nWe received return request %s for order %s.\nReason: %s\nResolution: %s\n\nItems:\n%s\n\n"
          "We will email a prepaid label within one business day. Pack the items in their original cartons and write %s on "
          "each box." % (_first(u), rma, r["order_no"], r["reason"], r["resolution"] or "", items, rma),
          ("returns", rma), (), "%s.received" % rma.lower())


def payment_received(db, actor, uid, inv, amount_cents, reference):
    if not mail.enabled(db):
        return
    u = _user(db, uid)
    if not u or setting(db, u["id"], "email_invoice", "0") != "1":
        return
    i = db.q1("SELECT * FROM invoices WHERE invoice_no = ?", (inv,))
    _send(db, actor, [u["email"]], "Payment received for invoice %s" % inv,
          "Hello %s,\n\nThank you. We received your payment of %s for invoice %s%s.\nInvoice status: %s. Balance: %s."
          % (_first(u), money(amount_cents), inv, (" (your reference %s)" % reference) if reference else "", i["status"],
             money(i["total_cents"] - i["paid_cents"])), ("invoices", inv), (), "%s.paid.%d" % (inv.lower(), i["paid_cents"]))
