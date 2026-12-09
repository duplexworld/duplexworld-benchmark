# the owner offline tests of chrome.py's pure helpers: names as shown, addresses, file names, screen mapping
import os
import sys

import pytest

from test_chrome_kit import APP_OPS

if str(APP_OPS) not in sys.path:
    sys.path.insert(0, str(APP_OPS))
import chrome  # noqa: E402


@pytest.mark.parametrize("raw,want", [
    ("  Add   to Cart ", "add to cart"),
    ("Email *", "email"),
    ("Next ›", "next"),
    ("\"Place order.\"", "place order"),
    ("Name:", "name"),
    (None, ""),
])
def test_norm(raw, want):
    assert chrome.norm(raw) == want


def test_score_ranks_exact_then_edge_words_then_words_then_letters():
    q = "save"
    assert chrome.score("save", q) == 4
    assert chrome.score("save draft", q) == 3 and chrome.score("quick save", q) == 3
    assert chrome.score("click to save changes", q) == 2
    assert chrome.score("unsaved", q) == 1
    assert chrome.score("unsaved", "sa") == 0 and chrome.score("", q) == 0


@pytest.mark.parametrize("raw,want", [
    ("supplier.test/orders", "http://supplier.test/orders"),
    ("http://crm.test", "http://crm.test"),
    ("chrome://settings/search", "chrome://settings/search"),
    ("localhost:8000/x", "http://localhost:8000/x"),
    ("127.0.0.1:8000", "http://127.0.0.1:8000"),
    ("about:blank", "about:blank"),
    ("file:///home/user/a.html", "file:///home/user/a.html"),
])
def test_normalize_url(raw, want):
    assert chrome.normalize_url(raw) == want


@pytest.mark.parametrize("raw", ["", "cheap mugs", "orders"])
def test_normalize_url_refuses_searches(raw):
    with pytest.raises(chrome.OpError) as e:
        chrome.normalize_url(raw)
    assert e.value.code == "bad_argument"


def test_file_names_follow_chromes_rule_for_titles():
    assert chrome._sanitize_filename("LLM Powered Autonomous Agents | Lil'Log") == "LLM Powered Autonomous Agents _ Lil'Log"
    assert chrome._sanitize_filename('a/b:c*d?"e<f>g') == "a_b_c_d__e_f_g"
    assert chrome._sanitize_filename("   ") == "download" and len(chrome._sanitize_filename("x" * 400)) == 200


def test_unique_path_counts_up(tmp_path):
    (tmp_path / "invoice.pdf").write_text("1")
    (tmp_path / "invoice (1).pdf").write_text("2")
    assert chrome._unique_path(str(tmp_path), "invoice.pdf") == str(tmp_path / "invoice (2).pdf")
    assert chrome._unique_path(str(tmp_path), "new.csv") == str(tmp_path / "new.csv")


def test_truthy():
    assert chrome._truthy("On", "x") is True and chrome._truthy("disabled", "x") is False
    with pytest.raises(chrome.OpError):
        chrome._truthy("sometimes", "Do Not Track")


def test_tab_matching():
    tabs = [{"targetId": "1", "title": "Orders - Supplier Portal", "url": "http://supplier.test/orders"},
            {"targetId": "2", "title": "Inbox", "url": "http://mail.test/"},
            {"targetId": "3", "title": "", "url": "http://crm.test/deals"}]
    assert chrome.match_tab(tabs, "orders")["targetId"] == "1"
    assert chrome.match_tab(tabs, "Orders - Supplier Portal")["targetId"] == "1"
    assert chrome.match_tab(tabs, "crm.test")["targetId"] == "3"
    with pytest.raises(chrome.OpError) as e:
        chrome.match_tab(tabs, "Weather")
    assert e.value.code == "not_found"
    with pytest.raises(chrome.OpError) as e:
        chrome.match_tab(tabs + [{"targetId": "4", "title": "Orders - CRM", "url": "http://crm.test/o"}], "orders")
    assert e.value.code == "ambiguous"


def _met(**kw):
    m = {"sx": 0, "sy": 0, "ow": 1920, "oh": 1080, "iw": 1920, "ih": 854, "dpr": 1, "scr": [1920, 1080]}
    m.update(kw)
    return m


