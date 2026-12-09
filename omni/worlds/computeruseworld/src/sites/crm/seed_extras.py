# Quoralis CRM seed additions: leads, Fernlow's price book, deal products, quotes, files and email templates
"""The parts of the CRM seed added in loop 1's second run (host only; build_seed.py calls `extras`).

Plain words: a real sales CRM also holds the inbound leads nobody has qualified yet (web form enquiries, people met at
a trade show), the price book the salespeople build proposals from, the products on each proposal-stage deal, the
quotes sent to clients with their versions, files attached to deals, and reusable email templates. They are generated
here with their own random generator, so every account, contact, deal, activity and task made before keeps its values.
Every lead's company and person is invented; converted leads point at the account, contact and deal they became.
"""
import datetime as dt
import random

from sitekit import fiction

TODAY = dt.date(2026, 10, 19)
NOW = dt.datetime(2026, 10, 19, 9, 30)

# Fernlow's price book: code, name, family, unit, price (whole dollars), description
PRODUCTS = [
    ("DES-HR", "Workplace design, hourly", "Design services", "hour", 145, "Design team time: programming, layouts, finishes and drawings."),
    ("SPC-PLAN", "Space planning study", "Design services", "1,000 sq ft", 650, "Test fit, adjacency study and two layout options per 1,000 sq ft."),
    ("PM-HR", "Project management, hourly", "Project services", "hour", 125, "Schedule, vendors, site coordination and punch list."),
    ("INST-HR", "Installation crew, hourly", "Project services", "crew hour", 95, "Fernlow install crew time, per installer hour."),
    ("MOVE-HR", "Move crew, hourly", "Project services", "crew hour", 110, "Packing, moving and setting up, per mover hour."),
    ("DELIV", "Delivery and freight", "Project services", "load", 680, "One truck load from Fernlow's workshop to site, with liftgate."),
    ("WS-STD", "Workstation package, standard", "Furniture packages", "seat", 2450, "Desk, task chair, mobile pedestal and monitor arm."),
    ("WS-SIT", "Workstation package, sit-stand", "Furniture packages", "seat", 3180, "Dual-motor standing desk, task chair, pedestal and dual monitor arm."),
    ("SEAT-TASK", "Task chair, contract grade", "Furniture packages", "each", 420, "Mesh task chair with 12-year warranty, assembled."),
    ("MR-PKG", "Meeting room package", "Furniture packages", "room", 9600, "Table for 8, eight chairs, display mount and cable management."),
    ("PO-BOOTH", "Phone booth, single, installed", "Furniture packages", "each", 13900, "Single-person acoustic booth with ventilation and lighting."),
    ("RCPT-PKG", "Reception package", "Furniture packages", "each", 18500, "Reception desk, lounge seating for 6 and wayfinding."),
    ("BRK-PKG", "Breakroom package", "Furniture packages", "each", 14200, "Cafe tables, stools, counter seating and finishes."),
    ("CLN-OP", "Clinic room fit-out", "Clinical", "room", 26500, "Operatory or exam room: casework, sink, seating and finishes."),
    ("ACOUS", "Acoustic treatment", "Finishes", "sq ft", 18, "Wall panels and ceiling baffles, supplied and installed."),
    ("FIN-PAINT", "Paint and finishes", "Finishes", "sq ft", 5, "Paint, wall protection and accent finishes."),
    ("DEMO", "Demolition and disposal", "Construction", "sq ft", 4, "Strip-out of existing fit-out and disposal."),
    ("ALLOW", "Allowance, to be specified", "Allowances", "lump sum", 1, "A budget held for items chosen later, billed at cost."),
    ("WARR-3", "Extended service plan, 3 years", "Services", "plan", 1800, "Annual furniture check, adjustments and parts for 3 years."),
]

