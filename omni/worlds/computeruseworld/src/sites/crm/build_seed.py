# generates data/sites/crm/seed.json (Quoralis CRM: Fernlow's sales accounts, contacts, deals, activities, tasks)
"""Build the Quoralis CRM seed, deterministically.

Plain words: this writes the CRM's starting data. Fernlow Workspace Co.'s five salespeople, their manager and two
colleagues work about 210 client and prospect companies in four territories around Portland, with about 600 contacts,
310 deals over fifteen months (won, lost and open), about 3,100 logged calls, emails, meetings, site visits and notes, and
the tasks that follow from them, all dated around the CRM's "today" (Mon Oct 19, 2026). Every name is invented.

 $PY src/sites/crm/build_seed.py # writes data/sites/crm/seed.json
 $PY src/sites/crm/build_seed.py --check # rebuilds in memory and says whether the file is current
"""
import argparse
import datetime as dt
import json
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from sitekit import fiction  # noqa: E402
import seed_extras  # noqa: E402

WORLD = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
OUT = os.path.join(WORLD, "data", "sites", "crm", "seed.json")
TODAY = dt.date(2026, 10, 19)
NOW = dt.datetime(2026, 10, 19, 9, 30)
ANCHOR = "2026-10-19T09:30:00"
SEED = 20261020

STAGES = [("Qualified", 1, 10, 0, 0, "#8a93a6"), ("Discovery", 2, 25, 0, 0, "#4a8fd8"), ("Proposal", 3, 50, 0, 0, "#7a5af0"),
          ("Negotiation", 4, 75, 0, 0, "#e08a1e"), ("Closed won", 5, 100, 1, 1, "#1e9e64"), ("Closed lost", 6, 0, 1, 0, "#c4453b")]
OPEN_STAGES = ["Qualified", "Discovery", "Proposal", "Negotiation"]
PROB = {s[0]: s[2] for s in STAGES}

TERRITORY_OF_CITY = {
    "Portland": "Portland Metro", "Gresham": "Portland Metro", "Milwaukie": "Portland Metro", "Oregon City": "Portland Metro",
    "Clackamas": "Portland Metro", "Troutdale": "Portland Metro",
    "Beaverton": "Westside", "Hillsboro": "Westside", "Tigard": "Westside", "Tualatin": "Westside", "Lake Oswego": "Westside",
    "Wilsonville": "Westside", "Newberg": "Westside", "West Linn": "Westside",
    "Vancouver": "Southwest Washington", "Camas": "Southwest Washington", "Battle Ground": "Southwest Washington", "Ridgefield": "Southwest Washington",
    "Salem": "Willamette Valley", "Eugene": "Willamette Valley", "Corvallis": "Willamette Valley", "Albany": "Willamette Valley",
    "McMinnville": "Willamette Valley",
}
CITY_ZIP = {"Portland": "972", "Gresham": "970", "Milwaukie": "972", "Oregon City": "970", "Clackamas": "970", "Troutdale": "970",
            "Beaverton": "970", "Hillsboro": "971", "Tigard": "972", "Tualatin": "970", "Lake Oswego": "970", "Wilsonville": "970",
            "Newberg": "971", "West Linn": "970", "Vancouver": "986", "Camas": "986", "Battle Ground": "986", "Ridgefield": "986",
            "Salem": "973", "Eugene": "974", "Corvallis": "973", "Albany": "973", "McMinnville": "971"}
CITY_WEIGHT = {"Portland": 30, "Beaverton": 6, "Hillsboro": 5, "Tigard": 4, "Lake Oswego": 4, "Tualatin": 3, "Gresham": 3, "Milwaukie": 2,
               "Vancouver": 7, "Camas": 2, "Salem": 5, "Eugene": 4, "Corvallis": 2, "Wilsonville": 2, "Oregon City": 2, "Clackamas": 2,
               "Newberg": 1, "Albany": 1, "Troutdale": 1, "West Linn": 1, "Battle Ground": 1, "Ridgefield": 1, "McMinnville": 1}

USERS = [  # id, first, last, title, role, territory, color
    (1, "Sofia", "Lindqvist", "Sales Manager", "Manager", None, "#6c5ce7"),
    (2, "Casey", "Morrow", "Account Executive", "Sales", "Portland Metro", "#e17055"),
    (3, "Bianca", "Ortiz", "Senior Account Executive", "Sales", "Willamette Valley", "#00a884"),
    (4, "Devin", "Achebe", "Account Executive", "Sales", "Westside", "#0984e3"),
    (5, "Grant", "Whitaker", "Account Executive", "Sales", "Southwest Washington", "#d4a017"),
    (6, "Renata", "Hale", "Principal and Founder", "Admin", None, "#2d3436"),
    (7, "Hugo", "Ferrante", "Lead Designer", "Collaborator", None, "#a55eea"),
    (8, "Tessa", "Quill", "Project Coordinator", "Collaborator", None, "#fd79a8"),
]
TERRITORIES = [("Portland Metro", 1, "Portland city, Gresham, Milwaukie and Clackamas County"),
               ("Westside", 1, "Washington County and Lake Oswego"),
               ("Southwest Washington", 1, "Clark County, Washington"),
               ("Willamette Valley", 1, "Salem, Eugene, Corvallis and Albany")]