def test_screen_mapping_maximized_is_exact():
    # measured in the the owner container: Chrome 155 and 124 maximized, the magenta test button at CSS (700, 40)
    out = chrome._to_screen({"x": 700, "y": 40, "w": 120, "h": 40}, _met(), {"windowState": "maximized", "left": 0,
                            "top": 0, "width": 1920, "height": 1080}, True)
    assert out["rect"] == [700, 266, 120, 40] and out["visible"] and out["fully_visible"]
    assert out["center"] == [760, 286] and out["aim"] == [760, 276]


def test_screen_mapping_normal_window_with_border():
    # Chrome 155, window 1600x1000 at 0,0 (4 px side border, an infobar): measured magenta box 704,183 120x40
    out = chrome._to_screen({"x": 700, "y": 40, "w": 120, "h": 40}, _met(ow=1600, oh=1000, iw=1592, ih=853), None, True)
    assert out["rect"] == [704, 183, 120, 40] and out["viewport"] == [4, 143, 1592, 853]


def test_screen_mapping_with_page_zoom():
    # Chrome 155 maximized at 110% page zoom: measured magenta box 770,187 132x44
    out = chrome._to_screen({"x": 700, "y": 40, "w": 120, "h": 40}, _met(iw=1745, ih=852, dpr=1.1),
                            {"windowState": "maximized", "left": 0, "top": 0, "width": 1920, "height": 1080}, True)
    assert out["zoom"] == 1.1 and out["rect"] == [770, 187, 132, 44]


def test_screen_mapping_off_page_and_minimized():
    out = chrome._to_screen({"x": 10, "y": 3000, "w": 50, "h": 20}, _met(), None, False)
    assert not out["visible"] and out["reason"] == "off_screen" and out["aim"] is None
    out = chrome._to_screen({"x": 10, "y": -10, "w": 50, "h": 20}, _met(), None, True)
    assert out["visible"] and not out["fully_visible"] and out["visible_rect"] == [10, 226, 50, 10]
    out = chrome._to_screen({"x": 10, "y": 10, "w": 50, "h": 20}, _met(), {"windowState": "minimized"}, True)
    assert not out["visible"] and out["reason"] == "window_hidden"


def test_locate_reply_names_its_rect_form_and_b14_reads_it():
    """The reply says rect is [x, y, w, h], so the user's pointer region is the same
 box whatever its per-app table says."""
    from computeruseworld.user.regions import region_from_locate
    out = chrome._to_screen({"x": 1409, "y": 718.7, "w": 139, "h": 37.4}, _met(ow=1919, oh=1079, iw=1911, ih=936),
                            {"windowState": "normal", "left": 0, "top": 0, "width": 1919, "height": 1079}, True)
    # measured in the the owner container on supplier.test's product page (Chrome 130 with its infobar): Add to cart
    assert out["rect_form"] == "xywh" and out["rect"] == [1413, 858, 139, 37] and out["aim"] == [1482, 867]
    r = region_from_locate("pt:add_to_cart", "chrome", out)
    assert r.visible and r.box_px == (1413, 858, 1552, 895) and r.aim_px == (1482, 867) and r.form == "xywh"
    r = region_from_locate("pt:add_to_cart", "some_app", out)  # the reply wins over the app table
    assert r.box_px == (1413, 858, 1552, 895)


def test_download_guard_keeps_a_file_that_chrome_replaces(tmp_path):
    """DevTools' download path replaces a file of the same name; the guard gives the download "name (1)" and puts
 the earlier file back, as Chrome's own download path would have named it."""
    (tmp_path / "invoice.pdf").write_bytes(b"earlier")
    (tmp_path / "notes.txt").write_bytes(b"kept")
    g = chrome._Guard(str(tmp_path))
    (tmp_path / "x.tmp").write_bytes(b"new download")
    os.replace(str(tmp_path / "x.tmp"), str(tmp_path / "invoice.pdf"))  # what Chrome does at the end of a download
    got = g.settle("invoice.pdf", timeout=0.5)
    g.close()
    assert got == str(tmp_path / "invoice (1).pdf") and g.restored == str(tmp_path / "invoice.pdf")
    assert (tmp_path / "invoice (1).pdf").read_bytes() == b"new download"
    assert (tmp_path / "invoice.pdf").read_bytes() == b"earlier" and (tmp_path / "notes.txt").read_bytes() == b"kept"
    assert sorted(os.listdir(str(tmp_path))) == ["invoice (1).pdf", "invoice.pdf", "notes.txt"]  # no hidden leftovers


