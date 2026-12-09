/* Fernlow Commons (intranet.test) SQLite schema: people, leave, expenses, wiki, news, rooms */
/* Rows come from data/sites/intranet/seed.json in file order. Dates are ISO (YYYY-MM-DD), times HH:MM, timestamps */
/* ISO local site time (YYYY-MM-DDTHH:MM:SS). Money is integer cents (US dollars). */

CREATE TABLE settings (
  k TEXT PRIMARY KEY,
  v TEXT
);

CREATE TABLE offices (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  line1 TEXT, line2 TEXT, city TEXT, state TEXT, zip TEXT,
  phone TEXT,
  floors TEXT,
  tz TEXT
);

CREATE TABLE departments (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  cost_center TEXT NOT NULL,
  head_id INTEGER,
  description TEXT
);

CREATE TABLE people (
  id INTEGER PRIMARY KEY,
  handle TEXT NOT NULL UNIQUE,          /* first.last, the profile address /people/<handle> */
  first TEXT NOT NULL,
  last TEXT NOT NULL,
  pronouns TEXT,
  title TEXT NOT NULL,
  dept TEXT NOT NULL REFERENCES departments(code),
  office TEXT NOT NULL REFERENCES offices(code),
  manager_id INTEGER REFERENCES people(id),
  email TEXT NOT NULL UNIQUE,
  ext TEXT,
  mobile TEXT,
  desk TEXT,
  start_date TEXT,
  birthday TEXT,                         /* MM-DD, shown as a month and day only */
  employment TEXT,
  employee_no TEXT,
  skills TEXT,
  bio TEXT,
  status TEXT NOT NULL DEFAULT 'active', /* active | left */
  avatar TEXT                            /* a colour for the initials badge */
);

CREATE TABLE accounts (
  email TEXT PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES people(id),
  password TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'employee', /* employee | admin | finance | people */
  last_signin TEXT
);

CREATE TABLE holidays (
  date TEXT PRIMARY KEY,
  name TEXT NOT NULL
);

CREATE TABLE leave_types (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  paid INTEGER NOT NULL DEFAULT 1,
  tracked INTEGER NOT NULL DEFAULT 1,    /* 1 when a balance is kept */
  color TEXT,
  sort INTEGER,
  description TEXT
);

CREATE TABLE leave_balances (
  person_id INTEGER NOT NULL REFERENCES people(id),
  type_code TEXT NOT NULL REFERENCES leave_types(code),
  year INTEGER NOT NULL,
  entitled REAL NOT NULL,
  carried REAL NOT NULL DEFAULT 0,
  adjusted REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (person_id, type_code, year)
);

CREATE TABLE leave_requests (
  id INTEGER PRIMARY KEY,
  ref TEXT NOT NULL UNIQUE,              /* LV-26-0412 */
  person_id INTEGER NOT NULL REFERENCES people(id),
  type_code TEXT NOT NULL REFERENCES leave_types(code),
  start_date TEXT NOT NULL,
  end_date TEXT NOT NULL,
  start_part TEXT NOT NULL DEFAULT 'full',  /* full | pm (the first day starts at noon) */
  end_part TEXT NOT NULL DEFAULT 'full',    /* full | am (the last day ends at noon) */
  days REAL NOT NULL,
  note TEXT,
  cover_id INTEGER REFERENCES people(id),
  status TEXT NOT NULL,                  /* pending | approved | rejected | cancelled */
  approver_id INTEGER REFERENCES people(id),
  created_at TEXT NOT NULL,
  decided_at TEXT,
  decision_note TEXT
);

CREATE TABLE projects (
  code TEXT PRIMARY KEY,                 /* P-2614 */
  name TEXT NOT NULL,
  client TEXT NOT NULL,
  city TEXT,
  status TEXT NOT NULL,                  /* active | closed */
  lead_id INTEGER REFERENCES people(id)
);

CREATE TABLE expense_categories (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  gl_code TEXT,
  cap_cents INTEGER,                     /* a cap, when the category has one */
  cap_basis TEXT,                        /* day | night | attendee | none */
  needs_attendees INTEGER NOT NULL DEFAULT 0,
  mileage INTEGER NOT NULL DEFAULT 0,
  sort INTEGER,
  description TEXT
);

