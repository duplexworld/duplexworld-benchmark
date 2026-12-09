# Tarnwick Supply order from a file: upload a CSV or.xlsx list, check every line, add the good ones to the cart
"""Ordering from a spreadsheet.

Plain words: buyers often keep their order list in a spreadsheet. On the Quick order page they can upload it as a
.csv or .xlsx file with an item number column and a quantity column; Tarnwick reads it, checks every line (unknown
item numbers, discontinued items with their replacement, quantities that are not whole numbers, items out of stock)
and shows the result before anything goes into the cart. Manufacturer part numbers work too.
"""
import hashlib
import json

from sitekit.app import redirect, not_found, download
from sitekit.html import esc, money, plural, csv_bytes, fdate
from sitekit import tabular
from core import app, page, today, now_iso, cart_add, can_order, on_hand, next_arrival, your_price, badge

SKU_HEADERS = ["item number", "item no", "item #", "item", "sku", "tarnwick item", "product code", "part number", "mfr part",
               "mfr. part", "manufacturer part", "catalog number"]
QTY_HEADERS = ["quantity", "qty", "order qty", "order quantity", "qty ordered", "count", "units"]
MAX_BYTES = 2 * 1024 * 1024


def check_rows(db, rows):
    """Each data row of the file as {line, raw_sku, raw_qty, sku, name, qty, ok, message}."""
    cols, start = tabular.find_header(rows, {"sku": SKU_HEADERS, "qty": QTY_HEADERS})
    sc = cols.get("sku", 0)
    qc = cols.get("qty", 1)
    out = []
    for n, r in enumerate(rows[start:], start + 1):
        raw_sku = r[sc].strip() if sc < len(r) else ""
        raw_qty = r[qc].strip() if qc < len(r) else ""
        item = {"line": n, "raw_sku": raw_sku, "raw_qty": raw_qty, "sku": None, "name": None, "qty": None, "ok": False, "message": ""}
        if not raw_sku and not raw_qty:
            continue
        key = raw_sku.upper().replace(" ", "")
        p = db.q1("SELECT sku, name, status, replacement_sku FROM products WHERE UPPER(sku) = ? OR UPPER(REPLACE(mfr_part, ' ', '')) = ? OR upc = ?",
                  (key, key, raw_sku))
        try:
            q = float(raw_qty.replace(",", "")) if raw_qty else 1.0
        except ValueError:
            q = None
        if not raw_sku:
            item["message"] = "No item number on this line."
        elif not p:
            item["message"] = "We could not find item %s." % raw_sku
        elif p["status"] == "Discontinued":
            item.update(sku=p["sku"], name=p["name"])
            item["message"] = "Discontinued%s." % ((", replaced by %s" % p["replacement_sku"]) if p["replacement_sku"] else "")
        elif q is None or q != int(q) or q < 1 or q > 99999:
            item.update(sku=p["sku"], name=p["name"])
            item["message"] = "The quantity %s is not a whole number of 1 or more." % (raw_qty or "(empty)")
        else:
            item.update(sku=p["sku"], name=p["name"], qty=int(q), ok=True)
            n_have = on_hand(db, p["sku"])
            if n_have < int(q):
                na = next_arrival(db, p["sku"])
                item["message"] = "Only %d in stock; the rest ships when more arrive%s." % (n_have, (" on " + fdate(na["next_date"])) if na else "")
            else:
                item["message"] = "Ready"
        out.append(item)
    return out


@app.get("/quick-order/template.csv")
def upload_template(req):
    req.db.log(req.account["email"], "quickorder.template_downloaded", None, None)
    return download(csv_bytes(["Item number", "Quantity", "Note"], [["TW-11013", 4, "Example: delete this line"], ["TW-26017", 10, ""]]),
                    "text/csv; charset=utf-8", "tarnwick-order-template.csv")


