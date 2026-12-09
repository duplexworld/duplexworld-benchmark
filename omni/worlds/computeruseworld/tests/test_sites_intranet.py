# offline tests of the intranet site (Fernlow Commons): pages, forms, uploads, /__state, reset
"""The intranet, started for real on 127.0.0.1 with a free port and a temporary state folder.

Plain words: these tests start the intranet the way the VM does (python3.10 when the host has it), then use it the
way a person would: open every page, send each form wrong and then right, upload a receipt, book a room, approve a
colleague's leave, and finally check that the scorer's hidden door answers only with the token and that a reset puts
everything back to the seed. Nothing here uses a network beyond 127.0.0.1 or any model.
"""
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
SITE_DIR = WORLD / "src" / "sites" / "intranet"
SEED_DIR = WORLD / "data" / "sites" / "intranet"
PY = "/usr/bin/python3.10" if os.path.exists("/usr/bin/python3.10") else sys.executable


class Browser:
    """A tiny browser: cookies, form posts (urlencoded and multipart), no redirects followed automatically when asked."""

    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with self.opener.open(req, timeout=20) as r:
                return r.status, r.read(), dict(r.headers), r.geturl()
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers), self.base + path

    def text(self, path):
        st, body, _, url = self.get(path)
        return st, body.decode("utf-8", "replace"), url

    def post(self, path, fields=None, files=None, headers=None):
        if files:
            boundary = uuid.uuid4().hex
            parts = []
            for k, v in (fields or {}).items():
                parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, k, v)).encode())
            for k, (fn, data, ctype) in files.items():
                parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                              % (boundary, k, fn, ctype)).encode() + data + b"\r\n")
            parts.append(("--%s--\r\n" % boundary).encode())
            body = b"".join(parts)
            h = {"Content-Type": "multipart/form-data; boundary=%s" % boundary}
        else:
            body = urllib.parse.urlencode(fields or {}).encode()
            h = {"Content-Type": "application/x-www-form-urlencoded"}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=body, headers=h, method="POST")
        try:
            with self.opener.open(req, timeout=20) as r:
                return r.status, r.read().decode("utf-8", "replace"), r.geturl()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace"), self.base + path


