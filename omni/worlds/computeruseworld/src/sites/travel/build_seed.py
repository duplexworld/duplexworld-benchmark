# generates data/sites/travel/seed.json (Halcyra: timetables, hotels, Fernlow's travellers, trips, approvals)
"""Build the Halcyra travel seed, deterministically.

Plain words: this writes the travel site's starting data: 26 real US airports (named by city, never after a person), six invented airlines flying about
four hundred timetabled flights between them, about 150 invented hotels in 25 cities with landmarks to measure
distance from, every Fernlow employee's travel profile (read from the intranet's seed, so names, titles and managers
agree), and a year of Fernlow's trips with their flights, hotels and approvals. Run it after the intranet seed.

 $PY src/sites/travel/build_seed.py # writes data/sites/travel/seed.json
 $PY src/sites/travel/build_seed.py --check # rebuilds in memory and says whether the file is current
"""
import argparse
import datetime as dt
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "intranet"))
import fares  # noqa: E402
import company  # noqa: E402
from company import POLICY, TODAY  # noqa: E402

WORLD = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
OUT = os.path.join(WORLD, "data", "sites", "travel", "seed.json")
INTRANET_SEED = os.path.join(WORLD, "data", "sites", "intranet", "seed.json")
D = dt.date

AIRPORTS = [
    ("PDX", "Portland International Airport", "Portland", "OR", 45.5887, -122.5975, "pacific"),
    ("SEA", "Seattle-Tacoma International Airport", "Seattle", "WA", 47.4502, -122.3088, "pacific"),
    ("GEG", "Spokane International Airport", "Spokane", "WA", 47.6199, -117.5338, "pacific"),
    ("BOI", "Boise Airport", "Boise", "ID", 43.5644, -116.2228, "mountain"),
    ("EUG", "Eugene Airport", "Eugene", "OR", 44.1246, -123.2119, "pacific"),
    ("RDM", "Redmond Municipal Airport", "Bend", "OR", 44.2541, -121.1500, "pacific"),
    ("MFR", "Rogue Valley International-Medford Airport", "Medford", "OR", 42.3742, -122.8735, "pacific"),
    ("SFO", "San Francisco International Airport", "San Francisco", "CA", 37.6213, -122.3790, "pacific"),
    ("OAK", "Oakland International Airport", "Oakland", "CA", 37.7126, -122.2197, "pacific"),
    ("SJC", "San Jose International Airport", "San Jose", "CA", 37.3639, -121.9289, "pacific"),
    ("SMF", "Sacramento International Airport", "Sacramento", "CA", 38.6954, -121.5908, "pacific"),
    ("LAX", "Los Angeles International Airport", "Los Angeles", "CA", 33.9416, -118.4085, "pacific"),
    ("SAN", "San Diego International Airport", "San Diego", "CA", 32.7338, -117.1933, "pacific"),
    ("LAS", "Las Vegas International Airport", "Las Vegas", "NV", 36.0840, -115.1537, "pacific"),
    ("PHX", "Phoenix Sky Harbor International Airport", "Phoenix", "AZ", 33.4342, -112.0116, "arizona"),
    ("SLC", "Salt Lake City International Airport", "Salt Lake City", "UT", 40.7899, -111.9791, "mountain"),
    ("DEN", "Denver International Airport", "Denver", "CO", 39.8561, -104.6737, "mountain"),
    ("DFW", "Dallas Fort Worth International Airport", "Dallas", "TX", 32.8998, -97.0403, "central"),
    ("AUS", "Austin International Airport", "Austin", "TX", 30.1975, -97.6664, "central"),
    ("ORD", "Chicago International Airport", "Chicago", "IL", 41.9742, -87.9073, "central"),
    ("MSP", "Minneapolis-Saint Paul International Airport", "Minneapolis", "MN", 44.8848, -93.2223, "central"),
    ("ATL", "Atlanta International Airport", "Atlanta", "GA", 33.6407, -84.4277, "eastern"),
    ("EWR", "Newark Liberty International Airport", "New York", "NJ", 40.6895, -74.1745, "eastern"),
    ("BOS", "Boston International Airport", "Boston", "MA", 42.3656, -71.0096, "eastern"),
    ("DCA", "Washington National Airport", "Washington", "DC", 38.8512, -77.0402, "eastern"),
    ("HNL", "Honolulu International Airport", "Honolulu", "HI", 21.3245, -157.9251, "hawaii"),
]

AIRLINES = [
    # code, name, short, colour, hubs, partners, fares sold, low cost, about
    ("CV", "Corvane Air", "Corvane", "#0b5f7a", "SEA,PDX,LAX", "BM", "BAS,STD,FLX,PRM,BUS", 0,
     "The Northwest's largest airline, with hubs in Seattle, Portland and Los Angeles."),
    ("AT", "Altamere Airlines", "Altamere", "#7a1f3d", "DEN,ORD,DFW", "", "BAS,STD,FLX,PRM,BUS", 0,
     "A national network airline with hubs in Denver, Chicago and Dallas Fort Worth."),
    ("VL", "Velloran Airways", "Velloran", "#2e3f8f", "SLC,MSP,ATL", "", "BAS,STD,FLX,PRM,BUS", 0,
     "A national airline with hubs in Salt Lake City, Minneapolis and Atlanta."),
    ("TS", "Tessaline", "Tessaline", "#e2711d", "", "", "BAS,STD,FLX", 1,
     "A low-fare airline: every seat is economy, and bags and seats cost extra on Basic fares."),
    ("BM", "Brightmere Air", "Brightmere", "#3c8d5a", "PDX,SEA", "CV", "STD,FLX", 0,
     "The regional airline of the Northwest, flying for Corvane Air on short routes."),
]

FARE_FAMILIES = [
    ("BAS", "Basic", "Economy", 1, "No changes", "No refund; cancelled within 24 hours of booking only",
     "Personal item only; carry-on bag $35, checked bag $40", "Assigned at check-in", "Last group", "50 percent"),
    ("STD", "Standard", "Economy", 2, "Changes allowed, you pay any difference in fare", "Cancel for a travel credit",
     "Carry-on bag included; first checked bag $35", "Choose a standard seat for free", "Group 4", "100 percent"),
    ("FLX", "Flex", "Economy", 3, "Free changes, same-day change included", "Full refund to the card",
     "Carry-on and first checked bag included", "Choose any economy seat, including extra legroom", "Group 3", "125 percent"),
    ("PRM", "Premium", "Premium economy", 4, "Free changes", "Full refund to the card",
     "Carry-on and two checked bags included", "Premium economy seats, 5 inches more legroom", "Group 2", "150 percent"),
    ("BUS", "Business", "Business", 5, "Free changes", "Full refund to the card",
     "Carry-on and two checked bags included", "Lie-flat or recliner seats at the front", "Group 1", "200 percent"),
]

