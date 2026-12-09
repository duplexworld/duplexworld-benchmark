# generates data/sites/intranet/seed.json (Fernlow Commons: people, leave, expenses, wiki, news, rooms)
"""Build the Fernlow Commons seed, deterministically.

Plain words: this writes the intranet's starting data for Fernlow Workspace Co.: 180 people in four offices with a
reporting tree, this year's leave balances and requests, nine months of expense claims with their lines and receipts,
the policy wiki, the announcements feed and six weeks of meeting-room bookings, all dated around the site's "today"
(Mon Oct 19, 2026). Run it on the host; the output is committed so scenario authors can read it.

 $PY src/sites/intranet/build_seed.py # writes data/sites/intranet/seed.json
 $PY src/sites/intranet/build_seed.py --check # rebuilds in memory and says whether the file is current
"""
import argparse
import datetime as dt
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import company  # noqa: E402
from company import POLICY, TODAY  # noqa: E402
import wiki_content  # noqa: E402

sys.path.insert(0, os.path.dirname(HERE))
from sitekit import fiction  # noqa: E402

WORLD = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
OUT = os.path.join(WORLD, "data", "sites", "intranet", "seed.json")
D = dt.date
NOW = dt.datetime(2026, 10, 19, 9, 30)

AVATARS = ["#2f6b4f", "#b5603c", "#3c6e91", "#8a5a9e", "#a2803a", "#4f7a3a", "#9c4a5a", "#2e7d7a", "#6b5b3e", "#56658a"]

HOLIDAYS = [
    ("2026-01-01", "New Year's Day"), ("2026-01-19", "Martin Luther King Jr. Day"), ("2026-05-25", "Memorial Day"),
    ("2026-06-19", "Juneteenth"), ("2026-07-03", "Independence Day (observed)"), ("2026-09-07", "Labor Day"),
    ("2026-11-26", "Thanksgiving Day"), ("2026-11-27", "Day after Thanksgiving"), ("2026-12-24", "Christmas Eve"),
    ("2026-12-25", "Christmas Day"),
    ("2027-01-01", "New Year's Day"), ("2027-01-18", "Martin Luther King Jr. Day"), ("2027-05-31", "Memorial Day"),
    ("2027-06-18", "Juneteenth (observed)"), ("2027-07-05", "Independence Day (observed)"), ("2027-09-06", "Labor Day"),
    ("2027-11-25", "Thanksgiving Day"), ("2027-11-26", "Day after Thanksgiving"), ("2027-12-23", "Christmas Eve (observed)"),
    ("2027-12-24", "Christmas Day (observed)"),
]
HOLIDAY_SET = {d for d, _ in HOLIDAYS}

LEAVE_TYPES = [
    ("VAC", "Vacation", 1, 1, "#2f6b4f", 1, "Paid time off for rest and holidays. Five or more days in a row need 14 days' notice."),
    ("SICK", "Sick leave", 1, 1, "#b5603c", 2, "When you or a family member are unwell."),
    ("PERS", "Personal day", 1, 1, "#3c6e91", 3, "For anything, including a holiday that is not on the company list."),
    ("VOL", "Volunteer day", 1, 1, "#8a5a9e", 4, "A day with a registered charity."),
    ("BRV", "Bereavement", 1, 0, "#6b5b3e", 5, "Up to 5 days for each loss."),
    ("JURY", "Jury duty", 1, 0, "#56658a", 6, "As long as the court needs you. Attach the summons."),
    ("PAR", "Parental leave", 1, 0, "#9c4a5a", 7, "Arranged with People & Culture."),
    ("UNP", "Unpaid leave", 0, 0, "#7d8597", 8, "By agreement with your manager."),
]

CATEGORIES = [
    # code, name, gl, cap cents, basis, needs attendees, mileage, sort, description
    ("AIR", "Airfare", "6110", None, "none", 0, 0, 1, "Flights are booked through Halcyra; a flight on a personal card needs a reason."),
    ("LODG", "Lodging", "6120", POLICY["hotel_cap_cents"], "night", 0, 0, 2, "Hotel nights, before taxes. Enter the number of nights."),
    ("MEAL", "Meals while travelling", "6130", POLICY["meal_daily_cap_cents"], "day", 0, 0, 3, "Your own meals on a travel day."),
    ("CLNT", "Client meals and entertainment", "6140", POLICY["client_meal_cap_per_head_cents"], "attendee", 1, 0, 4, "List every attendee and their company."),
    ("TEAM", "Team meals", "6145", 4000, "attendee", 1, 0, 5, "Internal team meals agreed with your manager."),
    ("MILE", "Mileage", "6150", None, "none", 0, 1, 6, "Your own car, %d cents per mile." % POLICY["mileage_cents_per_mile"]),
    ("PARK", "Parking and tolls", "6155", None, "none", 0, 0, 7, ""),
    ("TAXI", "Taxi and rideshare", "6160", None, "none", 0, 0, 8, ""),
    ("RAIL", "Rail and transit", "6165", None, "none", 0, 0, 9, ""),
    ("CAR", "Car rental and fuel", "6170", None, "none", 0, 0, 10, "Rental cars and their fuel. Company vans use the fuel card."),
    ("SUPP", "Project supplies and samples", "6210", None, "none", 0, 0, 11, "Use the project code."),
    ("SOFT", "Software and subscriptions", "6220", None, "none", 0, 0, 12, "Ask IT before buying software."),
    ("TRNG", "Training and conferences", "6230", None, "none", 0, 0, 13, "From your learning budget."),
    ("PHON", "Phone and internet", "6240", 4000, "month", 0, 0, 14, "Up to $40.00 a month toward your own phone plan."),
    ("POST", "Postage and shipping", "6250", None, "none", 0, 0, 15, ""),
    ("OTHR", "Other", "6290", None, "none", 0, 0, 16, "Say what it was in the description."),
]

RESTAURANTS = ["Larkhaven Bistro", "Pellmore Tavern", "Fennimore Noodle House", "Brindle Street Diner", "Osprey Point Grill",
               "Marrowbone Kitchen", "Tallow & Rye", "Quillon Taqueria", "The Sorrel Room", "Gantry Hall Eatery",
               "Wexley Pho", "Halberd Smokehouse", "Lantry Bakeshop", "Nettle & Fig", "Corbel Ramen"]
CAFES = ["Saltmarsh Coffee Roasters", "Millrace Coffee", "Brightcup Cafe", "Kestrel Espresso"]
TAXIS = ["Lumo Rides", "Rosewood Cab Co.", "Cityline Taxi PDX"]
PARKING = ["Parkwell Garage", "Kestrel Ave Garage", "Airport Economy Lot", "Lantry Street Parking"]
HOTELS = ["The Brickline Hotel", "Halden Suites", "Quarry House Hotel", "Northlight Lodge", "Tidewell Inn", "Kestwell Court Hotel"]
AIRLINES = ["Corvane Air", "Altamere Airlines", "Velloran Airways", "Brightmere Air", "Tessaline"]
CAR_RENTAL = ["Arrowcrest Car Rental", "Pinewheel Rent-A-Car"]
SUPPLY = ["Tarnwick Supply", "Ostler Hardware", "Fabric Library NW", "Sample Room Tile Co."]
TRAININGS = ["Pacific Workplace Design Forum", "Healthcare Interiors Summit", "Revit Advanced Workshop", "OSHA 30 refresher"]

