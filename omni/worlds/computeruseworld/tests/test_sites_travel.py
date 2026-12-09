# offline tests of the travel site (Halcyra): search, booking flow, hotels, approvals, PDFs, /__state
"""Halcyra, started for real on 127.0.0.1 with a free port and a temporary state folder.

Plain words: these tests book a trip the way a travel coordinator would: search Portland to Denver, pick the outbound
and the return, fill in the traveller, get stopped by the policy check, give a reason, add the hotel near the venue,
send the trip to the manager, sign in as the manager and approve it, then download the itinerary and read its text.
They also check that the scorer's hidden door needs the token and that a reset puts the seed back.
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
import zlib
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
SITE_DIR = WORLD / "src" / "sites" / "travel"
SEED_DIR = WORLD / "data" / "sites" / "travel"
INTRANET_SEED = WORLD / "data" / "sites" / "intranet" / "seed.json"
PY = "/usr/bin/python3.10" if os.path.exists("/usr/bin/python3.10") else sys.executable


class Browser:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def get(self, path):
        try:
            with self.opener.open(urllib.request.Request(self.base + path), timeout=30) as r:
                return r.status, r.read(), dict(r.headers), r.geturl()
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers), self.base + path

    def text(self, path):
        st, body, _, url = self.get(path)
        return st, body.decode("utf-8", "replace"), url

    def post(self, path, fields=None):
        body = urllib.parse.urlencode(fields or {}, doseq=True).encode()
        req = urllib.request.Request(self.base + path, data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with self.opener.open(req, timeout=30) as r:
                return r.status, r.read().decode("utf-8", "replace"), r.geturl()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace"), self.base + path


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    state = tmp_path_factory.mktemp("travel_state")
    proc = subprocess.Popen([PY, str(SITE_DIR / "server.py"), "--host", "127.0.0.1", "--port", "0", "--state", str(state),
                             "--seed", str(SEED_DIR)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    info = state / "server.json"
    for _ in range(300):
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
    yield {"base": "http://127.0.0.1:%d" % port, "token": (state / "state.token").read_text().strip()}
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def state_get(site, path):
    req = urllib.request.Request(site["base"] + "/__state" + urllib.parse.quote(path, safe="/?=&+"),
                                 headers={"X-CUW-State": site["token"]})
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.loads(r.read().decode())
    assert out["ok"], out
    return out["result"]


SEARCH = {"from": "PDX", "to": "DEN", "depart": "2026-12-08", "return": "2026-12-10", "traveller": "dana.okafor",
          "trip_type": "round", "trip": ""}


def pdf_text(data):
    out = []
    for m in re.finditer(rb"stream\n(.*?)\nendstream", data, re.S):
        try:
            out.append(zlib.decompress(m.group(1)).decode("latin-1"))
        except zlib.error:
            pass
    return "".join(re.findall(r"\((.*?)\) Tj", "\n".join(out)))


def test_seed_is_consistent_with_the_intranet():
    seed = json.loads((SEED_DIR / "seed.json").read_text())
    T = seed["tables"]
    people = {p["id"]: p for p in json.loads(INTRANET_SEED.read_text())["tables"]["people"]}
    assert len(T["travellers"]) == len(people)
    for t in T["travellers"]:
        p = people[t["id"]]
        assert (t["first"], t["last"], t["title"], t["manager_id"], t["email"]) == (p["first"], p["last"], p["title"], p["manager_id"], p["email"])
    flights = [s["flight"] for s in T["schedules"]]
    assert len(flights) == len(set(flights)) and len(flights) >= 300
    assert len(T["hotels"]) >= 100 and len(T["trips"]) >= 200
    pol = json.loads(next(r["v"] for r in T["settings"] if r["k"] == "policy"))
    ipol = json.loads(next(r["v"] for r in json.loads(INTRANET_SEED.read_text())["tables"]["settings"] if r["k"] == "policy"))
    assert pol == ipol                                     # one set of policy numbers for both sites
    text = json.dumps(seed, ensure_ascii=False)
    assert "\u2014" not in text and "\u2013" not in text
    refs = [t["ref"] for t in T["trips"]]
    assert len(refs) == len(set(refs))
    up = [t for t in T["trips"] if t["end_date"] >= "2026-10-19" and t["status"] not in ("cancelled", "completed")]
    assert len(up) >= 30


def test_every_page_renders(site):
    br = Browser(site["base"])
    q = urllib.parse.urlencode(dict(SEARCH, leg="out"))
    pages = ["/", "/flights", "/flights/results?" + q, "/flights/results?" + q + "&stops=0&dep=morning&policy=in&sort=depart",
             "/flights/details?key=2026-12-08:CV-215&" + q, "/hotels", "/hotels?trip=" + "",
             "/hotels/results?city=Denver&check_in=2026-12-08&check_out=2026-12-10&rooms=1&guests=1&traveller=dana.okafor",
             "/hotels/results?city=Seattle&check_in=2026-11-02&check_out=2026-11-04&rooms=1&guests=1&traveller=dana.okafor&stars=4&sort=price",
             "/hotels/DEN-BRICKLINE?city=Denver&check_in=2026-12-08&check_out=2026-12-10&rooms=1&traveller=dana.okafor",
             "/trips", "/trips?view=past&page=2", "/trips?view=cancelled", "/approvals", "/approvals?view=all&status=pending",
             "/travellers", "/travellers?department=Design&home=PDX", "/travellers/dana.okafor", "/policy", "/fare-rules",
             "/reports", "/reports?year=2027"]
    seed = json.loads((SEED_DIR / "seed.json").read_text())["tables"]
    pages.append("/trips/%s" % seed["trips"][0]["ref"])
    pages.append("/approvals/%s" % seed["approvals"][0]["ref"])
    distinct = set()
    for p in pages:
        st, html, _ = br.text(p)
        assert st == 200, p
        assert "Halcyra" in html and "\u2014" not in html and "/__state" not in html, p
        distinct.add(re.sub(r"[?].*", "", re.sub(r"/(TR|AP)-\d+|/[A-Z]{3}-[A-Z]+|/[a-z]+\.[a-z]+$", "/x", p)))
    assert len(distinct) >= 12
    st, body, headers, _ = br.get("/reports/trips.csv")
    assert st == 200 and b"Trip,Name,Traveller" in body
    st, html, _ = br.text("/trips/TR-1")
    assert st == 404


def test_pinned_fares_and_the_policy_badges(site):
    res = state_get(site, "/search?from=PDX&to=DEN&date=2026-12-08")
    by = {"+".join(o["flights"]): {f["fare"]: f for f in o["fares"]} for o in res}
    assert by["CV 215"]["STD"]["total_cents"] == 23600 and by["CV 215"]["STD"]["in_policy"]
    assert by["CV 211"]["BAS"]["total_cents"] == 21400 and not by["CV 211"]["BAS"]["in_policy"]
    assert "STD" not in by["CV 211"]
    assert by["VL 1043+VL 1588"]["STD"]["total_cents"] == 19800
    for o in res:                                          # the families of one flight stay in price order
        fs = o["fares"]
        tot = {f["fare"]: f["total_cents"] for f in fs}
        if "BAS" in tot and "STD" in tot:
            assert tot["BAS"] < tot["STD"]
        if "STD" in tot and "FLX" in tot:
            assert tot["STD"] < tot["FLX"]
    br = Browser(site["base"])
    _, html, _ = br.text("/flights/results?" + urllib.parse.urlencode(dict(SEARCH, leg="out")))
    assert "Basic fares are not allowed" in html and "Select Standard" in html and "Out of policy" in html
    _, html, _ = br.text("/flights/results?" + urllib.parse.urlencode(dict(SEARCH, leg="out")) + "&stops=0&policy=in&fare=STD")
    assert "1 stop in" not in html and "Basic fares are not allowed" not in html and "Select Flex" not in html


def test_search_validation(site):
    br = Browser(site["base"])
    _, html, _ = br.text("/flights/results?" + urllib.parse.urlencode(dict(SEARCH, depart="2026-01-02")))
    assert "in the past" in html
    _, html, _ = br.text("/flights/results?" + urllib.parse.urlencode(dict(SEARCH, to="PDX")))
    assert "different airport" in html
    _, html, _ = br.text("/flights/results?" + urllib.parse.urlencode(dict(SEARCH, **{"return": "2026-12-01"})))
    assert "before the departure date" in html
    _, html, _ = br.text("/hotels/results?city=Denver&check_in=2026-12-10&check_out=2026-12-08&traveller=dana.okafor")
    assert "after check-in" in html


def labels_ok(html):
    ids = set(re.findall(r'<label for="([^"]+)"', html))
    for m in re.finditer(r"<(input|select|textarea)\b([^>]*)>", html):
        a = m.group(2)
        if 'type="hidden"' in a:
            continue
        fid = re.search(r'id="([^"]+)"', a)
        assert (fid and fid.group(1) in ids) or "aria-label=" in a, a


def book_round_trip(br, out="2026-12-08:CV-215", ret="2026-12-10:CV-220", fare="STD", search=SEARCH):
    st, html, url = br.post("/flights/select", dict(search, leg="out", key=out, fare=fare))
    assert "leg=ret" in url and "Choose your return flight" in html and "Outbound chosen" in html
    st, html, url = br.post("/flights/select", dict(search, leg="ret", key=ret, fare=fare))
    assert url.endswith("/book/traveller") and "Traveller details" in html
    labels_ok(html)
    return html


def test_round_trip_booking_hotel_and_approval(site):
    br = Browser(site["base"])
    html = book_round_trip(br)
    st, html, _ = br.post("/book/traveller", {"first": "Dina", "last": "Okafor", "dob": "1990-02-01", "gender": "Female",
                                              "email": "dana.okafor@fernlow.test", "mobile": "12", "trip_name": "", "purpose": ""})
    assert "must match the traveller" in html and "10 digit" in html and "Give the trip a name" in html
    st, html, url = br.post("/book/traveller", {"first": "Dana", "last": "Okafor", "dob": "1988-04-17", "gender": "Female",
                                                "email": "dana.okafor@fernlow.test", "mobile": "(503) 555-0131", "loyalty": "CV1234567",
                                                "seat": "Aisle", "meal": "Standard", "trip_name": "Denver design summit",
                                                "purpose": "Conference", "project": "P-0001"})
    assert url.endswith("/book/review") and "Policy check" in html and "$487.00" in html
    labels_ok(html)
    st, html, _ = br.post("/book/confirm", {})
    assert "read the fare rules" in html
    st, html, url = br.post("/book/confirm", {"rules": "1"})
    ref = url.rsplit("/", 1)[1]
    assert ref.startswith("TR-") and "Booked. Confirmation" in html
    trip = state_get(site, "/trips?ref=" + ref)[0]
    assert trip["traveller"] == "dana.okafor" and trip["status"] == "booked" and trip["total_cents"] == 48700
    assert [f["segments"][0]["flight"] for f in trip["flights"]] == ["CV 215", "CV 220"]
    assert trip["flights"][0]["loyalty"] == "CV1234567" and trip["flights"][0]["pnr"] == trip["flights"][1]["pnr"]
    # the hotel near the venue, added to that trip
    q = "city=Denver&check_in=2026-12-08&check_out=2026-12-10&rooms=1&guests=1&traveller=dana.okafor&trip=" + ref
    _, html, _ = br.text("/hotels/DEN-BRICKLINE?" + q)
    assert "Select King room" in html
    fields = dict(urllib.parse.parse_qsl(q), room="KING")
    st, html, url = br.post("/hotels/DEN-BRICKLINE/select", fields)
    assert url.endswith("/hotels/book")
    labels_ok(html)
    st, html, _ = br.post("/hotels/book", {"trip": ref})
    assert "cancellation policy" in html and "Tick to agree" in html
    st, html, url = br.post("/hotels/book", {"trip": ref, "terms": "1", "requests": "Quiet room"})
    assert url.endswith("/trips/" + ref) and "The Brickline Hotel is booked" in html
    trip = state_get(site, "/trips?ref=" + ref)[0]
    h = trip["hotels"][0]
    assert h["code"] == "DEN-BRICKLINE" and h["rate_cents"] == 21900 and h["nights"] == 2 and h["in_policy"]
    # send it to the manager
    st, html, _ = br.text("/trips/%s/approval" % ref)
    assert st == 200 and "Send for approval" in html
    labels_ok(html)
    st, html, _ = br.post("/trips/%s/approval" % ref, {"approver": "", "note": "x"})
    assert "Choose who approves" in html
    seed = json.loads((SEED_DIR / "seed.json").read_text())["tables"]
    lee = next(t for t in seed["travellers"] if t["handle"] == "lee.andersen")
    st, html, _ = br.post("/trips/%s/approval" % ref, {"approver": str(lee["id"]), "note": "Summit booked, hotel is the recommended one."})
    assert "sent to Lee Andersen" in html
    ap = state_get(site, "/approvals?trip=" + ref)[0]
    assert ap["approver"] == "lee.andersen" and ap["status"] == "pending" and ap["snapshot"]["total_cents"] == trip["total_cents"]
    assert ap["snapshot"]["hotel"]["hotel"] == "The Brickline Hotel"
    # the manager signs in and approves; the flights are ticketed
    mgr = Browser(site["base"])
    mgr.post("/signout")
    st, html, url = mgr.post("/signin", {"email": "lee.andersen@fernlow.test", "password": "fernlow2026", "next": "/approvals"})
    assert ap["ref"] in html
    st, html, _ = mgr.post("/approvals/%s/decide" % ap["ref"], {"decision": "decline"})
    assert "Say why" in html
    st, html, _ = mgr.post("/approvals/%s/decide" % ap["ref"], {"decision": "approve", "note": "Have a good summit"})
    trip = state_get(site, "/trips?ref=" + ref)[0]
    assert trip["status"] == "approved" and all(f["status"] == "ticketed" for f in trip["flights"])
    # the itinerary PDF carries the reference, the confirmation, the flights and the frequent flyer number
    st, body, headers, _ = br.get("/trips/%s/itinerary.pdf" % ref)
    assert st == 200 and body.startswith(b"%PDF") and "attachment" in headers["Content-Disposition"]
    text = pdf_text(body)
    for s in (ref, trip["flights"][0]["pnr"], "CV 215", "CV 220", "Dana", "Okafor", "CV1234567", "The Brickline Hotel", "Approved"):
        assert s in text, s
    ev = [e["action"] for e in state_get(site, "/events")]
    assert {"flight.selected", "booking.created", "hotel.added", "approval.submitted", "approval.approved"} <= set(ev)


def test_out_of_policy_needs_a_reason_and_cancel(site):
    br = Browser(site["base"])
    one = dict(SEARCH, trip_type="oneway", **{"return": ""})
    st, html, url = br.post("/flights/select", dict(one, leg="out", key="2026-12-08:CV-211", fare="BAS"))
    assert url.endswith("/book/traveller")
    br.post("/book/traveller", {"first": "Dana", "last": "Okafor", "dob": "1988-04-17", "gender": "Female", "email": "dana.okafor@fernlow.test",
                                "mobile": "(503) 555-0131", "seat": "Aisle", "meal": "Standard", "trip_name": "Denver early", "purpose": "Site visit"})
    st, html, _ = br.post("/book/confirm", {"rules": "1"})
    assert "Choose why this booking is outside the policy" in html and "Basic fares are not allowed" in html
    st, html, url = br.post("/book/confirm", {"rules": "1", "reason": "Only option that arrives in time", "reason_text": ""})
    ref = url.rsplit("/", 1)[1]
    trip = state_get(site, "/trips?ref=" + ref)[0]
    f = trip["flights"][0]
    assert not f["in_policy"] and f["reason_code"] == "Only option that arrives in time" and f["total_cents"] == 21400
    assert f["direction"] == "one way"
    st, html, _ = br.post("/trips/%s/flights/%d/cancel" % (ref, f["id"]))
    trip = state_get(site, "/trips?ref=" + ref)[0]
    assert trip["flights"][0]["status"] == "cancelled" and trip["status"] == "cancelled"


def test_hotel_search_map_and_filters(site):
    br = Browser(site["base"])
    seed = json.loads((SEED_DIR / "seed.json").read_text())["tables"]
    venue = next(l for l in seed["landmarks"] if l["name"] == "Summit Hall")
    _, html, _ = br.text("/hotels/results?city=Denver&near=%d&check_in=2026-12-08&check_out=2026-12-10&rooms=1&guests=1&traveller=dana.okafor" % venue["id"])
    assert "<svg class=\"map\"" in html and "Summit Hall" in html and "Recommended by the Rocky Mountain Workplace Design Summit" in html
    assert html.index("The Brickline Hotel") < html.index("Mesa Ridge Inn Denver")
    assert "Over the $250.00 nightly cap for Denver" in html                     # Ashcombe at $289
    labels_ok(html)
    _, html, _ = br.text("/hotels/results?city=Denver&near=%d&check_in=2026-12-08&check_out=2026-12-10&rooms=1&guests=1&traveller=dana.okafor&policy=in&distance=0.5" % venue["id"])
    cards = " ".join(re.findall(r'<article class="hcard">.*?</article>', html, re.S))
    assert "Ashcombe" not in cards and "The Brickline Hotel" in cards and "Mesa Ridge" not in cards
    rows = state_get(site, "/hotel_search?city=Denver&check_in=2026-12-08&check_out=2026-12-10&near=Summit Hall")
    by = {r["code"]: r for r in rows}
    assert by["DEN-BRICKLINE"]["avg_rate_cents"] == 21900 and by["DEN-BRICKLINE"]["distance_mi"] <= 0.4
    assert not by["DEN-ASHCOMBE"]["in_policy"] and by["DEN-MESARIDGE"]["avg_rate_cents"] == 14900


def test_traveller_profile_and_preferences(site):
    br = Browser(site["base"])
    _, html, _ = br.text("/travellers/dana.okafor")
    assert "Lee Andersen" in html and "approves trips" in html
    labels_ok(html)
    st, html, _ = br.post("/travellers/dana.okafor/preferences", {"seat": "Window", "meal": "Vegetarian", "loyalty_CV": "zz", "ktn": ""})
    assert "does not look like a frequent flyer number" in html
    st, html, _ = br.post("/travellers/dana.okafor/preferences", {"seat": "Window", "meal": "Vegetarian", "loyalty_AT": "AT7654321", "ktn": "TT1234567"})
    t = state_get(site, "/traveller/dana.okafor")
    assert t["seat_pref"] == "Window" and t["loyalty"] == {"AT": "AT7654321"} and t["manager"] == "lee.andersen"


def test_every_required_field_gets_a_server_message(site):
    """Forms carry novalidate: a blank traveller step comes back with one message per required field."""
    br = Browser(site["base"])
    html = book_round_trip(br)
    assert re.search(r'<form novalidate[^>]*method="post"', html)
    names = re.findall(r'<(?:input|select|textarea)[^>]*name="([^"]+)"', html)
    hidden = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', html))
    blank = {n: "" for n in names if n not in hidden}
    blank.update(hidden)
    st, html, url = br.post("/book/traveller", blank)
    assert st == 200 and url.endswith("/book/traveller"), (st, url)
    errors = re.findall(r'class="field-error"[^>]*>([^<]+)', html)
    assert len(errors) >= 8, errors                                   # first, last, birth, gender, email, mobile, trip name, purpose


def test_record_evidence_now_beside_the_seed(site):
    br = Browser(site["base"])
    st, html, url = br.post("/travellers/dana.okafor/preferences", {"seat": "Aisle", "meal": "Standard", "ktn": "KT7781204"})
    assert url.endswith("/travellers/dana.okafor"), url
    rec = state_get(site, "/record/travellers?handle=dana.okafor")
    assert rec["now"][0]["ktn"] == "KT7781204" and rec["seed"][0]["ktn"] != "KT7781204" and "ktn" in rec["changed"]


def test_state_door_and_reset(tmp_path):
    # a site of its own with its own booking
    proc, site = start_fresh(tmp_path)
    try:
        _door_and_reset(site)
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def _door_and_reset(site):
    br = Browser(site["base"])
    book_round_trip(br)
    st, html, url = br.post("/book/traveller", {"first": "Dana", "last": "Okafor", "dob": "1988-04-17", "gender": "Female",
                                                "email": "dana.okafor@fernlow.test", "mobile": "(503) 555-0131",
                                                "seat": "Aisle", "meal": "Standard", "trip_name": "Door test",
                                                "purpose": "Conference", "project": "P-0001"})
    st, html, url = br.post("/book/confirm", {"rules": "1"})
    assert "Booked. Confirmation" in html
    for headers in ({}, {"X-CUW-State": "f" * 32}, {"X-CUW-State": site["token"], "X-Forwarded-Host": "travel.test"}):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(site["base"] + "/__state/info", headers=headers), timeout=10)
        assert e.value.code == 404
    info = state_get(site, "/info")
    assert {"/trips", "/approvals", "/search", "/hotel_search"} <= set(info["queries"])
    assert "trips" in state_get(site, "/diff")
    assert state_get(site, "/mail") == []               # the shared seed has no meta.mail: nothing sent, nothing failed
    req = urllib.request.Request(site["base"] + "/__state/reset", data=b"", method="POST", headers={"X-CUW-State": site["token"]})
    with urllib.request.urlopen(req, timeout=30) as r:
        assert json.loads(r.read())["result"] == {"reset": True}
    assert state_get(site, "/diff") == {} and state_get(site, "/events") == []
    # the site still serves after the reset (the engine is rebuilt)
    assert state_get(site, "/search?from=PDX&to=DEN&date=2026-12-08")


# ------------------------------------------------------------------------------------------------ the crawler
def _shape(path):
    p, _, q = path.partition("?")
    p = re.sub(r"/(TR|AP)-\d+", "/<ref>", p)
    p = re.sub(r"/\d+", "/<n>", p)
    p = re.sub(r"^/(travellers|hotels)/[^/]+", r"/\1/<x>", p)
    keys = tuple(sorted(k for k, _ in urllib.parse.parse_qsl(q)))
    return p, keys


def crawl(base, starts=("/",), limit=700, per_shape=3):
    """Follow every link the arranger can click, breadth first. Returns {path: status}."""
    br = Browser(base)
    seen, shapes, out = set(), {}, {}
    queue = list(starts)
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
    """From the home page plus one flight search and one hotel search (forms, which a crawl cannot fill)."""
    flights = "/flights/results?" + urllib.parse.urlencode(dict(SEARCH, leg="out"))
    hotels = "/hotels/results?city=Denver&near=51&check_in=2026-12-08&check_out=2026-12-10&rooms=1&guests=1&traveller=dana.okafor"
    res = crawl(site["base"], starts=("/", flights, hotels))
    bad = {p: s for p, s in res.items() if s != 200}
    assert not bad, bad
    assert len(res) >= 65, len(res)
    assert len({_shape(p)[0] for p in res}) >= 18


def test_anchored_records():
    """The newest seeded trip is TR-45924, so the first trip booked in a run is TR-45931."""
    T = json.loads((SEED_DIR / "seed.json").read_text())["tables"]
    refs = sorted(int(t["ref"][3:]) for t in T["trips"])
    assert refs[-1] == 45924
    trips = sorted(T["trips"], key=lambda t: int(t["ref"][3:]))
    assert all(a["created_at"] <= b["created_at"] for a, b in zip(trips, trips[1:]))
    aps = sorted(T["approvals"], key=lambda a: int(a["ref"][3:]))
    assert all(a["submitted_at"] <= b["submitted_at"] for a, b in zip(aps, aps[1:]))
    now = "2026-10-19T09:30:00"
    assert not [(t, k) for t, rows in T.items() for r in rows for k, v in r.items() if k.endswith("_at") and v and v > now]


def test_a_new_trip_is_numbered_tr_45931(tmp_path):
    proc = subprocess.Popen([PY, str(SITE_DIR / "server.py"), "--host", "127.0.0.1", "--port", "0", "--state", str(tmp_path),
                             "--seed", str(SEED_DIR)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    try:
        for _ in range(300):
            if (tmp_path / "server.json").exists():
                try:
                    port = json.loads((tmp_path / "server.json").read_text())["port"]
                    break
                except ValueError:
                    pass
            time.sleep(0.05)
        br = Browser("http://127.0.0.1:%d" % port)
        book_round_trip(br)
        br.post("/book/traveller", {"first": "Dana", "last": "Okafor", "dob": "1988-04-17", "gender": "Female",
                                    "email": "dana.okafor@fernlow.test", "mobile": "(503) 555-0131", "seat": "Aisle",
                                    "meal": "Standard", "trip_name": "Denver design summit", "purpose": "Conference"})
        st, html, url = br.post("/book/confirm", {"rules": "1"})
        assert url.endswith("/trips/TR-45931"), url
    finally:
        proc.terminate()
        proc.wait(timeout=5)


# section: the ready-made web stages (data/sites/travel/ready_stages.yaml), judged by own check code
READY = SEED_DIR / "ready_stages.yaml"
CHROME = os.environ.get("CUW_SITES_CHROME") == "1"


def ready_stages():
    import yaml
    return yaml.safe_load(READY.read_text())["stages"]


def start_fresh(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    proc = subprocess.Popen([PY, str(SITE_DIR / "server.py"), "--host", "127.0.0.1", "--port", "0", "--state", str(state),
                             "--seed", str(SEED_DIR)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    for _ in range(300):
        try:
            port = json.loads((state / "server.json").read_text())["port"]
            break
        except (OSError, ValueError, KeyError):
            time.sleep(0.05)
    else:
        proc.kill()
        raise RuntimeError("the site did not start")
    return proc, {"base": "http://127.0.0.1:%d" % port, "token": (state / "state.token").read_text().strip()}


def judge(site, check, tmp_path, files_root=None):
    """check kind run on what the scorer would collect: this site's real /__state answer, or a file."""
    import uuid
    from scoring_kit import Rec, ctx, run
    from computeruseworld.scoring.state import site_command
    spec = {k: v for k, v in check.items() if k not in ("by", "kind")}
    rec = Rec(tmp_path / ("rec_%s" % uuid.uuid4().hex[:8]))
    if check["kind"] == "site_state":
        answer = {"ok": True, "site": check["site"], "query": check["query"], "result": state_get(site, check["query"])}
        rec.state.put_command(site_command(check["site"], check["query"]), False,
                              {"output": json.dumps(answer), "returncode": 0})
    elif check["kind"] == "file_exists":
        local = Path(str(check["path"]).replace("/home/user", str(files_root)))
        rec.state.put_file(check["path"], local.read_bytes() if local.exists() else None)
    rec.stop(100.0)
    return run(check["kind"], spec, ctx(rec, scenario={"id": "ready", "start": {"files": []}}))