TERR_OWNERS = {"Portland Metro": [2, 2, 3], "Westside": [4], "Southwest Washington": [5], "Willamette Valley": [3]}

INDUSTRIES = {  # industry: (weight, name patterns, titles, employees range, sq ft per person)
    "Healthcare": (16, ["{place} Family Dental", "{place} Pediatrics", "{place} Physical Therapy", "{place} Dermatology", "{place} Eye Care",
                        "{place} Orthodontics", "{place} Veterinary Clinic", "{place} Women's Health", "{place} Chiropractic", "{place} Urgent Care",
                        "{surname} Family Medicine", "{place} Hearing Center"],
                   ["Practice Manager", "Clinic Director", "Office Manager", "Medical Director", "Operations Manager", "Owner"], (8, 90), 260),
    "Professional services": (14, ["{surname} & {surname2} CPAs", "{surname} {surname2} Architects", "{place} Consulting Group", "{surname} Engineering",
                                   "{place} Advisory", "{surname} Landscape Studio", "{place} Surveying", "{surname} & {surname2} Partners"],
                              ["Managing Partner", "Office Manager", "Operations Director", "Principal", "Controller"], (6, 120), 190),
    "Technology": (12, ["{place} Robotics", "{surname} Software", "{place} Data Systems", "{place} Analytics", "{place} Labs", "{surname} Devices",
                        "{place} Networks", "{thing} Software"],
                   ["Head of People", "Workplace Manager", "COO", "Facilities Lead", "Office Manager", "VP Operations"], (12, 260), 170),
    "Education": (6, ["{place} Montessori", "{place} Learning Center", "{place} Academy", "{place} Charter School", "{place} Tutoring"],
                  ["Head of School", "Business Manager", "Facilities Director", "Principal"], (15, 140), 210),
    "Hospitality": (7, ["{thing} & {thing2} Kitchen", "{place} Coffee Roasters", "{thing} Brewing Co.", "{place} Hotel", "{thing} Bakehouse"],
                    ["General Manager", "Owner", "Operations Manager"], (10, 80), 150),
    "Finance": (8, ["{place} Credit Union", "{surname} Wealth Partners", "{place} Insurance Group", "{surname} Mortgage", "{place} Community Bank"],
                ["Branch Manager", "Facilities Manager", "CFO", "Operations Director", "Office Manager"], (10, 180), 200),
    "Legal": (6, ["{surname} {surname2} LLP", "{surname} Law Group", "{surname} & {surname2} Attorneys", "{place} Legal Aid"],
              ["Office Administrator", "Managing Partner", "Firm Administrator"], (6, 90), 260),
    "Nonprofit": (6, ["{place} Food Network", "{place} Arts Council", "{place} Youth Alliance", "{place} Housing Trust", "{place} Literacy Project"],
                  ["Executive Director", "Operations Manager", "Development Director"], (6, 60), 170),
    "Retail": (5, ["{thing} & {thing2}", "{place} Outfitters", "{thing} Mercantile", "{place} Bike Works"],
               ["Store Manager", "Owner", "Operations Manager"], (5, 40), 220),
    "Fitness": (4, ["{place} Climbing Gym", "{thing} Yoga Studio", "{place} Athletic Club", "{place} Strength Lab"],
                ["Owner", "General Manager", "Studio Manager"], (6, 45), 300),
    "Media": (4, ["{thing} Studios", "{place} Media Lab", "{thing} Creative", "{place} Post"],
              ["Studio Manager", "Executive Producer", "Operations Lead"], (6, 70), 210),
    "Construction": (5, ["{surname} Builders", "{surname} Electric", "{place} Mechanical", "{surname} Construction"],
                     ["Office Manager", "Owner", "Project Executive", "Operations Manager"], (10, 120), 140),
    "Logistics": (3, ["{place} Freight", "{surname} Logistics", "{place} Distribution"],
                  ["Operations Manager", "Site Manager", "Office Manager"], (12, 150), 120),
}
PLACES = ["Alder Creek", "Brindle Point", "Cobble Ridge", "Larch Hill", "Sedgewood", "Willet Park", "Tallow Bay", "Kestrel Ridge", "Marrow Lake",
          "Quarry Rock", "Sorrel Bend", "Copper Creek", "Hollin Park", "Juniper Flats", "Orchard Row", "Fallow Field", "Wexley", "Ambrel",
          "Garnet Hill", "Thistle Bend", "Corbel Square", "Lantry", "Millrace", "Nettle Creek", "Yarrow Point", "Pelham", "Rookwood", "Vellum",
          "Calder", "Dovetail", "Elmsley", "Fernwick", "Gable Hill", "Halberd", "Ostler", "Quillon", "Tannery Row", "Birchmont", "Crestline",
          "Riverbend", "Northpoint", "Southgate", "Eastbank", "Westmoor", "Silver Fir", "Bluebird Hill", "Red Alder", "Stonecrop", "Wildrye",
          "Mossy Rock", "Cedar Hollow", "Bramble Bank", "Lark Meadow", "Tidewater", "Ironwood", "Sparrow Creek"]
