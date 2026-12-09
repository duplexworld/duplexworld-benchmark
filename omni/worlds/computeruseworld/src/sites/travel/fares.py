# Halcyra's flight and hotel engine: time zones, schedules, fares, connections, hotel rates, the policy check
"""The travel site's engine, shared by the server (at run time, standard library only) and the seed builder.

Plain words: flights are timetables (a flight number that leaves at the same local time on given weekdays), so a
search for any date in the next eleven months finds real-looking departures. Each departure's price comes from a fixed
formula (distance, time of day, weekday, how far ahead, the airline, and a stable per-flight wobble), so the same
search always shows the same prices; a scenario that needs an exact price pins it in the seed's fare_overrides table.
One-stop trips are built from two flights through a hub. Hotels are priced the same way. The policy check marks
every fare and every hotel In policy or Out of policy, with the reason written out.

For scenario authors, on the host:

 python3 src/sites/travel/fares.py PDX DEN # the results page's fares, as text
"""
import datetime as dt
import hashlib
import json
import math

FAMILIES = ["BAS", "STD", "FLX", "PRM", "BUS"]
FAMILY_NAME = {"BAS": "Basic", "STD": "Standard", "FLX": "Flex", "PRM": "Premium", "BUS": "Business"}
FAMILY_MULT = {"BAS": 0.82, "STD": 1.0, "FLX": 1.48, "PRM": 1.86, "BUS": 3.15}
TZ_RULE = {"pacific": -8, "mountain": -7, "arizona": -7, "central": -6, "eastern": -5, "hawaii": -10}
NO_DST = {"arizona", "hawaii"}
EXCISE = 0.075            # US domestic ticket tax on the base fare
SEGMENT_FEE = 520         # cents, per segment
SECURITY_FEE = 560        # cents, per enplanement
FACILITY_FEE = 450        # cents, per enplanement, at most two per one-way


# ------------------------------------------------------------------------------------------------ time
def _nth_sunday(year, month, n):
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + dt.timedelta(days=7 * (n - 1))


def is_dst(d):
    """US daylight saving time: second Sunday of March to first Sunday of November."""
    return _nth_sunday(d.year, 3, 2) <= d < _nth_sunday(d.year, 11, 1)


def utc_offset(tz, d):
    return TZ_RULE[tz] + (1 if tz not in NO_DST and is_dst(d) else 0)


def tz_abbr(tz, d):
    names = {"pacific": ("PST", "PDT"), "mountain": ("MST", "MDT"), "arizona": ("MST", "MST"), "central": ("CST", "CDT"),
             "eastern": ("EST", "EDT"), "hawaii": ("HST", "HST")}
    return names[tz][1 if (tz not in NO_DST and is_dst(d)) else 0]


def arrival(dep_local, block_min, tz_from, tz_to):
    """Local arrival datetime for a local departure datetime."""
    utc = dep_local - dt.timedelta(hours=utc_offset(tz_from, dep_local.date())) + dt.timedelta(minutes=block_min)
    return utc + dt.timedelta(hours=utc_offset(tz_to, utc.date()))