TEMPLATES = [
    ("Intro after a referral", "Introductions",
     "Introduction from {referrer}: Fernlow Workspace Co.",
     "Hi {first_name},\n\n{referrer} suggested I get in touch. Fernlow designs, furnishes and installs offices, studios and clinics around "
     "Portland, and we have helped teams like yours plan moves and refreshes.\n\nWould a 20-minute call next week work to hear what {account} "
     "has in mind?\n\nBest,\n{my_name}\n{my_title}, Fernlow Workspace Co."),
    ("Follow up after a site visit", "Follow-up",
     "Thanks for the walk-through at {account}",
     "Hi {first_name},\n\nThank you for showing us the space today. Our notes and measurements are with the design team, and we will send "
     "a first layout within two weeks.\n\nIf anything changes on headcount or timing, just reply here.\n\nBest,\n{my_name}"),
    ("Proposal sent", "Proposals",
     "Your proposal from Fernlow: {deal}",
     "Hi {first_name},\n\nAttached is our proposal for {deal}. It covers the scope we discussed, the furniture schedule and an install "
     "plan, valid for 30 days.\n\nI am happy to walk through it with you and the team. Does Thursday afternoon work?\n\nBest,\n{my_name}\n{my_title}"),
    ("Check in on a proposal", "Proposals",
     "Checking in on the {account} proposal",
     "Hi {first_name},\n\nI wanted to check whether you had a chance to review the proposal, and whether any questions came up from the team."
     "\n\nIf it helps, we can hold the current lead times for another week.\n\nBest,\n{my_name}"),
    ("Meeting confirmation", "Scheduling",
     "Confirmed: our meeting about {deal}",
     "Hi {first_name},\n\nThis confirms our meeting. I will bring the floor plan options and finish samples.\n\nSee you then,\n{my_name}"),
    ("Thank you, project won", "Customers",
     "Thank you from Fernlow, next steps for {account}",
     "Hi {first_name},\n\nThank you for choosing Fernlow. Our project coordinator will contact you this week to book the kickoff and confirm "
     "the install window.\n\nWe are looking forward to it.\n\n{my_name}\n{my_title}"),
    ("Lost deal: keep in touch", "Customers",
     "Thanks for considering Fernlow",
     "Hi {first_name},\n\nThank you for the chance to propose on {deal}. I understand you went another way this time. If anything changes, "
     "or if you need help with a smaller project later, we would be glad to help.\n\nBest,\n{my_name}"),
    ("Quarterly check-in", "Customers",
     "Quick check-in from Fernlow",
     "Hi {first_name},\n\nIt has been a few months since we finished at {account}. How is the space working for the team? We also run a "
     "free furniture check each year for our clients; reply if you would like to book one.\n\nBest,\n{my_name}"),
]

LEAD_SOURCES = [("Website form", 34), ("Trade show: Oregon Workplace Expo", 18), ("Webinar: Designing for hybrid teams", 12),
                ("Referral", 12), ("Cold list", 10), ("Partner", 8), ("Social media", 6)]
DISQUALIFY = ["No budget this year", "Too small for us", "Outside our service area", "Student or job seeker", "Duplicate of an existing account",
              "Chose to do it themselves"]
MESSAGES = {
    "Office fit-out": ["We are moving into about {sqft} sq ft in {city} in {when} and need the whole space designed and furnished for {n} people.",
                       "Our lease renews in {when}. We want to refresh the office for {n} staff and add meeting rooms."],
    "Furniture package": ["Looking for pricing on {n} sit-stand workstations and task chairs, delivered and installed by {when}.",
                          "We need new desks and chairs for {n} people. Can you send a quote and lead times?"],
    "Design consultation": ["Can you help us figure out whether {sqft} sq ft is enough for {n} people before we sign a lease?",
                            "We would like a space plan for a hybrid team of {n}."],
    "Clinic build-out": ["We are opening a second clinic in {city} with {rooms} exam rooms. Do you do clinical build-outs?",
                         "Our practice needs {rooms} more operatories and a new reception area by {when}."],
    "Move management": ["We are relocating {n} staff to {city} in {when} and need help with the move.",
                        "Do you manage office moves? We have about {n} desks to move."],
    "Reconfiguration": ["We want to convert part of our office into phone booths and focus rooms. About {n} people today.",
                        "Hybrid work changed everything; we need to reconfigure our floor for {n} people with hot desks."],
}


