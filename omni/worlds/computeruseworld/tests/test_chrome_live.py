# B04 live tests of the chrome tools against a real Chrome and a local test page (opt in: CUW_B04_LIVE=1)
"""Every agent tool of the Chrome backend, plus locate and snapshot, run for real.

Plain words: a throwaway container (Ubuntu 22.04, a virtual screen, Chrome) serves a small shop page on 127.0.0.1,
and each test asks Chrome for something the way the agent would ("click Add to cart next to Red Mug"), through
core.py as OSWorld's /run_python runs it in the VM, then checks the page or Chrome's files changed as asked and that
the receipt carries no page text. locate is checked against the screen itself: the pixel at the point it returns must
be the colour of the element it named.

Run: CUW_B04_LIVE=1 [CUW_B04_CHROME=cft130|cft124|stable] pytest tests/test_chrome_live.py
"""
import json
import re
import time

import pytest

from test_chrome_kit import LIVE, SITE_URL, Box, docker_ready

pytestmark = [pytest.mark.skipif(not LIVE, reason="live Chrome tests: set CUW_B04_LIVE=1"),
              pytest.mark.skipif(LIVE and not docker_ready(), reason="the B04 Chrome image is not available")]

PAGE_WORDS = ["Welcome to the test shop", "$12.00", "$13.25", "All mugs ship", "Teapot", "Mugs and teapots"]  # never typed by the agent


@pytest.fixture(scope="module")
def box():
    b = Box().ensure()
    b.start_chrome(url=SITE_URL, fresh=True)
    b.sh("printf 'receipt 42\\n' > /home/user/Documents/receipt.txt")
    yield b
    b.stop_chrome()


def ok(reply):
    assert reply["ok"], (reply["op"], reply["error"])
    rec = reply["receipt"]
    blob = json.dumps(rec)
    for w in PAGE_WORDS:
        assert w not in blob, "the receipt leaks page text %r: %s" % (w, blob)
    return rec


def fail(reply, code=None):
    assert not reply["ok"], reply
    if code:
        assert reply["error"]["code"] == code, reply
    return reply["error"]


def js(box, expr):
    """Read the shown page directly (test side only), not through any agent tool."""
    code = ("import sys, json; sys.path.insert(0, '/opt/cuw/app_ops'); import chrome\n"
            "with chrome.Browser() as b:\n"
            "    print(json.dumps(b.active(allow_blocked=False).eval_main(%r, timeout=5)))\n" % expr)
    return json.loads(box.py(code).strip().splitlines()[-1])


def status(box):
    return js(box, "document.getElementById('status').textContent")


def home(box):
    ok(box.op("chrome.open_url", url=SITE_URL))
    js(box, "(window.scrollTo(0, 0), true)")


def test_open_url_in_the_tab_and_in_a_new_tab(box):
    rec = ok(box.op("chrome.open_url", url="127.0.0.1:8000/catalog.html"))
    assert rec["loaded"] is True
    assert js(box, "location.pathname") == "/catalog.html"
    rec = ok(box.op("chrome.open_url", url=SITE_URL + "invoices.html", new_tab=True))
    assert "new tab" in rec["summary"]
    assert js(box, "document.title") == "Invoices"
    fail(box.op("chrome.open_url", url="cheap mugs near me"), "bad_argument")
    ok(box.op("chrome.tab", action="close"))
    assert js(box, "document.title") == "Catalog"
    home(box)


def test_click_by_words_near_and_occurrence(box):
    home(box)
    err = fail(box.op("chrome.click", target="Add to cart"), "ambiguous")
    assert "near" in err["message"] and not any(ch.isdigit() for ch in err["message"].replace("1 = first", ""))
    err = fail(box.op("chrome.click", target="Add to cart", occurrence=9), "not_found")
    assert not any(ch.isdigit() for ch in err["message"])  # no count of the matches
    ok(box.op("chrome.click", target="Add to cart", near="Red Mug"))
    assert status(box) == "added red"
    ok(box.op("chrome.click", target="Add to cart", occurrence=3))
    assert status(box) == "added green"
    assert js(box, "document.getElementById('cart').textContent") == "2"
    fail(box.op("chrome.click", target="Add to basket"), "not_found")