def test_ready_stages_are_well_formed():
    from computeruseworld.scoring.registry import lint_part
    tools = {t.get("function", t)["name"] for t in json.loads((WORLD / "tools" / "apps" / "chrome" / "agent" / "tools.json").read_text())["tools"]}
    nodes = set()
    for st in ready_stages():
        assert st["node"].startswith("web:travel/") and st["node"] not in nodes
        nodes.add(st["node"])
        assert lint_part(dict(st["check"]), "stage") == [], st["node"]
        assert {c["tool"] for c in st["oracle"]} <= tools, st["node"]
        if st.get("after"):
            assert st["after"] in nodes and st["edge"]["type"] in ("A", "H", "I") and st["edge"]["counterfactual"]
            # a certified edge names the replay that certifies it (test_ready_edges_counterfactual_*, Chrome opt-in)
            assert st["edge"].get("certified") is True, st["node"]
            assert "test_ready_edges_counterfactual_with_the_agents_chrome_tools" in st["edge"]["evidence"]
    text = READY.read_text()
    assert "\u2014" not in text and "\u2013" not in text and " " + "-" * 2 + " " not in text


def test_ready_round_trip_gold_is_the_unique_answer(site):
    """Recompute the first stage's gold from the site's own offer: landing Dec 8 before 11 AM, in policy, cheapest;
 back Dec 10 leaving after 5 PM, nonstop, in policy, cheapest."""
    def best(rows, ok):
        cands = [(f["total_cents"], " + ".join(o["flights"]), f["fare"]) for o in rows if ok(o)
                 for f in o["fares"] if f["in_policy"]]
        cands.sort()
        assert len(cands) >= 2 and cands[0][0] < cands[1][0]           # a unique cheapest
        return cands[0]
    out = best(state_get(site, "/search?from=PDX&to=DEN&date=2026-12-08"),
               lambda o: o["arr"][:10] == "2026-12-08" and o["arr"][11:] < "11:00")
    back = best(state_get(site, "/search?from=DEN&to=PDX&date=2026-12-10"),
                lambda o: o["stops"] == 0 and o["dep"][11:] >= "17:00")
    st = ready_stages()[0]
    want = {c["direction"]: c for c in st["check"]["contains"]}
    assert (out[1], out[2]) == (want["outbound"]["flights"], want["outbound"]["fare"]) == ("CV 215", "STD")
    assert (back[1], back[2]) == (want["return"]["flights"], want["return"]["fare"]) == ("CV 220", "STD")


