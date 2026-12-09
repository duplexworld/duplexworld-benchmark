# the owner offline tests of chrome.py's websocket client, DevTools session, tab choice, ops and core.py registration
import json
import socket
import sys
import threading
import time

import pytest

from test_chrome_kit import APP_OPS, FakeChrome, ScriptedBrowser, reply, server_frame

if str(APP_OPS) not in sys.path:
    sys.path.insert(0, str(APP_OPS))
import chrome  # noqa: E402


# == websocket frames
@pytest.mark.parametrize("n", [0, 1, 125, 126, 127, 65535, 65536, 70001])
def test_client_frames_round_trip_every_length_class(n):
    payload = bytes((i * 7) % 256 for i in range(n))
    frame = chrome._frame(0x2, payload, mask_key=b"\x01\x02\x03\x04")
    ws = chrome.WebSocket.__new__(chrome.WebSocket)
    ws._buf = bytearray(frame)
    fin, opcode, got = ws._parse_frame()
    assert (fin, opcode, got) == (0x80, 0x2, payload) and len(ws._buf) == 0
    assert frame[1] & 0x80  # a client always masks


def test_a_partial_frame_waits_and_consumes_nothing():
    frame = server_frame("x" * 300)
    ws = chrome.WebSocket.__new__(chrome.WebSocket)
    for cut in (1, 2, 3, 50, len(frame) - 1):
        ws._buf = bytearray(frame[:cut])
        assert ws._parse_frame() is None and len(ws._buf) == cut
    ws._buf = bytearray(frame + b"rest")
    assert ws._parse_frame()[2] == b"x" * 300 and bytes(ws._buf) == b"rest"


def test_fragments_are_joined_and_pings_answered():
    a, b = socket.socketpair()
    ws = chrome.WebSocket.__new__(chrome.WebSocket)
    ws.sock, ws._buf = a, bytearray()
    b.sendall(server_frame('{"id": 1, "res', fin=False) + server_frame(b"ping!", opcode=0x9)
              + server_frame('ult": {}}', opcode=0x0))
    assert json.loads(ws.recv_text(2.0)) == {"id": 1, "result": {}}
    pong = b.recv(64)
    assert pong[0] == 0x8A and pong[1] & 0x80  # FIN + pong, masked
    with pytest.raises(chrome.OpError) as e:
        ws.recv_text(0.2)
    assert e.value.code == "timeout"
    a.close()
    b.close()


def test_mask_is_its_own_inverse():
    key = b"\x9a\x00\xff\x10"
    data = b"the quick brown fox" * 9
    assert chrome._mask(chrome._mask(data, key), key) == data and chrome._mask(b"", key) == b""


# == the DevTools session against a fake Chrome
@pytest.fixture()
def fake():
    made = []

    def make(handler, targets=None):
        f = FakeChrome(handler, targets)
        made.append(f)
        return f

    yield make
    for f in made:
        f.close()


def test_handshake_call_error_and_buffered_events(fake):
    def handler(msg):
        if msg["method"] == "Browser.getVersion":
            return [{"method": "Target.targetCreated", "params": {"targetInfo": {"targetId": "T9"}}},
                    reply(msg, {"product": "Chrome/999"})]
        if msg["method"] == "Nope.never":
            return []
        return [{"id": msg["id"], "error": {"code": -32000, "message": "Not allowed"}}]

    f = fake(handler)
    with chrome.CDP(ports=[f.port], timeout=2.0) as c:
        assert c.port == f.port and c.version["Browser"] == "Chrome/999.0.0.0"
        assert c.call("Browser.getVersion") == {"product": "Chrome/999"}
        assert [e["method"] for e in c.events] == ["Target.targetCreated"]
        ev = c.wait_event(lambda e: e["method"] == "Target.targetCreated", 0.1)
        assert ev["params"]["targetInfo"]["targetId"] == "T9" and c.events == []
        assert c.wait_event(lambda e: True, 0.2) is None
        with pytest.raises(chrome.OpError) as e:
            c.call("Storage.getCookies")
        assert e.value.reason == "cdp_error" and e.value.code == "app_error" and "Not allowed" in e.value.message
        t0 = time.time()
        with pytest.raises(chrome.OpError) as e:
            c.call("Nope.never", timeout=0.4)
        assert e.value.code == "timeout" and time.time() - t0 < 2.0
        assert c.call("Browser.getVersion")["product"] == "Chrome/999"  # the stream is still in step


def test_no_chrome_is_unavailable():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(chrome.OpError) as e:
        chrome.CDP(ports=[port])
    assert e.value.code == "unavailable" and str(port) in e.value.message


