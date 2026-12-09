# Fernlow Workspace Co. as one company: offices, departments, the people tree and the shared policy numbers
"""The company both of sites describe (the intranet and the travel site), used on the host by the seed builders.

Plain words: Fernlow Workspace Co. is a Portland firm of about 180 people that
designs, furnishes and installs offices, studios and clinics. This module decides who works there, who reports to
whom, where they sit, and the policy numbers (hotel cap, meal cap, mileage rate, fare rules) that the intranet's
policy wiki and the travel site's policy checks must agree on. Every name is invented; none is a user simulator
persona name (fiction.EXCLUDED_FIRST and EXCLUDED_LAST are enforced below).

The servers never import this file at run time: everything it decides is written into the two seeds.
"""
import datetime as dt
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from sitekit import fiction  # noqa: E402

TODAY = dt.date(2026, 10, 19)
ANCHOR = "2026-10-19T09:30:00"
RNG_SEED = 20261019

DOMAIN = "fernlow.test"

# ------------------------------------------------------------------------------------------------ policy numbers
# One place for the numbers both sites show. Money in cents.
POLICY = {
    "receipt_threshold_cents": 2500,          # a receipt is needed for any line of $25.00 or more
    "meal_daily_cap_cents": 7500,             # own meals while travelling, per person per day
    "client_meal_cap_per_head_cents": 12000,  # client meals and entertainment, per attendee
    "hotel_cap_cents": 25000,                 # per night, before taxes
    "hotel_cap_high_cost_cents": 32500,       # per night in the high-cost cities below
    "high_cost_cities": ["Seattle", "San Francisco", "New York", "Boston", "Washington"],
    "mileage_cents_per_mile": 67,
    "submit_within_days": 60,
    "finance_review_over_cents": 250000,      # claims over $2,500.00 also go to Finance
    "air_one_way_cap_cents": 45000,           # domestic one-way fare cap
    "air_advance_days": 14,                   # book at least 14 days ahead (a warning, not a block)
    "premium_min_block_minutes": 240,         # Premium only for flights of 4 hours or more
    "business_min_block_minutes": 360,        # Business only for flights over 6 hours
    "per_diem_incidentals_cents": 500,
    "vacation_notice_days": 14,               # five or more vacation days need 14 days' notice
    "vacation_carryover_days": 5,
}

# ------------------------------------------------------------------------------------------------ offices
OFFICES = [
    # code, name, line1, line2, city, state, zip, phone, floors, tz
    ("PDX", "Portland Studio", "1418 NW Kestrel Ave", "Suite 300", "Portland", "OR", "97209", "(503) 555-0142",
     "Floors 3 to 5", "America/Los_Angeles"),
    ("SEA", "Seattle Studio", "811 Alder Crest Way", "Floor 6", "Seattle", "WA", "98121", "(206) 555-0118",
     "Floor 6", "America/Los_Angeles"),
    ("BOI", "Boise Studio", "305 W Millrace St", "Suite 210", "Boise", "ID", "83702", "(208) 555-0163",
     "Floor 2", "America/Boise"),
    ("WKS", "Swan Point Workshop", "4410 N Gantry Way", "", "Portland", "OR", "97217", "(503) 555-0177",
     "Ground floor and mezzanine", "America/Los_Angeles"),
]

# ------------------------------------------------------------------------------------------------ departments
# code, name, cost center, description
DEPARTMENTS = [
    ("EXEC", "Leadership", "CC-100", "Sets Fernlow's direction, signs the big contracts and keeps the studios working as one firm."),
    ("OPS", "Operations", "CC-110", "Runs the offices, purchasing, vendors, fleet and the systems that keep projects moving."),
    ("FIN", "Finance", "CC-120", "Billing, payables, payroll, expense claims, budgets and the annual audit."),
    ("PPL", "People & Culture", "CC-130", "Hiring, onboarding, benefits, leave, learning and everything about working here."),
    ("IT", "IT & Systems", "CC-140", "Laptops, accounts, the network, the design software licences and the help desk."),
    ("MKT", "Marketing", "CC-150", "The brand, the website, case studies, events and proposals support."),
    ("SAL", "Sales", "CC-200", "Finds and wins new clients and looks after the accounts we already have."),
    ("DES", "Design", "CC-300", "Workplace strategy, space planning, interior design and furniture specification."),
    ("PRJ", "Project Delivery", "CC-400", "Turns signed designs into finished spaces: schedules, budgets, vendors and handover."),
    ("INS", "Installation", "CC-410", "The crews who deliver, assemble and install furniture, millwork and fit-out on site."),
    ("WSH", "Workshop & Logistics", "CC-420", "Receiving, the warehouse, the fabrication shop and the delivery fleet."),
]