@app.post("/quick-order/upload")
def upload_post(req):
    db = req.db
    if not can_order(req):
        req.flash("error", "Your login cannot place orders.")
        return redirect("/quick-order")
    f = req.files.get("order_file")
    if not f or not f.get("filename"):
        req.flash("error", "Choose a file to upload (.csv or .xlsx).")
        return redirect("/quick-order#upload")
    data = f["data"]
    if len(data) > MAX_BYTES:
        req.flash("error", "The file is larger than 2 MB. Upload a smaller list.")
        return redirect("/quick-order#upload")
    try:
        rows = tabular.read_table(f["filename"], data)
    except tabular.TableError as e:
        db.log(req.account["email"], "quickorder.upload_failed", None, None, {"filename": f["filename"], "error": str(e)})
        req.flash("error", "%s: %s" % (f["filename"], e))
        return redirect("/quick-order#upload")
    checked = check_rows(db, rows)
    if not checked:
        req.flash("error", "%s has no item lines." % f["filename"])
        return redirect("/quick-order#upload")
    sha = hashlib.sha256(data).hexdigest()
    uid = db.insert("uploads", {"user_id": req.account["id"], "filename": f["filename"], "sha256": sha, "size": len(data),
                                "uploaded": now_iso(db), "rows": json.dumps(checked), "status": "Checked"})
    good = sum(1 for x in checked if x["ok"])
    db.log(req.account["email"], "quickorder.uploaded", "uploads", uid, {"filename": f["filename"], "sha256": sha, "size": len(data),
                                                                          "lines": len(checked), "ready": good})
    return redirect("/quick-order/upload/%d" % uid)


def _upload(req, uid):
    u = req.db.q1("SELECT * FROM uploads WHERE id = ? AND user_id = ?", (uid, req.account["id"]))
    if not u:
        raise not_found()
    u["rows"] = json.loads(u["rows"])
    return u


@app.get("/quick-order/upload/<int:uid>")
def upload_review(req, uid):
    db = req.db
    u = _upload(req, uid)
    good = [x for x in u["rows"] if x["ok"]]
    bad = [x for x in u["rows"] if not x["ok"]]
    trs = []
    for x in u["rows"]:
        status = badge("Ready") if x["ok"] and x["message"] == "Ready" else (badge("Backordered") if x["ok"] else badge("Needs attention"))
        price = money(your_price(db, x["sku"])) if x["ok"] else ""
        trs.append('<tr><td class="num">%d</td><td>%s</td><td>%s</td><td class="num">%s</td><td class="num">%s</td><td>%s<div class="muted" style="font-size:12.5px">%s</div></td></tr>'
                   % (x["line"], esc(x["raw_sku"]), ('<a href="/product/%s">%s</a>' % (esc(x["sku"]), esc(x["name"]))) if x["sku"] else "",
                      esc(x["raw_qty"]), price, status, esc(x["message"] if x["message"] != "Ready" else "")))
    if u["status"] == "Added":
        act = '<div class="flash ok">These lines were added to your cart. <a href="/cart">Go to the cart</a></div>'
    elif good:
        act = ('<form class="inline-form" method="post" action="/quick-order/upload/%d/add"><button class="btn primary" type="submit">Add %s to cart</button></form> '
               '<a class="btn" href="/quick-order#upload">Upload a different file</a>' % (u["id"], plural(len(good), "item")))
    else:
        act = '<a class="btn primary" href="/quick-order#upload">Upload a corrected file</a>'
    body = ('<h1>Check your order file</h1><p class="muted">%s, uploaded %s. %s ready%s.</p>'
            '<div class="tablewrap"><table class="data"><thead><tr><th class="num">Line</th><th>Item number in the file</th><th>Product</th>'
            '<th class="num">Quantity</th><th class="num">Your price</th><th>Status</th></tr></thead><tbody>%s</tbody></table></div>'
            '<div class="actions">%s</div><p class="hint">Lines that need attention are not added. Fix them in your file and upload it again, '
            'or add them by hand on the Quick order page.</p>') % (
        esc(u["filename"]), esc(u["uploaded"][:16].replace("T", " ")), plural(len(good), "line"),
        (", %d need%s attention" % (len(bad), "s" if len(bad) == 1 else "")) if bad else "", "".join(trs), act)
    return page(req, "Check your order file", body, active="quick", crumbs=[("Quick order", "/quick-order"), ("Check your order file",)])


@app.post("/quick-order/upload/<int:uid>/add")
def upload_add(req, uid):
    db = req.db
    u = _upload(req, uid)
    if u["status"] == "Added":
        req.flash("info", "These lines are already in your cart.")
        return redirect("/cart")
    good = [x for x in u["rows"] if x["ok"]]
    for x in good:
        cart_add(db, req.account["id"], x["sku"], x["qty"], req.account["email"], note="upload %d" % u["id"])
    db.ex("UPDATE uploads SET status = 'Added' WHERE id = ?", (u["id"],))
    db.log(req.account["email"], "quickorder.added", "uploads", u["id"], {"filename": u["filename"], "items": len(good)})
    req.flash("ok", "Added %s from %s to your cart." % (plural(len(good), "item"), u["filename"]))
    return redirect("/cart")