# Routes: (a, b, {airline: departures a day}); each runs both ways with its own times.
ROUTES = [
    ("PDX", "SEA", {"BM": 6, "CV": 3}), ("PDX", "GEG", {"BM": 3}), ("PDX", "BOI", {"BM": 3}), ("PDX", "EUG", {"BM": 2}),
    ("PDX", "RDM", {"BM": 2}), ("PDX", "MFR", {"BM": 2}), ("PDX", "SFO", {"CV": 4, "TS": 2, "AT": 1}),
    ("PDX", "SJC", {"CV": 3}), ("PDX", "OAK", {"TS": 3}), ("PDX", "SMF", {"CV": 2, "TS": 1}),
    ("PDX", "LAX", {"CV": 5, "TS": 2, "AT": 1}), ("PDX", "SAN", {"CV": 3, "TS": 1}), ("PDX", "LAS", {"TS": 3, "CV": 2}),
    ("PDX", "PHX", {"CV": 2, "TS": 2}), ("PDX", "SLC", {"VL": 3, "CV": 1}), ("PDX", "DEN", {"AT": 2, "TS": 1}),
    ("PDX", "DFW", {"AT": 3, "CV": 1}), ("PDX", "AUS", {"CV": 1, "TS": 1}), ("PDX", "ORD", {"AT": 3, "CV": 2}),
    ("PDX", "MSP", {"VL": 3}), ("PDX", "ATL", {"VL": 2, "CV": 1}), ("PDX", "EWR", {"CV": 2, "VL": 1}),
    ("PDX", "BOS", {"CV": 1}), ("PDX", "DCA", {"CV": 1}), ("PDX", "HNL", {"CV": 2}),
    ("SEA", "GEG", {"BM": 4, "CV": 2}), ("SEA", "BOI", {"BM": 3}), ("SEA", "EUG", {"BM": 2}), ("SEA", "MFR", {"BM": 1}),
    ("SEA", "SFO", {"CV": 5, "AT": 2}), ("SEA", "SJC", {"CV": 3}), ("SEA", "OAK", {"TS": 2}), ("SEA", "SMF", {"CV": 3}),
    ("SEA", "LAX", {"CV": 6, "TS": 2}), ("SEA", "SAN", {"CV": 3}), ("SEA", "LAS", {"TS": 3, "CV": 2}),
    ("SEA", "PHX", {"CV": 3, "TS": 1}), ("SEA", "SLC", {"VL": 4}), ("SEA", "DEN", {"CV": 3, "AT": 3, "TS": 1}),
    ("SEA", "DFW", {"AT": 3}), ("SEA", "AUS", {"CV": 1}), ("SEA", "ORD", {"AT": 3, "CV": 3}), ("SEA", "MSP", {"VL": 3}),
    ("SEA", "ATL", {"VL": 2, "CV": 1}), ("SEA", "EWR", {"CV": 3, "VL": 1}), ("SEA", "BOS", {"CV": 2}),
    ("SEA", "DCA", {"CV": 1}), ("SEA", "HNL", {"CV": 2}),
    ("BOI", "SLC", {"VL": 3}), ("BOI", "DEN", {"AT": 2}), ("BOI", "PHX", {"TS": 1}), ("BOI", "LAS", {"TS": 1}),
    ("DEN", "ORD", {"AT": 5}), ("DEN", "DFW", {"AT": 4}), ("DEN", "AUS", {"AT": 2}), ("DEN", "LAX", {"AT": 4}),
    ("DEN", "SFO", {"AT": 4}), ("DEN", "PHX", {"AT": 3, "TS": 1}), ("DEN", "SLC", {"VL": 2, "AT": 2}),
    ("DEN", "EWR", {"AT": 2}), ("DEN", "BOS", {"AT": 2}), ("DEN", "DCA", {"AT": 2}), ("DEN", "ATL", {"VL": 2}),
    ("DEN", "MSP", {"VL": 2}), ("ORD", "DFW", {"AT": 4}), ("ORD", "EWR", {"AT": 4}), ("ORD", "BOS", {"AT": 3}),
    ("ORD", "DCA", {"AT": 3}), ("ORD", "ATL", {"VL": 2}), ("ORD", "MSP", {"VL": 3}), ("DFW", "AUS", {"AT": 4}),
    ("DFW", "ATL", {"AT": 2, "VL": 2}), ("SLC", "PHX", {"VL": 3}), ("SLC", "LAX", {"VL": 3}), ("SLC", "SFO", {"VL": 2}),
    ("SLC", "MSP", {"VL": 3}), ("SLC", "ATL", {"VL": 3}), ("MSP", "ATL", {"VL": 3}), ("MSP", "BOS", {"VL": 2}),
    ("ATL", "EWR", {"VL": 4}), ("ATL", "BOS", {"VL": 3}), ("ATL", "DCA", {"VL": 4}), ("LAX", "SFO", {"CV": 4, "TS": 3}),
    ("LAX", "HNL", {"CV": 2}), ("SFO", "HNL", {"CV": 1}),
]
AIRLINE_FACTOR = {"CV": 1.0, "AT": 1.04, "VL": 1.02, "TS": 0.8, "BM": 1.1}

# The Denver design summit flights (pinned: exact times and prices, archived scenario pro_single_6 and its kind).
PINNED_SCHEDULES = [
    # flight, origin, dest, dep, block
    ("CV 211", "PDX", "DEN", "06:10", 142), ("CV 215", "PDX", "DEN", "07:25", 142), ("CV 233", "PDX", "DEN", "16:50", 142),
    ("VL 1051", "PDX", "DEN", "13:20", 144), ("VL 1043", "PDX", "SLC", "07:05", 100), ("VL 1588", "SLC", "DEN", "11:05", 95),
    ("CV 214", "DEN", "PDX", "08:00", 165), ("CV 220", "DEN", "PDX", "17:45", 165), ("VL 1062", "DEN", "PDX", "12:15", 167),
    ("VL 1088", "DEN", "BOI", "18:30", 105), ("VL 1290", "BOI", "PDX", "21:55", 70),
]
PINNED_FARES = [
    # date, flight (a connection joins its flights with +), fare, total (None: not sold that day)
    ("2026-12-08", "CV 211", "BAS", 21400), ("2026-12-08", "CV 211", "STD", None),
    ("2026-12-08", "VL 1043+VL 1588", "STD", 19800), ("2026-12-08", "CV 215", "STD", 23600),
    ("2026-12-08", "VL 1051", "STD", 24400), ("2026-12-08", "CV 233", "STD", 22900),
    ("2026-12-10", "CV 214", "STD", 20800), ("2026-12-10", "VL 1062", "STD", 23300), ("2026-12-10", "CV 220", "STD", 25100),
    ("2026-12-10", "VL 1088+VL 1290", "STD", 21900),
]