# ------------------------------------------------------------------------------------------------ the named people
# Fixed people first: fiction.STAFF (titles kept), the travel scenarios' people, and the heads. Every one of
# them is (first, last, title, dept, office, manager key or None, key). Keys are "first.last".
NAMED = [
    ("Renata", "Hale", "Principal and Founder", "EXEC", "PDX", None),
    ("Helena", "Brightwater", "Chief Operating Officer", "EXEC", "PDX", "renata.hale"),
    ("Ruth", "Ambrose", "Finance Lead", "FIN", "PDX", "renata.hale"),
    ("Lee", "Andersen", "Design Director", "DES", "PDX", "renata.hale"),
    ("Sofia", "Lindqvist", "Sales Manager", "SAL", "PDX", "renata.hale"),
    ("Tobias", "Wren", "Operations Manager", "OPS", "PDX", "helena.brightwater"),
    ("Ellen", "Marsh", "Operations Lead", "PRJ", "PDX", "helena.brightwater"),
    ("Gideon", "Thorne", "Head of People", "PPL", "PDX", "helena.brightwater"),
    ("Kenji", "Halvorsen", "IT Manager", "IT", "PDX", "helena.brightwater"),
    ("Stella", "Marchetti", "Marketing Manager", "MKT", "PDX", "renata.hale"),
    ("Ruben", "Castellano", "Installation Manager", "INS", "WKS", "helena.brightwater"),
    ("Petra", "Lindgren", "Workshop Manager", "WSH", "WKS", "helena.brightwater"),
    # Operations; the office manager's three reports are fixed too (other agents' tests and the docs name them)
    ("Imani", "Caldwell", "Office Manager", "OPS", "PDX", "tobias.wren"),
    ("Damon", "Dunmore", "Receptionist", "OPS", "PDX", "imani.caldwell"),
    ("Valeria", "Okafor", "Facilities Coordinator", "OPS", "PDX", "imani.caldwell"),
    ("Liam", "Fitzgerald", "Office Assistant", "OPS", "PDX", "imani.caldwell"),
    ("Jules", "Navarro", "Purchasing Coordinator", "OPS", "PDX", "tobias.wren"),
    # Finance
    ("Rosa", "Quint", "Finance Manager", "FIN", "PDX", "ruth.ambrose"),
    # Sales
    ("Casey", "Morrow", "Account Executive", "SAL", "PDX", "sofia.lindqvist"),
    ("Bianca", "Ortiz", "Senior Account Executive", "SAL", "PDX", "sofia.lindqvist"),
    ("Devin", "Achebe", "Account Executive", "SAL", "PDX", "sofia.lindqvist"),
    ("Grant", "Whitaker", "Account Executive", "SAL", "SEA", "sofia.lindqvist"),
    # Design
    ("Hugo", "Ferrante", "Lead Designer", "DES", "PDX", "lee.andersen"),
    ("Dana", "Okafor", "Senior Workplace Designer", "DES", "PDX", "lee.andersen"),
    ("Noor", "Haddad", "Workplace Designer", "DES", "PDX", "hugo.ferrante"),
    # Project delivery
    ("Elliot", "Sandoval", "Project Lead", "PRJ", "PDX", "ellen.marsh"),
    ("Jonah", "Pike", "Project Manager", "PRJ", "PDX", "ellen.marsh"),
    ("Tessa", "Quill", "Project Coordinator", "PRJ", "PDX", "elliot.sandoval"),
    # Installation
    ("Marcus", "Bell", "Install Crew Lead", "INS", "WKS", "ruben.castellano"),
]

