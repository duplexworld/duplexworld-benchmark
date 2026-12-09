# the owner live tests of the chrome tools on the four local sites (supplier, crm, intranet, travel), opt in
"""The Chrome tools on the world's own sites, run for real (opt in: CUW_B04_LIVE=1).

Plain words: the four made-up company sites run inside B04's
throwaway container exactly as executor runs them in the VM: code under /opt/cuw/sites, each site on its own
port from its seed, router on port 80 and the .test names in /etc/hosts, so Chrome opens http://supplier.test
as it will in a scenario. Each test does a piece of real work the way the agent would (order four chairs, move a deal
to Negotiation, request leave, book a round trip), through core.py as /run_python runs it in the VM, and then asks the
site's checker door (/__state, as checks do) whether the work landed. Every receipt is checked for page text:
values that appear on the pages but that the agent never typed must not be in what the agent hears back.

One line: "The Chrome tools did real work on all four local sites, and the sites' own records confirm it."

Run: CUW_B04_LIVE=1 [CUW_B04_CHROME=cft130|cft124|stable] pytest tests/test_chrome_sites_live.py
"""
import hashlib
import json
import struct
import zlib

import pytest

from test_chrome_kit import LIVE, Box, docker_ready

pytestmark = [pytest.mark.skipif(not LIVE, reason="live Chrome tests: set CUW_B04_LIVE=1"),
              pytest.mark.skipif(LIVE and not docker_ready(), reason="the B04 Chrome image is not available")]

# values the pages show that the agent never types in these tests: none may come back in a receipt
PAGE_VALUES = [
    "SO-108100", "1,579.03", "1579.03", "342.32", "Arc Mesh", "Tarnwick-invoice", "tarnwick-invoices", "Oct 23, 2026",
    "Devin Achebe", "420,400", "pipeline-2026", "Sofia",
    "LV-26-", "Tobias", "RB-26", "Northvale Dental",
    "TR-45931", "DDF435", "236.00", "208.00", "Itinerary", "Hayashi", "219.00",
]


@pytest.fixture(scope="module")
def box():
    b = Box().ensure()
    b.fresh_profile()
    b.start_chrome()
    b.sh("rm -rf /home/user/Downloads/* /home/user/Documents/cuw_sites; mkdir -p /home/user/Documents/cuw_sites")
    b.sites_up()
    yield b
    b.sites_down()
    b.stop_chrome()


def ok(reply):
    assert reply["ok"], (reply["op"], reply["error"])
    blob = json.dumps(reply["receipt"])
    for w in PAGE_VALUES:
        assert w not in blob, "the receipt leaks page text %r: %s" % (w, blob)
    return reply["receipt"]


def fail(reply, code=None):
    assert not reply["ok"], reply
    if code:
        assert reply["error"]["code"] == code, reply
    return reply["error"]


def page(box):
    """The shown tab's title and address (test side only, from the snapshot the checker gets)."""
    return box.op("chrome.snapshot")["receipt"]["active_tab"]


def png_bytes(w=4, h=3, rgb=(200, 30, 30)):
    """A small valid PNG (ends with the IEND chunk, no trailing newline)."""
    def chunk(t, data):
        return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xffffffff)
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# == supplier: catalog to order, invoices and exports
def test_supplier_add_to_cart_checkout_and_place_an_order(box):
    ok(box.op("chrome.open_url", url="supplier.test/product/TW-11013"))
    rec = ok(box.op("chrome.fill_form", fields=[{"field": "Quantity", "value": "4"}], submit="Add to cart"))
    assert rec["submitted"] is True
    cart = box.state("supplier", "/cart")
    assert [(c["sku"], c["qty"]) for c in cart] == [("TW-11013", 4)]
    ok(box.op("chrome.open_url", url="supplier.test/cart"))
    ok(box.op("chrome.click", target="Proceed to checkout"))
    assert page(box)["url"] == "http://supplier.test/checkout"
    # a drop-down by its choice, a group of round options by the group's label, text boxes, a date field
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Ship to address", "value": "Fernlow HQ"},
        {"field": "Shipping method", "value": "2nd Day Air"},
        {"field": "PO number", "value": "PO-2026150"},
        {"field": "Job reference", "value": "Northvale refit"},
        {"field": "Requested delivery date", "value": "2026-10-23"},
        {"field": "Order notes", "value": "Deliver to the loading dock."}], submit="Place order"))
    orders = box.state("supplier", "/orders/new")
    assert len(orders) == 1
    o = orders[0]
    assert (o["order_no"], o["po_number"], o["job_ref"], o["ship_method"], o["ship_label"], o["requested_date"]) == (
        "SO-108100", "PO-2026150", "Northvale refit", "2nd Day", "Fernlow HQ", "2026-10-23")
    assert [(l["sku"], l["qty"]) for l in o["lines"]] == [("TW-11013", 4)] and o["notes"] == "Deliver to the loading dock."