def test_click_a_pointer_item_an_iframe_button_and_a_covered_one(box):
    home(box)
    ok(box.op("chrome.click", target="Open details"))
    assert status(box) == "details opened"
    ok(box.op("chrome.click", target="Frame button"))
    assert status(box) == "frame clicked"
    ok(box.op("chrome.click", target="Show modal"))
    err = fail(box.op("chrome.click", target="Add to cart", near="Blue Mug"))
    assert "covered" in err["message"]
    ok(box.op("chrome.click", target="Close modal"))
    ok(box.op("chrome.click", target="Add to cart", near="Blue Mug"))
    assert status(box) == "added blue"


def test_links_new_tabs_switch_back_forward_and_reopen(box):
    home(box)
    rec = ok(box.op("chrome.click", target="Catalog"))
    assert rec["navigated"] is True and js(box, "location.pathname") == "/catalog.html"
    ok(box.op("chrome.tab", action="back"))
    assert js(box, "location.pathname") == "/"
    ok(box.op("chrome.tab", action="forward"))
    assert js(box, "location.pathname") == "/catalog.html"
    ok(box.op("chrome.tab", action="back"))
    rec = ok(box.op("chrome.click", target="Help"))
    assert rec.get("new_tab") is True
    ok(box.op("chrome.tab", action="switch", tab="Help Center"))
    assert js(box, "document.title") == "Help Center"
    ok(box.op("chrome.tab", action="switch", tab="CUW Test Shop"))
    assert js(box, "document.title") == "CUW Test Shop"
    ok(box.op("chrome.tab", action="close", tab="Help Center"))
    snap = box.op("chrome.snapshot")["receipt"]
    assert [t["title"] for t in snap["tabs"]] == ["CUW Test Shop"]
    ok(box.op("chrome.tab", action="reopen_closed"))
    snap = box.op("chrome.snapshot")["receipt"]
    assert sorted(t["title"] for t in snap["tabs"]) == ["CUW Test Shop", "Help Center"]
    ok(box.op("chrome.tab", action="close", tab="Help Center"))
    fail(box.op("chrome.tab", action="close"), None)  # the last tab: refused


def test_a_confirm_dialog_blocks_the_page_until_it_is_answered(box):
    home(box)
    rec = ok(box.op("chrome.click", target="Delete account"))
    assert rec.get("dialog_opened") is True
    err = fail(box.op("chrome.scroll", to="bottom"))
    assert "dialog box" in err["message"]
    ok(box.op("chrome.click", target="Cancel"))
    assert status(box) == "kept"
    ok(box.op("chrome.click", target="Delete account"))
    ok(box.op("chrome.click", target="OK"))
    assert status(box) == "deleted"


def test_fill_form_every_field_kind_then_submit(box):
    home(box)
    fields = [
        {"field": "Full name", "value": "Ada Lovelace"},
        {"field": "Email", "value": "ada@example.test"},
        {"field": "Search catalog", "value": "teapot"},
        {"field": "Country", "value": "Ireland"},
        {"field": "Subscribe to newsletter", "value": "on"},
        {"field": "Shipping", "value": "Express"},
        {"field": "Quantity", "value": "4"},
        {"field": "Notes", "value": "Leave at the door\nThanks"},
        {"field": "Delivery date", "value": "2026-10-21"},
        {"field": "Receipt", "value": "/home/user/Documents/receipt.txt"},
    ]
    rec = ok(box.op("chrome.fill_form", fields=fields))
    assert rec["submitted"] is False and len(rec["fields"]) == 10
    form = {f["name"]: f for f in box.op("chrome.snapshot")["receipt"]["form"]}
    assert form["fullname"]["value"] == "Ada Lovelace" and form["email"]["value"] == "ada@example.test"
    assert form["q"]["value"] == "teapot" and form["country"]["value"] == "Ireland"
    assert form["news"]["checked"] is True and form["qty"]["value"] == "4"
    assert form["notes"]["value"] == "Leave at the door\nThanks" and form["when"]["value"] == "2026-10-21"
    assert form["receipt"]["value"] == ["receipt.txt"]
    ship = [f for f in box.op("chrome.snapshot")["receipt"]["form"] if f["name"] == "ship"]
    assert [f["checked"] for f in ship] == [False, True]
    rec = ok(box.op("chrome.fill_form", fields=[{"field": "Full name", "value": "Ada King"}], submit="Place order"))
    assert rec["submitted"] is True and rec["navigated"] is True
    q = js(box, "location.search")
    assert "fullname=Ada+King" in q and "country=IE" in q and "ship=exp" in q and "qty=4" in q and "news=yes" in q