# Team structures for the generated people: dept -> list of (title, count, office weights, manager key or "LEAD:<title>")
TEAMS = {
    "EXEC": [("Executive Assistant", 1, {"PDX": 1}, "renata.hale")],
    "OPS": [("Office Coordinator", 1, {"SEA": 1}, "tobias.wren"),
            ("Office Coordinator", 1, {"BOI": 1}, "tobias.wren"),
            ("Purchasing Assistant", 2, {"PDX": 1}, "jules.navarro"),
            ("Fleet Coordinator", 1, {"WKS": 1}, "tobias.wren"),
            ("Vendor Manager", 1, {"PDX": 1}, "tobias.wren"),
            ("Operations Analyst", 2, {"PDX": 1}, "tobias.wren")],
    "FIN": [("Senior Accountant", 1, {"PDX": 1}, "rosa.quint"),
            ("Staff Accountant", 2, {"PDX": 1}, "rosa.quint"),
            ("Accounts Payable Specialist", 2, {"PDX": 1}, "rosa.quint"),
            ("Payroll Specialist", 1, {"PDX": 1}, "ruth.ambrose"),
            ("Financial Analyst", 2, {"PDX": 1}, "ruth.ambrose")],
    "PPL": [("People Partner", 2, {"PDX": 1, "SEA": 1}, "gideon.thorne"),
            ("Recruiter", 2, {"PDX": 1}, "gideon.thorne"),
            ("Learning Coordinator", 1, {"PDX": 1}, "gideon.thorne"),
            ("Benefits Administrator", 1, {"PDX": 1}, "gideon.thorne")],
    "IT": [("Systems Administrator", 2, {"PDX": 1}, "kenji.halvorsen"),
           ("Help Desk Technician", 3, {"PDX": 2, "SEA": 1}, "kenji.halvorsen"),
           ("BIM and CAD Specialist", 1, {"PDX": 1}, "kenji.halvorsen")],
    "MKT": [("Marketing Coordinator", 2, {"PDX": 1}, "stella.marchetti"),
            ("Proposal Writer", 2, {"PDX": 1, "SEA": 1}, "stella.marchetti"),
            ("Graphic Designer", 2, {"PDX": 1}, "stella.marchetti"),
            ("Photographer and Videographer", 1, {"PDX": 1}, "stella.marchetti")],
    "SAL": [("Seattle Sales Lead", 1, {"SEA": 1}, "sofia.lindqvist"),
            ("Boise Sales Lead", 1, {"BOI": 1}, "sofia.lindqvist"),
            ("Account Executive", 6, {"PDX": 3, "SEA": 2, "BOI": 1}, "LEAD:by_office"),
            ("Account Manager", 5, {"PDX": 3, "SEA": 1, "BOI": 1}, "LEAD:by_office"),
            ("Sales Coordinator", 3, {"PDX": 2, "SEA": 1}, "sofia.lindqvist"),
            ("Estimator", 3, {"PDX": 2, "SEA": 1}, "sofia.lindqvist")],
    "DES": [("Design Lead, Seattle", 1, {"SEA": 1}, "lee.andersen"),
            ("Design Lead, Boise", 1, {"BOI": 1}, "lee.andersen"),
            ("Senior Workplace Designer", 5, {"PDX": 3, "SEA": 2}, "LEAD:design"),
            ("Workplace Designer", 9, {"PDX": 5, "SEA": 3, "BOI": 1}, "LEAD:design"),
            ("Interior Designer", 6, {"PDX": 3, "SEA": 2, "BOI": 1}, "LEAD:design"),
            ("Junior Designer", 5, {"PDX": 3, "SEA": 1, "BOI": 1}, "LEAD:design"),
            ("Furniture Specifier", 3, {"PDX": 2, "SEA": 1}, "hugo.ferrante"),
            ("Design Intern", 2, {"PDX": 1, "SEA": 1}, "hugo.ferrante")],
    "PRJ": [("Senior Project Manager", 3, {"PDX": 2, "SEA": 1}, "ellen.marsh"),
            ("Project Manager", 7, {"PDX": 4, "SEA": 2, "BOI": 1}, "LEAD:prj"),
            ("Project Coordinator", 6, {"PDX": 3, "SEA": 2, "BOI": 1}, "LEAD:prj"),
            ("Site Supervisor", 4, {"PDX": 2, "SEA": 1, "BOI": 1}, "elliot.sandoval"),
            ("Scheduler", 2, {"PDX": 2}, "elliot.sandoval")],
    "INS": [("Install Crew Lead", 3, {"WKS": 2, "SEA": 1}, "ruben.castellano"),
            ("Installer", 18, {"WKS": 13, "SEA": 4, "BOI": 1}, "LEAD:crew"),
            ("Millwork Installer", 4, {"WKS": 4}, "marcus.bell"),
            ("Install Scheduler", 1, {"WKS": 1}, "ruben.castellano")],
    "WSH": [("Warehouse Lead", 1, {"WKS": 1}, "petra.lindgren"),
            ("Warehouse Associate", 6, {"WKS": 1}, "LEAD:warehouse"),
            ("Fabricator", 4, {"WKS": 1}, "petra.lindgren"),
            ("Delivery Driver", 4, {"WKS": 1}, "LEAD:warehouse"),
            ("Logistics Coordinator", 1, {"WKS": 1}, "petra.lindgren")],
}

