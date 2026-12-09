/* Quoralis CRM (crm.test) database schema. Money is whole US dollars; dates ISO; JSON in TEXT columns. */

CREATE TABLE org (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  domain TEXT,
  fiscal_year_start INTEGER NOT NULL DEFAULT 1,
  currency TEXT NOT NULL DEFAULT 'USD',
  plan TEXT
);

CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  password TEXT NOT NULL,
  name TEXT NOT NULL,
  title TEXT,
  role TEXT NOT NULL,
  territory TEXT,
  phone TEXT,
  color TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  last_signin TEXT,
  signature TEXT
);

CREATE TABLE territories (
  name TEXT PRIMARY KEY,
  manager_id INTEGER,
  description TEXT
);

CREATE TABLE quotas (
  user_id INTEGER NOT NULL,
  quarter TEXT NOT NULL,
  amount INTEGER NOT NULL,
  PRIMARY KEY (user_id, quarter)
);

CREATE TABLE stages (
  name TEXT PRIMARY KEY,
  sort INTEGER NOT NULL,
  probability INTEGER NOT NULL,
  is_closed INTEGER NOT NULL DEFAULT 0,
  is_won INTEGER NOT NULL DEFAULT 0,
  color TEXT
);

CREATE TABLE accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  type TEXT NOT NULL,
  industry TEXT,
  website TEXT,
  phone TEXT,
  street TEXT,
  city TEXT,
  state TEXT,
  zip TEXT,
  employees INTEGER,
  sq_ft INTEGER,
  owner_id INTEGER,
  territory TEXT,
  source TEXT,
  created TEXT NOT NULL,
  updated TEXT,
  description TEXT,
  tags TEXT,
  parent_id INTEGER
);

CREATE TABLE contacts (
  id INTEGER PRIMARY KEY,
  account_id INTEGER,
  first TEXT NOT NULL,
  last TEXT NOT NULL,
  title TEXT,
  email TEXT,
  phone TEXT,
  mobile TEXT,
  is_primary INTEGER NOT NULL DEFAULT 0,
  owner_id INTEGER,
  created TEXT NOT NULL,
  updated TEXT,
  notes TEXT,
  do_not_email INTEGER NOT NULL DEFAULT 0,
  linked_role TEXT
);

CREATE TABLE deals (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  account_id INTEGER NOT NULL,
  contact_id INTEGER,
  owner_id INTEGER NOT NULL,
  stage TEXT NOT NULL,
  amount INTEGER NOT NULL,
  probability INTEGER NOT NULL,
  close_date TEXT NOT NULL,
  type TEXT,
  source TEXT,
  next_step TEXT,
  created TEXT NOT NULL,
  updated TEXT,
  closed_at TEXT,
  lost_reason TEXT,
  competitor TEXT,
  headcount INTEGER,
  sq_ft INTEGER,
  description TEXT
);

CREATE TABLE stage_history (
  id INTEGER PRIMARY KEY,
  deal_id INTEGER NOT NULL,
  from_stage TEXT,
  to_stage TEXT NOT NULL,
  changed_at TEXT NOT NULL,
  user_id INTEGER
);

CREATE TABLE activities (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT,
  at TEXT NOT NULL,
  duration_min INTEGER,
  outcome TEXT,
  user_id INTEGER,
  account_id INTEGER,
  contact_id INTEGER,
  deal_id INTEGER,
  created TEXT NOT NULL,
  lead_id INTEGER
);

CREATE TABLE tasks (
  id INTEGER PRIMARY KEY,
  subject TEXT NOT NULL,
  due TEXT NOT NULL,
  priority TEXT NOT NULL DEFAULT 'Normal',
  status TEXT NOT NULL DEFAULT 'Open',
  user_id INTEGER,
  account_id INTEGER,
  contact_id INTEGER,
  deal_id INTEGER,
  notes TEXT,
  created TEXT NOT NULL,
  completed_at TEXT,
  lead_id INTEGER
);

CREATE TABLE saved_views (
  id INTEGER PRIMARY KEY,
  user_id INTEGER,
  page TEXT NOT NULL,
  name TEXT NOT NULL,
  query TEXT NOT NULL
);