CITIES = [
    # name, state, airport, lat, lon, hotel tax, high cost
    ("Portland", "OR", "PDX", 45.5152, -122.6784, 0.155, 0), ("Seattle", "WA", "SEA", 47.6062, -122.3321, 0.157, 1),
    ("Spokane", "WA", "GEG", 47.6588, -117.4260, 0.122, 0), ("Boise", "ID", "BOI", 43.6150, -116.2023, 0.11, 0),
    ("Eugene", "OR", "EUG", 44.0521, -123.0868, 0.105, 0), ("Bend", "OR", "RDM", 44.0582, -121.3153, 0.104, 0),
    ("Medford", "OR", "MFR", 42.3265, -122.8756, 0.09, 0), ("San Francisco", "CA", "SFO", 37.7749, -122.4194, 0.16, 1),
    ("San Jose", "CA", "SJC", 37.3382, -121.8863, 0.14, 0), ("Sacramento", "CA", "SMF", 38.5816, -121.4944, 0.13, 0),
    ("Los Angeles", "CA", "LAX", 34.0522, -118.2437, 0.155, 0), ("San Diego", "CA", "SAN", 32.7157, -117.1611, 0.125, 0),
    ("Las Vegas", "NV", "LAS", 36.1699, -115.1398, 0.134, 0), ("Phoenix", "AZ", "PHX", 33.4484, -112.0740, 0.1257, 0),
    ("Salt Lake City", "UT", "SLC", 40.7608, -111.8910, 0.1257, 0), ("Denver", "CO", "DEN", 39.7392, -104.9903, 0.1575, 0),
    ("Dallas", "TX", "DFW", 32.7767, -96.7970, 0.15, 0), ("Austin", "TX", "AUS", 30.2672, -97.7431, 0.17, 0),
    ("Chicago", "IL", "ORD", 41.8781, -87.6298, 0.174, 0), ("Minneapolis", "MN", "MSP", 44.9778, -93.2650, 0.1338, 0),
    ("Atlanta", "GA", "ATL", 33.7490, -84.3880, 0.169, 0), ("New York", "NY", "EWR", 40.7128, -74.0060, 0.1475, 1),
    ("Boston", "MA", "BOS", 42.3601, -71.0589, 0.1495, 1), ("Washington", "DC", "DCA", 38.9072, -77.0369, 0.1495, 1),
    ("Honolulu", "HI", "HNL", 21.3069, -157.8583, 0.1796, 0),
]

# Landmarks: an invented venue or office per city (offset in miles east, north from the city centre), plus downtown.
LANDMARKS = [
    ("Denver", "Summit Hall", "1400 Quarry Lane, Denver, CO 80202", -0.35, 0.4, "Event venue",
     "Rocky Mountain Workplace Design Summit, Dec 9 to 10, 2026"),
    ("Seattle", "Fernlow Seattle Studio", "811 Alder Crest Way, Floor 6, Seattle, WA 98121", -0.5, 0.6, "Office", ""),
    ("Boise", "Fernlow Boise Studio", "305 W Millrace St, Suite 210, Boise, ID 83702", 0.1, 0.05, "Office", ""),
    ("Portland", "Fernlow Portland Studio", "1418 NW Kestrel Ave, Suite 300, Portland, OR 97209", -0.3, 0.7, "Office", ""),
    ("San Francisco", "Harborline Conference Center", "900 Tidewater Blvd, San Francisco, CA 94107", 0.9, -0.6, "Event venue", ""),
    ("Chicago", "Merrow Point Expo Center", "2300 S Lakeview Pkwy, Chicago, IL 60616", 0.6, -1.8, "Event venue",
     "Workplace Interiors Expo, Jan 26 to 28, 2027"),
    ("Las Vegas", "Desert Bloom Convention Hall", "3150 Paradise Bend Rd, Las Vegas, NV 89109", 0.4, -2.2, "Event venue", ""),
    ("Los Angeles", "Ninebark Software", "1200 Arroyo Gate Ave, Los Angeles, CA 90015", -0.4, -0.5, "Client site", ""),
    ("Austin", "Quenby Robotics Austin lab", "5100 Pecan Mill Rd, Austin, TX 78702", 1.1, 0.3, "Client site", ""),
    ("New York", "Ostara Legal Partners New York", "88 Halberd St, New York, NY 10004", 0.0, -0.9, "Client site", ""),
    ("Boston", "Kettleby Academy Boston campus", "40 Granite Wharf Rd, Boston, MA 02210", 0.6, -0.4, "Client site", ""),
    ("Phoenix", "Pinegate Labs Phoenix", "2200 E Saguaro Row, Phoenix, AZ 85034", 1.2, -0.2, "Client site", ""),
]