# The project codes used on expense lines and orders: Fernlow's key clients (fiction.KEY_CLIENTS) with a job each.
PROJECT_KINDS = ["office refit", "clinic fit-out", "new studio", "furniture refresh", "reception redesign",
                 "workplace strategy", "taproom build-out", "lab and office", "training rooms", "phase 2"]


def iso(d):
    return d.isoformat()


NOW_ISO = NOW.isoformat(timespec="seconds")


def clamp_times(rows, keys):
    """No record is stamped after the site's 'now' (Oct 19, 9:30 AM): a later time moves to that morning, in order."""
    for r in rows:
        prev = None
        for i, k in enumerate(keys):
            v = r.get(k)
            if not v:
                continue
            if v > NOW_ISO:
                v = "2026-10-19T%02d:%02d:00" % divmod(7 * 60 + 10 + 30 * i, 60)
            if prev and v < prev:
                v = prev
            r[k] = v
            prev = v


def ts(d, h=9, m=0):
    return dt.datetime(d.year, d.month, d.day, h, m).isoformat(timespec="seconds")


def working_days(a, b, start_part="full", end_part="full"):
    n = 0.0
    d = a
    while d <= b:
        if d.weekday() < 5 and iso(d) not in HOLIDAY_SET:
            n += 1
        d += dt.timedelta(days=1)
    if start_part == "pm" and a.weekday() < 5 and iso(a) not in HOLIDAY_SET:
        n -= 0.5
    if end_part == "am" and b.weekday() < 5 and iso(b) not in HOLIDAY_SET and b != a:
        n -= 0.5
    return n


def next_workday(d):
    while d.weekday() >= 5 or iso(d) in HOLIDAY_SET:
        d += dt.timedelta(days=1)
    return d