SKILLS = {
    "EXEC": ["Strategy", "Client relationships", "Hiring", "Budgeting", "Board reporting"],
    "OPS": ["Vendor management", "Purchasing", "Facilities", "Fleet", "Scheduling", "Health and safety", "Spreadsheets"],
    "FIN": ["Accounts payable", "Payroll", "Month-end close", "Budgeting", "Audit", "Expense review", "Spreadsheets"],
    "PPL": ["Recruiting", "Onboarding", "Benefits", "Employee relations", "Learning programs", "Leave administration"],
    "IT": ["Networking", "Endpoint management", "Identity and access", "BIM software", "Help desk", "Backups"],
    "MKT": ["Brand", "Proposals", "Photography", "Video", "Case studies", "Events", "Copywriting"],
    "SAL": ["Prospecting", "Negotiation", "Estimating", "Account planning", "Healthcare clients", "Tenant improvement"],
    "DES": ["Space planning", "Revit", "SketchUp", "Furniture specification", "Workplace strategy", "Acoustics",
            "Lighting", "Healthcare interiors", "Materials", "Rendering"],
    "PRJ": ["Scheduling", "Budget tracking", "Punch lists", "Vendor coordination", "Permits", "Client handover"],
    "INS": ["Systems furniture", "Millwork", "Forklift certified", "Demountable walls", "Floor protection", "OSHA 30"],
    "WSH": ["Forklift certified", "Inventory", "Fabrication", "CDL", "Receiving", "Crating"],
}

# A second surname pool, so 180 people do not share 103 surnames.
EXTRA_LAST = ["Abbott", "Alcott", "Arceneaux", "Ashby", "Bain", "Banerjee", "Bardsley", "Bautista", "Bellamy", "Bergstrom",
              "Bishop", "Bowers", "Brannigan", "Cabrera", "Calderon", "Carmody", "Castro", "Chao", "Choi", "Collier",
              "Conti", "Corrigan", "Danforth", "Desai", "Doyle", "Drummond", "Duarte", "Easton", "Emerson", "Engel",
              "Escobar", "Farrell", "Ferreira", "Finch", "Flynn", "Forsythe", "Fujita", "Gaines", "Garza", "Gentry",
              "Goh", "Grady", "Haas", "Hadley", "Harlan", "Hendricks", "Hoang", "Holt", "Huang", "Ikeda", "Ingram",
              "Jovanovic", "Juarez", "Kapoor", "Kearney", "Kessler", "Khoury", "Kirby", "Koenig", "Landry", "Lau",
              "Lavoie", "Lowry", "Lund", "Macias", "Mahoney", "Mansour", "Marquez", "Medina", "Mercer", "Molina",
              "Montoya", "Mori", "Mulligan", "Ng", "Nolan", "Nwosu", "Oakes", "Ochoa", "Ogden", "Olsen", "Ortega",
              "Paredes", "Paxton", "Pereira", "Petrov", "Pham", "Prescott", "Quinlan", "Rahman", "Ramsey", "Reddy",
              "Renner", "Rios", "Rocha", "Rowe", "Sandberg", "Santos", "Saunders", "Serrano", "Shah", "Shepard",
              "Sokolov", "Solberg", "Suarez", "Takahashi", "Talbot", "Tran", "Truong", "Ueda", "Vega", "Vidal",
              "Wagner", "Walsh", "Watanabe", "Weller", "Whitley", "Wilder", "Xu", "Yoon", "Zhao", "Ziegler"]

