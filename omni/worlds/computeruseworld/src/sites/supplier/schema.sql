/* Tarnwick Supply (supplier.test) database schema. Prices are cents; dates ISO; JSON in TEXT columns. */

CREATE TABLE customer (
  id INTEGER PRIMARY KEY,
  account_no TEXT NOT NULL,
  name TEXT NOT NULL,
  legal_name TEXT,
  tax_id TEXT,
  terms TEXT,
  credit_limit_cents INTEGER,
  phone TEXT,
  email TEXT,
  website TEXT,
  since TEXT,
  tier TEXT,
  require_po INTEGER NOT NULL DEFAULT 1,
  approval_limit_cents INTEGER,
  tax_rate_bp INTEGER NOT NULL DEFAULT 0,
  free_freight_cents INTEGER,
  rep_name TEXT,
  rep_email TEXT,
  rep_phone TEXT
);

CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  password TEXT NOT NULL,
  name TEXT NOT NULL,
  title TEXT,
  role TEXT NOT NULL,
  phone TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  last_signin TEXT
);

CREATE TABLE addresses (
  id INTEGER PRIMARY KEY,
  label TEXT NOT NULL,
  kind TEXT NOT NULL,
  attention TEXT,
  company TEXT,
  line1 TEXT NOT NULL,
  line2 TEXT,
  city TEXT NOT NULL,
  state TEXT NOT NULL,
  zip TEXT NOT NULL,
  phone TEXT,
  instructions TEXT,
  is_default_ship INTEGER NOT NULL DEFAULT 0,
  is_default_bill INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE warehouses (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  city TEXT,
  state TEXT,
  cutoff TEXT
);

CREATE TABLE categories (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  parent_id INTEGER,
  description TEXT,
  sort INTEGER
);

CREATE TABLE brands (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  blurb TEXT,
  origin TEXT
);

CREATE TABLE products (
  sku TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  brand_id INTEGER NOT NULL,
  category_id INTEGER NOT NULL,
  family TEXT,
  variant TEXT,
  mfr_part TEXT,
  upc TEXT,
  short TEXT,
  description TEXT,
  features TEXT,
  specs TEXT,
  unit TEXT NOT NULL,
  pack_qty INTEGER NOT NULL DEFAULT 1,
  list_cents INTEGER NOT NULL,
  moq INTEGER NOT NULL DEFAULT 1,
  lead_days INTEGER,
  status TEXT NOT NULL,
  shape TEXT,
  color TEXT,
  color_hex TEXT,
  accent_hex TEXT,
  weight_lb REAL,
  dims TEXT,
  added TEXT,
  rating REAL,
  reviews INTEGER,
  replacement_sku TEXT,
  freight_class TEXT
);

CREATE TABLE price_tiers (
  sku TEXT NOT NULL,
  min_qty INTEGER NOT NULL,
  unit_cents INTEGER NOT NULL,
  PRIMARY KEY (sku, min_qty)
);

CREATE TABLE contract_prices (
  sku TEXT PRIMARY KEY,
  unit_cents INTEGER NOT NULL,
  valid_to TEXT,
  contract TEXT
);

CREATE TABLE stock (
  sku TEXT NOT NULL,
  wh TEXT NOT NULL,
  on_hand INTEGER NOT NULL,
  next_qty INTEGER,
  next_date TEXT,
  PRIMARY KEY (sku, wh)
);

CREATE TABLE cart_items (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL,
  sku TEXT NOT NULL,
  qty INTEGER NOT NULL,
  added TEXT,
  note TEXT
);

CREATE TABLE orders (
  order_no TEXT PRIMARY KEY,
  po_number TEXT,
  job_ref TEXT,
  user_id INTEGER,
  placed_at TEXT NOT NULL,
  status TEXT NOT NULL,
  ship_address_id INTEGER,
  ship_to TEXT,
  ship_method TEXT,
  requested_date TEXT,
  subtotal_cents INTEGER NOT NULL,
  freight_cents INTEGER NOT NULL,
  tax_cents INTEGER NOT NULL,
  total_cents INTEGER NOT NULL,
  notes TEXT,
  quote_no TEXT,
  source TEXT,
  approved_by TEXT,
  cancelled_at TEXT,
  cancel_reason TEXT,
  est_delivery TEXT,
  email_to TEXT,
  approved_at TEXT,
  promo_code TEXT,
  discount_cents INTEGER NOT NULL DEFAULT 0,
  ship_complete INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE order_lines (
  order_no TEXT NOT NULL,
  line_no INTEGER NOT NULL,
  sku TEXT NOT NULL,
  name TEXT NOT NULL,
  qty INTEGER NOT NULL,
  unit_cents INTEGER NOT NULL,
  qty_shipped INTEGER NOT NULL DEFAULT 0,
  qty_backordered INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (order_no, line_no)
);

CREATE TABLE shipments (
  id INTEGER PRIMARY KEY,
  order_no TEXT NOT NULL,
  wh TEXT,
  carrier TEXT,
  service TEXT,
  tracking TEXT,
  shipped_at TEXT,
  delivered_at TEXT,
  packages INTEGER,
  weight_lb REAL,
  lines TEXT
);

CREATE TABLE invoices (
  invoice_no TEXT PRIMARY KEY,
  order_no TEXT NOT NULL,
  issued TEXT NOT NULL,
  due TEXT NOT NULL,
  subtotal_cents INTEGER NOT NULL,
  freight_cents INTEGER NOT NULL,
  tax_cents INTEGER NOT NULL,
  total_cents INTEGER NOT NULL,
  paid_cents INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  paid_at TEXT,
  pay_ref TEXT
);

CREATE TABLE quotes (
  quote_no TEXT PRIMARY KEY,
  user_id INTEGER,
  created TEXT NOT NULL,
  status TEXT NOT NULL,
  title TEXT,
  job_ref TEXT,
  needed_by TEXT,
  ship_address_id INTEGER,
  notes TEXT,
  valid_until TEXT,
  rep_note TEXT,
  responded_at TEXT,
  freight_cents INTEGER,
  order_no TEXT
);

CREATE TABLE quote_lines (
  quote_no TEXT NOT NULL,
  line_no INTEGER NOT NULL,
  sku TEXT,
  description TEXT NOT NULL,
  qty INTEGER NOT NULL,
  target_cents INTEGER,
  quoted_cents INTEGER,
  PRIMARY KEY (quote_no, line_no)
);

CREATE TABLE returns (
  rma_no TEXT PRIMARY KEY,
  order_no TEXT NOT NULL,
  user_id INTEGER,
  created TEXT NOT NULL,
  status TEXT NOT NULL,
  reason TEXT NOT NULL,
  resolution TEXT,
  comments TEXT,
  credit_cents INTEGER
);

CREATE TABLE return_lines (
  rma_no TEXT NOT NULL,
  line_no INTEGER NOT NULL,
  qty INTEGER NOT NULL,
  PRIMARY KEY (rma_no, line_no)
);

CREATE TABLE notices (
  id INTEGER PRIMARY KEY,
  posted TEXT NOT NULL,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  summary TEXT,
  body TEXT,
  severity TEXT,
  pinned INTEGER NOT NULL DEFAULT 0,
  skus TEXT
);

CREATE TABLE notice_reads (
  notice_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  read_at TEXT,
  PRIMARY KEY (notice_id, user_id)
);

CREATE TABLE lists (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  user_id INTEGER,
  created TEXT,
  shared INTEGER NOT NULL DEFAULT 1,
  note TEXT
);

CREATE TABLE list_items (
  list_id INTEGER NOT NULL,
  sku TEXT NOT NULL,
  qty INTEGER NOT NULL,
  PRIMARY KEY (list_id, sku)
);

CREATE TABLE settings (
  user_id INTEGER NOT NULL,
  key TEXT NOT NULL,
  value TEXT,
  PRIMARY KEY (user_id, key)
);

CREATE TABLE tickets (
  ticket_no TEXT PRIMARY KEY,
  user_id INTEGER,
  created TEXT NOT NULL,
  topic TEXT NOT NULL,
  subject TEXT NOT NULL,
  order_no TEXT,
  message TEXT NOT NULL,
  preferred_contact TEXT,
  status TEXT NOT NULL
);

CREATE TABLE payments (
  id INTEGER PRIMARY KEY,
  invoice_no TEXT NOT NULL,
  user_id INTEGER,
  paid_at TEXT NOT NULL,
  amount_cents INTEGER NOT NULL,
  method TEXT NOT NULL,
  reference TEXT
);

CREATE TABLE ticket_messages (
  id INTEGER PRIMARY KEY,
  ticket_no TEXT NOT NULL,
  author TEXT NOT NULL,
  sent_at TEXT NOT NULL,
  body TEXT NOT NULL
);

CREATE TABLE rating_summary (
  sku TEXT PRIMARY KEY,
  s5 INTEGER NOT NULL DEFAULT 0,
  s4 INTEGER NOT NULL DEFAULT 0,
  s3 INTEGER NOT NULL DEFAULT 0,
  s2 INTEGER NOT NULL DEFAULT 0,
  s1 INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE reviews (
  id INTEGER PRIMARY KEY,
  sku TEXT NOT NULL,
  author TEXT NOT NULL,
  author_title TEXT,
  org_kind TEXT,
  location TEXT,
  rating INTEGER NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  posted TEXT NOT NULL,
  verified INTEGER NOT NULL DEFAULT 1,
  helpful INTEGER NOT NULL DEFAULT 0,
  recommend INTEGER,
  status TEXT NOT NULL DEFAULT 'Published',
  user_id INTEGER
);

CREATE TABLE questions (
  id INTEGER PRIMARY KEY,
  sku TEXT NOT NULL,
  asked_by TEXT NOT NULL,
  asked TEXT NOT NULL,
  question TEXT NOT NULL,
  answer TEXT,
  answered_by TEXT,
  answered TEXT,
  status TEXT NOT NULL DEFAULT 'Answered',
  helpful INTEGER NOT NULL DEFAULT 0,
  user_id INTEGER
);

CREATE TABLE helpful_votes (
  kind TEXT NOT NULL,
  item_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  voted TEXT,
  PRIMARY KEY (kind, item_id, user_id)
);

CREATE TABLE promotions (
  code TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  description TEXT,
  kind TEXT NOT NULL,
  value INTEGER NOT NULL,
  min_cents INTEGER NOT NULL DEFAULT 0,
  scope TEXT NOT NULL DEFAULT 'all',
  scope_value TEXT,
  min_qty INTEGER,
  starts TEXT NOT NULL,
  ends TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  once_per_account INTEGER NOT NULL DEFAULT 0,
  banner INTEGER NOT NULL DEFAULT 0,
  excludes_contract INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE cart_promos (
  user_id INTEGER PRIMARY KEY,
  code TEXT NOT NULL,
  applied TEXT
);

CREATE TABLE uploads (
  id INTEGER PRIMARY KEY,
  user_id INTEGER,
  filename TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size INTEGER NOT NULL,
  uploaded TEXT NOT NULL,
  rows TEXT NOT NULL,
  status TEXT NOT NULL
);

CREATE INDEX ix_reviews_sku ON reviews (sku);
CREATE INDEX ix_questions_sku ON questions (sku);
CREATE INDEX ix_products_cat ON products (category_id);
CREATE INDEX ix_products_brand ON products (brand_id);
CREATE INDEX ix_lines_sku ON order_lines (sku);
CREATE INDEX ix_orders_placed ON orders (placed_at);
CREATE INDEX ix_invoices_order ON invoices (order_no);