def test_fill_form_changes_nothing_when_one_field_is_missing(box):
    home(box)
    err = fail(box.op("chrome.fill_form", fields=[{"field": "Full name", "value": "Grace"},
                                                  {"field": "Fax number", "value": "123"}]), "not_found")
    assert "nothing was filled" in err["message"] and "Fax number" in err["message"]
    assert js(box, "document.getElementById('fullname').value") == ""
    fail(box.op("chrome.fill_form", fields=[{"field": "Country", "value": "Atlantis"}]))
    fail(box.op("chrome.click", target="Country"))  # a drop-down list is chosen with fill_form


def test_fill_form_ambiguity_names_no_count(box):
    """a vague label must not tell the agent how many fields carry it."""
    ok(box.op("chrome.open_url", url=SITE_URL + "contacts.html"))
    err = fail(box.op("chrome.fill_form", fields=[{"field": "Phone", "value": "555 0100"}]), "ambiguous")
    assert "more than one field" in err["message"] and "nothing was filled" in err["message"]
    assert not any(ch.isdigit() for ch in err["message"].replace("1 = first", ""))
    assert js(box, "document.getElementsByName('phone_home')[0].value") == ""
    err = fail(box.op("chrome.fill_form", fields=[{"field": "Phone", "value": "555 0100", "occurrence": 7}]))
    assert not any(ch.isdigit() for ch in err["message"].replace("1 = first", "")), err
    ok(box.op("chrome.fill_form", fields=[{"field": "Phone", "value": "555 0100", "occurrence": 2}]))
    assert js(box, "document.getElementsByName('phone_work')[0].value") == "555 0100"
    assert js(box, "document.getElementsByName('phone_home')[0].value") == ""
    home(box)


def test_scroll_pages_ends_and_find_text(box):
    home(box)
    rec = ok(box.op("chrome.scroll", to="page_down"))
    assert rec["moved"] is True and js(box, "window.scrollY") > 300
    ok(box.op("chrome.scroll", to="top"))
    assert js(box, "window.scrollY") == 0
    rec = ok(box.op("chrome.scroll", to="page_up"))
    assert rec["moved"] is False and "note" in rec
    ok(box.op("chrome.scroll", to="text", text="Terms and conditions"))
    y = js(box, "document.getElementById('terms').getBoundingClientRect().top")
    assert 0 <= y <= js(box, "innerHeight")
    assert js(box, "String(getSelection())").lower() == "terms and conditions"
    # words that are not there get the same receipt as words that are: only the screen tells
    there = ok(box.op("chrome.scroll", to="text", text="Terms and conditions"))
    absent = ok(box.op("chrome.scroll", to="text", text="Refund policy"))
    assert there["summary"].replace("Terms and conditions", "X") == absent["summary"].replace("Refund policy", "X")
    assert set(there) == set(absent) == {"summary"}
    ok(box.op("chrome.scroll", to="bottom"))
    assert js(box, "window.scrollY + innerHeight >= document.documentElement.scrollHeight - 2")


