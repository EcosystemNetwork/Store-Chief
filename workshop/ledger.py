"""SQLite ledger. One row per activity, deduped by external id."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from workshop.config import project_root

TYPES = (
    "listing",
    "sale",
    "fee",
    "payout",
    "refund",
    "tip",
    "membership",
    "view",
    "download",
    "message",
    "review",
    "blocker",
    "todo",
)
MONEY_IN = ("sale", "tip", "membership")
SOURCES = ("api", "webhook", "email", "csv", "manual", "native", "fixture")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  store_id TEXT NOT NULL,
  type TEXT NOT NULL,
  amount REAL,
  currency TEXT,
  fee REAL,
  timestamp TEXT NOT NULL,
  external_id TEXT NOT NULL UNIQUE,
  source TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT '',
  payload TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS events_store_time ON events (store_id, timestamp);
"""


def ledger_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path)
    env = os.environ.get("WORKSHOP_LEDGER")
    if env:
        return Path(env)
    return project_root() / "var" / "ledger.db"


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    target = ledger_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def record(event: dict, path: str | Path | None = None) -> bool:
    """Insert one event. Returns False when external_id was already stored."""
    external_id = str(event.get("external_id") or "").strip()
    store_id = str(event.get("store_id") or "").strip()
    kind = str(event.get("type") or "").strip()
    source = str(event.get("source") or "").strip()
    timestamp = str(event.get("timestamp") or "").strip()
    if not external_id or not store_id or kind not in TYPES or source not in SOURCES or not timestamp:
        raise ValueError("Event is missing store, type, source, timestamp, or external id")
    payload = event.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}
    with connect(path) as conn:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO events
              (store_id, type, amount, currency, fee, timestamp, external_id, source, title, status, payload)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                store_id,
                kind,
                _num(event.get("amount")),
                (event.get("currency") or None),
                _num(event.get("fee")),
                timestamp,
                external_id,
                source,
                str(event.get("title") or "")[:240],
                str(event.get("status") or "")[:40],
                json.dumps(payload)[:2000],
            ),
        )
        return cursor.rowcount == 1


def record_many(events: list[dict], path: str | Path | None = None) -> dict:
    inserted = 0
    skipped = 0
    for event in events:
        if record(event, path):
            inserted += 1
        else:
            skipped += 1
    return {"inserted": inserted, "skipped": skipped}


def _num(value) -> float | None:
    if value is None or value == "":
        return None
    return round(float(value), 2)


def query(
    path: str | Path | None = None,
    store_id: str | None = None,
    kind: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 200,
) -> list[dict]:
    clauses = []
    args: list = []
    if store_id:
        clauses.append("store_id = ?")
        args.append(store_id)
    if kind:
        clauses.append("type = ?")
        args.append(kind)
    if since:
        clauses.append("timestamp >= ?")
        args.append(since)
    if until:
        clauses.append("timestamp <= ?")
        args.append(until + "T23:59:59Z" if len(until) == 10 else until)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    args.append(max(1, min(int(limit), 500)))
    with connect(path) as conn:
        rows = conn.execute(
            f"SELECT * FROM events{where} ORDER BY timestamp DESC, id DESC LIMIT ?",
            args,
        ).fetchall()
    return [_public(row) for row in rows]


def _public(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "store_id": row["store_id"],
        "type": row["type"],
        "amount": row["amount"],
        "currency": row["currency"],
        "fee": row["fee"],
        "timestamp": row["timestamp"],
        "external_id": row["external_id"],
        "source": row["source"],
        "title": row["title"],
        "status": row["status"],
    }


def summary(path: str | Path | None = None, store_id: str | None = None, since: str | None = None, until: str | None = None) -> dict:
    rows = query(path, store_id=store_id, since=since, until=until, limit=500)
    sales = _sum(rows, MONEY_IN, "amount")
    fees = round(sum(float(row["fee"] or 0) for row in rows) + _sum(rows, ("fee",), "amount"), 2)
    payouts = _sum(rows, ("payout",), "amount")
    refunds = _sum(rows, ("refund",), "amount")
    by_store: dict[str, dict] = {}
    for row in rows:
        bucket = by_store.setdefault(
            row["store_id"],
            {"store_id": row["store_id"], "sales": 0.0, "fees": 0.0, "refunds": 0.0, "payouts": 0.0, "count": 0},
        )
        bucket["count"] += 1
        if row["type"] in MONEY_IN and row["amount"] is not None:
            bucket["sales"] = round(bucket["sales"] + row["amount"], 2)
        if row["fee"]:
            bucket["fees"] = round(bucket["fees"] + row["fee"], 2)
        if row["type"] == "fee" and row["amount"] is not None:
            bucket["fees"] = round(bucket["fees"] + row["amount"], 2)
        if row["type"] == "refund" and row["amount"] is not None:
            bucket["refunds"] = round(bucket["refunds"] + row["amount"], 2)
        if row["type"] == "payout" and row["amount"] is not None:
            bucket["payouts"] = round(bucket["payouts"] + row["amount"], 2)
    sample = any(row["source"] == "fixture" for row in rows)
    return {
        "sample": sample,
        "sales": sales,
        "fees": fees,
        "payouts": payouts,
        "refunds": refunds,
        "net": round(sales - fees - refunds, 2),
        "events": len(rows),
        "by_store": sorted(by_store.values(), key=lambda item: item["sales"], reverse=True),
        "todos": [row for row in rows if row["type"] in {"todo", "blocker"} and row["status"] != "done"],
    }


def _sum(rows: list[dict], kinds: tuple[str, ...], field: str) -> float:
    return round(sum(float(row[field] or 0) for row in rows if row["type"] in kinds and row[field] is not None), 2)


def ensure_sample(path: str | Path | None = None) -> None:
    with connect(path) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM events WHERE source = 'fixture'").fetchone()["n"]
    if count:
        return
    events = json.loads((Path(__file__).resolve().parent / "fixtures" / "ledger.json").read_text(encoding="utf-8"))
    record_many(events, path)