def test_ready_stage_checks_fail_on_the_untouched_seed(tmp_path):
    proc, site = start_fresh(tmp_path)
    try:
        for st in ready_stages():
            if st["check"]["kind"] == "site_state":
                assert judge(site, st["check"], tmp_path).passed is False, st["node"]
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_ready_hotel_check_refuses_a_hotel_without_the_flights(tmp_path):
    """The hotel stage's edge: a hotel booked on its own (no trip from the flight stage) makes a trip without flights,
 and the check refuses it."""
    proc, site = start_fresh(tmp_path)
    try:
        b = Browser(site["base"])
        q = "city=Denver&check_in=2026-12-08&check_out=2026-12-10&rooms=1&guests=1&traveller=dana.okafor&trip="
        st_, html, url = b.post("/hotels/DEN-BRICKLINE/select", dict(urllib.parse.parse_qsl(q, keep_blank_values=True), room="KING"))
        assert url.endswith("/hotels/book")
        st_, html, url = b.post("/hotels/book", {"trip": "", "terms": "1"})
        assert "The Brickline Hotel is booked" in html
        rows = state_get(site, "/hotel_bookings?traveller=dana.okafor&new=1")
        assert len(rows) == 1 and rows[0]["trip_new"] and rows[0]["trip_flights"] == 0
        st = next(s for s in ready_stages() if s["node"] == "web:travel/add-hotel-near-venue")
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
    if isinstance(value, str):
        return value.replace("http://travel.test", base).replace("/home/user", str(home))
    if isinstance(value, list):
        return [_on_host(v, base, home) for v in value]
    if isinstance(value, dict):
        return {k: _on_host(v, base, home) for k, v in value.items()}
    return value