# Which pronouns a first name usually goes with, so a profile never reads oddly; most people leave the field blank.
FEMININE = set("""Abigail Adele Aisha Alana Alicia Amara Anika Audrey Ava Beatrix Bettina Brooke Camila Carmen Celeste Chandra
Clara Cora Dalia Daniela Delphine Edith Elena Elise Esme Farah Fiona Gemma Greta Hana Harriet Helena Ines Ingrid Ivy Jada
Johanna Josie Kamala Kira Lena Lorena Lucia Mabel Marisol Marta Mina Mira Nadia Nell Nina Olga Orla Paloma Petra Ramona Rhea
Rosa Sabine Selma Simone Stella Tamsin Thea Uma Valeria Vivian Willa Yara Zara Renata Ruth Sofia Imani Noor Tessa Bianca
Ellen Dana""".split())
MASCULINE = set("""Aaron Adrian Andre Ansel Ben Bram Caleb Cecil Colin Damon Darius Desmond Diego Dorian Eamon Eli Emeka Ethan
Felix Gabriel Gideon Hector Isaac Jasper Joaquin Jonah Keenan Kenji Lachlan Liam Luis Malcolm Miles Nathan Nico Oliver Omar
Owen Paolo Quentin Rafael Reid Rohan Ruben Samir Seth Silas Soren Teodor Theo Trevor Victor Wade Xavier Yusuf Zeke Lee
Tobias Hugo Elliot Marcus Grant Devin Kenji Gideon""".split())


def pronouns_for(rng, first):
    r = rng.random()
    if r < 0.68:
        return ""
    if r < 0.71:
        return "they/them"
    if first in FEMININE:
        return "she/her"
    if first in MASCULINE:
        return "he/him"
    return rng.choice(["she/her", "he/him", "they/them"])

# The account the intranet signs in as by default (a remembered device): the Portland office manager.
INTRANET_AUTOLOGIN = "imani.caldwell@fernlow.test"
# The travel site's shared arranger account (no person's name on screen).
TRAVEL_AUTOLOGIN = "travel@fernlow.test"


def _key(first, last):
    return "%s.%s" % (first.lower().replace(" ", "").replace("'", ""), last.lower().replace(" ", "").replace("'", ""))