THINGS = ["Lantern", "Kettle", "Anvil", "Thimble", "Compass", "Juniper", "Saffron", "Heron", "Foxglove", "Ember", "Ledger", "Quill", "Harbor",
          "Copper", "Fennel", "Marigold", "Sparrow", "Bramble", "Cinder", "Oriole", "Cobalt", "Tamarack", "Wren", "Clover"]
TYPES = [  # type, weight, descriptors, amount range in dollars
    ("Office fit-out", 26, ["office fit-out", "HQ refresh", "second-floor expansion", "open-plan conversion", "new lease fit-out"], (60000, 420000)),
    ("Furniture package", 26, ["furniture package", "workstation refresh", "seating replacement", "conference room furniture", "training room furniture"], (15000, 160000)),
    ("Design consultation", 14, ["space planning study", "workplace strategy", "design concept", "test fit for new lease"], (4000, 28000)),
    ("Clinic build-out", 12, ["clinic build-out", "operatory expansion", "exam room refresh", "reception redesign"], (80000, 380000)),
    ("Move management", 10, ["move management", "relocation", "consolidation move"], (8000, 45000)),
    ("Reconfiguration", 12, ["reconfiguration", "hybrid work reset", "hot-desk conversion", "phone booth install"], (12000, 90000)),
]
SOURCES = [("Referral", 24), ("Repeat client", 18), ("Architect partner", 14), ("Website", 16), ("Trade show", 8), ("Cold outreach", 10),
           ("Social media", 6), ("Broker partner", 4)]
COMPETITORS = ["Halberd & Vine Interiors", "Northgate Commercial Furnishings", "Pellham Design Build", "Ostrander Office Group"]
LOST_REASONS = ["Chose a competitor", "Budget cut", "Project postponed", "No decision", "Went with the landlord's contractor", "Price"]
NEXT_STEPS = {"Qualified": ["Book a discovery call", "Send capabilities deck", "Confirm budget range and timing"],
              "Discovery": ["Site walk with the design team", "Collect headcount plan", "Measure the space", "Review the lease drawings"],
              "Proposal": ["Present proposal", "Revise proposal after feedback", "Send furniture options", "Walk through the budget"],
              "Negotiation": ["Finalize scope and payment terms", "Send contract for signature", "Agree install dates", "Answer the procurement questions"]}


def slug(s):
    return re.sub(r"[^a-z0-9]+", "", s.lower().replace("&", "and"))


def wchoice(rng, pairs):
    tot = sum(w for _, w in pairs)
    r = rng.uniform(0, tot)
    acc = 0
    for v, w in pairs:
        acc += w
        if r <= acc:
            return v
    return pairs[-1][0]


def biz_time(rng, d, h0=8, h1=17):
    return dt.datetime.combine(d, dt.time(rng.randint(h0, h1 - 1), rng.choice([0, 0, 15, 30, 30, 45, 10, 20, 40, 50])))


def weekday_on_or_after(d):
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def rand_date(rng, a, b):
    if b <= a:
        return a
    return weekday_on_or_after(a + dt.timedelta(days=rng.randint(0, (b - a).days)))