def test_ready_stages_with_the_agents_chrome_tools(agent, tmp_path):
    """The four chained stages, each oracle run with Chrome ops on a fresh site; each check passes after its
 stage and still passes at the end."""
    proc, site = start_fresh(tmp_path)
    home = tmp_path / "home"
    (home / "Documents" / "Trips").mkdir(parents=True)
    try:
        for st in ready_stages():
            for call in st["oracle"]:
                agent.do(call["tool"][len("chrome_"):], **_on_host(call["args"], site["base"], home))
            o = judge(site, st["check"], tmp_path, files_root=home)
            assert o.passed is True, (st["node"], o)
        for st in ready_stages():
            assert judge(site, st["check"], tmp_path, files_root=home).passed is True, st["node"]
        assert state_get(site, "/trips?traveller=dana.okafor&new=1")[0]["ref"] == "TR-45931"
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
        proc, site = start_fresh(work)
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
            o = judge(site, st["check"], work, **({"files_root": home} if True else {}))
            assert o.passed is False, (st["node"], o)
        finally:
            proc.terminate()
            proc.wait(timeout=5)


# ------------------------------------------------------------------------------------------------ the site's own emails
@pytest.fixture
def post_office(tmp_path):
    """local mail server (its SMTP code, run in this process), as in the VM; "travel@fernlow.test" is delivered to a Maildir."""
    import threading
    sys.path.insert(0, str(WORLD / "src" / "vm" / "mail"))
    sys.path.insert(0, str(WORLD / "src" / "sites"))
    import mailserver
    from sitekit.testclient import free_port
    cfg = mailserver.load_config(overrides={"smtp_port": free_port(), "mail_root": str(tmp_path / "mail"),
                                            "local_addresses": ["travel@fernlow.test"]})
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
    proc, port = _start_on(seed, state)
    return proc, {"base": "http://127.0.0.1:%d" % port, "token": (state / "state.token").read_text().strip()}