def miles_between(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def block_minutes(miles, eastbound):
    m = 32 + miles / 505.0 * 60 * (0.95 if eastbound else 1.07)
    return int(round(m / 5.0) * 5)


def hhmm_to_min(s):
    return int(s[:2]) * 60 + int(s[3:5])


def fmt_dur(minutes):
    h, m = divmod(int(minutes), 60)
    return "%dh %02dm" % (h, m) if h else "%dm" % m


# ------------------------------------------------------------------------------------------------ prices
def wobble(*parts):
    """A stable number in [0, 1) from the parts."""
    h = hashlib.md5("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:8], 16) / float(0x100000000)


def taxes_for(base_cents, segments):
    enpl = segments
    return int(round(base_cents * EXCISE)) + SEGMENT_FEE * segments + SECURITY_FEE * enpl + FACILITY_FEE * min(enpl, 2)


def split_total(total_cents, segments):
    """A pinned total back into base fare and taxes."""
    fixed = SEGMENT_FEE * segments + SECURITY_FEE * segments + FACILITY_FEE * min(segments, 2)
    base = int(round((total_cents - fixed) / (1 + EXCISE)))
    return base, total_cents - base


def leg_base(sched, date, family, today, airline):
    """The base fare of one flight on one date in one fare family, in cents (before taxes)."""
    std = sched["base_cents"]
    dep = hhmm_to_min(sched["dep"])
    if dep < 6 * 60 + 30 or dep >= 21 * 60 + 30:
        tod = 0.86
    elif dep < 9 * 60:
        tod = 1.14
    elif dep < 15 * 60 + 30:
        tod = 0.95
    elif dep < 19 * 60:
        tod = 1.09
    else:
        tod = 0.97
    wd = {0: 1.1, 1: 0.9, 2: 0.9, 3: 1.08, 4: 1.13, 5: 0.86, 6: 1.12}[date.weekday()]
    ahead = (date - today).days
    adv = 1.55 if ahead < 7 else (1.28 if ahead < 14 else (1.1 if ahead < 21 else 1.0))
    jit = 0.88 + 0.3 * wobble(sched["flight"], date.isoformat())
    mult = FAMILY_MULT[family] * (0.86 if family == "BAS" and airline.get("low_cost") else 1.0)
    cents = std * tod * wd * adv * jit * mult
    return int(round(cents / 100.0)) * 100


def seats_left(flight, date, family):
    w = wobble("seats", flight, date.isoformat(), family)
    if w < 0.05 and family != "STD":
        return 0
    if w < 0.35:
        return 1 + int(w * 20) % 7
    return None          # plenty


# ------------------------------------------------------------------------------------------------ search
class Network:
    """The timetable and prices, loaded from the database rows (the server) or the seed tables (the builder)."""

    def __init__(self, airports, airlines, schedules, overrides, policy, today):
        self.airports = {a["code"]: a for a in airports}
        self.airlines = {a["code"]: dict(a, fares=a["fares"].split(","), low_cost=bool(a.get("low_cost"))) for a in airlines}
        self.by_origin = {}
        for s in schedules:
            self.by_origin.setdefault(s["origin"], []).append(s)
        self.by_flight = {s["flight"]: s for s in schedules}
        self.overrides = {(o["date"], o["flight"], o["fare"]): o for o in overrides}
        self.policy = policy
        self.today = today

    def departures(self, origin, dest, date):
        out = []
        for s in self.by_origin.get(origin, []):
            if s["dest"] != dest or str(date.isoweekday()) not in s["days"]:
                continue
            if s["valid_from"] and date.isoformat() < s["valid_from"]:
                continue
            if s["valid_to"] and date.isoformat() > s["valid_to"]:
                continue
            out.append(s)
        return out

    def segment(self, s, date):
        a, b = self.airports[s["origin"]], self.airports[s["dest"]]
        dep = dt.datetime.combine(date, dt.time(hhmm_to_min(s["dep"]) // 60, hhmm_to_min(s["dep"]) % 60))
        arr = arrival(dep, s["block_min"], a["tz"], b["tz"])
        return {"flight": s["flight"], "airline": s["airline"], "origin": s["origin"], "dest": s["dest"], "dep": dep,
                "arr": arr, "block_min": s["block_min"], "aircraft": s["aircraft"], "miles": s["miles"]}

    def fare_for(self, segs, date, family):
        """(total cents, base, taxes, seats) for an itinerary in one family, or None when not sold."""
        for sg in segs:
            if family not in self.airlines[sg["airline"]]["fares"]:
                return None
        names = "+".join(s["flight"] for s in segs)
        ov = self.overrides.get((date.isoformat(), names, family))
        if ov:
            if not ov["total_cents"]:
                return None
            base, tax = split_total(ov["total_cents"], len(segs))
            return ov["total_cents"], base, tax, ov.get("seats")
        # another family of this itinerary is pinned: price this one from it, so the families stay in order
        for fam in ("STD", "FLX", "BAS", "PRM", "BUS"):
            pin = self.overrides.get((date.isoformat(), names, fam))
            if pin and pin["total_cents"]:
                pbase, _ = split_total(pin["total_cents"], len(segs))
                low = self.airlines[segs[0]["airline"]]["low_cost"]

                def mult(f):
                    return FAMILY_MULT[f] * (0.86 if f == "BAS" and low else 1.0)
                base = int(round(pbase * mult(family) / mult(fam) / 100.0)) * 100
                tax = taxes_for(base, len(segs))
                return base + tax, base, tax, seats_left(names, date, family) or None
        base = 0
        seats = None
        for sg in segs:
            sched = self.by_flight[sg["flight"]]
            b = leg_base(sched, sg["dep"].date(), family, self.today, self.airlines[sg["airline"]])
            base += b
            sl = seats_left(sg["flight"], sg["dep"].date(), family)
            if sl == 0:
                return None
            if sl is not None:
                seats = sl if seats is None else min(seats, sl)
        if len(segs) > 1:
            base = int(round(base * 0.84 / 100.0)) * 100
        tax = taxes_for(base, len(segs))
        return base + tax, base, tax, seats

    def options(self, origin, dest, date, max_connections=14):
        """Every way from origin to dest on date: nonstops and one-stop connections through a hub."""
        opts = []
        for s in self.departures(origin, dest, date):
            opts.append([self.segment(s, date)])
        conns = []
        for s1 in self.by_origin.get(origin, []):
            hub = s1["dest"]
            if hub == dest or str(date.isoweekday()) not in s1["days"]:
                continue
            seg1 = self.segment(s1, date)
            for s2 in self.departures(hub, dest, seg1["arr"].date()):
                a1, a2 = self.airlines[s1["airline"]], self.airlines[s2["airline"]]
                if s1["airline"] != s2["airline"] and a2["code"] not in (a1.get("partner") or "").split(","):
                    continue
                seg2 = self.segment(s2, seg1["arr"].date())
                lay = (seg2["dep"] - seg1["arr"]).total_seconds() / 60.0
                if 45 <= lay <= 270:
                    conns.append([seg1, seg2])
        conns.sort(key=lambda sg: (elapsed(sg, self.airports), sg[0]["dep"]))
        seen = set()
        for c in conns:
            k = (c[0]["flight"], c[1]["dep"])
            if k in seen:
                continue
            seen.add(k)
            opts.append(c)
            if len(opts) > 60 or len([o for o in opts if len(o) > 1]) >= max_connections:
                break
        return opts

    def priced(self, origin, dest, date):
        """The options with every fare family priced and checked against the policy."""
        out = []
        for segs in self.options(origin, dest, date):
            fares = []
            for fam in FAMILIES:
                p = self.fare_for(segs, date, fam)
                if not p:
                    continue
                total, base, tax, seats = p
                ok, reasons = self.check_fare(segs, fam, total)
                fares.append({"family": fam, "name": FAMILY_NAME[fam], "total": total, "base": base, "taxes": tax,
                              "seats": seats, "in_policy": ok, "reasons": reasons})
            if not fares:
                continue
            out.append({"key": option_key(date, segs), "segments": segs, "stops": len(segs) - 1,
                        "elapsed": elapsed(segs, self.airports), "flying": sum(s["block_min"] for s in segs), "fares": fares,
                        "airlines": sorted({s["airline"] for s in segs})})
        return out

    def check_fare(self, segs, family, total):
        P = self.policy
        flying = sum(s["block_min"] for s in segs)
        reasons = []
        if family == "BAS":
            reasons.append("Basic fares are not allowed")
        if family == "PRM" and flying < P["premium_min_block_minutes"]:
            reasons.append("Premium needs a flight of 4 hours or more")
        if family == "BUS" and flying <= P["business_min_block_minutes"]:
            reasons.append("Business needs a flight over 6 hours")
        if total > P["air_one_way_cap_cents"]:
            reasons.append("Over the $%s one-way cap" % "{:,.0f}".format(P["air_one_way_cap_cents"] / 100.0))
        return not reasons, reasons

    def find(self, key):
        """The segments of an option key, or None."""
        try:
            d, flights = key.split(":", 1)
            date = dt.date.fromisoformat(d)
        except ValueError:
            return None, None
        segs = []
        cur = date
        for i, f in enumerate(flights.split("+")):
            s = self.by_flight.get(f.replace("-", " "))
            if not s:
                return None, None
            if i == 0 and str(cur.isoweekday()) not in s["days"]:
                return None, None
            sg = self.segment(s, cur)
            if segs and not (45 <= (sg["dep"] - segs[-1]["arr"]).total_seconds() / 60.0 <= 270):
                return None, None
            segs.append(sg)
            cur = sg["arr"].date()
        return date, segs


def elapsed(segs, airports):
    a, b = airports[segs[0]["origin"]], airports[segs[-1]["dest"]]
    dep_utc = segs[0]["dep"] - dt.timedelta(hours=utc_offset(a["tz"], segs[0]["dep"].date()))
    arr_utc = segs[-1]["arr"] - dt.timedelta(hours=utc_offset(b["tz"], segs[-1]["arr"].date()))
    return int((arr_utc - dep_utc).total_seconds() // 60)


def option_key(date, segs):
    return "%s:%s" % (date.isoformat(), "+".join(s["flight"].replace(" ", "-") for s in segs))


# ------------------------------------------------------------------------------------------------ hotels
ROOM_TYPES = [("KING", "King room", "1 king bed", 2, 1.0, 1), ("QQ", "Two queen beds", "2 queen beds", 4, 1.06, 1),
              ("KADV", "King room, pay now", "1 king bed, non-refundable", 2, 0.88, 0),
              ("CLUB", "Club level king", "1 king bed, club lounge", 2, 1.32, 1), ("STE", "King suite", "1 king bed, sitting room", 3, 1.6, 1)]


def hotel_night_rate(hotel, date, override=None):
    """The King room rate for one night, in whole dollars (cents)."""
    if override:
        return override
    base = hotel["base_cents"]
    wd = 0.88 if date.weekday() in (4, 5) else (0.97 if date.weekday() == 6 else 1.0)
    season = {1: 0.88, 2: 0.9, 3: 0.95, 4: 1.0, 5: 1.05, 6: 1.12, 7: 1.15, 8: 1.12, 9: 1.08, 10: 1.04, 11: 0.97, 12: 0.93}[date.month]
    jit = 0.94 + 0.14 * wobble(hotel["code"], date.isoformat())
    return int(round(base * wd * season * jit / 100.0)) * 100


def stay_price(hotel, room, check_in, check_out, overrides, tax_rate, rooms=1):
    nights = []
    d = check_in
    while d < check_out:
        ov = overrides.get((hotel["code"], d.isoformat()))
        nights.append(int(round(hotel_night_rate(hotel, d, ov) * room["mult"] / 100.0)) * 100)
        d += dt.timedelta(days=1)
    sub = sum(nights) * rooms
    tax = int(round(sub * tax_rate))
    avg = int(round(sum(nights) / float(len(nights)))) if nights else 0
    return {"nights": nights, "avg": avg, "subtotal": sub, "taxes": tax, "total": sub + tax}


def hotel_cap(policy, city_row):
    return policy["hotel_cap_high_cost_cents"] if city_row.get("high_cost") else policy["hotel_cap_cents"]


# ------------------------------------------------------------------------------------------------ the command line
def _main(argv):
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    seed_path = os.path.join(here, "..", "..", "..", "data", "sites", "travel", "seed.json")
    T = json.load(open(seed_path, encoding="utf-8"))["tables"]
    pol = json.loads(next(r["v"] for r in T["settings"] if r["k"] == "policy"))
    net = Network(T["airports"], T["airlines"], T["schedules"], T.get("fare_overrides", []), pol, dt.date(2026, 10, 19))
    o, d, day = argv[0], argv[1], dt.date.fromisoformat(argv[2])
    for opt in net.priced(o, d, day):
        segs = opt["segments"]
        names = " + ".join(s["flight"] for s in segs)
        print("%-18s %s -> %s  %s, %s" % (names, segs[0]["dep"].strftime("%H:%M"), segs[-1]["arr"].strftime("%H:%M"),
                                          "nonstop" if not opt["stops"] else "1 stop " + segs[0]["dest"], fmt_dur(opt["elapsed"])))
        for f in opt["fares"]:
            print("      %-9s $%8.2f  %s%s" % (f["name"], f["total"] / 100.0, "in policy" if f["in_policy"] else "OUT: " + "; ".join(f["reasons"]),
                                            ("  (%d left)" % f["seats"]) if f["seats"] else ""))


if __name__ == "__main__":
    import sys
    _main(sys.argv[1:])
