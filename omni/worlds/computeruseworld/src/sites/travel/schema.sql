/* Halcyra (travel.test) SQLite schema: timetables, fares, hotels, travellers, trips, bookings, approvals */
/* Rows come from data/sites/travel/seed.json in file order. Dates ISO, local times HH:MM, timestamps ISO local site */
/* time. Money is integer cents (US dollars). */

CREATE TABLE settings (k TEXT PRIMARY KEY, v TEXT);

CREATE TABLE airports (
  code TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, state TEXT, country TEXT NOT NULL DEFAULT 'US',
  lat REAL NOT NULL, lon REAL NOT NULL, tz TEXT NOT NULL
);

CREATE TABLE airlines (
  code TEXT PRIMARY KEY, name TEXT NOT NULL, short TEXT, color TEXT, hubs TEXT, partner TEXT,
  fares TEXT NOT NULL,                     /* the fare families sold, BAS,STD,FLX,PRM,BUS */
  low_cost INTEGER NOT NULL DEFAULT 0, about TEXT
);

CREATE TABLE fare_families (
  code TEXT PRIMARY KEY, name TEXT NOT NULL, cabin TEXT NOT NULL, sort INTEGER,
  changes TEXT, cancellation TEXT, bags TEXT, seats TEXT, boarding TEXT, miles TEXT
);

CREATE TABLE schedules (
  flight TEXT PRIMARY KEY,                 /* 'CV 215' */
  airline TEXT NOT NULL REFERENCES airlines(code),
  origin TEXT NOT NULL REFERENCES airports(code),
  dest TEXT NOT NULL REFERENCES airports(code),
  dep TEXT NOT NULL,                       /* local departure time HH:MM */
  block_min INTEGER NOT NULL,
  days TEXT NOT NULL,                      /* ISO weekdays it flies, '1234567' */
  aircraft TEXT, miles INTEGER, base_cents INTEGER NOT NULL,
  valid_from TEXT, valid_to TEXT
);

CREATE TABLE fare_overrides (               /* pinned prices for one flight on one date (total per traveller, taxes in) */
  date TEXT NOT NULL, flight TEXT NOT NULL, fare TEXT NOT NULL, total_cents INTEGER, seats INTEGER,
  PRIMARY KEY (date, flight, fare)
);