def test_download_a_link_a_renamed_file_a_pdf_and_a_shortcut(box):
    """Chrome names a download itself (its download list shows the real name); the receipt names the file only when
 the agent chose the name, and the harness gets the path under detail."""
    home(box)
    box.sh("rm -rf /home/user/Downloads/* /home/user/Desktop/* /home/user/Documents/orders_q3*")
    reply = box.op("chrome.download", link="Invoice 1047 (PDF)")
    rec = ok(reply)
    assert "invoice-1047" not in json.dumps(rec) and rec["folder"] == "/home/user/Downloads"
    assert reply["detail"]["path"] == "/home/user/Downloads/invoice-1047.pdf"
    assert box.read(reply["detail"]["path"]).startswith(b"%PDF")
    again = box.op("chrome.download", link="Invoice 1047 (PDF)")  # the name is taken: Chrome adds (1)
    assert again["detail"]["path"] == "/home/user/Downloads/invoice-1047 (1).pdf"
    assert again["detail"]["kept_aside"] == "/home/user/Downloads/invoice-1047.pdf"
    assert box.sh("ls -A /home/user/Downloads").splitlines() == ["invoice-1047 (1).pdf", "invoice-1047.pdf"]  # no leftovers
    box.sh("rm -rf /home/user/Documents/inv && mkdir -p /home/user/Documents/inv && printf 'keep me' > /home/user/Documents/inv/invoice-1047.pdf")
    other = box.op("chrome.download", link="Invoice 1047 (PDF)", folder="/home/user/Documents/inv")
    assert other["detail"]["path"] == "/home/user/Documents/inv/invoice-1047 (1).pdf"
    assert box.read("/home/user/Documents/inv/invoice-1047.pdf") == b"keep me"  # never overwritten
    assert box.read(other["detail"]["path"]).startswith(b"%PDF")
    rec = ok(box.op("chrome.download", link="Export CSV", file_name="orders_q3", folder="/home/user/Documents"))
    assert rec["path"] == "/home/user/Documents/orders_q3.csv"
    assert box.read(rec["path"]) == b"order,total\n1047,500\n"
    reply = box.op("chrome.download", what="page_pdf", margins="none")
    rec = ok(reply)
    assert "CUW Test Shop" not in json.dumps(rec)
    assert reply["detail"]["path"] == "/home/user/Downloads/CUW Test Shop.pdf"
    assert box.read(reply["detail"]["path"]).startswith(b"%PDF")
    reply = box.op("chrome.download", what="page_shortcut")
    assert reply["detail"]["path"] == "/home/user/Desktop/CUW Test Shop.desktop"
    body = box.read(reply["detail"]["path"]).decode()
    assert "Name=CUW Test Shop\n" in body and SITE_URL in body
    reply = box.op("chrome.download", link="Catalog")  # a page link saves the page, as Save link as does
    assert reply["detail"]["path"] == "/home/user/Downloads/catalog.html"
    shown = box.py(
        "import sys, json\nsys.path.insert(0, '/opt/cuw')\nfrom app_ops import chrome\n"
        "with chrome.Browser() as b:\n    t = b.open_tab('chrome://downloads')\n    import time; time.sleep(1.0)\n"
        "    print(json.dumps(t.eval_main(\"Array.from(document.querySelector('downloads-manager').shadowRoot"
        ".querySelectorAll('downloads-item')).map(i => i.shadowRoot.querySelector('#file-link, #name').textContent.trim())\")))\n"
        "    b.close_page(t)\n")
    names = json.loads(shown.strip().splitlines()[-1])
    assert "invoice-1047.pdf" in names and "catalog.html" in names, names  # Chrome's own list shows real names


def test_bookmarks_add_folder_open_and_remove(box):
    home(box)
    ok(box.op("chrome.bookmark", action="add_folder", name="Suppliers"))
    assert ok(box.op("chrome.bookmark", action="add_folder", name="Suppliers")).get("existed") is True
    ok(box.op("chrome.bookmark", action="add_page", folder="Suppliers", name="Test shop"))
    ok(box.op("chrome.open_url", url=SITE_URL + "catalog.html"))
    ok(box.op("chrome.bookmark", action="add_page"))
    ok(box.op("chrome.bookmark", action="open", name="Test shop"))
    assert js(box, "location.pathname") == "/"
    ok(box.op("chrome.bookmark", action="remove", name="Catalog"))
    fail(box.op("chrome.bookmark", action="open", name="Catalog"), "not_found")
    deadline = time.time() + 15
    bar = None
    while time.time() < deadline:
        bar = box.op("chrome.snapshot")["receipt"]["bookmarks"]["bar"]
        if bar and bar["children"] and bar["children"][0].get("children"):
            break
        time.sleep(1)
    assert bar["children"] == [{"folder": "Suppliers", "children": [{"name": "Test shop", "url": SITE_URL}]}]


def test_a_bookmark_call_leaves_the_last_closed_tab_to_reopen(box):
    """Loop 3: the bookmark manager the tool works in must not become the tab Ctrl+Shift+T reopens."""
    home(box)
    ok(box.op("chrome.open_url", url=SITE_URL + "help.html", new_tab=True))
    ok(box.op("chrome.tab", action="close"))
    ok(box.op("chrome.bookmark", action="add_page", name="Shop home"))
    ok(box.op("chrome.tab", action="reopen_closed"))
    assert js(box, "document.title") == "Help Center"
    ok(box.op("chrome.tab", action="close"))
    ok(box.op("chrome.bookmark", action="remove", name="Shop home"))