def build_people():
    """The whole staff list, deterministic. Each person is a dict with a stable id (1..n) and a manager id."""
    rng = random.Random(RNG_SEED)
    used = set()
    people = []
    by_key = {}

    def add(first, last, title, dept, office, mgr_key):
        assert first not in fiction.EXCLUDED_FIRST and last not in fiction.EXCLUDED_LAST, (first, last)
        k = _key(first, last)
        assert k not in by_key, k
        p = {"key": k, "first": first, "last": last, "title": title, "dept": dept, "office": office,
             "mgr_key": mgr_key}
        people.append(p)
        by_key[k] = p
        used.add((first, last))
        return p

    for first, last, title, dept, office, mgr in NAMED:
        add(first, last, title, dept, office, mgr)

    # generated people, team by team; a named person's first or last name is not reused, so "Dana" or "Okafor" means
    # one person; no first name or surname is held by more than two people
    named_first = {n[0] for n in NAMED}
    named_last = {n[1] for n in NAMED}
    surnames = [x for x in fiction.LAST + EXTRA_LAST if x not in fiction.EXCLUDED_LAST and x not in named_last]
    from collections import Counter
    n_first, n_last = Counter(), Counter()
    for dept, teams in TEAMS.items():
        for title, count, weights, mgr in teams:
            offices = []
            for off, w in weights.items():
                offices += [off] * w
            for i in range(count):
                office = offices[i % len(offices)] if count >= len(offices) else rng.choice(offices)
                while True:
                    f, l = rng.choice(fiction.FIRST), rng.choice(surnames)
                    if (f not in fiction.EXCLUDED_FIRST and _key(f, l) not in by_key and f not in named_first
                            and n_first[f] < 2 and n_last[l] < 2 and (n_last[l] == 0 or rng.random() < 0.25)):
                        break
                n_first[f] += 1
                n_last[l] += 1
                add(f, l, title, dept, office, mgr)

    # resolve the "LEAD:" managers now that every lead exists
    def leads(dept, title_prefix, office=None):
        out = [p for p in people if p["dept"] == dept and p["title"].startswith(title_prefix)]
        if office:
            same = [p for p in out if p["office"] == office]
            if same:
                return same
        return out

    for p in people:
        m = p["mgr_key"]
        if not m or not m.startswith("LEAD:"):
            continue
        kind = m[5:]
        if kind == "by_office":
            cand = {"SEA": leads("SAL", "Seattle Sales Lead"), "BOI": leads("SAL", "Boise Sales Lead")}.get(p["office"])
            p["mgr_key"] = cand[0]["key"] if cand else "sofia.lindqvist"
        elif kind == "design":
            if p["office"] == "SEA":
                p["mgr_key"] = leads("DES", "Design Lead, Seattle")[0]["key"]
            elif p["office"] == "BOI":
                p["mgr_key"] = leads("DES", "Design Lead, Boise")[0]["key"]
            else:
                pool = ["hugo.ferrante", "dana.okafor"] + [x["key"] for x in people if x["dept"] == "DES"
                                                           and x["title"] == "Senior Workplace Designer"
                                                           and x["office"] == "PDX" and x["key"] != "dana.okafor"][:1]
                p["mgr_key"] = pool[rng.randrange(len(pool))] if p["title"] != "Senior Workplace Designer" else "hugo.ferrante"
        elif kind == "prj":
            spm = leads("PRJ", "Senior Project Manager", p["office"]) or leads("PRJ", "Senior Project Manager")
            p["mgr_key"] = spm[rng.randrange(len(spm))]["key"]
        elif kind == "crew":
            crew = leads("INS", "Install Crew Lead", p["office"])
            p["mgr_key"] = crew[rng.randrange(len(crew))]["key"]
        elif kind == "warehouse":
            p["mgr_key"] = leads("WSH", "Warehouse Lead")[0]["key"]
    # a senior workplace designer never manages themselves
    for p in people:
        if p["mgr_key"] == p["key"]:
            p["mgr_key"] = "hugo.ferrante"
        assert p["mgr_key"] is None or p["mgr_key"] in by_key, p

    # ids, contact details, dates
    ext = 2100
    for i, p in enumerate(people, 1):
        p["id"] = i
        p["email"] = "%s@%s" % (p["key"], DOMAIN)
        ext += rng.randint(1, 3)
        p["ext"] = str(ext)
        p["mobile"] = fiction.phone(rng)
        senior = any(w in p["title"] for w in ("Director", "Manager", "Lead", "Head", "Chief", "Principal", "Senior"))
        y0 = 2011 if senior else 2016
        p["start_date"] = (dt.date(y0, 1, 10) + dt.timedelta(days=rng.randint(0, (dt.date(2026, 8, 31) - dt.date(y0, 1, 10)).days))).isoformat()
        if p["key"] == "renata.hale":
            p["start_date"] = "2009-04-06"
        p["pronouns"] = pronouns_for(rng, p["first"])
        pool = SKILLS[p["dept"]]
        p["skills"] = ", ".join(rng.sample(pool, min(len(pool), rng.randint(2, 4))))
        p["employment"] = "Intern" if "Intern" in p["title"] else ("Part-time" if rng.random() < 0.05 else "Full-time")
        p["employee_no"] = "F-%04d" % (1000 + i * 7 % 9000)
        floor = {"PDX": rng.choice(["3", "4", "5"]), "SEA": "6", "BOI": "2", "WKS": "M"}[p["office"]]
        p["desk"] = "%s %s-%02d" % (p["office"], floor, rng.randint(1, 48))
        p["birthday"] = "%02d-%02d" % (rng.randint(1, 12), rng.randint(1, 28))
    by_id = {p["key"]: p["id"] for p in people}
    for p in people:
        p["manager_id"] = by_id[p["mgr_key"]] if p["mgr_key"] else None
    return people


def high_cost(city):
    return city in POLICY["high_cost_cities"]


if __name__ == "__main__":
    ppl = build_people()
    print(len(ppl), "people")
    from collections import Counter
    print(Counter(p["dept"] for p in ppl))
    print(Counter(p["office"] for p in ppl))