BRANDS = [
    # brand, name pattern, stars, base dollars, amenities, rooms offered
    ("Brickline Hotels", "The Brickline Hotel {city}", 4, 205, "Free Wi-Fi, Fitness center, Restaurant, Bar, Meeting rooms", "KING,QQ,KADV,STE"),
    ("Halden Suites", "Halden Suites {city} {area}", 3.5, 179, "Free Wi-Fi, Free breakfast, Fitness center, Kitchenette, Laundry", "KING,QQ,KADV,STE"),
    ("Quarry House", "Quarry House Hotel {city}", 4.5, 265, "Free Wi-Fi, Fitness center, Spa, Restaurant, Bar, Room service, Valet parking", "KING,QQ,KADV,CLUB,STE"),
    ("Northlight Lodge", "Northlight Lodge {city} {area}", 3, 139, "Free Wi-Fi, Free breakfast, Free parking, Pool", "KING,QQ,KADV"),
    ("Tidewell Inn", "Tidewell Inn {city} {area}", 3, 149, "Free Wi-Fi, Free breakfast, Airport shuttle, Free parking", "KING,QQ,KADV"),
    ("Kestwell Court", "Kestwell Court Hotel {city}", 4, 229, "Free Wi-Fi, Fitness center, Restaurant, Bar, Business center", "KING,QQ,KADV,CLUB,STE"),
    ("Ashcombe Suites", "Ashcombe Suites {city} {area}", 4, 245, "Free Wi-Fi, Fitness center, Free breakfast, Rooftop bar, Meeting rooms", "KING,QQ,KADV,STE"),
    ("Larkfield Inn", "Larkfield Inn & Suites {city} {area}", 2.5, 119, "Free Wi-Fi, Free breakfast, Free parking", "KING,QQ"),
]
AREAS = ["Downtown", "Midtown", "Convention Center", "Airport", "Riverside", "Old Town", "Uptown", "Tech Center"]
CITY_FACTOR = {"San Francisco": 1.35, "New York": 1.45, "Boston": 1.3, "Washington": 1.25, "Seattle": 1.22, "Honolulu": 1.3,
               "Los Angeles": 1.12, "San Diego": 1.08, "Chicago": 1.1, "Denver": 1.0, "Austin": 1.05, "Portland": 1.0,
               "Las Vegas": 0.85, "Phoenix": 0.88, "Spokane": 0.78, "Boise": 0.82, "Eugene": 0.8, "Bend": 0.95, "Medford": 0.76,
               "Sacramento": 0.9, "San Jose": 1.08, "Salt Lake City": 0.88, "Dallas": 0.9, "Minneapolis": 0.92, "Atlanta": 0.95}
AREA_CODE = {"Portland": "503", "Seattle": "206", "Spokane": "509", "Boise": "208", "Eugene": "541", "Bend": "541", "Medford": "541",
             "San Francisco": "415", "San Jose": "408", "Sacramento": "916", "Los Angeles": "213", "San Diego": "619", "Las Vegas": "702",
             "Phoenix": "602", "Salt Lake City": "801", "Denver": "303", "Dallas": "214", "Austin": "512", "Chicago": "312",
             "Minneapolis": "612", "Atlanta": "404", "New York": "212", "Boston": "617", "Washington": "202", "Honolulu": "808"}
STREETS = ["Calder", "Gable", "Larch", "Millrace", "Nettle", "Orchard", "Quillon", "Rook", "Sorrel", "Thistle", "Vellum",
           "Wexley", "Yarrow", "Cobble", "Fernhill", "Halberd", "Lantry", "Pelham", "Tannery", "Willet"]

PURPOSES = ["Client meeting", "Site visit", "Conference", "Studio visit", "Training", "Internal meeting", "Other"]


def iso(d):
    return d.isoformat()


def offset_ll(lat, lon, east_mi, north_mi):
    import math
    return round(lat + north_mi / 69.0, 5), round(lon + east_mi / (69.0 * math.cos(math.radians(lat))), 5)


def build_schedules(rng, airports):
    ap = {a["code"]: a for a in airports}
    reserved = {f for f, *_ in PINNED_SCHEDULES}
    counters = {"CV": 300, "AT": 400, "VL": 1100, "TS": 100, "BM": 2200}
    rows = []

    def number(al):
        while True:
            counters[al] += rng.choice([1, 2, 2, 3, 4])
            f = "%s %d" % (al, counters[al])
            if f not in reserved:
                return f

    def aircraft(al, miles):
        if al == "BM":
            return "Dash 8-400" if miles < 330 else "Embraer 175"
        if al == "TS":
            return "Airbus A320neo" if miles < 900 else "Airbus A321neo"
        if miles > 2300:
            return {"CV": "Boeing 737 MAX 9", "AT": "Boeing 757-200", "VL": "Airbus A321neo"}[al]
        if miles < 450:
            return {"CV": "Embraer 175", "AT": "Airbus A319", "VL": "Airbus A220-100"}[al]
        return {"CV": "Boeing 737-800", "AT": "Airbus A320", "VL": "Boeing 737-900"}[al]

    for a, b, carriers in ROUTES:
        for o, d in ((a, b), (b, a)):
            miles = fares.miles_between(ap[o], ap[d])
            east = ap[d]["lon"] > ap[o]["lon"]
            block = fares.block_minutes(miles, east)
            for al, n in carriers.items():
                if (o, d, al) in (("PDX", "DEN", "CV"), ("DEN", "PDX", "CV"), ("PDX", "DEN", "VL"), ("DEN", "PDX", "VL")):
                    continue
                first, last = 6 * 60, 20 * 60 + 30
                for i in range(n):
                    t = first + (last - first) * (i + 0.5) / n + rng.randint(-25, 25)
                    t = int(round(t / 5.0) * 5)
                    if n >= 2 and miles > 2000 and east and i == n - 1 and al in ("CV", "VL"):
                        t = 22 * 60 + 30 + rng.choice([0, 15, 30, 45])        # the red-eye east
                    days = "1234567" if i < 2 else "123457"
                    if al == "TS" and n == 1:
                        days = "12457"
                    base = int(round((52 + 0.118 * miles) * AIRLINE_FACTOR[al])) * 100
                    rows.append(dict(flight=number(al), airline=al, origin=o, dest=d, dep="%02d:%02d" % divmod(t, 60), block_min=block,
                                     days=days, aircraft=aircraft(al, miles), miles=int(round(miles)), base_cents=base,
                                     valid_from=None, valid_to=None))
    for f, o, d, dep, block in PINNED_SCHEDULES:
        al = f.split()[0]
        miles = fares.miles_between(ap[o], ap[d])
        base = int(round((52 + 0.118 * miles) * AIRLINE_FACTOR[al])) * 100
        rows.append(dict(flight=f, airline=al, origin=o, dest=d, dep=dep, block_min=block, days="1234567",
                         aircraft="Boeing 737-800" if al == "CV" else ("Airbus A220-100" if miles < 700 else "Boeing 737-900"),
                         miles=int(round(miles)), base_cents=base, valid_from=None, valid_to=None))
    rows.sort(key=lambda r: (r["airline"], int(r["flight"].split()[1])))
    return rows


DENVER_ABOUT = {
    "DEN-BRICKLINE": "A 4-star hotel in a restored 1890s warehouse in downtown Denver, a short walk from Summit Hall. "
                     "Rooms have a large desk and blackout curtains; the lobby bar serves breakfast from 6:30 AM.",
    "DEN-ASHCOMBE": "A 4-star all-suite hotel across the square from Summit Hall, with a rooftop bar and a free hot breakfast. "
                    "Popular with conference speakers.",
    "DEN-MESARIDGE": "A 2.5-star inn near the Colfax light rail line, about 20 minutes from downtown by train. "
                     "Free parking and a simple breakfast.",
}


