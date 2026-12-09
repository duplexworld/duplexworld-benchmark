# the shared fictional world of the local sites: Fernlow Workspace Co., its staff, clients and name pools
"""One invented world the sites share (README section 7).

Plain words: the user works at Fernlow Workspace Co., a small Portland firm that designs and fits out offices,
studios and clinics. Fernlow buys from Tarnwick Supply (the supplier site) and tracks its clients in Quoralis CRM (the
CRM site). Every name here is made up. None is a user simulator persona name (the harness's voice personas), and the
pools below leave those first names out on purpose.

Seed generators import this on the host; the servers never need it at run time.
"""

COMPANY = {
    "name": "Fernlow Workspace Co.",
    "short": "Fernlow",
    "domain": "fernlow.test",
    "phone": "(503) 555-0142",
    "line1": "1418 NW Kestrel Ave",
    "line2": "Suite 300",
    "city": "Portland",
    "state": "OR",
    "zip": "97209",
    "about": "Designs, furnishes and installs offices, studios and clinics for small organizations in the Portland area.",
}

# Fernlow's people: (first, last, title, team). Sites pick the ones they need; emails are first.last@fernlow.test.
STAFF = [
    ("Renata", "Hale", "Principal and Founder", "Leadership"),
    ("Tobias", "Wren", "Operations Manager", "Operations"),
    ("Imani", "Caldwell", "Office Manager", "Operations"),
    ("Jules", "Navarro", "Purchasing Coordinator", "Operations"),
    ("Ruth", "Ambrose", "Finance Lead", "Finance"),
    ("Casey", "Morrow", "Account Executive", "Sales"),
    ("Bianca", "Ortiz", "Senior Account Executive", "Sales"),
    ("Devin", "Achebe", "Account Executive", "Sales"),
    ("Sofia", "Lindqvist", "Sales Manager", "Sales"),
    ("Grant", "Whitaker", "Account Executive", "Sales"),
    ("Hugo", "Ferrante", "Lead Designer", "Design"),
    ("Noor", "Haddad", "Workplace Designer", "Design"),
    ("Elliot", "Sandoval", "Project Lead", "Projects"),
    ("Marcus", "Bell", "Install Crew Lead", "Projects"),
    ("Tessa", "Quill", "Project Coordinator", "Projects"),
]

# Fernlow's key clients: the CRM's best-known accounts and the job sites on the supplier's orders.
# (name, industry, city, state, street)
KEY_CLIENTS = [
    ("Northvale Dental Group", "Healthcare", "Beaverton", "OR", "4410 SW Alder Crest Rd"),
    ("Cask & Kettle Brewing", "Hospitality", "Portland", "OR", "915 SE Wexley St"),
    ("Larkspur Pediatrics", "Healthcare", "Lake Oswego", "OR", "220 Brindle Ave"),
    ("Ridgefold Architects", "Professional services", "Portland", "OR", "1200 NW Corbel St"),
    ("Bramblewood Credit Union", "Finance", "Vancouver", "WA", "8800 NE Tallow Way"),
    ("Quenby Robotics", "Technology", "Hillsboro", "OR", "3150 NE Orenco Loop"),
    ("Ostara Legal Partners", "Legal", "Portland", "OR", "700 SW Halberd Ave"),
    ("Pemberton Vale Insurance", "Finance", "Tigard", "OR", "11820 SW Garnet Rd"),
    ("Juniper Hollow Veterinary", "Healthcare", "Gresham", "OR", "455 NE Fallow Dr"),
    ("Saltmarsh Coffee Roasters", "Hospitality", "Portland", "OR", "2630 N Quarrel Ave"),
    ("Coldwater Logistics", "Logistics", "Troutdale", "OR", "1900 NW Sedge Ct"),
    ("Ferro & Finch Design", "Professional services", "Portland", "OR", "333 NE Lantry St"),
    ("Bluepine Physical Therapy", "Healthcare", "Milwaukie", "OR", "10512 SE Marrow Ln"),
    ("Kettleby Academy", "Education", "West Linn", "OR", "1980 Willet Park Rd"),
    ("Rosecrest Senior Living", "Healthcare", "Salem", "OR", "3301 Ambrel Ave NE"),
    ("Ironbark Fitness", "Fitness", "Portland", "OR", "4120 SE Dovetail Blvd"),
    ("Marrowstone Media", "Media", "Portland", "OR", "1515 SE Tannery Pl"),
    ("Westover Accounting", "Professional services", "Lake Oswego", "OR", "5 Centerpoint Mews"),
    ("Pinegate Labs", "Technology", "Beaverton", "OR", "14700 NW Quarry Rock Dr"),
    ("Cedar Lantern Montessori", "Education", "Portland", "OR", "6015 NE Hollin St"),
    ("Ashgrove Family Medicine", "Healthcare", "Tualatin", "OR", "8650 SW Crestline Ct"),
    ("Thistle & Thread Boutique", "Retail", "Portland", "OR", "2211 NW Pelham St"),
    ("Copperline Electric", "Construction", "Clackamas", "OR", "15020 SE Ostler Rd"),
    ("Ninebark Software", "Technology", "Portland", "OR", "1001 SW Vellum Ave"),
]