def _money_round(v, step=100):
    return int(round(v / float(step))) * step


def extras(t, rng_seed, bs):
    """Add the tables; `bs` is build_seed (its industries, places, territories and helpers)."""
    rng = random.Random(rng_seed + 7)
    acc = {a["id"]: a for a in t["accounts"]}
    con_of = {}
    for c in t["contacts"]:
        con_of.setdefault(c["account_id"], []).append(c)
    users = {u["id"]: u for u in t["users"]}

    # price book
    t["products"] = []
    pid = {}
    for i, (code, name, fam, unit, price, desc) in enumerate(PRODUCTS, 1):
        t["products"].append({"id": i, "code": code, "name": name, "family": fam, "unit": unit, "price": price, "active": 1, "description": desc})
        pid[code] = i
    price = {code: p[4] for code, p in ((x[0], x) for x in PRODUCTS)}

    # products on proposal-stage, negotiation and recently won deals; the last line holds what the deal amount leaves over
    plans = {
        "Office fit-out": [("DES-HR", 0.6), ("PM-HR", 0.5), ("WS-SIT", "seats"), ("MR-PKG", "rooms"), ("PO-BOOTH", "booths"), ("INST-HR", 1.2), ("DELIV", "loads")],
        "Furniture package": [("WS-STD", "seats"), ("SEAT-TASK", "extra"), ("MR-PKG", "rooms"), ("INST-HR", 0.5), ("DELIV", "loads")],
        "Design consultation": [("SPC-PLAN", "ksqft"), ("DES-HR", 0.3)],
        "Clinic build-out": [("CLN-OP", "clinic_rooms"), ("RCPT-PKG", 1), ("DES-HR", 0.5), ("PM-HR", 0.5)],
        "Move management": [("MOVE-HR", 1.5), ("PM-HR", 0.3), ("DELIV", "loads")],
        "Reconfiguration": [("INST-HR", 1.0), ("PO-BOOTH", "booths"), ("ACOUS", "acoustic")],
    }
    t["deal_lines"], t["quotes"], t["files"] = [], [], []
    line_id = quote_n = file_id = 0
    qn = 410
    hist = {}
    for h in t["stage_history"]:
        hist.setdefault(h["deal_id"], []).append(h)
    for d in t["deals"]:
        won_recent = d["stage"] == "Closed won" and (d["closed_at"] or "") >= "2026-03-01"
        if d["stage"] not in ("Proposal", "Negotiation") and not won_recent:
            continue
        hc = d["headcount"] or 10
        qty_of = {"seats": max(2, int(hc * 0.8)), "rooms": max(1, hc // 25), "booths": rng.choice([0, 1, 2, 3]), "loads": max(1, hc // 20),
                  "extra": rng.choice([0, 0, 4, 6, 10]), "ksqft": max(1, (d["sq_ft"] or 2000) // 1000), "clinic_rooms": max(2, hc // 6),
                  "acoustic": _money_round((d["sq_ft"] or 2000) * 0.15, 10)}
        lines = []
        for code, q in plans.get(d["type"], [("DES-HR", 0.5)]):
            if isinstance(q, str):
                n = qty_of[q]
            elif isinstance(q, float):
                n = int(hc * q) + rng.randint(4, 24)
            else:
                n = q
            if n > 0:
                lines.append([code, n])
        target = d["amount"] * rng.uniform(0.82, 0.94)
        for _ in range(40):
            tot = sum(price[c] * n for c, n in lines)
            if tot <= target or not lines:
                break
            for ln in lines:
                ln[1] = max(1, int(ln[1] * 0.85)) if ln[1] > 1 else 1
            if sum(price[c] * n for c, n in lines) == tot:
                lines.pop()
        tot = sum(price[c] * n for c, n in lines)
        rest = d["amount"] - tot
        disc_pct = rng.choice([0, 0, 0, 5, 10]) if d["stage"] in ("Negotiation", "Closed won") else 0
        out = []
        for code, n in lines:
            out.append({"product_id": pid[code], "description": next(p[1] for p in PRODUCTS if p[0] == code), "qty": n,
                        "unit_price": price[code], "discount_pct": 0})
        if disc_pct and out:
            big = max(out, key=lambda x: x["qty"] * x["unit_price"])
            big["discount_pct"] = disc_pct
            rest = d["amount"] - sum(x["qty"] * x["unit_price"] * (100 - x["discount_pct"]) / 100.0 for x in out)
        rest = int(round(rest))
        if rest > 0:
            out.append({"product_id": pid["ALLOW"], "description": rng.choice(["Allowance: finishes to be selected", "Allowance: data and power by others, coordinated",
                                                                             "Allowance: signage and wayfinding", "Allowance: appliances and accessories"]),
                        "qty": 1, "unit_price": rest, "discount_pct": 0})
        for k, x in enumerate(out, 1):
            line_id += 1
            x.update(id=line_id, deal_id=d["id"], sort=k)
            t["deal_lines"].append(x)
        # quotes: one per version sent; the current one matches the deal amount
        hs = hist.get(d["id"], [])
        prop_at = next((h["changed_at"] for h in hs if h["to_stage"] == "Proposal"), d["created"])
        versions = 1 if d["stage"] == "Proposal" else rng.choice([1, 2, 2])
        contact = d["contact_id"]
        for v in range(1, versions + 1):
            quote_n += 1
            qn += rng.randint(3, 11)
            created = dt.datetime.fromisoformat(prop_at) + dt.timedelta(days=(v - 1) * rng.randint(6, 15), hours=2)
            if created > NOW:
                created = NOW - dt.timedelta(days=1)
            last = v == versions
            factor = 1.0 if last else rng.choice([1.04, 1.06, 1.08])
            snap = [{"description": x["description"], "code": PRODUCTS[x["product_id"] - 1][0], "unit": PRODUCTS[x["product_id"] - 1][3],
                     "qty": x["qty"], "unit_price": int(round(x["unit_price"] * factor)) if x["product_id"] != pid["ALLOW"] else int(round(x["unit_price"] * factor)),
                     "discount_pct": 0 if not last else x["discount_pct"]} for x in out]
            total = int(round(sum(s["qty"] * s["unit_price"] * (100 - s["discount_pct"]) / 100.0 for s in snap)))
            valid = created.date() + dt.timedelta(days=30)
            if not last:
                status = "Superseded"
            elif d["stage"] == "Closed won":
                status = "Accepted"
            elif valid < TODAY:
                status = "Expired"
            else:
                status = "Sent"
            no = "FQ-26-%04d" % qn
            t["quotes"].append({"id": quote_n, "quote_no": no, "deal_id": d["id"], "version": v, "status": status, "created": created.isoformat(timespec="seconds"),
                                "valid_until": valid.isoformat(), "total": total, "contact_id": contact, "user_id": d["owner_id"],
                                "sent_at": (created + dt.timedelta(minutes=40)).isoformat(timespec="seconds"),
                                "terms": "50% deposit on signature, balance on completion. Prices in US dollars, before tax.",
                                "notes": None if v == 1 else "Revised after the budget review: value-engineered the casework.",
                                "lines": snap})
            file_id += 1
            t["files"].append({"id": file_id, "deal_id": d["id"], "account_id": d["account_id"], "name": "Quote %s.pdf" % no, "kind": "quote",
                               "ref": no, "size": 0, "ctype": "application/pdf", "sha256": None, "uploaded": created.isoformat(timespec="seconds"),
                               "user_id": d["owner_id"], "description": "Quote version %d" % v, "source": "seed"})
        # a few working files per deal
        a = acc[d["account_id"]]
        extras_files = [("%s floor plan, rev %s.pdf" % (a["name"], rng.choice("ABC")), "floorplan", "Layout the client approved for pricing"),
                        ("Site survey notes.pdf", "survey", "Measurements and photos from the site walk")]
        if d["stage"] == "Closed won":
            extras_files.append(("Signed agreement.pdf", "agreement", "Countersigned by both parties"))
        for name, kind, desc in extras_files[:rng.choice([1, 2, 2, 3])]:
            file_id += 1
            t["files"].append({"id": file_id, "deal_id": d["id"], "account_id": d["account_id"], "name": name, "kind": kind, "ref": None,
                               "size": 0, "ctype": "application/pdf", "sha256": None,
                               "uploaded": min(dt.datetime.fromisoformat(d["created"]) + dt.timedelta(days=rng.randint(3, 20)),
                                               NOW - dt.timedelta(hours=18)).isoformat(timespec="seconds"),
                               "user_id": rng.choice([d["owner_id"], 7, 8]), "description": desc, "source": "seed"})

    # email templates
    t["email_templates"] = []
    for i, (name, cat, subj, body) in enumerate(TEMPLATES, 1):
        t["email_templates"].append({"id": i, "name": name, "category": cat, "subject": subj, "body": body,
                                     "updated": (TODAY - dt.timedelta(days=30 + i * 11)).isoformat(), "user_id": 1, "shared": 1})

    # leads
    t["leads"] = []
    lead_acts = []
    used_people = {(c["first"], c["last"]) for c in t["contacts"]}
    names = {a["name"] for a in t["accounts"]}
    INDUSTRIES, PLACES, THINGS, TYPES = bs.INDUSTRIES, bs.PLACES, bs.THINGS, bs.TYPES
    TERRITORY_OF_CITY, TERR_OWNERS, CITY_WEIGHT = bs.TERRITORY_OF_CITY, bs.TERR_OWNERS, bs.CITY_WEIGHT
    wchoice, biz_time, weekday_on_or_after = bs.wchoice, bs.biz_time, bs.weekday_on_or_after
    tinfo = {x[0]: x for x in TYPES}
    cities = list(CITY_WEIGHT.items())
    lid = 0
    # converted leads: prospects and customers that came in through the website, a show or outreach in the last year
    conv = [a for a in t["accounts"] if a["source"] in ("Website", "Trade show", "Social media", "Cold outreach")
            and a["created"] >= (TODAY - dt.timedelta(days=380)).isoformat() and con_of.get(a["id"])]
    conv.sort(key=lambda a: a["created"])
    for a in conv:
        c = con_of[a["id"]][0]
        d = next((x for x in sorted(t["deals"], key=lambda x: x["created"]) if x["account_id"] == a["id"]), None)
        conv_at = dt.datetime.fromisoformat(a["created"] + "T10:00:00") + dt.timedelta(minutes=rng.randint(0, 300))
        created = conv_at - dt.timedelta(days=rng.randint(3, 30), hours=rng.randint(0, 5))
        src = {"Website": "Website form", "Trade show": "Trade show: Oregon Workplace Expo", "Social media": "Social media", "Cold outreach": "Cold list"}[a["source"]]
        typ = d["type"] if d else rng.choice([x[0] for x in TYPES])
        lid += 1
        t["leads"].append({"id": lid, "first": c["first"], "last": c["last"], "company": a["name"], "title": c["title"], "email": c["email"],
                           "phone": c["phone"], "city": a["city"], "state": a["state"], "employees": a["employees"], "source": src,
                           "status": "Converted", "rating": rng.choice(["Hot", "Warm"]), "owner_id": a["owner_id"] if a["owner_id"] != 6 else 2,
                           "interest": typ, "est_value": d["amount"] if d else _money_round(rng.uniform(*tinfo[typ][3]), 1000),
                           "notes": rng.choice(MESSAGES[typ]).format(sqft="{:,}".format(a["sq_ft"]), city=a["city"], when="the spring",
                                                                   n=a["employees"], rooms=max(2, a["employees"] // 8)),
                           "created": created.isoformat(timespec="seconds"), "updated": conv_at.isoformat(timespec="seconds"),
                           "last_activity": conv_at.isoformat(timespec="seconds"), "converted_at": conv_at.isoformat(timespec="seconds"),
                           "account_id": a["id"], "contact_id": c["id"], "deal_id": d["id"] if d else None, "disqualified_reason": None})
    # open, nurturing and disqualified leads: companies Fernlow has not worked with yet
    plan = [("New", 26), ("Working", 34), ("Nurturing", 22), ("Disqualified", 18)]
    ind_pairs = [(k, v[0]) for k, v in INDUSTRIES.items()]
    dup_accounts = [a for a in t["accounts"] if a["type"] in ("Customer", "Prospect")][5:200:33]
    for status, count in plan:
        for k in range(count):
            dup = None
            if status in ("New", "Working") and k < 3 and dup_accounts:
                dup = dup_accounts.pop(0)
            if dup:
                name, ind, city, st = dup["name"], dup["industry"], dup["city"], dup["state"]
                web = dup["website"]
                emp = dup["employees"]
            else:
                ind = wchoice(rng, ind_pairs)
                for _ in range(50):
                    s1, s2 = rng.sample(fiction.LAST, 2)
                    th1, th2 = rng.sample(THINGS, 2)
                    name = rng.choice(INDUSTRIES[ind][1]).format(place=rng.choice(PLACES), surname=s1, surname2=s2, thing=th1, thing2=th2)
                    if name not in names:
                        break
                names.add(name)
                city = wchoice(rng, cities)
                st = "WA" if TERRITORY_OF_CITY[city] == "Southwest Washington" else "OR"
                web = "".join(ch for ch in name.lower().replace("&", "and") if ch.isalnum())[:22] + ".test"
                lo, hi = INDUSTRIES[ind][3]
                emp = rng.randint(lo, hi)
            if status == "Disqualified" and k % 6 == 2:
                city, st = rng.choice([("Boise", "ID"), ("Bend", "OR"), ("Medford", "OR"), ("Spokane", "WA")])
            f, l = fiction.person(rng, used_people)
            title = rng.choice(INDUSTRIES[ind][2])
            typ = wchoice(rng, [(x[0], x[1]) for x in TYPES])
            if ind != "Healthcare" and typ == "Clinic build-out":
                typ = "Office fit-out"
            lo, hi = tinfo[typ][3]
            est = _money_round(rng.uniform(lo, lo + (hi - lo) * min(1.0, emp / 90.0)), 1000)
            age = {"New": rng.randint(0, 9), "Working": rng.randint(5, 45), "Nurturing": rng.randint(50, 220), "Disqualified": rng.randint(10, 260)}[status]
            created = biz_time(rng, TODAY - dt.timedelta(days=age), 7, 18)
            if created > NOW:
                created = NOW - dt.timedelta(minutes=rng.randint(15, 600))
            terr = TERRITORY_OF_CITY.get(city)
            owner = rng.choice(TERR_OWNERS[terr]) if terr else 1
            if status == "New" and k % 4 == 1:
                owner = None
            src = wchoice(rng, LEAD_SOURCES)
            if src.startswith("Trade show"):
                created = biz_time(rng, dt.date(2026, 9, rng.choice([16, 17])), 9, 17) if status != "New" else created
            msg = rng.choice(MESSAGES[typ]).format(sqft="{:,}".format(int(emp * 190 / 100) * 100), city=city,
                                                  when=rng.choice(["January", "March", "the spring", "the summer", "next year"]),
                                                  n=emp, rooms=max(2, emp // 8))
            reason = None
            if status == "Disqualified":
                reason = "Outside our service area" if city in ("Boise", "Bend", "Medford", "Spokane") else rng.choice(DISQUALIFY[:2] + DISQUALIFY[3:])
            if dup:
                msg = "Filled in the website form again; " + msg[0].lower() + msg[1:]
            lid += 1
            row = {"id": lid, "first": f, "last": l, "company": name, "title": title,
                   "email": "%s.%s@%s" % (f.lower(), l.lower(), web), "phone": fiction.phone(rng), "city": city, "state": st, "employees": emp,
                   "source": src, "status": status, "rating": wchoice(rng, [("Hot", 2), ("Warm", 5), ("Cold", 3)]) if status != "Disqualified" else "Cold",
                   "owner_id": owner, "interest": typ, "est_value": est, "notes": msg, "created": created.isoformat(timespec="seconds"),
                   "updated": created.isoformat(timespec="seconds"), "last_activity": None, "converted_at": None, "account_id": None,
                   "contact_id": None, "deal_id": None, "disqualified_reason": reason}
            # touches
            n_touch = {"New": 0, "Working": rng.randint(1, 3), "Nurturing": rng.randint(1, 2), "Disqualified": rng.randint(0, 1)}[status]
            last = created
            for i in range(n_touch):
                day = weekday_on_or_after((last + dt.timedelta(days=rng.randint(1, 9))).date())
                if day > TODAY:
                    break
                when = biz_time(rng, day)
                if when > NOW:
                    when = NOW - dt.timedelta(minutes=rng.randint(10, 120))
                typ_a = "Call" if i == 0 else rng.choice(["Email", "Call", "Email"])
                if typ_a == "Call":
                    outcome = rng.choice(["Connected", "Connected", "Left voicemail", "No answer"])
                    subj = "Call with %s" % f if outcome == "Connected" else "Tried to reach %s" % f
                    body = {"Connected": rng.choice(["Confirmed about %d people; budget not set yet." % emp, "They are comparing two other firms; wants a site walk.",
                                                     "Timing is %s; decision by the owner." % rng.choice(["Q1", "spring", "after the lease is signed"])]),
                            "Left voicemail": "Left a voicemail with my direct line.", "No answer": "No answer; will try again."}[outcome]
                else:
                    outcome = None
                    subj = rng.choice(["Sent capabilities deck", "Sent two similar projects", "Replied to the web enquiry"])
                    body = rng.choice(["Sent our deck and asked for a 20-minute call.", "Shared two case studies close to their size.",
                                       "Answered the questions from the form."])
                lead_acts.append({"type": typ_a, "subject": subj, "body": body, "at": when.isoformat(), "duration_min": rng.choice([5, 10, 15]) if typ_a == "Call" else None,
                                  "outcome": outcome, "user_id": owner or 1, "account_id": None, "contact_id": None, "deal_id": None,
                                  "created": when.isoformat(), "lead_id": lid})
                row["last_activity"] = when.isoformat()
                row["updated"] = when.isoformat()
                last = when
            if status == "Nurturing":
                row["notes"] += " Revisit in Q1: they asked us to check back after the holidays."
            t["leads"].append(row)
    next_id = max(a["id"] for a in t["activities"])
    for a in sorted(lead_acts, key=lambda x: x["at"]):
        next_id += 1
        a["id"] = next_id
        t["activities"].append(a)
    # follow-up tasks for working leads
    tid = max(x["id"] for x in t["tasks"])
    for ld in t["leads"]:
        if ld["status"] == "Working" and ld["owner_id"] and rng.random() < 0.55:
            tid += 1
            due = weekday_on_or_after(TODAY + dt.timedelta(days=rng.randint(-4, 10)))
            t["tasks"].append({"id": tid, "subject": "Follow up with %s %s (%s)" % (ld["first"], ld["last"], ld["company"]), "due": due.isoformat(),
                               "priority": "Normal", "status": "Open", "user_id": ld["owner_id"], "account_id": None, "contact_id": None,
                               "deal_id": None, "notes": None, "created": (TODAY - dt.timedelta(days=rng.randint(1, 8))).isoformat(),
                               "completed_at": None, "lead_id": ld["id"]})
    return t