def test_user_tabs_are_ordered_by_last_use_and_internal_pages_left_out(fake):
    sb = ScriptedBrowser([
        {"targetId": "A", "title": "Orders", "url": "http://supplier.test/orders"},
        {"targetId": "B", "title": "DevTools", "url": "devtools://devtools/inspector.html"},
        {"targetId": "C", "title": "Tab search", "url": "chrome://tab-search.top-chrome/"},
        {"targetId": "D", "title": "Invoices", "url": "http://supplier.test/invoices", "visible": True},
        {"targetId": "E", "title": "worker", "url": "http://x/", "type": "service_worker"},
    ])
    f = fake(sb)
    f.targets = [{"id": "D"}, {"id": "A"}, {"id": "B"}]  # /json/list: most recently used first
    with chrome.CDP(ports=[f.port]) as c:
        assert [t["targetId"] for t in chrome.page_targets(c)] == ["D", "A"]
        page = chrome.active_page(c)
        assert page.tid == "D" and not page.blocked


def test_the_shown_tab_is_the_visible_one_and_a_blocked_tab_is_flagged(fake):
    sb = ScriptedBrowser([
        {"targetId": "A", "title": "Orders", "url": "http://a/", "visible": False},
        {"targetId": "B", "title": "Invoices", "url": "http://b/", "visible": True},
    ])
    f = fake(sb)
    f.targets = [{"id": "A"}, {"id": "B"}]
    with chrome.CDP(ports=[f.port]) as c:
        assert chrome.active_page(c).tid == "B"
    sb.blocked = {"A"}
    sb.tabs[0]["visible"], sb.tabs[1]["visible"] = True, False
    with chrome.CDP(ports=[f.port]) as c:
        p = chrome.active_page(c)
        assert p.tid == "A" and p.blocked  # a dialog box keeps the page from answering