# Name pools. Left out on purpose: Matt, Matthew, Lisa, Mildred, Arjun, Wei, Mamadou, Priya, Leo, Maya and the
# surnames Delaney, Brenner, Kaplan, Roy, Lin, Diallo, Patil.
FIRST = ["Aaron", "Abigail", "Adele", "Adrian", "Aisha", "Alana", "Alicia", "Amara", "Andre", "Anika", "Ansel", "Ari",
         "Audrey", "Ava", "Beatrix", "Ben", "Bettina", "Blake", "Bram", "Brooke", "Caleb", "Camila", "Carmen", "Cecil",
         "Celeste", "Chandra", "Clara", "Colin", "Cora", "Dalia", "Damon", "Dana", "Daniela", "Darius", "Delphine",
         "Desmond", "Diego", "Dorian", "Edith", "Eamon", "Elena", "Eli", "Elise", "Emeka", "Esme", "Ethan", "Farah",
         "Felix", "Fiona", "Gabriel", "Gemma", "Gideon", "Greta", "Hana", "Harriet", "Hector", "Helena", "Ines",
         "Ingrid", "Isaac", "Ivy", "Jasper", "Jada", "Joaquin", "Johanna", "Jonah", "Josie", "Kai", "Kamala",
         "Keenan", "Kenji", "Kira", "Lachlan", "Lena", "Liam", "Lorena", "Lucia", "Luis", "Mabel", "Malcolm",
         "Marisol", "Marta", "Miles", "Mina", "Mira", "Nadia", "Nathan", "Nell", "Nico", "Nina", "Oliver", "Olga",
         "Omar", "Orla", "Owen", "Paloma", "Paolo", "Petra", "Quentin", "Rafael", "Ramona", "Reid", "Rhea",
         "Rohan", "Rosa", "Ruben", "Sabine", "Samir", "Selma", "Seth", "Silas", "Simone", "Soren", "Stella",
         "Tamsin", "Teodor", "Thea", "Theo", "Trevor", "Uma", "Valeria", "Victor", "Vivian", "Wade", "Willa",
         "Xavier", "Yara", "Yusuf", "Zara", "Zeke"]