def test_settings_that_the_osworld_replay_does_not_cover(box):
    home(box)
    box.sh("mkdir -p /home/user/Documents/web_downloads")
    # settings named by their words on Chrome's pages, one by its loop 1 id (still an alias)
    for setting, value in [("Show home button", "127.0.0.1:8000/catalog.html"), ("Show bookmarks bar", "on"),
                           ("Ask where to save each file before downloading", "on"),
                           ("Download location", "/home/user/Documents/web_downloads"),
                           ("On startup", "127.0.0.1:8000/ | 127.0.0.1:8000/help.html"),
                           ("Safe Browsing", "enhanced"), ("Mode", "dark"), ("show_home_button", "off")]:
        ok(box.op("chrome.change_setting", setting=setting, value=value))
    fail(box.op("chrome.change_setting", setting="Font size", value="enormous"), "bad_argument")
    fail(box.op("chrome.change_setting", setting="Pop-ups and redirects", value="on"), "bad_argument")
    box.stop_chrome()
    s = box.op("chrome.snapshot")["receipt"]["settings"]
    assert s["homepage"] == "http://127.0.0.1:8000/catalog.html" and s["homepage_is_newtabpage"] is False
    assert s["show_bookmarks_bar"] is True and s["ask_where_to_save"] is True
    assert s["download_folder"] == "/home/user/Documents/web_downloads"
    assert s["restore_on_startup"] == 4
    assert s["startup_urls"] == ["http://127.0.0.1:8000/", "http://127.0.0.1:8000/help.html"]
    assert s["safe_browsing"] == {"enabled": True, "enhanced": True}
    assert s["show_home_button"] is False
    assert s["color_scheme"] == 2 or box.variant == "stable"  # 13x and later keep the mode outside these keys
    box.start_chrome(url=SITE_URL, fresh=True)  # the startup pages would open two more tabs


def test_remove_an_extension_by_name(box):
    home(box)
    box.write("/home/user/Documents/ext/hello/manifest.json",
              b'{"manifest_version": 3, "name": "Hello Extensions", "version": "1.0"}\n')
    rec = ok(box.op("chrome.change_setting", setting="add_extension", value="/home/user/Documents/ext/hello"))
    if rec.get("existed"):  # left over from an earlier run of this module on the same profile
        ok(box.op("chrome.change_setting", setting="remove_extension", value="Hello Extensions"))
        ok(box.op("chrome.change_setting", setting="add_extension", value="/home/user/Documents/ext/hello"))
    assert box.op("chrome.change_setting", setting="add_extension",
                  value="/home/user/Documents/ext/hello")["receipt"].get("existed") is True
    ok(box.op("chrome.change_setting", setting="remove_extension", value="Hello Extensions"))
    fail(box.op("chrome.change_setting", setting="remove_extension", value="Hello Extensions"), "not_found")
    ok(box.op("chrome.tab", action="switch", tab="CUW Test Shop"))


def _pixel_ok(box, pt, want=(255, 0, 255), tol=40):
    got = box.pixel(pt[0], pt[1])
    return got is not None and all(abs(a - b) <= tol for a, b in zip(got, want)), got


