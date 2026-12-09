# tests for the CRM site (Quoralis CRM): pages, forms, the pipeline, reports, CSV, /__state and reset
"""The CRM site, run as its own process on 127.0.0.1 with a free port (python3.10 when the host has it).

Plain words: start the CRM from its seed, walk its pages like a browser, move a deal along the pipeline, win and lose
deals, log a call, add and finish a task, create an account, a contact and a deal, compare a report's CSV with the
scorer's read-out, and check the /__state door and the reset. No network, no model, no VM.
"""
import csv
import io
import os
import subprocess
import sys

import pytest

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITES = os.path.join(WORLD, "src", "sites")
sys.path.insert(0, SITES)
from sitekit.testclient import SiteProcess, unlabelled_fields, visible_text  # noqa: E402


@pytest.fixture(scope="module")
def site():
    s = SiteProcess("crm").start()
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
    r = subprocess.run([sys.executable, os.path.join(SITES, "crm", "build_seed.py"), "--check"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "current" in r.stdout, r.stdout + r.stderr


def test_seed_volumes_and_consistency(site):
    t = site.state("/info")["tables"]
    assert t["accounts"] >= 200 and t["contacts"] >= 500 and t["deals"] >= 300 and t["activities"] >= 2000 and t["tasks"] >= 300
    assert q1(site, "SELECT COUNT(*) AS n FROM deals WHERE stage IN ('Closed won','Closed lost') AND closed_at IS NULL")["n"] == 0
    assert q1(site, "SELECT COUNT(*) AS n FROM deals d WHERE NOT EXISTS (SELECT 1 FROM stage_history h WHERE h.deal_id = d.id AND h.to_stage = d.stage)")["n"] == 0
    assert q1(site, "SELECT COUNT(*) AS n FROM stage_history WHERE changed_at > '2026-10-19T09:30:00'")["n"] == 0
    assert q1(site, "SELECT COUNT(*) AS n FROM contacts c WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.id = c.account_id)")["n"] == 0
    names = [r["name"] for r in site.state("/sql?q=SELECT name FROM accounts")]
    assert len(names) == len(set(names))


PAGES = ["/", "/pipeline", "/pipeline?owner=2", "/deals", "/deals?stage=open&sort=amount:desc", "/deals?stalled=30", "/deals/new", "/accounts",
         "/accounts?type=Customer&industry=Healthcare", "/accounts/new", "/contacts", "/contacts?q=dental", "/contacts/new", "/activities",
         "/activities?when=upcoming", "/activities/new", "/tasks", "/tasks?view=overdue&owner=all", "/tasks/new", "/calendar", "/calendar?owner=all",
         "/reports", "/reports/pipeline", "/reports/forecast", "/reports/won-lost", "/reports/activity", "/reports/sources", "/reports/open-deals",
         "/search?q=northvale", "/team", "/settings", "/settings/export", "/accounts/1", "/accounts/1/edit", "/contacts/1", "/contacts/1/edit", "/deals/1", "/deals/1/edit"]


def test_pages_render_with_labelled_fields(site):
    b = site.browser()
    for p in PAGES:
        r = b.get(p)
        assert r.status == 200, (p, r.status, r.text[:300])
        assert "Quoralis" in r.text and "/__state" not in r.text, p
        assert not unlabelled_fields(r.text), (p, unlabelled_fields(r.text))
    assert b.get("/deals/99999").status == 404 and b.get("/nope").status == 404


def test_report_charts_are_svg_with_text_numbers(site):
    r = site.browser().get("/reports/pipeline")
    assert '<svg class="chart"' in r.text and "Qualified</text>" in r.text and "$" in visible_text(r.text)


def test_stage_moves_win_and_loss(fresh):
    site = fresh
    b = site.browser()
    d = q1(site, "SELECT id, name, stage FROM deals WHERE stage = 'Discovery' ORDER BY id LIMIT 1")
    r = b.post("/deals/%d/stage" % d["id"], {"stage": "Proposal"})
    assert "Moved %s to Proposal." % d["name"] in r.text
    st = site.state("/deal/%d" % d["id"])
    assert st["stage"] == "Proposal" and st["probability"] == 50 and st["history"][-1]["from_stage"] == "Discovery" and st["changed"]
    r = b.post("/deals/%d/stage" % d["id"], {"stage": "Closed won"})
    assert "Choose an open stage" in r.text
    r = b.post("/deals/%d/stage" % d["id"], {"stage": "Negotiation", "next": "/pipeline"})
    assert b.path == "/pipeline"
    r = b.post("/deals/%d/won" % d["id"], {})
    assert "as won" in r.text
    st = site.state("/deal/%d" % d["id"])
    assert st["stage"] == "Closed won" and st["probability"] == 100 and st["close_date"] == "2026-10-19" and st["closed_at"].startswith("2026-10-19")
    d2 = q1(site, "SELECT id FROM deals WHERE stage = 'Qualified' ORDER BY id LIMIT 1")
    r = b.post("/deals/%d/lost" % d2["id"], {"lost_reason": ""})
    assert "Choose a lost reason" in r.text
    b.post("/deals/%d/lost" % d2["id"], {"lost_reason": "Budget cut"})
    assert site.state("/deal/%d" % d2["id"])["lost_reason"] == "Budget cut"
    changed = {r["id"] for r in site.state("/deals/changed")}
    assert changed == {d["id"], d2["id"]}
    actions = [e["action"] for e in site.state("/events")]
    assert actions.count("deal.stage_changed") == 4


def test_new_deal_validation_and_report_consistency(fresh):
    site = fresh
    b = site.browser()
    before = {r["stage"]: r for r in site.state("/pipeline")}
    form = {"name": "Pinegate Labs, phone booth install", "account_id": "19", "type": "Reconfiguration", "amount": "lots", "close_date": "2026-01-05",
            "stage": "Qualified", "owner_id": "4"}
    r = b.post("/deals/new", form)
    assert "Enter the amount in dollars" in r.text and "cannot close in the past" in r.text
    r = b.post("/deals/new", dict(form, amount="$38,400", close_date="2026-11-30"))
    assert "Created the deal" in r.text
    new = [x for x in site.state("/deals/changed") if x["new"]]
    assert len(new) == 1 and new[0]["amount"] == 38400 and new[0]["stage"] == "Qualified" and new[0]["probability"] == 10
    after = {r["stage"]: r for r in site.state("/pipeline")}
    assert after["Qualified"]["deals"] == before["Qualified"]["deals"] + 1
    assert after["Qualified"]["value"] == before["Qualified"]["value"] + 38400
    rows = list(csv.reader(io.StringIO(b.get("/reports/pipeline.csv").text.lstrip("﻿"))))
    assert rows[0] == ["Stage", "Deals", "Value", "Weighted", "Average deal"]
    assert [(x[0], int(x[1]), int(x[2])) for x in rows[1:]] == [(s["stage"], s["deals"], s["value"]) for s in site.state("/pipeline")]
    ex = site.state("/exports")
    assert ex[-1]["action"] == "report.exported" and ex[-1]["detail"]["report"] == "pipeline"


def test_log_activity_and_tasks(fresh):
    site = fresh
    b = site.browser()
    d = q1(site, "SELECT id, account_id FROM deals WHERE stage = 'Proposal' ORDER BY id LIMIT 1")
    r = b.post("/activities/new", {"deal_id": str(d["id"]), "account_id": str(d["account_id"]), "next": "/deals/%d" % d["id"], "type": "Call", "date": "2026-10-19",
                                   "subject": "", "body": ""})
    assert "Enter a subject." in r.text
    r = b.post("/activities/new", {"deal_id": str(d["id"]), "account_id": str(d["account_id"]), "next": "/deals/%d" % d["id"], "type": "Call", "date": "2026-10-19",
                                   "subject": "Call about the revised layout", "body": "They want option B.", "outcome": "Connected"})
    assert "Logged the call" in r.text and b.path == "/deals/%d" % d["id"]
    acts = site.state("/activities/new")
    assert len(acts) == 1 and acts[0]["deal_id"] == d["id"] and acts[0]["outcome"] == "Connected" and acts[0]["at"].startswith("2026-10-19T09:3")
    assert acts[0]["t_wall"] and acts[0]["created_at"].startswith("2026-10-19T09:3")
    r = b.post("/tasks/new", {"subject": "Send the revised layout", "due": "2026-10-21", "priority": "High", "user_id": "1", "deal_id": str(d["id"])})
    assert "Added the task" in r.text
    t = [x for x in site.state("/tasks/changed") if x["is_new"]][0]
    b.post("/tasks/%d/complete" % t["id"], {"next": "/tasks"})
    t2 = [x for x in site.state("/tasks/changed") if x["id"] == t["id"]][0]
    assert t2["status"] == "Completed" and t2["completed_at"]


def test_account_contact_forms(fresh):
    site = fresh
    b = site.browser()
    r = b.post("/accounts/new", {"name": "Northvale Dental Group", "type": "Prospect", "city": "", "state": "OR", "zip": "9", "owner_id": "2", "territory": "Nowhere"})
    assert "already exists" in r.text and "Enter the city." in r.text and "5-digit ZIP" in r.text and "Choose a territory." in r.text
    r = b.post("/accounts/new", {"name": "Sedgewood Climbing Collective", "type": "Prospect", "industry": "Fitness", "city": "Portland", "state": "OR",
                                 "zip": "97214", "owner_id": "2", "territory": "Portland Metro", "tags": "Expanding"})
    assert "Created the account" in r.text
    acc = site.state("/accounts/new")[0]
    assert acc["name"] == "Sedgewood Climbing Collective" and acc["tags"] == '["Expanding"]'
    r = b.post("/contacts/new", {"first": "Ines", "last": "Varga", "account_id": str(acc["id"]), "email": "not-an-email"})
    assert "Enter a valid email address." in r.text
    r = b.post("/contacts/new", {"first": "Ines", "last": "Varga", "account_id": str(acc["id"]), "email": "ines.varga@sedgewoodclimbing.test",
                                 "title": "Owner", "is_primary": "1"})
    assert "Added Ines Varga." in r.text
    c = [x for x in site.state("/contacts/changed") if x["is_new"]]
    assert len(c) == 1 and c[0]["is_primary"] == 1


def test_csv_exports_follow_filters(site):
    b = site.browser()
    r = b.get("/accounts/export.csv?type=Customer")
    rows = list(csv.reader(io.StringIO(r.text.lstrip("﻿"))))
    assert rows[0][:3] == ["Account ID", "Account", "Type"] and {x[2] for x in rows[1:]} == {"Customer"}
    assert len(rows) - 1 == q1(site, "SELECT COUNT(*) AS n FROM accounts WHERE type = 'Customer'")["n"]
    r = b.get("/deals/export.csv?stage=open")
    assert r.headers["Content-Disposition"].startswith("attachment; filename=\"deals-2026-10-19.csv")
    assert len(r.text.strip().splitlines()) - 1 == q1(site, "SELECT COUNT(*) AS n FROM deals WHERE stage NOT LIKE 'Closed%'")["n"]


def test_state_endpoint_is_guarded_and_reset_works(site):
    b = site.browser()
    for r in (b.get("/__state/deals"), site.state_get("/deals", token=False), site.state_get("/deals", headers={"X-Forwarded-For": "10.0.0.5"})):
        assert r.status == 404 and '"ok"' not in r.text
    d = q1(site, "SELECT id FROM deals WHERE stage = 'Qualified' LIMIT 1")
    b.post("/deals/%d/stage" % d["id"], {"stage": "Discovery"})
    assert site.state("/deals/changed")
    site.state("/reset", post=True)
    assert site.state("/deals/changed") == [] and site.state("/diff") == {}


def test_signin_signout(site):
    b = site.browser()
    assert "Good morning, Sofia" in b.get("/").text
    b.get("/signout")
    assert "Sign in to Quoralis" in b.last.text
    r = b.post("/signin", {"email": "casey.morrow@fernlow.test", "password": "quoralis2026", "next": "/"})
    assert "Good morning, Casey" in r.text and "My view" in r.text


def test_two_sites_on_one_host_keep_their_own_sign_in(site):
    """Cookies ignore the port: signing out of the supplier on 127.0.0.1 must not sign the same browser out of the CRM."""
    sup = SiteProcess("supplier").start()
    try:
        b = site.browser()
        assert "Good morning, Sofia" in b.get(site.base + "/").text
        assert "Good morning" in b.get(sup.base + "/").text
        names = sorted(c.name for c in b.jar)
        assert "crm_sid" in names and "supplier_sid" in names, names
        b.get(sup.base + "/signout")
        assert b.get(sup.base + "/orders").url.split("?")[0].endswith("/signin")
        assert "Good morning, Sofia" in b.get(site.base + "/").text
    finally:
        sup.stop()


def test_send_email_from_a_contact(fresh):
    site = fresh
    b = site.browser()
    c = q1(site, "SELECT id, email, first FROM contacts WHERE do_not_email = 0 AND email IS NOT NULL ORDER BY id LIMIT 1")
    r = b.get("/contacts/%d/email" % c["id"])
    assert r.status == 200 and not unlabelled_fields(r.text) and "Hi %s," % c["first"] in r.text
    r = b.post("/contacts/%d/email" % c["id"], {"subject": "", "body": "Hi"})
    assert "Enter a subject." in r.text
    r = b.post("/contacts/%d/email" % c["id"], {"subject": "Revised layout attached", "body": "Hi, the revised layout is attached."})
    assert "Email sent to %s and logged." % c["email"] in r.text
    acts = site.state("/activities/new")
    assert acts[-1]["type"] == "Email" and acts[-1]["outcome"] == "Sent" and acts[-1]["contact_id"] == c["id"]
    blocked = q1(site, "SELECT id FROM contacts WHERE do_not_email = 1 LIMIT 1")
    assert "Do not email" in b.get("/contacts/%d/email" % blocked["id"]).text


# section: loop 1, second run: leads, products, quotes, files, email templates, contact import, bulk actions
import re  # noqa: E402
from sitekit import tabular  # noqa: E402
from sitekit.testclient import forms, pdf_text  # noqa: E402

NEW_PAGES = ["/leads", "/leads?status=open&owner=none", "/leads?status=Converted", "/leads/new", "/leads/1", "/quotes", "/quotes?status=Sent",
             "/products", "/contacts/import", "/settings/templates", "/settings/templates/new", "/settings/templates/1", "/reports/leads"]


def test_new_pages_render_with_labelled_fields(site):
    b = site.browser()
    lead = q1(site, "SELECT id FROM leads WHERE status = 'Working' LIMIT 1")["id"]
    deal = q1(site, "SELECT deal_id FROM quotes WHERE status = 'Sent' LIMIT 1")["deal_id"]
    quote = q1(site, "SELECT quote_no FROM quotes WHERE status = 'Sent' LIMIT 1")["quote_no"]
    c = q1(site, "SELECT id FROM contacts WHERE do_not_email = 0 AND email IS NOT NULL LIMIT 1")["id"]
    for p in NEW_PAGES + ["/leads/%d" % lead, "/leads/%d/convert" % lead, "/leads/%d/edit" % lead, "/deals/%d" % deal, "/deals/%d/products" % deal,
                          "/quotes/" + quote, "/contacts/%d/email?template=2" % c]:
        r = b.get(p)
        assert r.status == 200, (p, r.status, r.text[:300])
        assert not unlabelled_fields(r.text), (p, unlabelled_fields(r.text))
        assert "<form novalidate" in r.text, p


def test_new_seed_tables_hang_together(site):
    t = site.state("/info")["tables"]
    assert t["leads"] >= 140 and t["products"] >= 15 and t["deal_lines"] >= 300 and t["quotes"] >= 100 and t["files"] >= 200 and t["email_templates"] >= 8
    # products on a deal add up to its amount
    lines = site.state("/sql?q=SELECT l.deal_id, ROUND(SUM(l.qty * l.unit_price * (100 - l.discount_pct) / 100.0)) AS t, d.amount FROM deal_lines l "
                       "JOIN deals d ON d.id = l.deal_id GROUP BY l.deal_id")
    assert lines and all(int(x["t"]) == x["amount"] for x in lines)
    # the newest quote of an open or won deal carries the deal amount; older versions are superseded
    for x in site.state("/sql?q=SELECT q.deal_id, q.total, q.status, d.amount FROM quotes q JOIN deals d ON d.id = q.deal_id "
                        "WHERE q.version = (SELECT MAX(version) FROM quotes z WHERE z.deal_id = q.deal_id)"):
        assert x["total"] == x["amount"] and x["status"] != "Superseded"
    # converted leads point at the account, contact and deal they became
    bad = site.state("/sql?q=SELECT l.id FROM leads l LEFT JOIN accounts a ON a.id = l.account_id LEFT JOIN contacts c ON c.id = l.contact_id "
                     "WHERE l.status = 'Converted' AND (a.id IS NULL OR c.id IS NULL OR c.account_id != a.id OR l.company != a.name)")
    assert bad == []
    assert q1(site, "SELECT COUNT(*) AS n FROM leads WHERE status = 'Disqualified' AND disqualified_reason IS NULL")["n"] == 0
    assert q1(site, "SELECT COUNT(*) AS n FROM activities WHERE lead_id IS NOT NULL")["n"] >= 40


def test_lead_work_bulk_and_disqualify(fresh):
    site = fresh
    b = site.browser()
    ids = [r["id"] for r in site.state("/sql?q=SELECT id FROM leads WHERE status = 'New' AND owner_id IS NULL ORDER BY id LIMIT 2")]
    r = b.post("/leads/bulk", {"ids": [str(i) for i in ids], "action": "assign", "owner_id": "", "next": "/leads"})
    assert "Choose the new owner." in r.text
    r = b.post("/leads/bulk", {"ids": [str(i) for i in ids], "action": "assign", "owner_id": "4", "next": "/leads"})
    assert "Assigned 2 leads to Devin Achebe." in r.text
    ch = {x["id"]: x for x in site.state("/leads/changed")}
    assert set(ch) == set(ids) and all(ch[i]["owner"] == "Devin Achebe" and ch[i]["seed_owner_id"] is None for i in ids)
    r = b.post("/leads/bulk", {"action": "assign", "owner_id": "4", "next": "/leads"})
    assert "Select at least one lead" in r.text
    # a logged call moves a New lead to Working
    lid = ids[0]
    r = b.post("/leads/%d/activity" % lid, {"type": "Call", "subject": "Intro call", "date": "2026-10-19", "outcome": "Connected"})
    assert "The lead is now Working." in r.text
    assert site.state("/leads?status=Working&name=%s" % q1(site, "SELECT first || ' ' || last AS n FROM leads WHERE id = %d" % lid)["n"].replace(" ", "%20"))
    r = b.post("/leads/%d/disqualify" % ids[1], {"reason": ""})
    assert "Choose a reason before disqualifying" in r.text
    r = b.post("/leads/%d/disqualify" % ids[1], {"reason": "Too small for us"})
    assert "Disqualified" in r.text
    assert [x for x in site.state("/leads/changed") if x["id"] == ids[1]][0]["status"] == "Disqualified"


def test_convert_lead_new_and_existing_account(fresh):
    site = fresh
    b = site.browser()
    ld = q1(site, "SELECT * FROM leads WHERE status = 'Working' AND company NOT IN (SELECT name FROM accounts) ORDER BY id LIMIT 1")
    r = b.post("/leads/%d/convert" % ld["id"], {"account_mode": "new", "create_deal": "1", "deal_name": "%s, office fit-out" % ld["company"],
                                                "amount": "95000", "close_date": "2026-01-15", "stage": "Qualified", "type": "Office fit-out", "owner_id": "2"})
    assert "An open deal cannot close in the past." in r.text
    r = b.post("/leads/%d/convert" % ld["id"], {"account_mode": "new", "create_deal": "1", "deal_name": "%s, office fit-out" % ld["company"],
                                                "amount": "95000", "close_date": "2027-01-15", "stage": "Discovery", "type": "Office fit-out", "owner_id": "2"})
    assert "Converted %s %s" % (ld["first"], ld["last"]) in r.text and "/deals/" in b.path
    conv = [x for x in site.state("/leads/changed") if x["id"] == ld["id"]][0]
    assert conv["status"] == "Converted" and conv["account_id"] and conv["deal_id"] and conv["t_wall"]
    d = site.state("/deal/%d" % conv["deal_id"])
    assert d["stage"] == "Discovery" and d["amount"] == 95000 and d["account"] == ld["company"] and d["new"]
    assert site.state("/accounts/new")[0]["name"] == ld["company"]
    moved = q1(site, "SELECT COUNT(*) AS n FROM activities WHERE lead_id = %d AND contact_id IS NULL" % ld["id"])["n"]
    assert moved == 0
    # a lead from a company that is already an account
    dup = q1(site, "SELECT l.*, a.id AS acc FROM leads l JOIN accounts a ON LOWER(a.name) = LOWER(l.company) WHERE l.status IN ('New', 'Working') LIMIT 1")
    assert "Possible duplicate" in b.get("/leads/%d" % dup["id"]).text
    r = b.post("/leads/%d/convert" % dup["id"], {"account_mode": "new", "owner_id": "2"})
    assert "already exists. Choose Add to an existing account." in r.text
    r = b.post("/leads/%d/convert" % dup["id"], {"account_mode": "existing", "account_id": str(dup["acc"]), "owner_id": "2"})
    assert "Converted" in r.text and b.path == "/accounts/%d" % dup["acc"]
    assert q1(site, "SELECT status, deal_id, account_id FROM leads WHERE id = %d" % dup["id"]) == {"status": "Converted", "deal_id": None, "account_id": dup["acc"]}


def test_products_quote_and_email(fresh):
    site = fresh
    b = site.browser()
    deal = q1(site, "SELECT d.id, d.amount FROM deals d WHERE d.stage = 'Proposal' AND EXISTS (SELECT 1 FROM deal_lines l WHERE l.deal_id = d.id) "
                    "AND d.contact_id IN (SELECT id FROM contacts WHERE do_not_email = 0 AND email IS NOT NULL) ORDER BY d.id LIMIT 1")
    lines = site.state("/deal/%d/lines" % deal["id"])
    assert lines["total"] == deal["amount"] == lines["amount"]
    first = lines["lines"][0]
    form = {"sync_amount": "1"}
    for l in lines["lines"]:
        form.update({"qty_%d" % l["id"]: str(int(l["qty"])), "price_%d" % l["id"]: str(l["unit_price"]), "disc_%d" % l["id"]: "%g" % l["discount_pct"]})
    r = b.post("/deals/%d/products" % deal["id"], dict(form, **{"disc_%d" % first["id"]: "40"}))
    assert "Discounts over 15% need the sales manager." not in r.text      # the signed-in manager may
    b.get("/signout")
    b.post("/signin", {"email": "casey.morrow@fernlow.test", "password": "quoralis2026", "next": "/"})
    r = b.post("/deals/%d/products" % deal["id"], dict(form, **{"disc_%d" % first["id"]: "40"}))
    assert "Discounts over 15% need the sales manager." in r.text
    r = b.post("/deals/%d/products" % deal["id"], dict(form, **{"qty_%d" % first["id"]: str(int(first["qty"]) + 10)}))
    assert "Saved the products." in r.text
    after = site.state("/deal/%d/lines" % deal["id"])
    assert after["total"] == deal["amount"] + 10 * first["unit_price"] == after["amount"]
    r = b.post("/deals/%d/products/add" % deal["id"], {"product_id": "", "qty": "1"})
    assert "Choose a product from the price book." in r.text
    pid = q1(site, "SELECT id FROM products WHERE code = 'WARR-3'")["id"]
    b.post("/deals/%d/products/add" % deal["id"], {"product_id": str(pid), "qty": "1"})
    assert site.state("/deal/%d/lines" % deal["id"])["lines"][-1]["code"] == "WARR-3"
    # a new quote version supersedes the sent one
    r = b.post("/deals/%d/quotes" % deal["id"], {})
    m = re.search(r"Created quote (FQ-26-\d{4}) \(version (\d+)", r.text)
    assert m
    qno = m.group(1)
    ch = {x["quote_no"]: x for x in site.state("/quotes/changed")}
    assert ch[qno]["status"] == "Draft" and ch[qno]["new"] and any(x["status"] == "Superseded" and not x["new"] for x in ch.values())
    pdf = b.get("/quotes/%s.pdf" % qno)
    assert pdf.body[:5] == b"%PDF-" and qno in pdf_text(pdf.body) and "Fernlow Workspace Co." in pdf_text(pdf.body)
    # email it with a template: the fields are filled in, the quote is attached and becomes Sent
    c = q1(site, "SELECT c.id, c.first, c.email FROM contacts c JOIN deals d ON d.contact_id = c.id WHERE d.id = %d" % deal["id"])
    r = b.get("/contacts/%d/email?deal=%d&quote=%s&template=3" % (c["id"], deal["id"], qno))
    assert "Hi %s," % c["first"] in r.text and "{first_name}" not in r.text
    r = b.post("/contacts/%d/email" % c["id"], {"subject": "Proposal for {account}", "body": "Hi {first_name}, attached.", "deal_id": str(deal["id"]), "quote": qno})
    assert "Some template fields are still in braces" in r.text
    r = b.post("/contacts/%d/email" % c["id"], {"subject": "Your proposal", "body": "Hi %s, the proposal is attached." % c["first"], "deal_id": str(deal["id"]),
                                                "quote": qno, "template": "3"})
    assert "Quote %s attached." % qno in r.text
    em = site.state("/emails")[-1]
    assert em["attachment"] == "Quote %s.pdf" % qno and em["template"] == "3" and em["to"] == c["email"]
    assert [x for x in site.state("/quotes/changed") if x["quote_no"] == qno][0]["status"] == "Sent"
    r = b.post("/quotes/%s/status" % qno, {"status": "Draft"})
    assert "cannot be marked draft" in r.text
    b.post("/quotes/%s/status" % qno, {"status": "Accepted"})
    assert [x for x in site.state("/quotes/changed") if x["quote_no"] == qno][0]["status"] == "Accepted"


def test_files_upload_and_download(fresh):
    site = fresh
    b = site.browser()
    d = q1(site, "SELECT id, account_id FROM deals WHERE stage = 'Negotiation' ORDER BY id LIMIT 1")
    data = b"%PDF-1.4 a client markup\n"
    r = b.post_multipart("/deals/%d/files" % d["id"], {"description": "Client markup of the plan"}, {"file": ("markup v2.pdf", data, "application/pdf")})
    assert "Uploaded markup v2.pdf." in r.text
    f = site.state("/files/new")[0]
    import hashlib
    assert f["name"] == "markup v2.pdf" and f["sha256"] == hashlib.sha256(data).hexdigest() and f["deal_id"] == d["id"] and f["t_wall"]
    got = b.get("/files/%d/download" % f["id"])
    assert got.body == data and 'filename="markup v2.pdf"' in got.headers["Content-Disposition"]
    seeded = q1(site, "SELECT id, name FROM files WHERE kind = 'floorplan' LIMIT 1")
    pdf = b.get("/files/%d/download" % seeded["id"])
    assert pdf.body[:5] == b"%PDF-" and "For pricing only" in pdf_text(pdf.body)
    r = b.post_multipart("/accounts/%d/files" % d["account_id"], {}, {})
    assert "Choose a file to upload." in r.text
    assert "markup v2.pdf" in b.get("/accounts/%d" % d["account_id"]).text


def test_contact_import(fresh):
    site = fresh
    b = site.browser()
    known = q1(site, "SELECT c.email, a.name FROM contacts c JOIN accounts a ON a.id = c.account_id WHERE c.email IS NOT NULL LIMIT 1")
    rows = [["Full name", "Company", "E-mail", "Job title", "Cell"],
            ["Adele Brightwater", "Quenby Robotics", "adele.brightwater@quenbyrobotics.test", "Facilities Lead", "(503) 555-0177"],
            ["Known Person", known["name"], known["email"], "", ""],
            ["Nell Carver", "Brand New Studio LLC", "nell@brandnewstudio.test", "Office Manager", ""],
            ["Bad Row", "Quenby Robotics", "not-an-email", "", ""],
            ["Solo", "Quenby Robotics", "", "", ""]]
    xl = tabular.xlsx_bytes(rows[0], rows[1:])
    r = b.post_multipart("/contacts/import", {}, {"file": ("expo leads.xlsx", xl, tabular.XLSX_TYPE)})
    assert "Map the columns of expo leads.xlsx" in r.text and "5 rows found" in r.text
    iid = int(b.path.rsplit("/", 1)[1])
    page_forms = [f for f in forms(r.text) if f["action"] == "/contacts/import/%d" % iid][0]
    guessed = [page_forms["fields"]["map_%d" % i] for i in range(5)]
    assert guessed == ["full", "account", "email", "title", "mobile"]
    r = b.post("/contacts/import/%d" % iid, dict(page_forms["fields"], map_1="email"))
    assert "Two columns are set to Email" in r.text
    r = b.post("/contacts/import/%d" % iid, dict(page_forms["fields"], dupes="skip"))
    assert "Import finished: 1 created, 0 updated, 1 skipped, 3 failed." in r.text
    res = site.state("/imports")[0]
    assert [e[0] for e in res["result"]["errors"]] == [4, 5, 6] and "Create it first" in res["result"]["errors"][0][1]
    # again with new accounts allowed and duplicates updated
    r = b.post_multipart("/contacts/import", {}, {"file": ("expo leads.csv", ",".join(rows[0]).encode() + b"\n" + b"\n".join(",".join(x).encode() for x in rows[1:]), "text/csv")})
    iid2 = int(b.path.rsplit("/", 1)[1])
    f2 = [f for f in forms(r.text) if f["action"] == "/contacts/import/%d" % iid2][0]["fields"]
    r = b.post("/contacts/import/%d" % iid2, dict(f2, dupes="update", create_accounts="1"))
    assert "1 created, 2 updated, 0 skipped, 2 failed" in r.text
    assert "Brand New Studio LLC" in [a["name"] for a in site.state("/accounts/new")]
    r = b.post_multipart("/contacts/import", {}, {"file": ("list.ods", b"PK\x03\x04", "application/octet-stream")})
    assert "OpenDocument" in r.text


def test_bulk_deals_and_tasks(fresh):
    site = fresh
    b = site.browser()
    open_ids = [r["id"] for r in site.state("/sql?q=SELECT id FROM deals WHERE stage = 'Qualified' ORDER BY id LIMIT 2")]
    won = q1(site, "SELECT id FROM deals WHERE stage = 'Closed won' LIMIT 1")["id"]
    ids = [str(i) for i in open_ids + [won]]
    r = b.post("/deals/bulk", {"ids": ids, "action": "close", "close_date": "2026-01-01", "next": "/deals"})
    assert "cannot close in the past" in r.text
    r = b.post("/deals/bulk", {"ids": ids, "action": "stage", "stage": "Discovery", "next": "/deals"})
    assert "Moved 2 deals to Discovery. 1 closed deal left as it was." in r.text
    ch = {d["id"]: d for d in site.state("/deals/changed")}
    assert set(ch) == set(open_ids) and all(ch[i]["stage"] == "Discovery" and ch[i]["probability"] == 25 for i in open_ids)
    r = b.post("/deals/bulk", {"ids": ids[:2], "action": "owner", "owner_id": "5", "next": "/deals"})
    assert "Gave 2 deals to Grant Whitaker." in r.text
    tids = [str(r["id"]) for r in site.state("/sql?q=SELECT id FROM tasks WHERE status = 'Open' AND user_id = 1 ORDER BY id LIMIT 2")]
    r = b.post("/tasks/bulk", {"ids": tids, "action": "complete", "next": "/tasks"})
    assert "Completed 2 tasks." in r.text
    assert {str(t["id"]) for t in site.state("/tasks/changed") if t["status"] == "Completed"} >= set(tids)
    r = b.post("/tasks/bulk", {"ids": tids, "action": "complete", "next": "/tasks"})
    assert "Only open tasks can be changed." in r.text


def test_templates_and_lead_report(fresh):
    site = fresh
    b = site.browser()
    r = b.post("/settings/templates/new", {"name": "Intro after a referral", "subject": "x", "body": "y"})
    assert "Another template has this name." in r.text and "Write the body" in r.text
    r = b.post("/settings/templates/new", {"name": "Expo follow-up", "category": "Follow-up", "subject": "Good to meet you at the Expo, {first_name}",
                                           "body": "Hi {first_name},\n\nThanks for stopping by our stand.\n\n{my_name}"})
    assert "Saved the template Expo follow-up." in r.text
    assert [t["name"] for t in site.state("/templates") if t["is_new"]] == ["Expo follow-up"]
    r = b.get("/reports/leads?period=last_12")
    t = visible_text(r.text)
    n = q1(site, "SELECT COUNT(*) AS n FROM leads WHERE created >= '2025-11-01' AND created <= '2026-10-20'")["n"]
    assert ("Total %d" % n) in t and "Lead funnel" in t and '<svg class="chart"' in r.text
    csvr = b.get("/reports/leads.csv?period=last_12")
    rows = list(csv.reader(io.StringIO(csvr.text.lstrip("﻿"))))
    assert rows[0][:3] == ["Source", "Leads", "Open"] and sum(int(x[1]) for x in rows[1:]) == n


def test_every_form_survives_an_empty_post(fresh):
    site = fresh
    b = site.browser()
    seen = set()
    lead = q1(site, "SELECT id FROM leads WHERE status = 'Working' LIMIT 1")["id"]
    deal = q1(site, "SELECT deal_id FROM quotes WHERE status = 'Sent' LIMIT 1")["deal_id"]
    for p in PAGES + NEW_PAGES + ["/leads/%d" % lead, "/leads/%d/convert" % lead, "/deals/%d" % deal, "/deals/%d/products" % deal]:
        for f in forms(b.get(p).text):
            if f["method"] != "post" or f["action"] in seen or not f["action"].startswith("/"):
                continue
            seen.add(f["action"])
            r = b.post(f["action"], {k: "" for k in f["fields"]})
            assert r.status in (200, 400, 404), (f["action"], r.status, r.text[:300])
    assert len(seen) >= 25
    assert "Traceback" not in site.server_log()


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


def test_agent_tools_pipeline_lead_quote_and_import(fresh, agent, tmp_path):
    site = fresh
    base = site.base
    agent.do("open_url", url=base + "/pipeline")
    agent.do("click", target="Gable Hill Charter School, office fit-out")
    agent.do("click", target="Mark won")
    assert site.state("/deal/56")["stage"] == "Closed won"
    agent.do("open_url", url=base + "/")
    agent.do("click", target="Complete", near="Review Q4 forecast with the team")
    agent.do("open_url", url=base + "/leads?status=open&owner=none")
    name = agent.js("document.querySelector('tbody tr td:nth-child(2) a strong').textContent")
    agent.do("fill_form", fields=[{"field": "Select " + name, "value": "on"}, {"field": "Bulk action", "value": "Assign an owner"},
                                  {"field": "New owner", "value": "Devin Achebe"}], submit="Apply to selected")
    assert "Assigned 1 lead to Devin Achebe." in agent.text()
    agent.do("fill_form", fields=[{"field": "Search leads", "value": name}, {"field": "Owner", "value": "Anyone"}], submit="Apply")
    agent.do("click", target=name)
    agent.do("click", target="Convert lead")
    agent.do("fill_form", fields=[{"field": "Amount", "value": "64000"}, {"field": "Close date", "value": "2027-02-26"}], submit="Convert lead")
    conv = [x for x in site.state("/leads/changed") if x["status"] == "Converted"]
    assert len(conv) == 1 and conv[0]["owner"] == "Devin Achebe" and site.state("/deal/%d" % conv[0]["deal_id"])["amount"] == 64000
    agent.do("open_url", url=base + "/deals/99")
    agent.do("click", target="Edit products")
    agent.do("fill_form", fields=[{"field": "Quantity, line 1", "value": "80"}], submit="Save products")
    agent.do("click", target="Create quote")
    agent.do("click", target="Email this quote")
    agent.do("click", target="Send")
    em = site.state("/emails")[-1]
    assert em["attachment"].startswith("Quote FQ-26-") and em["template"] == "3"
    f = tmp_path / "people.csv"
    f.write_text("First name,Last name,Company,Email\nWilla Sterling,,Quenby Robotics,willa@quenbyrobotics.test\nWade,Novak,Quenby Robotics,wade.novak@quenbyrobotics.test\n")
    agent.do("open_url", url=base + "/contacts/import")
    agent.do("fill_form", fields=[{"field": "Contacts file", "value": str(f)}], submit="Upload and map columns")
    agent.do("fill_form", fields=[{"field": "When the email address is already in Quoralis", "value": "Update the existing contact"}], submit="Import contacts")
    res = site.state("/imports")[0]["result"]
    assert res["created"] == 1 and len(res["errors"]) == 1
    agent.do("open_url", url=base + "/reports/pipeline")
    agent.do("download", link="Export CSV")
    assert os.listdir(agent.chrome.downloads) == ["pipeline-2026-10-19.csv"]
    assert [e["action"] for e in site.state("/exports")] == ["report.exported"]


def test_agent_tools_data_export_progress_in_place(agent, tmp_path):
    """In a real Chrome: the export page updates its bar and message in place while the job runs (no reload), then a
 Download button appears that the agent's download tool saves."""
    import json as _json
    import time as _time
    seed = tmp_path / "seed"
    seed.mkdir()
    os.symlink(os.path.join(WORLD, "data", "sites", "crm", "seed.json"), str(seed / "seed.json"))
    (seed / "overlay.json").write_text(_json.dumps({"meta": {"data_export": {"queue_s": 1, "rows_per_s": 100, "min_s": 3, "max_s": 6}}}))
    s = SiteProcess("crm", seed_dir=str(seed)).start()
    try:
        for f in os.listdir(agent.chrome.downloads):
            os.remove(os.path.join(agent.chrome.downloads, f))
        agent.do("open_url", url=s.base + "/settings")
        agent.do("click", target="Data export")
        agent.do("fill_form", fields=[{"field": "Records", "value": "Deals"}, {"field": "Format", "value": "Spreadsheet (.xlsx)"}],
                 submit="Start export")
        assert agent.path() == "/settings/export/1"
        agent.js("window.__stay = 1")
        seen = set()
        t0 = _time.time()
        while _time.time() - t0 < 10:
            seen.add(agent.js("document.querySelector('[data-exp-status]').textContent"))
            if "Ready" in seen:
                break
            _time.sleep(0.5)
        assert {"Preparing", "Ready"} <= seen and agent.js("window.__stay") == 1      # updated in place
        assert "Ready: 313 rows" in agent.text()
        t0 = _time.time()                                                  # the top bar follows within 3 s
        while agent.js("document.querySelector('[data-exp-running]').textContent") != "Export 1 ready" and _time.time() - t0 < 6:
            _time.sleep(0.5)
        assert agent.js("document.querySelector('[data-exp-running]').textContent") == "Export 1 ready"
        assert [h for h in s.state("/history") if h["path"].endswith("/status")] == []   # polls are not pages
        agent.do("download", link="Download quoralis-deals-2026-10-19.xlsx")
        assert os.listdir(agent.chrome.downloads) == ["quoralis-deals-2026-10-19.xlsx"]
        assert s.state("/data-exports")[0]["downloads"] == 1
    finally:
        s.stop()


def test_seed_never_records_the_future():
    """Nothing the seed says already happened (placed, paid, answered, uploaded, completed, logged...) is later than the
 site's "now"; only plans (due dates, close dates, booked meetings, delivery estimates) may lie ahead."""
    import json as _json
    import re as _re
    past = _re.compile(r"^(created|placed|issued|paid|answered|asked|uploaded|shipped|delivered|changed|completed|sent|responded"
                       r"|read|closed|logged|updated|approved|cancelled|converted|submitted|added|posted|date)(_at)?$")
    with open(os.path.join(WORLD, "data", "sites", "crm", "seed.json"), encoding="utf-8") as f:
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


# section: the CRM's emails, through local mail server (its SMTP code, run in this process)
@pytest.fixture
def post_office(tmp_path):
    import threading
    sys.path.insert(0, os.path.join(WORLD, "src", "vm", "mail"))
    import mailserver
    from sitekit.testclient import free_port
    cfg = mailserver.load_config(overrides={"smtp_port": free_port(), "mail_root": str(tmp_path / "mail"),
                                            "local_addresses": ["sofia.lindqvist@fernlow.test"]})
    os.makedirs(cfg["mail_root"])
    srv = mailserver.SMTPServer(cfg, mailserver.Log(str(tmp_path / "mail" / "server.log")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield cfg, mailserver
    srv.shutdown()
    srv.server_close()


def test_quote_email_goes_out_with_its_pdf_and_a_copy(post_office, tmp_path):
    """With meta.mail set, "Send" mails the contact through the post office with the quote PDF attached, and "Send me a
 copy" drops a copy into the signed-in user's inbox."""
    import email as _email
    import json as _json
    cfg, mailserver = post_office
    seed = tmp_path / "seed"
    seed.mkdir()
    os.symlink(os.path.join(WORLD, "data", "sites", "crm", "seed.json"), str(seed / "seed.json"))
    (seed / "overlay.json").write_text(_json.dumps({"meta": {"mail": {"smtp": "127.0.0.1:%d" % cfg["smtp_port"]}}}))
    s = SiteProcess("crm", seed_dir=str(seed)).start()
    try:
        b = s.browser()
        q = q1(s, "SELECT q.quote_no, d.id AS deal_id, d.contact_id FROM quotes q JOIN deals d ON d.id = q.deal_id WHERE q.quote_no = 'FQ-26-0715'")
        c = q1(s, "SELECT id, first, last, email FROM contacts WHERE id = %d" % q["contact_id"])
        r = b.post("/contacts/%d/email" % c["id"], {"subject": "Your proposal", "body": "Hi %s, the proposal is attached." % c["first"],
                                                    "deal_id": str(q["deal_id"]), "quote": q["quote_no"], "bcc_me": "1"})
        assert "Quote FQ-26-0715 attached." in r.text
        sent = s.state("/mail")
        assert len(sent) == 1 and sent[0]["sent"] and sent[0]["attachments"] == "Quote FQ-26-0715.pdf"
        assert c["email"] in sent[0]["to"] and "sofia.lindqvist@fernlow.test" in sent[0]["cc"]
        spool = mailserver.read_spool(cfg["mail_root"])
        assert len(spool) == 1 and spool[0]["delivered_locally"] == ["sofia.lindqvist@fernlow.test"]
        assert sorted(spool[0]["rcpt_to"]) == sorted([c["email"], "sofia.lindqvist@fernlow.test"])
        inbox = os.path.join(cfg["mail_root"], "Maildir", "new")
        (f,) = os.listdir(inbox)
        m = _email.message_from_bytes(open(os.path.join(inbox, f), "rb").read())
        assert m["From"] == "Sofia Lindqvist <sofia.lindqvist@fernlow.test>" and m["Subject"] == "Your proposal"
        pdf = [p for p in m.walk() if p.get_filename() == "Quote FQ-26-0715.pdf"][0].get_payload(decode=True)
        assert "FQ-26-0715" in pdf_text(pdf)
    finally:
        s.stop()


# section: the data export job (a slow, visible background job: A18 and C9 in the professional family)
def test_data_export_queues_prepares_and_is_ready(post_office, tmp_path):
    """Start export: the job is Queued, then Preparing with rows done and seconds left, then Ready with a Download that
 serves the snapshot taken at the start; a "ready" email goes out when mail is on; the timer marks it Ready with no
 page open; cancel works; the download is refused before it is ready; and the default timing is tens of seconds."""
    import json as _json
    import time as _time
    import zipfile as _zip
    cfg, mailserver = post_office
    seed = tmp_path / "seed"
    seed.mkdir()
    os.symlink(os.path.join(WORLD, "data", "sites", "crm", "seed.json"), str(seed / "seed.json"))
    (seed / "overlay.json").write_text(_json.dumps({"meta": {"mail": {"smtp": "127.0.0.1:%d" % cfg["smtp_port"]},
                                                             "data_export": {"queue_s": 1, "rows_per_s": 1000, "min_s": 3, "max_s": 6}}}))
    s = SiteProcess("crm", seed_dir=str(seed)).start()
    try:
        b = s.browser()
        r = b.get("/settings/export")
        assert r.status == 200 and "Data export" in r.text and not unlabelled_fields(r.text) and "No exports yet." in r.text
        assert "/settings/export" in b.get("/settings").text and "/settings/export" in b.get("/reports").text
        r = b.post("/settings/export", {"records": "activities", "fmt": "csv", "owner": ""})
        assert b.path == "/settings/export/1" and "Export 1 started: 3,239 rows of activities are being prepared." in visible_text(r.text)
        assert "Waiting for a free export worker" in visible_text(r.text) and "Cancel export" in r.text and "/download" not in r.text
        assert "Export 1 running" in b.get("/deals").text                   # the bar at the top of every page
        r = b.get("/settings/export/1/download")
        assert "is not ready yet" in r.text and b.path == "/settings/export/1"
        _time.sleep(1.6)
        p = b.get("/settings/export/1/status").json()
        assert p["status"] == "Preparing" and 0 < p["rows_done"] < 3239 and 1 <= p["percent"] <= 99 and p["seconds_left"] >= 1
        assert "Preparing your file:" in p["message"] and p["download"] is None
        job = s.state("/data-exports")[0]
        assert job["status"] == "Preparing" and job["records"] == "activities" and job["rows_total"] == 3239
        _time.sleep(3.2)                                                    # nobody looks: the timer marks it Ready
        job = s.state("/data-exports")[0]
        assert job["status"] == "Ready" and job["percent"] == 100 and job["ready_at"]
        ready = [e for e in s.state("/events") if e["action"] == "data_export.ready"]
        assert len(ready) == 1
        mails = [m for m in s.state("/mail") if "export is ready" in m["subject"]]
        assert len(mails) == 1 and mails[0]["sent"] and "sofia.lindqvist@fernlow.test" in mails[0]["to"]
        r = b.get("/settings/export/1")
        assert "Download quoralis-activities-2026-10-19.csv" in r.text and "Export 1 running" not in r.text
        d = b.get("/settings/export/1/download")
        rows = list(csv.reader(io.StringIO(d.body.decode("utf-8-sig"))))
        assert d.headers["Content-Disposition"].endswith('"quoralis-activities-2026-10-19.csv"') and len(rows) == 3240
        assert rows[0][:3] == ["Date and time", "Type", "Subject"]
        assert [e for e in s.state("/exports") if e["action"] == "records.exported"][0]["detail"]["rows"] == 3239
        # everything as spreadsheets, one owner; then cancel it
        r = b.post("/settings/export", {"records": "all", "fmt": "xlsx", "owner": "2"})
        assert b.path == "/settings/export/2"
        r = b.post("/settings/export/2/cancel", {})
        assert "Export 2 cancelled." in visible_text(r.text) and s.state("/data-exports")[1]["status"] == "Cancelled"
        assert "was cancelled" in b.get("/settings/export/2/download").text
        r = b.post("/settings/export", {"records": "all", "fmt": "xlsx", "owner": "2"})
        _time.sleep(6.5)
        d = b.get("/settings/export/3/download")
        z = _zip.ZipFile(io.BytesIO(d.body))
        assert sorted(z.namelist()) == ["accounts.xlsx", "activities.xlsx", "contacts.xlsx", "deals.xlsx", "leads.xlsx", "tasks.xlsx"]
        deals = tabular.read_table("deals.xlsx", z.read("deals.xlsx"))
        owner = q1(s, "SELECT name FROM users WHERE id = 2")["name"]
        assert len(deals) > 1 and {row[6] for row in deals[1:]} == {owner}
        # refusals
        r = b.post("/settings/export", {"records": "everything", "fmt": "csv"})
        assert "Choose which records to export" in r.text
        r = b.post("/settings/export", {"records": "deals", "fmt": "csv", "owner": "999"})
        assert "Choose an owner from the list." in r.text
        assert b.get("/settings/export/99").status == 404
    finally:
        s.stop()


def test_data_export_default_timing_is_tens_of_seconds(fresh):
    """With the shared seed's timing: at least 20 s, longer for more rows (5 s queue plus 80 rows a second), at most 90 s."""
    b = fresh.browser()
    for rec in ("accounts", "activities", "all"):
        b.post("/settings/export", {"records": rec, "fmt": "csv"})
    got = [(j["records"], j["duration_s"], j["status"]) for j in fresh.state("/data-exports")]
    assert got == [("accounts", 20.0, "Queued"), ("activities", 45.5, "Queued"), ("all", 67.1, "Queued")]
    b.post("/settings/export/3/cancel", {})
    fresh.state("/reset", post=True)
    assert fresh.state("/data-exports") == []


