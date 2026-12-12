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
    "ad",
    "click",
    "ad_revenue",
    "sponsorship",
    "affiliate",
    "creator_payout",
    "tool",
    "contractor",
    "ad_spend",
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
    cols = {row[1] for row in conn.execute("PRAGMA table_info(events)")}
    for name, ddl in (
        ("workspace_id", "TEXT NOT NULL DEFAULT 'loar'"),
        ("cogs", "REAL"),
        ("shipping_cost", "REAL"),
        ("ad_spend", "REAL"),
        ("tax_set_aside", "REAL"),
        ("channel", "TEXT"),
        ("content_id", "TEXT"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE events ADD COLUMN {name} {ddl}")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS listings (
          workspace_id TEXT NOT NULL DEFAULT 'loar',
          store_id TEXT NOT NULL,
          external_id TEXT NOT NULL UNIQUE,
          title TEXT NOT NULL,
          stock INTEGER,
          price REAL,
          has_photo INTEGER NOT NULL DEFAULT 0,
          has_tags INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL DEFAULT 'draft'
        );
        CREATE TABLE IF NOT EXISTS drafts (
          id INTEGER PRIMARY KEY,
          workspace_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          title TEXT NOT NULL DEFAULT '',
          body TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'draft',
          posted INTEGER NOT NULL DEFAULT 0
        );
        """
    )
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
              (store_id, type, amount, currency, fee, timestamp, external_id, source, title, status, payload,
               workspace_id, cogs, shipping_cost, ad_spend, tax_set_aside, channel, content_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                str(event.get("workspace_id") or "loar")[:40],
                _num(event.get("cogs")),
                _num(event.get("shipping_cost")),
                _num(event.get("ad_spend")),
                _num(event.get("tax_set_aside")),
                (str(event.get("channel")).strip()[:40] if event.get("channel") else None),
                (str(event.get("content_id")).strip()[:80] if event.get("content_id") else None),
            ),
        )
        inserted = cursor.rowcount == 1
    if inserted:
        from workshop.deskdb import save_sale

        save_sale(event)
    return inserted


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
    workspace_id: str | None = None,
    limit: int = 200,
) -> list[dict]:
    clauses = []
    args: list = []
    if workspace_id:
        clauses.append("workspace_id = ?")
        args.append(workspace_id)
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
        "workspace_id": row["workspace_id"],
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
        "cogs": row["cogs"],
        "shipping_cost": row["shipping_cost"],
        "ad_spend": row["ad_spend"],
        "tax_set_aside": row["tax_set_aside"],
        "channel": row["channel"],
        "content_id": row["content_id"],
    }


def summary(
    path: str | Path | None = None,
    store_id: str | None = None,
    since: str | None = None,
    until: str | None = None,
    workspace_id: str | None = None,
) -> dict:
    rows = query(path, store_id=store_id, since=since, until=until, workspace_id=workspace_id, limit=500)
    sales = _sum(rows, MONEY_IN, "amount")
    fees = round(sum(float(row["fee"] or 0) for row in rows) + _sum(rows, ("fee",), "amount"), 2)
    payouts = _sum(rows, ("payout",), "amount")
    refunds = _sum(rows, ("refund",), "amount")
    cogs = _sum_field(rows, "cogs")
    shipping = _sum_field(rows, "shipping_cost")
    ads = round(_sum(rows, ("ad",), "amount") + _sum_field(rows, "ad_spend"), 2)
    tax = _sum_field(rows, "tax_set_aside")
    by_store: dict[str, dict] = {}
    for row in rows:
        bucket = by_store.setdefault(
            row["store_id"],
            {"store_id": row["store_id"], "sales": 0.0, "fees": 0.0, "refunds": 0.0, "payouts": 0.0, "cogs": 0.0, "count": 0},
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
        if row["cogs"]:
            bucket["cogs"] = round(bucket["cogs"] + row["cogs"], 2)
    by_channel: dict[str, dict] = {}
    by_content: dict[str, dict] = {}
    for row in rows:
        if row["type"] in MONEY_IN and row.get("channel") and row["amount"] is not None:
            bucket = by_channel.setdefault(row["channel"], {"channel": row["channel"], "sales": 0.0, "orders": 0})
            bucket["sales"] = round(bucket["sales"] + row["amount"], 2)
            bucket["orders"] += 1
        if row.get("content_id"):
            piece = by_content.setdefault(
                row["content_id"],
                {"content_id": row["content_id"], "channel": row.get("channel") or "", "title": row["title"], "sales": 0.0, "orders": 0, "clicks": 0},
            )
            if row["type"] in MONEY_IN and row["amount"] is not None:
                piece["sales"] = round(piece["sales"] + row["amount"], 2)
                piece["orders"] += 1
                piece["title"] = row["title"]
                if row.get("channel"):
                    piece["channel"] = row["channel"]
            if row["type"] == "click":
                piece["clicks"] += int(row["amount"] or 1)
    profit = round(sales - fees - refunds - cogs - shipping - ads - tax, 2)
    sample = any(row["source"] == "fixture" for row in rows)
    return {
        "sample": sample,
        "workspace_id": workspace_id,
        "sales": sales,
        "fees": fees,
        "payouts": payouts,
        "refunds": refunds,
        "cogs": cogs,
        "shipping": shipping,
        "ads": ads,
        "tax_set_aside": tax,
        "net": round(sales - fees - refunds, 2),
        "profit": profit,
        "events": len(rows),
        "by_store": sorted(by_store.values(), key=lambda item: item["sales"], reverse=True),
        "by_channel": sorted(by_channel.values(), key=lambda item: item["sales"], reverse=True),
        "by_content": sorted(by_content.values(), key=lambda item: item["sales"], reverse=True),
        "todos": [row for row in rows if row["type"] in {"todo", "blocker"} and row["status"] != "done"],
    }


def _sum(rows: list[dict], kinds: tuple[str, ...], field: str) -> float:
    return round(sum(float(row[field] or 0) for row in rows if row["type"] in kinds and row[field] is not None), 2)


def _sum_field(rows: list[dict], field: str) -> float:
    return round(sum(float(row[field] or 0) for row in rows if row.get(field) is not None), 2)


def ensure_sample(path: str | Path | None = None) -> None:
    root = Path(__file__).resolve().parent / "fixtures"
    events = []
    events.extend(json.loads((root / "ledger.json").read_text(encoding="utf-8")))
    record_many(events, path)
    _ensure_listings(path)


def _ensure_listings(path: str | Path | None) -> None:
    rows = json.loads((Path(__file__).resolve().parent / "fixtures" / "listings.json").read_text(encoding="utf-8"))
    with connect(path) as conn:
        for row in rows:
            conn.execute(
                """
                INSERT OR IGNORE INTO listings
                  (workspace_id, store_id, external_id, title, stock, price, has_photo, has_tags, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row.get("workspace_id") or "loar",
                    row["store_id"],
                    row["external_id"],
                    row["title"],
                    row.get("stock"),
                    row.get("price"),
                    1 if row.get("has_photo") else 0,
                    1 if row.get("has_tags") else 0,
                    row.get("status") or "draft",
                ),
            )