def build(rng):
    t = {k: [] for k in ("org", "users", "territories", "quotas", "stages", "accounts", "contacts", "deals", "stage_history",
                         "activities", "tasks", "saved_views", "prefs")}
    t["org"].append({"id": 1, "name": fiction.COMPANY["name"], "domain": "fernlow.test", "fiscal_year_start": 1, "currency": "USD",
                     "plan": "Quoralis Team, 10 seats"})
    for uid, f, l, title, role, terr, color in USERS:
        t["users"].append({"id": uid, "email": "%s.%s@fernlow.test" % (f.lower(), l.lower()), "password": "quoralis2026", "name": "%s %s" % (f, l),
                           "title": title, "role": role, "territory": terr, "phone": "(503) 555-01%02d" % (40 + uid), "color": color, "active": 1,
                           "last_signin": (NOW - dt.timedelta(hours=uid * 7 + 2)).isoformat(), "signature": "%s %s\n%s, Fernlow Workspace Co.\n(503) 555-01%02d" % (f, l, title, 40 + uid)})
    for name, mgr, desc in TERRITORIES:
        t["territories"].append({"name": name, "manager_id": mgr, "description": desc})
    for s in STAGES:
        t["stages"].append({"name": s[0], "sort": s[1], "probability": s[2], "is_closed": s[3], "is_won": s[4], "color": s[5]})
    quarters = ["2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3", "2026-Q4", "2027-Q1"]
    base_q = {2: 300000, 3: 420000, 4: 330000, 5: 280000}
    for uid, base in base_q.items():
        for i, q in enumerate(quarters):
            t["quotas"].append({"user_id": uid, "quarter": q, "amount": int(round(base * (1 + 0.04 * i) / 5000.0)) * 5000})

    # section: accounts
    used_names, used_people = set(), set()
    accounts = []
    cities = list(CITY_WEIGHT.items())

    def owner_for(terr):
        return rng.choice(TERR_OWNERS[terr])

    aid = 0
    for name, ind, city, st, street in fiction.KEY_CLIENTS:
        aid += 1
        terr = TERRITORY_OF_CITY.get(city, "Portland Metro")
        used_names.add(name)
        accounts.append({"id": aid, "name": name, "type": "Customer", "industry": ind, "city": city, "state": st, "street": street, "terr": terr, "key": True})
    ind_pairs = [(k, v[0]) for k, v in INDUSTRIES.items()]
    while len(accounts) < 214:
        ind = wchoice(rng, ind_pairs)
        pat = rng.choice(INDUSTRIES[ind][1])
        s1, s2 = rng.sample(fiction.LAST, 2)
        th1, th2 = rng.sample(THINGS, 2)
        name = pat.format(place=rng.choice(PLACES), surname=s1, surname2=s2, thing=th1, thing2=th2)
        if name in used_names:
            continue
        used_names.add(name)
        city = wchoice(rng, cities)
        aid += 1
        typ = wchoice(rng, [("Prospect", 52), ("Customer", 30), ("Former customer", 9), ("Partner", 0)])
        accounts.append({"id": aid, "name": name, "type": typ, "industry": ind, "city": city, "state": "WA" if TERRITORY_OF_CITY[city] == "Southwest Washington" else "OR",
                         "street": fiction.street(rng), "terr": TERRITORY_OF_CITY[city], "key": False})
    # partners: architects and brokers who refer work
    for pname, pind in (("Ridgefold Architects", None), ("Corbel & Lantry Architecture", "Professional services"), ("Tallow Bay Commercial Real Estate", "Real estate"),
                        ("Halvorsen Okafor Brokerage", "Real estate"), ("Westmoor Design Collective", "Professional services"), ("Calder Street Architects", "Professional services")):
        a = next((x for x in accounts if x["name"] == pname), None)
        if a:
            a["type"] = "Partner"
            continue
        aid += 1
        accounts.append({"id": aid, "name": pname, "type": "Partner", "industry": pind or "Professional services", "city": "Portland", "state": "OR",
                         "street": fiction.street(rng), "terr": "Portland Metro", "key": False})
    for a in accounts:
        lo, hi = INDUSTRIES.get(a["industry"], (0, [], [], (8, 60), 200))[3]
        emp = rng.randint(lo, hi)
        a["employees"] = emp
        a["sq_ft"] = int(round(emp * INDUSTRIES.get(a["industry"], (0, [], [], (8, 60), 200))[4] * rng.uniform(0.8, 1.25) / 100.0)) * 100
        a["owner_id"] = 6 if a["type"] == "Partner" and rng.random() < 0.5 else owner_for(a["terr"])
        if a["name"] in ("Quenby Robotics", "Northvale Dental Group", "Bramblewood Credit Union"):
            a["owner_id"] = 3 if a["terr"] != "Southwest Washington" else 5
        a["zip"] = "%s%02d" % (CITY_ZIP.get(a["city"], "972"), rng.randint(1, 40))
        base = re.sub(r"\b(Group|Co\.|LLP|Inc)\b", "", a["name"])
        dom = slug(base)
        if len(dom) > 24:
            words = [w for w in re.split(r"[^A-Za-z]+", base) if w]
            dom = slug("".join(words[:2])) + "".join(w[0].lower() for w in words[2:])
        dom += ".test"
        a["website"] = dom
        a["phone"] = fiction.phone(rng)
        a["source"] = wchoice(rng, SOURCES) if a["type"] != "Partner" else "Partner program"
        a["created"] = (TODAY - dt.timedelta(days=rng.randint(40, 1400))).isoformat() if a["type"] in ("Customer", "Former customer", "Partner") else (TODAY - dt.timedelta(days=rng.randint(3, 420))).isoformat()
        a["tags"] = []
        if a["key"]:
            a["tags"].append("Key account")
        if a["industry"] == "Healthcare":
            a["tags"].append("Clinical")
        if rng.random() < 0.08:
            a["tags"].append("Expanding")
        a["description"] = {
            "Customer": "%s with about %d staff in %s. Fernlow has delivered work here before." % (a["industry"], emp, a["city"]),
            "Prospect": "%s with about %d staff in %s." % (a["industry"], emp, a["city"]),
            "Former customer": "Past client in %s; no work in the last 18 months." % a["city"],
            "Partner": "Refers fit-out and furniture work to Fernlow; co-presents to shared clients.",
        }[a["type"]]
    for a in accounts:
        t["accounts"].append({"id": a["id"], "name": a["name"], "type": a["type"], "industry": a["industry"], "website": a["website"], "phone": a["phone"],
                              "street": a["street"], "city": a["city"], "state": a["state"], "zip": a["zip"], "employees": a["employees"], "sq_ft": a["sq_ft"],
                              "owner_id": a["owner_id"], "territory": a["terr"], "source": a["source"], "created": a["created"], "updated": a["created"],
                              "description": a["description"], "tags": a["tags"], "parent_id": None})

    # section: contacts
    cid = 0
    contacts_of = {}
    for a in accounts:
        n = rng.randint(3, 6) if a["key"] else (rng.randint(2, 4) if a["type"] in ("Customer", "Partner") else rng.randint(1, 3))
        titles = list(INDUSTRIES.get(a["industry"], (0, [], ["Office Manager", "Principal", "Operations Manager"]))[2]) or ["Office Manager"]
        if a["type"] == "Partner":
            titles = ["Principal", "Project Architect", "Senior Associate", "Broker", "Interior Designer"]
        rng.shuffle(titles)
        for k in range(n):
            cid += 1
            f, l = fiction.person(rng, used_people)
            title = titles[k % len(titles)]
            c = {"id": cid, "account_id": a["id"], "first": f, "last": l, "title": title,
                 "email": "%s.%s@%s" % (f.lower(), l.lower(), a["website"]), "phone": a["phone"][:-2] + "%02d" % ((int(a["phone"][-2:]) + k * 7) % 100),
                 "mobile": fiction.phone(rng) if rng.random() < 0.6 else None, "is_primary": 1 if k == 0 else 0, "owner_id": a["owner_id"],
                 "created": a["created"], "updated": a["created"], "notes": None, "do_not_email": 1 if rng.random() < 0.03 else 0,
                 "linked_role": "Decision maker" if k == 0 else rng.choice(["Influencer", "Champion", "Finance", "Facilities", "End user", None])}
            t["contacts"].append(c)
            contacts_of.setdefault(a["id"], []).append(c)

    # section: deals
    did = 0
    type_pairs = [(x[0], x[1]) for x in TYPES]
    tinfo = {x[0]: x for x in TYPES}
    hist_id = 0
    act_id = 0
    task_id = 0

    def add_activity(when, typ, subject, body, uid, a_id, c_id, d_id, outcome=None, dur=None):
        nonlocal act_id
        act_id += 1
        t["activities"].append({"id": act_id, "type": typ, "subject": subject, "body": body, "at": when.isoformat(), "duration_min": dur,
                                "outcome": outcome, "user_id": uid, "account_id": a_id, "contact_id": c_id, "deal_id": d_id,
                                "created": (when if when <= NOW else NOW - dt.timedelta(days=rng.randint(1, 6))).isoformat()})

    def add_task(subject, due, uid, a_id, c_id, d_id, status="Open", prio="Normal", notes=None, created=None):
        nonlocal task_id
        task_id += 1
        comp = None
        if status == "Completed":
            comp = biz_time(rng, min(due, TODAY - dt.timedelta(days=1))).isoformat()
        t["tasks"].append({"id": task_id, "subject": subject, "due": due.isoformat(), "priority": prio, "status": status, "user_id": uid,
                           "account_id": a_id, "contact_id": c_id, "deal_id": d_id, "notes": notes,
                           "created": (created or (due - dt.timedelta(days=rng.randint(2, 14)))).isoformat() if isinstance(created or due, dt.date) else str(created),
                           "completed_at": comp})

    plan = []
    for a in accounts:
        if a["type"] == "Partner":
            continue
        if a["key"]:
            n_closed, n_open = rng.randint(1, 3), rng.choice([0, 1, 1, 2])
        elif a["type"] == "Customer":
            n_closed, n_open = rng.randint(1, 2), rng.choice([0, 0, 1])
        elif a["type"] == "Former customer":
            n_closed, n_open = rng.randint(1, 2), 0
        else:
            n_closed, n_open = rng.choice([0, 0, 1]), rng.choice([0, 1, 1])
        for _ in range(n_closed):
            plan.append((a, "closed"))
        for _ in range(n_open):
            plan.append((a, "open"))
    rng.shuffle(plan)
    deal_names = set()
    for a, kind in plan:
        typ = wchoice(rng, type_pairs)
        if a["industry"] == "Healthcare" and rng.random() < 0.45:
            typ = "Clinic build-out"
        if typ == "Clinic build-out" and a["industry"] != "Healthcare":
            typ = "Office fit-out"
        _, _, descs, (lo, hi) = tinfo[typ]
        size = min(1.6, max(0.35, a["employees"] / 80.0))
        amount = int(round(rng.uniform(lo, lo + (hi - lo) * size * 0.75) / 100.0)) * 100
        desc = rng.choice(descs)
        name = "%s, %s" % (a["name"], desc)
        k = 2
        while name in deal_names:
            name = "%s, %s (phase %d)" % (a["name"], desc, k)
            k += 1
        deal_names.add(name)
        owner = a["owner_id"] if a["owner_id"] != 6 else owner_for(a["terr"])
        cons = contacts_of.get(a["id"], [])
        contact = cons[0] if cons else None
        source = "Repeat client" if a["type"] == "Customer" and rng.random() < 0.5 else wchoice(rng, SOURCES)
        if kind == "closed":
            close = rand_date(rng, dt.date(2025, 7, 7), dt.date(2026, 10, 16))
            created = close - dt.timedelta(days=rng.randint(28, 160))
            won = rng.random() < (0.62 if a["type"] in ("Customer", "Former customer") else 0.38)
            if a["type"] == "Former customer":
                close = rand_date(rng, dt.date(2025, 7, 7), dt.date(2025, 12, 31))
                created = close - dt.timedelta(days=rng.randint(28, 160))
            stage = "Closed won" if won else "Closed lost"
            prob = 100 if won else 0
            closed_at = biz_time(rng, close)
            lost_reason = None if won else rng.choice(LOST_REASONS)
            competitor = rng.choice(COMPETITORS) if lost_reason in ("Chose a competitor", "Price") else None
            next_step = None
        else:
            stage = wchoice(rng, [("Qualified", 30), ("Discovery", 26), ("Proposal", 26), ("Negotiation", 16)])
            created = TODAY - dt.timedelta(days=rng.randint(4, 140))
            span = {"Qualified": (30, 170), "Discovery": (25, 150), "Proposal": (12, 120), "Negotiation": (3, 75)}[stage]
            close = weekday_on_or_after(TODAY + dt.timedelta(days=rng.randint(*span)))
            if rng.random() < 0.06:
                close = weekday_on_or_after(TODAY - dt.timedelta(days=rng.randint(3, 25)))  # slipped past its close date
            prob = max(5, min(95, PROB[stage] + rng.choice([0, 0, 0, -5, 5, 10, -10])))
            closed_at = None
            lost_reason = competitor = None
            next_step = rng.choice(NEXT_STEPS[stage])
        if created > TODAY:
            created = TODAY - dt.timedelta(days=3)
        did += 1
        headcount = max(4, int(a["employees"] * rng.uniform(0.4, 1.1)))
        sqft = int(round(headcount * rng.uniform(140, 260) / 100.0)) * 100
        d = {"id": did, "name": name, "account_id": a["id"], "contact_id": contact["id"] if contact else None, "owner_id": owner, "stage": stage,
             "amount": amount, "probability": prob, "close_date": close.isoformat(), "type": typ, "source": source, "next_step": next_step,
             "created": biz_time(rng, created).isoformat(), "updated": None, "closed_at": closed_at.isoformat() if closed_at else None,
             "lost_reason": lost_reason, "competitor": competitor, "headcount": headcount, "sq_ft": sqft,
             "description": "%s for %s: about %d people in %s sq ft in %s." % (typ, a["name"], headcount, "{:,}".format(sqft), a["city"])}
        t["deals"].append(d)
        # stage history
        end = closed_at.date() if closed_at else TODAY
        path = OPEN_STAGES[:OPEN_STAGES.index(stage) + 1] if stage in OPEN_STAGES else OPEN_STAGES[:rng.randint(2, 4)] + [stage]
        n = len(path)
        last = created
        prev = None
        for i, s in enumerate(path):
            when = created if i == 0 else rand_date(rng, last, created + (end - created) * i // max(1, n - 1))
            if i == n - 1 and closed_at:
                when = closed_at.date()
            when = max(when, last)
            hist_id += 1
            at = biz_time(rng, when)
            if at > NOW:
                at = NOW - dt.timedelta(minutes=rng.randint(20, 90))
            t["stage_history"].append({"id": hist_id, "deal_id": did, "from_stage": prev, "to_stage": s, "changed_at": at.isoformat(), "user_id": owner})
            prev, last = s, when
        d["updated"] = max(h["changed_at"] for h in t["stage_history"] if h["deal_id"] == did)
        # activities over the life of the deal
        n_act = rng.randint(3, 6) + (OPEN_STAGES.index(stage) * 2 if stage in OPEN_STAGES else rng.randint(2, 8))
        stop = min(end, TODAY)
        cname = "%s %s" % (contact["first"], contact["last"]) if contact else "the client"
        cfirst = contact["first"] if contact else "the client"
        dates = sorted(rand_date(rng, created, stop) for _ in range(n_act))
        for i, day in enumerate(dates):
            when = biz_time(rng, day)
            if when > NOW:
                when = NOW - dt.timedelta(hours=rng.randint(2, 40))
            typ_a = wchoice(rng, [("Email", 34), ("Call", 26), ("Meeting", 14), ("Note", 14), ("Site visit", 12)]) if i else "Call"
            uid = owner if typ_a != "Site visit" or rng.random() < 0.6 else 7
            budget = int(round(amount * rng.uniform(0.85, 1.15) / 1000.0)) * 1000
            move = (close + dt.timedelta(days=rng.randint(30, 120))).strftime("%B %Y")
            if typ_a == "Call":
                outcome = rng.choice(["Connected", "Connected", "Connected", "Left voicemail", "No answer"])
                pairs = [("Intro call with %s" % cfirst, "%s expects about %d people by %s. Budget is around $%s." % (cfirst, headcount, move, "{:,}".format(budget))),
                         ("Call about timeline", "Talked through the schedule. The lease starts %s; they want to be in before then." % move),
                         ("Call with %s about options" % cfirst, "%s wants two options: reuse their existing desks or a full refresh." % cfirst),
                         ("Budget call", "Budget is around $%s including furniture; installation is separate on their side." % "{:,}".format(budget)),
                         ("Call about decision makers", "Confirmed the decision is made by %s and the owner together." % cfirst),
                         ("Follow-up call on the proposal", "%s has the proposal and wants to see one cheaper seating option." % cfirst),
                         ("Call with %s about headcount" % cfirst, "Headcount plan is %d now, maybe %d next year." % (headcount, int(headcount * 1.2) + 1))]
                subject, body = pairs[0] if i == 0 else rng.choice(pairs[1:])
                if outcome != "Connected":
                    body = "Left a message for %s about next steps." % cfirst if outcome == "Left voicemail" else "No answer; will try again."
                add_activity(when, "Call", subject, body, uid, a["id"], contact["id"] if contact else None, did, outcome, rng.choice([5, 10, 15, 20, 30]))
            elif typ_a == "Email":
                ref = rng.choice(fiction.KEY_CLIENTS)[0]
                pairs = [("Sent capabilities deck", "Sent the deck with three recent projects and our install process."),
                         ("Sent revised floor plan", "Sent the revised plan with %d workstations and 2 phone booths." % headcount),
                         ("Sent furniture options", "Attached seating and desk options with lead times; seating is 4 to 6 weeks."),
                         ("Re: schedule for the site walk", "Offered Tuesday or Thursday morning for the site walk."),
                         ("Sent proposal v%d" % rng.randint(1, 3), "Proposal attached: $%s, install over two weekends." % "{:,}".format(amount)),
                         ("Shared case study: %s" % ref, "Shared the %s project as a reference for a similar space." % ref),
                         ("Re: lead times for seating", "Answered the lead-time question: 5 weeks for task chairs, 8 for lounge pieces.")]
                subject, body = rng.choice(pairs)
                add_activity(when, "Email", subject, body, uid, a["id"], contact["id"] if contact else None, did)
            elif typ_a == "Meeting":
                pairs = [("Discovery meeting", "Walked through needs: %d staff, %s sq ft, quiet rooms and a bigger break area." % (headcount, "{:,}".format(sqft))),
                         ("Proposal presentation", "Presented two layouts. They prefer option B with the larger collaboration zone."),
                         ("Budget review with the owner", "Reviewed the budget line by line; they asked us to value-engineer the casework."),
                         ("Design review", "Went through finishes and the furniture plan; two changes to the reception area."),
                         ("Kickoff planning", "Agreed on the install window and who signs off on finishes.")]
                subject, body = rng.choice(pairs)
                add_activity(when, "Meeting", subject, body, uid, a["id"], contact["id"] if contact else None, did, None, rng.choice([30, 45, 60, 90]))
            elif typ_a == "Site visit":
                pairs = [("Site walk at %s" % a["city"], "Walked the space with %s. Columns on the east side limit the bench layout." % cfirst),
                         ("Measured the space", "Measured %s sq ft of usable area." % "{:,}".format(sqft)),
                         ("Survey of existing furniture", "Existing desks are in good shape; about 60% can be reused."),
                         ("Walked the new lease space", "Power and data are only on the perimeter; the plan will need floor boxes.")]
                subject, body = rng.choice(pairs)
                add_activity(when, "Site visit", subject, body, uid, a["id"], contact["id"] if contact else None, did, None, rng.choice([45, 60, 90, 120]))
            else:
                comp = rng.choice(COMPETITORS)
                pairs = [("Note: decision process", "Decision by the owner and %s; procurement is not involved under $50k." % cfirst),
                         ("Note: competitor in the mix", "They also have a quote from %s." % comp),
                         ("Note: budget approved", "Budget approved by their board last week."),
                         ("Note: timing changed", "Move-in pushed to %s because of the landlord's work." % move)]
                subject, body = rng.choice(pairs)
                add_activity(when, "Note", subject, body, uid, a["id"], contact["id"] if contact else None, did)
        if closed_at:
            add_activity(closed_at, "Note", "Deal won" if stage == "Closed won" else "Deal lost",
                         ("Signed. Hand-off to projects for %s." % move) if stage == "Closed won" else ("Lost: %s%s." % (lost_reason.lower(), (" (" + competitor + ")") if competitor else "")),
                         owner, a["id"], contact["id"] if contact else None, did)
            for k in range(rng.randint(1, 2)):
                due = rand_date(rng, created, end)
                add_task(rng.choice(["Send follow-up to %s" % cfirst, "Prepare proposal", "Book site walk", "Update budget sheet"]), due, owner, a["id"],
                         contact["id"] if contact else None, did, status="Completed")
        else:
            # open deal: an open task or two near today, sometimes overdue, and sometimes a meeting already booked
            for k in range(rng.choice([1, 1, 2])):
                due = weekday_on_or_after(TODAY + dt.timedelta(days=rng.randint(-9, 18)))
                add_task("%s: %s" % (rng.choice(NEXT_STEPS[stage]), a["name"]), due, owner, a["id"], contact["id"] if contact else None, did,
                         prio=rng.choice(["Normal", "Normal", "High", "Low"]), created=TODAY - dt.timedelta(days=rng.randint(1, 20)))
            if rng.random() < 0.45:
                when = biz_time(rng, weekday_on_or_after(TODAY + dt.timedelta(days=rng.randint(0, 20))), 9, 16)
                if when < NOW:
                    when = NOW + dt.timedelta(hours=rng.randint(2, 6))
                add_activity(when, "Meeting", rng.choice(["Proposal presentation", "Design review", "Site walk with %s" % cfirst, "Contract review"]),
                             "Booked with %s." % cname, owner, a["id"], contact["id"] if contact else None, did, None, rng.choice([30, 45, 60]))
    # account check-ins without a deal
    for a in accounts:
        if a["type"] in ("Customer", "Partner") and contacts_of.get(a["id"]):
            for _ in range(rng.randint(1, 4)):
                c = rng.choice(contacts_of[a["id"]])
                when = biz_time(rng, rand_date(rng, TODAY - dt.timedelta(days=420), TODAY - dt.timedelta(days=1)))
                add_activity(when, rng.choice(["Call", "Email", "Meeting"]), rng.choice(["Quarterly check-in", "Holiday card list update", "Warranty question",
                                                                                      "Lunch with %s" % c["first"], "Referral thank-you"]),
                             rng.choice(["No new projects this quarter.", "Mentioned a possible expansion next year.", "Asked about a chair warranty claim.",
                                         "Happy with the install; offered a reference."]), a["owner_id"], a["id"], c["id"], None,
                             "Connected" if rng.random() < 0.8 else "Left voicemail", rng.choice([10, 15, 30, 60]))
                if when > NOW:  # a check-in already logged with its outcome is never later than "now" (fixed after the call,
                    # so the random draws, and every later record, stay as they were)
                    t["activities"][-1]["at"] = t["activities"][-1]["created"] = (NOW - dt.timedelta(minutes=50)).isoformat()
    # the manager's own tasks
    for subj, off, prio in (("Review Q4 forecast with the team", 0, "High"), ("One-on-one with Casey", 1, "Normal"), ("Approve the discount request on the Quenby proposal", 0, "High"),
                            ("Clean up stalled deals older than 90 days", 3, "Normal"), ("Prepare the pipeline slide for the Friday all-hands", 4, "Normal"),
                            ("Call back Ridgefold Architects about the referral", -2, "Normal"), ("Send Q3 win/loss notes to Renata", -5, "Low")):
        add_task(subj, weekday_on_or_after(TODAY + dt.timedelta(days=off)) if off >= 0 else TODAY + dt.timedelta(days=off), 1, None, None, None,
                 prio=prio, created=TODAY - dt.timedelta(days=6))
    t["tasks"][-1]["status"] = "Completed"
    t["tasks"][-1]["completed_at"] = "2026-10-15T16:20:00"
    # saved views and preferences
    for i, (page, name, q) in enumerate((("deals", "Q4 closing, my team", "close_from=2026-10-01&close_to=2026-12-31&stage=open"),
                                          ("deals", "Stalled: no activity in 30 days", "stalled=30"), ("accounts", "Healthcare prospects", "type=Prospect&industry=Healthcare")), 1):
        t["saved_views"].append({"id": i, "user_id": 1, "page": page, "name": name, "query": q})
    for u in USERS:
        for k, v in (("notify_task_due", "1"), ("notify_deal_won", "1"), ("notify_weekly_digest", "1" if u[4] == "Manager" else "0"),
                     ("default_pipeline_view", "board"), ("deals_per_page", "25")):
            t["prefs"].append({"user_id": u[0], "key": k, "value": v})
    t["activities"].sort(key=lambda r: r["at"])
    for i, r in enumerate(t["activities"], 1):
        r["id"] = i
    return t


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    tables = seed_extras.extras(build(random.Random(SEED)), SEED, sys.modules[__name__])
    seed = {"site": "crm", "version": 1,
            "meta": {"clock_anchor": ANCHOR, "autologin": "sofia.lindqvist@fernlow.test", "brand": "Quoralis CRM",
                     "customer": fiction.COMPANY["name"], "generated_by": "src/sites/crm/build_seed.py", "rng_seed": SEED},
            "tables": tables}
    text = json.dumps(seed, indent=None, separators=(",", ":"), ensure_ascii=False).replace('},{"', '},\n{"')
    if a.check:
        cur = open(a.out, encoding="utf-8").read() if os.path.exists(a.out) else ""
        print("current" if cur == text + "\n" else "stale")
        return 0 if cur == text + "\n" else 1
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print("wrote %s: %s" % (a.out, ", ".join("%s %d" % (k, len(v)) for k, v in tables.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
