"""Desk rows that outlive a restart.

Uses Postgres when the host sets DATABASE_URL, and the local ledger file otherwise.
The LOAR snapshot is copied in the first time the tables are empty.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path


def _url() -> str:
    return (os.environ.get("DATABASE_URL") or "").strip()


def _seed_payload() -> list[dict]:
    path = Path(__file__).resolve().parent / "data" / "loar_units.json"
    return json.loads(path.read_text(encoding="utf-8")).get("units") or []


class _Pg:
    def __init__(self, raw):
        self.raw = raw
        self.desk_ready = True

    def executescript(self, _sql: str) -> None:
        self.raw.execute(
            """
            CREATE TABLE IF NOT EXISTS added_stores (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              platform_id TEXT NOT NULL,
              url TEXT NOT NULL,
              created TEXT NOT NULL
            )
            """
        )
        self.raw.execute("CREATE TABLE IF NOT EXISTS hidden_stores (id TEXT PRIMARY KEY)")
        self.raw.execute(
            "CREATE TABLE IF NOT EXISTS snapshot_units (unit_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        self.raw.execute(
            """
            CREATE TABLE IF NOT EXISTS seller_accounts (
              id TEXT PRIMARY KEY,
              account_kind TEXT NOT NULL,
              sort_order INTEGER NOT NULL,
              payload TEXT NOT NULL
            )
            """
        )
        self.raw.execute(
            """
            CREATE TABLE IF NOT EXISTS sales (
              external_id TEXT PRIMARY KEY,
              store_id TEXT,
              title TEXT,
              amount DOUBLE PRECISION,
              timestamp TEXT,
              source TEXT
            )
            """
        )

    def execute(self, sql: str, params=()):
        text = sql.replace("?", "%s")
        if text.strip().upper().startswith("INSERT OR IGNORE"):
            text = text.replace("INSERT OR IGNORE", "INSERT", 1).rstrip().rstrip(";")
            text += " ON CONFLICT DO NOTHING"
        cursor = self.raw.execute(text, params)
        return cursor

    def commit(self) -> None:
        self.raw.commit()


def _ensure_sqlite(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS added_stores (
          id TEXT PRIMARY KEY,
          name TEXT NOT NULL,
          platform_id TEXT NOT NULL,
          url TEXT NOT NULL,
          created TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS hidden_stores (id TEXT PRIMARY KEY);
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
          amount REAL,
          timestamp TEXT,
          source TEXT
        );
        """
    )


_SELLER_IDS = {
    "cults3d",
    "printables",
    "thangs",
    "patreon",
    "etsy",
    "cgtrader",
    "myminifactory",
    "kofi",
    "fab",
    "renderhub",
    "creative-market",
    "ebay",
    "mercari",
    "unity",
    "gumroad",
}


def _bundled_sellers() -> list[dict]:
    path = Path(__file__).resolve().parent / "data" / "loar_stores.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _ids(conn, sql: str, key: str) -> set[str]:
    return {str(row[key]) for row in conn.execute(sql).fetchall()}


def _seed(conn) -> None:
    have_units = _ids(conn, "SELECT unit_id FROM snapshot_units", "unit_id")
    for unit in _seed_payload():
        unit_id = str(unit.get("unit_id") or "")
        if not unit_id or unit_id in have_units:
            continue
        conn.execute(
            "INSERT INTO snapshot_units (unit_id, payload) VALUES (?, ?)",
            (unit_id, json.dumps(unit)),
        )
    have_sellers = _ids(conn, "SELECT id FROM seller_accounts", "id")
    for index, store in enumerate(_bundled_sellers()):
        store_id = str(store.get("id") or "")
        if not store_id or store_id in have_sellers:
            continue
        if store.get("status") == "parked":
            kind = "parked"
        elif store_id in _SELLER_IDS:
            kind = "seller"
        else:
            kind = "other"
        conn.execute(
            "INSERT INTO seller_accounts (id, account_kind, sort_order, payload) VALUES (?, ?, ?, ?)",
            (store_id, kind, index, json.dumps(store)),
        )


def _rows(conn, sql: str) -> list[dict]:
    loaded = []
    for row in conn.execute(sql).fetchall():
        loaded.append(json.loads(row["payload"]))
    return loaded


def load_units() -> list[dict]:
    try:
        with connect() as conn:
            loaded = _rows(conn, "SELECT payload FROM snapshot_units")
        if loaded:
            return loaded
    except Exception:
        pass
    return _seed_payload()


def load_sellers() -> list[dict]:
    try:
        with connect() as conn:
            loaded = _rows(conn, "SELECT payload FROM seller_accounts ORDER BY sort_order, id")
        if loaded:
            return loaded
    except Exception:
        pass
    return _bundled_sellers()


def ensure_seeded() -> None:
    """Copy the bundled LOAR snapshot in when the desk database is empty."""
    try:
        with connect():
            return
    except Exception:
        return


def save_sale(event: dict) -> None:
    """Copy a sale into the persistent database. No-op until DATABASE_URL is set."""
    if not _url():
        return
    if event.get("type") not in {"sale", "tip", "membership"}:
        return
    try:
        with connect() as conn:
            conn.execute(
                """
                INSERT INTO sales (external_id, store_id, title, amount, timestamp, source)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(event.get("external_id") or ""),
                    str(event.get("store_id") or ""),
                    str(event.get("title") or "")[:240],
                    event.get("amount"),
                    str(event.get("timestamp") or ""),
                    str(event.get("source") or ""),
                ),
            )
    except Exception:
        return


@contextmanager
def connect():
    url = _url()
    if url:
        import psycopg
        from psycopg.rows import dict_row

        raw = psycopg.connect(url, row_factory=dict_row)
        conn = _Pg(raw)
        conn.executescript("")
        try:
            _seed(conn)
            yield conn
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            raw.close()
        return
    from workshop.ledger import connect as sqlite_connect

    with sqlite_connect() as raw:
        _ensure_sqlite(raw)
        _seed(raw)
        yield raw