def build():
    rng = random.Random(company.RNG_SEED + 1)
    people = company.build_people()
    by_key = {p["key"]: p for p in people}
    reports = {}
    for p in people:
        if p["manager_id"]:
            reports.setdefault(p["manager_id"], []).append(p["id"])
    T = {}

    # who a fresh browser is signed in as is meta.autologin; a scenario's overlay can add a settings row 'autologin'
    T["settings"] = [{"k": "company_name", "v": "Fernlow Workspace Co."},
                     {"k": "site_name", "v": "Fernlow Commons"},
                     {"k": "policy", "v": json.dumps(POLICY, sort_keys=True)}]
    T["offices"] = [dict(code=o[0], name=o[1], line1=o[2], line2=o[3], city=o[4], state=o[5], zip=o[6], phone=o[7],
                         floors=o[8], tz=o[9]) for o in company.OFFICES]
    heads = {}
    for p in people:
        if p["mgr_key"] in (None, "renata.hale", "helena.brightwater") and p["dept"] not in heads:
            heads[p["dept"]] = p["id"]
    heads["EXEC"] = by_key["renata.hale"]["id"]
    T["departments"] = [dict(code=c, name=n, cost_center=cc, head_id=heads.get(c), description=desc)
                        for c, n, cc, desc in company.DEPARTMENTS]

    bios = {
        "renata.hale": "Started Fernlow in 2009 with two designers and a borrowed van. Still reviews every proposal over $250,000.",
        "imani.caldwell": "Runs the Portland Studio: rooms, deliveries, visitors, the kitchens and anything that breaks.",
        "lee.andersen": "Leads Fernlow's design practice across the three studios. Healthcare interiors and acoustics.",
        "dana.okafor": "Workplace strategy and space planning for healthcare and professional services clients.",
        "tobias.wren": "Operations: offices, purchasing, fleet and vendors.",
        "ellen.marsh": "Leads Project Delivery: every project from signed design to handover.",
        "ruth.ambrose": "Finance, payroll and the annual audit.",
        "gideon.thorne": "People & Culture: hiring, benefits, leave and learning.",
    }
    T["people"] = []
    for p in people:
        T["people"].append(dict(
            id=p["id"], handle=p["key"], first=p["first"], last=p["last"], pronouns=p["pronouns"] or None,
            title=p["title"], dept=p["dept"], office=p["office"], manager_id=p["manager_id"], email=p["email"],
            ext=p["ext"], mobile=p["mobile"], desk=p["desk"], start_date=p["start_date"], birthday=p["birthday"],
            employment=p["employment"], employee_no=p["employee_no"], skills=p["skills"], bio=bios.get(p["key"]),
            status="active", avatar=AVATARS[p["id"] % len(AVATARS)]))
    roles = {"imani.caldwell": "admin", "ruth.ambrose": "finance", "rosa.quint": "finance", "gideon.thorne": "people",
             "kenji.halvorsen": "admin"}
    T["accounts"] = [dict(email=p["email"], person_id=p["id"], password="fernlow2026", role=roles.get(p["key"], "employee"),
                          last_signin=None) for p in people]
    T["holidays"] = [dict(date=d, name=n) for d, n in HOLIDAYS]
    T["leave_types"] = [dict(code=c, name=n, paid=pd, tracked=tr, color=col, sort=s, description=desc)
                        for c, n, pd, tr, col, s, desc in LEAVE_TYPES]

    # leave balances and requests (2026)
    balances, requests = [], []
    seq = 400
    for p in people:
        years = (TODAY - D.fromisoformat(p["start_date"])).days / 365.25
        vac = 25 if years >= 7 else (20 if years >= 3 else 15)
        if p["employment"] == "Intern":
            vac = 5
        start = D.fromisoformat(p["start_date"])
        if start.year == 2026:   # pro-rated in the first year
            vac = round(vac * (12 - start.month + 1) / 12.0 * 2) / 2.0
        carried = 0 if start.year == 2026 else rng.choice([0, 0, 1, 2, 3, 3.5, 4, 5])
        balances.append(dict(person_id=p["id"], type_code="VAC", year=2026, entitled=vac, carried=carried, adjusted=0))
        balances.append(dict(person_id=p["id"], type_code="SICK", year=2026, entitled=10, carried=0, adjusted=0))
        balances.append(dict(person_id=p["id"], type_code="PERS", year=2026, entitled=2, carried=0, adjusted=0))
        balances.append(dict(person_id=p["id"], type_code="VOL", year=2026, entitled=2, carried=0, adjusted=0))
        # requests: past vacation, some sick, future vacation (approved or pending)
        taken = []

        def add_req(tc, a, b, status, sp="full", ep="full", note=None, created=None):
            nonlocal seq
            if any(not (b < x[0] or a > x[1]) for x in taken):
                return
            days = working_days(a, b, sp, ep)
            if days <= 0:
                return
            taken.append((a, b))
            seq += rng.randint(1, 3)
            mgr = p["manager_id"]
            created = created or (a - dt.timedelta(days=rng.randint(9, 40)))
            created = min(created, TODAY - dt.timedelta(days=1)) if status != "pending" else min(created, TODAY)
            decided = None
            if status in ("approved", "rejected"):
                decided = ts(min(created + dt.timedelta(days=rng.randint(0, 2)), TODAY), rng.randint(9, 17), rng.choice([5, 20, 40]))
            requests.append(dict(
                id=len(requests) + 1, ref="LV-26-%04d" % seq, person_id=p["id"], type_code=tc, start_date=iso(a),
                end_date=iso(b), start_part=sp, end_part=ep, days=days, note=note, cover_id=None, status=status,
                approver_id=mgr if mgr else None, created_at=ts(created, rng.randint(8, 17), rng.randint(0, 59)),
                decided_at=decided,
                decision_note=None if status != "rejected" else "Clashes with the install week, can we look at the week after?"))
            return days

        used_vac = 0
        target = min(vac + carried - 1, rng.uniform(4, vac + carried - 2))
        tries = 0
        while used_vac < target and tries < 12:
            tries += 1
            a = next_workday(D(2026, 1, 5) + dt.timedelta(days=rng.randint(0, 340)))
            ln = rng.choice([1, 1, 2, 3, 4, 5, 5, 9])
            b = a + dt.timedelta(days=ln - 1)
            if b.year > 2026:
                continue
            if b < TODAY:
                st = "approved" if rng.random() > 0.03 else "cancelled"
            else:
                st = "approved" if (a - TODAY).days > 25 and rng.random() < 0.7 else ("pending" if rng.random() < 0.6 else "approved")
            note = rng.choice([None, None, "Family visit", "Trip to the coast", "Wedding", "Moving house", "School break",
                               "Long weekend", None])
            d = add_req("VAC", a, b, st, note=note)
            if d and st in ("approved", "pending"):
                used_vac += d
        for _ in range(rng.choice([0, 0, 1, 1, 2, 3])):
            a = next_workday(D(2026, 1, 5) + dt.timedelta(days=rng.randint(0, (TODAY - D(2026, 1, 5)).days - 3)))
            b = a + dt.timedelta(days=rng.choice([0, 0, 0, 1, 2]))
            add_req("SICK", a, b, "approved", note=rng.choice([None, "Flu", "Doctor's appointment", "Child sick"]),
                    created=b + dt.timedelta(days=1))
        if rng.random() < 0.35:
            a = next_workday(D(2026, 2, 1) + dt.timedelta(days=rng.randint(0, 300)))
            add_req("PERS", a, a, "approved" if a < TODAY else "pending", note=None)
        if rng.random() < 0.15:
            a = next_workday(D(2026, 4, 1) + dt.timedelta(days=rng.randint(0, 200)))
            add_req("VOL", a, a, "approved" if a < TODAY else "pending", note=rng.choice(["Food bank shift", "River cleanup"]))
    # a few rejected requests for realism
    for r in requests[5::37]:
        if r["status"] == "approved" and r["start_date"] > iso(TODAY) and r["type_code"] == "VAC":
            r["status"] = "rejected"
            r["decision_note"] = "We are installing at Northvale that week. Could you take the week after instead?"
    # Imani (the default account): a clear, readable history
    imani = by_key["imani.caldwell"]["id"]
    requests = [r for r in requests if r["person_id"] != imani]
    balances = [b for b in balances if not (b["person_id"] == imani and b["type_code"] == "VAC")]
    balances.append(dict(person_id=imani, type_code="VAC", year=2026, entitled=20, carried=3, adjusted=0))
    tobias = by_key["tobias.wren"]["id"]
    for ref, tc, a, b, sp, ep, st, note, created in [
        ("LV-26-0102", "VAC", "2026-02-16", "2026-02-20", "full", "full", "approved", "Ski week", "2026-01-12"),
        ("LV-26-0187", "SICK", "2026-03-24", "2026-03-24", "full", "full", "approved", None, "2026-03-25"),
        ("LV-26-0233", "VAC", "2026-05-22", "2026-05-22", "full", "full", "approved", "Long weekend", "2026-05-01"),
        ("LV-26-0311", "VAC", "2026-07-06", "2026-07-17", "full", "full", "approved", "Family visit in Ohio", "2026-05-18"),
        ("LV-26-0390", "PERS", "2026-09-11", "2026-09-11", "full", "full", "approved", None, "2026-09-02"),
        ("LV-26-0455", "VAC", "2026-11-23", "2026-11-25", "full", "full", "pending", "Thanksgiving week", "2026-10-14"),
    ]:
        A, B = D.fromisoformat(a), D.fromisoformat(b)
        requests.append(dict(id=0, ref=ref, person_id=imani, type_code=tc, start_date=a, end_date=b, start_part=sp,
                             end_part=ep, days=working_days(A, B, sp, ep), note=note, cover_id=None, status=st,
                             approver_id=tobias, created_at=created + "T10:12:00",
                             decided_at=None if st == "pending" else D.fromisoformat(created).isoformat() + "T15:40:00",
                             decision_note=None))
    # requests from Imani's reports waiting for her
    for r in requests:
        if r["person_id"] in reports.get(imani, []) and r["status"] == "pending":
            r["approver_id"] = imani
    rep = reports.get(imani, [])
    extra = [(rep[0], "VAC", "2026-11-02", "2026-11-06", "Trip to see my sister in Tucson"),
             (rep[1], "PERS", "2026-10-30", "2026-10-30", None),
             (rep[2 % len(rep)], "VAC", "2026-12-28", "2026-12-31", "Holidays with family")]
    for pid, tc, a, b, note in extra:
        A, B = D.fromisoformat(a), D.fromisoformat(b)
        requests = [r for r in requests if not (r["person_id"] == pid and not (r["end_date"] < a or r["start_date"] > b))]
        requests.append(dict(id=0, ref="", person_id=pid, type_code=tc, start_date=a, end_date=b, start_part="full",
                             end_part="full", days=working_days(A, B), note=note, cover_id=None, status="pending",
                             approver_id=imani, created_at="2026-10-1%dT11:0%d:00" % (rng.randint(2, 6), rng.randint(0, 9)),
                             decided_at=None, decision_note=None))
    clamp_times(requests, ("created_at", "decided_at"))
    requests.sort(key=lambda r: (r["created_at"], r["person_id"], r["start_date"]))
    n = 100
    for i, r in enumerate(requests, 1):     # numbers follow the order requests were made, as the live site numbers them
        r["id"] = i
        n += 1 + (i % 4 == 0)               # a few numbers were used by requests later deleted as drafts
        r["ref"] = "LV-26-%04d" % n
    T["leave_balances"] = balances
    T["leave_requests"] = requests

    # projects
    projects = []
    pm_pool = [p["id"] for p in people if p["dept"] == "PRJ" and "Project Manager" in p["title"]]
    for i, (name, ind, city, st, street) in enumerate(fiction.KEY_CLIENTS):
        kind = PROJECT_KINDS[i % len(PROJECT_KINDS)]
        if ind == "Healthcare" and kind in ("taproom build-out", "lab and office"):
            kind = "clinic fit-out"
        if ind == "Hospitality" and i % 2 == 0:
            kind = "taproom build-out"
        code = "P-%d" % (2580 + i * 3)
        projects.append(dict(code=code, name="%s %s" % (name, kind), client=name, city=city,
                             status="closed" if i % 5 == 4 else "active", lead_id=pm_pool[i % len(pm_pool)]))
    projects.append(dict(code="P-0001", name="Internal: studios and overhead", client="Fernlow Workspace Co.", city="Portland",
                         status="active", lead_id=by_key["tobias.wren"]["id"]))
    projects.append(dict(code="P-0002", name="Internal: sales and proposals", client="Fernlow Workspace Co.", city="Portland",
                         status="active", lead_id=by_key["sofia.lindqvist"]["id"]))
    T["projects"] = projects
    active_proj = [p["code"] for p in projects if p["status"] == "active" and not p["code"].startswith("P-000")]

    T["expense_categories"] = [dict(code=c[0], name=c[1], gl_code=c[2], cap_cents=c[3], cap_basis=c[4],
                                    needs_attendees=c[5], mileage=c[6], sort=c[7], description=c[8]) for c in CATEGORIES]

    # expense claims
    claims, lines, receipts = [], [], []
    claimants = [p for p in people if p["dept"] in ("SAL", "DES", "PRJ", "INS", "MKT", "OPS", "EXEC")]
    cseq = 120
    line_id = 0

    def add_line(claim, d, cat, merchant, desc, amount, miles=None, attendees=None, count=None, proj=None, just=None,
                 receipt=True, nrr=None, nights=None):
        nonlocal line_id
        line_id += 1
        ln = dict(id=line_id, claim_id=claim["id"], line_no=sum(1 for x in lines if x["claim_id"] == claim["id"]) + 1,
                  date=iso(d), category=cat, merchant=merchant, description=desc, amount_cents=amount, miles=miles, nights=nights,
                  attendees=attendees, attendee_count=count, project_code=proj or claim["project_code"],
                  justification=just, no_receipt_reason=nrr, created_at=claim["created_at"])
        lines.append(ln)
        if receipt and amount >= POLICY["receipt_threshold_cents"] and cat != "MILE":
            slug = merchant.lower().replace(" ", "-").replace("&", "and").replace("'", "").replace(".", "")
            receipts.append(dict(id=len(receipts) + 1, line_id=line_id,
                                 filename="receipt-%s-%s.pdf" % (slug[:24], iso(d)), ctype="application/pdf",
                                 size=1800 + (amount % 900), sha256=None, source="seed", stored_path=None,
                                 uploaded_at=claim["created_at"]))
        return ln

    def make_claim(p, when, status, title, purpose, proj):
        nonlocal cseq
        cseq += rng.randint(1, 4)
        c = dict(id=len(claims) + 1, ref="EXP-26-%04d" % cseq, person_id=p["id"], title=title, purpose=purpose,
                 project_code=proj, status=status, created_at=ts(when, rng.randint(8, 18), rng.randint(0, 59)),
                 submitted_at=None, approver_id=p["manager_id"], decided_at=None, decision_note=None, paid_at=None,
                 payment_ref=None)
        if status != "draft":
            c["submitted_at"] = ts(when + dt.timedelta(days=rng.randint(0, 2)), rng.randint(8, 18), rng.randint(0, 59))
        if status in ("approved", "paid", "finance_review", "returned", "rejected"):
            c["decided_at"] = ts(when + dt.timedelta(days=rng.randint(2, 6)), rng.randint(8, 18), rng.randint(0, 59))
        if status == "paid":
            pd = next_workday(when + dt.timedelta(days=rng.randint(8, 20)))     # payroll runs on working days
            c["paid_at"] = ts(pd, 6, 0)
            c["payment_ref"] = "PAY-%s" % pd.strftime("%Y%m%d")
        if status == "returned":
            c["decision_note"] = rng.choice(["Please attach the hotel folio, not the booking confirmation.",
                                             "The dinner needs the attendees listed.",
                                             "Mileage looks doubled; Beaverton and back is about 18 miles."])
        claims.append(c)
        return c

    for i in range(300):
        p = claimants[rng.randrange(len(claimants))]
        when = D(2026, 1, 6) + dt.timedelta(days=rng.randint(0, (TODAY - D(2026, 1, 6)).days - 1))
        age = (TODAY - when).days
        if age > 45:
            status = rng.choice(["paid"] * 9 + ["rejected"])
        elif age > 20:
            status = rng.choice(["paid", "paid", "approved", "finance_review", "returned"])
        elif age > 6:
            status = rng.choice(["approved", "submitted", "submitted", "returned"])
        else:
            status = rng.choice(["submitted", "draft"])
        proj = rng.choice(active_proj)
        client = next(x["client"] for x in projects if x["code"] == proj)
        city = next(x["city"] for x in projects if x["code"] == proj)
        kind = rng.choice(["site", "site", "travel", "client", "supplies", "training"] if p["dept"] != "INS"
                          else ["site", "site", "site", "supplies"])
        if kind == "site":
            c = make_claim(p, when, status, "Site visits, %s" % client, "Site visits for %s" % client, proj)
            for k in range(rng.randint(1, 4)):
                d = when - dt.timedelta(days=rng.randint(0, 20))
                mi = rng.choice([8, 12, 14, 18, 22, 26, 34, 46, 62])
                add_line(c, d, "MILE", "Own car", "Portland Studio to %s, %s and back" % (client, city),
                         int(round(mi * POLICY["mileage_cents_per_mile"])), miles=mi)
                if rng.random() < 0.5:
                    add_line(c, d, "PARK", rng.choice(PARKING), "Parking at the client's building", rng.choice([600, 900, 1200, 1800, 2600, 3200]))
        elif kind == "travel":
            dest = rng.choice(["Seattle", "Boise", "San Francisco", "Denver", "Sacramento", "Spokane", "Salt Lake City"])
            nights = rng.choice([1, 1, 2, 2, 3])
            c = make_claim(p, when, status, "Trip to %s" % dest, "Client and studio meetings in %s" % dest, proj)
            d0 = when - dt.timedelta(days=rng.randint(3, 25))
            cap = POLICY["hotel_cap_high_cost_cents"] if company.high_cost(dest) else POLICY["hotel_cap_cents"]
            rate = rng.choice([16900, 18900, 21900, 23900, 24900, 26900, 29900, 31900])
            just = "Conference hotel, the cheaper ones were full" if rate > cap else None
            add_line(c, d0 + dt.timedelta(days=nights), "LODG", "%s %s" % (rng.choice(HOTELS), dest),
                     "%s, %d night%s" % (dest, nights, "" if nights == 1 else "s"), rate * nights, nights=nights, just=just)
            for k in range(nights + 1):
                amt = rng.choice([2350, 3480, 4120, 5260, 6190, 7240, 8150])
                add_line(c, d0 + dt.timedelta(days=k), "MEAL", rng.choice(RESTAURANTS + CAFES), "Meals",
                         amt, just="Late dinner after the install walk-through" if amt > POLICY["meal_daily_cap_cents"] else None)
            add_line(c, d0, "TAXI", rng.choice(TAXIS), "Airport to hotel", rng.choice([2840, 3460, 4210, 5170]))
            add_line(c, d0 + dt.timedelta(days=nights), "TAXI", rng.choice(TAXIS), "Hotel to airport", rng.choice([2780, 3390, 4460]))
            if rng.random() < 0.3:
                add_line(c, d0, "PARK", "Airport Economy Lot", "%d days at the airport" % (nights + 1), 1400 * (nights + 1))
        elif kind == "client":
            n_att = rng.randint(2, 6)
            per = rng.choice([4800, 6200, 7900, 9800, 11800, 13400])
            c = make_claim(p, when, status, "Client lunch, %s" % client, "Relationship lunch with %s" % client, proj)
            att = ", ".join("%s %s (%s)" % (f, l, client) for f, l in [fiction.person(rng) for _ in range(n_att - 1)])
            att += ", %s %s (Fernlow)" % (p["first"], p["last"])
            add_line(c, when - dt.timedelta(days=rng.randint(0, 5)), "CLNT", rng.choice(RESTAURANTS), "Lunch with %s" % client,
                     per * n_att, attendees=att, count=n_att,
                     just="Celebrating the signed contract" if per > POLICY["client_meal_cap_per_head_cents"] else None)
        elif kind == "supplies":
            c = make_claim(p, when, status, "Samples and supplies, %s" % client, "Materials for %s" % client, proj)
            for k in range(rng.randint(1, 3)):
                add_line(c, when - dt.timedelta(days=rng.randint(0, 10)), "SUPP", rng.choice(SUPPLY),
                         rng.choice(["Fabric samples", "Tile samples", "Fasteners", "Touch-up paint", "Edge banding", "Cable ties and grommets"]),
                         rng.choice([1840, 2650, 4399, 6720, 8950, 12480]))
        else:
            c = make_claim(p, when, status, rng.choice(TRAININGS), "Learning budget", "P-0001")
            add_line(c, when - dt.timedelta(days=rng.randint(0, 10)), "TRNG", rng.choice(TRAININGS), "Registration",
                     rng.choice([14900, 19900, 29500, 45000]), proj="P-0001")
        if status == "finance_review":
            tot = sum(x["amount_cents"] for x in lines if x["claim_id"] == c["id"])
            if tot <= POLICY["finance_review_over_cents"]:
                c["status"] = "approved"
    # the default account's own claims: one paid, one returned, one draft to finish
    me = by_key["imani.caldwell"]
    c = make_claim(me, D(2026, 8, 24), "paid", "Seattle Studio visit", "Office move planning at the Seattle Studio", "P-0001")
    add_line(c, D(2026, 8, 20), "RAIL", "Cascades Rail", "Portland to Seattle and back", 8600)
    add_line(c, D(2026, 8, 20), "MEAL", "Fennimore Noodle House", "Dinner", 3150)
    add_line(c, D(2026, 8, 21), "TAXI", "Lumo Rides", "Station to the Seattle Studio", 1870)
    c = make_claim(me, D(2026, 9, 30), "returned", "Kitchen supplies, Portland", "Supplies for the fifth floor kitchen", "P-0001")
    add_line(c, D(2026, 9, 28), "OTHR", "Tarnwick Supply", "Kitchen supplies", 12840, receipt=False)
    c["decision_note"] = "Please attach the receipt for the kitchen supplies."
    c = make_claim(me, D(2026, 10, 16), "draft", "October client visit, Beaverton", "Furniture walk-through at Northvale Dental Group",
                   "P-2580")
    add_line(c, D(2026, 10, 15), "MILE", "Own car", "Portland Studio to Northvale Dental Group, Beaverton and back", 18 * 67, miles=18)
    clamp_times(claims, ("created_at", "submitted_at", "decided_at", "paid_at"))
    for c in claims:
        for ln in lines:
            if ln["claim_id"] == c["id"]:
                ln["created_at"] = c["created_at"]
    for r in receipts:
        r["uploaded_at"] = next(ln["created_at"] for ln in lines if ln["id"] == r["line_id"])
    # numbers follow the order claims were made; the office manager's October draft keeps EXP-26-0857, the number
    # live tests and the docs use, so the sequence is anchored there
    ordered = sorted(claims, key=lambda c: (c["created_at"], c["id"]))
    steps = [1 + (i % 5 == 0) for i in range(1, len(ordered) + 1)]
    cum = [sum(steps[:i + 1]) for i in range(len(steps))]
    anchor_i = next(i for i, c in enumerate(ordered) if c["person_id"] == me["id"] and c["status"] == "draft")
    base = 857 - cum[anchor_i]
    for c, k in zip(ordered, cum):
        c["ref"] = "EXP-26-%04d" % (base + k)
    T["expense_claims"] = claims
    T["expense_lines"] = lines
    T["receipts"] = receipts

    # wiki
    pages, revs = [], []
    for i, (slug, title, cat, owner, summary, tags, body) in enumerate(wiki_content.ARTICLES):
        versions = 2 + (i * 7) % 5
        updated = D(2026, 1, 15) + dt.timedelta(days=(i * 37) % 260)
        pages.append(dict(slug=slug, title=title, category=cat, summary=summary, body=body,
                          owner_id=by_key[owner]["id"], updated_at=ts(updated, 11, 5),
                          reviewed_at=iso(min(updated + dt.timedelta(days=(i * 13) % 40), TODAY - dt.timedelta(days=3))), version=versions, tags=tags))
        for v in range(1, versions + 1):
            when = updated - dt.timedelta(days=(versions - v) * (60 + i % 30))
            revs.append(dict(id=len(revs) + 1, slug=slug, version=v, editor_id=by_key[owner]["id"], edited_at=ts(when, 10, 30),
                             note=["First version", "Updated the numbers for 2026", "Clarified the examples",
                                   "Added the table", "Fixed links", "Reviewed, no changes"][min(v - 1, 5)] if v > 1 else "First version"))
    T["wiki_pages"] = pages
    T["wiki_revisions"] = revs
    T["wiki_feedback"] = []

    # announcements
    T["announcements"], T["comments"] = build_news(rng, people, by_key)

    # rooms and bookings
    rooms = [
        ("PDX-3-WILLAMETTE", "Willamette", "PDX", "3", 14, "Display, Video conferencing, Whiteboard", "Client room. Kept for client meetings in business hours."),
        ("PDX-3-SANTIAM", "Santiam", "PDX", "3", 8, "Display, Video conferencing", ""),
        ("PDX-3-LIBRARY", "Material Library", "PDX", "3", 6, "Sample walls, Large table", "Samples stay in the library."),
        ("PDX-4-CLACKAMAS", "Clackamas", "PDX", "4", 10, "Display, Video conferencing, Whiteboard", ""),
        ("PDX-4-DESCHUTES", "Deschutes", "PDX", "4", 6, "Display, Whiteboard", ""),
        ("PDX-4-UMPQUA", "Umpqua", "PDX", "4", 4, "Display", "Phone booth style room."),
        ("PDX-4-ROGUE", "Rogue", "PDX", "4", 4, "Display", ""),
        ("PDX-5-NEHALEM", "Nehalem", "PDX", "5", 12, "Display, Video conferencing, Whiteboard", ""),
        ("PDX-5-SIUSLAW", "Siuslaw", "PDX", "5", 6, "Display, Whiteboard", ""),
        ("PDX-5-MCKENZIE", "McKenzie", "PDX", "5", 20, "Projector, Video conferencing, Movable tables", "Training room. Book the all-hands at least two weeks ahead."),
        ("SEA-6-RAINIER", "Rainier", "SEA", "6", 12, "Display, Video conferencing, Whiteboard", "Client room."),
        ("SEA-6-BAKER", "Baker", "SEA", "6", 6, "Display, Whiteboard", ""),
        ("SEA-6-OLYMPUS", "Olympus", "SEA", "6", 4, "Display", ""),
        ("SEA-6-PROJECT", "Project Room", "SEA", "6", 8, "Plotter, Pin-up wall, Large table", ""),
        ("BOI-2-SAWTOOTH", "Sawtooth", "BOI", "2", 8, "Display, Video conferencing", ""),
        ("BOI-2-PAYETTE", "Payette", "BOI", "2", 4, "Display", ""),
        ("WKS-M-CREW", "Crew Room", "WKS", "M", 16, "Display, Lockers nearby", "Morning crew briefing every weekday, 7:00 to 7:30 AM."),
        ("WKS-M-OFFICE", "Shop Office", "WKS", "M", 5, "Whiteboard", ""),
    ]
    T["rooms"] = [dict(code=r[0], name=r[1], office=r[2], floor=r[3], capacity=r[4], features=r[5], notes=r[6] or None, sort=i)
                  for i, r in enumerate(rooms)]
    T["room_bookings"] = build_bookings(rng, rooms, people, by_key, projects)
    T["events"] = [
        dict(id=1, title="All-hands: Q4 kickoff", date="2026-10-07", start="16:00", end="17:00", location="McKenzie, Portland Studio, and online", description="Renata on the year so far and the plan for Q4."),
        dict(id=2, title="Open enrollment closes", date="2026-11-13", start=None, end=None, location="Online", description="Choose next year's benefits by 5:00 PM."),
        dict(id=3, title="Design crit: Quenby Robotics concept", date="2026-10-21", start="15:00", end="16:30", location="Clackamas, Portland Studio", description="Open to all designers."),
        dict(id=4, title="Forklift recertification", date="2026-10-27", start="07:00", end="11:00", location="Swan Point Workshop", description="For everyone whose certificate expires this year."),
        dict(id=5, title="Seattle Studio open house", date="2026-11-05", start="17:00", end="19:30", location="Seattle Studio", description="Clients and partners are welcome. RSVP to the Seattle office coordinator."),
        dict(id=6, title="Holiday party", date="2026-12-11", start="18:00", end="22:00", location="Gantry Hall, Portland", description="Partners and families welcome."),
        dict(id=7, title="Q4 all-hands", date="2027-01-13", start="16:00", end="17:00", location="McKenzie, Portland Studio, and online", description=""),
        dict(id=8, title="Pacific Workplace Design Forum", date="2026-11-18", start="09:00", end="17:00", location="Portland", description="Fernlow is presenting the Northvale case study."),
        dict(id=9, title="Expense cut-off for October", date="2026-10-28", start=None, end=None, location="", description="Managers approve October claims by the end of the day."),
        dict(id=10, title="Lunch and learn: acoustic panels", date="2026-10-29", start="12:00", end="13:00", location="Nehalem, Portland Studio", description="With a supplier's acoustic engineer."),
    ]
    meta = {"clock_anchor": company.ANCHOR, "autologin": company.INTRANET_AUTOLOGIN, "brand": "Fernlow Commons",
            "company": "Fernlow Workspace Co.", "password_hint": "every seeded account uses fernlow2026",
            "generated_by": "src/sites/intranet/build_seed.py", "rng_seed": company.RNG_SEED + 1}
    return {"site": "intranet", "version": 1, "meta": meta, "tables": T}