def test_supplier_downloads_by_near_into_folders_and_renamed(box):
    ok(box.op("chrome.open_url", url="supplier.test/invoices"))
    reply = box.op("chrome.download", link="Download PDF", near="INV-89169")
    rec = ok(reply)
    assert rec["folder"] == "/home/user/Downloads" and "path" not in rec  # the site's name stays on screen only
    assert reply["detail"]["path"] == "/home/user/Downloads/Tarnwick-invoice-INV-89169.pdf"
    assert box.read(reply["detail"]["path"]).startswith(b"%PDF")
    reply = box.op("chrome.download", link="Export CSV", folder="/home/user/Documents/cuw_sites")
    ok(reply)
    assert reply["detail"]["path"].startswith("/home/user/Documents/cuw_sites/tarnwick-invoices-")
    assert box.read(reply["detail"]["path"]).lstrip(b"\xef\xbb\xbf").startswith(b"Invoice,Date,Due")
    ok(box.op("chrome.click", target="INV-89175"))
    rec = ok(box.op("chrome.download", link="Download invoice (PDF)", file_name="overdue_89175",
                    folder="/home/user/Documents/cuw_sites"))
    assert rec["path"] == "/home/user/Documents/cuw_sites/overdue_89175.pdf"
    events = [(e["action"], e["key"]) for e in box.state("supplier", "/downloads")]
    assert events == [("invoice.downloaded", "INV-89169"), ("invoices.exported", None),
                      ("invoice.downloaded", "INV-89175")]


# == crm: search, open a deal, change its stage, log a call, export a report
def test_crm_search_open_a_deal_move_its_stage_and_log_a_call(box):
    ok(box.op("chrome.open_url", url="crm.test/deals", new_tab=True))
    ok(box.op("chrome.fill_form", fields=[{"field": "Search deals", "value": "Westmoor"}], submit="Apply"))
    ok(box.op("chrome.click", target="Westmoor Community Bank, second-floor expansion"))
    ok(box.op("chrome.click", target="Negotiation"))
    deal = box.state("crm", "/deals?name=Westmoor Community Bank, second-floor expansion")[0]
    assert (deal["seed_stage"], deal["stage"], deal["probability"]) == ("Proposal", "Negotiation", 75)
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Type", "value": "Call"}, {"field": "Subject", "value": "Pricing call with the facilities lead"},
        {"field": "Notes", "value": "Agreed to revisit the furniture allowance."},
        {"field": "Outcome", "value": "Connected"}], submit="Save activity"))
    acts = box.state("crm", "/activities/new")
    assert [(a["type"], a["subject"], a["deal"], a["outcome"]) for a in acts] == [
        ("Call", "Pricing call with the facilities lead", "Westmoor Community Bank, second-floor expansion",
         "Connected")]


def test_crm_report_csv_export(box):
    ok(box.op("chrome.open_url", url="crm.test/reports/pipeline"))
    reply = box.op("chrome.download", link="Export CSV")
    ok(reply)
    assert reply["detail"]["path"].startswith("/home/user/Downloads/pipeline-")
    assert box.file_size(reply["detail"]["path"]) > 50
    assert box.state("crm", "/exports")[-1]["action"] == "report.exported"


# == intranet: leave, an expense line with a receipt upload, a room booking
def test_intranet_leave_request(box):
    ok(box.op("chrome.open_url", url="intranet.test/leave/new", new_tab=True))
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Leave type", "value": "Vacation"}, {"field": "First day", "value": "2026-11-02"},
        {"field": "Last day", "value": "2026-11-04"}, {"field": "Last day is", "value": "Morning only"},
        {"field": "Who covers for you", "value": "Valeria Okafor"},
        {"field": "Note for your manager", "value": "Family visit."}], submit="Send request"))
    ref = page(box)["url"].rsplit("/", 1)[-1]
    lv = box.state("intranet", "/leave?ref=%s" % ref)[0]
    assert (lv["type_name"], lv["start_date"], lv["end_date"], lv["end_part"], lv["days"], lv["cover"], lv["status"]) == (
        "Vacation", "2026-11-02", "2026-11-04", "am", 2.5, "valeria.okafor", "pending")