def test_locate_maps_the_page_to_the_screen(box):
    home(box)
    ok(box.op("chrome.tab", action="switch", tab="CUW Test Shop"))
    box.sh("wmctrl -a Chrome || true")
    time.sleep(0.8)
    r = box.op("chrome.locate", anchor={"text": "Magenta"})["receipt"]
    assert r["visible"] is True and r["fully_visible"] is True
    w, h = r["rect"][2], r["rect"][3]
    assert abs(w - 120) <= 1 and abs(h - 40) <= 1
    good, got = _pixel_ok(box, r["aim"])  # 25% down: above the button's white label
    assert good, (r, got)
    for dx, dy in ((4, 4), (w - 5, h - 5), (6, h // 2)):
        good, got = _pixel_ok(box, (r["rect"][0] + dx, r["rect"][1] + dy))
        assert good, ("corner", dx, dy, r, got)
    # a window that is not at the screen's corner
    box.py("import sys; sys.path.insert(0, '/opt/cuw/app_ops'); import chrome\n"
           "with chrome.Browser() as b:\n"
           "    p = b.active(); w = b.cdp.call('Browser.getWindowForTarget', {'targetId': p.tid})['windowId']\n"
           "    b.cdp.call('Browser.setWindowBounds', {'windowId': w, 'bounds': {'windowState': 'normal'}})\n"
           "    b.cdp.call('Browser.setWindowBounds', {'windowId': w, 'bounds': {'left': 230, 'top': 140, 'width': 1300, 'height': 820}})\n")
    time.sleep(1.0)
    r2 = box.op("chrome.locate", anchor={"text": "Magenta"})["receipt"]
    good, got = _pixel_ok(box, r2["aim"])
    assert good, (r2, got)
    good, got = _pixel_ok(box, (r2["rect"][0] + 4, r2["rect"][1] + r2["rect"][3] - 5))
    assert good, (r2, got)
    assert r2["rect"][0] > r["rect"][0] and r2["rect"][1] > r["rect"][1]
    # a label, a phrase inside a cell (the text's own box), and a thing scrolled off the page area
    lab = box.op("chrome.locate", anchor={"label": "Quantity"})["receipt"]
    assert lab["rect"][2] > 20
    price = box.op("chrome.locate", anchor={"text": "$11.50"})["receipt"]
    assert price["visible"] is True and price["rect"][2] < 80
    terms = box.op("chrome.locate", anchor={"text": "Terms and conditions"})["receipt"]
    assert terms["visible"] is False and terms["reason"] == "off_screen"
    terms = box.op("chrome.locate", anchor={"text": "Terms and conditions", "scroll": True})["receipt"]
    assert terms["visible"] is True
    fail(box.op("chrome.locate", anchor={"text": "Nothing like this"}), "not_found")
    box.py("import sys; sys.path.insert(0, '/opt/cuw/app_ops'); import chrome\n"
           "with chrome.Browser() as b:\n"
           "    p = b.active(); w = b.cdp.call('Browser.getWindowForTarget', {'targetId': p.tid})['windowId']\n"
           "    b.cdp.call('Browser.setWindowBounds', {'windowId': w, 'bounds': {'left': 0, 'top': 0, 'width': 1920, 'height': 1080}})\n")


def test_snapshot_has_tabs_form_settings_and_bookmarks(box):
    home(box)
    s = box.op("chrome.snapshot")["receipt"]
    assert s["connected"] is True and s["browser"].startswith("Chrome/")
    assert any(t["active"] and t["url"] == SITE_URL for t in s["tabs"])
    assert {"fullname", "country", "news", "ship"} <= {f["name"] for f in s["form"]}
    assert "settings" in s and "bookmarks" in s and isinstance(s["history_hosts"], list)
    assert re.match(r"^/home/user/\.config/(google-chrome|cuw-real)/Default$", s["profile_dir"])


def _front_class(box):
    wid = re.search(r"0x[0-9a-f]+", box.sh("xprop -root _NET_ACTIVE_WINDOW"))
    return box.sh("xprop -id %s WM_CLASS" % wid.group(0)).lower() if wid else ""


def test_keys_reach_chrome_when_another_app_is_in_front(box):
    """Reopening a closed tab and answering a dialog use keystrokes: Chrome is brought to the front first."""
    home(box)
    ok(box.op("chrome.open_url", url=SITE_URL + "catalog.html", new_tab=True))
    ok(box.op("chrome.tab", action="close", tab="Catalog"))
    before = sorted(t["title"] for t in box.op("chrome.snapshot")["receipt"]["tabs"])
    box.sh("(xmessage -geometry 900x700+100+100 'another app' >/dev/null 2>&1 &); sleep 1.0;"
           " wmctrl -a xmessage || xdotool search --class xmessage windowactivate; sleep 0.5")
    assert "xmessage" in _front_class(box)
    rec = ok(box.op("chrome.tab", action="reopen_closed"))
    assert rec.get("note") == "brought Chrome to the front first"
    assert "chrom" in _front_class(box)
    titles = sorted(t["title"] for t in box.op("chrome.snapshot")["receipt"]["tabs"])
    assert titles == sorted(before + ["Catalog"])
    ok(box.op("chrome.tab", action="close", tab="Catalog"))
    ok(box.op("chrome.tab", action="switch", tab="CUW Test Shop"))
    ok(box.op("chrome.click", target="Delete account"))
    box.sh("wmctrl -a xmessage || xdotool search --class xmessage windowactivate; sleep 0.5")
    assert "xmessage" in _front_class(box)
    rec = ok(box.op("chrome.click", target="Cancel"))
    assert rec.get("note") == "brought Chrome to the front first" and status(box) == "kept"
    box.sh("pkill xmessage || true")


def test_open_url_when_chrome_has_no_window(box):
    """OSWorld starts Chrome with --no-startup-window in some tasks: the address opens a window, as a link clicked in
 another app does, instead of failing on the missing tab."""
    box.start_chrome(flags="--no-startup-window")
    try:
        assert box.op("chrome.snapshot")["receipt"].get("tabs") in ([], None)
        rec = ok(box.op("chrome.open_url", url=SITE_URL + "catalog.html"))
        assert rec["loaded"] is True and "new tab" in rec["summary"]
        assert js(box, "location.pathname") == "/catalog.html"
        assert [t["url"] for t in box.op("chrome.snapshot")["receipt"]["tabs"]] == [SITE_URL + "catalog.html"]
    finally:
        box.start_chrome(url=SITE_URL)