CREATE TABLE expense_claims (
  id INTEGER PRIMARY KEY,
  ref TEXT NOT NULL UNIQUE,              /* EXP-26-0412 */
  person_id INTEGER NOT NULL REFERENCES people(id),
  title TEXT NOT NULL,
  purpose TEXT,
  project_code TEXT REFERENCES projects(code),
  status TEXT NOT NULL,                  /* draft | submitted | approved | returned | rejected | paid */
  created_at TEXT NOT NULL,
  submitted_at TEXT,
  approver_id INTEGER REFERENCES people(id),
  decided_at TEXT,
  decision_note TEXT,
  paid_at TEXT,
  payment_ref TEXT
);

CREATE TABLE expense_lines (
  id INTEGER PRIMARY KEY,
  claim_id INTEGER NOT NULL REFERENCES expense_claims(id) ON DELETE CASCADE,
  line_no INTEGER NOT NULL,
  date TEXT NOT NULL,
  category TEXT NOT NULL REFERENCES expense_categories(code),
  merchant TEXT NOT NULL,
  description TEXT,
  amount_cents INTEGER NOT NULL,
  miles REAL,
  nights INTEGER,
  attendees TEXT,
  attendee_count INTEGER,
  project_code TEXT REFERENCES projects(code),
  justification TEXT,
  no_receipt_reason TEXT,
  created_at TEXT
);

CREATE TABLE receipts (
  id INTEGER PRIMARY KEY,
  line_id INTEGER NOT NULL REFERENCES expense_lines(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  ctype TEXT NOT NULL,
  size INTEGER NOT NULL,
  sha256 TEXT,
  source TEXT NOT NULL,                  /* seed (drawn on request) | upload (stored in the state folder) */
  stored_path TEXT,
  uploaded_at TEXT NOT NULL
);

CREATE TABLE wiki_pages (
  slug TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  category TEXT NOT NULL,
  summary TEXT,
  body TEXT NOT NULL,                    /* a small markup: ## headings, - bullets, | tables |, **bold**, [text](/link) */
  owner_id INTEGER REFERENCES people(id),
  updated_at TEXT NOT NULL,
  reviewed_at TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  tags TEXT
);

CREATE TABLE wiki_revisions (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL REFERENCES wiki_pages(slug),
  version INTEGER NOT NULL,
  editor_id INTEGER REFERENCES people(id),
  edited_at TEXT NOT NULL,
  note TEXT
);

CREATE TABLE wiki_feedback (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL REFERENCES wiki_pages(slug),
  person_id INTEGER REFERENCES people(id),
  helpful INTEGER NOT NULL,
  comment TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE announcements (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  category TEXT NOT NULL,
  office TEXT,                           /* NULL for everyone, or an office code */
  summary TEXT,
  body TEXT NOT NULL,
  author_id INTEGER REFERENCES people(id),
  posted_at TEXT NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE comments (
  id INTEGER PRIMARY KEY,
  announcement_id INTEGER NOT NULL REFERENCES announcements(id),
  person_id INTEGER NOT NULL REFERENCES people(id),
  body TEXT NOT NULL,
  posted_at TEXT NOT NULL
);

CREATE TABLE rooms (
  code TEXT PRIMARY KEY,                 /* PDX-4-ALDER */
  name TEXT NOT NULL,
  office TEXT NOT NULL REFERENCES offices(code),
  floor TEXT,
  capacity INTEGER NOT NULL,
  features TEXT,
  notes TEXT,
  sort INTEGER
);

CREATE TABLE room_bookings (
  id INTEGER PRIMARY KEY,
  ref TEXT NOT NULL UNIQUE,              /* RB-260412 */
  room_code TEXT NOT NULL REFERENCES rooms(code),
  date TEXT NOT NULL,
  start TEXT NOT NULL,
  end TEXT NOT NULL,
  title TEXT NOT NULL,
  organizer_id INTEGER NOT NULL REFERENCES people(id),
  attendees INTEGER NOT NULL DEFAULT 1,
  notes TEXT,
  status TEXT NOT NULL DEFAULT 'confirmed',  /* confirmed | cancelled */
  created_at TEXT NOT NULL
);

CREATE TABLE events (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  date TEXT NOT NULL,
  start TEXT,
  end TEXT,
  location TEXT,
  description TEXT
);

CREATE INDEX ix_people_mgr ON people(manager_id);
CREATE INDEX ix_leave_person ON leave_requests(person_id);
CREATE INDEX ix_claims_person ON expense_claims(person_id);
CREATE INDEX ix_lines_claim ON expense_lines(claim_id);
CREATE INDEX ix_book_room_date ON room_bookings(room_code, date);
CREATE INDEX ix_book_org ON room_bookings(organizer_id);