LAST = ["Abernathy", "Acosta", "Adeyemi", "Aldana", "Ashworth", "Babcock", "Baptiste", "Barlow", "Beaumont", "Becerra",
        "Birch", "Blackwood", "Bolton", "Brandt", "Brightwater", "Calloway", "Carver", "Castellano", "Chandler",
        "Chen", "Clement", "Coates", "Cordero", "Crane", "Dahl", "Dalton", "Delgado", "Dunmore", "Eastman", "Ellery",
        "Esposito", "Falk", "Farrow", "Fenwick", "Fitzgerald", "Fonseca", "Galloway", "Garrity", "Gill", "Greer",
        "Guerra", "Halvorsen", "Hargrove", "Hayashi", "Holloway", "Ibarra", "Iverson", "Jaramillo", "Jensen",
        "Kamau", "Keller", "Kimura", "Kowalski", "Lambert", "Larkin", "Lindgren", "Lockhart", "Lucero", "Maddox",
        "Malone", "Marchetti", "Mendez", "Merritt", "Moreau", "Nakamura", "Nash", "Novak", "Nyberg", "Oduya",
        "Okafor", "Osei", "Pacheco", "Park", "Pell", "Pruitt", "Quintero", "Rasmussen", "Reyes", "Rinaldi", "Rourke",
        "Salazar", "Sato", "Schaefer", "Sinclair", "Soto", "Stavros", "Sterling", "Strand", "Tanaka", "Thorne",
        "Trevino", "Underwood", "Valdez", "Vance", "Varga", "Voss", "Wakefield", "Whitcombe", "Winslow", "Yamada",
        "Yilmaz", "Zamora", "Zeller"]
EXCLUDED_FIRST = {"Matt", "Matthew", "Lisa", "Mildred", "Arjun", "Wei", "Mamadou", "Priya", "Leo", "Maya"}
EXCLUDED_LAST = {"Delaney", "Brenner", "Kaplan", "Roy", "Lin", "Diallo", "Patil"}

# Pacific Northwest cities with their state and ZIP prefix; streets are invented.
CITIES = [("Portland", "OR", "972"), ("Beaverton", "OR", "970"), ("Hillsboro", "OR", "971"), ("Gresham", "OR", "970"),
          ("Lake Oswego", "OR", "970"), ("Tigard", "OR", "972"), ("Tualatin", "OR", "970"), ("Salem", "OR", "973"),
          ("Eugene", "OR", "974"), ("Bend", "OR", "977"), ("Vancouver", "WA", "986"), ("Camas", "WA", "986"),
          ("Milwaukie", "OR", "972"), ("Oregon City", "OR", "970"), ("Wilsonville", "OR", "970"),
          ("Newberg", "OR", "971"), ("Corvallis", "OR", "973"), ("Albany", "OR", "973"), ("Seattle", "WA", "981"),
          ("Tacoma", "WA", "984")]
STREET_WORDS = ["Alder", "Ambrel", "Birchmont", "Brindle", "Calder", "Cobble", "Copper", "Corbel", "Crestline",
                "Dovetail", "Elmsley", "Fallow", "Fernhill", "Garnet", "Gable", "Halberd", "Hollin", "Juniper",
                "Kestrel", "Lantry", "Larch", "Marrow", "Millrace", "Nettle", "Orchard", "Ostler", "Pelham",
                "Quarrel", "Quillon", "Rook", "Sedge", "Sorrel", "Tallow", "Tannery", "Thistle", "Vellum", "Wexley",
                "Willet", "Wren", "Yarrow"]
STREET_KINDS = ["St", "Ave", "Rd", "Blvd", "Way", "Ln", "Dr", "Ct", "Pl", "Pkwy"]
STREET_DIRS = ["", "", "NE ", "SE ", "NW ", "SW ", "N "]


def person(rng, used=None):
    """A first and last name not used before (when `used` is given)."""
    for _ in range(200):
        f, l = rng.choice(FIRST), rng.choice(LAST)
        if used is None or (f, l) not in used:
            if used is not None:
                used.add((f, l))
            return f, l
    return rng.choice(FIRST), rng.choice(LAST)


def street(rng):
    return "%d %s%s %s" % (rng.randint(100, 19999), rng.choice(STREET_DIRS), rng.choice(STREET_WORDS), rng.choice(STREET_KINDS))


def phone(rng):
    """A number in the fictional 555-01xx block."""
    return "(%s) 555-01%02d" % (rng.choice(["503", "971", "360", "541", "206"]), rng.randint(0, 99))


def zip_code(rng, prefix):
    return "%s%02d" % (prefix, rng.randint(1, 99))