CREATE TABLE prefs (
  user_id INTEGER NOT NULL,
  key TEXT NOT NULL,
  value TEXT,
  PRIMARY KEY (user_id, key)
);

CREATE TABLE leads (
  id INTEGER PRIMARY KEY,
  first TEXT NOT NULL,
  last TEXT NOT NULL,
  company TEXT NOT NULL,
  title TEXT,
  email TEXT,
  phone TEXT,
  city TEXT,
  state TEXT,
  employees INTEGER,
  source TEXT,
  status TEXT NOT NULL,
  rating TEXT,
  owner_id INTEGER,
  interest TEXT,
  est_value INTEGER,
  notes TEXT,
  created TEXT NOT NULL,
  updated TEXT,
  last_activity TEXT,
  converted_at TEXT,
  account_id INTEGER,
  contact_id INTEGER,
  deal_id INTEGER,
  disqualified_reason TEXT
);

CREATE TABLE products (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  family TEXT,
  unit TEXT,
  price INTEGER NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  description TEXT
);

CREATE TABLE deal_lines (
  id INTEGER PRIMARY KEY,
  deal_id INTEGER NOT NULL,
  product_id INTEGER,
  description TEXT NOT NULL,
  qty REAL NOT NULL,
  unit_price INTEGER NOT NULL,
  discount_pct REAL NOT NULL DEFAULT 0,
  sort INTEGER
);

CREATE TABLE quotes (
  id INTEGER PRIMARY KEY,
  quote_no TEXT NOT NULL UNIQUE,
  deal_id INTEGER NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL,
  created TEXT NOT NULL,
  valid_until TEXT,
  total INTEGER NOT NULL,
  contact_id INTEGER,
  user_id INTEGER,
  sent_at TEXT,
  terms TEXT,
  notes TEXT,
  lines TEXT NOT NULL
);

CREATE TABLE files (
  id INTEGER PRIMARY KEY,
  deal_id INTEGER,
  account_id INTEGER,
  name TEXT NOT NULL,
  kind TEXT,
  ref TEXT,
  size INTEGER,
  ctype TEXT,
  sha256 TEXT,
  uploaded TEXT NOT NULL,
  user_id INTEGER,
  description TEXT,
  source TEXT NOT NULL DEFAULT 'upload'
);

CREATE TABLE email_templates (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  category TEXT,
  subject TEXT NOT NULL,
  body TEXT NOT NULL,
  updated TEXT,
  user_id INTEGER,
  shared INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE imports (
  id INTEGER PRIMARY KEY,
  user_id INTEGER,
  filename TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size INTEGER NOT NULL,
  uploaded TEXT NOT NULL,
  header TEXT NOT NULL,
  rows TEXT NOT NULL,
  mapping TEXT,
  options TEXT,
  status TEXT NOT NULL,
  result TEXT
);

CREATE INDEX ix_leads_status ON leads (status);
CREATE INDEX ix_lines_deal ON deal_lines (deal_id);
CREATE INDEX ix_quotes_deal ON quotes (deal_id);
CREATE INDEX ix_files_deal ON files (deal_id);
CREATE INDEX ix_contacts_account ON contacts (account_id);
CREATE INDEX ix_deals_account ON deals (account_id);
CREATE TABLE data_exports (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL,
  actor TEXT NOT NULL,
  records TEXT NOT NULL,
  fmt TEXT NOT NULL,
  owner_id INTEGER,
  requested TEXT NOT NULL,
  status TEXT NOT NULL,
  rows_total INTEGER NOT NULL,
  filename TEXT NOT NULL,
  ctype TEXT NOT NULL,
  size INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  t_start REAL NOT NULL,
  duration_s REAL NOT NULL,
  token TEXT NOT NULL,
  ready_at TEXT,
  downloads INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ix_deals_stage ON deals (stage);
CREATE INDEX ix_act_deal ON activities (deal_id);
CREATE INDEX ix_act_account ON activities (account_id);
CREATE INDEX ix_act_at ON activities (at);
CREATE INDEX ix_tasks_due ON tasks (due);
