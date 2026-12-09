# Tarnwick Supply review, question and promotion text banks for the seed generator (host only)
"""What other buyers say about Tarnwick's products, written to fit each kind of product.

Plain words: real supplier sites show ratings, a few written reviews from other businesses and a questions and
answers section. This file holds the sentences those are built from, grouped by the kind of product (a chair review
talks about seat comfort and casters, a toner review about page yield), plus questions whose answers are read from the
product's own specification table, so an answer never disagrees with the specs shown on the same page. Every name,
company and quote here is invented. The seed generator (build_seed.py) is the only user; the server never imports it.
"""

KIND_OF_SHAPE = {
    "seating": ["chair", "stool", "stackchair", "sofa", "ottoman", "cushion"],
    "desks": ["desk", "standdesk", "deskframe", "desktop", "table", "bench", "screen"],
    "storage": ["cabinet", "cabinet2", "lateral", "pedestal", "locker", "shelf", "bookcase", "bin", "filebox"],
    "paper": ["carton", "ream", "roll", "notebook", "pad", "notes", "envelope", "labels"],
    "print": ["toner", "ink"],
    "writing": ["pen", "marker"],
    "desktools": ["stapler", "punch", "tray", "organizer", "smallbox", "device", "labeltape", "nameplate"],
    "tech": ["monitorarm", "monitorarm2", "dock", "hub", "adapter", "cable", "laptopstand", "riser", "keyboard", "mouse",
             "headset", "speaker", "ups"],
    "power": ["powerstrip", "cord", "reel", "grommet", "battery", "coincell", "raceway", "cabletray", "spine", "ties"],
    "lighting": ["bulb", "tube", "panel", "lamp", "floorlamp", "pendant", "wallpack", "exitsign"],
    "breakroom": ["coffee", "podbox", "teabox", "snackbox", "bottle", "can", "sticks", "cup", "lid"],
    "kitchen": ["mug", "tumbler", "flatware", "kettle", "microwave", "fridge", "brewer", "dispenser"],
    "cleaning": ["spray", "aerosol", "jug", "wipes", "mop", "bucket", "broom", "towelcase", "towelbox", "tissue", "linerbox",
                 "basket", "bin32", "stepcan", "wetsign", "mat"],
    "safety": ["firstaid", "extinguisher", "cabinetbox", "pouch", "alarm", "glovebox", "glove", "glasses", "mask", "earplugs",
               "earmuff", "vest", "hardhat", "doorsign"],
    "packaging": ["box", "bubble", "mailer", "tape", "tapegun", "film", "filmtool", "foam", "bag", "blanket", "knife"],
    "moving": ["handtruck", "dolly", "panelcart", "caster"],
    "tools": ["drill", "toolbattery", "bits", "screwdriver", "hexkeys", "level", "tapemeasure", "mallet", "screws", "caulk", "glue"],
}
KIND = {shape: kind for kind, shapes in KIND_OF_SHAPE.items() for shape in shapes}

# who writes reviews: (role, kind of organization)
ROLES = ["Office manager", "Facilities coordinator", "Purchasing lead", "Operations manager", "Practice manager",
         "Studio manager", "IT administrator", "Executive assistant", "Facilities director", "Office administrator",
         "Clinic manager", "Install lead", "Warehouse supervisor", "Front desk lead", "School business manager"]
ORGS = ["dental clinic", "architecture firm", "credit union branch", "charter school", "law office", "software startup",
        "physical therapy clinic", "coworking space", "nonprofit", "veterinary hospital", "accounting firm",
        "engineering consultancy", "senior living community", "brewery taproom", "design studio", "property management office",
        "medical practice", "logistics company", "fitness studio", "marketing agency"]
PLACES = ["Portland, OR", "Beaverton, OR", "Hillsboro, OR", "Salem, OR", "Eugene, OR", "Bend, OR", "Vancouver, WA",
          "Seattle, WA", "Tacoma, WA", "Spokane, WA", "Sacramento, CA", "Oakland, CA", "Boise, ID", "Tigard, OR",
          "Lake Oswego, OR", "Olympia, WA", "Corvallis, OR", "Medford, OR", "Redding, CA", "Kent, WA"]