def test_intranet_expense_line_with_an_uploaded_receipt(box):
    data = png_bytes()
    box.write("/home/user/Documents/cuw_sites/parking.png", data)
    ok(box.op("chrome.open_url", url="intranet.test/expenses/EXP-26-0857"))
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Date", "value": "2026-10-16"}, {"field": "Category", "value": "Parking"},
        {"field": "Amount", "value": "32.50"}, {"field": "Merchant", "value": "Lloyd Center Parking"},
        {"field": "Description", "value": "Parking at the client site"},
        {"field": "Receipt", "value": "/home/user/Documents/cuw_sites/parking.png"}], submit="Add expense"))
    claim = box.state("intranet", "/expenses?ref=EXP-26-0857")[0]
    line = claim["lines"][-1]
    assert (line["category"], line["amount_cents"], line["merchant"]) == ("PARK", 3250, "Lloyd Center Parking")
    assert line["receipt"]["filename"] == "parking.png" and line["receipt"]["source"] == "upload"
    assert line["receipt"]["sha256"] == hashlib.sha256(data).hexdigest()  # the bytes on disk, unchanged


def test_intranet_upload_keeps_a_pdf_that_ends_with_a_newline(box):
    """A PDF ends with a newline; the upload must keep it (B10 fixed sitekit.parse_multipart for this in loop 1)."""
    data = b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"
    box.write("/home/user/Documents/cuw_sites/taxi.pdf", data)
    ok(box.op("chrome.open_url", url="intranet.test/expenses/EXP-26-0857"))
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Date", "value": "2026-10-16"}, {"field": "Category", "value": "Parking"},
        {"field": "Amount", "value": "28.00"}, {"field": "Merchant", "value": "Rose City Garage"},
        {"field": "Receipt", "value": "/home/user/Documents/cuw_sites/taxi.pdf"}], submit="Add expense"))
    line = box.state("intranet", "/expenses?ref=EXP-26-0857")[0]["lines"][-1]
    assert line["receipt"]["sha256"] == hashlib.sha256(data).hexdigest()


def _free_slot(box, room, date, minutes=90):
    """A window of the room that the seed leaves free on that day (the seeds are regenerated by their owners), in the
 form the Start time and End time lists show, for example 10:00 AM."""
    def mins(hhmm):
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)

    def shown(t):
        h, m = divmod(t, 60)
        return "%d:%02d %s" % ((h - 1) % 12 + 1, m, "AM" if h < 12 else "PM")
    taken = [(mins(b["start"]), mins(b["end"])) for b in box.state("intranet", "/bookings?room=%s&date=%s" % (room, date))
             if b["status"] != "cancelled"]
    for start in range(8 * 60, 18 * 60, 15):
        end = start + minutes
        if all(end <= a or start >= z for a, z in taken):
            return shown(start), shown(end), "%02d:%02d" % divmod(start, 60), "%02d:%02d" % divmod(end, 60)
    raise AssertionError("no free %d minutes in %s on %s" % (minutes, room, date))


def test_intranet_room_booking_and_a_wrong_choice_fills_nothing(box):
    ok(box.op("chrome.open_url", url="intranet.test/rooms/book"))
    err = fail(box.op("chrome.fill_form", fields=[
        {"field": "Meeting title", "value": "Should not be typed"}, {"field": "Room", "value": "Cedar"}]), "not_found")
    assert "nothing was filled" in err["message"]
    form = dict((f["name"], f.get("value")) for f in box.op("chrome.snapshot")["receipt"]["form"])
    assert form["title"] == ""
    start, end, start24, end24 = _free_slot(box, "Santiam", "2026-10-21")
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Room", "value": "Santiam"}, {"field": "Meeting title", "value": "Northvale furniture review"},
        {"field": "Date", "value": "2026-10-21"}, {"field": "Start time", "value": start},
        {"field": "End time", "value": end}, {"field": "Number of people", "value": "6"}], submit="Book room"))
    ref = page(box)["url"].rsplit("/", 1)[-1]
    assert ref.startswith("RB-"), "the site refused the booking: %s" % page(box)
    bk = box.state("intranet", "/bookings?ref=%s" % ref)[0]
    assert (bk["room"], bk["date"], bk["start"], bk["end"], bk["attendees"], bk["status"]) == (
        "Santiam", "2026-10-21", start24, end24, 6, "confirmed")