def test_download_guard_finds_a_new_name_and_waits_for_the_crdownload(tmp_path):
    (tmp_path / "a.csv").write_bytes(b"old")
    g = chrome._Guard(str(tmp_path))
    (tmp_path / "report.csv.crdownload").write_bytes(b"half")
    assert g.settle("report.csv", timeout=0.3) is None  # still downloading: not a file yet
    os.rename(str(tmp_path / "report.csv.crdownload"), str(tmp_path / "report.csv"))
    assert g.settle("report.csv", timeout=0.3) == str(tmp_path / "report.csv") and g.restored is None
    g.close()
    assert sorted(os.listdir(str(tmp_path))) == ["a.csv", "report.csv"]


def test_download_guard_in_an_empty_folder(tmp_path):
    g = chrome._Guard(str(tmp_path))
    assert g.keep is None
    (tmp_path / "Tarnwick-invoice-INV-89169.pdf").write_bytes(b"%PDF")
    assert g.settle("Tarnwick-invoice-INV-89169.pdf", timeout=0.3).endswith("Tarnwick-invoice-INV-89169.pdf")
    g.close()


def test_clip():
    assert chrome._clip([0, 0, 10, 10], [5, 5, 10, 10]) == [5, 5, 5, 5]
    assert chrome._clip([0, 0, 10, 10], [20, 20, 5, 5]) is None


TREE = [{"id": "0", "title": "", "children": [
    {"id": "1", "title": "Bookmarks bar", "children": [
        {"id": "5", "title": "Suppliers", "children": [{"id": "7", "title": "Acme portal", "url": "http://acme.test/"}]},
        {"id": "6", "title": "CRM", "url": "http://crm.test/"}]},
    {"id": "2", "title": "Other bookmarks", "children": [{"id": "8", "title": "Suppliers", "children": []}]}]}]


def test_bookmark_folders():
    assert chrome._bm_folder(TREE, "")["id"] == "1" and chrome._bm_folder(TREE, "bookmarks bar")["id"] == "1"
    assert chrome._bm_folder(TREE, "Other bookmarks")["id"] == "2"
    with pytest.raises(chrome.OpError) as e:
        chrome._bm_folder(TREE, "Suppliers")
    assert e.value.code == "ambiguous"
    with pytest.raises(chrome.OpError) as e:
        chrome._bm_folder(TREE, "Travel")
    assert e.value.code == "not_found"
    titles = [n.get("title") for n, _, _ in chrome._bm_nodes(TREE)]
    assert "Acme portal" in titles and len(titles) == 7


def test_bookmark_summary_reads_chromes_file_shape():
    node = {"type": "folder", "name": "Bookmarks bar", "children": [
        {"type": "url", "name": "CRM", "url": "http://crm.test/"},
        {"type": "folder", "name": "Favorites", "children": []}]}
    assert chrome._bookmark_summary(node) == {"folder": "Bookmarks bar", "children": [
        {"name": "CRM", "url": "http://crm.test/"}, {"folder": "Favorites", "children": []}]}


def test_error_codes_map_onto_cores():
    assert chrome.OpError("x", "no_chrome").code == "unavailable"
    assert chrome.OpError("x", "bad_args").code == "bad_argument"
    assert chrome.OpError("x", "covered").code == "app_error"
    assert chrome.OpError("x", "covered").reason == "covered"
    assert chrome.OpError("x", "timeout").effect == "unknown" and chrome.OpError("x", "not_found").effect == "none"


def test_profile_folder_from_the_command_line(monkeypatch):
    monkeypatch.setattr(chrome, "_chrome_cmdline", lambda: ["/opt/google/chrome/chrome", "--remote-debugging-port=1337",
                                                            "--user-data-dir=/home/user/.config/cuw-real",
                                                            "--profile-directory=Profile 1"])
    monkeypatch.delenv("CUW_CHROME_USER_DATA_DIR", raising=False)
    assert chrome.user_data_dir() == "/home/user/.config/cuw-real"
    assert chrome.profile_dir() == "/home/user/.config/cuw-real/Profile 1"
    monkeypatch.setattr(chrome, "_chrome_cmdline", lambda: ["google-chrome", "--remote-debugging-port=1337"])
    assert chrome.profile_dir() == os.path.join(chrome.HOME, ".config/google-chrome", "Default")


def test_the_page_library_has_no_double_hyphen_or_dash():
    for text in (chrome._JS_LIB, chrome._HIST_JS, chrome._SP_LIB, chrome._BM_LIB):
        assert "--" not in text and "\u2014" not in text and "\u2013" not in text