TITLES = {
    5: ["Exactly what we needed", "Great value", "Reordering for sure", "Our new standard", "Solid and well made",
        "No complaints at all", "Five stars from the whole team", "Better than expected", "Works as described",
        "Easy choice"],
    4: ["Good, with one small catch", "Very good overall", "Does the job well", "Happy with it", "Would buy again",
        "Good quality for the price", "Mostly great", "Recommended"],
    3: ["It is fine", "Okay for the price", "Mixed feelings", "Average", "Does the basics", "Not bad, not great"],
    2: ["Disappointed", "Not for heavy use", "Expected more", "Would not reorder", "Quality has slipped"],
    1: ["Did not work for us", "Returned it", "Poor quality", "Avoid for busy offices"],
}

OPEN = {
    5: ["We are very happy with these.", "This has been a great purchase.", "Exactly as described and it arrived quickly.",
        "We have tried a few of these and this is the one we keep coming back to.", "Excellent quality for the price."],
    4: ["Good product overall.", "We like it and would order it again.", "Pretty happy with this one.",
        "Does what it says, with one small gripe."],
    3: ["It is an okay product.", "Fine, but nothing special.", "Some things we like, some we do not."],
    2: ["Not what we hoped for.", "We expected better quality.", "Two of us have had problems already."],
    1: ["Unfortunately this did not work out for us.", "We sent most of these back.", "Would not recommend for a busy office."],
}
CLOSE = {
    5: ["Will reorder.", "Highly recommend.", "Our team noticed the difference right away.", "No issues after months of use.", ""],
    4: ["Would still recommend it.", "Good value overall.", "We will probably reorder.", ""],
    3: ["Fine for the price.", "We may try another brand next time.", ""],
    2: ["We are looking at alternatives.", "Tarnwick support was helpful at least.", ""],
    1: ["Tarnwick credited us quickly, which we appreciated.", "Customer care sorted out the return without any fuss.", ""],
}
CONTEXT = ["We bought {n} for our new office.", "Ordered {n} for the front desk and the back office.",
           "We use these across {n} rooms.", "Bought {n} as part of a refresh.", "We needed {n} for a new hire wave.",
           "Ordered {n} when we moved suites.", "Picked up {n} on will call for a rush job.", "We keep {n} in stock at all times."]