def build_news(rng, people, by_key):
    def pid(k):
        return by_key[k]["id"]
    posts = [
        ("q4-kickoff-recap", "Q4 kickoff: where we are and what is next", "Company", None, "renata.hale", "2026-10-08", 1,
         "Thank you to everyone who came to the kickoff, in the McKenzie room and online.\n\nWe finished Q3 with 41 projects handed over, our best quarter yet, and a waiting list in Seattle. In Q4 we focus on three things: closing out the Northvale Dental Group clinics on time, opening the Seattle Studio's second floor, and getting every project's punch list closed within ten days of the last install.\n\nThe slides are on the shared drive under Company, All-hands."),
        ("open-enrollment-2027", "Open enrollment for 2027 benefits is open", "People", None, "gideon.thorne", "2026-10-12", 1,
         "Open enrollment runs until **November 13**. Premiums stay the same for employees; dental now covers two cleanings and one deep cleaning a year.\n\nIf you do nothing, your current choices roll over, except the health savings account, which you must choose again.\n\nThe benefits administrator holds drop-in hours on Tuesdays from 2:00 to 4:00 PM in the Santiam room."),
        ("expense-cutoff-october", "October expense claims: cut-off on October 28", "Finance", None, "rosa.quint", "2026-10-15", 0,
         "To be paid with the October 30 payroll, claims must be approved by your manager by the end of the day on October 28. Remember receipts for anything of $25.00 or more."),
        ("seattle-second-floor", "The Seattle Studio is growing", "Office: Seattle", "SEA", "tobias.wren", "2026-10-02", 0,
         "We have signed for half of the fifth floor at 811 Alder Crest Way. Move-in is planned for February. Expect some noise on Thursdays while the landlord's contractors work above us."),
        ("portland-kitchen-refresh", "Fifth floor kitchen closed October 22 and 23", "Office: Portland", "PDX", "imani.caldwell", "2026-10-13", 0,
         "The fifth floor kitchen gets new counters and a second dishwasher. Use the third floor kitchen on those two days. Coffee will be set up in the Nehalem room."),
        ("welcome-october", "Welcome to our October starters", "People", None, "gideon.thorne", "2026-10-05", 0,
         "Please welcome four new colleagues this month, two in Design and two in Installation. Say hello when you see them at the studios or on site."),
        ("northvale-phase-two", "We won Northvale Dental Group phase 2", "Wins", None, "sofia.lindqvist", "2026-09-28", 0,
         "Northvale Dental Group has signed phase 2: three more clinics in Beaverton, Hillsboro and Tigard, through next summer. Thanks to the design team and the install crews for phase 1, which made this an easy yes."),
        ("forklift-recert", "Forklift recertification on October 27", "Safety", "WKS", "petra.lindgren", "2026-10-06", 0,
         "If your forklift certificate expires this year, you are booked on the October 27 session at Swan Point. Check the list at the shop office."),
        ("phishing-alert", "Watch out for fake invoice emails", "IT", None, "kenji.halvorsen", "2026-10-09", 0,
         "Several of us got emails this week claiming to be from a supplier with a new bank account. Never change payment details from an email. Forward them to security@fernlow.test."),
        ("halcyra-reminder", "Book all flights and hotels on Halcyra", "Travel", None, "tobias.wren", "2026-09-15", 0,
         "A reminder that business flights and hotels are booked on Halcyra (travel.test), which checks them against the travel policy and sends them to your manager. Flights bought elsewhere need a reason on your expense claim."),
        ("holiday-party-2026", "Save the date: holiday party on December 11", "Social", None, "stella.marchetti", "2026-09-30", 0,
         "This year's party is at Gantry Hall in Portland, from 6:00 PM. Partners and families welcome. Seattle and Boise: travel and a hotel night are covered; book them on Halcyra."),
        ("new-plotter", "New plotter on the fourth floor", "IT", "PDX", "kenji.halvorsen", "2026-08-26", 0,
         "The old plotter has retired. The new one prints A0 in under a minute. It is called PDX-4-PLOT in the printer list."),
        ("summer-hours-end", "Summer Fridays have ended", "Company", None, "helena.brightwater", "2026-09-04", 0,
         "Thanks for a great summer. From September 11 the studios are back to normal Friday hours."),
        ("q3-results", "Q3 in numbers", "Company", None, "ruth.ambrose", "2026-10-14", 0,
         "Revenue was up 12 percent on Q3 last year. Healthcare was 38 percent of new work. The full numbers are in the managers' pack."),
        ("volunteer-day-food-bank", "Volunteer day at the food bank, November 7", "Social", "PDX", "imani.caldwell", "2026-10-01", 0,
         "Twenty places for a Saturday morning shift. Record it as a Volunteer day in Leave and you get a weekday back."),
        ("boise-studio-anniversary", "The Boise Studio turns three", "Office: Boise", "BOI", "tobias.wren", "2026-08-12", 0,
         "Three years and 30 projects. Thank you, Boise."),
        ("wifi-maintenance", "Network maintenance Saturday October 24", "IT", None, "kenji.halvorsen", "2026-10-16", 0,
         "The network and file server are down from 8:00 AM to noon on Saturday, October 24, for upgrades."),
        ("quenby-robotics-signed", "Quenby Robotics signs for their new lab and office", "Wins", None, "sofia.lindqvist", "2026-08-31", 0,
         "Our biggest project in Hillsboro to date: 34,000 square feet of lab, office and training space."),
        ("ergonomics-checks", "Book an ergonomics check", "Safety", None, "gideon.thorne", "2026-07-20", 0,
         "Our facilities coordinator can adjust your chair, desk and monitors in 20 minutes. Book through the office manager."),
        ("expense-tool-update", "What changed in the expense form", "Finance", None, "rosa.quint", "2026-06-10", 0,
         "The expense form now checks every line against the policy as you add it, and shows what is missing before you submit: receipts, attendees, or a reason for going over a cap."),
    ]
    rows = []
    for i, (slug, title, cat, office, author, date, pinned, body) in enumerate(posts, 1):
        summary = body.split("\n")[0].replace("**", "")[:180]
        rows.append(dict(id=i, slug=slug, title=title, category=cat, office=office, summary=summary, body=body,
                         author_id=pid(author), posted_at=date + "T%02d:%02d:00" % (8 + i % 8, (i * 7) % 60), pinned=pinned))
    # older posts, monthly patterns
    months = [(2026, m) for m in range(1, 10)]
    n = len(rows)
    for y, m in months:
        for kind in ("welcome", "birthdays", "safety"):
            n += 1
            d = D(y, m, 3 + (n % 20))
            if kind == "welcome":
                rows.append(dict(id=n, slug="welcome-%d-%02d" % (y, m), title="Welcome to our %s starters" % d.strftime("%B"),
                                 category="People", office=None, summary="New colleagues joined us this month.",
                                 body="New colleagues joined us this month in Design, Project Delivery and Installation. Find them in the [People directory](/people).",
                                 author_id=pid("gideon.thorne"), posted_at=ts(d, 9, 15), pinned=0))
            elif kind == "birthdays":
                rows.append(dict(id=n, slug="studio-news-%d-%02d" % (y, m), title="Studio news for %s" % d.strftime("%B"),
                                 category="Social", office=None, summary="Birthdays, anniversaries and the month's social calendar.",
                                 body="This month's birthdays and work anniversaries are on the home page. Cake in each studio kitchen on the last Friday at 3:00 PM.",
                                 author_id=pid("imani.caldwell"), posted_at=ts(d, 10, 0), pinned=0))
            else:
                topic = ["ladder safety", "lifting heavy boxes", "floor protection", "site sign-in", "hearing protection",
                         "hot weather on site", "eye protection", "van loading", "slips and trips"][m - 1]
                rows.append(dict(id=n, slug="safety-minute-%d-%02d" % (y, m), title="Safety minute: %s" % topic,
                                 category="Safety", office=None, summary="This month's two-minute safety reminder.",
                                 body="This month's safety minute is about %s. Crew leads cover it at the Monday briefing; everyone else, please read the [site safety page](/wiki/site-safety)." % topic,
                                 author_id=pid("ruben.castellano"), posted_at=ts(d, 7, 30), pinned=0))
    comments = []
    texts = ["Congratulations, team!", "Great news.", "Thanks for the heads up.", "Will the Nehalem room still be bookable?",
             "Is there a sign-up sheet?", "Thank you!", "Looking forward to it.", "Can partners come too?",
             "Thanks, very clear.", "Do we need to do anything for this?", "Well deserved.", "Noted, thanks."]
    for a in rows:
        for k in range(rng.choice([0, 0, 1, 2, 3, 4])):
            p = people[rng.randrange(len(people))]
            when = dt.datetime.fromisoformat(a["posted_at"]) + dt.timedelta(hours=rng.randint(1, 60))
            if when > NOW:
                continue
            comments.append(dict(id=len(comments) + 1, announcement_id=a["id"], person_id=p["id"], body=rng.choice(texts),
                                 posted_at=when.isoformat(timespec="seconds")))
    return rows, comments


