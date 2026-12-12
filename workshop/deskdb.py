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


def _count(conn, table: str) -> int:
    row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
    return int(row["n"] if isinstance(row, dict) else row[0])


def _seed(conn) -> None:
    if _count(conn, "snapshot_units") == 0:
        for unit in _seed_payload():
            conn.execute(
                "INSERT INTO snapshot_units (unit_id, payload) VALUES (?, ?)",
                (unit.get("unit_id") or "", json.dumps(unit)),
            )
    if _count(conn, "seller_accounts") == 0:
        path = Path(__file__).resolve().parent / "data" / "loar_stores.json"
        stores = json.loads(path.read_text(encoding="utf-8"))
        for index, store in enumerate(stores):
            if store.get("status") == "parked":
                kind = "parked"
            elif store.get("id") in _SELLER_IDS:
                kind = "seller"
            else:
                kind = "other"
            conn.execute(
                "INSERT INTO seller_accounts (id, account_kind, sort_order, payload) VALUES (?, ?, ?, ?)",
                (store.get("id") or "", kind, index, json.dumps(store)),
            )


def load_units() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT payload FROM snapshot_units").fetchall()
    return [json.loads(row["payload"]) for row in rows]


def load_sellers() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT payload FROM seller_accounts ORDER BY sort_order, id").fetchall()
    return [json.loads(row["payload"]) for row in rows]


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