PROS = {
    "seating": ["The lumbar support is easy to set and actually stays put.", "Seat cushion is still firm after a full year of daily use.",
                "Casters roll smoothly on carpet and do not mark our hard floors.", "Assembly took about ten minutes per chair.",
                "The mesh back keeps people cool in our warm upstairs office.", "Arms adjust far enough to tuck under our desks.",
                "Tall and short staff both find a comfortable setting.", "The fabric cleans up well with a damp cloth.",
                "It looks far more expensive than it is.", "Stacks neatly when we clear the room for events."],
    "desks": ["The top is very stable even at standing height.", "The motor is quiet enough for an open office.",
              "Height presets are a favorite with the team.", "Assembly was straightforward with two people.",
              "The laminate has held up to daily use without scratches.", "Cable tray keeps everything tidy underneath.",
              "Edges are well finished and the color matches the photos.", "No wobble at all, even when typing hard.",
              "The frame feels heavy duty and well engineered."],
    "storage": ["Drawers glide smoothly even when full.", "The lock and keys feel sturdy.", "Anti-tip works as it should.",
                "Shelves are easy to adjust without tools.", "Powder coat finish has not chipped.", "Holds far more than we expected.",
                "Fits neatly under our standard desks.", "Arrived well packed with no dents."],
    "paper": ["Feeds through our copiers without jams.", "Bright white and consistent ream to ream.", "Good weight and feel.",
              "Ink does not bleed through.", "Cartons stack well in the supply closet.", "Holds up well in our high-volume printer.",
              "Price is hard to beat on contract."],
    "print": ["Page yield is close to what is advertised.", "Prints crisp, even text right to the last page.",
              "No streaks or smudging.", "Installed in seconds and the printer recognised it straight away.",
              "Much cheaper than the printer brand cartridges.", "Colors match the originals closely."],
    "writing": ["Writes smoothly with no skipping.", "Ink dries fast, which our left-handed staff appreciate.",
                "Caps fit well and the pens do not dry out.", "Bright colors that wipe clean from our whiteboards.",
                "Comfortable grip for long note-taking sessions."],
    "desktools": ["Feels solid and well made.", "Has not jammed once.", "Sits nicely on the desk and keeps clutter down.",
                  "Does exactly what we need with no fuss.", "Easy to load and use.", "Looks smart on reception."],
    "tech": ["Setup took less than five minutes.", "Works with both our Windows and Mac laptops.", "Rock solid connection all day.",
             "Holds our monitors at exactly the right height.", "Gas spring tension is easy to adjust.",
             "Good build quality, no flex at all.", "Staff love the extra desk space.", "Plug and play with no drivers needed."],
    "power": ["Long enough cord to reach the floor box.", "Solid build and a firm grip on plugs.", "Mounts neatly under the desk.",
              "USB charging ports are handy.", "Batteries have lasted a long time in our remotes and mice.",
              "Keeps cables tidy and out of the way."],
    "lighting": ["Light is even with no flicker.", "Color temperature is warm and pleasant.", "Easy swap from the old fittings.",
                 "Our electric bill went down noticeably.", "Dimming works smoothly on our controls.", "Bright enough for detailed work."],
    "breakroom": ["The team loves it.", "Good flavour and consistent from box to box.", "Great price compared with the grocery store.",
                  "Arrives quickly and well before the best-by date.", "A breakroom staple for us.", "Sturdy cups with no leaks."],
    "kitchen": ["Heats evenly and quickly.", "Easy to clean.", "Holds up to daily use in a busy kitchen.",
                "Looks good on the counter.", "Simple controls that everyone can use.", "Dishwasher safe as promised."],
    "cleaning": ["Cleans well without a strong smell.", "Lasts a long time.", "Our cleaning crew prefers this one.",
                 "Good value in bulk.", "Dispenses easily and does not leak.", "Strong enough for our busiest days."],
    "safety": ["Well stocked and clearly labeled.", "Passed our safety inspection without comment.", "Easy to mount on the wall.",
               "Comfortable enough that the crew actually wears them.", "Good fit for most people.", "Clear instructions included."],
    "packaging": ["Strong and holds up to rough handling.", "Good value for the quantity.", "Tape sticks well even in a cold warehouse.",
                  "Boxes fold quickly and stay square.", "Protects our items well in transit.", "Easy to dispense."],
    "moving": ["Handles heavy loads with ease.", "Wheels roll smoothly over thresholds.", "Very sturdy frame.",
               "Folds flat for storage in the van.", "Makes moving furniture a one-person job."],
    "tools": ["Solid build and good grip.", "Battery lasts through a full day of installs.", "Accurate and easy to read.",
              "Has survived a lot of drops in the van.", "Good value for a crew tool.", "Every piece we needed was in the box."],
}
CONS = {
    "seating": ["The armrests wobble a little at their highest setting.", "Took a while to figure out the tilt lock.",
                "Our shorter staff wish the seat went a bit lower.", "The box was huge, so plan where to unpack.",
                "One chair arrived with a scuffed base.", "The seat edge is firmer than we expected."],
    "desks": ["The instructions could be clearer.", "It is heavy, so you need two people to assemble it.",
              "The control panel is on the right and cannot be moved.", "There is a slight wobble at full height.",
              "Delivery took a few days longer than estimated."],
    "storage": ["Assembly was more involved than expected.", "Keys are all the same across units.", "The drawers are a bit loud.",
                "Shelf clips are fiddly.", "Arrived with a small dent on one side."],
    "paper": ["Price went up recently.", "A few sheets curl in our humid storage room.", "Cartons are heavy to move around.",
              "Not as bright as the premium paper."],
    "print": ["Yield was a bit lower than advertised for us.", "The packaging is excessive.", "One cartridge was faulty out of the box.",
              "Took a day for the printer to stop showing a warning."],
    "writing": ["A couple of pens in the box were dry.", "Ink smudges if you are not careful.", "The colors are fewer than we hoped."],
    "desktools": ["A bit lighter than it looks.", "Instructions were missing.", "The finish scratches easily."],
    "tech": ["The included screws were a bit short for our thick desks.", "Cable management clips feel cheap.",
             "Needed a firmware update before it worked with one laptop.", "Gets warm after a full day of use."],
    "power": ["The cord is stiffer than we would like.", "Mounting screws are not included.", "The switch is easy to bump by accident."],
    "lighting": ["A slight hum when dimmed low.", "The light is cooler than we expected.", "One bulb in the pack failed early."],
    "breakroom": ["Price creeps up every few months.", "The box could be sturdier.", "Not everyone loves the flavour."],
    "kitchen": ["A bit noisy.", "The cord is short.", "Smaller inside than it looks in the photo."],
    "cleaning": ["The scent is a bit strong for some people.", "The spray nozzle clogs now and then.", "Pricier than the store brand."],
    "safety": ["Sizes run small.", "The wall bracket feels flimsy.", "Some supplies were close to expiry."],
    "packaging": ["Thinner than we expected.", "The roll core is easy to crush.", "Some boxes arrived damp."],
    "moving": ["The nose plate is narrower than we would like.", "Heavier than expected to lift into the van."],
    "tools": ["The case is flimsy.", "Battery takes a long time to charge.", "Bits wear quickly on hard screws."],
}

