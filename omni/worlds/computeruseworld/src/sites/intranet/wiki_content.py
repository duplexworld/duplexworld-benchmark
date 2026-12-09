# the Fernlow Commons policy wiki: every article's text, with the policy numbers filled in from company.POLICY
"""The intranet's policy wiki, as data for the seed builder.

Plain words: these are the pages an employee reads to find out how leave, expenses, travel, IT and the offices work.
They are written like a real company's handbook, and every number in them comes from company.POLICY so the intranet
and the travel site never disagree. Markup: "## " starts a heading, "- " a bullet, "| a | b |" a table row (the first
row is the header), **bold**, and [text](/address) a link.
"""
from company import POLICY


def _m(cents):
    return "${:,.2f}".format(cents / 100.0)


P = POLICY
HC = ", ".join(P["high_cost_cities"][:-1]) + " and " + P["high_cost_cities"][-1]

# (slug, title, category, owner key, summary, tags, body)
ARTICLES = [
    ("leave-policy", "Leave and time off policy", "Leave and time off", "gideon.thorne",
     "How much time off you get, how to ask for it and how balances carry over.",
     "vacation, pto, sick, personal, holiday, carryover, balance",
     """Fernlow wants people to take their time off. This page explains the kinds of leave, how much you have and how to request it in [Leave](/leave).

## Kinds of leave
| Leave type | How much | Balance kept |
| Vacation | 15 days a year, 20 days after 3 years, 25 days after 7 years | Yes |
| Sick leave | 10 days a year, for you or a family member | Yes |
| Personal day | 2 days a year, for anything | Yes |
| Volunteer day | 2 days a year, for a registered charity | Yes |
| Bereavement | Up to 5 days for each loss | No |
| Jury duty | As long as the court needs you | No |
| Parental leave | 12 weeks fully paid, arranged with People & Culture | No |
| Unpaid leave | By agreement with your manager | No |

## Requesting leave
- Ask in [Leave](/leave/new) before you go. Your manager gets the request and decides within two working days.
- Five or more vacation days in a row need at least **%(notice)d days' notice**. Shorter notice is allowed, but your manager may ask you to move the dates.
- You can take half days: the first day can start at noon, and the last day can end at noon.
- Weekends and company [holidays](/holidays) are never counted against your balance.
- Name a colleague who covers for you when you are away for more than two days.

## Balances and carryover
- Balances run from January 1 to December 31 and are shown on the [Leave](/leave) page, with what is booked and what is waiting for approval.
- Up to **%(carry)d unused vacation days** carry over into the next year. Anything above that is lost on January 1.
- Sick, personal and volunteer days do not carry over.
- You cannot book more vacation than your balance. If you need more, talk to your manager about unpaid leave.

## Sick leave
Tell your manager by 9:00 AM on the first day you are off sick, then record it in Leave when you are back. A doctor's note is only needed after five working days in a row.

## Questions
Ask your [People Partner](/people?dept=PPL) or write to people@fernlow.test.""" % {"notice": P["vacation_notice_days"], "carry": P["vacation_carryover_days"]}),

    ("public-holidays", "Company holidays", "Leave and time off", "gideon.thorne",
     "The days every Fernlow office is closed.",
     "holiday, closed, thanksgiving, christmas",
     """All Fernlow studios and the Swan Point Workshop close on the company holidays listed on the [Holidays](/holidays) page. When a holiday falls on a Saturday it is observed on the Friday before; when it falls on a Sunday, on the Monday after.

## Working on a holiday
Installation crews sometimes work a holiday when a client's building is empty. Crew members who work a holiday get a replacement day, which their crew lead adds to their vacation balance within a month.

## Floating day
Everyone also has one floating day a year, recorded as a Personal day, for a holiday that matters to them and is not on the list.""" ),

    ("expense-policy", "Expense policy", "Expenses and travel", "ruth.ambrose",
     "What Fernlow pays back, the caps, receipts and how to claim.",
     "expenses, receipt, meals, mileage, cap, reimbursement, per diem, claim",
     """Fernlow pays back reasonable costs you have while working for a client or for the company. Claim them in [Expenses](/expenses), with a receipt for each line of %(rcpt)s or more.

## The caps
| Category | Cap | Notes |
| Meals while travelling | %(meal)s per day | Your own meals on a travel day, all meals of the day together |
| Client meals and entertainment | %(client)s per attendee | List every attendee and their company |
| Team meals | $40.00 per attendee | Internal celebrations agreed with your manager |
| Lodging | %(hotel)s per night before taxes | %(hotel_hc)s per night in %(hc)s |
| Mileage | %(mile)d cents per mile | Your own car only; enter the miles and the amount is worked out |
| Airfare | Booked through Halcyra | Flights paid on a personal card need a reason |

Going over a cap is sometimes unavoidable. The claim form asks you for a short reason, and your manager decides.

## Receipts
- Attach a receipt to every line of **%(rcpt)s or more**. A photo or a PDF is fine.
- If a receipt is lost, tick the lost receipt statement on the line and say what happened. Two lost receipts in a year are reviewed by Finance.
- Card statements are not receipts.

## Deadlines and approvals
- Submit within **%(within)d days** of the expense. Older lines need a reason.
- Your manager approves claims. Claims over %(fin)s are also reviewed by Finance before payment.
- Approved claims are paid with the next payroll run, on the 15th and the last working day of the month.

## What we do not pay
- Alcohol on your own, minibar charges, in-room movies, upgrades and personal travel days.
- Traffic and parking fines.
- Gifts for clients over $75.00, unless the Sales Manager agreed first.

See also [Travel policy](/wiki/travel-policy) and [Mileage and car use](/wiki/mileage).""" % {
        "rcpt": _m(P["receipt_threshold_cents"]), "meal": _m(P["meal_daily_cap_cents"]),
        "client": _m(P["client_meal_cap_per_head_cents"]), "hotel": _m(P["hotel_cap_cents"]),
        "hotel_hc": _m(P["hotel_cap_high_cost_cents"]), "hc": HC, "mile": P["mileage_cents_per_mile"],
        "within": P["submit_within_days"], "fin": _m(P["finance_review_over_cents"])}),

    ("travel-policy", "Travel policy", "Expenses and travel", "tobias.wren",
     "How to book business travel, what class to fly and which hotels are in policy.",
     "travel, flight, hotel, halcyra, booking, fare, approval, basic economy, policy",
     """All business travel is booked on **Halcyra**, Fernlow's travel booking site, at travel.test. Halcyra checks every fare and hotel against this policy and shows an In policy or Out of policy badge.

## Flights
- Book at least **%(adv)d days before departure** when you can. Later bookings are allowed but flagged.
- **Basic fares are not allowed.** They cannot be changed or refunded and a client trip often moves.
- Standard and Flex fares are in policy up to **%(air)s for each one-way flight**.
- Premium is allowed only on flights of 4 hours or more, and Business only on flights over 6 hours.
- Choose the lowest fare that gets you there on time; do not pick a flight for its loyalty program.

## Hotels
- Up to **%(hotel)s per night before taxes**, or **%(hotel_hc)s** in %(hc)s.
- Prefer hotels within a mile of the client's site or the event.
- Conference hotels recommended by the organiser are fine even when a little above the cap, with a note.

## Approvals
Every trip is sent to the traveller's manager for approval on Halcyra before tickets are issued. Trips that are out of policy need a reason, which the approver sees.

## Ground travel and meals
Taxis, rideshare, rail and rental cars are claimed in [Expenses](/expenses). Meals follow the daily cap in the [Expense policy](/wiki/expense-policy).

## Booking for someone else
Office managers and coordinators can book for anyone using the shared Fernlow Office travel account. Check the traveller's home airport and manager on their Halcyra profile before booking.""" % {
        "adv": P["air_advance_days"], "air": _m(P["air_one_way_cap_cents"]), "hotel": _m(P["hotel_cap_cents"]),
        "hotel_hc": _m(P["hotel_cap_high_cost_cents"]), "hc": HC}),

    ("mileage", "Mileage and car use", "Expenses and travel", "rosa.quint",
     "Claiming miles driven in your own car, and using a company van.",
     "mileage, car, van, fleet, miles, driving",
     """When you drive your own car for work, claim the miles in [Expenses](/expenses) under Mileage. The rate is **%(mile)d cents per mile** and covers fuel, wear and insurance.

## How to count miles
- Count from the office or from home, whichever is shorter.
- Do not claim your normal commute.
- Write the route in the description, for example Portland Studio to Northvale Dental Group, Beaverton and back.

## Company vans
Installation and workshop vans are booked through the Fleet Coordinator. Fuel for company vans goes on the fuel card, never on an expense claim.

## Tolls and parking
Parking and tolls are claimed separately, with a receipt when they are %(rcpt)s or more.""" % {
        "mile": P["mileage_cents_per_mile"], "rcpt": _m(P["receipt_threshold_cents"])}),

    ("client-entertainment", "Client meals and entertainment", "Expenses and travel", "sofia.lindqvist",
     "When and how to take clients out, and how to claim it.",
     "client, dinner, lunch, entertainment, attendees",
     """Client meals help us win and keep work. Keep them modest and always tied to a project or an opportunity.

- The cap is **%(cap)s per attendee**, Fernlow people included.
- List every attendee with their company on the claim line.
- Choose the project code of the client's project, or the Sales opportunity code.
- Tickets to events need the Sales Manager's agreement first.""" % {"cap": _m(P["client_meal_cap_per_head_cents"])}),

    ("corporate-card", "Corporate cards", "Finance", "rosa.quint",
     "Who gets a Fernlow card and how card spending is reconciled.",
     "card, credit card, reconcile, statement",
     """Project managers, crew leads and the operations team carry a Fernlow corporate card for project purchases.

## Rules
- Card spending is reconciled monthly in Finance's card tool, not as an expense claim.
- Never put personal spending on the card, even if you pay it back.
- Lost cards: call the number on the back, then tell Finance the same day.

## Limits
| Role | Monthly limit |
| Crew lead | $3,000.00 |
| Project manager | $5,000.00 |
| Operations | $10,000.00 |"""),

    ("purchasing", "Buying for projects", "Finance", "jules.navarro",
     "How to order furniture, supplies and services for a project.",
     "purchasing, purchase order, tarnwick, supplier, vendor, po",
     """Most project supplies are ordered from **Tarnwick Supply** on their portal, under Fernlow's contract prices. Purchasing places the orders; project managers send a request with the project code.

## Thresholds
| Order value | Who approves |
| Up to $2,500.00 | The project manager |
| $2,500.00 to $25,000.00 | The Operations Manager |
| Over $25,000.00 | The Chief Operating Officer |

## Samples
Material samples under $100.00 can go on an expense claim under Project supplies and samples, with the project code."""),

    ("it-equipment", "Laptops, monitors and phones", "IT and security", "kenji.halvorsen",
     "What equipment you get, how to ask for more and what to do when it breaks.",
     "laptop, monitor, phone, equipment, hardware, help desk",
     """Every designer gets a workstation laptop with two 27 inch monitors; everyone else gets a standard laptop and one monitor.

## Asking for equipment
Write to helpdesk@fernlow.test with what you need and why. Standard items arrive within a week.

## Broken or lost
Report it to the help desk the same day. Lost or stolen laptops are wiped remotely.

## Phones
Company phones are for crew leads, site supervisors and on-call staff. Everyone else may claim $40.00 a month toward their own phone plan under Phone and internet."""),

    ("passwords-and-mfa", "Passwords and two-step sign-in", "IT and security", "kenji.halvorsen",
     "How to keep your Fernlow account safe.",
     "password, mfa, security, phishing, sign-in",
     """## Passwords
- At least 14 characters. A short sentence works well.
- Never reuse your Fernlow password anywhere else.
- Use the company password manager for shared accounts.

## Two-step sign-in
Every Fernlow account uses two-step sign-in with the authenticator app. New phones: ask the help desk to move it.

## Phishing
Forward anything suspicious to security@fernlow.test and delete it. IT will never ask for your password by email."""),

    ("software-requests", "Software and licences", "IT and security", "kenji.halvorsen",
     "Design software, plug-ins and subscriptions: how to get them.",
     "software, licence, revit, sketchup, subscription",
     """Design software (Revit, SketchUp, the rendering tools) is licensed centrally. Ask the BIM and CAD Specialist for a seat.

Do not buy software on an expense claim without asking IT first: most tools we need are already licensed, and personal subscriptions cannot be transferred when you leave."""),

    ("wifi-and-printing", "Wi-Fi, printing and plotting", "Offices and facilities", "imani.caldwell",
     "Getting online and printing in each office.",
     "wifi, printer, plotter, guest",
     """## Wi-Fi
Staff use the Fernlow network with their own account. Guests use Fernlow Guest; the password is on the reception screen and changes every Monday.

## Printing
Print from any laptop to the floor printer; collect with your badge. Large-format plots go to the plotter on the fourth floor in Portland and in the Seattle studio's project room."""),

    ("room-booking", "Booking meeting rooms", "Offices and facilities", "imani.caldwell",
     "How to find and book a room, and the room etiquette.",
     "room, booking, meeting, conference, calendar",
     """Book rooms in [Rooms](/rooms). The day view shows every room in an office with its free and busy times.

## Rules
- Book for the number of people coming; the form refuses more people than the room seats.
- Bookings are between 7:00 AM and 8:00 PM, in steps of 15 minutes, for up to 4 hours. Longer workshops: ask the office manager.
- Cancel as soon as you know you do not need the room.
- Client rooms (the Willamette and Rainier rooms) are kept for client meetings during business hours.
- Leave the room as you found it: wipe the whiteboard and take the cups out."""),

    ("office-portland", "Portland Studio guide", "Offices and facilities", "imani.caldwell",
     "Floors, kitchens, parking, deliveries and who to ask in Portland.",
     "portland, office, parking, kitchen, reception, deliveries",
     """The Portland Studio is on floors 3 to 5 of 1418 NW Kestrel Ave.

## Floors
| Floor | What is there |
| 3 | Reception, client rooms, the material library |
| 4 | Design studio, plotter, the Clackamas and Deschutes rooms |
| 5 | Project delivery, finance, operations, the big kitchen |

## Parking
Twelve permits for the garage under the building, kept for people who drive to sites during the day. Ask the office manager.

## Deliveries
Small deliveries come to reception. Furniture and samples go to the Swan Point Workshop, never to the studio.

## Who to ask
The office manager runs the studio, with the facilities coordinator and reception."""),

    ("office-seattle", "Seattle Studio guide", "Offices and facilities", "tobias.wren",
     "Getting around the Seattle Studio.",
     "seattle, office, parking",
     """The Seattle Studio is on the sixth floor of 811 Alder Crest Way. There are four meeting rooms and a project room with a plotter. Visitor parking is in the building's garage; validate tickets at reception."""),

    ("office-boise", "Boise Studio guide", "Offices and facilities", "tobias.wren",
     "Getting around the Boise Studio.",
     "boise, office",
     """The Boise Studio is in Suite 210 at 305 W Millrace St. It has two meeting rooms and a shared kitchen with the other tenants on the floor."""),

    ("workshop-safety", "Swan Point Workshop safety rules", "Health and safety", "petra.lindgren",
     "Rules for anyone visiting or working in the workshop and warehouse.",
     "safety, workshop, warehouse, forklift, ppe",
     """## Before you go in
- Sign in at the workshop office.
- Safety boots and a high-visibility vest on the shop floor, always.
- Eye and hearing protection near the saws and the CNC router.

## Forklifts
Only certified people drive forklifts. Walk on the marked paths.

## Incidents
Report every incident and near miss the same day to the Workshop Manager."""),

    ("site-safety", "Working safely on client sites", "Health and safety", "ruben.castellano",
     "What crews and visitors must do on an installation site.",
     "site, safety, install, osha, ppe, client site",
     """Client sites are often occupied buildings. Our crews protect the client's people and property first.

- Every crew has a lead with OSHA 30 training on site.
- Floor and wall protection go down before any furniture comes in.
- Work after hours needs the building manager's written agreement.
- Designers and project managers visiting a site wear boots and a vest and sign the site log."""),

    ("first-aid", "First aid and emergencies", "Health and safety", "imani.caldwell",
     "First aid kits, defibrillators, fire wardens and evacuation.",
     "first aid, emergency, fire, evacuation, aed",
     """In an emergency call 911 first.

| Office | First aid kits | Defibrillator | Assembly point |
| Portland Studio | Each kitchen and reception | Floor 3 reception | Kestrel Ave plaza |
| Seattle Studio | Kitchen | Lobby | Corner of Alder Crest Way |
| Boise Studio | Kitchen | Lobby | Millrace St parking lot |
| Swan Point Workshop | Shop office, loading dock | Shop office | Front lot |"""),

    ("benefits-overview", "Benefits overview", "People and benefits", "gideon.thorne",
     "Health, dental, vision, retirement and the extras.",
     "benefits, health, dental, vision, 401k, retirement, insurance",
     """## Health
Medical, dental and vision for you and your family. Fernlow pays 90 percent of the premium for employees and 70 percent for dependants.

## Retirement
A 401(k) plan with a 4 percent match, vested immediately.

## Extras
- $500.00 a year for learning (courses, books, conferences).
- $40.00 a month toward your phone plan.
- A commuter benefit for transit passes.
- Two volunteer days a year."""),

    ("learning-budget", "Learning budget", "People and benefits", "gideon.thorne",
     "Using your yearly learning money.",
     "learning, training, course, conference, development",
     """Everyone has **$500.00 a year** for learning. Ask your manager first, then claim it in Expenses under Training and conferences. Conference travel follows the [Travel policy](/wiki/travel-policy)."""),

    ("onboarding", "Your first week", "People and benefits", "gideon.thorne",
     "What happens in a new starter's first week.",
     "onboarding, new starter, first day, welcome",
     """Day one starts at 9:00 AM at reception. You will get your laptop, badge and a tour, then lunch with your team.

During the week: IT setup, a safety briefing, a visit to the Swan Point Workshop and a walk through a live project with a project manager."""),

    ("remote-work", "Working from home", "People and benefits", "gideon.thorne",
     "Hybrid working: which days, what we expect.",
     "remote, home, hybrid, wfh",
     """Studio staff work in the studio on Tuesdays, Wednesdays and Thursdays, and may work from home on Mondays and Fridays. Client and site days come first. Installation and workshop roles are on site."""),

    ("performance-reviews", "Performance reviews", "People and benefits", "gideon.thorne",
     "How reviews and pay reviews work.",
     "review, performance, pay, promotion",
     """Reviews happen twice a year, in April and October. Pay reviews take effect on January 1."""),

    ("project-lifecycle", "How a project runs", "Projects and delivery", "ellen.marsh",
     "The stages of a Fernlow project, from signed proposal to handover.",
     "project, stages, handover, punch list, design, install",
     """## Stages
| Stage | Led by | Ends with |
| Discovery | Design | A brief the client signs |
| Concept | Design | A layout and a budget estimate |
| Specification | Design | A furniture and finishes schedule |
| Procurement | Project Delivery | Orders placed with lead times |
| Installation | Installation | Everything installed |
| Handover | Project Delivery | Punch list closed and the client's sign-off |

Every project has a project code (P-2xxx) used on time sheets, orders and expense claims."""),

    ("punch-lists", "Punch lists and handover", "Projects and delivery", "elliot.sandoval",
     "Closing a project cleanly.",
     "punch list, handover, snag",
     """Walk the space with the client within two working days of the last install day. Record every item with a photo, an owner and a date. Hand over when the list is closed."""),

    ("client-site-visits", "Visiting client sites", "Projects and delivery", "ellen.marsh",
     "Before you visit a client's building.",
     "site visit, client, building",
     """Confirm the visit with the client's contact the day before, bring your badge, and wear boots on any site under construction. Mileage to the site goes on an expense claim."""),

    ("vendor-onboarding", "Adding a new vendor", "Finance", "rosa.quint",
     "What Finance needs before we can pay a new vendor.",
     "vendor, supplier, w-9, payment",
     """Send Finance the vendor's W-9, their remittance details and the first purchase order. New vendors are paid on 30 day terms."""),

    ("month-end", "Month-end deadlines", "Finance", "ruth.ambrose",
     "What is due when at the end of each month.",
     "month end, deadline, close, invoices",
     """| Day | What |
| Last working day minus 3 | Supplier invoices to Finance |
| Last working day minus 2 | Expense claims approved by managers |
| Last working day | Time sheets |
| 5th working day | Month-end reports to managers |"""),

    ("brand-guidelines", "Brand and templates", "Marketing", "stella.marchetti",
     "Logos, colours and the proposal templates.",
     "brand, logo, template, proposal, colors",
     """Use the templates on the shared drive for proposals, presentations and letters. The Fernlow green and sand are the brand colours; never stretch or recolour the fern mark."""),

    ("photography", "Project photography", "Marketing", "stella.marchetti",
     "Booking a photo shoot of a finished space.",
     "photography, photos, case study",
     """Ask Marketing at handover. We need the client's written permission before any photo is published."""),

    ("code-of-conduct", "Code of conduct", "People and benefits", "renata.hale",
     "How we treat each other, our clients and their buildings.",
     "conduct, ethics, respect, harassment",
     """We treat everyone with respect, we are honest with clients about cost and time, and we leave every building better than we found it. Report concerns to your manager or to People & Culture; reports can be anonymous."""),
]