# Meeting kinds: (kind, weight, lengths in minutes, smallest room, largest room, attendees low, attendees high).
MEETING_KINDS = [
    ("1:1", 10, [30, 30, 30, 45], 2, 6, 2, 2),
    ("Client call", 7, [30, 45, 60], 4, 10, 2, 5),
    ("Design review", 7, [60, 60, 90], 6, 14, 4, 9),
    ("Specification review", 5, [60, 90], 6, 14, 3, 7),
    ("Concept workshop", 3, [120, 150, 180], 8, 20, 5, 12),
    ("Budget check-in", 5, [30, 30, 45], 4, 8, 2, 4),
    ("Vendor meeting", 6, [45, 60, 60], 4, 10, 2, 5),
    ("Interview", 5, [45, 60, 60], 4, 8, 2, 4),
    ("Install planning", 5, [60, 60, 90], 6, 14, 4, 8),
    ("Punch list review", 4, [30, 45, 60], 4, 10, 2, 5),
    ("Team retro", 3, [45, 60], 6, 14, 4, 10),
    ("Proposal kickoff", 3, [60, 60, 90], 6, 14, 3, 8),
    ("Hiring debrief", 2, [30, 45], 4, 8, 3, 5),
    ("Material samples review", 3, [45, 60], 4, 8, 2, 5),
]
# The workshop's rooms host the crews' meetings instead.
WORKSHOP_KINDS = [
    ("Toolbox talk", 4, [30], 4, 16, 6, 14),
    ("Delivery planning", 5, [30, 45, 60], 4, 16, 3, 6),
    ("Install planning", 4, [45, 60], 4, 16, 3, 8),
    ("Vendor meeting", 3, [30, 45, 60], 4, 16, 2, 4),
    ("1:1", 4, [30], 2, 5, 2, 2),
    ("Forklift training", 1, [120, 180], 10, 16, 6, 12),
]
# Rooms kept for one kind of meeting (their notes say so): only these kinds are booked there.
ROOM_KINDS = {
    "PDX-3-WILLAMETTE": {"Client call", "Design review", "Specification review", "Concept workshop", "Proposal kickoff"},
    "SEA-6-RAINIER": {"Client call", "Design review", "Specification review", "Concept workshop", "Proposal kickoff"},
    "PDX-3-LIBRARY": {"Material samples review", "Specification review", "Design review", "Vendor meeting"},
}
FREE_SLOTS = [("PDX-3-SANTIAM", "2026-10-21", "09:45", "12:00")]
INTERVIEW_ROLES = ["Workplace Designer", "Project Coordinator", "Installer", "Estimator", "Junior Designer", "Help Desk Technician"]