# == travel: a round trip by fare and flight number, a hotel near the venue, approval, the itinerary
def test_travel_round_trip_hotel_approval_and_itinerary(box):
    ok(box.op("chrome.open_url", url="travel.test/", new_tab=True))
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Trip type", "value": "Round trip"}, {"field": "From", "value": "PDX"}, {"field": "To", "value": "DEN"},
        {"field": "Depart", "value": "2026-12-08"}, {"field": "Return", "value": "2026-12-10"},
        {"field": "Traveller", "value": "Dana Okafor"}], submit="Search flights"))
    ok(box.op("chrome.fill_form", fields=[{"field": "Nonstop", "value": "on"},
                                          {"field": "In policy fares only", "value": "on"}], submit="Apply filters"))
    err = fail(box.op("chrome.click", target="Select Standard"), "ambiguous")
    assert "near" in err["message"] and "more than one" in err["message"]
    ok(box.op("chrome.click", target="Select Standard", near="CV 215"))
    ok(box.op("chrome.click", target="Select Standard", near="CV 214"))
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Trip name", "value": "Denver design summit"}, {"field": "Trip purpose", "value": "Conference"},
        {"field": "Seat preference", "value": "Window"}], submit="Continue to review"))
    ok(box.op("chrome.fill_form", fields=[{"field": "I have read the fare rules", "value": "on"}], submit="Book flights"))
    ref = page(box)["url"].rsplit("/", 1)[-1]
    ok(box.op("chrome.click", target="Add a hotel", occurrence=1))
    ok(box.op("chrome.fill_form", fields=[{"field": "Near", "value": "Summit Hall"}], submit="Search hotels"))
    ok(box.op("chrome.click", target="View rooms", near="The Brickline Hotel"))
    ok(box.op("chrome.click", target="Select King room"))
    ok(box.op("chrome.fill_form", fields=[
        {"field": "Special requests", "value": "Quiet room, high floor"},
        {"field": "I agree to the hotel's cancellation policy", "value": "on"}], submit="Book hotel"))
    ok(box.op("chrome.click", target="Submit for approval"))
    ok(box.op("chrome.fill_form", fields=[{"field": "Approver", "value": "Lee Andersen"},
                                          {"field": "Note to approver", "value": "Summit trip, all in policy."}],
              submit="Send for approval"))
    reply = box.op("chrome.download", link="Download itinerary (PDF)", folder="/home/user/Documents/cuw_sites")
    ok(reply)
    assert box.read(reply["detail"]["path"]).startswith(b"%PDF")
    trip = box.state("travel", "/trips?ref=%s" % ref)[0]
    assert (trip["traveller"], trip["name"], trip["purpose"], trip["status"]) == (
        "dana.okafor", "Denver design summit", "Conference", "pending_approval")
    flights = sorted((f["direction"], f["fare_name"], [s["flight"] for s in f["segments"]]) for f in trip["flights"])
    assert flights == [("outbound", "Standard", ["CV 215"]), ("return", "Standard", ["CV 214"])]
    assert [(h["hotel"], h["room"], h["nights"]) for h in trip["hotels"]] == [("The Brickline Hotel", "KING", 2)]
    assert [(a["approver"], a["status"]) for a in trip["approvals"]] == [("lee.andersen", "pending")]


# == the screen and the checker door
def test_locate_a_site_button_is_where_the_screen_shows_it(box):
    ok(box.op("chrome.open_url", url="supplier.test/product/TW-11013"))
    rec = box.op("chrome.locate", anchor={"text": "Add to cart"})["receipt"]
    assert rec["visible"] and rec["rect_form"] == "xywh"
    x, y, w, h = rec["rect"]
    colour = box.py("import sys, json\nsys.path.insert(0, '/opt/cuw')\nfrom app_ops import chrome\n"
                    "with chrome.Browser() as b:\n    print(json.dumps(b.active().eval_main(\"getComputedStyle(Array.from("
                    "document.querySelectorAll('button')).find(e => /add to cart/i.test(e.innerText))).backgroundColor\")))\n")
    want = tuple(int(v) for v in json.loads(colour.strip().splitlines()[-1]).strip("rgba()").split(",")[:3])
    for px, py in [tuple(rec["aim"]), (x + 4, y + 4), (x + w - 4, y + h - 4)]:
        assert box.pixel(px, py) == want, (px, py)
    assert box.pixel(x - 4, y + h // 2) != want and box.pixel(x + w + 4, y + h // 2) != want
    rec = box.op("chrome.locate", anchor={"label": "Quantity"})["receipt"]
    assert rec["visible"] and rec["rect"][0] < x  # the Quantity box sits left of the button


def test_the_checker_door_is_closed_to_chrome(box):
    ok(box.op("chrome.open_url", url="supplier.test/__state/info"))
    body = box.py("import sys, json\nsys.path.insert(0, '/opt/cuw')\nfrom app_ops import chrome\n"
                  "with chrome.Browser() as b:\n    print(json.dumps(b.active().eval_main('document.body.innerText')))\n")
    text = json.loads(body.strip().splitlines()[-1])
    assert "seed_sha256" not in text and "tables" not in text
    assert box.state("supplier", "/info")["site"] == "supplier"  # the checker still reaches it from inside