def _inbox(cfg):
    """The local mailbox's messages, in no particular order (Maildir names do not sort by arrival: the microseconds
 in them are not zero padded)."""
    import email as _email
    box = Path(cfg["mail_root"]) / "Maildir" / "new"
    return [_email.message_from_bytes(f.read_bytes()) for f in sorted(box.iterdir())] if box.exists() else []


def test_booking_emails_with_mail_on(post_office, tmp_path):
    """With meta.mail on: the booking confirmation (itinerary PDF attached) goes to the arranger, copied to the
 traveller; the approval request to the approver; the decision back to the arranger with the ticketed itinerary."""
    cfg = post_office
    proc, site = _mail_site(tmp_path, cfg)
    try:
        br = Browser(site["base"])
        book_round_trip(br)
        br.post("/book/traveller", {"first": "Dana", "last": "Okafor", "dob": "1988-04-17", "gender": "Female",
                                    "email": "dana.okafor@fernlow.test", "mobile": "(503) 555-0131", "seat": "Aisle",
                                    "meal": "Standard", "trip_name": "Denver design summit", "purpose": "Conference", "project": "P-0001"})
        st, html, url = br.post("/book/confirm", {"rules": "1"})
        ref = url.rsplit("/", 1)[1]
        seed = json.loads((SEED_DIR / "seed.json").read_text())["tables"]
        lee = next(t for t in seed["travellers"] if t["handle"] == "lee.andersen")
        br.post("/trips/%s/approval" % ref, {"approver": str(lee["id"]), "note": "All in policy."})
        ap = state_get(site, "/approvals?trip=" + ref)[0]["ref"]
        mgr = Browser(site["base"])
        mgr.post("/signout")
        mgr.post("/signin", {"email": "lee.andersen@fernlow.test", "password": "fernlow2026"})
        mgr.post("/approvals/%s/decide" % ap, {"decision": "approve", "note": "Have a good summit"})
        sent = state_get(site, "/mail")
        assert [m["sent"] for m in sent] == [True, True, True], sent
        pnr = state_get(site, "/trips?ref=" + ref)[0]["flights"][0]["pnr"]
        assert sent[0]["subject"] == "Booking confirmed: Denver design summit, Dana Okafor (%s)" % pnr
        assert sent[0]["to"] == "travel@fernlow.test" and sent[0]["cc"] == "dana.okafor@fernlow.test"
        assert sent[0]["attachments"] == "Itinerary %s Dana Okafor.pdf" % ref
        assert sent[1]["subject"] == "Approval needed: Denver design summit, Dana Okafor ($487.00)"
        assert sent[1]["to"] == "lee.andersen@fernlow.test" and not sent[1]["attachments"]
        assert sent[2]["subject"] == "Trip approved: Denver design summit, Dana Okafor" and sent[2]["to"] == "travel@fernlow.test"
        mine = {m["Subject"]: m for m in _inbox(cfg)}       # the arranger's: the confirmation and the decision
        assert sorted(mine) == sorted([sent[0]["subject"], sent[2]["subject"]])
        body = [p for p in mine[sent[0]["subject"]].walk() if p.get_content_type() == "text/plain"][0].get_payload(decode=True).decode()
        assert "Outbound, Dec 8, 2026: CV 215, Standard fare, $236.00" in body and "Total: $487.00." in body
        pdf = [p for p in mine[sent[2]["subject"]].walk() if p.get_filename()][0].get_payload(decode=True)
        assert pdf.startswith(b"%PDF") and "Approved" in pdf_text(pdf)
        # the download is still logged once, by the page only (the emails build the PDF without logging)
        assert [e for e in state_get(site, "/events") if e["action"] == "itinerary.downloaded"] == []
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def _start_on(seed, state):
    proc = subprocess.Popen([PY, str(SITE_DIR / "server.py"), "--host", "127.0.0.1", "--port", "0", "--state", str(state),
                             "--seed", str(seed)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    for _ in range(300):
        try:
            return proc, json.loads((state / "server.json").read_text())["port"]
        except (OSError, ValueError, KeyError):
            time.sleep(0.05)
    proc.kill()
    raise RuntimeError("the site did not start")