# questions answered from the product's own specs: (spec key, question, answer with {v})
SPEC_QA = [
    ("Weight capacity", "What is the weight limit on this one? A few of our team are big folks.",
     "It is rated for {v} and tested for commercial use at that load."),
    ("Seat height", "How high does the seat go? We have a mix of short and tall staff.",
     "The seat height adjusts from {v}, measured from the floor to the top of the seat."),
    ("Warranty", "What warranty comes with this?", "It carries a {v} manufacturer warranty from the delivery date."),
    ("Assembly", "Does this come assembled?", "Assembly: {v}. Most customers finish it in under 20 minutes."),
    ("Yield", "How many pages does one cartridge print?", "The rated yield is {v} at 5% coverage."),
    ("Fits", "Will this fit our printers?", "It fits {v}. Check the model plate on the back of the printer to be sure."),
    ("Lumens", "How bright is it compared with an old incandescent bulb?", "It puts out {v} lumens, similar to the bulb it replaces."),
    ("Color temperature", "Is the light warm or cool?", "The color temperature is {v}."),
    ("Rated life", "How long do these last?", "The rated life is {v} of use."),
    ("Height range", "What is the lowest and highest the desk goes?", "The height range is {v}, measured to the top of the desktop."),
    ("Lift capacity", "Can it hold two monitors and a printer?", "The frame lifts up to {v}, so two monitors and a small printer are fine."),
    ("Load", "Will it hold a 32 inch monitor?", "Each arm holds monitors weighing {v}. Check your monitor's weight without its stand."),
    ("VESA", "Which monitor mounts does it fit?", "It fits VESA {v} mounting patterns."),
    ("Screen size", "What size screens does this take?", "It is made for screens from {v}."),
    ("Capacity", "How much weight can each shelf take?", "It is rated for {v}, with the load spread evenly."),
    ("Outlets", "How many outlets does it have?", "Outlets: {v}."),
    ("Pack quantity", "How many come in one pack?", "One pack holds {v}."),
    ("Lead time", "Is this in stock or made to order?", "Lead time: {v}. Your account manager can confirm a date with the factory."),
    ("Casters", "Will the wheels damage our wood floors?", "Standard casters: {v}. Hard-floor casters are sold separately."),
    ("Dimming", "Can we dim these?", "Dimming: {v}."),
    ("Origin", "Where are the beans from?", "This blend is sourced from {v}."),
    ("Roasted in", "How fresh is it?", "It is roasted in {v} and shipped within two weeks of roasting."),
    ("Powder free", "Are these powder free?", "Powder free: {v}."),
    ("Memory presets", "Can it remember heights for different people?", "Yes, the keypad stores {v} memory presets."),
    ("Anti-tip", "Is it safe if two drawers are pulled out?", "The cabinet has an anti-tip system: {v}."),
    ("Drawers", "How many drawers does it have?", "It has {v} drawers."),
    ("Lock", "Do the drawers lock?", "Lock: {v}. Two keys come with each cabinet."),
    ("Stacks", "How high can these stack?", "Stacking: {v}."),
    ("Upholstery", "What is the upholstery?", "The upholstery is {v}."),
    ("Dimensions", "What are the exact dimensions?", "Overall it measures {v}."),
    ("Shipping weight", "How heavy is the box? We are carrying it up stairs.", "The shipping weight is {v}, so plan for two people on stairs."),
]
GENERAL_QA = {
    "seating": [("Can we order these without arms?", "The armless version is a special order. Ask your account manager for a quote."),
                ("Is the fabric easy to clean?", "Yes. Use a mild soap and water on a damp cloth; avoid solvents.")],
    "desks": [("Can we get a different top size?", "Other top sizes are available as a quote request. Lead time is about 3 weeks."),
              ("Does it come with a cable tray?", "A cable tray is sold separately. Look for the Under-Desk Cable Tray, 30 in.")],
    "storage": [("Can the locks be keyed alike?", "Yes, keyed-alike locks are available on orders of 6 or more. Add a note at checkout."),
                ("Does it need to be anchored to the wall?", "It has its own anti-tip system, but we recommend a wall anchor in earthquake zones.")],
    "paper": [("Is this paper FSC certified?", "Yes, the mill is FSC certified. The certificate is on the spec sheet.")],
    "print": [("Will a third-party cartridge void our printer warranty?", "No. Using compatible supplies does not void the printer warranty in the US.")],
    "tech": [("Does this work with a Mac?", "Yes, it works with macOS and Windows without extra software.")],
    "breakroom": [("What is the shelf life?", "Unopened, at least six months from the ship date.")],
    "cleaning": [("Is there a safety data sheet?", "Yes. The safety data sheet is on the spec sheet PDF, or ask support for a copy.")],
    "safety": [("Does this meet workplace requirements?", "It meets common workplace guidance for its size. Check your local rules for your headcount.")],
}
ANSWERERS = ["Tarnwick Product Team", "Delphine M., Tarnwick Supply", "Tarnwick Product Team", "Owen K., Tarnwick Customer Care"]
UNANSWERED = ["Is a bulk discount available for 50 or more?", "Does this come in other colors?", "When will Kent have more in stock?",
              "Can this ship directly to a job site with a liftgate?", "Is there a matching item in the same finish?"]