# Recurring series: (room, weekdays 0=Mon, start, end, title, organizer key, attendees)
RECURRING = [
    ("WKS-M-CREW", (0, 1, 2, 3, 4), "07:00", "07:30", "Morning crew briefing", "ruben.castellano", 14),
    ("PDX-4-CLACKAMAS", (0,), "09:00", "10:00", "Sales pipeline", "sofia.lindqvist", 8),
    ("PDX-5-NEHALEM", (1,), "08:30", "09:00", "Project delivery standup", "ellen.marsh", 10),
    ("PDX-4-DESCHUTES", (2,), "15:00", "16:00", "Design crit", "lee.andersen", 6),
    ("PDX-5-NEHALEM", (3,), "14:00", "15:30", "Install planning: next two weeks", "ruben.castellano", 9),
    ("PDX-3-SANTIAM", (1,), "14:00", "16:00", "Benefits drop-in hours", "gideon.thorne", 2),
    ("SEA-6-RAINIER", (0,), "09:30", "10:00", "Seattle studio standup", "tobias.wren", 8),
    ("BOI-2-SAWTOOTH", (0,), "09:30", "10:00", "Boise studio standup", "tobias.wren", 6),
    ("PDX-4-ROGUE", (4,), "11:00", "11:30", "IT change review", "kenji.halvorsen", 3),
    ("WKS-M-OFFICE", (4,), "13:00", "13:45", "Fleet and deliveries review", "petra.lindgren", 4),
]