CREATE TABLE cities (
  name TEXT PRIMARY KEY, state TEXT, airport TEXT, lat REAL, lon REAL, tax_rate REAL NOT NULL, high_cost INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE landmarks (
  id INTEGER PRIMARY KEY, city TEXT NOT NULL REFERENCES cities(name), name TEXT NOT NULL, address TEXT,
  lat REAL NOT NULL, lon REAL NOT NULL, kind TEXT, note TEXT
);

CREATE TABLE hotels (
  code TEXT PRIMARY KEY,                   /* DEN-BRICKLINE */
  name TEXT NOT NULL, brand TEXT, city TEXT NOT NULL REFERENCES cities(name), address TEXT, lat REAL NOT NULL, lon REAL NOT NULL,
  stars REAL, rating REAL, reviews INTEGER, base_cents INTEGER NOT NULL, amenities TEXT, description TEXT, phone TEXT,
  checkin TEXT, checkout TEXT, cancel_hours INTEGER, tag TEXT, rooms TEXT NOT NULL   /* the room type codes offered */
);

CREATE TABLE room_types (
  code TEXT PRIMARY KEY, name TEXT NOT NULL, beds TEXT, sleeps INTEGER, mult REAL NOT NULL, refundable INTEGER NOT NULL, sort INTEGER
);

CREATE TABLE hotel_rate_overrides (hotel TEXT NOT NULL, date TEXT NOT NULL, rate_cents INTEGER NOT NULL, PRIMARY KEY (hotel, date));

CREATE TABLE projects (code TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT);

CREATE TABLE travellers (
  id INTEGER PRIMARY KEY,                  /* the same id as the intranet's people table */
  handle TEXT NOT NULL UNIQUE, first TEXT NOT NULL, middle TEXT, last TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
  title TEXT, department TEXT, cost_center TEXT, office TEXT, home_airport TEXT REFERENCES airports(code),
  manager_id INTEGER REFERENCES travellers(id), is_approver INTEGER NOT NULL DEFAULT 0, mobile TEXT,
  dob TEXT, gender TEXT, ktn TEXT, passport_country TEXT, passport_expires TEXT,
  seat_pref TEXT, meal_pref TEXT, loyalty TEXT,  /* loyalty: JSON {airline code: number} */
  status TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE accounts (
  email TEXT PRIMARY KEY, traveller_id INTEGER REFERENCES travellers(id), display_name TEXT NOT NULL,
  password TEXT NOT NULL, role TEXT NOT NULL      /* arranger | traveller | approver | admin */
);

CREATE TABLE trips (
  ref TEXT PRIMARY KEY,                    /* TR-48213 */
  traveller_id INTEGER NOT NULL REFERENCES travellers(id), name TEXT NOT NULL, purpose TEXT, destination TEXT,
  start_date TEXT, end_date TEXT,
  status TEXT NOT NULL,                    /* booked | pending_approval | approved | declined | cancelled | completed */
  created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT, cost_center TEXT, project_code TEXT, notes TEXT
);

CREATE TABLE flight_bookings (
  id INTEGER PRIMARY KEY, trip_ref TEXT NOT NULL REFERENCES trips(ref), pnr TEXT NOT NULL, direction TEXT NOT NULL,
  airline TEXT, fare TEXT NOT NULL, base_cents INTEGER NOT NULL, taxes_cents INTEGER NOT NULL, total_cents INTEGER NOT NULL,
  status TEXT NOT NULL,                    /* held | ticketed | cancelled | flown */
  booked_at TEXT NOT NULL, booked_by TEXT, in_policy INTEGER NOT NULL DEFAULT 1, policy_notes TEXT,
  reason_code TEXT, reason_text TEXT, loyalty TEXT, seat_pref TEXT, meal TEXT, ticket_no TEXT, cancelled_at TEXT
);

CREATE TABLE flight_segments (
  id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL REFERENCES flight_bookings(id), seg_no INTEGER NOT NULL,
  flight TEXT NOT NULL, airline TEXT NOT NULL, origin TEXT NOT NULL, dest TEXT NOT NULL,
  dep_local TEXT NOT NULL, arr_local TEXT NOT NULL, block_min INTEGER, aircraft TEXT, cabin TEXT, seat TEXT
);

CREATE TABLE hotel_bookings (
  id INTEGER PRIMARY KEY, trip_ref TEXT NOT NULL REFERENCES trips(ref), hotel TEXT NOT NULL REFERENCES hotels(code),
  room_type TEXT NOT NULL, check_in TEXT NOT NULL, check_out TEXT NOT NULL, nights INTEGER NOT NULL, rooms INTEGER NOT NULL DEFAULT 1,
  guests INTEGER NOT NULL DEFAULT 1, rate_cents INTEGER NOT NULL, subtotal_cents INTEGER NOT NULL, taxes_cents INTEGER NOT NULL,
  total_cents INTEGER NOT NULL, confirmation TEXT NOT NULL, status TEXT NOT NULL,   /* reserved | cancelled | stayed */
  booked_at TEXT NOT NULL, booked_by TEXT, in_policy INTEGER NOT NULL DEFAULT 1, policy_notes TEXT, reason_code TEXT,
  reason_text TEXT, special_requests TEXT, loyalty TEXT, cancelled_at TEXT
);

CREATE TABLE approvals (
  ref TEXT PRIMARY KEY,                    /* AP-20931 */
  trip_ref TEXT NOT NULL REFERENCES trips(ref), approver_id INTEGER NOT NULL REFERENCES travellers(id),
  requested_by TEXT NOT NULL, note TEXT, status TEXT NOT NULL,   /* pending | approved | declined | withdrawn */
  submitted_at TEXT NOT NULL, decided_at TEXT, decision_note TEXT, snapshot TEXT  /* JSON: flights, hotel, totals */
);

CREATE TABLE alerts (id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT, starts TEXT, ends TEXT, kind TEXT);

CREATE INDEX ix_sched_origin ON schedules(origin, dest);
CREATE INDEX ix_trip_trav ON trips(traveller_id);
CREATE INDEX ix_fb_trip ON flight_bookings(trip_ref);
CREATE INDEX ix_seg_booking ON flight_segments(booking_id);
CREATE INDEX ix_hb_trip ON hotel_bookings(trip_ref);
CREATE INDEX ix_hotels_city ON hotels(city);