def test_a_blocked_tab_wins_over_another_window_when_a_dialog_was_seen_on_it(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(chrome, "_STATE_PATH", str(tmp_path / "state.json"))
    sb = ScriptedBrowser([
        {"targetId": "A", "title": "Orders", "url": "http://a/", "visible": True},
        {"targetId": "B", "title": "Invoices", "url": "http://b/", "visible": True},
    ], blocked={"A"})
    f = fake(sb)
    f.targets = [{"id": "A"}, {"id": "B"}]
    with chrome.CDP(ports=[f.port]) as c:
        assert chrome.active_page(c).tid == "B"  # no dialog on record: the answering window in front
    chrome._set_dialog_state({"target": "A", "type": "confirm"})
    with chrome.CDP(ports=[f.port]) as c:
        p = chrome.active_page(c)
        assert p.tid == "A" and p.blocked


@pytest.fixture()
def port_env(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("CUW_CHROME_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(chrome, "_STATE_PATH", str(tmp_path / "state.json"))

    def use(sb, order):
        f = fake(sb)
        f.targets = [{"id": i} for i in order]
        monkeypatch.setenv("CUW_CHROME_PORT", str(f.port))
        return f

    return use


def test_tab_switch_close_and_refusals_through_run(port_env):
    sb = ScriptedBrowser([
        {"targetId": "A", "title": "Orders - Supplier", "url": "http://supplier.test/orders", "visible": True},
        {"targetId": "B", "title": "Invoices - Supplier", "url": "http://supplier.test/invoices"},
        {"targetId": "C", "title": "Invoices - CRM", "url": "http://crm.test/invoices"},
    ])
    port_env(sb, ["A", "B", "C"])
    r = json.loads(chrome.run({"op": "chrome.tab", "args": {"action": "switch", "tab": "orders"}}))
    assert r["ok"] and r["receipt"]["summary"] == "switched to the tab 'orders'" and sb.activated == ["A"]
    r = json.loads(chrome.run({"op": "chrome.tab", "args": {"action": "switch", "tab": "Invoices"}}))
    assert not r["ok"] and r["error"]["code"] == "ambiguous" and "more than one open tab" in r["error"]["message"] and "2" not in r["error"]["message"]
    r = json.loads(chrome.run({"op": "chrome.tab", "args": {"action": "switch", "tab": "crm.test"}}))
    assert r["ok"] and sb.activated[-1] == "C"
    r = json.loads(chrome.run({"op": "chrome.tab", "args": {"action": "close", "tab": "Invoices - CRM"}}))
    assert r["ok"] and sb.closed == ["C"]
    r = json.loads(chrome.run({"op": "chrome.tab", "args": {"action": "switch", "tab": "Weather"}}))
    assert r["error"]["code"] == "not_found"
    r = json.loads(chrome.run({"op": "chrome.tab", "args": {"action": "dance"}}))
    assert r["error"]["code"] == "bad_argument" and r["effect"] == "none"
    sb.tabs = sb.tabs[:1]
    r = json.loads(chrome.run({"op": "chrome.tab", "args": {"action": "close"}}))
    assert not r["ok"] and "last open tab" in r["error"]["message"]


def test_a_blocked_page_refuses_page_ops_until_the_dialog_is_answered(port_env):
    sb = ScriptedBrowser([{"targetId": "A", "title": "Shop", "url": "http://shop.test/", "visible": True}], blocked={"A"})
    port_env(sb, ["A"])
    r = json.loads(chrome.run({"op": "chrome.scroll", "args": {"to": "page_down"}}))
    assert r["error"]["code"] == "app_error" and r["error"]["reason"] == "dialog_open"
    assert "OK or Cancel" in r["error"]["message"]
    r = json.loads(chrome.run({"op": "chrome.click", "args": {"target": "Add to cart"}}))
    assert r["error"]["reason"] == "dialog_open"


def test_ping_and_unknown_ops(port_env):
    port_env(ScriptedBrowser([]), [])
    r = json.loads(chrome.run({"op": "chrome.ping"}))
    assert r["ok"] and r["receipt"]["ok"] and r["receipt"]["browser"] == "Chrome/999.0.0.0"
    r = json.loads(chrome.run({"op": "chrome.fly"}))
    assert not r["ok"] and r["error"]["code"] == "bad_argument"
    r = json.loads(chrome.run({"op": "chrome.open_url", "args": {"url": "find me the cheapest mugs"}}))
    assert r["error"]["code"] == "bad_argument" and "not a web address" in r["error"]["message"]


def test_no_tab_at_all(port_env):
    port_env(ScriptedBrowser([]), [])
    r = json.loads(chrome.run({"op": "chrome.scroll", "args": {"to": "top"}}))
    assert r["error"]["code"] == "not_found" and "no open tab" in r["error"]["message"]


# == joining core.py
def test_ops_join_core_with_the_tool_parameters(world_root):
    import core
    core.load_apps()
    tools = {t["name"]: t for t in json.loads((world_root / "tools/apps/chrome/agent/tools.json").read_text())["tools"]}
    specs = {s[0]: s for s in chrome.OP_SPECS}
    assert set(specs) == set(chrome.OPS)
    for name, cls, req, opt, internal in chrome.OP_SPECS:
        row = core.DEFAULT.ops[name].row()
        assert (row["class"], row["args"], row["optional"], row["internal"]) == (cls, req, opt, internal)
    for tname, t in tools.items():
        op = "chrome." + tname[len("chrome_"):]
        _, cls, req, opt, internal = specs[op]
        assert not internal
        assert set(t["parameters"]["properties"]) == set(req) | set(opt), tname
        assert set(req) <= set(t["parameters"]["required"]), tname
    assert {"chrome.locate", "chrome.snapshot"} <= set(core.DEFAULT.ops)


def test_core_reports_chrome_errors_with_its_codes(monkeypatch, tmp_path):
    import core
    d = core.Dispatcher(autoload=False, lock_path=str(tmp_path / "lock"))

    def boom(a):
        raise chrome.OpError("nothing on the page matches 'Buy'", "not_found")

    d.op("chrome.click", "mutating", args=["target"], optional=["near", "occurrence"])(boom)
    r = d.handle({"op": "chrome.click", "args": {"target": "Buy"}})
    assert r["status"] == "failed" and r["error"] == {"code": "not_found", "message": "nothing on the page matches 'Buy'"}
    assert r["effect"] == "none"


def test_register_into_a_plain_table():
    table = chrome.register({})
    assert set(table) == set(chrome.OPS) and all(callable(v) for v in table.values())


def test_an_unreachable_site_is_named_as_such():
    """open_url's failure context: a name or connection error says the site can't be reached; an
 aborted load (a download) is not one."""
    assert chrome._unreachable_note("net::ERR_NAME_NOT_RESOLVED") == \
        "the site can't be reached: its address was not found (ERR_NAME_NOT_RESOLVED)"
    assert "the connection failed (ERR_CONNECTION_REFUSED)" in chrome._unreachable_note("net::ERR_CONNECTION_REFUSED")
    assert "did not answer" in chrome._unreachable_note(chrome._NO_ANSWER)
    assert chrome._unreachable_note("net::ERR_ABORTED") is None and chrome._unreachable_note(None) is None
