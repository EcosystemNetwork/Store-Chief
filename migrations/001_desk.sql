CREATE TABLE IF NOT EXISTS added_stores (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  platform_id TEXT NOT NULL,
  url TEXT NOT NULL,
  created TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hidden_stores (
  id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS snapshot_units (
  unit_id TEXT PRIMARY KEY,
  payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS seller_accounts (
  id TEXT PRIMARY KEY,
  account_kind TEXT NOT NULL,
  sort_order INTEGER NOT NULL,
  payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sales (
  external_id TEXT PRIMARY KEY,
  store_id TEXT,
  title TEXT,
  amount DOUBLE PRECISION,
  timestamp TEXT,
  source TEXT
);