def listing_health(path: str | Path | None = None, workspace_id: str = "loar") -> list[dict]:
    _ensure_listings(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT * FROM listings WHERE workspace_id = ? ORDER BY stock IS NULL, stock",
            (workspace_id,),
        ).fetchall()
    alerts = []
    for row in rows:
        problems = []
        if row["stock"] is not None and row["stock"] < 5:
            problems.append("low stock")
        if not row["has_photo"]:
            problems.append("missing photo")
        if not row["has_tags"]:
            problems.append("missing tags")
        if row["price"] is None:
            problems.append("missing price")
        if problems:
            alerts.append(
                {
                    "store_id": row["store_id"],
                    "title": row["title"],
                    "stock": row["stock"],
                    "problems": problems,
                }
            )
    return alerts


def save_draft(workspace_id: str, kind: str, title: str, body: str, path: str | Path | None = None) -> dict:
    with connect(path) as conn:
        cursor = conn.execute(
            "INSERT INTO drafts (workspace_id, kind, title, body, status, posted) VALUES (?, ?, ?, ?, 'draft', 0)",
            (workspace_id, kind, title[:120], body[:2000]),
        )
        draft_id = cursor.lastrowid
        row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
    return _draft(row)


def approve_draft(draft_id: int, path: str | Path | None = None) -> dict:
    with connect(path) as conn:
        conn.execute("UPDATE drafts SET status = 'approved' WHERE id = ? AND posted = 0", (draft_id,))
        row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown draft")
    return _draft(row)


def _draft(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "workspace_id": row["workspace_id"],
        "kind": row["kind"],
        "title": row["title"],
        "body": row["body"],
        "status": row["status"],
        "posted": bool(row["posted"]),
    }