def build_hotels(rng):
    hotels = []
    cities = {c[0]: c for c in CITIES}
    lm_by_city = {}
    for (city, name, addr, de, dn, kind, note) in LANDMARKS:
        lm_by_city.setdefault(city, []).append(name)
    for city, st, apc, lat, lon, tax, hc in CITIES:
        big = city in ("San Francisco", "New York", "Boston", "Washington", "Seattle", "Chicago", "Denver", "Los Angeles", "Portland", "Austin")
        n = 8 if big else (6 if city in ("Phoenix", "Las Vegas", "Atlanta", "Dallas", "San Diego", "Salt Lake City", "Minneapolis", "Boise", "Honolulu", "San Jose", "Sacramento") else 4)
        brands = BRANDS[:]
        rng.shuffle(brands)
        for i in range(n):
            br, pat, stars, base, amen, rooms = brands[i % len(brands)]
            area = AREAS[(i + len(city)) % len(AREAS)]
            if "Airport" in area:
                hl, hlon = offset_ll(*[x for x in next((a[4], a[5]) for a in AIRPORTS if a[0] == apc)], rng.uniform(-0.8, 0.8), rng.uniform(-0.8, 0.8))
            else:
                hl, hlon = offset_ll(lat, lon, rng.uniform(-2.6, 2.6), rng.uniform(-2.2, 2.2))
            name = pat.format(city=city, area=area).replace("  ", " ").strip()
            code = "%s-%s" % (apc, br.split()[0].upper())
            if any(h["code"] == code for h in hotels):
                code += "-%s" % area.split()[0].upper()
            rate = int(round(base * CITY_FACTOR.get(city, 1.0)))
            hotels.append(dict(code=code, name=name, brand=br, city=city, address="%d %s %s, %s, %s" % (
                rng.randint(100, 2400), rng.choice(STREETS), rng.choice(["St", "Ave", "Blvd", "Way"]), city, st),
                lat=hl, lon=hlon, stars=stars, rating=round(min(4.9, 3.4 + stars * 0.25 + rng.uniform(-0.3, 0.35)), 1),
                reviews=rng.randint(180, 2400), base_cents=rate * 100, amenities=amen,
                description="%s in %s%s. %s" % ("A %g-star hotel" % stars, city, (", " + area.lower() + " area") if area else "",
                                                 rng.choice(["Rooms have a desk, a coffee maker and blackout curtains.",
                                                             "Popular with business travellers for its quiet rooms and fast Wi-Fi.",
                                                             "Walk to restaurants and the light rail.",
                                                             "Recently renovated rooms with large work desks."])),
                phone="(%s) 555-01%02d" % (AREA_CODE[city], rng.randint(0, 99)),
                checkin="3:00 PM", checkout="11:00 AM", cancel_hours=24 if stars < 4.5 else 48, tag=None, rooms=rooms))
    # Denver: the three hotels near Summit Hall (pinned prices on Dec 8 and 9, 2026)
    den = cities["Denver"]
    venue = offset_ll(den[3], den[4], -0.35, 0.4)
    hotels = [h for h in hotels if not (h["city"] == "Denver" and h["brand"] in ("Brickline Hotels", "Ashcombe Suites", "Larkfield Inn"))]
    for code, name, brand, de, dn, stars, base, rooms, tag, amen in [
        ("DEN-BRICKLINE", "The Brickline Hotel", "Brickline Hotels", 0.18, 0.24, 4, 219, "KING,QQ,KADV,STE",
         "Recommended by the Rocky Mountain Workplace Design Summit", "Free Wi-Fi, Fitness center, Restaurant, Bar, Meeting rooms"),
        ("DEN-ASHCOMBE", "Ashcombe Suites Denver", "Ashcombe Suites", -0.12, 0.16, 4, 289, "KING,QQ,KADV,STE", None,
         "Free Wi-Fi, Fitness center, Free breakfast, Rooftop bar, Meeting rooms"),
        ("DEN-MESARIDGE", "Mesa Ridge Inn Denver", "Mesa Ridge Inn", 1.9, -2.05, 2.5, 149, "KING,QQ", None,
         "Free Wi-Fi, Free breakfast, Free parking"),
    ]:
        hl, hlon = offset_ll(venue[0], venue[1], de, dn)
        hotels.append(dict(code=code, name=name, brand=brand, city="Denver", address="%d %s St, Denver, CO" % (rng.randint(1200, 1900), rng.choice(STREETS)),
                           lat=hl, lon=hlon, stars=stars, rating=4.4 if stars >= 4 else 3.9, reviews=rng.randint(400, 1800),
                           base_cents=base * 100, amenities=amen, description=DENVER_ABOUT[code],
                           phone="(303) 555-01%02d" % rng.randint(0, 99), checkin="3:00 PM", checkout="11:00 AM", cancel_hours=24,
                           tag=tag, rooms=rooms))
    hotels.sort(key=lambda h: (h["city"], h["name"]))
    return hotels


def gender_for(p, rng):
    pr = p.get("pronouns") or ""
    if pr.startswith("she"):
        return "Female"
    if pr.startswith("he"):
        return "Male"
    if pr.startswith("they"):
        return "Unspecified (X)"
    if p["first"] in company.FEMININE:
        return "Female"
    if p["first"] in company.MASCULINE:
        return "Male"
    return rng.choice(["Female", "Male"])