def build_bookings(rng, rooms, people, by_key, projects):
    out = []
    office_people = {}
    for p in people:
        office_people.setdefault(p["office"], []).append(p)
    d = D(2026, 10, 5)
    end = D(2026, 11, 27)
    clients = [p["client"] for p in projects if not p["code"].startswith("P-000")]
    def weighted(lst):
        out_ = []
        for k in lst:
            out_ += [k] * k[1]
        return out_
    kinds, wkinds = weighted(MEETING_KINDS), weighted(WORKSHOP_KINDS)

    def put(code, date, s, e, title, org_id, att, created):
        out.append(dict(id=0, ref="", room_code=code, date=iso(date), start="%02d:%02d" % divmod(s, 60),
                        end="%02d:%02d" % divmod(e, 60), title=title, organizer_id=org_id, attendees=att, notes=None,
                        status="confirmed", created_at=created))

    def free(code, date, s, e):
        ds = iso(date)
        return not any(b["room_code"] == code and b["date"] == ds and not (tm(b["end"]) <= s or tm(b["start"]) >= e) for b in out)

    def tm(hhmm):
        return int(hhmm[:2]) * 60 + int(hhmm[3:5])

    while d <= end:
        if d.weekday() < 5 and iso(d) not in HOLIDAY_SET:
            for code, wds, s, e, title, org, att in RECURRING:
                if d.weekday() in wds:
                    put(code, d, tm(s), tm(e), title, by_key[org]["id"], att, "2026-01-08T10:%02d:00" % (len(out) % 60))
            for (code, name, office, floor, cap, feat, notes) in rooms:
                pool = office_people.get(office) or office_people["PDX"]
                busy = 0.5 if d <= TODAY + dt.timedelta(days=7) else 0.28
                if office in ("SEA", "BOI", "WKS"):
                    busy *= 0.6
                t = 8 * 60
                while t < 18 * 60:
                    if rng.random() < busy:
                        fits = [k for k in (wkinds if office == "WKS" else kinds) if k[3] <= cap and cap <= k[4] + 6
                                and (code not in ROOM_KINDS or k[0] in ROOM_KINDS[code])]
                        kind, _, lens, lo, hi, a_lo, a_hi = fits[rng.randrange(len(fits))]
                        dur = rng.choice(lens)
                        if t + dur > 19 * 60:
                            break
                        if not free(code, d, t, t + dur):
                            t += 15
                            continue
                        org = pool[rng.randrange(len(pool))]
                        if kind in ("Client call", "Design review", "Concept workshop", "Specification review"):
                            title = "%s: %s" % (rng.choice(clients), kind.lower())
                        elif kind == "Interview":
                            title = "Interview: %s" % rng.choice(INTERVIEW_ROLES)
                        else:
                            title = kind
                        att = max(1, min(cap, rng.randint(a_lo, a_hi)))
                        created = ts(d - dt.timedelta(days=rng.randint(1, 14)), rng.randint(8, 17), rng.randint(0, 59))
                        put(code, d, t, t + dur, title, org["id"], att, created)
                        t += dur
                    t += rng.choice([15, 30, 30, 45, 60])
        d += dt.timedelta(days=1)
    # the default account's own bookings
    me = by_key["imani.caldwell"]["id"]
    mine = [("PDX-5-NEHALEM", "2026-10-22", "10:00", "11:00", "Kitchen works: coffee setup", 6),
            ("PDX-3-SANTIAM", "2026-10-20", "14:00", "14:30", "1:1 with facilities", 2),
            ("PDX-5-MCKENZIE", "2026-11-04", "16:00", "17:00", "Holiday party planning", 12)]
    for code, date, s, e, title, att in mine:
        out = [b for b in out if not (b["room_code"] == code and b["date"] == date and not (b["end"] <= s or b["start"] >= e))]
        out.append(dict(id=0, ref="", room_code=code, date=date, start=s, end=e, title=title, organizer_id=me,
                        attendees=att, notes=None, status="confirmed", created_at="2026-10-12T09:41:00"))
    # windows kept free on purpose (docs/SITES.md section 6 names them; live test books into the first)
    for code, date, s, e in FREE_SLOTS:
        out = [b for b in out if not (b["room_code"] == code and b["date"] == date and not (b["end"] <= s or b["start"] >= e))]
    clamp_times(out, ("created_at",))
    # booking numbers follow the order bookings were made
    seq = 260100
    for b in sorted(out, key=lambda b: (b["created_at"], b["date"], b["room_code"], b["start"])):
        seq += 1 + (seq % 3 == 0)
        b["ref"] = "RB-%d" % seq
    out.sort(key=lambda b: (b["date"], b["room_code"], b["start"]))
    for i, b in enumerate(out, 1):
        b["id"] = i
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)
    seed = build()
    text = json.dumps(seed, indent=None, separators=(",", ":"), ensure_ascii=False, sort_keys=False)
    text = text.replace('],"', '],\n"')
    if a.check:
        cur = open(a.out, encoding="utf-8").read() if os.path.exists(a.out) else ""
        print("current" if cur == text else "stale")
        return 0 if cur == text else 1
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(text)
    counts = {k: len(v) for k, v in seed["tables"].items()}
    print("wrote %s (%d bytes): %s" % (a.out, len(text), counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