# promotions: (code, title, description, kind, value, min_cents, scope, scope_value, min_qty, starts, ends, active,
#              once_per_account, banner, excludes_contract)
PROMOTIONS = [
    ("BREAK10", "10% off breakroom supplies",
     "Take 10% off Breakroom items when they add up to $150 or more in one order. Not valid on items at contract price. "
     "One code per order. Valid Oct 1 to Oct 31, 2026.",
     "percent", 10, 15000, "department", "breakroom", None, "2026-10-01", "2026-10-31", 1, 0, 1, 1),
    ("FREE2DAY", "Free 2nd Day Air on orders over $1,500",
     "Choose 2nd Day Air at checkout and pay no freight when the goods in the order total $1,500 or more after any "
     "discount. Parcel items only; LTL freight is not included. Valid Oct 12 to Nov 15, 2026.",
     "free_shipping", 0, 150000, "method", "2nd Day", None, "2026-10-12", "2026-11-15", 1, 0, 0, 0),
    ("CHAIR40", "$40 off each Velmora task chair when you buy 6 or more",
     "Buy 6 or more Velmora Seating task chairs in one order and take $40.00 off each one, on top of your contract "
     "price. Valid Sep 15 to Dec 31, 2026.",
     "per_unit", 4000, 0, "brand_category", "velmora/task-chairs", 6, "2026-09-15", "2026-12-31", 1, 0, 0, 0),
    ("PACK15", "15% off packaging and shipping supplies",
     "15% off the Packaging and Shipping department on orders of $300 or more of those items. Valid Nov 2 to Nov 30, 2026.",
     "percent", 15, 30000, "department", "packaging", None, "2026-11-02", "2026-11-30", 1, 0, 0, 0),
    ("SUMMER26", "Summer savings: 8% off sitewide",
     "8% off sitewide on orders of $500 or more. Valid Jul 1 to Aug 31, 2026.",
     "percent", 8, 50000, "all", None, None, "2026-07-01", "2026-08-31", 1, 0, 0, 1),
    ("WELCOME15", "15% off your first web order",
     "New accounts only: 15% off the first order placed on the portal, up to $200 off.",
     "percent", 15, 0, "all", None, None, "2026-01-01", "2026-12-31", 1, 1, 0, 0),
]