def build():
    rng = random.Random(company.RNG_SEED + 2)
    intr = json.load(open(INTRANET_SEED, encoding="utf-8"))["tables"]
    T = {}
    T["settings"] = [{"k": "policy", "v": json.dumps(POLICY, sort_keys=True)},
                     {"k": "company", "v": "Fernlow Workspace Co."}, {"k": "site_name", "v": "Halcyra"}]
    T["airports"] = [dict(code=a[0], name=a[1], city=a[2], state=a[3], country="US", lat=a[4], lon=a[5], tz=a[6]) for a in AIRPORTS]
    T["airlines"] = [dict(code=a[0], name=a[1], short=a[2], color=a[3], hubs=a[4], partner=a[5], fares=a[6], low_cost=a[7], about=a[8])
                     for a in AIRLINES]
    T["fare_families"] = [dict(code=f[0], name=f[1], cabin=f[2], sort=f[3], changes=f[4], cancellation=f[5], bags=f[6], seats=f[7],
                               boarding=f[8], miles=f[9]) for f in FARE_FAMILIES]
    T["schedules"] = build_schedules(rng, T["airports"])
    T["fare_overrides"] = [dict(date=d, flight=f, fare=fa, total_cents=t, seats=None) for d, f, fa, t in PINNED_FARES]
    T["cities"] = [dict(name=c[0], state=c[1], airport=c[2], lat=c[3], lon=c[4], tax_rate=c[5], high_cost=c[6]) for c in CITIES]
    cities = {c[0]: c for c in CITIES}
    lms = []
    for city in [c[0] for c in CITIES]:
        c = cities[city]
        lms.append(dict(id=len(lms) + 1, city=city, name="Downtown %s" % city, address="City centre", lat=c[3], lon=c[4], kind="Area", note=None))
        ap = next(a for a in AIRPORTS if a[0] == c[2])
        lms.append(dict(id=len(lms) + 1, city=city, name=ap[1], address="Airport", lat=ap[4], lon=ap[5], kind="Airport", note=None))
    for city, name, addr, de, dn, kind, note in LANDMARKS:
        c = cities[city]
        la, lo = offset_ll(c[3], c[4], de, dn)
        lms.append(dict(id=len(lms) + 1, city=city, name=name, address=addr, lat=la, lon=lo, kind=kind, note=note or None))
    T["landmarks"] = lms
    T["hotels"] = build_hotels(rng)
    T["room_types"] = [dict(code=r[0], name=r[1], beds=r[2], sleeps=r[3], mult=r[4], refundable=r[5], sort=i) for i, r in enumerate(fares.ROOM_TYPES)]
    T["hotel_rate_overrides"] = [dict(hotel=h, date=d, rate_cents=r) for h, r in (("DEN-BRICKLINE", 21900), ("DEN-ASHCOMBE", 28900),
                                                                                ("DEN-MESARIDGE", 14900))
                                 for d in ("2026-12-08", "2026-12-09")]
    T["projects"] = [dict(code=p["code"], name=p["name"], status=p["status"]) for p in intr["projects"]]

    # travellers: every Fernlow person, with the intranet's ids, titles and managers
    depts = {d["code"]: d for d in intr["departments"]}
    home = {"PDX": "PDX", "SEA": "SEA", "BOI": "BOI", "WKS": "PDX"}
    has_reports = {p["manager_id"] for p in intr["people"] if p["manager_id"]}
    trav = []
    middles = ["A.", "J.", "M.", "R.", "L.", "E.", "K.", None, None, None, None, None]
    for p in intr["people"]:
        loyalty = {}
        if p["dept"] in ("SAL", "DES", "PRJ", "EXEC", "MKT") or rng.random() < 0.2:
            for al in rng.sample(["CV", "AT", "VL", "TS"], rng.choice([1, 1, 2])):
                loyalty[al] = "%s%07d" % (al, rng.randint(1000000, 9999999))
        trav.append(dict(id=p["id"], handle=p["handle"], first=p["first"], middle=rng.choice(middles), last=p["last"], email=p["email"],
                         title=p["title"], department=depts[p["dept"]]["name"], cost_center=depts[p["dept"]]["cost_center"],
                         office=p["office"], home_airport=home[p["office"]], manager_id=p["manager_id"],
                         is_approver=1 if p["id"] in has_reports else 0, mobile=p["mobile"],
                         dob="%d-%02d-%02d" % (rng.randint(1964, 2003), int(p["birthday"][:2]), int(p["birthday"][3:])),
                         gender=gender_for(p, rng), ktn=("%09d" % rng.randint(100000000, 999999999)) if rng.random() < 0.45 else None,
                         passport_country="United States" if rng.random() < 0.55 else None,
                         passport_expires=iso(D(2027, 1, 1) + dt.timedelta(days=rng.randint(30, 3000))) if rng.random() < 0.55 else None,
                         seat_pref=rng.choice(["Aisle", "Window", "No preference", "Aisle"]),
                         meal_pref=rng.choice(["Standard", "Standard", "Standard", "Vegetarian", "Gluten-free", "Vegan"]),
                         loyalty=json.dumps(loyalty, sort_keys=True), status="active"))
    for t in trav:
        if t["passport_country"] is None:
            t["passport_expires"] = None
    T["travellers"] = trav
    T["accounts"] = [dict(email=company.TRAVEL_AUTOLOGIN, traveller_id=None, display_name="Fernlow Office", password="fernlow2026",
                          role="arranger")] + \
        [dict(email=t["email"], traveller_id=t["id"], display_name="%s %s" % (t["first"], t["last"]), password="fernlow2026",
              role="approver" if t["is_approver"] else "traveller") for t in trav]

    T["trips"], T["flight_bookings"], T["flight_segments"], T["hotel_bookings"], T["approvals"] = build_trips(rng, T, trav)
    T["alerts"] = [
        dict(id=1, title="Seattle-Tacoma: checkpoint construction", body="The north security checkpoint at SEA is closed through November 30. Allow 30 extra minutes.",
             starts="2026-10-01", ends="2026-11-30", kind="Airport"),
        dict(id=2, title="Thanksgiving week fares", body="Fares for November 24 to 30 are filling up. Book holiday-week client travel now.",
             starts="2026-10-12", ends="2026-11-20", kind="Fares"),
        dict(id=3, title="New: hotels show their distance from your meeting", body="Choose a landmark when you search hotels to sort them by distance.",
             starts="2026-09-15", ends="2026-12-31", kind="Halcyra"),
    ]
    meta = {"clock_anchor": company.ANCHOR, "autologin": company.TRAVEL_AUTOLOGIN, "brand": "Halcyra",
            "customer": "Fernlow Workspace Co.", "password_hint": "every seeded account uses fernlow2026",
            "generated_by": "src/sites/travel/build_seed.py", "rng_seed": company.RNG_SEED + 2,
            "search_window_days": 330}
    return {"site": "travel", "version": 1, "meta": meta, "tables": T}