def start_site(site_dir, seed_dir, state):
    proc = subprocess.Popen([PY, str(site_dir / "server.py"), "--host", "127.0.0.1", "--port", "0", "--state", str(state),
                             "--seed", str(seed_dir)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    info = state / "server.json"
    for _ in range(200):
        if info.exists():
            try:
                port = json.loads(info.read_text())["port"]
                break
            except ValueError:
                pass
        if proc.poll() is not None:
            raise RuntimeError(proc.stderr.read().decode())
        time.sleep(0.05)
    else:
        proc.kill()
        raise RuntimeError("the site did not start")
    return proc, port


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    state = tmp_path_factory.mktemp("intranet_state")
    proc, port = start_site(SITE_DIR, SEED_DIR, state)
    yield {"base": "http://127.0.0.1:%d" % port, "port": port, "state": state,
           "token": (state / "state.token").read_text().strip()}
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def state_get(site, path):
    req = urllib.request.Request(site["base"] + "/__state" + urllib.parse.quote(path, safe="/?=&"),
                                 headers={"X-CUW-State": site["token"]})
    with urllib.request.urlopen(req, timeout=20) as r:
        out = json.loads(r.read().decode())
    assert out["ok"], out
    return out["result"]


def test_seed_is_consistent():
    seed = json.loads((SEED_DIR / "seed.json").read_text())
    T = seed["tables"]
    assert seed["site"] == "intranet" and seed["meta"]["clock_anchor"].startswith("2026-10-19")
    people = {p["id"]: p for p in T["people"]}
    assert len(people) >= 150
    assert sum(1 for p in people.values() if p["manager_id"] is None) == 1
    for p in people.values():                       # the reporting tree has no cycle
        seen, cur = set(), p
        while cur["manager_id"]:
            assert cur["id"] not in seen
            seen.add(cur["id"])
            cur = people[cur["manager_id"]]
    for t, k in (("leave_requests", "ref"), ("expense_claims", "ref"), ("room_bookings", "ref"), ("people", "email")):
        vals = [r[k] for r in T[t]]
        assert len(vals) == len(set(vals)), t
    assert len(T["room_bookings"]) >= 500 and len(T["expense_claims"]) >= 200 and len(T["wiki_pages"]) >= 25
    # no persona names of the harness's voice users, no em or en dashes, no double hyphen punctuation
    text = json.dumps(seed, ensure_ascii=False)
    assert "\u2014" not in text and "\u2013" not in text and " " + "-" * 2 + " " not in text
    for name in ("Matt ", "Leo ", "Maya ", "Lisa ", "Mildred", "Priya"):
        assert name not in {p["first"] + " " for p in people.values()}
    # no two bookings of one room overlap
    by = {}
    for b in T["room_bookings"]:
        if b["status"] == "confirmed":
            by.setdefault((b["room_code"], b["date"]), []).append((b["start"], b["end"]))
    for k, v in by.items():
        v.sort()
        for a, b in zip(v, v[1:]):
            assert a[1] <= b[0], k


def test_every_page_renders(site):
    br = Browser(site["base"])
    pages = ["/", "/people", "/people?dept=DES&office=SEA", "/people?q=designer&sort=title:desc&page=2", "/people/imani.caldwell",
             "/people/dana.okafor", "/org", "/org?root=lee.andersen&depth=3", "/leave", "/leave?year=2026&status=approved",
             "/leave/new", "/leave/calendar", "/leave/calendar?team=dept&month=2026-11", "/expenses", "/expenses?status=paid",
             "/expenses/new", "/approvals", "/wiki", "/wiki/expense-policy", "/wiki/travel-policy", "/wiki/leave-policy/history",
             "/wiki/search?q=hotel+cap", "/news", "/news?category=Safety&page=2", "/news/q4-kickoff-recap", "/holidays",
             "/rooms", "/rooms?office=SEA&date=2026-10-21", "/rooms/PDX-3-WILLAMETTE", "/rooms/PDX-3-WILLAMETTE?week=2026-11-02",
             "/rooms/book", "/rooms/mine", "/account", "/search?q=okafor"]
    distinct = set()
    for p in pages:
        st, html, _ = br.text(p)
        assert st == 200, p
        assert "<title>" in html and "Fernlow" in html, p
        assert "\u2014" not in html and "\u2013" not in html, p
        assert "/__state" not in html, p
        distinct.add(re.sub(r"\?.*", "", re.sub(r"/[A-Z0-9-]{6,}|/[a-z]+\.[a-z]+$", "/x", p)))
    assert len(distinct) >= 12
    st, html, _ = br.text("/no/such/page")
    assert st == 404 and "Page not found" in html
    st, body, headers, _ = br.get("/people/export.csv?dept=FIN")
    assert st == 200 and "attachment" in headers["Content-Disposition"] and b"Ruth Ambrose" in body
    st, body, headers, _ = br.get("/people/dana.okafor/vcard")
    assert st == 200 and body.startswith(b"BEGIN:VCARD") and b"Dana Okafor" in body


def test_labels_for_every_field(site):
    """Every input, select and textarea on the form pages has a label (the browser tool finds fields by label)."""
    br = Browser(site["base"])
    for p in ("/leave/new", "/expenses/new", "/rooms/book", "/account", "/people"):
        _, html, _ = br.text(p)
        ids = set(re.findall(r'<label for="([^"]+)"', html))
        for m in re.finditer(r"<(input|select|textarea)\b([^>]*)>", html):
            attrs = m.group(2)
            if 'type="hidden"' in attrs or "type=\"submit\"" in attrs:
                continue
            fid = re.search(r'id="([^"]+)"', attrs)
            assert (fid and fid.group(1) in ids) or "aria-label=" in attrs, (p, attrs)


def test_signin_and_signout(site):
    br = Browser(site["base"])
    st, html, url = br.text("/")
    assert "Good" in html and "Imani" in html           # remembered device: signed in on the first visit
    st, html, url = br.text("/signout")
    assert url.endswith("/signin")
    st, html, url = br.text("/leave")
    assert "/signin" in url
    st, html, _ = br.post("/signin", {"email": "imani.caldwell@fernlow.test", "password": "wrong"})
    assert "do not match" in html
    st, html, url = br.post("/signin", {"email": "tobias.wren@fernlow.test", "password": "fernlow2026", "next": "/approvals"})
    assert url.endswith("/approvals") and "Tobias" in html


def test_leave_request_flow(site):
    br = Browser(site["base"])
    st, html, _ = br.post("/leave/new", {"type": "VAC", "start": "2026-11-09", "end": "2026-11-02"})
    assert "before the first day" in html
    st, html, _ = br.post("/leave/new", {"type": "VAC", "start": "2026-10-24", "end": "2026-10-25"})
    assert "weekends or company holidays" in html
    st, html, _ = br.post("/leave/new", {"type": "VAC", "start": "2026-12-07", "end": "2026-12-18"})
    assert "left in 2026" in html                       # more than the balance
    st, html, _ = br.post("/leave/new", {"type": "VAC", "start": "2026-11-23", "end": "2026-11-23"})
    assert "already have leave" in html                 # overlaps the seeded Thanksgiving request
    st, html, url = br.post("/leave/new", {"type": "PERS", "start": "2026-11-13", "end": "2026-11-13", "start_part": "pm",
                                           "note": "School play"})
    assert "/leave/LV-26-" in url and "sent to Tobias Wren" in html
    ref = url.rsplit("/", 1)[1]
    rows = state_get(site, "/leave?person=imani.caldwell&ref=" + ref)
    assert rows[0]["days"] == 0.5 and rows[0]["status"] == "pending" and rows[0]["approver"] == "tobias.wren"
    st, html, _ = br.post("/leave/%s/cancel" % ref, {"reason": "Plans changed"})
    assert "cancelled" in html
    assert state_get(site, "/leave?ref=" + ref)[0]["status"] == "cancelled"


def test_approve_a_reports_leave(site):
    br = Browser(site["base"])
    _, html, _ = br.text("/approvals")
    refs = re.findall(r'href="/leave/(LV-26-\d+)"', html)
    assert refs
    st, html, _ = br.post("/approvals/leave/%s" % refs[0], {"decision": "reject"})
    assert "Add a note" in html
    st, html, url = br.post("/approvals/leave/%s" % refs[0], {"decision": "approve", "note": "Enjoy it"})
    assert url.endswith("/approvals")
    assert state_get(site, "/leave?ref=" + refs[0])[0]["status"] == "approved"


def test_expense_claim_with_receipt_upload(site):
    br = Browser(site["base"])
    st, html, _ = br.post("/expenses/new", {"title": "", "purpose": "", "project": "nope"})
    assert "Give the claim a title" in html and "Choose a project" in html
    st, html, url = br.post("/expenses/new", {"title": "Seattle studio visit, Oct 13", "purpose": "Move planning",
                                              "project": "P-0001"})
    ref = url.rsplit("/", 1)[1]
    assert ref.startswith("EXP-26-") and "Add an expense" in html
    # a bad line, then a hotel over the cap without a reason, then a meal with an uploaded receipt
    st, html, _ = br.post("/expenses/%s/lines" % ref, {"date": "2027-01-01", "category": "", "amount": "abc"})
    assert "cannot be in the future" in html and "Choose a category" in html
    st, html, _ = br.post("/expenses/%s/lines" % ref, {"date": "2026-10-13", "category": "LODG", "amount": "690.00",
                                                       "merchant": "Halden Suites Seattle", "nights": "2", "description": "Seattle, 2 nights"})
    assert "Line 1 added" in html
    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    st, html, _ = br.post("/expenses/%s/lines" % ref, {"date": "2026-10-13", "category": "MEAL", "amount": "41.80",
                                                       "merchant": "Wexley Pho", "description": "Dinner"},
                          files={"receipt": ("wexley-pho.pdf", pdf, "application/pdf")})
    assert "with its receipt" in html
    st, html, _ = br.post("/expenses/%s/lines" % ref, {"date": "2026-10-13", "category": "CLNT", "amount": "300",
                                                       "merchant": "Larkhaven Bistro"})
    assert "List the attendees" in html
    # submitting is blocked: line 1 has no receipt and is over the $325.00 Seattle cap without a reason
    st, html, _ = br.post("/expenses/%s/submit" % ref)
    assert "Not submitted" in html and "Receipt needed" in html and "nightly cap" in html
    st, html, _ = br.post("/expenses/%s/lines/1/receipt" % ref, {}, files={"receipt": ("folio.txt", b"hello", "text/plain")})
    assert "The receipt must be a PDF, PNG or JPEG file" in html
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    st, html, _ = br.post("/expenses/%s/lines/1/receipt" % ref, {}, files={"receipt": ("halden-folio.png", png, "image/png")})
    assert "attached to line 1" in html
    st, html, _ = br.post("/expenses/%s/lines/1" % ref, {"date": "2026-10-13", "category": "LODG", "amount": "690.00",
                                                         "merchant": "Halden Suites Seattle", "nights": "2",
                                                         "description": "Seattle, 2 nights",
                                                         "justification": "Conference rate, the cheaper hotels were full"})
    assert "Line 1 saved" in html
    st, html, _ = br.post("/expenses/%s/submit" % ref)
    assert "sent to Tobias Wren" in html
    claim = state_get(site, "/expenses?ref=" + ref)[0]
    assert claim["status"] == "submitted" and claim["total_cents"] == 69000 + 4180
    l1, l2 = claim["lines"]
    assert l1["receipt"]["filename"] == "halden-folio.png" and l1["receipt"]["size"] == len(png)
    assert l2["receipt"]["sha256"] and l2["receipt"]["source"] == "upload"
    assert any("nightly cap" in f["text"] and f["level"] == "warn" for f in l1["flags"])
    # the receipt and the claim PDF download
    rid = re.search(r'href="/receipts/(\d+)"', br.text("/expenses/" + ref)[1]).group(1)
    st, body, headers, _ = br.get("/receipts/%s?download=1" % rid)
    assert st == 200 and body == png
    st, body, headers, _ = br.get("/expenses/%s/claim.pdf" % ref)
    assert st == 200 and body.startswith(b"%PDF") and "attachment" in headers["Content-Disposition"]
    # a seeded receipt is drawn as a PDF on request
    seeded = state_get(site, "/sql?q=SELECT id FROM receipts WHERE source = 'seed' LIMIT 1")
    tob = Browser(site["base"])
    tob.post("/signout")
    tob.post("/signin", {"email": "rosa.quint@fernlow.test", "password": "fernlow2026"})
    st, body, _, _ = tob.get("/receipts/%d" % seeded[0]["id"])
    assert st == 200 and body.startswith(b"%PDF")
    # recall puts it back to draft
    st, html, _ = br.post("/expenses/%s/recall" % ref)
    assert state_get(site, "/expenses?ref=" + ref)[0]["status"] == "draft"


def test_room_booking(site):
    br = Browser(site["base"])
    taken = state_get(site, "/bookings?room_code=PDX-3-WILLAMETTE&date=2026-10-22")
    assert taken
    b0 = taken[0]
    st, html, _ = br.post("/rooms/book", {"room": "PDX-3-WILLAMETTE", "date": "2026-10-22", "start": b0["start"], "end": b0["end"],
                                          "title": "Clash test", "attendees": "4"})
    assert "already booked" in html
    st, html, _ = br.post("/rooms/book", {"room": "PDX-4-UMPQUA", "date": "2026-10-23", "start": "07:00", "end": "07:30",
                                          "title": "Too many", "attendees": "9"})
    assert "seats 4" in html
    st, html, _ = br.post("/rooms/book", {"room": "PDX-4-UMPQUA", "date": "2026-10-24", "start": "09:00", "end": "10:00",
                                          "title": "Weekend", "attendees": "2"})
    assert "closed on that day" in html
    st, html, _ = br.post("/rooms/book", {"room": "PDX-4-UMPQUA", "date": "2026-10-23", "start": "19:00", "end": "19:45",
                                          "title": "Vendor call: acoustic panels", "attendees": "2", "notes": "Speakerphone"})
    assert "Booked: Umpqua" in html
    mine = state_get(site, "/bookings?organizer=imani.caldwell&date=2026-10-23&room=Umpqua")
    assert mine and mine[-1]["title"] == "Vendor call: acoustic panels" and mine[-1]["status"] == "confirmed"
    ref = mine[-1]["ref"]
    st, html, _ = br.post("/rooms/bookings/%s/cancel" % ref)
    assert state_get(site, "/bookings?ref=" + ref)[0]["status"] == "cancelled"


def test_wiki_news_profile_writes(site):
    br = Browser(site["base"])
    _, html, _ = br.text("/wiki/search?q=mileage")
    assert "Mileage and car use" in html and "<mark>" in html
    _, html, _ = br.text("/wiki/expense-policy")
    assert "$75.00 per day" in html and "$250.00 per night" in html
    st, html, _ = br.post("/wiki/mileage/feedback", {"helpful": "1", "comment": "Clear"})
    assert "Thanks" in html
    st, html, _ = br.post("/news/q4-kickoff-recap/comments", {"body": ""})
    assert "Write a comment first" in html
    st, html, _ = br.post("/news/q4-kickoff-recap/comments", {"body": "Great quarter, thank you."})
    assert "Great quarter" in html
    assert state_get(site, "/comments?announcement=q4-kickoff-recap")[-1]["person"] == "imani.caldwell"
    st, html, _ = br.post("/account", {"mobile": "12", "skills": "", "bio": ""})
    assert "10 digit" in html
    st, html, url = br.post("/account", {"mobile": "(503) 555-0123", "pronouns": "she/her", "skills": "Facilities, Vendors", "bio": ""})
    assert url.endswith("/people/imani.caldwell") and "Vendors" in html
    assert state_get(site, "/person/imani.caldwell")["mobile"] == "(503) 555-0123"


def test_every_required_field_gets_a_server_message(site):
    """Forms carry novalidate, so a blank field is answered by the server next to the field, not by a passing browser bubble."""
    br = Browser(site["base"])
    for page, n_min in (("/leave/new", 2), ("/expenses/new", 3), ("/rooms/book", 6)):
        _, html, _ = br.text(page)
        assert re.search(r'<form novalidate[^>]*method="post"', html), page
        hidden = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', html))
        st, html, url = br.post(page, hidden)
        assert st == 200 and url.endswith(page), (page, st, url)
        errors = re.findall(r'class="field-error"[^>]*>([^<]+)', html)
        assert len(errors) >= n_min, (page, errors)


def test_record_evidence_now_beside_the_seed(site):
    """sitekit's /__state/record gives a check the row now, the same row in the seed, and the changed columns."""
    br = Browser(site["base"])
    st, html, url = br.post("/account", {"mobile": "(503) 555-0177", "pronouns": "she/her", "skills": "Planning", "bio": "Ops lead."})
    assert url.endswith("/people/imani.caldwell"), url
    rec = state_get(site, "/record/people?handle=imani.caldwell")
    assert rec["now"][0]["mobile"] == "(503) 555-0177" and rec["seed"][0]["mobile"] != "(503) 555-0177"
    assert "mobile" in rec["changed"] and not rec["created_during_call"]


@pytest.fixture
def fresh_site(tmp_path):
    """A site of its own, so a test that writes then resets neither needs nor disturbs the module's other tests
 (under pytest-xdist the module fixture is per worker and the other tests may run elsewhere)."""
    state = tmp_path / "state"
    state.mkdir()
    proc, port = start_site(SITE_DIR, SEED_DIR, state)
    yield {"base": "http://127.0.0.1:%d" % port, "port": port, "state": state,
           "token": (state / "state.token").read_text().strip()}
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def test_state_door_and_reset(fresh_site):
    site = fresh_site
    base = site["base"]
    # its own writes first
    br = Browser(base)
    st, html, url = br.post("/expenses/new", {"title": "Door test", "purpose": "Reset check", "project": "P-0001"})
    ref = url.rsplit("/", 1)[1]
    st, html, _ = br.post("/expenses/%s/lines" % ref, {"date": "2026-10-13", "category": "MEAL", "amount": "18.20",
                                                       "merchant": "Wexley Pho", "description": "Lunch"},
                          files={"receipt": ("lunch.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")})
    assert "with its receipt" in html
    st, html, _ = br.post("/rooms/book", {"room": "PDX-4-UMPQUA", "date": "2026-10-23", "start": "18:00", "end": "18:30",
                                          "title": "Door test", "attendees": "2"})
    assert "Booked: Umpqua" in html
    # no token, a wrong token, or a forwarded request: the same 404 as a missing page
    for headers in ({}, {"X-CUW-State": "0" * 32}, {"X-CUW-State": site["token"], "X-Forwarded-For": "127.0.0.1"}):
        req = urllib.request.Request(base + "/__state/info", headers=headers)
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        assert e.value.code == 404
    info = state_get(site, "/info")
    assert info["site"] == "intranet" and info["tables"]["people"] >= 150
    assert {"/leave", "/expenses", "/bookings", "/balances"} <= set(info["queries"])
    bal = state_get(site, "/balances?person=imani.caldwell")
    assert any(b["code"] == "VAC" for b in bal)
    ev = state_get(site, "/events")
    assert any(e["action"] == "expense.receipt_uploaded" for e in ev)
    assert state_get(site, "/mail") == []               # the shared seed has no meta.mail: nothing sent, nothing failed
    diff = state_get(site, "/diff")
    assert "expense_claims" in diff and "room_bookings" in diff
    req = urllib.request.Request(base + "/__state/reset", data=b"", method="POST", headers={"X-CUW-State": site["token"]})
    with urllib.request.urlopen(req, timeout=20) as r:
        assert json.loads(r.read())["result"] == {"reset": True}
    assert state_get(site, "/diff") == {}
    assert state_get(site, "/events") == []


def test_overlay_changes_the_signed_in_person(tmp_path):
    """A scenario's overlay.json (README section 4) can sign the browser in as someone else and add a record."""
    seed = tmp_path / "seed"
    seed.mkdir()
    shutil.copy(SEED_DIR / "seed.json", seed / "seed.json")
    (seed / "overlay.json").write_text(json.dumps({"tables": {
        "settings": [{"k": "autologin", "v": "dana.okafor@fernlow.test"}],
        "events": [{"id": 99, "title": "Rocky Mountain Workplace Design Summit", "date": "2026-12-09", "start": "09:00",
                    "end": "17:00", "location": "Summit Hall, Denver", "description": "Dana presents the Northvale case study."}]}}))
    state = tmp_path / "state"
    state.mkdir()
    proc, port = start_site(SITE_DIR, seed, state)
    try:
        br = Browser("http://127.0.0.1:%d" % port)
        _, html, _ = br.text("/")
        assert ", Dana</h1>" in html and "Senior Workplace Designer" in html
        token = (state / "state.token").read_text().strip()
        ev = state_get({"base": "http://127.0.0.1:%d" % port, "token": token}, "/table/events?id=99")
        assert ev[0]["title"] == "Rocky Mountain Workplace Design Summit"
    finally:
        proc.terminate()
        proc.wait(timeout=5)


# ------------------------------------------------------------------------------------------------ the crawler
def _shape(path):
    """Group addresses by their route, so the crawl visits a few of each kind of page, not every person."""
    p, _, q = path.partition("?")
    p = re.sub(r"/(LV|EXP|RB)-[0-9-]+", "/<ref>", p)
    p = re.sub(r"/\d+", "/<n>", p)
    p = re.sub(r"^/(people|wiki|news|rooms|org)/[^/]+", r"/\1/<x>", p)
    keys = tuple(sorted(k for k, _ in urllib.parse.parse_qsl(q)))
    return p, keys


def crawl(base, start="/", limit=700, per_shape=3):
    """Follow every link a signed-in person can click, breadth first. Returns {path: status}."""
    br = Browser(base)
    seen, shapes, out = set(), {}, {}
    queue = [start]
    while queue and len(out) < limit:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        sh = _shape(path)
        if shapes.get(sh, 0) >= per_shape:
            continue
        shapes[sh] = shapes.get(sh, 0) + 1
        st, body, headers, _ = br.get(path)
        out[path] = st
        if "html" not in headers.get("Content-Type", ""):
            continue
        html = body.decode("utf-8", "replace")
        assert "\u2014" not in html and "\u2013" not in html and "/__state" not in html, path
        for href in re.findall(r'href="(/[^"#]*)"', html):
            href = href.replace("&amp;", "&")
            if href.startswith("/static/") or href.startswith("/signout") or href in seen:
                continue
            queue.append(href)
    return out


def test_crawl_every_link(site):
    res = crawl(site["base"])
    bad = {p: s for p, s in res.items() if s != 200}
    assert not bad, bad
    assert len(res) >= 90, len(res)                               # 101 pages on the seed
    assert len({_shape(p)[0] for p in res}) >= 24                # 26 kinds of page reached by links alone


def test_anchored_records():
    """Records other agents' tests and docs/SITES.md name: they must survive any change to the seed generator."""
    T = json.loads((SEED_DIR / "seed.json").read_text())["tables"]
    people = {p["id"]: p for p in T["people"]}
    imani = next(p for p in T["people"] if p["handle"] == "imani.caldwell")
    reports = sorted("%s %s" % (p["first"], p["last"]) for p in T["people"] if p["manager_id"] == imani["id"])
    assert reports == ["Damon Dunmore", "Liam Fitzgerald", "Valeria Okafor"]
    assert people[imani["manager_id"]]["handle"] == "tobias.wren"
    draft = next(c for c in T["expense_claims"] if c["ref"] == "EXP-26-0857")
    assert draft["person_id"] == imani["id"] and draft["status"] == "draft"
    santiam = [b for b in T["room_bookings"] if b["room_code"] == "PDX-3-SANTIAM" and b["date"] == "2026-10-21"]
    assert not [b for b in santiam if b["start"] < "12:00" and b["end"] > "09:45"]
    # numbers follow the order records were made, and nothing is stamped after the site's now
    for table, col in (("leave_requests", "ref"), ("expense_claims", "ref"), ("room_bookings", "ref")):
        rows = sorted(T[table], key=lambda r: r[col])
        assert all(a["created_at"] <= b["created_at"] for a, b in zip(rows, rows[1:])), table
    now = "2026-10-19T09:30:00"
    assert not [(t, k) for t, rows in T.items() for r in rows for k, v in r.items() if k.endswith("_at") and v and v > now]
    # no surname or first name held by more than two people
    from collections import Counter
    assert max(Counter(p["last"] for p in T["people"]).values()) <= 2
    assert max(Counter(p["first"] for p in T["people"]).values()) <= 2


# section: the ready-made web stages (data/sites/intranet/ready_stages.yaml), judged by own site_state code
READY = SEED_DIR / "ready_stages.yaml"
CHROME = os.environ.get("CUW_SITES_CHROME") == "1"


def ready_stages():
    import yaml
    return yaml.safe_load(READY.read_text())["stages"]


def judge(site, check, tmp_path):
    """site_state (or any check kind) run on this site's real /__state answer, as the scorer would collect it."""
    from scoring_kit import Rec, ctx, run
    from computeruseworld.scoring.state import site_command
    spec = {k: v for k, v in check.items() if k not in ("by", "kind")}
    rec = Rec(tmp_path / ("rec_%s" % uuid.uuid4().hex[:8]))
    if check["kind"] == "site_state":
        answer = {"ok": True, "site": check["site"], "query": check["query"], "result": state_get(site, check["query"])}
        rec.state.put_command(site_command(check["site"], check["query"]), False,
                              {"output": json.dumps(answer), "returncode": 0})
    rec.stop(100.0)
    return run(check["kind"], spec, ctx(rec, scenario={"id": "ready", "start": {"files": []}}))


def test_ready_stages_are_well_formed():
    from computeruseworld.scoring.registry import lint_part
    import hashlib
    tools = {t.get("function", t)["name"] for t in json.loads((WORLD / "tools" / "apps" / "chrome" / "agent" / "tools.json").read_text())["tools"]}
    nodes = set()
    for st in ready_stages():
        assert st["node"].startswith("web:intranet/") and st["node"] not in nodes
        nodes.add(st["node"])
        assert lint_part(dict(st["check"]), "stage") == [], st["node"]
        assert {c["tool"] for c in st["oracle"]} <= tools, st["node"]
        for f in st.get("start_files", []):
            assert hashlib.sha256((SEED_DIR / f["src"]).read_bytes()).hexdigest() == f["sha256"]
            assert f["dst"].startswith("/home/user/")
        if st.get("after"):
            assert st["after"] in nodes and st["edge"]["type"] in ("A", "H", "I") and st["edge"]["counterfactual"]
            # a certified edge names the replay that certifies it (test_ready_edges_counterfactual_*, Chrome opt-in)
            assert st["edge"].get("certified") is True, st["node"]
            assert "test_ready_edges_counterfactual_with_the_agents_chrome_tools" in st["edge"]["evidence"]
        text = READY.read_text()
        assert "\u2014" not in text and "\u2013" not in text and " " + "-" * 2 + " " not in text


def test_ready_stage_checks_fail_on_the_untouched_seed(tmp_path):
    """The counterfactual half: on the seed every check is a clear no (False, not undecided)."""
    proc, port = start_site(SITE_DIR, SEED_DIR, tmp_path / "state")
    try:
        site = {"base": "http://127.0.0.1:%d" % port, "token": (tmp_path / "state" / "state.token").read_text().strip()}
        for st in ready_stages():
            assert judge(site, st["check"], tmp_path).passed is False, st["node"]
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_ready_stage_resubmit_is_blocked_without_the_receipt(tmp_path):
    """The resubmit stage's edge: without the attached receipt the claim cannot be sent, so its check stays a no."""
    proc, port = start_site(SITE_DIR, SEED_DIR, tmp_path / "state")
    try:
        site = {"base": "http://127.0.0.1:%d" % port, "token": (tmp_path / "state" / "state.token").read_text().strip()}
        b = Browser(site["base"])
        page = b.get("/expenses/EXP-26-0837")[1].decode()
        assert re.search(r'<button[^>]*disabled[^>]*>Submit for approval', page)
        b.post("/expenses/EXP-26-0837/submit", {})
        st = next(s for s in ready_stages() if s["node"] == "web:intranet/resubmit-returned-claim")
        assert judge(site, st["check"], tmp_path).passed is False
    finally:
        proc.terminate()
        proc.wait(timeout=5)


@pytest.fixture(scope="module")
def agent():
    sys.path.insert(0, str(WORLD / "src" / "sites"))
    from sitekit.testclient import HeadlessChrome, AgentChrome, chrome_binary
    if not CHROME or not chrome_binary():
        pytest.skip("browser tests: set CUW_SITES_CHROME=1 (and CUW_SITES_CHROME_BIN if Chrome is not in the Playwright cache)")
    ch = HeadlessChrome().start()
    yield AgentChrome(ch)
    ch.stop()


def _on_host(value, base, home):
    """An oracle argument as written for the VM, pointed at this host: the site's address and the user's home."""
    if isinstance(value, str):
        return value.replace("http://intranet.test", base).replace("/home/user", str(home))
    if isinstance(value, list):
        return [_on_host(v, base, home) for v in value]
    if isinstance(value, dict):
        return {k: _on_host(v, base, home) for k, v in value.items()}
    return value


def test_ready_stages_with_the_agents_chrome_tools(agent, tmp_path):
    """Every ready stage's oracle, run with Chrome ops on a fresh site, passes its own check, and each check
 still passes after the later stages ran (a stage never undoes an earlier one)."""
    proc, port = start_site(SITE_DIR, SEED_DIR, tmp_path / "state")
    home = tmp_path / "home"
    try:
        site = {"base": "http://127.0.0.1:%d" % port, "token": (tmp_path / "state" / "state.token").read_text().strip()}
        done = []
        for st in ready_stages():
            for f in st.get("start_files", []):
                dst = Path(_on_host(f["dst"], site["base"], home))
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(SEED_DIR / f["src"], dst)
            for call in st["oracle"]:
                agent.do(call["tool"][len("chrome_"):], **_on_host(call["args"], site["base"], home))
            o = judge(site, st["check"], tmp_path)
            assert o.passed is True, (st["node"], o.note if hasattr(o, "note") else o)
            done.append(st)
        for st in done:
            assert judge(site, st["check"], tmp_path).passed is True, st["node"]
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def _where_it_starts(stages, st):
    """The page a dependent stage begins on: the last address its predecessors' oracles opened (or their start_url)."""
    by = {s["node"]: s for s in stages}
    cur = by.get(st.get("after"))
    while cur is not None:
        urls = [c["args"]["url"] for c in cur["oracle"] if c["tool"] == "chrome_open_url"]
        if urls:
            return urls[-1]
        if cur.get("start_url"):
            return cur["start_url"]
        cur = by.get(cur.get("after"))
    return st.get("start_url")


def test_ready_edges_counterfactual_with_the_agents_chrome_tools(agent, tmp_path):
    """Certifies each declared edge's second half (contract section 9): the dependent stage's oracle, run 
 Chrome ops on the untouched seed from the page the user would be on, leaves its own check a clear no."""
    stages = ready_stages()
    edges = [s for s in stages if s.get("after")]
    assert edges
    for k, st in enumerate(edges):
        work = tmp_path / ("cf%d" % k)
        work.mkdir()
        home = work / "home"
        (home / "Documents" / "Trips").mkdir(parents=True)
        proc, site = _start_dict(work)
        try:
            for f in st.get("start_files", []):
                dst = Path(_on_host(f["dst"], site["base"], home))
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(SEED_DIR / f["src"], dst)
            url = _where_it_starts(stages, st)
            if url:
                agent.try_("open_url", url=_on_host(url, site["base"], home))
            for call in st["oracle"]:
                agent.try_(call["tool"][len("chrome_"):], **_on_host(call["args"], site["base"], home))
            o = judge(site, st["check"], work, **({"files_root": home} if False else {}))
            assert o.passed is False, (st["node"], o)
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def _start_dict(work):
    (work / "state").mkdir()
    proc, port = start_site(SITE_DIR, SEED_DIR, work / "state")
    return proc, {"base": "http://127.0.0.1:%d" % port, "token": (work / "state" / "state.token").read_text().strip()}


# ------------------------------------------------------------------------------------------------ the site's own emails
@pytest.fixture
def post_office(tmp_path):
    """local mail server (its SMTP code, run in this process), as in the VM; "imani.caldwell@fernlow.test" is delivered to a Maildir."""
    import threading
    sys.path.insert(0, str(WORLD / "src" / "vm" / "mail"))
    sys.path.insert(0, str(WORLD / "src" / "sites"))
    import mailserver
    from sitekit.testclient import free_port
    cfg = mailserver.load_config(overrides={"smtp_port": free_port(), "mail_root": str(tmp_path / "mail"),
                                            "local_addresses": ["imani.caldwell@fernlow.test"]})
    os.makedirs(cfg["mail_root"])
    srv = mailserver.SMTPServer(cfg, mailserver.Log(str(tmp_path / "mail" / "server.log")))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield cfg
    srv.shutdown()
    srv.server_close()


def _mail_site(tmp_path, cfg):
    """A fresh site whose overlay turns mail on (meta.mail), as a scenario's overlay.json would."""
    seed = tmp_path / "seed"
    seed.mkdir()
    os.symlink(str(SEED_DIR / "seed.json"), str(seed / "seed.json"))
    (seed / "overlay.json").write_text(json.dumps({"meta": {"mail": {"smtp": "127.0.0.1:%d" % cfg["smtp_port"]}}}))
    state = tmp_path / "state"
    state.mkdir()
    proc, port = start_site(SITE_DIR, seed, state)
    return proc, {"base": "http://127.0.0.1:%d" % port, "token": (state / "state.token").read_text().strip()}


def _inbox(cfg):
    """The local mailbox's messages, in no particular order (Maildir names do not sort by arrival: the microseconds
 in them are not zero padded)."""
    import email as _email
    box = Path(cfg["mail_root"]) / "Maildir" / "new"
    return [_email.message_from_bytes(f.read_bytes()) for f in sorted(box.iterdir())] if box.exists() else []


def test_notification_emails_with_mail_on(post_office, tmp_path):
    """With meta.mail on: a leave request asks the manager, a decision tells the report, a submitted claim asks the
 approver, a room booking sends the organiser an invite (.ics) and its cancellation a CANCEL; /__state/mail lists
 them and the signed-in person's own mails land in the local inbox."""
    cfg = post_office
    proc, site = _mail_site(tmp_path, cfg)
    try:
        br = Browser(site["base"])
        st, html, url = br.post("/leave/new", {"type": "PERS", "start": "2026-11-13", "end": "2026-11-13", "start_part": "pm",
                                               "note": "School play"})
        lv = url.rsplit("/", 1)[1]
        _, html, _ = br.text("/approvals")
        report_lv = re.findall(r'href="/leave/(LV-26-\d+)"', html)[0]
        br.post("/approvals/leave/%s" % report_lv, {"decision": "approve", "note": "Enjoy it"})
        st, html, url = br.post("/expenses/new", {"title": "Mail test lunch", "purpose": "Client", "project": "P-0001"})
        ex = url.rsplit("/", 1)[1]
        br.post("/expenses/%s/lines" % ex, {"date": "2026-10-13", "category": "MEAL", "amount": "18.20", "merchant": "Wexley Pho",
                                            "description": "Lunch"}, files={"receipt": ("l.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")})
        st, html, _ = br.post("/expenses/%s/submit" % ex)
        assert "sent to Tobias Wren" in html
        st, html, url = br.post("/rooms/book", {"room": "PDX-4-UMPQUA", "date": "2026-10-23", "start": "18:00", "end": "18:30",
                                                "title": "Vendor call, panels", "attendees": "2"})
        rb = url.rsplit("/", 1)[1]
        br.post("/rooms/bookings/%s/cancel" % rb)
        sent = state_get(site, "/mail")
        assert all(m["sent"] for m in sent), sent
        subj = [m["subject"] for m in sent]
        assert subj[0].startswith("Leave request %s from Imani Caldwell: " % lv) and subj[0].endswith(", Nov 13, 2026"), subj[0]
        assert sent[0]["to"] == "tobias.wren@fernlow.test"
        assert subj[1] == "Your leave request %s was approved" % report_lv
        assert subj[2] == "Expense claim %s from Imani Caldwell: $18.20" % ex and sent[2]["to"] == "tobias.wren@fernlow.test"
        assert subj[3].startswith("Room booked: Umpqua") and sent[3]["attachments"] == "invite.ics"
        assert subj[4].startswith("Room booking cancelled: Umpqua") and sent[4]["attachments"] == "cancel.ics"
        assert len(sent) == 5
        mine = {m["Subject"]: m for m in _inbox(cfg)}       # only Imani's own: the invite and the cancellation
        assert sorted(mine) == sorted(subj[3:5])
        invite = mine[subj[3]]
        ics = [p for p in invite.walk() if p.get_filename() == "invite.ics"][0].get_payload(decode=True).decode()
        for s in ("METHOD:REQUEST", "UID:%s@intranet.fernlow.test" % rb, "DTSTART;TZID=America/Los_Angeles:20261023T180000",
                  "DTEND;TZID=America/Los_Angeles:20261023T183000", "SUMMARY:Vendor call\\, panels", "\r\n"):
            assert s in ics, s
        assert invite["From"] == "Fernlow Commons <commons@fernlow.test>" and "19 Oct 2026" in invite["Date"]
        text = json.dumps([m["subject"] for m in sent])
        assert "\u2014" not in text and "\u2013" not in text
    finally:
        proc.terminate()
        proc.wait(timeout=5)