PNR_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def build_trips(rng, T, trav):
    pol = POLICY
    net = fares.Network(T["airports"], T["airlines"], T["schedules"], T["fare_overrides"], pol, TODAY)
    city_of = {a["code"]: a["city"] for a in T["airports"]}
    hotels_by_city = {}
    for h in T["hotels"]:
        hotels_by_city.setdefault(h["city"], []).append(h)
    cities = {c["name"]: c for c in T["cities"]}
    rooms = {r["code"]: r for r in T["room_types"]}
    overrides = {(o["hotel"], o["date"]): o["rate_cents"] for o in T["hotel_rate_overrides"]}
    by_id = {t["id"]: t for t in trav}
    weights = {"Sales": 5, "Design": 3, "Project Delivery": 4, "Leadership": 4, "Marketing": 2, "Installation": 1, "Operations": 1,
               "Finance": 1, "People & Culture": 1, "IT & Systems": 1, "Workshop & Logistics": 0}
    pool = [t for t in trav for _ in range(weights.get(t["department"], 1))]
    dests = {"PDX": ["SEA", "SEA", "BOI", "SFO", "LAX", "DEN", "PHX", "SLC", "ORD", "AUS", "SAN", "LAS", "EWR", "BOS", "SMF", "GEG", "DFW", "ATL"],
             "SEA": ["PDX", "BOI", "SFO", "LAX", "DEN", "ORD", "SJC", "EWR", "PHX", "AUS"],
             "BOI": ["PDX", "SEA", "SLC", "DEN", "PHX"]}
    trips, fbs, segs, hbs, apps = [], [], [], [], []
    tseq, aseq, fid, sid, hid = 41020, 20410, 0, 0, 0
    used_pnr = set()

    def pnr():
        while True:
            s = "".join(rng.choice(PNR_CHARS) for _ in range(6))
            if s not in used_pnr:
                used_pnr.add(s)
                return s

    def stamp(d, h=None, m=None):
        return dt.datetime(d.year, d.month, d.day, h if h is not None else rng.randint(8, 17), m if m is not None else rng.randint(0, 59)).isoformat(timespec="seconds")

    by_handle = {t["handle"]: t for t in trav}
    # fixed background trips first (named in the archived travel scenarios), then a year of ordinary ones
    plan = [(by_handle["jonah.pike"], "SEA", D(2026, 12, 2), 1, "approved", "Site visit", D(2026, 10, 6)),
            (by_handle["rosa.quint"], "SMF", D(2026, 11, 17), 0, "booked", "Internal meeting", D(2026, 10, 14)),
            (by_handle["dana.okafor"], "SFO", D(2026, 9, 14), 2, "completed", "Conference", D(2026, 8, 20))]
    for i in range(300):
        t = pool[rng.randrange(len(pool))]
        start = D(2026, 1, 6) + dt.timedelta(days=rng.randint(0, 385))
        plan.append((t, rng.choice(dests[t["home_airport"]]), start, rng.choice([0, 1, 1, 2, 2, 2, 3, 3, 4]), None,
                     None, start - dt.timedelta(days=rng.randint(5, 40))))
    for t, dst, start, nights, fixed_status, fixed_purpose, booked_on in plan:
        o = t["home_airport"]
        end = start + dt.timedelta(days=nights)
        if booked_on > TODAY:           # a trip months away was booked weeks ago
            booked_on = TODAY - dt.timedelta(days=rng.randint(0, 24))
        net.today = booked_on
        out = [x for x in net.priced(o, dst, start) if x["fares"]]
        back = [x for x in net.priced(dst, o, end) if x["fares"]]
        if not out or not back:
            continue
        out.sort(key=lambda x: (x["stops"], abs(x["segments"][0]["dep"].hour - rng.choice([7, 8, 10, 13]))))
        back.sort(key=lambda x: (x["stops"], abs(x["segments"][0]["dep"].hour - rng.choice([15, 17, 18]))))
        if nights == 0:
            out = [x for x in out if x["segments"][0]["dep"].hour < 10] or out
            back = [x for x in back if x["segments"][0]["dep"].hour >= 15] or back
        purpose = fixed_purpose or rng.choice(PURPOSES[:6])
        city = city_of[dst]
        if fixed_status:
            status = fixed_status
        elif end < TODAY:
            status = "completed" if rng.random() > 0.06 else "cancelled"
        else:
            r = rng.random()
            status = "approved" if r < 0.62 else ("pending_approval" if r < 0.8 else ("booked" if r < 0.93 else ("declined" if r < 0.96 else "cancelled")))
        tseq += rng.randint(3, 29)
        ref = "TR-%d" % tseq
        creator = company.TRAVEL_AUTOLOGIN if rng.random() < 0.7 else t["email"]
        created = stamp(booked_on)
        proj = rng.choice([p["code"] for p in T["projects"] if p["status"] == "active"])
        trips.append(dict(ref=ref, traveller_id=t["id"], name="%s %s" % (city, purpose.lower()), purpose=purpose, destination=city,
                          start_date=iso(start), end_date=iso(end), status=status, created_by=creator, created_at=created,
                          updated_at=created, cost_center=t["cost_center"], project_code=proj, notes=None))
        snap = {"flights": [], "hotel": None}
        total = 0
        for direction, opts in (("outbound", out), ("return", back)):
            opt = opts[0]
            fam_choice = "FLX" if rng.random() < 0.12 else ("BAS" if rng.random() < 0.04 else "STD")
            fare = next((f for f in opt["fares"] if f["family"] == fam_choice), None) or next((f for f in opt["fares"] if f["family"] == "STD"), opt["fares"][0])
            fid += 1
            fstatus = {"completed": "flown", "cancelled": "cancelled", "approved": "ticketed", "declined": "cancelled"}.get(status, "held")
            al = opt["segments"][0]["airline"]
            loyalty = json.loads(t["loyalty"]).get(al)
            fbs.append(dict(id=fid, trip_ref=ref, pnr=pnr(), direction=direction, airline=al, fare=fare["family"], base_cents=fare["base"],
                            taxes_cents=fare["taxes"], total_cents=fare["total"], status=fstatus, booked_at=created, booked_by=creator,
                            in_policy=1 if fare["in_policy"] else 0, policy_notes=json.dumps(fare["reasons"]),
                            reason_code=None if fare["in_policy"] else "Client required this flight",
                            reason_text=None if fare["in_policy"] else "The client moved the meeting; this was the only seat left.",
                            loyalty=loyalty, seat_pref=t["seat_pref"], meal=t["meal_pref"],
                            ticket_no=("%s %d" % ({"CV": "618", "AT": "742", "VL": "835", "TS": "491", "BM": "618"}[al], rng.randint(2100000000, 2199999999)))
                            if fstatus in ("ticketed", "flown") else None,
                            cancelled_at=created if fstatus == "cancelled" else None))
            for k, sg in enumerate(opt["segments"], 1):
                sid += 1
                segs.append(dict(id=sid, booking_id=fid, seg_no=k, flight=sg["flight"], airline=sg["airline"], origin=sg["origin"],
                                 dest=sg["dest"], dep_local=sg["dep"].isoformat(timespec="minutes"), arr_local=sg["arr"].isoformat(timespec="minutes"),
                                 block_min=sg["block_min"], aircraft=sg["aircraft"], cabin=fares.FAMILY_NAME[fare["family"]],
                                 seat=("%d%s" % (rng.randint(6, 31), rng.choice("ACDF"))) if fstatus in ("ticketed", "flown") else None))
            if fstatus != "cancelled":
                total += fare["total"]
            snap["flights"].append({"flights": [s["flight"] for s in opt["segments"]], "date": iso(opt["segments"][0]["dep"].date()),
                                    "fare": fare["name"], "total_cents": fare["total"]})
        if nights > 0 and rng.random() < 0.9:
            hs = sorted(hotels_by_city[city], key=lambda h: h["base_cents"] + rng.randint(-4000, 4000))
            h = hs[min(len(hs) - 1, rng.choice([0, 1, 1, 2, 3]))]
            if h["code"] in ("DEN-BRICKLINE", "DEN-ASHCOMBE", "DEN-MESARIDGE") and start <= D(2026, 12, 10) and end >= D(2026, 12, 8):
                h = [x for x in hs if x["code"] not in ("DEN-BRICKLINE", "DEN-ASHCOMBE", "DEN-MESARIDGE")][0]
            room = rooms["KING"]
            pr = fares.stay_price(h, room, start, end, overrides, cities[city]["tax_rate"])
            cap = fares.hotel_cap(pol, cities[city])
            hid += 1
            hst = {"completed": "stayed", "cancelled": "cancelled", "declined": "cancelled"}.get(status, "reserved")
            hbs.append(dict(id=hid, trip_ref=ref, hotel=h["code"], room_type="KING", check_in=iso(start), check_out=iso(end), nights=nights,
                            rooms=1, guests=1, rate_cents=pr["avg"], subtotal_cents=pr["subtotal"], taxes_cents=pr["taxes"], total_cents=pr["total"],
                            confirmation="H%07d" % rng.randint(1000000, 9999999), status=hst, booked_at=created, booked_by=creator,
                            in_policy=1 if pr["avg"] <= cap else 0,
                            policy_notes=json.dumps([] if pr["avg"] <= cap else ["Over the $%d.%02d nightly cap" % divmod(cap, 100)]),
                            reason_code=None if pr["avg"] <= cap else "Conference or event hotel",
                            reason_text=None if pr["avg"] <= cap else "Event hotel, walking distance to the venue.",
                            special_requests=None, loyalty=None, cancelled_at=created if hst == "cancelled" else None))
            if hst != "cancelled":
                total += pr["total"]
            snap["hotel"] = {"hotel": h["name"], "check_in": iso(start), "check_out": iso(end), "rate_cents": pr["avg"], "total_cents": pr["total"]}
        snap["total_cents"] = total
        mgr = t["manager_id"] or t["id"]
        if status in ("completed", "approved", "pending_approval", "declined") or (status == "cancelled" and rng.random() < 0.5):
            aseq += rng.randint(2, 17)
            sub = dt.datetime.fromisoformat(created) + dt.timedelta(minutes=rng.randint(4, 90))
            decided = None
            ast = {"completed": "approved", "approved": "approved", "pending_approval": "pending", "declined": "declined",
                   "cancelled": "withdrawn"}[status]
            if ast in ("approved", "declined", "withdrawn"):
                decided = (sub + dt.timedelta(hours=rng.randint(1, 30))).isoformat(timespec="seconds")
                if decided > company.ANCHOR:
                    decided = company.ANCHOR
            apps.append(dict(ref="AP-%d" % aseq, trip_ref=ref, approver_id=mgr, requested_by=creator,
                             note=rng.choice([None, "Client meeting confirmed.", "Booked the cheapest nonstop.", "Conference registration attached to the expense claim."]),
                             status=ast, submitted_at=sub.isoformat(timespec="seconds"), decided_at=decided,
                             decision_note={"declined": "Can we do this one by video? The budget is tight this quarter.",
                                            "approved": rng.choice([None, "Approved, safe travels.", "OK"])}.get(ast),
                             snapshot=json.dumps(snap, sort_keys=True)))
    anchor = company.ANCHOR
    for tr in trips:
        if tr["created_at"] > anchor:
            tr["created_at"] = tr["updated_at"] = "2026-10-19T08:%02d:00" % (5 + len(tr["ref"]) % 40)
    created = {tr["ref"]: tr["created_at"] for tr in trips}
    for row in fbs + hbs:
        row["booked_at"] = created[row["trip_ref"]]
        if row.get("cancelled_at"):
            row["cancelled_at"] = created[row["trip_ref"]]
    for a in apps:
        if a["submitted_at"] <= created[a["trip_ref"]]:
            a["submitted_at"] = (dt.datetime.fromisoformat(created[a["trip_ref"]]) + dt.timedelta(minutes=6)).isoformat(timespec="seconds")
        if a["submitted_at"] > anchor:
            a["submitted_at"] = "2026-10-19T09:%02d:00" % (10 + len(a["ref"]) % 15)
        if a["decided_at"] and a["decided_at"] < a["submitted_at"]:
            a["decided_at"] = a["submitted_at"]
    renum = {}
    nums, n = [], 0
    for _ in trips:
        n += 3 + (n * 7) % 23                  # other Halcyra customers' trips take the numbers between
        nums.append(n)
    shift = 45924 - nums[-1]                   # the newest seeded trip is TR-45924, so the first new one is TR-45931
    for tr, k in zip(sorted(trips, key=lambda x: (x["created_at"], x["ref"])), nums):
        renum[tr["ref"]] = "TR-%d" % (k + shift)
    for tr in trips:
        tr["ref"] = renum[tr["ref"]]
    for row in fbs + hbs + apps:
        row["trip_ref"] = renum[row["trip_ref"]]
    n = 20410
    for a in sorted(apps, key=lambda x: (x["submitted_at"], x["trip_ref"])):
        n += 2 + (n * 5) % 15
        a["ref"] = "AP-%d" % n
    trips.sort(key=lambda x: x["ref"])
    apps.sort(key=lambda x: x["ref"])
    return trips, fbs, segs, hbs, apps


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)
    seed = build()
    text = json.dumps(seed, indent=None, separators=(",", ":"), ensure_ascii=False)
    text = text.replace('],"', '],\n"')
    if a.check:
        cur = open(a.out, encoding="utf-8").read() if os.path.exists(a.out) else ""
        print("current" if cur == text else "stale")
        return 0 if cur == text else 1
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(text)
    print("wrote %s (%d bytes): %s" % (a.out, len(text), {k: len(v) for k, v in seed["tables"].items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
